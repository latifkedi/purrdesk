"""P33: kota toplayıcı. Claude için resmi kaynak: durum satırı betiğine Claude Code'un verdiği `rate_limits` alanı
(`five_hour` / `seven_day`: `used_percentage` 0-100, `resets_at` epoch SANİYE; her pencere tek tek yok olabilir,
abone olmayan hesapta alan hiç yoktur; doküman code.claude.com/docs/en/statusline, 17.11.2026 doğrulandı).

`tools/masa_statusline.py` sarmalayıcısı bu alanı `POST /hook/quota` ile yollar. Burada: katı doğrulama (uydurma
yok), hesaba eşleme (CLAUDE_CONFIG_DIR), seyreltme (DB şişmez), 30 gün saklama, arayüz görünümü.

Kesinlik: official (sağlayıcının kendi alanı) · measured (Masa'nın okuduğu önbellek/dosya) · estimated (sıfırlanma
geçtiği için 0 varsayımı). Kaynak yoksa değer None = "bilinmiyor"; hiçbir yerde 0 uydurulmaz.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import agy_quota, auth
from . import local_usage
from . import protocol as p
from .account_info import claude_config_dir
from .hook_api import _extract_token, _read_limited
from .vault.gate import CLOSED_DIRS, fold_part, long_path
from .ws_control import ControlHub

LOG = logging.getLogger("masa.quota")
MAX_BODY_BYTES = 16 * 1024
LOGINS_KEY = "quota_logins"
STALE_AFTER_MS = 30 * 60 * 1000
MIN_STORE_GAP_MS = 5_000       # değer değişse de iki kayıt arası en az bu kadar (1 puandan küçük değişimde)
BIG_JUMP_PCT = 1.0             # bu kadar ya da daha büyük sıçrama aralığı beklemeden kaydedilir
HEARTBEAT_MS = 60_000          # değişmeyen değer en çok dakikada bir kaydedilir
RETENTION_MS = 30 * 24 * 3600 * 1000
PRUNE_EVERY_MS = 24 * 3600 * 1000
MAX_RESET_S = 4_102_444_800    # 2100-01-01: üstü epoch saniye değildir (ms karışmış olabilir) → sıfırlanma yok sayılır
RESET_JITTER_MS = 120_000      # aynı pencere sayılacak sıfırlanma farkı
WINDOWS = (("five_hour", "5h"), ("seven_day", "7d"))
MAX_AHEAD_MS = {"5h": 6 * 3600 * 1000, "7d": 8 * 24 * 3600 * 1000}  # pencereden ileri sıfırlanma = bozuk veri
POOL_MAX_BYTES = 8 * 1024
POOL_URL_TTL_MS = 30_000
POOL_URL_TIMEOUT_S = 3.0
AGY_TTL_MS = 30_000
REFRESH_S = 60.0
LOCAL_SCAN_MIN_GAP_MS = 5_000   # arayüz art arda istese de yerel kullanım taraması en çok bu sıklıkta
LOCAL_STORE_HEARTBEAT_MS = 5 * 60 * 1000
LOCAL_RETENTION_MS = 30 * 24 * 3600 * 1000
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a: Any, **k: Any) -> None:  # type: ignore[override]
        return None  # yönlendirme izlenmez: loopback kısıtı atlatılamaz


def closed_path(path: Path) -> bool:
    """Havuz dosyası ozel/ ya da .depolar/ altında mı (yazılan yol, junction çözülmüş gerçek yol, 8.3 uzun ad)?
    Öyleyse okunmaz: gösterge "bilinmiyor" kalır (gizli klasörden veri arayüze taşınmaz)."""
    try:
        real = path.resolve()
        cands = (path, real, long_path(real))
    except (OSError, ValueError):
        return True
    return any(fold_part(part) in CLOSED_DIRS for c in cands for part in c.parts[1:])


def clean_pct(value: Any) -> float | None:
    """0-100 sayı. 100'ün üstü (≤1000) limit aşımıdır → 100'e doyurulur. Negatif, NaN, metin, bool → None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    if value < 0 or value > 1000:
        return None
    return float(min(value, 100.0))


