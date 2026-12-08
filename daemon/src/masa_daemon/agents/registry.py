"""Ajan kayıt defteri: oturum ↔ terminal/proje eşlemesi, dikkat listesi, süreç doğrulaması. Plan §4.6, K7, K17."""

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from .. import paths, protocol as p
from ..ws_control import ControlHub
from ..account_info import read_context
from . import claude, state

LOG = logging.getLogger("masa.agents")
POLL_INTERVAL_S = 5.0
MAX_AGENTS = 256
MAX_SUBAGENT_IDS = 256
FINAL_TTL_MS = 60 * 60 * 1000
# P26: your_turn/error'dan bu kadar SONRA gelen ana PreToolUse sıra dışı gecikme değil, ajanın sürmesidir
# (ör. Stop hook'u devam ettirdi); durum "tool" olur. Daha yakın gelen geç olay (hook yarışı) yok sayılır.
CONTINUE_AFTER_MS = 2000
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ATT_ORDER: dict[str, int] = {"permission": 0, "error": 1, "your_turn": 2}
_PROC_MAP: dict[str, tuple[set[str], p.AgentState]] = {
    "busy": ({"starting", "running", "tool"}, "running"),
    "waiting": ({"permission", "your_turn"}, "your_turn"),
    "idle": ({"starting", "your_turn"}, "your_turn"),
}
# P26: süreç taramasında "idle" yalnız boşta demektir; dikkat (Sıra sende) kaldırmaz. Dikkat hook'tan gelir.
_PROC_ATTENTION = frozenset({"waiting"})
DESKTOP_TOOL_PREFIX = "mcp__ccd_"  # Claude Desktop oturumunun kendi araçları
# P27: bağlam yüzdesi bu olaylardan sonra jsonl'den tazelenir (araç sonu sık: en çok CONTEXT_MIN_S'de bir)
CONTEXT_KINDS = frozenset({"session.start", "turn.end", "tool.end", "compact", "waiting.user", "permission.request"})
CONTEXT_MIN_S = 3.0
# P28: yoklamayla (agy db / Codex jsonl) gelen durum, son hook olayından bu kadar sonra uygulanır (hook birincil).
# İstisna: hook'un bildiremediği izin/hata ve iznin çözülmesi her zaman uygulanır.
HOOK_FRESH_MS = 30_000


def _now_ms() -> int:
    return int(time.time() * 1000)


def _resolve_claude() -> str | None:
    """`claude` yolunu yalnız PATH'ten çözer; çalışma dizini (ve "." girdileri) aranmaz."""
    cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
            if d and d != os.curdir and os.path.normcase(os.path.abspath(d)) != cwd]
    if not dirs:
        return None
    if os.name == "nt":
        exts = [e for e in os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(os.pathsep) if e]
        for d in dirs:
            for ext in exts:
                cand = os.path.join(d, f"claude{ext}")
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    if os.path.normcase(os.path.dirname(os.path.abspath(cand))) != cwd:
                        return cand
        return None
    exe = shutil.which("claude", path=os.pathsep.join(dirs))
    if exe and os.path.normcase(os.path.dirname(os.path.abspath(exe))) == cwd:
        return None
    return exe


def _kill_tree(pid: int) -> None:
    with contextlib.suppress(psutil.Error):
        root = psutil.Process(pid)
        procs = root.children(recursive=True) + [root]
        for pr in procs:
            with contextlib.suppress(psutil.Error):
                pr.kill()


