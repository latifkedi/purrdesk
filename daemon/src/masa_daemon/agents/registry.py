"""Ajan kayıt defteri: oturum ↔ terminal/proje eşlemesi, dikkat listesi, süreç doğrulaması. Plan §4.6, K7, K17."""

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from .. import paths, protocol as p
from ..ws_control import ControlHub
from ..account_info import read_context
from ..project_dirs import project_matcher
from . import claude, oturum_dosyalari, state

LOG = logging.getLogger("masa.agents")
POLL_INTERVAL_S = 5.0
# Hook'u gelmeyen ajanın durumu yalnız yoklamayla öğrenilir: o sürerken oturum dosyalarına daha sık bakılır.
FAST_POLL_S = 1.0
# Yeni açılan terminalde ajanın süreci birkaç saniyede belirir: sohbet görünümü "ajan yok" demesin diye o süre sık bakılır.
NEW_TERMINAL_S = 20.0
CLI_RARE_S = 30.0
MAX_AGENTS = 256
MAX_SUBAGENT_IDS = 256
FINAL_TTL_MS = 60 * 60 * 1000
# Hook'u olmayan sağlayıcının oturumu yalnız bu profillerle açılmış terminale bağlanır.
_PROFILES = {"antigravity": frozenset({"agy"}), "codex": frozenset({"codex", "codex-surdur"}), "opencode": frozenset({"opencode"})}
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
# Esc ile kesilen turda Claude hiçbir hook göndermez; hook "çalışıyor/izin bekliyor"da kalır. Süreç bu süre boyunca
# kesintisiz "idle" görünür ve arada hook gelmezse tur bitmiş sayılır (uzun araçta süreç "busy" der, karışmaz).
# Yeni açılan ya da sürdürülen oturum da ilk isteme kadar "başlıyor"da kalıyordu: ana ekran çalışıyor sayıyor,
# "Mühürle ve kapat" süresi dolana dek bekliyordu.
IDLE_CONFIRM_MS = 8_000
FILE_IDLE_CONFIRM_MS = 2_500  # oturum dosyası "idle"ın son hook'tan sonra başladığını yazıyor: geciken Stop'a yetecek süre
# SessionStart, Claude istem kutusunu açarken gelir. Bu süre içinde istem ya da araç gelmediyse oturum ilk istemi
# bekliyordur. Süreç taraması bunu yalnız varsayılan hesapta görüyordu: başka hesapta oturum "başlıyor"da kalıyordu.
START_CONFIRM_MS = 3_000
NEW_SESSION_MS = 5_000  # `/new` yazılınca Codex yeni oturumu en geç bu kadar sürede açar
SESSION_OPEN_MS = 30_000  # ajan süreci başladıktan sonra oturumunu en geç bu kadar sürede açar
MAX_ACCOUNT_PROBES = 3
# İlk mesajla açılan oturumda SessionStart ile istem aynı anda çıkar; hook'lar ayrı süreçler olduğundan istem önce
# gelebilir. İlk hook'tan bu kadar sonrasına dek gelen SessionStart geç kalmıştır, süren turu başa almaz.
LATE_START_MS = 5_000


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


def _run_tree(cmd: list[str], timeout: float, env: dict[str, str] | None = None) -> str | None:
    """Komutu çalıştırır; zaman aşımında tüm süreç ağacını kapatır. Başarısızlıkta None."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                encoding="utf-8", errors="replace", creationflags=NOWIN,
                                env={**os.environ, **env} if env else None)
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


def _probe_claude_agents(env: dict[str, str] | None = None) -> list[dict] | None:
    """`env`: başka hesabın ortamı (CLAUDE_CONFIG_DIR); komut yalnız kendi hesabının oturumlarını listeler."""
    exe = _resolve_claude()
    if not exe:
        return None
    out = _run_tree([exe, "agents", "--json", "--all"], timeout=3, env=env)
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
    unmatched_cwd: str | None = None  # projesi bulunamayan son klasör: her olayda yeniden aranmaz
    terminal_id: str | None = None
    launch_id: str | None = None
    subagents: int = 0
    error_reason: str | None = None
    subagent_ids: set[str] = field(default_factory=set)
    seen_tools: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=64))
    last_sig: tuple | None = None
    pid: int | None = None
    desktop: bool = False
    headless: bool = False  # rutinin penceresiz çalıştırdığı oturum: "sıra sende" diye beklemez, haberi rutin verir
    context_pct: float | None = None
    context_approx: bool = False
    context_read_at: float = 0.0
    provider: p.Provider = "claude"
    last_hook_at: int = 0
    unstarted_at: int = 0  # SessionStart gelmeden görülen ilk hook'un zamanı; 0 = başlangıç görüldü ya da hook yok
    idle_since: int | None = None
    status_at: int = 0  # süreç durumunun son değişme anı (oturum dosyasından); hook'suz turu saymak için
    closed_at: int = 0  # kesilmiş sayıldığı an
    turns_done: int = 0
    asked: bool = False  # "sıra sende" tur bitmeden sorulan sorudan (ör. MCP form isteği) geldi: tur hâlâ sürüyor
    permission_owner: str | None = None  # izni isteyen alt ajan kimliği; None = bilinmiyor
    permission_tool: str | None = None  # izni isteyen araç; None = bilinmiyor
    permission_at: int = 0
    permission_later: set[str] = field(default_factory=set)  # izin beklenirken doğan alt ajanlar: isteyen olamazlar

    @property
    def silent(self) -> bool:
        """Kullanıcıyı beklemeyen oturum; rutinin oturumu sonradan bir terminalde sürdürülürse yine bekler."""
        return self.desktop or (self.headless and self.terminal_id is None)

    def model(self) -> p.Agent:
        return p.Agent(
            session_id=self.session_id, provider=self.provider, state=self.state, attention=self.attention,
            confidence=self.confidence, project_id=self.project_id, terminal_id=self.terminal_id,
            desktop=self.desktop, subagents=self.subagents, error_reason=self.error_reason, turns_done=self.turns_done,
            context_pct=self.context_pct, context_approx=self.context_approx, started_at=self.started_at,
            updated_at=self.updated_at)


def _born_ms(sid: str) -> int | None:
    """Oturumun açıldığı an: Codex kimliği UUIDv7'dir, ilk 48 biti zamandır. Başka biçimde None."""
    try:
        key = uuid.UUID(sid)
    except ValueError:
        return None
    return key.int >> 80 if key.version == 7 else None


