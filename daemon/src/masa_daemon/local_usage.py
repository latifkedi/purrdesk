"""0.5.0 Fırsat #4: yerel kullanım toplayıcı (Claude / Codex / OpenCode).

Yalnızca kullanım üst verisi okunur: token sayıları, model adı (fiyat tahmini için), zaman damgası ve
OpenCode'un kendi kaydettiği maliyet. İstem/yanıt içeriği hiçbir alana yazılmaz, loglanmaz, protokole gitmez.
Gizli (nokta ile başlayan) ve `ozel/` / `.depolar/` altındaki kaynaklar hiç açılmaz.

Normalizasyon: her sağlayıcı + pencere (5h, 7d, 30d) için `LocalUsage`:
- `tokens_in` / `tokens_out`: yerel dosyadan okunan token toplamı (certainty = measured)
- `pct`: aynı pencerede sağlayıcının yerel token payı (0-100); toplam 0 ise None
- `cost_usd`: `tools/api_fiyat.toml` fiyatıyla yerel tahmin (yoksa OpenCode kaydı; o da yoksa None)
- `cost_certainty = estimated` (fiyat tablosu bir tahmindir; fatura değildir)
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import api_accounts
from . import protocol as p
from .account_info import claude_config_dir, codex_home
from .history.ingest import is_closed_dir_name, is_private, is_private_cwd
from .vault.fs_safety import is_reparse_or_link

LOG = logging.getLogger("masa.local_usage")

HOUR_MS = 3600 * 1000
DAY_MS = 24 * HOUR_MS
RETENTION_MS = 30 * DAY_MS
MAX_AHEAD_MS = 5 * 60 * 1000
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_FIELD = 10 ** 12
WINDOWS: tuple[tuple[str, int], ...] = (("5h", 5 * HOUR_MS), ("7d", 7 * DAY_MS), ("30d", 30 * DAY_MS))
PROVIDERS: tuple[str, ...] = ("claude", "codex", "opencode")
PRICE_PROVIDER = {"claude": "anthropic", "codex": "openai"}
# Önbellekten okunan giriş ~onda birine, önbelleğe yazılan ~1,25 katına fiyatlanır (sohbet/adapters.py ile aynı).
# Ajan oturumunda girişin çoğu önbellekten gelir: hepsini tam fiyattan saymak tahmini birkaç kat şişirir.
CACHE_READ_RATE = 0.1
CACHE_WRITE_RATE = 1.25


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    try:
        if not math.isfinite(value) or value < 0:
            return 0
        return int(min(value, MAX_FIELD))
    except (OverflowError, ValueError):
        return 0


def _money(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value) or value < 0:
            return None
        return float(min(value, 1e9))
    except (OverflowError, ValueError):
        return None


def _ms(value: Any) -> int | None:
    """Mil disküzenli sayısal zaman damgası (10^11 ≤ x < 10^14); değilse None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value):
            return None
        v = int(value)
    except (OverflowError, ValueError):
        return None
    return v if 10 ** 11 <= v < 10 ** 14 else None


