"""0.5.0 gözlemlenebilirlik: kalıcı tanılama olayları, komut süreleri, hata raporları, dışa aktarma.

Veri kaynağı SQLite `diagnostic_events` (migration 0013). Kayıtlar yalnız üst veridir: komut adı, süre, ok,
hata sınıfı, kısa mesaj (sır süzgecinden geçer). İstek gövdesi/argümanı, sayfa metni, not/vault içeriği, token/şifre
yazılmaz. Aynı olay saniyede çok kez gelirse tekilleştirilir ve bastırılan sayısı sonraki kayda eklenir.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import queue
import re
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import auth
from . import protocol as p
from .loglama import kes_utf8, kes_utf8_son, maskele, now_ms

LOG = logging.getLogger("masa.diag")
_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_PROCESS_START = time.monotonic()
_HANDLER_LOCAL = threading.local()
# URL sorgu/fragment (düz ? # ve URL-kodlu %3F %23) ve `?auth=...&uid=...` gibi bağımsız sorgu parçaları.
_URL_Q_RE = re.compile(r"(?i)(https?://[^\s\"'<>]+?)(?:[?#]|%3f|%23)[^\s\"'<>]*")
_QPARAM_RE = re.compile(r"(?i)(?:[?#]|%3f|%23)[A-Za-z0-9_%.-]+(?:=|%3d)[^\s\"'<>]*")
# Önekli sır adları (`DB_PASSWORD=...`, `"cloud-access-key": "..."`): ortak süzgeç yalnız öneksiz anahtarı tanır.
_PREFIXED_SECRET_RE = re.compile(
    r"""(?i)(?<![A-Za-z0-9_-])((?:[A-Za-z0-9]+[_-])+(?:password|passwd|pwd|passphrase|secret|token|"""
    r"""api[_-]?key|access[_-]?key|private[_-]?key)(?:\\?["'])?\s*[:=]\s*)"""
    r"""(?:(?P<q>\\?["'])(?:(?!(?P=q))(?:\\.|[^\\\r\n]|\\))*|[^\s,;"'{}]+)""")
_LIKE_ESCAPE = str.maketrans({"\\": "\\\\", "%": "\\%", "_": "\\_"})
MAX_DIAG_ROWS = 20_000  # tablo satır kotası (aşılınca en eski satırlar budanır)
MAX_RATE_KEYS = 4096  # rate sözlüğü sert tavanı (aşılınca en eski pencereler toplu çıkarılır)
RATE_EVICT_BATCH = 1024  # tavanda toplu tahliye hedefi: MAX_RATE_KEYS - RATE_EVICT_BATCH
COMMAND_WINDOW_MS = 24 * 3600 * 1000  # stats komut penceresi: son 24 saat
COMMAND_ROW_LIMIT = 5000  # stats komut penceresi: en çok son 5000 komut
DETAIL_LIMIT_BYTES = 8000
TRACE_LIMIT_BYTES = 4000
_LOG_QUEUE_MAX = 4096
_LOG_STOP = object()


def note_process_start(mono: float | None = None) -> None:
    """Daemon açılış anı (monotonic); startup_ms bunun üzerinden hesaplanır."""
    global _PROCESS_START
    _PROCESS_START = mono if mono is not None else time.monotonic()


def process_start() -> float:
    return _PROCESS_START


def _strip_url_queries(text: str) -> str:
    text = _URL_Q_RE.sub(r"\1", text)
    return _QPARAM_RE.sub("", text)


def _mask_prefixed(text: str) -> str:
    return _PREFIXED_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group('q') or ''}***", text)


def _percentile(sorted_vals: list[int], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    idx = max(0, min(n - 1, int((pct / 100.0) * n + 0.999999) - 1))
    return float(sorted_vals[idx])


def _safe_detail(raw: Any, *, mask: Callable[[str], str], limit: int = DETAIL_LIMIT_BYTES) -> dict[str, Any]:
    """detail_json yalnız ilkel değerlerden oluşan, sınırlı boyutta, maskelenmiş bir sözlüktür.
    Maskeleme ÖNCE yapılır; traceback/stack için SON kısmı koruyan kesme uygulanır (asıl hata satırı kalsın)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in list(raw.items())[:24]:
        key = str(k)[:40]
        if isinstance(v, str):
            masked = mask(v)  # sınırsız maskele; kırpma sonra
            if key in ("traceback", "stack"):
                out[key] = kes_utf8_son(masked, TRACE_LIMIT_BYTES)
            else:
                out[key] = kes_utf8(masked, 1500)
        elif isinstance(v, bool) or v is None or isinstance(v, int):
            out[key] = v
        elif isinstance(v, float):
            out[key] = v if v == v and abs(v) != float("inf") else 0.0
        else:
            out[key] = kes_utf8(mask(str(v)), 500)

    def size() -> int:
        return len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if size() > limit:
        for key in sorted(out, key=lambda k: len(str(out[k])), reverse=True):
            if key not in ("traceback", "stack") and isinstance(out[key], str) and len(out[key]) > 160:
                out[key] = kes_utf8(out[key], 160) + "…"
            if size() <= limit:
                break
    if size() > limit:
        for key in ("traceback", "stack"):
            if key not in out or not isinstance(out[key], str):
                continue
            other = sum(len(json.dumps({k: v}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                        for k, v in out.items() if k != key)
            room = max(200, limit - other - 8)
            out[key] = kes_utf8_son(out[key], room)
            if size() <= limit:
                break
    while size() > limit and len(out) > 1:
        # son çare: traceback/stack dışındaki en büyük alanı düşür
        victims = [k for k in out if k not in ("traceback", "stack")] or list(out)
        out.pop(max(victims, key=lambda k: len(str(out[k]))))
    return out


class Diagnostics:
    """Tanılama servisi: kayıt, sorgu, istatistik, rapor, dışa aktarma, temizleme, saklama."""

    def __init__(self, db: Any, cfg: Any, logs_dir: Path, *, hub: Any = None) -> None:
        self.db, self.cfg, self.logs_dir, self.hub = db, cfg, Path(logs_dir), hub
        self.started_mono = time.monotonic()
        self.startup_ms = 0
        self._rate: dict[tuple[str, str, str], list[float]] = {}
        self._rate_lock = threading.Lock()  # olay döngüsü + DiagLogHandler işçi thread'leri
        self._last_prune = 0.0
        self.slow_ms = int(getattr(cfg.log, "slow_ms", 500))
        self.retention_days = int(getattr(cfg.log, "days", 14))
        self.max_rows = MAX_DIAG_ROWS
        self._written_rows = self._count_rows()
        # Günlük köprüsü tek yazıcı iş parçacığına kuyruklar: log çağrısı asla SQLite beklemez.
        self._log_q: queue.Queue = queue.Queue(maxsize=_LOG_QUEUE_MAX)
        self._log_cond = threading.Condition()
        self._log_pending = 0
        self._log_thread: threading.Thread | None = threading.Thread(
            target=self._log_loop, name="diag-log", daemon=True)
        self._log_thread.start()

    def enqueue_log(self, level: str, category: str, name: str, *, message: str = "",
                    duration_ms: int | None = None, ok: bool = True, error_class: str | None = None,
                    detail: dict[str, Any] | None = None, rate_limit: int = 10) -> bool:
        payload = {
            "level": level, "category": category, "name": name, "message": message,
            "duration_ms": duration_ms, "ok": ok, "error_class": error_class,
            "detail": detail, "rate_limit": rate_limit,
        }
        with self._log_cond:
            try:
                self._log_q.put_nowait(payload)
            except queue.Full:
                return False
            self._log_pending += 1
        return True

    def _log_loop(self) -> None:
        while True:
            item = self._log_q.get()
            if item is _LOG_STOP:
                return
            try:
                self.record(**item)
            except Exception:  # noqa: BLE001 - günlük aktarımı asla uygulamayı düşürmez
                pass
            finally:
                with self._log_cond:
                    self._log_pending = max(0, self._log_pending - 1)
                    self._log_cond.notify_all()

    def flush(self, timeout: float = 2.0) -> None:
        """Kuyruğa alınmış günlük kayıtlarının yazılmasını bekler (sorgu/tanılama tutarlılığı)."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._log_cond:
            while self._log_pending > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._log_cond.wait(remaining)

    def close(self, timeout: float = 2.0) -> None:
        t = self._log_thread
        if t is None or not t.is_alive():
            return
        try:
            self._log_q.put_nowait(_LOG_STOP)
        except queue.Full:
            return
        t.join(timeout)
        if not t.is_alive():
            self._log_thread = None

    # --- ortak ---

    def _count_rows(self) -> int:
        if self.db is None:
            return 0
        try:
            return int(self.db.with_conn(
                lambda c: c.execute("SELECT COUNT(*) FROM diagnostic_events").fetchone()[0], write=False))
        except Exception:  # noqa: BLE001 - tablo yoksa/güvenli kipte kota sıfırdan sayılır
            return 0

    def _secrets(self) -> tuple[str, ...]:
        vals: list[str] = []
        if self.hub is not None:
            for name in ("token", "read_token"):
                v = getattr(self.hub, name, None)
                if isinstance(v, str) and v:
                    vals.append(v)
        return tuple(vals)

    def _mask_raw(self, text: str) -> str:
        """Sınırsız maskeleme (kirpma çağıranın sorumluluğunda; önce maskele, sonra kes)."""
        return _mask_prefixed(maskele(str(text), secrets=self._secrets(),
                                      vault_root=getattr(self.cfg, "vault_root", None)))

    def clean(self, text: str, limit: int = 1000) -> str:
        """Önce maskele, SONRA UTF-8 bayt sınırına göre kes (çok baytlı karakter bölünmez)."""
        return kes_utf8(self._mask_raw(text), limit)

    def _prune_rate_locked(self, now_s: float) -> None:
        """Yalnız süresi dolan pencereleri siler; aktif sayaçlar korunur (tümünü sıfırlama yok)."""
        for k, st in list(self._rate.items()):
            win_s = float(st[3]) if len(st) > 3 else 1.0
            last_s = float(st[4]) if len(st) > 4 else 0.0
            if now_s - last_s > max(win_s, 0.05) * 2.0:
                self._rate.pop(k, None)

    def _prune_rate(self, now_s: float) -> None:
        with self._rate_lock:
            self._prune_rate_locked(now_s)

    def _evict_rate_locked(self, now_s: float) -> None:
        """Sert tavan: önce süresi dolanlar; hâlâ tavandaysa en eski `last_s` kayıtlarını toplu çıkar."""
        self._prune_rate_locked(now_s)
        if len(self._rate) < MAX_RATE_KEYS:
            return
        target = MAX_RATE_KEYS - RATE_EVICT_BATCH
        items = sorted(self._rate.items(), key=lambda kv: float(kv[1][4]) if len(kv[1]) > 4 else 0.0)
        remove_n = max(1, len(self._rate) - target)
        for k, _ in items[:remove_n]:
            self._rate.pop(k, None)

    def _allow(self, key: tuple[str, str, str], limit: int, now_s: float, window_s: float = 1.0) -> tuple[bool, int]:
        """Kayan olmayan sabit pencere: aynı anahtar pencerede en çok `limit` kez yazılır, fazlası sayılır.
        Pencere dönünce ilk yazılan kayda önceki pencerede bastırılan sayısı eklenir. Sözlük `MAX_RATE_KEYS`
        ile sınırlıdır; tavan aşılınca seyrek olarak toplu tahliye yapılır (O(N^2) tarama yok)."""
        win = int(now_s // max(0.05, window_s))
        with self._rate_lock:
            st = self._rate.get(key)
            if st is None:
                if len(self._rate) >= MAX_RATE_KEYS:
                    self._evict_rate_locked(now_s)
                self._rate[key] = [float(win), 1.0, 0.0, float(window_s), float(now_s)]
                return True, 0
            st[4] = float(now_s)
            if len(st) < 5:
                st.extend([float(window_s), float(now_s)])
            if int(st[0]) == win:
                if st[1] < limit:
                    st[1] += 1
                    return True, 0
                st[2] += 1
                return False, 0
            suppressed = int(st[2])
            self._rate[key] = [float(win), 1.0, 0.0, float(window_s), float(now_s)]
            return True, suppressed

    def record(self, level: str, category: str, name: str, *, message: str = "",
               duration_ms: int | None = None, ok: bool = True, error_class: str | None = None,
               detail: dict[str, Any] | None = None, ts: int | None = None,
               rate_limit: int = 20, window_s: float = 1.0) -> int | None:
        """Tanılama olayı kaydeder. Rate limit aşılırsa None. DB yoksa/hata olursa 0 (olay üretildi sayılır)."""
        lvl = level.upper() if isinstance(level, str) and level.upper() in _LEVELS else "INFO"
        now = int(ts) if ts is not None else now_ms()
        cat, nm = str(category)[:64], str(name)[:120]
        allowed, suppressed = self._allow((lvl, cat, nm), rate_limit, now / 1000.0, window_s)
        if not allowed:
            return None
        msg = self.clean(message, 1000)  # maskele ÖNCE, bayt kesme SONRA
        detail_clean = _safe_detail(detail, mask=self._mask_raw)
        if suppressed > 0:
            detail_clean["suppressed"] = int(suppressed)
            suffix = f" (+{suppressed} tekrar)" if msg else f"{suppressed} tekrar birleştirildi"
            msg = kes_utf8(msg + suffix if msg else suffix, 1000)
        err = self.clean(error_class, 120) if error_class else None
        if self.db is None:
            row_id: int | None = 0
        else:
            row_id = self.db.add_diag_event(ts=now, level=lvl, category=cat, name=nm,
                                            duration_ms=int(duration_ms) if duration_ms is not None else None,
                                            ok=bool(ok), error_class=err, message=msg,
                                            detail=detail_clean, retention=self.retention_days)
            if row_id:
                self._written_rows += 1
                if self._written_rows > self.max_rows:
                    excess = self._written_rows - self.max_rows
                    try:
                        self.db.trim_diag_oldest(excess)
                    except Exception:  # noqa: BLE001 - kota temizliği tanılamayı düşürmez
                        pass
                    self._written_rows = self.max_rows
        if self._last_prune == 0.0:
            self._last_prune = time.monotonic()
            self.prune(now_ms=now)
        elif time.monotonic() - self._last_prune > 3600:
            self._last_prune = time.monotonic()
            self.prune(now_ms=now)
        return row_id

    def prune(self, *, now_ms: int | None = None, batch_limit: int = 1000, max_batches: int = 5) -> int:
        """Saklama süresi dolan satırları toplu (her turda en çok `batch_limit`) siler."""
        if self.db is None:
            return 0
        now = int(now_ms) if now_ms is not None else int(time.time() * 1000)
        deleted = 0
        for _ in range(max(1, max_batches)):
            n = self.db.prune_diag(now, batch_limit)
            deleted += n
            if n < batch_limit:
                break
        if deleted:
            self._written_rows = max(0, self._written_rows - deleted)
        return deleted

    def mark_startup(self) -> int:
        self.startup_ms = max(0, int((time.monotonic() - _PROCESS_START) * 1000))
        return self.startup_ms

    # --- satır dönüşümü ---

    @staticmethod
    def _row_to_event(row: tuple) -> p.DiagEvent:
        try:
            detail_raw = json.loads(row[9]) if row[9] else {}
        except (TypeError, ValueError):
            detail_raw = {}
        detail: dict[str, str | int | bool | None] = {}
        if isinstance(detail_raw, dict):
            for k, v in list(detail_raw.items())[:24]:
                if isinstance(v, str):
                    key = str(k)[:40]
                    if key in ("traceback", "stack"):
                        detail[key] = kes_utf8_son(v, TRACE_LIMIT_BYTES)
                    else:
                        detail[key] = kes_utf8(v, 1500)
                elif isinstance(v, bool) or v is None or isinstance(v, int):
                    detail[str(k)[:40]] = v
                else:
                    detail[str(k)[:40]] = kes_utf8(str(v), 200)
        return p.DiagEvent(
            id=int(row[0]), ts=int(row[1]), level=row[2], category=str(row[3] or ""), name=str(row[4] or ""),
            duration_ms=int(row[5]) if row[5] is not None else None, ok=bool(row[6]),
            error_class=(str(row[7])[:120] if row[7] else None), message=str(row[8] or "")[:1000], detail=detail)

    # --- sorgu ---

    def query(self, params: p.DiagQueryParams) -> p.DiagQueryResult:
        self.flush()
        if params.source == "shell":
            return self._query_shell(params)
        where: list[str] = []
        args: list[Any] = []
        if params.level:
            where.append("level = ?")
            args.append(params.level)
        if params.category:
            where.append("category = ?")
            args.append(params.category)
        if params.since is not None:
            where.append("ts >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("ts <= ?")
            args.append(params.until)
        if params.query:
            term = "%" + params.query.translate(_LIKE_ESCAPE) + "%"
            where.append("(message LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\' "
                         "OR error_class LIKE ? ESCAPE '\\')")
            args.extend([term, term, term, term])
        if params.slow_only:
            where.append("duration_ms IS NOT NULL AND duration_ms >= ?")
            args.append(self.slow_ms)
        if params.errors_only:
            where.append("(ok = 0 OR level = 'ERROR')")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        cols = "id, ts, level, category, name, duration_ms, ok, error_class, message, detail_json"

        def _read(conn: Any) -> tuple[int, list[tuple]]:
            total = int(conn.execute(f"SELECT COUNT(*) FROM diagnostic_events{clause}", args).fetchone()[0])
            rows = conn.execute(f"SELECT {cols} FROM diagnostic_events{clause} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                                [*args, params.limit, params.offset]).fetchall()
            return total, rows

        if self.db is None:
            return p.DiagQueryResult(source="events", items=[], total=0, has_more=False)
        total, rows = self.db.with_conn(_read, write=False)
        items = [self._row_to_event(r) for r in rows]
        return p.DiagQueryResult(source="events", items=items, total=total,
                                 has_more=params.offset + len(items) < total)

    def shell_log_lines(self, max_bytes: int = 131072, max_lines: int = 500) -> list[str]:
        path = self.logs_dir / "shell.log"
        try:
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                start = max(0, size - max_bytes)
                fh.seek(start)
                raw = fh.read()
        except OSError:
            return []
        if start > 0:
            # Dosya ortasından başladık: ilk satır yarım olabilir, tamamını at (sekreter ortasında kalmasın).
            cut = raw.find(b"\n")
            if cut < 0:
                return []
            raw = raw[cut + 1:]
        lines = raw.decode("utf-8", errors="replace").splitlines()
        # Savunma katmanı: dosyada eski/kayıtsız sır olsa bile okunan satırlar maskelenir.
        return [self._mask_raw(ln) for ln in lines if ln.strip()][-max_lines:]

    def _shell_events(self) -> list[p.DiagEvent]:
        lines = self.shell_log_lines()
        out: list[p.DiagEvent] = []
        total = len(lines)
        for idx, line in enumerate(lines):
            parts = line.split(" ", 2)
            ts, level, msg = 0, "INFO", line
            if parts and parts[0].isdigit():
                ts = int(parts[0]) * 1000
                if len(parts) >= 3 and parts[1].upper() in _LEVELS:
                    level, msg = parts[1].upper(), parts[2]
                elif len(parts) >= 2:
                    msg = line[len(parts[0]) + 1:]
            clean_msg = self.clean(msg, 1000)
            out.append(p.DiagEvent(id=total - idx, ts=ts, level=level, category="shell", name="shell",
                                   duration_ms=None, ok=(level != "ERROR"), error_class=None,
                                   message=clean_msg, detail={}))
        return out

    def _query_shell(self, params: p.DiagQueryParams) -> p.DiagQueryResult:
        events = list(reversed(self._shell_events()))  # en yeni önce
        term = (params.query or "").casefold()
        filt: list[p.DiagEvent] = []
        for ev in events:
            if params.level and ev.level != params.level:
                continue
            if params.category and params.category != "shell":
                continue
            if params.since is not None and ev.ts < params.since:
                continue
            if params.until is not None and ev.ts > params.until:
                continue
            if params.errors_only and ev.level != "ERROR":
                continue
            if params.slow_only:
                continue  # kabuk satırlarında süre yok
            if term and term not in (ev.message + " " + ev.name).casefold():
                continue
            filt.append(ev)
        total = len(filt)
        items = filt[params.offset:params.offset + params.limit]
        return p.DiagQueryResult(source="shell", items=items, total=total,
                                 has_more=params.offset + len(items) < total)

    # --- istatistik ---

    def stats(self) -> p.DiagStats:
        self.flush()
        cols = "id, ts, level, category, name, duration_ms, ok, error_class, message, detail_json"
        cmd_rows: list[tuple] = []
        slow_rows: list[tuple] = []
        err_rows: list[tuple] = []
        total = errors = warnings = failures = 0
        if self.db is not None:
            now_value = now_ms()
            since = now_value - COMMAND_WINDOW_MS

            def _read(conn: Any) -> tuple:
                counts = conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(level='ERROR'),0), COALESCE(SUM(level='WARNING'),0), "
                    "COALESCE(SUM(ok=0),0) FROM diagnostic_events").fetchone()
                # Komut istatistiği sınırlı pencere: son 24 saat / en çok 5000 satır (sınırsız RAM'e çekme yok).
                cmds = conn.execute("SELECT name, duration_ms, ok FROM diagnostic_events "
                                    "WHERE category='command' AND duration_ms IS NOT NULL AND ts >= ? "
                                    "ORDER BY ts DESC LIMIT ?", (since, COMMAND_ROW_LIMIT)).fetchall()
                # Kısmi indeks: diagnostic_events_slow (duration_ms DESC, ts DESC) WHERE duration_ms IS NOT NULL
                slows = conn.execute(f"SELECT {cols} FROM diagnostic_events WHERE duration_ms IS NOT NULL AND "
                                     "duration_ms >= ? ORDER BY duration_ms DESC, ts DESC LIMIT 10",
                                     (self.slow_ms,)).fetchall()
                errs = conn.execute(f"SELECT {cols} FROM diagnostic_events WHERE level='ERROR' OR ok=0 "
                                    "ORDER BY ts DESC, id DESC LIMIT 10").fetchall()
                return counts, cmds, slows, errs

            counts, cmd_rows, slow_rows, err_rows = self.db.with_conn(_read, write=False)
            total, errors, warnings, failures = (int(x or 0) for x in counts)

        by_cmd: dict[str, list[int]] = {}
        err_by_cmd: dict[str, int] = {}
        for name, dur, ok in cmd_rows:
            by_cmd.setdefault(str(name), []).append(int(dur or 0))
            if not ok:
                err_by_cmd[str(name)] = err_by_cmd.get(str(name), 0) + 1
        command_stats: list[p.DiagCommandStat] = []
        for name, durs in by_cmd.items():
            durs.sort()
            command_stats.append(p.DiagCommandStat(
                name=name[:120], count=len(durs), errors=err_by_cmd.get(name, 0),
                p50_ms=_percentile(durs, 50), p95_ms=_percentile(durs, 95), max_ms=int(durs[-1])))
        command_stats.sort(key=lambda c: (-c.p95_ms, -c.count, c.name))
        command_stats = command_stats[:60]

        files: list[p.DiagFileSize] = []
        logs_bytes = 0
        if self.logs_dir.is_dir():
            for f in sorted(self.logs_dir.iterdir(), key=lambda x: x.name):
                try:
                    if f.is_file():
                        size = f.stat().st_size
                        logs_bytes += size
                        if len(files) < 40:
                            files.append(p.DiagFileSize(name=f.name[:120], bytes=int(size)))
                except OSError:
                    continue
        db_bytes = 0
        data_dir = Path(getattr(self.cfg, "data_dir", Path(".")))
        for suffix in ("", "-wal", "-shm"):
            try:
                db_bytes += (data_dir / f"masa.db{suffix}").stat().st_size
            except OSError:
                pass

        memory_mb, cpu_pct = 0.0, 0.0
        try:
            import psutil  # noqa: PLC0415 - isteğe bağlı ölçüm; yoksa 0 kalır

            proc = psutil.Process()
            memory_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
            cpu_pct = round(max(0.0, float(proc.cpu_percent(interval=None))), 1)
        except Exception:  # noqa: BLE001 - ölçüm hatası tanılamayı düşürmez
            pass
        ws_clients = len(getattr(self.hub, "clients", ()) or ()) if self.hub is not None else 0
        uptime = max(0, int((time.monotonic() - self.started_mono) * 1000))
        level = getattr(self.cfg.log, "level", "INFO")
        return p.DiagStats(
            total=total, errors=errors, warnings=warnings, failures=failures, commands=command_stats,
            slow=[self._row_to_event(r) for r in slow_rows],
            recent_errors=[self._row_to_event(r) for r in err_rows],
            files=files, logs_bytes=logs_bytes, db_bytes=db_bytes,
            startup_ms=int(self.startup_ms or 0), uptime_ms=uptime,
            memory_mb=float(memory_mb), cpu_pct=float(cpu_pct), ws_clients=int(ws_clients),
            retention_days=max(1, int(getattr(self.cfg.log, "days", 14))), slow_ms=max(1, int(self.slow_ms)),
            log_level=level if level in _LEVELS else "INFO", auth=auth.login_stats())

    # --- hata raporu (UI / kabuk) ---

    def report(self, params: p.DiagReportParams) -> p.DiagReportResult:
        level = "ERROR" if params.level == "error" else "WARNING"
        # Bileşenden bağımsız, kaynak (ui/shell) başına global hız sınırı: farklı component'le atlatılamaz.
        now_value = now_ms()
        allowed, _ = self._allow(("REPORT", params.source, "*"), 5, now_value / 1000.0, 1.0)
        if not allowed:
            return p.DiagReportResult(accepted=False, id=None, reason="rate_limited")
        msg = self.clean(_strip_url_queries(params.message), 1000)
        # Maskelemeden kırpma yok; uzunluk/tail kesme _safe_detail'te maskeli metinde yapılır.
        stack = self._mask_raw(_strip_url_queries(params.stack)) if params.stack else ""
        component = self.clean(params.component, 80) if params.component else ""
        name = f"{params.source}:{component or 'genel'}"[:120]
        detail: dict[str, Any] = {"count": int(params.count)}
        if stack:
            detail["stack"] = stack
        rid = self.record(level, "report", name, message=msg, ok=(level != "ERROR"),
                          error_class=("ui_error" if params.source == "ui" else "shell_error"),
                          detail=detail, rate_limit=20, window_s=1.0)
        if rid is None:
            return p.DiagReportResult(accepted=False, id=None, reason="rate_limited")
        return p.DiagReportResult(accepted=True, id=int(rid), reason="")

    # --- dışa aktarma ---

    def _check_out_dir(self, raw: str) -> Path:
        from .araclar import bul  # noqa: PLC0415 - döngüsel içe aktarma olmasın
        from .vault.fs_safety import (  # noqa: PLC0415
            CLOSED_DIRS, _strip_win_final_path, fold_part, inside, is_reparse_or_link,
        )

        raw = raw.strip()
        if not raw or "\x00" in raw:
            raise _control_error("bad_request", "klasör yolu geçersiz")
        # expandvars yok: istemci ortam değişkeni genişletemez; yol aynen değerlendirilir.
        if bul.is_network_path(raw):
            raise _control_error("forbidden_path", "ağ/cihaz yolu olamaz; yerel bir klasör seçin")
        path = Path(raw)
        if not path.is_absolute():
            raise _control_error("bad_request", "hedef klasör tam yol olmalı")
        # resolve() ÖNCESİ her bileşen: eksikse not_found, reparse/junction ise forbidden_path (SMB/UNC teması yok).
        cur = Path(path.anchor) if path.anchor else Path()
        parts = path.parts[1:] if path.anchor else path.parts
        for part in parts:
            cur = cur / part
            if not os.path.lexists(cur):
                raise _control_error("not_found", "klasör bulunamadı")
            if is_reparse_or_link(cur):
                raise _control_error("forbidden_path", "klasör bağlantı/junction olamaz")
        try:
            real = path.resolve(strict=True)
        except OSError:
            raise _control_error("not_found", "klasör bulunamadı") from None
        real = _strip_win_final_path(str(real)) or real
        if bul.is_network_path(str(real)):
            raise _control_error("forbidden_path", "ağ yolu olamaz; yerel bir klasör seçin")
        if not real.is_dir():
            raise _control_error("bad_request", "klasör değil")
        if any(fold_part(part) in CLOSED_DIRS for part in real.parts):
            raise _control_error("forbidden_path", "özel/kapalı klasöre rapor yazılmaz")
        try:
            vault = self.cfg.vault_root.resolve()
            vault = _strip_win_final_path(str(vault)) or vault
        except OSError:
            raise _control_error("forbidden_path", "vault konumu doğrulanamadı") from None
        if inside(real, vault):
            raise _control_error("forbidden_path", "tanılama paketi vault içine yazılmaz; başka bir klasör seçin")
        return real

    def _scrub(self, obj: Any) -> Any:
        if isinstance(obj, str):
            text = _strip_url_queries(obj)
            vault = getattr(self.cfg, "vault_root", None)
            text = self._mask_raw(text)
            for root, mark in ((str(vault or ""), "<vault>"), (os.path.expanduser("~"), "~")):
                if len(root) <= 3:
                    continue
                back = root.replace("/", "\\")
                # OSError iletisi yolu repr ile basar: Windows'ta ters bölüler çifttir ("C:\\Users\\...")
                variants = {root, root.replace("\\", "/"), back, back.replace("\\", "\\\\")}
                for variant in sorted(variants, key=len, reverse=True):
                    text = re.sub(re.escape(variant), mark, text, flags=re.IGNORECASE)
            return text
        if isinstance(obj, dict):
            return {str(k): self._scrub(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self._scrub(v) for v in obj]
        return obj

    def export_report(self, out_dir_raw: str | None = None) -> p.DiagExportResult:
        if out_dir_raw is None or not out_dir_raw.strip():
            out_dir = Path(self.cfg.reports_dir)
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise _control_error("forbidden_path", "rapor klasörü oluşturulamadı") from None
            out_dir = out_dir.resolve()
        else:
            out_dir = self._check_out_dir(out_dir_raw)
        stats = self.stats()
        events: list[p.DiagEvent] = []
        offset = 0
        while len(events) < 500:
            page = self.query(p.DiagQueryParams(limit=200, offset=offset))
            events.extend(page.items)
            if not page.has_more or not page.items:
                break
            offset += len(page.items)
        from . import DAEMON_VERSION  # noqa: PLC0415

        generated = now_ms()
        payload = {
            "report_version": 1,
            "generated_at": generated,
            "app": {"daemon_version": DAEMON_VERSION, "protocol_version": p.PROTOCOL_VERSION},
            "environment": {
                "os": platform.system(), "os_release": platform.release(),
                "machine": platform.machine(), "python": platform.python_version(),
            },
            "log_config": {
                "level": getattr(self.cfg.log, "level", "INFO"), "days": self.retention_days,
                "file_mib": getattr(self.cfg.log, "file_mib", 1),
                "backup_count": getattr(self.cfg.log, "backup_count", 4), "slow_ms": self.slow_ms,
            },
            "stats": stats.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
            "shell_log": [e.model_dump(mode="json") for e in reversed(self._shell_events()[-200:])],
            "note": "Sırlar ve kişisel yollar maskelendi (*** / <vault> / ~).",
        }
        payload = self._scrub(payload)
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        stamp = datetime.fromtimestamp(generated / 1000).strftime("%Y%m%d-%H%M%S")
        final: Path | None = None
        for i in range(1, 100):
            cand = out_dir / (f"teshis-{stamp}.json" if i == 1 else f"teshis-{stamp}-{i}.json")
            try:
                with cand.open("xb") as fh:
                    fh.write(data)
                final = cand
                break
            except FileExistsError:
                continue
            except OSError:
                raise _control_error("forbidden_path", "klasöre yazılamadı (salt okunur ya da izin yok)") from None
        if final is None:
            raise _control_error("busy", "uygun dosya adı bulunamadı")
        return p.DiagExportResult(path=str(final), bytes=len(data), generated_at=generated,
                                  event_count=len(events))

    def clear(self) -> p.DiagClearResult:
        self.flush()
        if self.db is None:
            return p.DiagClearResult(deleted=0)
        n = int(self.db.clear_diag())
        self._written_rows = 0
        return p.DiagClearResult(deleted=n)


def _control_error(code: str, message: str) -> Exception:
    from .ws_control import ControlError  # noqa: PLC0415 - döngüsel içe aktarma olmasın

    return ControlError(code, message)


class DiagLogHandler(logging.Handler):
    """WARNING+ günlük kayıtlarını kalıcı diagnostic_events tablosuna aktarır (traceback dahil, süzgeçli)."""

    def __init__(self, diag: Diagnostics) -> None:
        super().__init__(level=logging.WARNING)
        self.diag = diag

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(_HANDLER_LOCAL, "busy", False) or getattr(record, "diag_recorded", False):
            return
        if record.levelno < logging.WARNING:
            return
        _HANDLER_LOCAL.busy = True
        try:
            level = "ERROR" if record.levelno >= logging.ERROR else "WARNING"
            msg = record.getMessage()
            error_class = getattr(record, "error_class", None)
            detail = getattr(record, "detail", None)
            detail = dict(detail) if isinstance(detail, dict) else {}
            if record.exc_info and record.exc_info[0] is not None:
                error_class = error_class or record.exc_info[0].__name__
                tb = record.exc_text or logging.Formatter().formatException(record.exc_info)
                detail.setdefault("traceback", tb)  # maskeleme/kırpma diag.record içinde (önce maskele)
            category = getattr(record, "category", None) or "log"
            name = getattr(record, "diag_name", None) or record.name
            ok = getattr(record, "ok", level != "ERROR")
            duration = getattr(record, "duration_ms", None)
            self.diag.enqueue_log(
                level, str(category), str(name), message=msg,
                duration_ms=int(duration) if isinstance(duration, (int, float)) else None,
                ok=bool(ok), error_class=str(error_class) if error_class else None,
                detail=detail, rate_limit=10)
        except Exception:  # noqa: BLE001 - günlük aktarımı asla uygulamayı düşürmez
            pass
        finally:
            _HANDLER_LOCAL.busy = False


def setup_diag(app: Any) -> Diagnostics:
    """Tanılama servisini kurar: hub bağları, kalıcı günlük köprüsü, diag.* komutları, açılış/kapanış kayıtları."""
    cfg = app.state.config
    hub = app.state.hub
    diag = Diagnostics(app.state.db, cfg, cfg.logs_dir, hub=hub)
    app.state.diag = diag
    hub.diag = diag
    hub.slow_ms = diag.slow_ms
    lg = logging.getLogger("masa")
    lg.handlers = [h for h in lg.handlers if not isinstance(h, DiagLogHandler)]
    lg.addHandler(DiagLogHandler(diag))

    async def _query_async(params: p.DiagQueryParams) -> p.DiagQueryResult:
        return await asyncio.to_thread(diag.query, params)

    async def _stats_async(_params: p.Empty) -> p.DiagStats:
        return await asyncio.to_thread(diag.stats)

    hub.register("diag.query", _query_async)
    hub.register("diag.stats", _stats_async)
    hub.register("diag.report", lambda params: diag.report(params), blocking=True)
    hub.register("diag.export", lambda params: diag.export_report(params.out_dir), blocking=True)
    hub.register("diag.clear", lambda params: _diag_clear(diag, params), blocking=True)

    async def _startup() -> None:
        diag.mark_startup()
        diag.record("INFO", "app", "start", message="daemon hazır", duration_ms=diag.startup_ms)
        LOG.info("tanılama hazır (açılış %d ms)", diag.startup_ms)

    async def _shutdown() -> None:
        diag.record("INFO", "app", "stop", message="daemon kapanıyor")
        diag.flush()
        diag.close()
        LOG.info("tanılama kapanıyor")

    app.router.add_event_handler("startup", _startup)
    app.router.add_event_handler("shutdown", _shutdown)
    return diag


def _diag_clear(diag: Diagnostics, params: p.DiagClearParams) -> p.DiagClearResult:
    if not params.confirm:
        raise _control_error("confirm_required", "tanılama kayıtlarını silmek için onay gerekli")
    result = diag.clear()
    LOG.info("tanılama kayıtları temizlendi (%d satır)", result.deleted,
             extra={"category": "diag", "diag_name": "clear", "ok": True})
    return result