def _run_tree(cmd: list[str], timeout: float) -> str | None:
    """Komutu çalıştırır; zaman aşımında tüm süreç ağacını kapatır. Başarısızlıkta None."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                encoding="utf-8", errors="replace", creationflags=NOWIN)
    except OSError:
        return None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        with contextlib.suppress(Exception):
            proc.communicate(timeout=2)
        return None
    except Exception:  # noqa: BLE001
        _kill_tree(proc.pid)
        return None
    return out if proc.returncode == 0 else None


def _probe_claude_agents() -> list[dict] | None:
    exe = _resolve_claude()
    if not exe:
        return None
    out = _run_tree([exe, "agents", "--json", "--all"], timeout=3)
    if out is None:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    return [a for a in data if isinstance(a, dict)] if isinstance(data, list) else None


def _pid_in_tree(target_pid: int, root_pid: int) -> bool:
    if target_pid == root_pid:
        return True
    try:
        return any(c.pid == target_pid for c in psutil.Process(root_pid).children(recursive=True))
    except psutil.Error:
        return False


@dataclass
class _Entry:
    session_id: str
    started_at: int
    updated_at: int
    state: p.AgentState = "unknown"
    attention: bool = False
    attention_since: int | None = None
    confidence: p.Confidence = "external"
    project_id: str | None = None
    terminal_id: str | None = None
    launch_id: str | None = None
    subagents: int = 0
    error_reason: str | None = None
    subagent_ids: set[str] = field(default_factory=set)
    seen_tools: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=64))
    last_sig: tuple | None = None
    pid: int | None = None
    desktop: bool = False
    context_pct: float | None = None
    context_approx: bool = False
    context_read_at: float = 0.0
    provider: p.Provider = "claude"
    last_hook_at: int = 0

    def model(self) -> p.Agent:
        return p.Agent(
            session_id=self.session_id, provider=self.provider, state=self.state, attention=self.attention,
            confidence=self.confidence, project_id=self.project_id, terminal_id=self.terminal_id,
            desktop=self.desktop, subagents=self.subagents, error_reason=self.error_reason,
            context_pct=self.context_pct, context_approx=self.context_approx, started_at=self.started_at,
            updated_at=self.updated_at)


class AgentRegistry:
    def __init__(self, hub: ControlHub, *, now_fn: Callable[[], int] = _now_ms,
                 probe_fn: Callable[[], list[dict] | None] = _probe_claude_agents,
                 poll_interval: float = POLL_INTERVAL_S) -> None:
        self.hub, self.now_fn, self.probe_fn, self.poll_interval = hub, now_fn, probe_fn, poll_interval
        self._agents: dict[str, _Entry] = {}
        self._closed: deque[str] = deque(maxlen=256)
        self._conflicts: set[tuple[str, str, str]] = set()  # günlükte bir kez yazılan durum çelişkileri
        self._task: asyncio.Task | None = None
        self.get_terminal: Callable[[str], Any] = lambda _tid: None
        self.terminal_pids: Callable[[], dict[str, int]] = dict
        # P28: tüm terminaller (agy oturumunu cwd+zamanla terminale eşlemek için)
        self.terminals_list: Callable[[], list[Any]] = list
        self.project_roots: Callable[[], dict[str, Path]] = dict
        self.on_activity: Callable[..., Any] | None = None
        self.on_session: Callable[[str, str], Any] | None = None
        # P27: her ajan olayından sonra (terminal, durum, olay türü) — mühürleme bunu dinler
        self.on_state: Callable[[str, str, str], Any] | None = None
        # P27: (terminal kimliği, oturum kimliği) -> oturum jsonl yolu; None = bağlam okunmaz
        self.session_file: Callable[[str, str], Path | None] | None = None
        self._ctx_tasks: set[asyncio.Task] = set()

    def register(self) -> None:
        self.hub.register_snapshot("agents", self.list)
        self.hub.register_snapshot("attention", self.attention)

    def list(self) -> list[p.Agent]:
        return [e.model() for e in self._agents.values()]

    def attention(self) -> list[p.AttentionItem]:
        items = [p.AttentionItem(
            session_id=e.session_id, state=e.state, since=e.attention_since or e.updated_at,  # type: ignore[arg-type]
            project_id=e.project_id, terminal_id=e.terminal_id)
            for e in self._agents.values() if e.attention and e.state in state.ATTENTION and not e.desktop]
        items.sort(key=lambda x: (_ATT_ORDER[x.state], x.since, x.session_id))
        return items

    def _bind_context(self, e: _Entry, tid: str | None, lid: str | None, pid: str | None, cwd: str | None) -> None:
        if tid and (term := self.get_terminal(tid)) is not None and (lid is None or term.launch_id == lid):
            for other in [x.session_id for x in self._agents.values()
                          if x.terminal_id == term.id and x.session_id != e.session_id and x.state in state.FINAL]:
                self._agents.pop(other, None)
            e.terminal_id, e.launch_id, e.project_id, e.confidence = term.id, term.launch_id, term.project_id, "certain"
            if self.on_session is not None:
                with contextlib.suppress(Exception):
                    self.on_session(term.launch_id, e.session_id)
            return
        if e.confidence != "certain":
            roots = self.project_roots()
            if pid and pid in roots:
                e.project_id = pid
            elif cwd:
                matches = [(k, f) for k, f in roots.items() if paths.under(cwd, f)]
                if matches:
                    e.project_id = max(matches, key=lambda x: len(str(x[1])))[0]

    def apply(self, ev: p.AgentEvent, *, terminal_id: str | None = None, launch_id: str | None = None,
              project_id: str | None = None, cwd: str | None = None) -> p.Agent | None:
        sid = ev.session_id
        e = self._agents.get(sid)
        if (e is None and sid in self._closed) or (e is not None and e.state in state.FINAL):
            if e is not None and ev.kind == "session.end":
                # kesilmiş (interrupted) oturumun SessionEnd'i kaydı temizler
                e.state, e.updated_at = "ended", ev.ts
                model = e.model()
                self._agents.pop(sid, None)
                self._closed.append(sid)
                self.hub.publish("agent.updated", model)
                return model
            if ev.kind != "session.start":
                return None
            if sid in self._closed:
                self._closed.remove(sid)
        cur = e.state if e is not None else "unknown"
        new_state, att_delta = state.step(cur, ev.kind, ev.detail)
        continued = (e is not None and ev.kind == "tool.start" and not ev.detail.get("agent_id")
                     and cur in ("your_turn", "error") and ev.ts - e.updated_at >= CONTINUE_AFTER_MS)
        if continued:
            new_state, att_delta = "tool", False
        sig = (ev.kind, tuple(sorted(ev.detail.items())))
        aid = ev.detail.get("agent_id")
        if ev.kind == "permission.request" and (cur == "permission" or new_state != "permission"):
            return None
        if ev.kind == "waiting.user" and (cur == "your_turn" or new_state != "your_turn"):
            return None
        if ev.kind == "turn.end" and (bool(aid) or cur in ("your_turn", "error")):
            return None
        if e is not None:
            if (t_use := ev.detail.get("tool_use_id")) and (ev.kind, str(t_use)) in e.seen_tools:
                return None
            if ev.kind == "subagent.start" and isinstance(aid, str) and aid in e.subagent_ids:
                return None
            if ev.kind == "subagent.end" and (e.subagents == 0 or (
                    isinstance(aid, str) and e.subagent_ids and aid not in e.subagent_ids)):
                return None
            if sig == e.last_sig and new_state == e.state and ev.kind not in ("subagent.start", "subagent.end"):
                return None
            if ev.kind in ("tool.start", "tool.end", "tool.error") and not aid and e.state in ("your_turn", "error") \
                    and not continued:
                return None
        elif ev.kind == "session.end":
            self._closed.append(sid)
            return None

        prev_att = self.attention()
        if e is None:
            self._prune(ev.ts)
            e = _Entry(session_id=sid, started_at=ev.ts, updated_at=ev.ts, provider=ev.provider)
            self._agents[sid] = e
        elif ev.kind == "session.start" and ev.detail.get("source") != "compact":
            e.subagents, e.error_reason = 0, None
            e.subagent_ids.clear()
            e.seen_tools.clear()

        self._bind_context(e, terminal_id or ev.terminal_id, launch_id or ev.launch_id,
                           project_id or ev.project_id, cwd)
        tname = ev.detail.get("tool_name")
        if e.terminal_id is None and isinstance(tname, str) and tname.startswith(DESKTOP_TOOL_PREFIX):
            e.desktop = True
        if t_use := ev.detail.get("tool_use_id"):
            e.seen_tools.append((ev.kind, str(t_use)))
        if ev.kind == "subagent.start":
            if isinstance(aid := ev.detail.get("agent_id"), str):
                if len(e.subagent_ids) >= MAX_SUBAGENT_IDS:
                    e.subagent_ids.pop()  # sınır: SubagentStop gelmeyen kimlikler sınırsız birikmesin
                e.subagent_ids.add(aid)
            e.subagents += 1
        elif ev.kind == "subagent.end":
            if isinstance(aid := ev.detail.get("agent_id"), str):
                e.subagent_ids.discard(aid)
            e.subagents = max(0, e.subagents - 1)

        e.state, e.updated_at, e.last_sig = new_state, ev.ts, sig
        if ev.source == "hook":
            e.last_hook_at = ev.ts
        if ev.kind == "turn.error":
            r = ev.detail.get("reason")
            e.error_reason = r if isinstance(r, str) else None
        elif new_state != "error":
            e.error_reason = None
        if att_delta is True and not e.desktop:
            e.attention, e.attention_since = True, ev.ts
        elif att_delta is False:
            e.attention, e.attention_since = False, None

        if ev.kind == "session.end":
            e.subagents, e.attention, e.attention_since, e.error_reason = 0, False, None, None
            e.subagent_ids.clear()
            model = e.model()
            self._agents.pop(sid, None)
            self._closed.append(sid)
        else:
            model = e.model()

        self.hub.publish("agent.updated", model)
        self._publish_attention_if_changed(prev_att)
        if self.on_state is not None and model.terminal_id:
            with contextlib.suppress(Exception):
                self.on_state(model.terminal_id, model.state, ev.kind)
        if ev.kind in CONTEXT_KINDS and model.terminal_id and ev.kind != "session.end":
            self._schedule_context(sid)
        if self.on_activity is not None:
            with contextlib.suppress(Exception):
                self.on_activity(ev.kind, project_id=model.project_id, terminal_id=model.terminal_id,
                                 session_id=sid, state_after=model.state, detail=ev.detail, ts=ev.ts)
        return model

    def _schedule_context(self, sid: str) -> None:
        """Bağlam yüzdesini arka planda (dosya okuması to_thread) tazeler; oturum başına en sık CONTEXT_MIN_S."""
        e = self._agents.get(sid)
        if e is None or self.session_file is None or e.terminal_id is None:
            return
        now = time.monotonic()
        if now - e.context_read_at < CONTEXT_MIN_S:
            return
        e.context_read_at = now
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # olay döngüsü yok (eşzamanlı test): okunmaz
        task = loop.create_task(self.refresh_context(sid))
        self._ctx_tasks.add(task)
        task.add_done_callback(self._ctx_tasks.discard)

    async def refresh_context(self, sid: str) -> None:
        e = self._agents.get(sid)
        if e is None or self.session_file is None or e.terminal_id is None:
            return
        tid, finder = e.terminal_id, self.session_file

        def _read() -> tuple[float, bool] | None:
            path = finder(tid, sid)
            return read_context(path) if path is not None else None

        try:
            got = await asyncio.to_thread(_read)
        except Exception:  # noqa: BLE001 - bağlam göstergesi yardımcı bilgi; hata ajanı etkilemez
            got = None
        e = self._agents.get(sid)
        if e is None:
            return
        pct, approx = got if got is not None else (None, False)
        if (pct, approx) != (e.context_pct, e.context_approx):
            e.context_pct, e.context_approx = pct, approx
            self.hub.publish("agent.updated", e.model())

    def _prune(self, now: int) -> None:
        """Eski kesilmiş/kapanmış kayıtları (TTL) ve sınır aşımında en eski kayıtları siler."""
        for sid in [k for k, x in self._agents.items()
                    if x.state in state.FINAL and now - x.updated_at > FINAL_TTL_MS]:
            self._agents.pop(sid, None)
        while len(self._agents) >= MAX_AGENTS:
            victim = min(self._agents.values(), key=lambda x: (x.state not in state.FINAL, x.updated_at))
            self._agents.pop(victim.session_id, None)

    def _publish_attention_if_changed(self, prev: list[p.AttentionItem]) -> None:
        cur = self.attention()
        if cur != prev:
            self.hub.publish("attention.changed", p.AttentionChanged(items=cur))

    def clear_attention(self, *, session_id: str | None = None, terminal_id: str | None = None) -> bool:
        prev = self.attention()
        changed = False
        for e in self._agents.values():
            if e.attention and ((session_id and e.session_id == session_id) or (
                    terminal_id and e.terminal_id == terminal_id)):
                e.attention, e.attention_since = False, None
                self.hub.publish("agent.updated", e.model())
                changed = True
        if changed:
            self._publish_attention_if_changed(prev)
        return changed

    def terminal_exited(self, terminal_id: str, ts: int | None = None) -> None:
        now = ts if ts is not None else self.now_fn()
        prev = self.attention()
        for e in list(self._agents.values()):
            if e.terminal_id == terminal_id and e.state not in state.FINAL:
                e.state, e.attention, e.attention_since, e.subagents, e.updated_at = "interrupted", False, None, 0, now
                e.subagent_ids.clear()
                self.hub.publish("agent.updated", e.model())
        self._publish_attention_if_changed(prev)

    def register_unknown(self, session_id: str, *, terminal_id: str | None = None, launch_id: str | None = None,
                         project_id: str | None = None, cwd: str | None = None, ts: int | None = None,
                         publish: bool = True) -> p.Agent:
        now = ts if ts is not None else self.now_fn()
        self._prune(now)
        e = _Entry(session_id=session_id, started_at=now, updated_at=now, state="unknown")
        self._bind_context(e, terminal_id, launch_id, project_id, cwd)
        self._agents[session_id] = e
        model = e.model()
        if publish:
            self.hub.publish("agent.updated", model)
        return model

    def match_terminal(self, provider: str, cwd: str | None, ts: int) -> str | None:
        """P28: env kimliği gelmeyen agy oturumu için terminal: aynı profil, açık, oturumdan önce (TERMINAL_SLACK)
        açılmış, cwd verildiyse altında; başka canlı oturuma bağlı olmayan en yeni terminal. Belirsizse None."""
        from .antigravity import TERMINAL_SLACK_MS

        profile = {"antigravity": "agy", "codex": "codex"}.get(provider)
        busy = {e.terminal_id for e in self._agents.values() if e.terminal_id and e.state not in state.FINAL}
        cands = []
        for t in self.terminals_list():
            if getattr(t, "profile", None) != profile or t.id in busy or getattr(t.session, "exited", False):
                continue
            if t.started_at - TERMINAL_SLACK_MS > ts:
                continue
            if cwd and not paths.under(cwd, Path(t.cwd)) and not paths.under(str(t.cwd), Path(cwd)):
                continue
            cands.append(t)
        return max(cands, key=lambda t: t.started_at).id if cands else None

    def apply_polled(self, provider: p.Provider, sid: str, target: p.AgentState, *, ts: int | None = None,
                     cwd: str | None = None, terminal_id: str | None = None) -> p.Agent | None:
        """P28: yoklamadan gelen durum (yedek kaynak). Hook taze ise yalnız izin/hata ve iznin çözülmesi geçer."""
        now = ts if ts is not None else self.now_fn()
        e = self._agents.get(sid)
        if e is None:
            if target in state.FINAL or (sid in self._closed and target not in ("running", "tool", "permission")):
                return None
            if sid in self._closed:  # kapandıktan sonra yeniden yazılan konuşma (aynı pencerede devam)
                self._closed.remove(sid)
            self._prune(now)
            e = _Entry(session_id=sid, started_at=now, updated_at=now, provider=provider)
            self._bind_context(e, terminal_id, None, None, cwd)
            self._agents[sid] = e
            prev = self.attention()
            e.state = target
            # ilk görüşte yalnız izin/hata dikkat ister; "sıra sende" geçişle (çalışıyor → bitti) gelir
            if target in ("permission", "error"):
                e.attention, e.attention_since = True, now
            model = e.model()
            self.hub.publish("agent.updated", model)
            self._publish_attention_if_changed(prev)
            return model
        if e.state in state.FINAL or target == e.state:
            return None
        if e.last_hook_at and now - e.last_hook_at < HOOK_FRESH_MS:
            override = (
                (target in ("permission", "error") and e.state in ("starting", "running", "tool", "unknown"))
                or (e.state == "permission" and target in ("running", "tool", "your_turn"))
            )
            if not override:
                return None
        if e.terminal_id is None and terminal_id:
            self._bind_context(e, terminal_id, None, None, cwd)
        prev = self.attention()
        old = e.state
        e.state, e.updated_at = target, now
        if target in state.ATTENTION and old not in state.ATTENTION and old != "unknown" and not e.desktop:
            e.attention, e.attention_since = True, now
        elif target not in state.ATTENTION:
            e.attention, e.attention_since = False, None
        if target != "error":
            e.error_reason = None
        model = e.model()
        if target in state.FINAL:
            e.attention, e.attention_since = False, None
            model = e.model()
            self._agents.pop(sid, None)
            self._closed.append(sid)
        self.hub.publish("agent.updated", model)
        self._publish_attention_if_changed(prev)
        if self.on_state is not None and model.terminal_id:
            with contextlib.suppress(Exception):
                self.on_state(model.terminal_id, model.state, "poll")
        return model

    def _match_terminals(self, items: list[dict] | None, t_pids: dict[str, int]) -> dict[int, str]:
        """pid → terminal eşlemesi (süreç ağacı taraması; olay döngüsü dışında çalıştırılır)."""
        found: dict[int, str] = {}
        for item in items or []:
            pid = item.get("pid")
            if isinstance(pid, int) and pid not in found:
                for tid, rpid in t_pids.items():
                    if _pid_in_tree(pid, rpid):
                        found[pid] = tid
                        break
        return found

    def reconcile_processes(self, items: list[dict] | None, ts: int | None = None,
                            pid_terminals: dict[int, str] | None = None) -> None:
        if items is None:
            return
        now = ts if ts is not None else self.now_fn()
        prev = self.attention()
        seen: set[str] = set()
        t_pids = self.terminal_pids()
        for item in items:
            sid = item.get("sessionId") or item.get("session_id")
            if not isinstance(sid, str) or not sid:
                continue
            seen.add(sid)
            e = self._agents.get(sid)
            created = False
            if e is None:
                if sid in self._closed:
                    continue
                cwd = item.get("cwd") or item.get("projectPath")
                self.register_unknown(sid, cwd=cwd if isinstance(cwd, str) else None, ts=now, publish=False)
                e = self._agents[sid]
                created = True
            elif e.state in state.FINAL:
                continue
            if isinstance(pid := item.get("pid"), int):
                e.pid = pid
                if e.terminal_id is None:
                    if pid_terminals is None:
                        pid_terminals = self._match_terminals(items, t_pids)
                    if (tid := pid_terminals.get(pid)) is not None:
                        self._bind_context(e, tid, None, None, None)
            published = False
            if (status := item.get("status")) in _PROC_MAP:
                compat, target = _PROC_MAP[status]
                if status == "waiting" and "permission" in str(item.get("waitingFor") or "").lower():
                    target = "permission"
                if e.state == "unknown":
                    e.state, e.updated_at = target, now
                    e.attention = status in _PROC_ATTENTION and target in state.ATTENTION and not e.desktop
                    e.attention_since = now if e.attention else None
                    self.hub.publish("agent.updated", e.model())
                    published = True
                elif e.state not in compat and (key := (sid, e.state, status)) not in self._conflicts:
                    if len(self._conflicts) > 1024:
                        self._conflicts.clear()
                    self._conflicts.add(key)  # 5 sn'de bir aynı satır yazılmasın (P26)
                    LOG.info("ajan durum çelişkisi (hook kazanır): oturum=%s hook=%s süreç=%s", sid, e.state, status)
            if created and not published:
                self.hub.publish("agent.updated", e.model())
        for e in list(self._agents.values()):
            if e.state not in state.FINAL and e.pid is not None and e.session_id not in seen and not psutil.pid_exists(e.pid):
                e.state, e.attention, e.attention_since, e.subagents, e.updated_at = "interrupted", False, None, 0, now
                e.subagent_ids.clear()
                self.hub.publish("agent.updated", e.model())
        self._publish_attention_if_changed(prev)

    async def poll_once(self) -> None:
        t_pids = dict(self.terminal_pids())

        def _scan() -> tuple[list[dict] | None, dict[int, str]]:
            items = self.probe_fn()
            return items, self._match_terminals(items, t_pids)

        items, pid_terminals = await asyncio.to_thread(_scan)
        self.reconcile_processes(items, pid_terminals=pid_terminals)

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
            await asyncio.sleep(self.poll_interval)
            with contextlib.suppress(Exception):
                await self.poll_once()