class AgentRegistry:
    def __init__(self, hub: ControlHub, *, now_fn: Callable[[], int] = _now_ms,
                 probe_fn: Callable[[], list[dict] | None] = _probe_claude_agents,
                 poll_interval: float = POLL_INTERVAL_S) -> None:
        self.hub, self.now_fn, self.probe_fn, self.poll_interval = hub, now_fn, probe_fn, poll_interval
        self._agents: dict[str, _Entry] = {}
        self._closed: deque[str] = deque(maxlen=256)
        self._closed_at: dict[str, int] = {}
        self.headless: deque[str] = deque(maxlen=256)  # hook köprüsünün rutinden geldiğini bildirdiği oturumlar
        self._conflicts: set[tuple[str, str, str]] = set()  # günlükte bir kez yazılan durum çelişkileri
        self._task: asyncio.Task | None = None
        self.get_terminal: Callable[[str], Any] = lambda _tid: None
        self.terminal_pids: Callable[[], dict[str, int]] = dict
        # Claude ayar dizinleri (ilki varsayılan hesap): hook'suz oturumların dosyaları burada
        self.session_dirs: Callable[[], list[Path]] = list
        # (terminal, ajan | None): terminalde çalışan ajan süreci her yoklamada bildirilir
        self.on_process: Callable[[str, str | None], Any] | None = None
        self._trees = oturum_dosyalari.ProcessTrees()
        self._procs: dict[str, tuple[str | None, int]] = {}  # terminal → (son taramada çalışan ajan, sürecin başlangıcı ms)
        self._enters: dict[str, deque[int]] = {}  # terminal → Enter'a basılan son anlar (ms)
        self._ran: dict[str, int] = {}  # ajanın görüldüğü terminal → sonra üst üste kaç taramada görülmedi
        self._waiting_terms: set[str] = set()  # ajanı çalışan ama hook'u gelmeyen terminaller
        self._last_cli = 0.0
        self._known_terms: set[str] = set()
        self._new_until = self._polled_at = 0.0
        # Verilen terminallerin (varsayılan olmayan) Claude hesaplarının ortamları
        self.account_envs: Callable[[set[str]], list[dict[str, str]]] = lambda _tids: []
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
        self._pid_elsewhere: dict[tuple[str, int], bool] = {}

    def _close(self, sid: str) -> None:
        self._closed.append(sid)
        self._closed_at[sid] = self.now_fn()
        if len(self._closed_at) > 2 * (self._closed.maxlen or 256):
            self._closed_at = {k: v for k, v in self._closed_at.items() if k in self._closed}

    def register(self) -> None:
        self.hub.register_snapshot("agents", self.list)
        self.hub.register_snapshot("attention", self.attention)

    def list(self) -> list[p.Agent]:
        return [e.model() for e in self._agents.values()]

    def attention(self) -> list[p.AttentionItem]:
        items = [p.AttentionItem(
            session_id=e.session_id, state=e.state, since=e.attention_since or e.updated_at,  # type: ignore[arg-type]
            project_id=e.project_id, terminal_id=e.terminal_id)
            for e in self._agents.values() if e.attention and e.state in state.ATTENTION and not e.silent]
        items.sort(key=lambda x: (_ATT_ORDER[x.state], x.since, x.session_id))
        return items

    def _bind_context(self, e: _Entry, tid: str | None, lid: str | None, pid: str | None, cwd: str | None) -> None:
        if tid and (term := self.get_terminal(tid)) is not None and (lid is None or term.launch_id == lid):
            for other in [x.session_id for x in self._agents.values()
                          if x.terminal_id == term.id and x.session_id != e.session_id and x.state in state.FINAL]:
                self._agents.pop(other, None)
            if e.terminal_id != term.id:
                e.pid, e.idle_since = None, None  # öteki hesaptaki terminale geçti: eski sürecin kimliği ona ait değil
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
                elif e.project_id is None and cwd != e.unmatched_cwd:  # projenin klasör dışındaki worktree'si
                    e.unmatched_cwd = cwd
                    e.project_id = project_matcher(lambda: roots)(cwd)

    def _moved_on(self, e: _Entry, tid: str | None) -> bool:
        """Oturum öteki hesaptaki terminalde sürüyor: eski terminaldeki sürecin kapanışı onu bitirmez."""
        if not tid or not e.terminal_id or tid == e.terminal_id or e.state in state.FINAL:
            return False
        now = self.get_terminal(e.terminal_id)
        return now is not None and not getattr(getattr(now, "session", None), "exited", False)

    def apply(self, ev: p.AgentEvent, *, terminal_id: str | None = None, launch_id: str | None = None,
              project_id: str | None = None, cwd: str | None = None) -> p.Agent | None:
        sid = ev.session_id
        e = self._agents.get(sid)
        if e is not None and ev.kind == "session.end" and self._moved_on(e, terminal_id or ev.terminal_id):
            return None
        if (e is None and sid in self._closed) or (e is not None and e.state in state.FINAL):
            if e is not None and ev.kind == "session.end":
                # kesilmiş (interrupted) oturumun SessionEnd'i kaydı temizler
                e.state, e.updated_at = "ended", ev.ts
                model = e.model()
                self._agents.pop(sid, None)
                self._close(sid)
                self.hub.publish("agent.updated", model)
                return model
            if ev.kind != "session.start":
                return None
            if sid in self._closed:
                self._closed.remove(sid)
        cur = e.state if e is not None else "unknown"
        state_detail = ev.detail
        if ev.kind in ("tool.end", "tool.error") and e is not None:
            state_detail = {**ev.detail, "_permission_owner": e.permission_owner,
                            "_permission_later": ev.detail.get("agent_id") in e.permission_later}
            # Paralel araçlar: "Read" bitince "WebFetch" izni çözülmüş olmaz. Alt ajan olayında uygulanmaz: reddedilen
            # iznini başka olay haber vermez, durum "izin"de takılırdı.
            tool = ev.detail.get("tool_name")
            if cur == "permission" and not ev.detail.get("agent_id") and e.permission_owner is None \
                    and tool and e.permission_tool and tool != e.permission_tool:
                state_detail["_permission_other"] = True
        elif ev.kind == "tool.start" and cur == "permission" and ev.ts - e.permission_at < CONTINUE_AFTER_MS:
            state_detail = {**ev.detail, "_permission_fresh": True}
        new_state, att_delta = state.step(cur, ev.kind, state_detail)
        late_start = (e is not None and ev.kind == "session.start" and bool(e.unstarted_at)
                      and cur not in ("unknown", "starting") and ev.ts - e.unstarted_at < LATE_START_MS
                      and (terminal_id or ev.terminal_id) in (None, e.terminal_id))  # başka terminalde yeni başlangıçtır
        if late_start:
            new_state, att_delta = cur, None
        continued = (e is not None and ev.kind == "tool.start" and not ev.detail.get("agent_id")
                     and cur in ("your_turn", "error") and ev.ts - e.updated_at >= CONTINUE_AFTER_MS)
        if continued:
            new_state, att_delta = "tool", False
        # Tur ortasında sorulan soru yanıtlandı: MCP aracının bitişi oturumu yeniden çalışır yapar. Eskiden bu olay ve
        # ardından gelen Stop yok sayılıyordu; ajan çalışırken "sıra sende"de kalıyor, bitince haber verilmiyordu.
        asked = e is not None and e.asked and cur == "your_turn" and not ev.detail.get("agent_id")
        answered = (asked and ev.kind in ("tool.end", "tool.error") and ev.ts - e.updated_at >= CONTINUE_AFTER_MS
                    and str(ev.detail.get("tool_name") or "").startswith("mcp__"))
        if answered:
            new_state, att_delta = "running", False
        elif asked and ev.kind == "turn.end":
            att_delta = True
        sig = (ev.kind, tuple(sorted(ev.detail.items())))
        aid = ev.detail.get("agent_id")
        if ev.kind == "permission.request" and (cur == "permission" or new_state != "permission"):
            return None
        if ev.kind == "waiting.user" and (cur == "your_turn" or new_state != "your_turn"):
            return None
        if ev.kind == "turn.end" and (bool(aid) or cur in ("your_turn", "error")) and not asked:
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
                    and not (continued or answered):
                return None
        elif ev.kind == "session.end":
            self._close(sid)
            return None

        prev_att = self.attention()
        if e is None:
            self._prune(ev.ts)
            e = _Entry(session_id=sid, started_at=ev.ts, updated_at=ev.ts, provider=ev.provider, headless=sid in self.headless)
            self._agents[sid] = e
        elif ev.kind == "session.start" and ev.detail.get("source") != "compact" and not late_start:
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
                if e.state == "permission" and len(e.permission_later) < MAX_SUBAGENT_IDS:
                    e.permission_later.add(aid)
            e.subagents += 1
        elif ev.kind == "subagent.end":
            if isinstance(aid := ev.detail.get("agent_id"), str):
                e.subagent_ids.discard(aid)
            e.subagents = max(0, e.subagents - 1)

        prev_state = e.state
        e.state, e.updated_at, e.last_sig = new_state, ev.ts, sig
        if ev.kind == "waiting.user":
            e.asked = prev_state in ("running", "tool", "permission")
        elif new_state != "your_turn" or ev.kind == "turn.end":
            e.asked = False
        if ev.kind == "turn.end" and not ev.detail.get("agent_id") and new_state == "your_turn":
            e.turns_done += 1
        if ev.kind == "permission.request" and new_state == "permission":
            e.permission_owner = aid if isinstance(aid, str) and aid else None
            e.permission_tool, e.permission_at = tname if isinstance(tname, str) else None, ev.ts
        elif new_state != "permission":
            e.permission_owner = e.permission_tool = None
            e.permission_later.clear()
        if new_state != prev_state:
            # Yalnız durum geçişi (sağlayıcı, önce→sonra, olay türü); prompt/araç içeriği yok.
            LOG.debug("ajan durumu: %s %s→%s (%s)", ev.provider, prev_state, new_state, ev.kind,
                      extra={"category": "agent", "diag_name": f"{ev.provider}.state"})
        if ev.source == "hook":
            if ev.kind == "session.start":
                e.unstarted_at = 0
            elif not e.last_hook_at:
                e.unstarted_at = ev.ts
            e.last_hook_at = ev.ts
            if new_state == "starting":
                self._watch_start(e)
        if ev.kind == "turn.error":
            r = ev.detail.get("reason")
            e.error_reason = r if isinstance(r, str) else None
        elif new_state != "error":
            e.error_reason = None
        if att_delta is True and not e.silent:
            e.attention, e.attention_since = True, ev.ts
        elif att_delta is False:
            e.attention, e.attention_since = False, None

        if ev.kind == "session.end":
            e.subagents, e.attention, e.attention_since, e.error_reason = 0, False, None, None
            e.subagent_ids.clear()
            model = e.model()
            self._agents.pop(sid, None)
            self._close(sid)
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
        busy = {e.terminal_id for e in self._agents.values() if e.terminal_id and e.state not in state.FINAL}
        cands = [t for t in self._open_terminals(provider, cwd, ts) if t.id not in busy]
        return max(cands, key=lambda t: t.started_at).id if cands else None

    def claim_terminal(self, provider: str, sid: str, cwd: str | None, last_write: int) -> str | None:
        """Hook'u olmayan sağlayıcı (Codex) oturumunun terminali. İstem bu terminale yazılacağı için yalnız tek aday
        varsa eşlenir. Aday yoksa ama tek terminalde aynı sağlayıcının boşta bekleyen eski oturumu varsa (Codex'te
        /new ya da yeniden başlatma; kapanış olayı gelmez) eskisi kapatılır, terminal yeni oturuma geçer."""
        e = self._agents.get(sid)
        # Bu oturumla sürdürülen terminal kesin eştir. Oturum önceki terminaliyle kapanmış sayılıyorsa yeniden açılır
        # (Codex açılışta haber vermez; yoksa sürdürülen oturum listede "kesildi" kalırdı).
        own = next((t for t in self.terminals_list() if self._runs(t, provider)
                    and getattr(t, "last_session_id", None) == sid and not getattr(t.session, "exited", False)), None)
        if own is not None:
            if e is not None and e.state not in state.FINAL:
                return None if e.terminal_id else own.id
            self._agents.pop(sid, None)
            with contextlib.suppress(ValueError):
                self._closed.remove(sid)
            return own.id
        if cwd is None or sid in self._closed or (e is not None and (e.terminal_id or e.state in state.FINAL)):
            return None
        opened = self._open_terminals(provider, cwd, last_write, slack=0)
        owner = {x.terminal_id: x for x in self._agents.values() if x.terminal_id and x.state not in state.FINAL}
        free = [t for t in opened if t.id not in owner]
        idle = [t for t in opened if t.id in owner and owner[t.id].provider == provider
                and owner[t.id].state in ("your_turn", "error") and owner[t.id].updated_at < last_write]
        tid = self._opened_in(opened, sid)
        if tid is None:
            if free:
                return free[0].id if len(free) == 1 else self._by_start(free, sid)
            tid = idle[0].id if len(opened) == 1 and idle else None
        if tid in {t.id for t in idle}:
            self.apply_polled(provider, owner[tid].session_id, "ended", ts=self.now_fn())  # type: ignore[arg-type]
            return tid
        return tid if tid in {t.id for t in free} else None

    def note_enter(self, tid: str) -> None:
        """Terminalde Enter'a basıldı: `/new` ile açılan Codex oturumu hangi terminalin, bununla anlaşılır."""
        if tid not in self._enters:
            alive = {t.id for t in self.terminals_list()}
            self._enters = {k: v for k, v in self._enters.items() if k in alive}
            self._enters[tid] = deque(maxlen=64)
        self._enters[tid].append(self.now_fn())

    def _opened_in(self, cands: "list[Any]", sid: str) -> str | None:
        """Oturum açılmadan hemen önce (NEW_SESSION_MS) Enter'a basılan ya da ajanı başlayan terminal; birden çoksa sonuncusu."""
        born = _born_ms(sid)
        if born is None:
            return None
        last: list[tuple[int, str]] = []
        for t in cands:
            marks = [*self._enters.get(t.id, ()), self._procs.get(t.id, (None, 0))[1]]
            if near := [m for m in marks if born - NEW_SESSION_MS <= m <= born + 1000]:
                last.append((max(near), t.id))
        return max(last)[1] if last else None

    def agent_alive(self, terminal_id: str | None, provider: str) -> bool:
        """Son taramada bu terminalde o ajanın süreci çalışıyor muydu?"""
        return terminal_id is not None and self._procs.get(terminal_id, (None, 0))[0] == provider

    def _runs(self, t: Any, provider: str) -> bool:
        """Terminal o ajanınki mi: süreci görülüyorsa (kabukta elle açılmış da olur) o belirler. Süreci hiç
        tanınmadıysa (henüz taranmadı, WSL) profiline bakılır; tanınmış ve kapanmışsa terminal artık kabuktur."""
        now = self._procs.get(t.id, (None, 0))[0]
        if now is not None or t.id in self._ran:
            return now == provider
        return getattr(t, "profile", None) in _PROFILES.get(provider, ())

    def _by_start(self, cands: "list[Any]", sid: str) -> str | None:
        """Aynı klasörde birkaç boş terminal varsa: oturum, sürecinden hemen sonra açılmış olandır. Süreci oturumdan
        sonra başlayan terminal aday değildir."""
        born = _born_ms(sid)
        starts = sorted((self._procs[t.id][1], t.id) for t in cands if self._procs.get(t.id, (None, 0))[1])
        before = [x for x in starts if born is not None and x[0] <= born + 1000]
        if born is not None and len(starts) == len(cands) and before and (len(before) == 1 or born - before[-1][0] <= SESSION_OPEN_MS):
            return before[-1][1]
        return None

    def _open_terminals(self, provider: str, cwd: str | None, ts: int, slack: int | None = None) -> "list[Any]":
        from .antigravity import TERMINAL_SLACK_MS

        slack = TERMINAL_SLACK_MS if slack is None else slack
        cands = []
        for t in self.terminals_list():
            if not self._runs(t, provider) or getattr(t.session, "exited", False):
                continue
            if t.started_at - slack > ts:
                continue
            if cwd and not paths.under(cwd, Path(t.cwd)) and not paths.under(str(t.cwd), Path(cwd)):
                continue
            cands.append(t)
        return cands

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
        if e.state in state.FINAL:
            return None
        if target == e.state:
            if e.terminal_id is None and terminal_id:  # terminali sonradan anlaşıldı
                self._bind_context(e, terminal_id, None, None, cwd)
                self.hub.publish("agent.updated", e.model())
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
        if target == "your_turn" and old in ("running", "tool", "permission"):
            e.turns_done += 1  # hook'suz sağlayıcılar (Codex, agy)
        if target != old:
            LOG.debug("ajan durumu (yoklama): %s %s→%s", provider, old, target,
                      extra={"category": "agent", "diag_name": f"{provider}.state"})
        if target in state.ATTENTION and old not in state.ATTENTION and old != "unknown" and not e.silent:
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
            self._close(sid)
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

    def _elsewhere(self, e: _Entry, pid: int, t_pids: dict[str, int]) -> bool:
        """Süreç, oturumun bağlı olduğu terminalde değil de başka bir Purrdesk terminalinde mi (süreç başına bir kez bakılır)."""
        if e.terminal_id is None:
            return False
        key = (e.terminal_id, pid)
        if key not in self._pid_elsewhere:
            if len(self._pid_elsewhere) > 256:
                self._pid_elsewhere.clear()
            self._pid_elsewhere[key] = any(_pid_in_tree(pid, r) for t, r in t_pids.items() if t != e.terminal_id)
        return self._pid_elsewhere[key]

    def _watch_start(self, e: _Entry) -> None:
        with contextlib.suppress(RuntimeError):  # olay döngüsü yok (birim test): yoklama turu yine bakar
            asyncio.get_running_loop().call_later(START_CONFIRM_MS / 1000 + 0.05, self._settle_starts)

    def _settle_starts(self) -> None:
        now = self.now_fn()
        for e in list(self._agents.values()):
            if e.state == "starting" and e.provider == "claude" and e.last_hook_at and now - e.last_hook_at >= START_CONFIRM_MS:
                self._settle_idle(e, now)

    def _quiet_terminals(self) -> set[str]:
        """Bir süredir hook gelmeyen, sürüyor görünen Claude terminalleri (Esc ile kesilmiş olabilir)."""
        now = self.now_fn()
        return {e.terminal_id for e in self._agents.values() if e.terminal_id and e.provider == "claude"
                and e.state in ("running", "tool", "permission") and now - e.last_hook_at >= IDLE_CONFIRM_MS}

    def _settle_idle(self, e: _Entry, now: int) -> None:
        """İlk istemini bekleyen oturum ya da kesilen tur: durum "sıra sende" olur ama dikkat kalkmaz (turu kullanıcı kendisi kesti)."""
        LOG.debug("ajan durumu (süreç boşta): %s %s→your_turn", e.provider, e.state,
                  extra={"category": "agent", "diag_name": f"{e.provider}.state"})
        e.state, e.updated_at, e.idle_since = "your_turn", now, None
        e.attention, e.attention_since, e.error_reason = False, None, None
        self.hub.publish("agent.updated", e.model())
        if self.on_state is not None and e.terminal_id:
            with contextlib.suppress(Exception):
                self.on_state(e.terminal_id, e.state, "poll")

    def _follow_process(self, e: _Entry, status: str, target: p.AgentState, now: int, changed_at: int = 0,
                        failed: str | None = None) -> bool:
        """Hiç hook göndermeyen oturum (hook kurulu değil): tek kaynak süreçtir, durum onu izler. Eskiden yalnız ilk
        durum alınıyordu; oturum yeniden çalışırken "sıra sende"de, onaylanan izin de dikkat listesinde kalıyordu.
        Durum değişme anı yazan oturum dosyasında "idle" da kesindir: tur bitmiştir. Yazmayan kaynakta (eski sürüm)
        "idle" burada işlenmez: onu IDLE_CONFIRM_MS bekleyen yol "sıra sende" yapar."""
        ended = status == "idle" and changed_at > 0
        # İki yoklama arasına sığan kısa tur: durum yine "idle"dir ama değişme anı ilerlemiştir.
        missed = ended and e.state in ("your_turn", "error") and 0 < e.status_at < changed_at
        e.status_at = max(e.status_at, changed_at)
        if not (ended or status in ("busy", "waiting")) or (e.state == target and not missed):
            return False
        if ended and e.state == "error" and not missed:
            return False  # tur hatayla bitti; yeni istem gelene kadar öyle görünür
        done = ended and (missed or e.state in ("running", "tool", "permission"))
        if done and failed is not None:  # limit ya da API hatası (hook'ta StopFailure): tamamlanan tur sayılmaz
            target, done = "error", False
        else:
            failed = None
        if done:
            e.turns_done += 1
        old = e.state
        e.state, e.updated_at, e.idle_since, e.error_reason = target, now, None, failed
        e.attention = target in state.ATTENTION and not e.silent and (status in _PROC_ATTENTION or old != "starting")
        e.attention_since = now if e.attention else None
        self.hub.publish("agent.updated", e.model())
        # Hook'suz oturumda istemin ve tur sonunun haberi yalnız buradan gelir: başlık tazelenir, "Mühürle ve kapat" bitebilir.
        kind = "turn.end" if done else "turn.error" if failed is not None else "prompt" if status == "busy" and old != "permission" else "ask" if status == "waiting" else "poll"
        if self.on_state is not None and e.terminal_id:
            with contextlib.suppress(Exception):
                if missed:  # başı da sonu da iki yoklama arasında kalan tur
                    self.on_state(e.terminal_id, "running", "prompt")
                self.on_state(e.terminal_id, e.state, kind)
        self._schedule_context(e.session_id)
        return True

    def _note_failed(self, item: dict, was: tuple[str, str, int] | None) -> None:
        """Hook'suz oturumun turu yeni bittiyse dökümden bakar: limit ya da API hatasıyla mı bitti? Hesap geçişi, limit
        sonrası sürdürme, istem kuyruğu ve mühürleme buna bağlıdır; durum bu yüzden bilinmeden yayılmaz."""
        at = item.get("statusUpdatedAt")
        if was is None or self.session_file is None or item.get("status") != "idle" or not isinstance(at, (int, float)):
            return
        tid, before, status_at = was
        if before in ("running", "tool", "permission") or at > status_at:
            with contextlib.suppress(Exception):
                path = self.session_file(tid, item["sessionId"])
                item["failed"] = oturum_dosyalari.failed_turn(path) if path is not None else None

    def _reopened(self, e: _Entry | None, sid: str, item: dict) -> bool:
        """Kapanmış sayılan oturum yeni bir süreçte yeniden açıldı mı (`claude --resume`, hook'suz: açılış olayı gelmez)."""
        if not (item.get("file") or item.get("resumed")):
            return False
        closed = e.closed_at or e.updated_at if e is not None and e.state in state.FINAL else self._closed_at.get(sid)
        if closed is None or (e is None and sid not in self._closed):
            return False
        if e is not None and e.pid is not None:
            return item.get("pid") != e.pid
        started = item.get("startedAt")
        return isinstance(started, (int, float)) and started > closed

    def reconcile_processes(self, items: list[dict] | None, ts: int | None = None,
                            pid_terminals: dict[int, str] | None = None) -> None:
        if items is None:
            return
        now = ts if ts is not None else self.now_fn()
        prev = self.attention()
        seen: set[str] = set()
        moved = {x["pid"] for x in items if x.get("file")}
        t_pids = self.terminal_pids()
        # Aynı oturum iki süreçte açık (limit dolunca öteki hesaba geçti, eskisi kapanmadı): son açılan sürdürür.
        latest: dict[str, dict] = {}
        doubled: set[str] = set()
        for item in items:
            sid = item.get("sessionId") or item.get("session_id")
            if not isinstance(sid, str) or not isinstance(item.get("startedAt"), (int, float)):
                continue
            if (other := latest.get(sid)) is not None:
                doubled.add(sid)
            if other is None or item["startedAt"] > other["startedAt"]:
                latest[sid] = item
        for item in items:
            sid = item.get("sessionId") or item.get("session_id")
            if not isinstance(sid, str) or not sid:
                continue
            seen.add(sid)
            if sid in doubled and latest[sid] is not item:
                continue
            e = self._agents.get(sid)
            created = False
            if (sid in doubled and e is not None and e.pid is not None and e.pid != item.get("pid")
                    and (tid := (pid_terminals or {}).get(item.get("pid"))) is not None and tid != e.terminal_id):
                self._bind_context(e, tid, None, None, None)
                e.state, e.attention, e.attention_since, e.error_reason, e.last_hook_at = "unknown", False, None, None, 0
            if item.get("other") and e is None and item.get("pid") not in (pid_terminals or {}):
                continue  # başka hesabın Purrdesk dışındaki oturumu
            if self._reopened(e, sid, item):
                self._agents.pop(sid, None)
                with contextlib.suppress(ValueError):
                    self._closed.remove(sid)
                e = None
            if e is None:
                if sid in self._closed:
                    continue
                cwd = item.get("cwd") or item.get("projectPath")
                self.register_unknown(sid, cwd=cwd if isinstance(cwd, str) else None, ts=now, publish=False)
                e = self._agents[sid]
                created = True
            elif e.state in state.FINAL:
                continue
            if item.get("desktop") and e.terminal_id is None:
                e.desktop = True
            if isinstance(pid := item.get("pid"), int):
                if pid != e.pid and self._elsewhere(e, pid, t_pids):
                    continue  # aynı oturum eski terminalde de açık: onun süreci bu terminalin durumunu belirlemez
                e.pid = pid
                if e.terminal_id is None:
                    if pid_terminals is None:
                        pid_terminals = self._match_terminals(items, t_pids)
                    if (tid := pid_terminals.get(pid)) is not None:
                        self._bind_context(e, tid, None, None, None)
                        e.pid = pid  # bağlama, eski terminaldeki sürecin kimliğini siler
            published = False
            changed_at = int(at) if isinstance(at := item.get("statusUpdatedAt"), (int, float)) and at > 0 else 0
            if item.get("status") != "idle" or e.state not in ("starting", "running", "tool", "permission"):
                e.idle_since = None
            elif e.idle_since is None or e.idle_since < e.last_hook_at:
                e.idle_since = now
            elif now - e.idle_since >= (FILE_IDLE_CONFIRM_MS if changed_at > e.last_hook_at else IDLE_CONFIRM_MS):
                self._settle_idle(e, now)
                published = True
            if (status := item.get("status")) in _PROC_MAP:
                compat, target = _PROC_MAP[status]
                if status == "waiting" and "permission" in str(item.get("waitingFor") or "").lower():
                    target = "permission"
                if e.state == "unknown":
                    e.state, e.updated_at, e.status_at = target, now, changed_at
                    self._schedule_context(sid)
                    e.attention = status in _PROC_ATTENTION and target in state.ATTENTION and not e.silent
                    e.attention_since = now if e.attention else None
                    self.hub.publish("agent.updated", e.model())
                    published = True
                elif not e.last_hook_at and self._follow_process(e, status, target, now, changed_at, item.get("failed")):
                    published = True
                elif e.state not in compat and (key := (sid, e.state, status)) not in self._conflicts:
                    if len(self._conflicts) > 1024:
                        self._conflicts.clear()
                    self._conflicts.add(key)  # 5 sn'de bir aynı satır yazılmasın (P26)
                    LOG.info("ajan durum çelişkisi (hook kazanır): oturum=%s hook=%s süreç=%s", sid, e.state, status)
            if created and not published:
                self.hub.publish("agent.updated", e.model())
        for e in list(self._agents.values()):
            if e.state not in state.FINAL and e.pid is not None and e.session_id not in seen and (
                    e.pid in moved or not psutil.pid_exists(e.pid)):
                # moved: aynı süreç /clear ya da /resume ile başka oturuma geçti; eskisi listede açık kalmasın
                e.state, e.attention, e.attention_since, e.subagents, e.updated_at = "interrupted", False, None, 0, now
                e.closed_at = now
                e.subagent_ids.clear()
                self.hub.publish("agent.updated", e.model())
        self._publish_attention_if_changed(prev)

    async def poll_once(self) -> None:
        self._settle_starts()
        t_pids = dict(self.terminal_pids())
        quiet = self._quiet_terminals()
        envs = self.account_envs(quiet)[:MAX_ACCOUNT_PROBES] if quiet else []
        known = set(self._agents)
        dirs = self.session_dirs()
        hooked = {e.terminal_id for e in self._agents.values() if e.last_hook_at and e.state not in state.FINAL}
        since_cli = time.monotonic() - self._last_cli
        followed = {sid: (e.terminal_id, e.state, e.status_at) for sid, e in self._agents.items()
                    if e.terminal_id and not e.last_hook_at and e.state not in state.FINAL}

        def _scan() -> tuple[list[dict] | None, dict[int, str], dict[str, str | None]]:
            pids, running = self._trees.scan(t_pids)
            items = oturum_dosyalari.read_sessions(dirs) if dirs else None
            # Sürdürülen ama henüz tuşa basılmamış oturum: dosyası yok, kimliği komut satırında. İstem bekliyordur.
            have_pids = {x["pid"] for x in items or []}
            for pid, sid, born in self._trees.resumed:
                if pid not in have_pids and pids.get(pid) not in hooked and self.now_fn() - born >= START_CONFIRM_MS:
                    items = [*(items or []), {"pid": pid, "sessionId": sid, "status": "idle", "startedAt": born, "resumed": True}]
            for item in items or []:
                self._note_failed(item, followed.get(item["sessionId"]))
            if items is not None:
                found = {pids.get(x["pid"]) for x in items}
                if all(tid in found or tid in hooked for tid, a in running.items() if a == "claude"):
                    return items, pids, running
            # Bu sürüm dosya yazıyorsa bulunamayan ajan büyük olasılıkla henüz yazılmamış yeni oturumdur: komut seyrek sorulur.
            if dirs and since_cli < (self.poll_interval - 0.5 if items is None else CLI_RARE_S):
                return items, pids, running
            # Oturum dosyası yazmayan (eski) sürüm: aynı bilgi komutla sorulur
            self._last_cli = time.monotonic()
            more = self.probe_fn()
            if more is not None:
                have = {x["sessionId"] for x in items or []}
                items = [*(items or []), *(x for x in more if (x.get("sessionId") or x.get("session_id")) not in have)]
            for env in envs:
                if (more := _probe_claude_agents(env)) is not None:
                    items = [*(items or []), *(x for x in more if x.get("sessionId") in known)]
            if items is None and dirs:
                items = []  # açık oturum yok: süreci biten oturum kapanmış sayılır, istem kabuğa yazılmaz
            return items, pids or self._match_terminals(items, t_pids), running

        items, pid_terminals, running = await asyncio.to_thread(_scan)
        self.reconcile_processes(items, pid_terminals=pid_terminals)
        self._end_vanished(running)
        self._procs = {tid: (a, self._trees.started.get(tid, 0)) for tid, a in running.items()}
        hooked = {e.terminal_id for e in self._agents.values() if e.last_hook_at and e.state not in state.FINAL}
        self._waiting_terms = {tid for tid, a in running.items() if a == "claude" and tid not in hooked}
        if self.on_process is not None:
            for tid, agent in running.items():
                with contextlib.suppress(Exception):
                    self.on_process(tid, agent)

    def _end_vanished(self, running: dict[str, str | None]) -> None:
        """Terminalinde görülen ajan artık yoksa oturumu "çalışıyor" ya da "sıra sende" kalmasın, istem kabuğa yazılmasın:
        süreci daha öğrenilmeden habersiz çöken hook'lu Claude ve kapanışını hiç bildirmeyen Codex."""
        # İki tarama üst üste: süreç o an okunamamış olabilir. Kapanmış ajan terminal kapanana dek listede kalır (_runs).
        self._ran = {tid: 0 if a else self._ran[tid] + 1 for tid, a in running.items() if a or tid in self._ran}
        gone = {tid for tid, n in self._ran.items() if n == 2}
        now, prev, ended = self.now_fn(), self.attention(), False
        for e in self._agents.values():
            if e.terminal_id in gone and e.state not in state.FINAL and (
                    e.provider == "codex" or (e.provider == "claude" and e.pid is None and e.last_hook_at)):
                e.state, e.attention, e.attention_since, e.subagents, e.updated_at = "interrupted", False, None, 0, now
                e.closed_at, ended = now, True
                e.subagent_ids.clear()
                self.hub.publish("agent.updated", e.model())
        if ended:
            self._publish_attention_if_changed(prev)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def _poll_due(self, now: float) -> bool:
        """Yoklama zamanı geldi mi: olağan aralık doldu, hook'suz ajan çalışıyor ya da az önce terminal açıldı."""
        tids = set(self.terminal_pids())
        if tids - self._known_terms:
            self._new_until = now + NEW_TERMINAL_S
        self._known_terms = tids
        return bool(self._waiting_terms) or now < self._new_until or now - self._polled_at >= self.poll_interval

    async def _loop(self) -> None:
        self._polled_at = time.monotonic()
        while True:
            await asyncio.sleep(min(self.poll_interval, FAST_POLL_S))
            with contextlib.suppress(Exception):
                if self._poll_due(time.monotonic()):
                    self._polled_at = time.monotonic()
                    await self.poll_once()
