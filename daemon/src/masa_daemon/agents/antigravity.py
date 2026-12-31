"""Antigravity (agy) oturumları → Claude ile aynı ajan satırı ve durum dili (P28, Ö10).

Birincil kaynak hook olaylarıdır (`masa_hook.py agy <Olay>` → `POST /hook/antigravity`). Yedek kaynak
`~/.gemini/antigravity/conversations/<konuşma>.db` dosyalarının salt okunur yoklamasıdır (hook'un bildiremediği
izin bekleme ve tur hatası da buradan gelir).

Olay adları ve alanlar agy ikilisindeki protobuf tanımlarından çıkarıldı (17.11.2026, agy 14.11 sürümü):
hooks.json anahtarları SessionStart, PreInvocation, PostInvocation, PreToolUse, PostToolUse, Stop; yük alanları
camelCase (conversationId/cascadeId/trajectoryId, toolName, invocationNum, workspacePaths, toolResultIsError,
stopReason, terminationReason). agy yükte olay adını taşımaz: köprü `_masa_event` alanını ekler.

`steps.status` = CortexStepStatus (ikilideki enum tanımından): 0 UNSPECIFIED, 1 PENDING, 2 RUNNING, 3 DONE,
4 INVALID, 5 CLEARED, 6 CANCELED, 7 ERROR, 8 GENERATING, 9 WAITING, 11 QUEUED, 12 INTERRUPTED.
`steps.step_type`: 14 USER_INPUT, 15 PLANNER_RESPONSE, 17 ERROR_MESSAGE, 101 SYSTEM_MESSAGE, 132 GENERIC (araç).
Gerçek 180 konuşmada: error_details yalnız status 7/4 adımlarında, permissions yalnız araç adımlarında dolu; son
adım hemen hep DONE PLANNER_RESPONSE (tur bitti) ya da ERROR_MESSAGE (tur hatası).
İçerik (step_payload, metadata) okunmaz; yalnız tam sayı sütunlar ve blob uzunlukları.
"""

import asyncio
import contextlib
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from .. import protocol as p

LOG = logging.getLogger("masa.agents.agy")

EVENTS: dict[str, p.AgentEventKind] = {
    "SessionStart": "session.start",
    "PreInvocation": "prompt",
    "PreToolUse": "tool.start",
    "PostToolUse": "tool.end",
    "Stop": "turn.end",
}
# PostInvocation her model çağrısından sonra gelir (tur sürebilir): durum değiştirmez, kurulur ama yok sayılır.
HOOK_EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop")
_ID_KEYS = ("conversationId", "cascadeId", "trajectoryId", "sessionId", "session_id")
_EVENT_KEYS = ("_masa_event", "hookEventName", "hook_event_name")
_SAFE = re.compile(r"^[A-Za-z0-9_.:\-]{1,96}$")
# P33: kota tükenmesi. Hook yükündeki neden metni ya da konuşma db'sindeki hata adımının error_details'i (yalnız
# hata adımı, yalnız bu ASCII izleri aranır; içerik saklanmaz). Gerçek bir RESOURCE_EXHAUSTED örneği bu makinede
# henüz görülmedi (17.11.2026): gRPC kodu adı ve "quota" sözcüğü esas alındı.
_QUOTA_RE = re.compile(rb"RESOURCE_EXHAUSTED|quota[ _]?(?:exceeded|exhausted|limit)|rate[ _-]?limit(?:ed)?", re.I)
_SESSION = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")

# CortexStepStatus / CortexStepType
ST_RUNNING = frozenset({1, 2, 8, 11})
ST_WAITING = 9
ST_ERROR = 7
TYPE_PLANNER, TYPE_ERROR_MSG, TYPE_USER, TYPE_GENERIC = 15, 17, 14, 132

POLL_S = 5.0
ACTIVE_WINDOW_S = 30 * 60  # bu süreden eski konuşma dosyası yoklanmaz; içindeki canlı kayıt kapanır
STALE_S = 10 * 60          # bu kadar süredir değişmeyen "çalışıyor" bayattır (agy çökmüş/kapanmış)
TERMINAL_SLACK_MS = 10_000  # konuşma terminal açılmadan bu kadar önce başlamış olabilir (saat farkı)
PROC_NAMES = ("agy", "antigravity", "language_server")


class HookPayloadError(ValueError):
    """Yük bir agy hook yükü değil (konuşma kimliği ya da olay adı yok)."""