def iso_ms(value: Any) -> int | None:
    """ISO-8601 zaman damgası → ms; saat dilimi yoksa/geçersizse None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    try:
        ms = int(dt.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return None
    return ms if 0 <= ms < 10 ** 14 else None


@dataclass(frozen=True)
class UsageEvent:
    ts: int
    provider: str
    tokens_in: int
    tokens_out: int
    model: str = ""
    model_provider: str = ""
    cost_override: float | None = None
    dedupe_key: str = ""
    billed_in: float | None = None  # fiyatlanan giriş (önbellek ağırlıklı); None = tokens_in


def _billed(plain: int, read: int, written: int = 0) -> float:
    return plain + read * CACHE_READ_RATE + written * CACHE_WRITE_RATE


def parse_claude_line(line: str, vault_name: str = "") -> UsageEvent | None:
    """Claude Code JSONL satırından yalnız `message.usage` + zaman + model çıkarır."""
    if '"usage"' not in line:
        return None
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("type") != "assistant":
        return None
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        return None
    ts = iso_ms(obj.get("timestamp"))
    if ts is None:
        return None
    cwd = obj.get("cwd")
    if isinstance(cwd, str) and cwd and is_private_cwd(cwd, vault_name):
        return None
    plain, written, read = (_count(usage.get(k)) for k in
                            ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    tin = plain + written + read
    tout = _count(usage.get("output_tokens"))
    if tin == 0 and tout == 0:
        return None
    model = msg.get("model") if isinstance(msg.get("model"), str) else ""
    rid = obj.get("requestId") if isinstance(obj.get("requestId"), str) else ""
    mid = msg.get("id") if isinstance(msg.get("id"), str) else ""
    key = rid or mid or (obj.get("uuid") if isinstance(obj.get("uuid"), str) else "")
    return UsageEvent(ts, "claude", tin, tout, model[:120], "anthropic", dedupe_key=key[:200],
                      billed_in=_billed(plain, read, written))


class CodexParser:
    """Codex rollout JSONL: `session_meta` (cwd), `turn_context` (model), `event_msg`/`token_count` (tokenlar).
    `last_token_usage` varsa onu, yoksa `total_token_usage` farkını kullanır; özel cwd görülürse dosya atlanır."""

    def __init__(self, vault_name: str = "") -> None:
        self.vault_name = vault_name
        self.model = ""
        self.last_total: tuple[int, int] | None = None
        self.last_cached = 0
        self.last_info: str | None = None
        self.private = False

    def line(self, raw: str) -> UsageEvent | None:
        if self.private:
            return None
        if not any(k in raw for k in ('"session_meta"', '"turn_context"', '"token_count"')):
            return None
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            return None
        if not isinstance(obj, dict):
            return None
        kind, payload = obj.get("type"), obj.get("payload")
        if not isinstance(payload, dict):
            return None
        if kind == "session_meta":
            cwd = payload.get("cwd")
            if isinstance(cwd, str) and cwd and is_private_cwd(cwd, self.vault_name):
                self.private = True
            return None
        if kind == "turn_context":
            model = payload.get("model")
            if isinstance(model, str) and model:
                self.model = model[:120]
            return None
        if kind != "event_msg" or payload.get("type") != "token_count":
            return None
        info = payload.get("info") if isinstance(payload.get("info"), dict) else payload
        last = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
        total = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
        now_total = (_count(total.get("input_tokens")), _count(total.get("output_tokens"))) if total else None
        # Codex aynı `token_count` olayını (ör. yalnız hız sınırı güncellenince) aynı `info` ile yeniden yazar;
        # her tekrarı yeni istek saymak Codex kullanımını kabaca ikiye katlıyordu. Toplam değişmediyse ya da
        # (toplam yoksa) `info` bir öncekinin aynısıysa olay atlanır.
        try:
            imza = json.dumps(info, sort_keys=True, default=str)
        except (TypeError, ValueError, RecursionError):
            imza = None
        tekrar = (now_total == self.last_total) if now_total is not None else (imza is not None and imza == self.last_info)
        self.last_info = imza
        if tekrar:
            return None
        total_cached = _count(total.get("cached_input_tokens")) if total else 0
        if last is not None:
            tin, tout = _count(last.get("input_tokens")), _count(last.get("output_tokens"))
            cached = _count(last.get("cached_input_tokens"))
        else:
            if now_total is None:
                return None
            prev = self.last_total or (0, 0)
            tin, tout = max(0, now_total[0] - prev[0]), max(0, now_total[1] - prev[1])
            cached = max(0, total_cached - self.last_cached)
        if now_total is not None:
            self.last_total, self.last_cached = now_total, total_cached
        if tin == 0 and tout == 0:
            return None
        ts = iso_ms(obj.get("timestamp")) or iso_ms(payload.get("timestamp"))
        if ts is None:
            return None
        # Çatallanan (fork) oturum, üst oturumun geçmişini özgün zaman damgalarıyla yeni dosyaya kopyalar; aynı
        # olay iki dosyada sayılmasın diye zaman + birikimli toplam + tur tokenlarından dosyalar arası anahtar.
        key = f"{ts}:{now_total or ''}:{tin}:{tout}"
        cached = min(cached, tin)  # OpenAI'de önbellek okuması girişin içindedir
        return UsageEvent(ts, "codex", tin, tout, self.model, "openai", dedupe_key=key,
                          billed_in=_billed(tin - cached, cached))


def parse_opencode_data(data: Any, time_created: Any) -> UsageEvent | None:
    """OpenCode `session_message.data` (assistant) → token/maliyet/zaman; içerik alanlarına bakılmaz."""
    if not isinstance(data, dict):
        return None
    tok = data.get("tokens")
    if not isinstance(tok, dict):
        return None
    cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
    plain, read, written = _count(tok.get("input")), _count(cache.get("read")), _count(cache.get("write"))
    tin = plain + read + written
    tout = _count(tok.get("output"))
    if tin == 0 and tout == 0:
        return None
    tm = data.get("time") if isinstance(data.get("time"), dict) else {}
    ts = _ms(tm.get("created")) or _ms(time_created)
    if ts is None:
        return None
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    mid = model.get("id") if isinstance(model.get("id"), str) else ""
    prov = model.get("providerID") if isinstance(model.get("providerID"), str) else ""
    return UsageEvent(ts, "opencode", tin, tout, mid[:120], prov[:80], _money(data.get("cost")),
                      billed_in=_billed(plain, read, written))


def _opencode_db_gate(path: Path, vault_name: str) -> tuple[bool, bool]:
    """DB ve TÜM ata dizinleri (kök dahil) açılmadan önce: (ok, izinli). Özel yol sessizce dışlanır (ok=True),
    herhangi bir ata symlink/junction/reparse ise reddedilir (ok=False)."""
    try:
        chain = (path, *path.parents)
        if any(is_private_cwd(str(p), vault_name) for p in chain):
            return True, False
        if any(is_reparse_or_link(p) for p in chain):
            return False, False
    except (OSError, ValueError):
        return False, False
    return True, True


def scan_opencode_db(path: Path, since_ms: int, now_ms: int, vault_name: str = "") -> tuple[list[UsageEvent], bool]:
    """Salt-okunur SQLite taraması. Dönen `ok=False` ise kaynak okunamadı (dosya kilitli/bozuk/şema tanınmıyor)."""
    ok, allowed = _opencode_db_gate(path, vault_name)
    if not allowed:
        return [], ok
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return [], False
    try:
        conn.execute("PRAGMA busy_timeout=500")
        try:
            rows = conn.execute(
                "SELECT m.data, m.time_created, s.directory FROM session_message m "
                "LEFT JOIN session_v2 s ON s.id = m.session_id "
                "WHERE m.type = 'assistant' AND m.time_created >= ? AND m.data LIKE '%\"tokens\"%'",
                (since_ms,)).fetchall()
        except sqlite3.Error:
            try:
                rows = conn.execute(
                    "SELECT data, time_created, NULL FROM session_message "
                    "WHERE type = 'assistant' AND time_created >= ? AND data LIKE '%\"tokens\"%'",
                    (since_ms,)).fetchall()
            except sqlite3.Error:
                return [], False
    finally:
        conn.close()
    out: list[UsageEvent] = []
    for data_raw, created, directory in rows:
        # Fail-closed: dizini bilinmeyen (eski şema / eşleşmeyen oturum) satır sayılmaz
        if not isinstance(directory, str) or not directory or is_private_cwd(directory, vault_name):
            continue
        try:
            created_ms = int(created)
        except (OverflowError, ValueError, TypeError):
            continue  # inf/NaN/taşan zaman damgası satırı atlanır
        try:
            data = json.loads(data_raw) if isinstance(data_raw, str) else None
        except (ValueError, RecursionError):
            continue
        ev = parse_opencode_data(data, created_ms)
        if ev is None or ev.ts < since_ms or ev.ts > now_ms + MAX_AHEAD_MS:
            continue
        out.append(ev)
    return out, True


@dataclass
class _JsonlState:
    provider: str
    sig: tuple[int, int] | None = None
    offset: int = 0
    pending: bytes = b""
    events: list[UsageEvent] = field(default_factory=list)
    parser: CodexParser | None = None
    private: bool = False


@dataclass
class _DbState:
    sig: tuple[int, int, int, int] | None = None
    events: list[UsageEvent] = field(default_factory=list)
    ok: bool = True


def _clean_price_map(root: Path | None) -> dict[str, dict[str, tuple[float, float]]]:
    if root is None:
        return {}
    try:
        return api_accounts.load_prices(root)
    except Exception:  # fiyat tablosu bozuk/okunamazsa maliyet bilinmiyor kalır
        return {}


def estimate_cost(prices: dict[str, dict[str, tuple[float, float]]], model: str, hint: str,
                  tokens_in: float, tokens_out: int) -> float | None:
    """Fiyat tablosundan tahmin (USD). Model bulunamazsa None; uydurulmaz."""
    if not model or not prices:
        return None
    candidates = [hint, PRICE_PROVIDER.get(hint, ""), "anthropic", "openai", "gemini", "openrouter",
                  "deepseek", "groq", "mistral"]
    seen: set[str] = set()
    for prov in candidates:
        if not prov or prov in seen:
            continue
        seen.add(prov)
        pair = api_accounts.price_for(prices, prov, model)
        if pair is not None:
            return (tokens_in * pair[0] + tokens_out * pair[1]) / 1_000_000
    for prov in sorted(prices):
        if prov in seen:
            continue
        pair = api_accounts.price_for(prices, prov, model)
        if pair is not None:
            return (tokens_in * pair[0] + tokens_out * pair[1]) / 1_000_000
    return None


def _dedupe(events: Iterable[UsageEvent]) -> list[UsageEvent]:
    plain: list[UsageEvent] = []
    keyed: dict[tuple[str, str], UsageEvent] = {}
    for ev in events:
        if not ev.dedupe_key:
            plain.append(ev)
            continue
        k = (ev.provider, ev.dedupe_key)
        old = keyed.get(k)
        if old is None or (ev.tokens_in + ev.tokens_out) > (old.tokens_in + old.tokens_out):
            keyed[k] = ev
    return plain + list(keyed.values())


class LocalUsageCollector:
    """Kaynakları artımlı okur; pencere toplamlarını normalize `LocalUsage` satırlarına çevirir."""

    def __init__(self, home: Path | None = None, accounts: Iterable[Any] = (), root: Path | None = None,
                 now_fn: Callable[[], int] = lambda: int(time.time() * 1000), vault_name: str = "") -> None:
        self.home = home if home is not None else Path(os.environ.get("USERPROFILE") or Path.home())
        self.accounts = tuple(accounts)
        self.root = root
        self.now_fn = now_fn
        self.vault_name = vault_name
        self._jsonl: dict[str, _JsonlState] = {}
        self._dbs: dict[str, _DbState] = {}
        self._lock = threading.RLock()

    # --- kökler ---

    def _env(self, acc: Any) -> dict[str, str]:
        raw = getattr(acc, "env", None) or {}
        return {str(k).upper(): str(v) for k, v in raw.items() if isinstance(v, str) and v}

    def _expand(self, raw: str) -> Path:
        home = str(self.home)
        s = raw
        for tok in ("%USERPROFILE%", "%HOME%", "${USERPROFILE}", "${HOME}", "$USERPROFILE", "$HOME"):
            s = s.replace(tok, home)
        if s.startswith("~"):
            s = home + s[1:]
        p = Path(os.path.expandvars(s))
        return p if p.is_absolute() else self.home / p

    def claude_roots(self) -> list[Path]:
        roots: list[Path] = [self.home / ".claude" / "projects"]
        for acc in self.accounts:
            if getattr(acc, "tool", None) == "claude":
                env_dir = self._env(acc).get("CLAUDE_CONFIG_DIR")
                d = self._expand(env_dir) if env_dir else claude_config_dir(acc, self.home)
                roots.append(d / "projects")
        return _uniq_paths(roots)

    def codex_roots(self) -> list[Path]:
        homes: list[Path] = [self.home / ".codex"]
        for acc in self.accounts:
            if getattr(acc, "tool", None) == "codex":
                env_dir = self._env(acc).get("CODEX_HOME")
                homes.append(self._expand(env_dir) if env_dir else codex_home(acc, self.home))
        # Arşivlenen oturum archived_sessions/ altına taşınır; harcadığı token pencereden düşmemeli
        return _uniq_paths([d / ad for d in homes for ad in ("sessions", "archived_sessions")])

    def opencode_dbs(self) -> list[Path]:
        dbs: list[Path] = [self.home / ".local" / "share" / "opencode" / "opencode.db"]
        for acc in self.accounts:
            if getattr(acc, "tool", None) == "opencode":
                env = self._env(acc)
                data_home = self._expand(env["XDG_DATA_HOME"]) if env.get("XDG_DATA_HOME") else \
                    self.home / ".local" / "share"
                dbs.append(data_home / "opencode" / "opencode.db")
        return _uniq_paths(dbs)

    # --- tarama ---

    def scan(self) -> tuple[list[p.LocalUsage], str | None]:
        """Tüm kaynakları artımlı tarar; (normalize satırlar, dürüst not) döner."""
        with self._lock:
            now = int(self.now_fn())
            cutoff = now - RETENTION_MS
            errors: set[str] = set()
            found_source = False
            seen_jsonl: set[str] = set()
            for provider, roots in (("claude", self.claude_roots()), ("codex", self.codex_roots())):
                for root in roots:
                    if not root.is_dir():
                        continue
                    found_source = True
                    for path in _walk_jsonl(root, self.vault_name):
                        key = os.path.normcase(str(path))
                        seen_jsonl.add(key)
                        st = self._jsonl.get(key)
                        if st is None:
                            st = _JsonlState(provider=provider)
                            self._jsonl[key] = st
                        try:
                            self._scan_jsonl(path, st, now, cutoff)
                        except OSError:
                            errors.add(provider)
                for key in [k for k, v in self._jsonl.items() if v.provider == provider and k not in seen_jsonl]:
                    self._jsonl.pop(key, None)
            seen_dbs: set[str] = set()
            for db in self.opencode_dbs():
                if not db.is_file():
                    continue
                found_source = True
                key = os.path.normcase(str(db))
                seen_dbs.add(key)
                st = self._dbs.setdefault(key, _DbState())
                try:
                    sig = _db_sig(db)
                except OSError:
                    errors.add("opencode")
                    continue
                if st.sig == sig:
                    if not st.ok:
                        errors.add("opencode")
                    continue
                events, ok = scan_opencode_db(db, cutoff, now, self.vault_name)
                st.sig, st.events, st.ok = sig, events, ok
                if not ok:
                    errors.add("opencode")
            for key in [k for k in self._dbs if k not in seen_dbs]:
                self._dbs.pop(key, None)
            for st in self._jsonl.values():
                st.events = [e for e in st.events if e.ts >= cutoff]
            for st in self._dbs.values():
                st.events = [e for e in st.events if e.ts >= cutoff]

            events: list[UsageEvent] = []
            for st in self._jsonl.values():
                if not st.private:
                    events.extend(st.events)
            for st in self._dbs.values():
                events.extend(st.events)
            events = [e for e in _dedupe(events) if cutoff <= e.ts <= now + MAX_AHEAD_MS]
            rows = self._aggregate(events, now)
            if rows:
                note = None if not errors else f"bazı yerel kaynaklar okunamadı: {', '.join(sorted(errors))}"
            elif not found_source:
                note = "yerel kullanım kaynağı yok (Claude/Codex/OpenCode dizinleri bulunamadı)"
            elif errors and not any(st.events for st in self._jsonl.values()) and not any(st.events for st in self._dbs.values()):
                note = f"yerel kullanım kaynakları okunamadı: {', '.join(sorted(errors))}"
            else:
                note = "son 30 günde yerel kullanım kaydı yok"
            return rows, note

    def _scan_jsonl(self, path: Path, st: _JsonlState, now: int, cutoff: int) -> None:
        info = path.stat()
        if info.st_size > MAX_FILE_BYTES:
            return
        if info.st_mtime * 1000 < cutoff:
            return
        sig = (info.st_mtime_ns, info.st_size)
        if st.sig == sig:
            return
        if st.sig is not None and (info.st_size <= st.offset):
            # dosya kısaldı ya da aynı boyutta yeniden yazıldı: baştan ve dosyaya ait eski olaylar olmadan
            st.offset, st.pending, st.events, st.private = 0, b"", [], False
            if st.parser is not None:
                st.parser = CodexParser(self.vault_name)
        if st.sig is None and st.parser is None and st.provider == "codex":
            st.parser = CodexParser(self.vault_name)
        with open(path, "rb") as f:
            f.seek(st.offset)
            chunk = f.read(MAX_FILE_BYTES + 1)
            end_pos = f.tell()
        data = st.pending + chunk
        parts = data.split(b"\n")
        st.pending = parts.pop()
        # Yarım satır `pending`te tutulur ve sonraki okuma ONDAN SONRASINDAN başlar: eskiden ofset yarım satırın
        # başına geri alınıyordu; aynı baytlar hem yeniden okunup hem önüne ekleniyor, satır bozulup sayılmıyordu.
        st.offset = end_pos
        st.sig = sig
        if st.private:
            return
        for raw in parts:
            if not raw.strip():
                continue
            line = raw.decode("utf-8", errors="replace")
            if st.provider == "claude":
                ev = parse_claude_line(line, self.vault_name)
            else:
                if st.parser is None:
                    st.parser = CodexParser(self.vault_name)
                ev = st.parser.line(line)
                if st.parser.private:
                    st.private, st.events = True, []
                    return
            if ev is not None and cutoff <= ev.ts <= now + MAX_AHEAD_MS:
                st.events.append(ev)

    def _aggregate(self, events: list[UsageEvent], now: int) -> list[p.LocalUsage]:
        prices = _clean_price_map(self.root)
        priced: list[tuple[UsageEvent, float | None]] = []
        for ev in events:
            est = estimate_cost(prices, ev.model, ev.model_provider or PRICE_PROVIDER.get(ev.provider, ""),
                                ev.tokens_in if ev.billed_in is None else ev.billed_in, ev.tokens_out)
            if est is None:
                est = ev.cost_override
            priced.append((ev, est))
        out: list[p.LocalUsage] = []
        per_window: dict[str, dict[str, tuple[int, int, int, float | None, bool, int]]] = {}
        for win, span in WINDOWS:
            start = now - span
            agg: dict[str, list[Any]] = {}
            for ev, cost in priced:
                if ev.ts < start or ev.ts > now + MAX_AHEAD_MS:
                    continue
                cur = agg.setdefault(ev.provider, [0, 0, 0.0, True, 0])
                cur[0] += ev.tokens_in
                cur[1] += ev.tokens_out
                if cost is None:
                    cur[3] = False
                else:
                    cur[2] += cost
                cur[4] = max(cur[4], ev.ts)
            total = sum(a[0] + a[1] for a in agg.values())
            for prov in PROVIDERS:
                if prov not in agg:
                    continue
                tin, tout, cost_sum, all_priced, latest = agg[prov]
                if tin + tout == 0:
                    continue
                pct = round((tin + tout) / total * 100.0, 1) if total > 0 else None
                cost_val = round(cost_sum, 6) if all_priced else None
                out.append(p.LocalUsage(
                    provider=prov, window=win, pct=pct, cost_usd=cost_val,
                    tokens_in=tin, tokens_out=tout, certainty="measured", cost_certainty="estimated",
                    measured_at=latest))
        return out


def _uniq_paths(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        try:
            key = os.path.normcase(os.path.realpath(p))
        except (OSError, ValueError):
            key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _walk_jsonl(root: Path, vault_name: str) -> Iterable[Path]:
    try:
        if root.is_symlink() or (getattr(root, "is_junction", None) and root.is_junction()):
            return
    except OSError:
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept: list[str] = []
        for d in sorted(dirnames):
            if is_closed_dir_name(d) or d.startswith("."):
                continue
            full = str(Path(dirpath) / d)
            if is_private(full, vault_name) or is_private(d, vault_name):
                continue
            p = Path(dirpath) / d
            try:
                if p.is_symlink() or (getattr(p, "is_junction", None) and p.is_junction()):
                    continue
            except OSError:
                continue
            kept.append(d)
        dirnames[:] = kept
        for name in sorted(filenames):
            if name.startswith(".") or not name.lower().endswith(".jsonl"):
                continue
            p = Path(dirpath) / name
            if is_private(str(p), vault_name):
                continue
            try:
                if p.is_symlink():
                    continue
            except OSError:
                continue
            yield p


def _db_sig(path: Path) -> tuple[int, int, int, int]:
    st = path.stat()
    wal = Path(str(path) + "-wal")
    try:
        ws = wal.stat()
        return (st.st_mtime_ns, st.st_size, ws.st_mtime_ns, ws.st_size)
    except OSError:
        return (st.st_mtime_ns, st.st_size, 0, 0)
