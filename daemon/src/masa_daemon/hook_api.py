"""Hook HTTP uçları: POST /hook/claude, POST /hook/antigravity (P28). Plan §4.3, §4.6, §4.8, P11.

Token denetimi (401), 64 KiB gövde sınırı (413), bozuk JSON/yük denetimi (400).
Geçerli istekte işleme kuyruğa atılır ve her zaman anında `200 {}` döner (akışı etkileyecek alan yok).
Token ya da prompt içeriği asla günlüğe yazılmaz.
"""

import asyncio
import contextlib
import json
import logging
from collections import deque
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import account_info, auth
from .agents import AgentRegistry, antigravity, claude, codex
from .ws_control import ControlHub

LOG = logging.getLogger("masa.hook")
MAX_BODY_BYTES = 64 * 1024
QUEUE_MAX = 1024


def _extract_token(headers: Mapping[str, str]) -> str:
    if tok := headers.get("x-masa-token"):
        return tok.strip()
    raw = headers.get("authorization", "").strip()
    return raw[7:].strip() if raw.lower().startswith("bearer ") else raw


def _meta_str(headers: Mapping[str, str], payload: dict, hdr: str, key: str) -> str | None:
    val = headers.get(hdr) or payload.get(key)
    return val.strip() if isinstance(val, str) and val.strip() else None


async def _read_limited(request: Request, limit: int = MAX_BODY_BYTES) -> bytes | None:
    if cl := request.headers.get("content-length"):
        with contextlib.suppress(ValueError):
            if int(cl) > limit:
                return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


def setup(app: FastAPI, hub: ControlHub, token: str) -> AgentRegistry:
    agents = AgentRegistry(hub)
    agents.register()
    queue: deque[tuple] = deque()
    drain_task: asyncio.Task | None = None
    app.state.agents = agents
    app.state.hook_queue = queue
    app.state.hook_dropped = 0  # kuyruk doluyken düşen olay sayısı

    async def _drain() -> None:
        while queue:
            ev, tid, lid, pid, cwd = queue.popleft()
            try:
                agents.apply(ev, terminal_id=tid, launch_id=lid, project_id=pid, cwd=cwd)
                if ev.provider == "antigravity" and ev.detail.get("quota_error") is True:
                    _quota_error(ev.ts)
            except Exception:
                LOG.exception("hook olayı işlenemedi")
            await asyncio.sleep(0)  # olay döngüsü kilitli yazımlar arasında nefes alsın

    def _schedule_drain() -> None:
        nonlocal drain_task
        if drain_task is None or drain_task.done():
            drain_task = asyncio.create_task(_drain())

    async def _stop_worker() -> None:
        nonlocal drain_task
        await agents.stop()
        if drain_task is not None and not drain_task.done():
            drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await drain_task
        drain_task = None

    # P28: agy konuşma db'si (yedek) ve Codex oturum dosyası okuyucusu; kurulu değilse sessiz
    def _quota_error(ts_ms: int) -> None:
        q = getattr(app.state, "quota", None)  # P33: kota servisi sonradan kurulur
        if q is not None:
            q.record_error("antigravity", ts_ms)

    def _codex_sessions(now: float) -> list[Any]:
        accounts = [a for a in getattr(getattr(app.state, "config", None), "accounts", ()) if a.tool == "codex"]
        return codex.scan_homes(now, [account_info.codex_home(a) for a in accounts])

    agy_watch = antigravity.AntigravityWatcher(agents, extra=[_codex_sessions], on_quota_error=_quota_error)
    app.state.agy_watcher = agy_watch

    async def _start() -> None:
        await agents.start()
        await agy_watch.start()

    async def _stop() -> None:
        await agy_watch.stop()
        await _stop_worker()

    app.router.add_event_handler("startup", _start)
    app.router.add_event_handler("shutdown", _stop)

    async def _receive(request: Request, convert, cwd_of) -> JSONResponse:
        given = _extract_token(request.headers)
        if not given or not auth.token_ok(given, token):
            LOG.warning("hook reddedildi: token geçersiz")
            return JSONResponse({"detail": "token geçersiz"}, status_code=401)
        raw = await _read_limited(request)
        if raw is None:
            LOG.warning("hook reddedildi: gövde sınırı aşıldı")
            return JSONResponse({"detail": "gövde çok büyük"}, status_code=413)
        try:
            payload = json.loads(raw.decode("utf-8"))
            ev = convert(payload, agents.now_fn())
        except (UnicodeDecodeError, json.JSONDecodeError, claude.HookPayloadError, antigravity.HookPayloadError):
            LOG.warning("hook reddedildi: bozuk JSON ya da eksik alan")
            return JSONResponse({"detail": "bozuk yük"}, status_code=400)
        if ev is not None and isinstance(payload, dict):
            tid = _meta_str(request.headers, payload, "x-masa-terminal-id", "_masa_terminal_id")
            lid = _meta_str(request.headers, payload, "x-masa-launch-id", "_masa_launch_id")
            pid = _meta_str(request.headers, payload, "x-masa-project-id", "_masa_project_id")
            cwd = cwd_of(payload)
            if request.headers.get("x-masa-routine") and ev.session_id not in agents.headless:
                agents.headless.append(ev.session_id)
            if tid is None and ev.provider == "antigravity":
                # agy hook'u Masa terminalinin ortamını taşımadıysa: cwd + zamanla eşle (belirsizse dış oturum)
                tid = agents.match_terminal("antigravity", cwd, ev.ts) if ev.session_id not in {
                    a.session_id for a in agents.list()} else None
            if len(queue) < QUEUE_MAX:
                queue.append((ev, tid, lid, pid, cwd))
                _schedule_drain()
                await asyncio.sleep(0)
            else:
                app.state.hook_dropped += 1
                if app.state.hook_dropped == 1 or app.state.hook_dropped % 100 == 0:  # içerik yok; log taşmasın
                    LOG.warning("hook olayı düşürüldü: kuyruk dolu (toplam %d)", app.state.hook_dropped)
        return JSONResponse({}, status_code=200)

    def _claude_cwd(payload: dict) -> str | None:
        return payload.get("cwd") if isinstance(payload.get("cwd"), str) else None

    @app.post("/hook/claude")
    async def post_claude_hook(request: Request) -> JSONResponse:
        return await _receive(request, claude.to_event, _claude_cwd)

    @app.post("/hook/antigravity")
    async def post_antigravity_hook(request: Request) -> JSONResponse:
        return await _receive(request, antigravity.to_event, antigravity.workspace)

    return agents