def _first(payload: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if (v := payload.get(k)) not in (None, ""):
            return v
    return None


def workspace(payload: dict) -> str | None:
    ws = payload.get("workspacePaths")
    if isinstance(ws, list) and ws and isinstance(ws[0], str) and ws[0].strip():
        return ws[0].strip()
    cwd = payload.get("cwd")
    return cwd.strip() if isinstance(cwd, str) and cwd.strip() else None


def to_event(payload: object, ts: int) -> p.AgentEvent | None:
    if not isinstance(payload, dict):
        raise HookPayloadError("yük JSON nesnesi olmalı")
    sid, name = _first(payload, _ID_KEYS), _first(payload, _EVENT_KEYS)
    if not isinstance(sid, str) or not _SESSION.match(sid):
        raise HookPayloadError("konuşma kimliği yok ya da bozuk")
    if not isinstance(name, str) or not name:
        raise HookPayloadError("olay adı yok")
    kind = EVENTS.get(name)
    if kind is None:
        return None
    detail: dict[str, str | int | bool | None] = {}
    if isinstance(t := payload.get("toolName"), str) and _SAFE.match(t):
        detail["tool_name"] = t
    if kind == "tool.end" and payload.get("toolResultIsError") is True:
        kind = "tool.error"
    if kind == "turn.end":
        reason = _first(payload, ("terminationReason", "stopReason"))
        if isinstance(reason, str) and _SAFE.match(reason):
            quota = _QUOTA_RE.search(reason.encode()) is not None
            if "ERROR" in reason.upper() or quota:
                kind, detail["reason"] = "turn.error", reason
                if quota:
                    detail["quota_error"] = True
    return p.AgentEvent(ts=ts, provider="antigravity", kind=kind, source="hook", confidence="external",
                        session_id=sid, detail=detail)


def state_from_steps(rows: list[tuple[int, int, int]]) -> p.AgentState | None:
    """(idx, step_type, status) satırlarından (idx artan) durum. Kanıt yoksa None (K7)."""
    if not rows:
        return None
    if any(st == ST_WAITING for _, _, st in rows[-8:]):
        return "permission"
    _, typ, st = rows[-1]
    if st in ST_RUNNING:
        return "tool" if typ == TYPE_GENERIC else "running"
    if typ == TYPE_ERROR_MSG:
        return "error"
    if typ == TYPE_PLANNER:
        return "your_turn"
    if typ == TYPE_USER:
        return "running"  # istem yazıldı, ilk yanıt henüz diske düşmedi
    return "running"     # biten araç adımından sonra model sürüyor (bayatlık ayrıca denetlenir)


def read_db_state(path: Path) -> p.AgentState | None:
    """Konuşma db'sini salt okunur açar. Kilitli/bozuk/yoksa None (o tur atlanır)."""
    try:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.2)
    except sqlite3.Error:
        return None
    try:
        rows = con.execute("SELECT idx, step_type, status FROM steps ORDER BY idx DESC LIMIT 16").fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return state_from_steps([tuple(r) for r in reversed(rows)])  # type: ignore[misc]


def db_quota_error(path: Path) -> bool:
    """Konuşma db'sinin son hata adımlarının `error_details` baytlarında kota hatası izi var mı (salt okunur)."""
    try:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.2)
    except sqlite3.Error:
        return False
    try:
        rows = con.execute("SELECT error_details FROM steps WHERE status = ? OR step_type = ? "
                           "ORDER BY idx DESC LIMIT 4", (ST_ERROR, TYPE_ERROR_MSG)).fetchall()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    for (blob,) in rows:
        data = blob if isinstance(blob, bytes) else (blob.encode("utf-8", "ignore") if isinstance(blob, str) else b"")
        if data and _QUOTA_RE.search(data[:16384]):
            return True
    return False


def agy_running() -> bool:
    for pr in psutil.process_iter(["name"]):
        name = (pr.info.get("name") or "").lower()
        if any(name.startswith(n) for n in PROC_NAMES):
            return True
    return False


def default_root() -> Path:
    if env := os.environ.get("MASA_AGY_ROOT"):  # testler ve taşınmış kurulum için
        return Path(env)
    return Path(os.path.expanduser("~")) / ".gemini" / "antigravity" / "conversations"