def clean_reset_ms(value: Any) -> int | None:
    """Epoch saniye → ms. Sayı değilse, negatifse ya da saniye olamayacak kadar büyükse None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    if value <= 0 or value > MAX_RESET_S:
        return None
    return int(value * 1000)


def parse_rate_limits(raw: Any, now_ms: int) -> dict[str, tuple[float, int | None]]:
    """`rate_limits` → {"5h": (yüzde, sıfırlanma_ms), "7d": ...}. Geçersiz pencere atlanır; sıfırlanması geçmişte olan
    pencere de atlanır (Claude Code onu zaten düşürür; bayat bir ölçümdür)."""
    out: dict[str, tuple[float, int | None]] = {}
    if not isinstance(raw, dict):
        return out
    for key, win in WINDOWS:
        block = raw.get(key)
        pct = clean_pct(block.get("used_percentage")) if isinstance(block, dict) else None
        if pct is None:
            continue
        reset = clean_reset_ms(block.get("resets_at"))
        if reset is not None and reset <= now_ms:
            continue
        if reset is not None and reset > now_ms + MAX_AHEAD_MS[win]:
            reset = None  # imkânsız ileri tarih: yüzde tutulur, sıfırlanma uydurulmaz (aksi halde sonraki ölçümleri kilitler)
        out[win] = (pct, reset)
    return out


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(path)))


def resolve_account(accounts: Iterable[Any], config_dir: Any, hint: Any, home: Path | None = None) -> str | None:
    """Örneği yazan hesabın kimliği. CLAUDE_CONFIG_DIR yetkilidir; hiçbir hesapla eşleşmezse None (yanlış hesaba
    yazılmaz). Aynı dizini paylaşan birden çok hesapta yalnız `hint` (MASA_ACCOUNT_ID) bunlardan biriyse seçilir."""
    claude = [a for a in accounts if getattr(a, "tool", None) == "claude"]
    if not isinstance(config_dir, str) or not config_dir.strip() or len(config_dir) > 1024:
        return None
    try:
        want = _norm(config_dir.strip())
        hits = [a.id for a in claude if _norm(claude_config_dir(a, home)) == want]
    except (OSError, ValueError):
        return None
    if len(hits) == 1:
        return hits[0]
    return hint if isinstance(hint, str) and hint in hits else None


@dataclass
class Sample:
    pct: float | None
    resets_at: int | None
    measured_at: int
    certainty: p.QuotaCertainty


Key = tuple[str, str, str]  # (sağlayıcı, hesap, pencere)


class QuotaService:
    def __init__(self, db: Any, hub: Any, cfg: Any, home: Path | None = None,
                 now_fn: Callable[[], int] = lambda: int(time.time() * 1000)) -> None:
        self.db, self.hub, self.cfg, self.home, self.now_fn = db, hub, cfg, home, now_fn
        self.on_change: Callable[[], None] | None = None
        self.latest: dict[Key, Sample] = {}
        self._stored: dict[Key, Sample] = {}
        self._last_prune = 0
        self._pub: p.QuotaState | None = None
        self._pool_cache: tuple[float, p.QuotaPool | None] | None = None
        self._url_cache: tuple[int, p.QuotaPool | None] | None = None
        self._url_stat: dict[str, Any] = {"requests": 0, "ok": None, "err": None, "reason": "henüz yoklanmadı"}
        self._agy_cache: tuple[int, p.AgyQuota] | None = None
        self._lock = threading.RLock()  # ingest iş parçacığında koşabilir: latest/_stored tek yazıcı
        root = getattr(cfg, "root", None)
        vault_name = getattr(getattr(cfg, "vault_root", None), "name", "") or ""
        self._local = local_usage.LocalUsageCollector(
            home, getattr(cfg, "accounts", ()), root if isinstance(root, Path) else None,
            now_fn=self.now_fn, vault_name=vault_name if isinstance(vault_name, str) else "")
        self._local_rows: list[p.LocalUsage] = []
        self._local_note: str | None = None
        self._local_scanned_at: int | None = None
        self._local_last_store: tuple[Any, ...] | None = None
        self._local_last_store_at = 0
        self.load()

    # --- depolama ---

    def _sql(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        try:
            return self.db.with_conn(fn, write=False)
        except sqlite3.Error as e:
            LOG.warning("kota veritabanı işlemi atlandı: %s", type(e).__name__)
            return None

    def load(self) -> None:
        """Açılışta her anahtarın en son örneğini geri yükler (yeniden başlayınca gösterge boş kalmasın)."""
        rows = self._sql(lambda c: c.execute(
            "SELECT provider, account, window, pct, resets_at, certainty, ts FROM quota_samples q WHERE id = "
            "(SELECT id FROM quota_samples WHERE provider=q.provider AND account=q.account AND window=q.window "
            "ORDER BY ts DESC, id DESC LIMIT 1)").fetchall()) or []
        since = {k: v["since"] for k, v in self._logins().items()}
        for prov, acc, win, pct, reset, cert, ts in rows:
            if prov == "claude" and ts < since.get(acc, 0):
                continue  # o klasörde şimdi başka bir hesap açık
            s = Sample(pct, reset, ts, cert)
            self.latest[(prov, acc, win)] = s
            self._stored[(prov, acc, win)] = s
        self._load_local()

    def _load_local(self) -> None:
        """Açılışta son yerel kullanım örneklerini geri yükler (yeni tarama gelene kadar gösterge boş kalmasın)."""
        rows = self._sql(lambda c: c.execute(
            "SELECT provider, window, pct, cost_usd, tokens_in, tokens_out, certainty, cost_certainty, measured_at "
            "FROM local_usage_samples l WHERE id = (SELECT id FROM local_usage_samples "
            "WHERE provider=l.provider AND window=l.window ORDER BY ts DESC, id DESC LIMIT 1)").fetchall()) or []
        out: list[p.LocalUsage] = []
        for prov, win, pct, cost, tin, tout, cert, ccert, measured in rows:
            if prov not in local_usage.PROVIDERS or win not in ("5h", "7d", "30d"):
                continue
            try:
                out.append(p.LocalUsage(provider=prov, window=win, pct=pct, cost_usd=cost, tokens_in=tin,
                                        tokens_out=tout, certainty=cert, cost_certainty=ccert, measured_at=measured))
            except ValueError:
                continue  # eski/bozuk satır göstergeyi düşürmez
        order_p = {name: i for i, name in enumerate(local_usage.PROVIDERS)}
        order_w = {name: i for i, (name, _) in enumerate(local_usage.WINDOWS)}
        out.sort(key=lambda r: (order_p[r.provider], order_w[r.window]))
        self._local_rows = out

    def _store_local(self, rows: list[p.LocalUsage], now: int) -> None:
        sig = tuple((r.provider, r.window, r.pct, r.cost_usd, r.tokens_in, r.tokens_out, r.measured_at) for r in rows)
        if sig == self._local_last_store and now - self._local_last_store_at < LOCAL_STORE_HEARTBEAT_MS:
            return

        def write(c: sqlite3.Connection) -> None:
            if not rows:
                c.execute("DELETE FROM local_usage_samples")
                return
            c.execute("DELETE FROM local_usage_samples WHERE ts < ?", (now - LOCAL_RETENTION_MS,))
            for r in rows:
                c.execute(
                    "INSERT INTO local_usage_samples(ts, provider, window, pct, cost_usd, tokens_in, tokens_out, "
                    "certainty, cost_certainty, measured_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (now, r.provider, r.window, r.pct, r.cost_usd, r.tokens_in, r.tokens_out, r.certainty,
                     r.cost_certainty, r.measured_at))

        self._sql(write)
        self._local_last_store = sig
        self._local_last_store_at = now

    def refresh_local(self) -> p.QuotaLocalResult:
        """Yerel kullanım kaynaklarını (Claude/Codex/OpenCode) artımlı tarar ve normalize satırları yayına hazırlar."""
        now = self.now_fn()
        with self._lock:
            if self._local_scanned_at is not None and now - self._local_scanned_at < LOCAL_SCAN_MIN_GAP_MS:
                return self.local_result()
        rows, note = self._local.scan()
        with self._lock:
            now = self.now_fn()
            self._local_rows, self._local_note, self._local_scanned_at = rows, note, now
            self._store_local(rows, now)
            if rows:
                LOG.info("yerel kullanım tarandı: %d satır", len(rows))
            return self.local_result()

    def local_result(self) -> p.QuotaLocalResult:
        with self._lock:
            return p.QuotaLocalResult(local_usage=list(self._local_rows), local_usage_note=self._local_note,
                                      scanned_at=self._local_scanned_at)

    def local_scanned(self) -> bool:
        return self._local_scanned_at is not None

    def _store(self, key: Key, s: Sample) -> None:
        last = self._stored.get(key)
        gap = s.measured_at - last.measured_at if last else HEARTBEAT_MS
        changed = last is None or last.pct != s.pct or last.resets_at != s.resets_at
        jump = last is None or last.pct is None or s.pct is None or abs(s.pct - last.pct) >= BIG_JUMP_PCT \
            or last.resets_at != s.resets_at
        if not ((changed and (jump or gap >= MIN_STORE_GAP_MS)) or gap >= HEARTBEAT_MS):
            return
        self._sql(lambda c: c.execute(
            "INSERT INTO quota_samples(ts, provider, account, window, pct, resets_at, certainty) VALUES (?,?,?,?,?,?,?)",
            (s.measured_at, key[0], key[1], key[2], s.pct, s.resets_at, s.certainty)))
        self._stored[key] = s
        self.prune(s.measured_at)

    def prune(self, now_ms: int | None = None, *, force: bool = False) -> int:
        """30 günden eski örnekleri günde bir siler; silinen sayıyı döner."""
        now = now_ms if now_ms is not None else self.now_fn()
        if not force and now - self._last_prune < PRUNE_EVERY_MS:
            return 0
        self._last_prune = now
        res = self._sql(lambda c: c.execute("DELETE FROM quota_samples WHERE ts < ?", (now - RETENTION_MS,)).rowcount)
        return int(res or 0)

    # --- giriş ---

    def _logins(self) -> dict[str, dict[str, Any]]:
        """Hesap klasörü → son görülen girişin özeti ve başladığı an (e-posta yazılmaz)."""
        try:
            raw = self.db.settings().get(LOGINS_KEY)
        except Exception:  # noqa: BLE001 - ayar okunamazsa giriş değişimi bilinmez; kota eskisi gibi çalışır
            return {}
        return {k: v for k, v in raw.items() if isinstance(v, dict) and isinstance(v.get("k"), str)
                and isinstance(v.get("since"), int)} if isinstance(raw, dict) else {}

    def note_logins(self, emails: dict[str, str | None]) -> bool:
        """Aynı klasörde başka hesaba giriş yapıldıysa (`/login`) eski hesabın yüzdeleri bırakılır: pencere içinde azalmayan
        kullanım kuralı yeni hesabın düşük yüzdesini günlerce reddederdi. Örnekler silinmez. Değiştiyse True."""
        with self._lock:
            known = self._logins()
            new = dict(known)
            changed = []
            for acc, email in emails.items():
                if not email:
                    continue  # çıkış yapılmış ya da dosya okunamadı: karar yok
                key = hashlib.sha256(email.casefold().encode("utf-8")).hexdigest()[:16]
                old = known.get(acc)
                if old is None:
                    new[acc] = {"k": key, "since": 0}
                elif old["k"] != key:
                    new[acc] = {"k": key, "since": self.now_fn()}
                    changed.append(acc)
            if new == known:
                return False
            try:
                self.db.set_setting(LOGINS_KEY, new)
            except Exception as e:  # noqa: BLE001 - güvenli kip/kilit: sonraki yoklamada yeniden denenir
                LOG.warning("giriş özeti yazılamadı (%s)", type(e).__name__)
                return False
            for acc in changed:
                for win in ("5h", "7d"):
                    self.latest.pop(("claude", acc, win), None)
                    self._stored.pop(("claude", acc, win), None)
        if changed:
            self.changed()
        return bool(changed)

    def ingest_claude(self, payload: Any) -> int:
        """Sarmalayıcı yükü → kabul edilen pencere sayısı. Hesap eşleşmezse hiçbir şey yazılmaz."""
        n = self._ingest(payload)
        if n:
            self.changed()
        return n

    async def ingest_claude_async(self, payload: Any) -> int:
        """`ingest_claude` ile aynı sonuç; SQLite/disk işi olay döngüsünü tutmasın diye iş parçacığında koşar,
        yayın (hub.publish) olay döngüsünde kalır."""
        n = await asyncio.to_thread(self._ingest, payload)
        if n:
            await self.changed_async()
        return n

    def _ingest(self, payload: Any) -> int:
        with self._lock:
            return self._ingest_locked(payload)

    def _ingest_locked(self, payload: Any) -> int:
        if not isinstance(payload, dict):
            return 0
        now = self.now_fn()
        acc = resolve_account(getattr(self.cfg, "accounts", ()), payload.get("config_dir"),
                              payload.get("account_id"), self.home)
        if acc is None:
            return 0
        n = 0
        for win, (pct, reset) in parse_rate_limits(payload.get("rate_limits"), now).items():
            key = ("claude", acc, win)
            cur = self.latest.get(key)
            if cur is not None and cur.pct is not None and cur.resets_at is not None and reset is not None \
                    and cur.resets_at > now:
                # eski görünümlü (uzun süredir boşta) oturum daha yeni ölçümü ezmesin: pencere içinde kullanım azalmaz
                if reset < cur.resets_at - RESET_JITTER_MS or (abs(reset - cur.resets_at) <= RESET_JITTER_MS
                                                              and pct < cur.pct):
                    continue
            s = Sample(pct, reset, now, "official")
            self.latest[key] = s
            self._store(key, s)
            n += 1
        return n

    def record_error(self, provider: str, ts_ms: int, account: str = "") -> None:
        """Son kota hatası anı (Antigravity). Yüzde yok; aynı an ikinci kez yazılmaz."""
        key: Key = (provider, account, "error")
        cur = self.latest.get(key)
        if cur is not None and cur.measured_at >= ts_ms:
            return
        s = Sample(None, None, ts_ms, "measured")
        self.latest[key] = s
        self._sql(lambda c: c.execute(
            "INSERT INTO quota_samples(ts, provider, account, window, pct, resets_at, certainty) VALUES (?,?,?,?,?,?,?)",
            (ts_ms, provider, account, "error", None, None, "measured")))
        self._stored[key] = s
        self.changed()

    def _publish_state(self, state: p.QuotaState) -> None:
        if state != self._pub:
            self._pub = state
            self.hub.publish("quota.updated", state)

    def _notify_change(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                LOG.exception("kota değişiklik kancası başarısız")

    def changed(self) -> None:
        try:
            self._publish_state(self.view())
        except Exception:
            LOG.exception("kota durumu yayınlanamadı")
        self._notify_change()

    async def changed_async(self) -> None:
        try:
            state = await asyncio.to_thread(self.view)  # pool() dosya okur
            self._publish_state(state)
        except Exception:
            LOG.exception("kota durumu yayınlanamadı")
        self._notify_change()

    # --- çıkış ---

    def official_usage(self, account_id: str, now_ms: int | None = None) -> p.AccountUsage | None:
        """Hesabın resmi kullanımı (yoksa None). Sıfırlanması geçmiş pencere: 0.0 + `estimated` (varsayım)."""
        now = now_ms if now_ms is not None else self.now_fn()
        vals: dict[str, tuple[float, int | None, p.QuotaCertainty, int]] = {}
        for win in ("5h", "7d"):
            s = self.latest.get(("claude", account_id, win))
            if s is None or s.pct is None:
                continue
            if s.resets_at is not None and s.resets_at <= now:
                vals[win] = (0.0, None, "estimated", s.measured_at)
            else:
                vals[win] = (s.pct, s.resets_at, s.certainty, s.measured_at)
        if not vals:
            return None
        newest = max(v[3] for v in vals.values())
        f, w = vals.get("5h"), vals.get("7d")
        return p.AccountUsage(
            five_hour_pct=f[0] if f else None, weekly_pct=w[0] if w else None,
            five_hour_resets_at=f[1] if f else None, weekly_resets_at=w[1] if w else None,
            five_hour_certainty=f[2] if f else None, weekly_certainty=w[2] if w else None,
            measured_at=newest, stale=now - newest > STALE_AFTER_MS)

    def pool(self) -> p.QuotaPool | None:
        """Ücretsiz havuz tek göstergesi: `[quota] pool_file` JSON'u {"used_pct": 0-100, "updated": epoch sn,
        "label": metin}. Yapılandırma ya da geçerli dosya yoksa None = bilinmiyor."""
        path = getattr(self.cfg, "quota_pool_file", None)
        if path is None and getattr(self.cfg, "quota_pool_url", ""):
            return self._pool_from_url()
        if path is None or closed_path(path):
            return None
        try:
            mtime = path.stat().st_mtime
            if self._pool_cache and self._pool_cache[0] == mtime:
                return self._pool_cache[1]
            with open(path, "rb") as f:
                data = json.loads(f.read(POOL_MAX_BYTES))
        except PermissionError:
            return self._pool_cache[1] if self._pool_cache else None  # anlık kilit: son geçerli değer
        except (OSError, ValueError, RecursionError):
            return None
        pool = self._pool_from_data(data)
        self._pool_cache = (mtime, pool)
        return pool

    @staticmethod
    def _pool_from_data(data: Any) -> p.QuotaPool | None:
        pct = clean_pct(data.get("used_pct")) if isinstance(data, dict) else None
        upd = clean_reset_ms(data.get("updated")) if isinstance(data, dict) else None
        label = data.get("label") if isinstance(data, dict) and isinstance(data.get("label"), str) else None
        return None if pct is None else p.QuotaPool(label=label[:40] if label else None, pct=pct, measured_at=upd,
                                                    certainty="measured")

    def _pool_from_url(self) -> p.QuotaPool | None:
        """`[quota] pool_url`: YALNIZ loopback, http, yönlendirme yok, 3 sn, ≤8 KB; pool_file ile aynı JSON sözleşmesi.
        Başarısızlık nedeni `pool_status`ta dürüstçe gösterilir; yüzde uydurulmaz."""
        now = self.now_fn()
        with self._lock:
            if self._url_cache and now - self._url_cache[0] < POOL_URL_TTL_MS:
                return self._url_cache[1]
            url = self.cfg.quota_pool_url
            st = self._url_stat
            st["requests"] += 1
            pool: p.QuotaPool | None = None
            parts = urllib.parse.urlsplit(url)
            if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or parts.username or parts.password:
                st["err"], st["reason"] = now, "pool_url yalnız yerel (127.0.0.1/localhost) http adresi olabilir"
            else:
                try:
                    # sistem vekil sunucusu (HTTP_PROXY) atlanır: yerel havuz yanıtı dışarı gitmesin
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
                    with opener.open(urllib.request.Request(url, headers={"Accept": "application/json"}),
                                     timeout=POOL_URL_TIMEOUT_S) as resp:
                        data = json.loads(resp.read(POOL_MAX_BYTES))
                    pool = self._pool_from_data(data)
                    if pool is None:
                        st["err"], st["reason"] = now, "yanıt beklenen biçimde değil ({used_pct, updated, label})"
                    else:
                        st["ok"], st["reason"] = now, "yerel havuz adresinden okundu"
                except urllib.error.HTTPError as e:
                    st["err"], st["reason"] = now, f"HTTP {e.code}: uç nokta bu yolda veri vermiyor"
                except (urllib.error.URLError, TimeoutError, OSError):
                    st["err"], st["reason"] = now, "bağlanılamadı: havuz sunucusu (FreeLLMAPI) kapalı olabilir"
                except (ValueError, RecursionError):
                    st["err"], st["reason"] = now, "yanıt JSON değil"
            self._url_cache = (now, pool)
            return pool

    def pool_status(self, pool: p.QuotaPool | None) -> p.PoolStatus:
        path = getattr(self.cfg, "quota_pool_file", None)
        if path is None and getattr(self.cfg, "quota_pool_url", ""):
            st = self._url_stat
            return p.PoolStatus(source="url", reachable=st["ok"] is not None and (st["err"] is None or st["ok"] >= st["err"]),
                                last_ok_at=st["ok"], last_error_at=st["err"], requests=st["requests"], reason=st["reason"])
        if path is None:
            return p.PoolStatus(source="none", reason="veri yok: kaynak tanımlı değil ([quota] pool_file ya da pool_url)")
        return p.PoolStatus(source="file", reason="dosya okundu" if pool else "veri yok: dosya yok, bozuk ya da kapalı klasörde")

    def agy(self) -> p.AgyQuota:
        now = self.now_fn()
        with self._lock:
            if self._agy_cache and now - self._agy_cache[0] < AGY_TTL_MS:
                return self._agy_cache[1]
            res = agy_quota.scan(self.home, now)
            self._agy_cache = (now, res)
            return res

    def view(self) -> p.QuotaState:
        err = self.latest.get(("antigravity", "", "error"))
        agy = self.agy()
        errs = [t for t in (err.measured_at if err else None, agy.last_error_at) if t is not None]
        pool = self.pool()
        with self._lock:
            local_rows, local_note = list(self._local_rows), self._local_note
        return p.QuotaState(antigravity_last_error_at=max(errs) if errs else None, pool=pool,
                            pool_configured=getattr(self.cfg, "quota_pool_file", None) is not None
                            or bool(getattr(self.cfg, "quota_pool_url", "")),
                            antigravity=agy, pool_status=self.pool_status(pool),
                            local_usage=local_rows, local_usage_note=local_note)


def setup(app: FastAPI, hub: ControlHub, token: str, home: Path | None = None) -> QuotaService:
    cfg, db = app.state.config, app.state.db
    svc = QuotaService(db, hub, cfg, home)
    app.state.quota = svc
    if (terminals := getattr(app.state, "terminals", None)) is not None:
        terminals.official_usage = svc.official_usage  # otomatik hesap seçimi de resmi yüzdeyi görür
    hub.register_snapshot("quota", svc.view, blocking=True)  # pool() dosya okur

    @app.post("/hook/quota")
    async def post_quota(request: Request) -> JSONResponse:
        given = _extract_token(request.headers)
        if not given or not auth.token_ok(given, token):
            LOG.warning("kota yükü reddedildi: token geçersiz")
            return JSONResponse({"detail": "token geçersiz"}, status_code=401)
        raw = await _read_limited(request, MAX_BODY_BYTES)
        if raw is None:
            return JSONResponse({"detail": "gövde çok büyük"}, status_code=413)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return JSONResponse({"detail": "bozuk yük"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "bozuk yük"}, status_code=400)
        await svc.ingest_claude_async(payload)
        return JSONResponse({}, status_code=200)

    async def quota_local(params: p.QuotaLocalParams) -> p.QuotaLocalResult:
        """Yerel kullanım/maliyet şeridi: istenirse kaynakları artımlı tarar ve quota.updated yayınlar."""
        if params.refresh:
            res = await asyncio.to_thread(svc.refresh_local)
            await svc.changed_async()
            return res
        return svc.local_result()

    hub.register("quota.local", quota_local)

    async def _prune() -> None:
        svc.prune(force=True)

    refresh: dict[str, Any] = {}

    async def _refresh_loop() -> None:
        # Antigravity günlüğü ve havuz adresi dışarıdan değişir: 60 sn'de bir yeniden okunur (değişmediyse yayın yok)
        while True:
            await asyncio.sleep(REFRESH_S)
            try:
                if svc.local_scanned():  # yerel kullanım yalnız bir kez istendiyse tazelenir (ilk tarama kullanıcı/arayüz tetikler)
                    await asyncio.to_thread(svc.refresh_local)
                svc._publish_state(await asyncio.to_thread(svc.view))
            except Exception:
                LOG.exception("kota tazeleme başarısız")

    async def _start_refresh() -> None:
        refresh["task"] = asyncio.create_task(_refresh_loop())

    async def _stop_refresh() -> None:
        task = refresh.get("task")
        if task is not None:
            task.cancel()

    app.router.add_event_handler("startup", _prune)
    app.router.add_event_handler("startup", _start_refresh)
    app.router.add_event_handler("shutdown", _stop_refresh)
    return svc