class AntigravityWatcher:
    """Yedek yoklama: son ACTIVE_WINDOW_S içinde değişen konuşma db'lerinden durum üretir."""

    def __init__(self, registry: Any, root: Path | None = None, *, interval: float = POLL_S,
                 now_fn: Callable[[], float] = time.time, proc_fn: Callable[[], bool] = agy_running,
                 extra: list[Callable[[float], list[tuple[str, str, p.AgentState, str | None]]]] | None = None,
                 on_quota_error: Callable[[int], None] | None = None) -> None:
        self.on_quota_error = on_quota_error  # P33: kota hatası görülünce (ms)
        self.quota_hits: list[float] = []
        self.registry, self.root, self.interval = registry, root or default_root(), interval
        self.now_fn, self.proc_fn, self.extra = now_fn, proc_fn, extra or []
        self._extra_seen: dict[int, set[tuple[str, str]]] = {}
        self._task: asyncio.Task | None = None

    def scan(self) -> tuple[list[tuple[str, p.AgentState, float, float]], bool]:
        """[(konuşma, durum, değişme zamanı, oluşma zamanı)], agy çalışıyor mu. Olay döngüsü dışında çağrılır."""
        out: list[tuple[str, p.AgentState, float, float]] = []
        now = self.now_fn()
        with contextlib.suppress(OSError):
            for f in self.root.glob("*.db"):
                try:
                    st = f.stat()
                    wal = f.with_name(f.name + "-wal")
                    mtime = max(st.st_mtime, wal.stat().st_mtime if wal.exists() else 0.0)
                except OSError:
                    continue
                if now - mtime > ACTIVE_WINDOW_S:
                    continue
                if (s := read_db_state(f)) is not None:
                    out.append((f.stem, s, mtime, st.st_ctime))
                    if s == "error" and self.on_quota_error is not None and db_quota_error(f):
                        self.quota_hits.append(mtime)
        try:
            alive = self.proc_fn()
        except Exception:  # noqa: BLE001
            alive = True  # süreç taraması başarısızsa durum uydurulmaz
        return out, alive

    def apply(self, found: list[tuple[str, p.AgentState, float, float]], alive: bool) -> None:
        reg, now = self.registry, self.now_fn()
        seen = set()
        for sid, s, mtime, ctime in found:
            seen.add(sid)
            if not alive or (s in ("running", "tool") and now - mtime > STALE_S):
                s = "ended"
            tid = reg.match_terminal("antigravity", None, int(ctime * 1000))
            reg.apply_polled("antigravity", sid, s, ts=int(now * 1000), terminal_id=tid)
        # pencereden çıkan (ACTIVE_WINDOW_S'den eski) ya da agy kapanınca listede kalan canlı kayıtlar kapanır
        for a in reg.list():
            if a.provider == "antigravity" and a.state not in ("ended", "interrupted") and (
                    not alive or a.session_id not in seen) and now * 1000 - a.updated_at > STALE_S * 1000:
                reg.apply_polled("antigravity", a.session_id, "ended", ts=int(now * 1000))

    async def poll_once(self) -> None:
        found, alive = await asyncio.to_thread(self.scan)
        self.apply(found, alive)
        hits, self.quota_hits = self.quota_hits, []
        if self.on_quota_error is not None:
            for mtime in hits:
                self.on_quota_error(int(mtime * 1000))
        for fn in self.extra:  # Codex gibi ek okuyucular: (sağlayıcı, oturum, durum, cwd[, son yazma ms])
            try:
                bulunan = await asyncio.to_thread(fn, self.now_fn())
                simdi = set()
                now_ms = int(self.now_fn() * 1000)
                sahip = {(a.provider, a.session_id): a for a in self.registry.list()}
                for provider, sid, s, cwd, *son in bulunan:
                    a = sahip.get((provider, sid))
                    if s == "ended" and a is not None and self.registry.agent_alive(a.terminal_id, provider):
                        s = a.state  # uzun süren adım 10 dk yazmaz: süreci terminalde çalışan oturum bitmiş değildir
                    simdi.add((provider, sid))
                    # Codex'in hook'u yok: terminal, klasör ve son yazma zamanıyla eşlenir (yoksa sohbet görünümü,
                    # sekme noktası ve "terminale git" bu oturumu hiç bulamaz)
                    tid = self.registry.claim_terminal(provider, sid, cwd, son[0]) if son and s != "ended" else None
                    self.registry.apply_polled(provider, sid, s, ts=now_ms, cwd=cwd, terminal_id=tid)
                self._extra_sweep(fn, simdi)
            except Exception as e:  # noqa: BLE001 - yedek yoklama daemon'u düşürmez ama sessiz de kalmaz
                LOG.warning("agy ek tarayıcı başarısız (%s)", type(e).__name__)

    def _extra_sweep(self, fn: Any, simdi: set[tuple[str, str]]) -> None:
        """Ek okuyucunun önceki turda bildirip artık bildirmediği (30 dk penceresinden çıkan) oturumları kapatır.

        Codex okuyucusu eski rollout'u hiç döndürmez; eskiden 'sıra sende', 'izin' ya da 'hata' durumundaki
        Codex oturumu kapanmıyor, dikkat listesinde daemon yeniden başlayana kadar kalıyordu."""
        onceki = self._extra_seen.get(id(fn), set())
        self._extra_seen[id(fn)] = simdi
        kayip = onceki - simdi
        if not kayip:
            return
        # Terminalde hâlâ açık duran oturum bitmiş değildir: 30 dakika yazılmayınca konuşması sohbetten silinirdi.
        acik = {(a.provider, a.session_id) for a in self.registry.list()
                if (a.provider, a.session_id) in kayip and self.registry.agent_alive(a.terminal_id, a.provider)}
        simdi |= acik
        kayip -= acik
        now = self.now_fn()
        for a in self.registry.list():
            if (a.provider, a.session_id) in kayip and a.state not in ("ended", "interrupted"):
                self.registry.apply_polled(a.provider, a.session_id, "ended", ts=int(now * 1000))

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.poll_once()
            except Exception:  # noqa: BLE001 - yedek yoklama hiçbir zaman daemon'u düşürmez
                LOG.debug("agy yoklaması başarısız", exc_info=True)
