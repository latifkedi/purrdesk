"""Terminal yöneticisi: aç, kapat, yeniden adlandır, listele; terminal.* komutları ve snapshot. Plan §4.4-§4.5.

Proje kökleri `project_roots`, worktree'ler `list_worktrees` ile gelir (wiring.py bağlar; o zamana dek boş:
yalnız vault kökünde terminal açılır). Arayüz yol yollamaz: proje kimliği + isteğe bağlı worktree kimliği (P8 kimliği).
"""

import asyncio
import contextlib
import logging
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from .. import account_info, paths, protocol as p
from ..config import AccountConfig, Config
from ..ws_control import ControlError, ControlHub
from . import profiles
from . import pty as ptymod
from .job import Job
from .session import InputDelayed, Session, now_ms

LOG = logging.getLogger("masa.terminal")
DEFAULT_COLS, DEFAULT_ROWS = 120, 30
MAX_EXITED = 8  # listede tutulan çıkmış terminal sayısı; en eskisi düşer, halka tamponu serbest kalır
LIMIT_REARM_S = 30.0  # limit bayrağı kalktıktan bu kadar sonra gelen kullanıcı girdisi bayrağı indirir
MONITOR_INTERVAL_S = 3.0  # canlı başlık (/rename) + kabuk alt süreç denetimi aralığı
TITLE_PROMPT_RETRY_S = 0.8  # UserPromptSubmit sonrası jsonl yazımı için tek gecikmeli deneme
SEAL_WRITE_TIMEOUT_S = 5.0  # mühürleme yazımı bloklu terminalde UI komutunu askıda bırakmasın
RESUME_PROFILES = ("claude-surdur", "claude-devam", "claude")
_TOOL_DISPLAY = {
    "claude": "Claude",
    "agy": "Antigravity",
    "antigravity": "Antigravity",
    "codex": "Codex",
    "opencode": "OpenCode",
    "pwsh": "PowerShell",
    "powershell": "PowerShell",
}
ENTER_PROBE_S = 0.4  # kabuğun alt süreci başlatmasına yetecek kadar
_SHELL_NAMES = frozenset({"pwsh", "pwsh.exe", "powershell", "powershell.exe", "cmd", "cmd.exe"})
_PTY_HELPER_PROCS = frozenset({"conhost.exe", "openconsole.exe"})
_TITLE_EVENT_KINDS = frozenset({"session.start", "prompt", "turn.end", "waiting.user", "compact"})
HANDOFF_PROMPT = ("Önceki hesabın kullanım limiti doldu; bu klasörde yarım kalan işe başka hesapla devam ediyoruz. "
                  "Önceki konuşma bu hesaba taşınamadı. Projenin devir notunu ve git durumunu oku, "
                  "kaldığın yeri özetle ve devam et.")


def format_tool_label(profile: str, spec: dict[str, Any] | None = None) -> str:
    """Profil adından okunabilir araç adı ('Claude', 'Antigravity', 'Codex', 'PowerShell')."""
    tool = profiles.profile_tool(profile, spec or {})
    if tool and tool in _TOOL_DISPLAY:
        return _TOOL_DISPLAY[tool]
    low = profile.strip().lower()
    if low in _TOOL_DISPLAY:
        return _TOOL_DISPLAY[low]
    for prefix, label in _TOOL_DISPLAY.items():
        if low.startswith(prefix + "-"):
            return label
    return profile


def check_active_process(pid: int, is_shell: bool) -> bool:
    """Terminal süreç ağacında çalışan canlı iş var mı? Boş kabukta False, çocuk süreç veya ajan açıksa True."""
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
        if not proc.is_running():
            return False
        kids = proc.children(recursive=True)
    except psutil.Error:
        return False
    live_kids = []
    for k in kids:
        try:
            if not k.is_running():
                continue
            name = (k.name() or "").lower()
            if name in _PTY_HELPER_PROCS:
                continue
            live_kids.append(name)
        except psutil.Error:
            continue
    if live_kids:
        return True
    return not is_shell


class Terminal:
    def __init__(self, tid: str, launch_id: str, project_id: str | None, profile: str, cwd: Path,
                 session: Session, *, account_id: str | None = None, account_label: str | None = None,
                 worktree_id: str | None = None, title: str | None = None,
                 has_active_process: bool = False) -> None:
        self.id, self.launch_id, self.project_id, self.profile = tid, launch_id, project_id, profile
        self.cwd, self.session, self.title, self.started_at = cwd, session, title or profile, now_ms()
        self.title_full: str | None = None
        self.user_title: str | None = None  # yalnız terminal.rename
        self.user_renamed = False  # kullanıcı terminal.rename ile ad verdiyse otomatik başlık üstüne yazmaz
        self.has_active_process = has_active_process
        self._title_sig: tuple[int, int] | None = None  # son okunan oturum jsonl (mtime_ns, size)
        self.account_id, self.account_label, self.worktree_id = account_id, account_label, worktree_id
        self.agent: str | None = None  # terminalde çalışan ajan süreci (claude | codex)
        self.limit_reached = False
        self.limit_at = 0.0  # bayrağın kalktığı an (monotonic)
        self.detector: profiles.RateLimitDetector | None = None
        self.last_session_id: str | None = None  # P26: hook'tan bağlanan son Claude oturumu (devir için)
        self.run_closed = False  # çalıştırma kaydı bir kez kapatılır
        self.seal: str | None = None  # P27: waiting | sent | done | timeout
        self.seal_sent_at = 0.0
        self.seal_saw_prompt = False
        self.seal_task: asyncio.Task | None = None
        self.hidden = False  # P30 (K21): gizli oturum
        self.session_ids: set[str] = set()  # bu terminalde görülen tüm Claude oturumları (gizlemede hepsi silinir)
        self.exited_at: int | None = None  # çıkış zamanı (ms): MAX_EXITED sınırında en eski çıkan silinir

    @property
    def pid(self) -> int:
        return self.session.pty.pid

    def model(self) -> p.Terminal:
        s = self.session
        return p.Terminal(
            id=self.id, launch_id=self.launch_id, project_id=self.project_id, profile=self.profile,
            account_id=self.account_id, account_label=self.account_label, worktree_id=self.worktree_id,
            limit_reached=self.limit_reached, seal=self.seal, hidden=self.hidden,
            title=self.title, title_full=None if self.hidden else self.title_full,
            user_title=self.user_title,
            has_active_process=False if s.exited else self.has_active_process,
            agent=None if s.exited else self.agent,  # type: ignore[arg-type]
            cwd=str(self.cwd),
            status="exited" if s.exited else "running", exit_code=s.exit_code,
            started_at=self.started_at, last_activity_at=s.last_activity_at)


class TerminalManager:
    def __init__(self, cfg: Config, hub: ControlHub) -> None:
        self.cfg, self.hub = cfg, hub
        self._custom_max_exited = getattr(cfg, "max_exited", None)
        self.terminals: dict[str, Terminal] = {}
        self._closing_tasks: set[asyncio.Task[None]] = set()
        self._closing_sessions: set[Session] = set()
        # P34: silinmekte olan worktree yolları (normcase); içinde yeni terminal açılamaz (denetim-silme yarışı)
        self.locked_paths: set[str] = set()
        self._starting = 0  # yer ayrılmış, henüz kaydı yapılmamış terminaller (limit yarışı)
        self.project_roots: Callable[[], dict[str, Path]] = dict
        self.project_names: Callable[[], dict[str, str]] = dict
        self._title_tasks: set[asyncio.Task[Any]] = set()
        self._probing: set[str] = set()  # Enter sonrası süreç yoklaması bekleyen terminaller
        self._monitor_task: asyncio.Task[None] | None = None
        self.monitor_interval_s = MONITOR_INTERVAL_S
        self._process_checker: Callable[[int, bool], bool] = check_active_process
        # proje kökü -> worktree'ler (kimlik P8'in: yol özeti); wiring.py git modülüne bağlar. Eşzamanlı: to_thread
        self.list_worktrees: Callable[[Path], list[p.Worktree]] = lambda _root: []
        self.hook_url = f"http://{cfg.host}:{cfg.port}/hook/claude"
        # çalıştırma kaydı kancaları (wiring.py bağlar); hata terminali engellemez, yalnız loglanır
        self.on_open: Callable[[Terminal], None] = lambda _t: None
        self.on_close: Callable[[Terminal], None] = lambda _t: None
        self.on_input: Callable[[str], None] = lambda _tid: None
        self.on_enter: Callable[[str], None] = lambda _tid: None
        self.on_focus: Callable[[str], None] = lambda _tid: None
        self.home: Path | None = None  # testler için ev dizini (None = gerçek USERPROFILE)
        # P33: hesabın resmi kullanımı (hesap kimliği, şimdi ms) -> AccountUsage | None; quota.setup bağlar
        self.official_usage: Callable[[str, int], p.AccountUsage | None] = lambda _aid, _now: None
        # P27: terminale bağlı Claude ajanının durumu (wiring.py registry'ye bağlar); None = bilinmiyor
        self.agent_state: Callable[[str], str | None] = lambda _tid: None
        self.on_change: Callable[[], None] = lambda: None  # P27: düzen anlık görüntüsü için (açıldı/kapandı/adlandı)
        # P30: gizli terminale bağlanan oturum geçmiş dizininden silinir/dışlanır (wiring geçmiş modülüne bağlar)
        self.on_hidden_session: Callable[[str], None] = lambda _sid: None
        # P30 denetim: kalıcı gizlilik işareti ('terminal' | 'session', kimlik): terminal kapanınca/daemon yeniden
        # başlayınca da etkinlik ve ajan satırları salt-okuma istemcisinden gizli kalır (wiring veritabanına bağlar)
        self.on_hidden_mark: Callable[[str, str], None] = lambda _kind, _id: None
        # P30 denetim: hook gelmeyen gizli terminal için (klasör, başlangıç ms): o pencerede dizine girmiş oturumlar silinir
        self.on_hidden_window: Callable[[str, int], None] = lambda _cwd, _since: None
        # P32: kalıcı terminal kaydı (termlog.setup bağlar). Gizli terminal hiç yazılmaz.
        self.recorder: Any = None
        self.on_record_start: Callable[[Terminal], None] = lambda _t: None
        self.on_record_drop: Callable[[str], None] = lambda _tid: None
        # pencere kalıcı kaydı (terminal kimliği, Claude klasör adı, başlangıç sn, bitiş sn | None); wiring veritabanına bağlar
        self.on_window: Callable[[str, str, float, float | None], None] = lambda *_a: None
        self._windows: dict[str, tuple[str, float]] = {}  # açık pencereler: terminal kimliği -> (klasör adı, başlangıç sn)

    def register(self) -> None:
        self.hub.register("terminal.open", self.open)
        self.hub.register("terminal.close", self.close)
        self.hub.register("terminal.rename", self.rename)
        self.hub.register("terminal.focus", self.focus)
        self.hub.register("terminal.continue", self.continue_)
        self.hub.register("terminal.seal", self.seal)
        self.hub.register("terminal.seal_cancel", self.seal_cancel)
        self.hub.register("terminal.set_hidden", self.set_hidden)
        self.hub.register_snapshot("terminals", self.list)
        self.hub.shutdown_hooks.append(self.shutdown)

    @staticmethod
    def _notify(hook: Callable[[Any], None], arg: Any, what: str = "terminal çalıştırma kaydı") -> None:
        try:
            hook(arg)
        except Exception as e:  # kanca hatası terminali etkilemez; içerik loglanmaz
            LOG.warning("%s başarısız (%s)", what, type(e).__name__)

    def notify_input(self, tid: str, *, enter: bool = False) -> None:
        """Terminal soketinden girdi gelince bağlanan dikkat temizleme kancasını çağırır.

        `enter`: kabukta komut başlamış olabilir; kapatma onayı izleyicinin sonraki turunu beklemesin.

        P26: limit bayrağı kalkalı LIMIT_REARM_S geçtiyse kullanıcı aynı terminalde sürdürüyor demektir;
        bayrak iner ve algılayıcı yeniden kurulur (kalıcı 'limit doldu' kalmaz)."""
        term = self.terminals.get(tid)
        if term is not None and term.limit_reached and time.monotonic() - term.limit_at >= LIMIT_REARM_S:
            term.limit_reached = False
            if term.detector is not None:
                term.detector.reset()
            self.hub.publish("terminal.updated", term.model())
        if enter and term is not None:
            if term.detector is not None and term.detector.muted:
                term.detector.reset()
            self._schedule_probe(term)
            self._notify(self.on_enter, tid, "ajan eşlemesi")
        self._notify(self.on_input, tid, "terminal dikkat temizliği")

    def _schedule_probe(self, term: Terminal) -> None:
        """Enter'dan kısa süre sonra yalnız bu kabuğun alt süreçlerine bakar (terminal başına en çok bir bekleyen)."""
        if term.id in self._probing or term.has_active_process or not self._is_shell_profile(term.profile):
            return

        async def _run() -> None:
            try:
                await asyncio.sleep(ENTER_PROBE_S)
                active = await asyncio.to_thread(self._process_checker, term.pid, True)
            except Exception as e:  # izleyicinin olağan turu yine bakar
                LOG.warning("terminal süreç yoklaması başarısız (%s)", type(e).__name__)
                return
            finally:
                self._probing.discard(term.id)
            if active and self.terminals.get(term.id) is term:
                self._set_active(term, True)

        self._probing.add(term.id)
        task = asyncio.create_task(_run())
        self._title_tasks.add(task)
        task.add_done_callback(self._title_tasks.discard)

    def _set_active(self, term: Terminal, active: bool) -> None:
        if not term.session.exited and term.has_active_process != active:
            term.has_active_process = active
            self.hub.publish("terminal.updated", term.model())

    def set_agent(self, tid: str, agent: str | None) -> None:
        """Ajan yoklaması: bu terminalde Claude ya da Codex süreci çalışıyor mu."""
        term = self.terminals.get(tid)
        if term is not None and not term.session.exited and term.agent != agent:
            term.agent = agent
            self.hub.publish("terminal.updated", term.model())

    # --- P26: hesap bilgisi, otomatik geçiş, sürdürme ---

    def _accounts(self) -> tuple[Any, ...]:
        return tuple(getattr(self.cfg, "accounts", ()))

    def _switch(self) -> Any:
        from ..config import AccountSwitchConfig

        return getattr(self.cfg, "account_switch", None) or AccountSwitchConfig()

    def _account_state(self) -> tuple[dict[str, p.AccountUsage | None], dict[str, bool | None]]:
        """Hesap başı kullanım ve giriş durumu (dosya okuması; to_thread içinde çağrılır)."""
        from ..accounts import login_state
        from ..wiring import merge_usage

        now = int(time.time() * 1000)
        usage: dict[str, p.AccountUsage | None] = {}
        logged: dict[str, bool | None] = {}
        for acc in self._accounts():
            # arayüzde görünen yüzdeyle aynı kaynak: yalnız önbelleğe bakılırsa dolu hesap boş sanılıp seçilirdi
            official = self.official_usage(acc.id, now) if acc.tool == "claude" else None
            usage[acc.id] = merge_usage(official, account_info.read_account_info(acc, now, self.home)[1])
            logged[acc.id] = login_state(acc, home=self.home)
        return usage, logged

    async def _auto_account(self, account: AccountConfig | None) -> AccountConfig | None:
        """Otomatik geçiş açıksa ve seçilen hesap eşiği aştıysa sıradaki uygun hesap; uygun yoksa seçilen kalır."""
        sw = self._switch()
        if account is None or not sw.auto:
            return account
        usage, logged = await asyncio.to_thread(self._account_state)
        if not account_info.is_full(account.id, usage.get(account.id), sw):
            return account
        nxt = account_info.pick_account(self._accounts(), account.tool, account.id, usage=usage,
                                        logged_in=logged, switch=sw, skip_start=True)
        if nxt is None:
            return account  # tümü dolu / tek hesap: kullanıcının seçimi değişmez
        LOG.info("otomatik hesap geçişi: %s -> %s", account.id, nxt)
        return next(a for a in self._accounts() if a.id == nxt)

    def relabel(self) -> None:
        """Hesap yeniden adlandırılınca açık terminallerin etiketini canlı listeden günceller ve yayınlar."""
        labels = {a.id: a.label for a in self._accounts()}
        for term in self.terminals.values():
            if term.account_id in labels and labels[term.account_id] != term.account_label:
                term.account_label = labels[term.account_id]
                self.hub.publish("terminal.updated", term.model())

    def _changed(self) -> None:
        self._notify(lambda _x: self.on_change(), None, "düzen kaydı")

    def bind_session(self, launch_id: str, session_id: str) -> None:
        for term in self.terminals.values():
            if term.launch_id == launch_id:
                term.session_ids.add(session_id)
                if term.hidden:
                    self._notify(lambda a: self.on_hidden_mark(*a), ("session", session_id), "gizlilik işareti")
                    self._notify(self.on_hidden_session, session_id, "gizli oturum")
                if term.last_session_id != session_id:
                    term.last_session_id = session_id
                    term._title_sig = None
                    self._changed()
                if not term.hidden and not getattr(term, "user_renamed", False):
                    self.schedule_title_refresh(term.id)
                return

    def _is_shell_profile(self, profile_name: str) -> bool:
        spec = self.cfg.profiles.get(profile_name) or {}
        if profiles.profile_tool(profile_name, spec) is not None:
            return False
        cmd = Path(str(spec.get("command", profile_name))).name.lower()
        return cmd in _SHELL_NAMES

    def _default_title(self, profile_name: str, project_id: str | None, cwd: Path, hidden: bool) -> str:
        from ..history.ingest import DISPLAY_TITLE_LEN, truncate_title
        spec = self.cfg.profiles.get(profile_name) or {}
        tool = format_tool_label(profile_name, spec)
        if hidden or self.default_hidden(cwd):
            return tool
        if project_id:
            loc = self.project_names().get(project_id) or project_id
        else:
            loc = "Şef"
        return truncate_title(f"{tool} · {loc}", DISPLAY_TITLE_LEN)

    def _can_auto_title(self, term: Terminal) -> bool:
        if term.hidden or getattr(term, "user_renamed", False) or not term.last_session_id or not self._is_claude(term):
            return False
        if self.default_hidden(term.cwd):
            return False
        if term.project_id is not None:
            roots = self.project_roots()
            if roots and term.project_id not in roots:
                return False
        return True

    async def refresh_title(self, tid: str, *, force: bool = False) -> bool:
        """Canlı Claude terminalinin başlığını oturum jsonl'inden tazeler (öncelik: custom-title > summary > ilk istem)."""
        from ..history.ingest import read_session_title
        term = self.terminals.get(tid)
        if term is None or not self._can_auto_title(term):
            return False
        sid = term.last_session_id
        if not sid:
            return False
        prev_sig = None if force else getattr(term, "_title_sig", None)
        vault_name = Path(self.cfg.vault_root).name

        def _probe() -> tuple[tuple[int, int] | None, tuple[str, str] | None]:
            path = self.session_file(term, sid)
            if path is None:
                return None, None
            try:
                st = path.stat()
            except OSError:
                return None, None
            sig = (st.st_mtime_ns, st.st_size)
            if prev_sig is not None and sig == prev_sig:
                return sig, None
            return sig, read_session_title(path, vault_name=vault_name)

        try:
            sig, got = await asyncio.to_thread(_probe)
        except Exception:  # noqa: BLE001 - başlık yardımcı bilgi; hata terminali etkilemez
            return False
        cur = self.terminals.get(tid)
        if cur is None or cur is not term or not self._can_auto_title(cur) or cur.last_session_id != sid:
            return False
        if sig is not None:
            cur._title_sig = sig
        if got is None:
            return False
        short, full = got
        if short == cur.title and full == cur.title_full:
            return False
        cur.title = short
        cur.title_full = full
        self._changed()
        self.hub.publish("terminal.updated", cur.model())
        return True

    def schedule_title_refresh(self, tid: str, *, delay: float = 0.0, force: bool = False) -> None:
        term = self.terminals.get(tid)
        if term is None or not self._can_auto_title(term):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _run() -> None:
            if delay > 0:
                await asyncio.sleep(delay)
            await self.refresh_title(tid, force=force)

        task = loop.create_task(_run())
        self._title_tasks.add(task)
        task.add_done_callback(self._title_tasks.discard)

    def sync_session_titles(self) -> None:
        """Geçmiş taraması tamamlandığında açık Claude terminallerinin başlıklarını tazeler."""
        for term in list(self.terminals.values()):
            if not term.session.exited and self._can_auto_title(term):
                self.schedule_title_refresh(term.id)

    def agent_event(self, tid: str, state: str, kind: str) -> None:
        """Registry her ajan olayında çağırır: mühürleme + canlı başlık tazeleme."""
        self.seal_event(tid, state, kind)
        if kind in _TITLE_EVENT_KINDS:
            self.schedule_title_refresh(tid)
            if kind == "prompt":
                # UserPromptSubmit kancası jsonl yazımından birkaç yüz ms önce gelebilir
                self.schedule_title_refresh(tid, delay=TITLE_PROMPT_RETRY_S)

    async def poll_monitor_once(self) -> None:
        """Açık terminallerin aktif alt süreç durumunu ve Claude `/rename` başlık değişikliklerini yoklar."""
        running = [t for t in list(self.terminals.values()) if not t.session.exited]
        if not running:
            return
        checks = [(t.id, t.pid, self._is_shell_profile(t.profile)) for t in running]

        def _probe_procs() -> dict[str, bool]:
            return {tid: self._process_checker(pid, is_shell) for tid, pid, is_shell in checks}

        try:
            states = await asyncio.to_thread(_probe_procs)
        except Exception:  # noqa: BLE001
            states = {}
        for tid, active in states.items():
            term = self.terminals.get(tid)
            if term is not None:
                self._set_active(term, active)
        for term in running:
            if self._can_auto_title(term):
                await self.refresh_title(term.id)

    async def start_monitor(self) -> None:
        if self._monitor_task is None:
            self._monitor_task = asyncio.create_task(self._monitor_loop())

    async def stop_monitor(self) -> None:
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._monitor_task
            self._monitor_task = None
        for task in list(self._title_tasks):
            task.cancel()
        self._title_tasks.clear()

    async def _monitor_loop(self) -> None:
        while True:
            await asyncio.sleep(self.monitor_interval_s)
            try:
                await self.poll_monitor_once()
            except Exception:  # noqa: BLE001
                LOG.warning("terminal izleyici turu başarısız", exc_info=False)

    def session_file(self, term: Terminal, session_id: str) -> Path | None:
        """P27: terminalin hesabındaki oturum jsonl'i (yoksa None). Dosya okuması: to_thread içinde çağrılır."""
        acc = next((a for a in self._accounts() if a.id == term.account_id), None)
        return account_info.find_session(account_info.claude_config_dir(acc, self.home), term.cwd, session_id)

    # --- P30: gizli oturum (K21) ---

    def default_hidden(self, cwd: Path) -> bool:
        """Klasör vault'un `ozel/` ya da `.depolar/` klasörü altındaysa varsayılan gizli. P29 ile aynı kural:
        `ozel.` / `ozel ` varyantları ve özel klasöre çıkan junction da özeldir."""
        from ..history.ingest import is_private_cwd

        if is_private_cwd(str(cwd), Path(self.cfg.vault_root).name):
            return True
        try:
            rel = Path(cwd).resolve().relative_to(Path(self.cfg.vault_root).resolve())
        except (OSError, ValueError):
            return False
        return bool(rel.parts) and rel.parts[0].rstrip(" .").casefold() in ("ozel", ".depolar")

    def hidden_terminal_ids(self) -> set[str]:
        return {tid for tid, t in self.terminals.items() if t.hidden}

    def hidden_session_ids(self) -> set[str]:
        return {sid for t in self.terminals.values() if t.hidden for sid in t.session_ids}

    def _mark_hidden(self, term: Terminal) -> None:
        """Gizli terminal: kalıcı işaret + (hook gelmezse) klasör/zaman penceresi. Kimlik bağlanana kadar o penceredeki
        dökümler dizine girmez (history karantinası); kimlik bağlanınca oturum zaten bayraklanır."""
        self._notify(lambda a: self.on_hidden_mark(*a), ("terminal", term.id), "gizlilik işareti")
        for sid in sorted(term.session_ids):
            self._notify(lambda a: self.on_hidden_mark(*a), ("session", sid), "gizlilik işareti")
        win = (account_info.project_dir_name(term.cwd), term.started_at / 1000.0)
        self._windows[term.id] = win
        self._notify(lambda a: self.on_window(*a), (term.id, win[0], win[1], None), "gizli pencere")

    def _close_window(self, tid: str) -> None:
        win = self._windows.pop(tid, None)
        if win is not None:
            self._notify(lambda a: self.on_window(*a), (tid, win[0], win[1], time.time()), "gizli pencere")

    def _record_begin(self, term: Terminal) -> None:
        if self.recorder is not None:
            self.recorder.unblock(term.id)
            self._notify(self.on_record_start, term, "terminal kaydı üst verisi")

    def _record_purge(self, tid: str) -> None:
        """Gizlendi: kayıt dosyaları ve üst veri silinir, terminal bloklanır (K21)."""
        if self.recorder is not None:
            self.recorder.purge(tid)
            self._notify(self.on_record_drop, tid, "terminal kaydı silme")

    def _record_end(self, tid: str) -> None:
        if self.recorder is not None:
            self.recorder.finish(tid)

    def _apply_hidden(self, term: Terminal, hidden: bool) -> None:
        term.hidden = hidden
        if hidden:
            term.title_full = None
            term._title_sig = None
            if not getattr(term, "user_renamed", False):
                term.title = self._default_title(term.profile, term.project_id, term.cwd, True)
            self._record_purge(term.id)
            self._mark_hidden(term)
            for sid in sorted(term.session_ids):
                self._notify(self.on_hidden_session, sid, "gizli oturum")
            self._notify(lambda a: self.on_hidden_window(*a), (str(term.cwd), term.started_at), "gizli pencere")
        else:
            self._close_window(term.id)
            self._record_begin(term)
            if not getattr(term, "user_renamed", False):
                term.title = self._default_title(term.profile, term.project_id, term.cwd, False)
                self.schedule_title_refresh(term.id, force=True)

    async def set_hidden(self, params: p.TerminalHiddenParams) -> p.Terminal:
        term = self._require(params.id)
        if term.hidden != params.hidden:
            self._apply_hidden(term, params.hidden)
            self._changed()
        model = term.model()
        self.hub.publish("terminal.updated", model)
        return model

    # --- P27: mühürle ve kapat ---

    def _is_claude(self, term: Terminal) -> bool:
        acc = next((a for a in self._accounts() if a.id == term.account_id), None)
        tool = acc.tool if acc else profiles.profile_tool(term.profile, self.cfg.profiles.get(term.profile) or {})
        return tool == "claude"

    def _seal_set(self, term: Terminal, value: str | None) -> None:
        term.seal = value
        if value in (None, "done", "timeout") and term.seal_task is not None:
            if term.seal_task is not asyncio.current_task():
                term.seal_task.cancel()
            term.seal_task = None
        self.hub.publish("terminal.updated", term.model())

    async def _seal_write(self, term: Terminal) -> None:
        term.seal_sent_at, term.seal_saw_prompt = time.monotonic(), False
        self._seal_set(term, "sent")
        entered = False
        try:
            await asyncio.wait_for(
                term.session.write(getattr(self.cfg, "seal_prompt", "") or "Devir notunu güncelle."),
                timeout=SEAL_WRITE_TIMEOUT_S)
            await asyncio.sleep(0.15)  # TUI metni yapıştırma olarak alır; Enter ayrı gönderilir
            entered = True
            await asyncio.wait_for(term.session.write("\r"), timeout=SEAL_WRITE_TIMEOUT_S)
        except TimeoutError as e:
            LOG.warning("mühürleme yazımı zaman aşımı %s", term.id)
            if isinstance(e, InputDelayed) and not entered and not e.withdraw():
                # metnin yazımı başlamış, geri alınamaz: istem kutusunda yarım kalmasın diye Enter hemen arkasına girer
                with contextlib.suppress(TimeoutError):
                    await term.session.write("\r")
            self._seal_set(term, "timeout")

    async def seal(self, params: p.TerminalSealParams) -> p.Terminal:
        term = self._require(params.id)
        if term.session.exited:
            raise ControlError("bad_request", "terminal çalışmıyor")
        if not self._is_claude(term):
            raise ControlError("bad_request", "mühürleme yalnız Claude terminalinde")
        if term.seal in ("waiting", "sent"):
            return term.model()
        timeout = float(getattr(self.cfg, "seal_timeout_s", 300.0))

        async def _expire() -> None:
            await asyncio.sleep(timeout)
            if term.seal in ("waiting", "sent"):
                LOG.info("mühürleme süresi doldu %s", term.id)
                self._seal_set(term, "timeout")

        term.seal_task = asyncio.create_task(_expire())
        # ajan çalışıyorsa (ya da izin bekliyorsa) istem yazılmaz; tur bitince (your_turn) yazılır
        if self.agent_state(term.id) in ("starting", "running", "tool", "permission"):
            self._seal_set(term, "waiting")
        else:
            await self._seal_write(term)
        return term.model()

    async def seal_cancel(self, params: p.TerminalSealParams) -> p.Terminal:
        term = self._require(params.id)
        if term.seal is not None and term.seal != "done":
            self._seal_set(term, None)
        return term.model()

    def seal_event(self, tid: str, state: str, kind: str) -> None:
        """Registry her ajan olayında çağırır. İstem yazıldıktan sonraki ilk tur sonu = mühürlendi."""
        term = self.terminals.get(tid)
        if term is None or term.seal not in ("waiting", "sent") or term.session.exited:
            return
        if term.seal == "waiting":
            if state in ("your_turn", "error") and kind in ("turn.end", "turn.error", "waiting.user", "poll"):
                term.seal = "sent"  # ikinci olay ikinci kez yazmasın
                asyncio.get_running_loop().create_task(self._seal_write(term))
            return
        if kind == "prompt":
            term.seal_saw_prompt = True
            return
        # prompt hook'u gelmese de yazdıktan 2 sn sonraki tur sonu kabul (geç gelen eski Stop'u saymamak için)
        if kind == "turn.end" and (term.seal_saw_prompt or time.monotonic() - term.seal_sent_at > 2.0):
            LOG.info("terminal mühürlendi %s", term.id)
            self._seal_set(term, "done")
            self._start_close_task(term, True)  # tur bitti, jsonl yazıldı; kayıt listede kalır (Temiz başlat)

    # --- P27: oturum geri yükleme ---

    async def open_restored(self, item: p.RestoreItem, resume_sid: str | None) -> p.Terminal:
        """Kaydedilmiş terminali aynı profil/proje/hesapla açar; Claude için `--resume`. Otomatik hesap geçişi yok
        (oturum o hesabın dizininde)."""
        profile_name = item.profile
        extra: dict[str, str] = {}
        codex = item.profile == "codex"
        item_plan = profiles.plan_mode(self.cfg.profiles.get(item.profile) or {}) or item.profile.startswith("claude-plan")
        if resume_sid and codex:
            if "codex-surdur" not in self.cfg.profiles:
                raise ControlError("forbidden_profile", "sürdürme profili yok")
            profile_name = "codex-surdur"
            extra["MASA_RESUME_ID"] = resume_sid
        elif resume_sid:
            if item_plan:
                # 0.5.0: plan modu geri yüklemede sürdürme profiliyle korunur; claude-surdur'a yükselmez
                rp = "claude-plan-surdur" if "claude-plan-surdur" in self.cfg.profiles else (
                    profile_name if profiles.plan_mode(self.cfg.profiles.get(profile_name) or {}) else
                    next((n for n, s in self.cfg.profiles.items() if profiles.plan_mode(s)), ""))
                if rp == "claude-plan-surdur":
                    profile_name = rp
                    extra["MASA_RESUME_ID"] = resume_sid
                elif rp:
                    profile_name = rp
                    resume_sid = None  # plan modlu taze oturum; tam yetkili profile düşülmez
                else:
                    raise ControlError("forbidden_profile", "plan sürdürme profili yok")
            else:
                resume_profile = next((n for n in RESUME_PROFILES if n in self.cfg.profiles and n != "claude"
                                       and n != "claude-devam"), "")
                if resume_profile:
                    profile_name = resume_profile
                    extra["MASA_RESUME_ID"] = resume_sid
                elif "claude" in self.cfg.profiles:
                    profile_name = "claude"
                    resume_sid = None
                else:
                    raise ControlError("forbidden_profile", "sürdürme profili yok")
        elif profile_name in ("claude-surdur", "claude-ilk") and "claude" in self.cfg.profiles:
            profile_name = "claude"
        profile = self.cfg.profiles.get(profile_name)
        if profile is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        params = p.TerminalOpenParams(project_id=item.project_id, profile=profile_name,
                                      worktree_id=item.worktree_id, account_id=item.account_id,
                                      hidden=True if item.hidden else None)
        account = self._resolve_account(params, profile)
        cwd = await self._cwd(item.project_id, item.worktree_id)
        running = sum(not t.session.exited for t in self.terminals.values())
        if running + self._starting >= self.cfg.max_terminals:
            raise ControlError("limit_reached", f"en çok {self.cfg.max_terminals} terminal")
        self._starting += 1
        try:
            model = await self._start(params, profile, cwd, account, extra_env=extra)
        finally:
            self._starting -= 1
        term = self.terminals[model.id]
        if resume_sid:
            term.last_session_id = resume_sid
            term.session_ids.add(resume_sid)
            if term.hidden:
                self._notify(lambda a: self.on_hidden_mark(*a), ("session", resume_sid), "gizlilik işareti")
                self._notify(self.on_hidden_session, resume_sid, "gizli oturum")
        if item.title and item.title != item.profile and not term.hidden:
            term.title = item.title[:80]  # kullanıcının verdiği ad `user_title`dadır: bu ad otomatik başlığa açık kalır
            model = term.model()
            self.hub.publish("terminal.updated", model)
        if item.user_title and not term.hidden:
            term.title = term.user_title = item.user_title[:80]
            term.title_full, term.user_renamed = None, True
            model = term.model()
            self.hub.publish("terminal.updated", model)
        if resume_sid and not term.hidden:
            self.schedule_title_refresh(term.id)
        return model

    async def continue_(self, params: p.TerminalContinueParams) -> p.Terminal:
        """Limit dolan terminalin işini başka hesapta sürdürür.

        Claude: kaynak oturumun jsonl'i hedef hesabın projects/<cwd> klasörüne kopyalanır ve `claude --resume <id>`
        açılır; oturum bilinmiyor/kopyalanamıyorsa devir mesajıyla yeni oturum. Diğer araçlar: aynı profil.
        """
        src = self._require(params.id)
        accounts = self._accounts()
        cur = next((a for a in accounts if a.id == src.account_id), None)
        tool = cur.tool if cur else profiles.profile_tool(src.profile, self.cfg.profiles.get(src.profile) or {})
        if tool is None:
            raise ControlError("bad_request", "bu terminal bir AI hesabına bağlı değil")
        if params.account_id is not None:
            target = next((a for a in accounts if a.id == params.account_id and a.tool == tool), None)
            if target is None:
                raise ControlError("not_found", "hesap yok")
        else:
            usage, logged = await asyncio.to_thread(self._account_state)
            nid = account_info.pick_account(accounts, tool, src.account_id, usage=usage, logged_in=logged,
                                            switch=self._switch(), skip_start=True)
            if nid is None:
                raise ControlError("limit_reached", "uygun hesap yok: tüm hesaplar dolu ya da giriş yapılmamış")
            target = next(a for a in accounts if a.id == nid)
        if target.id == src.account_id:
            raise ControlError("bad_request", "hedef hesap aynı")
        extra: dict[str, str] = {}
        profile_name = src.profile
        if tool == "claude":
            src_spec = self.cfg.profiles.get(src.profile) or {}
            if profiles.plan_mode(src_spec) or str(src.profile).startswith("claude-plan"):
                # 0.5.0: plan oturumu sürdürmede plan modunda kalır (claude-surdur tam yetkiye yükseltmez)
                profile_name = "claude-plan-surdur" if "claude-plan-surdur" in self.cfg.profiles else src.profile
            else:
                profile_name = next((n for n in RESUME_PROFILES if n in self.cfg.profiles), src.profile)
            sid = src.last_session_id
            copied = False
            if sid:  # hesapsız terminal (cur None) ev dizinindeki ~/.claude'u kullanmıştır
                copied = await asyncio.to_thread(
                    account_info.copy_session, account_info.claude_config_dir(cur, self.home),
                    account_info.claude_config_dir(target, self.home), src.cwd, sid)
            if copied and sid:
                extra["MASA_RESUME_ID"] = sid
            else:
                extra["MASA_FIRST_PROMPT"] = HANDOFF_PROMPT
            LOG.info("terminal sürdürme %s -> hesap %s (oturum %s)", src.id, target.id,
                     "taşındı" if copied else "taşınamadı, devir mesajı")
        profile = self.cfg.profiles.get(profile_name)
        if profile is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        open_params = p.TerminalOpenParams(project_id=src.project_id, profile=profile_name,
                                           worktree_id=src.worktree_id, account_id=target.id,
                                           hidden=True if src.hidden else None)
        running = sum(not t.session.exited for t in self.terminals.values())
        if running + self._starting >= self.cfg.max_terminals:
            raise ControlError("limit_reached", f"en çok {self.cfg.max_terminals} terminal")
        self._starting += 1
        try:
            model = await self._start(open_params, profile, src.cwd, target, extra_env=extra)
        finally:
            self._starting -= 1
        if (moved := extra.get("MASA_RESUME_ID")) and (term := self.terminals.get(model.id)) is not None:
            # Hook gelmeden (ör. güven sorusu beklerken) uygulama kapansa da oturum bu terminalle geri gelir.
            term.last_session_id = moved
            term.session_ids.add(moved)
        if src.user_title and (term := self.terminals.get(model.id)) is not None:
            # Aynı iş sürüyor: kullanıcının verdiği ad da yeni terminale geçer (bildirim ve geri yükleme bu adı kullanır).
            term.title = term.user_title = src.user_title
            term.title_full, term.user_renamed = None, True
            self._changed()
            model = term.model()
            self.hub.publish("terminal.updated", model)
        return model

    def _close_run(self, term: Terminal) -> None:
        if not term.run_closed:
            term.run_closed = True
            self._notify(self.on_close, term)

    def close_runs(self) -> None:
        """Hâlâ açık görünen çalıştırmaları kapatır (daemon kapanışı); çıkış kodu bilinmiyorsa None kalır."""
        for term in list(self.terminals.values()):
            self._close_run(term)
            self._close_window(term.id)
        # Ani kapanışta arka planda süren kapatma işleri varsa Job'u hemen kapat.
        for session in list(self._closing_sessions):
            session.job.close()

    def list(self) -> list[p.Terminal]:
        return [t.model() for t in self.terminals.values()]

    def get(self, tid: str) -> Terminal | None:
        return self.terminals.get(tid)

    async def _cwd(self, project_id: str | None, worktree_id: str | None) -> Path:
        if project_id is None:
            if worktree_id is not None:
                raise ControlError("forbidden_cwd", "worktree yalnız bir projeyle seçilir")
            chef = getattr(self.cfg, "chef_cwd", self.cfg.vault_root)
            allowed = [chef]
            target = chef
        else:
            root = self.project_roots().get(project_id)
            if root is None:
                names_fn = getattr(self, "project_names", None)
                if callable(names_fn) and project_id in names_fn():
                    raise ControlError(
                        "not_found",
                        "Proje kartında klasör tanımlı değil. Kartın frontmatter'ına klasör ekle veya şef terminalini kullan.",
                    )
                raise ControlError("not_found", "proje yok")
            if not paths.under(root, self.cfg.code_root):
                raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında")
            found = await asyncio.to_thread(self.list_worktrees, root) if worktree_id else []
            # git çıktısına güvenilmez: worktree yolu da proje dizinleriyle aynı kök denetiminden geçer
            trees = {w.id: Path(w.path) for w in found if paths.under(w.path, self.cfg.code_root)}
            target = root if worktree_id is None else trees.get(worktree_id)
            if target is None:
                raise ControlError("forbidden_cwd", "worktree bu projenin değil")
            allowed = [root, *trees.values()]
        if not os.path.isdir(paths.real_path(target)):
            raise ControlError("not_found", f"Çalışma klasörü bulunamadı: {target}. Kurulum sihirbazından bir klasör seç.")
        if not profiles.cwd_allowed(target, allowed):
            raise ControlError("forbidden_cwd", "çalışma dizini izinli değil")
        resolved = Path(target).resolve()
        if self.locked_paths:
            probe = os.path.normcase(str(resolved))
            if any(probe == lk or probe.startswith(lk.rstrip("\\/") + os.sep) for lk in self.locked_paths):
                raise ControlError("busy", "worktree hazırlanıyor ya da siliniyor", message_code="worktree_locked")
        return resolved

    def _resolve_account(self, params: p.TerminalOpenParams, profile: dict) -> AccountConfig | None:
        if params.account_id is None:
            return None
        acc = next((a for a in getattr(self.cfg, "accounts", ()) if a.id == params.account_id), None)
        if acc is None:
            raise ControlError("not_found", "hesap yok")
        ptool = profiles.profile_tool(params.profile, profile)
        if ptool is not None and acc.tool != ptool:
            raise ControlError("bad_request", "hesap bu profille uyumlu değil")
        return acc

    async def open(self, params: p.TerminalOpenParams, extra_env: dict[str, str] | None = None) -> p.Terminal:
        profile = self.cfg.profiles.get(params.profile)
        if profile is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        account = self._resolve_account(params, profile)
        if account is not None and params.profile not in self._login_profiles():
            account = await self._auto_account(account)
        cwd = await self._cwd(params.project_id, params.worktree_id)
        # denetim ile yer ayırma arasında await yok: eşzamanlı açmalar sınırı aşamaz
        running = sum(not t.session.exited for t in self.terminals.values())
        if running + self._starting >= self.cfg.max_terminals:
            raise ControlError("limit_reached", f"en çok {self.cfg.max_terminals} terminal")
        self._starting += 1
        try:
            return await self._start(params, profile, cwd, account, extra_env)
        finally:
            self._starting -= 1

    def _login_profiles(self) -> set[str]:
        """Giriş terminali otomatik geçişe uğramaz (kullanıcı bilerek o hesaba giriş yapıyor)."""
        return {"codex-giris", "opencode-giris"}

    async def _start(self, params: p.TerminalOpenParams, profile: dict, cwd: Path,
                     account: AccountConfig | None = None, extra_env: dict[str, str] | None = None) -> p.Terminal:
        tid, launch_id = uuid.uuid4().hex[:12], uuid.uuid4().hex
        with contextlib.suppress(Exception):  # bayat PATH: Masa dışında sonradan kurulan claude/codex/opencode bulunsun
            from ..setup.pathenv import refresh_process_path
            refresh_process_path()
        env = profiles.build_env(
            tid, launch_id, params.project_id, self.hook_url,
            profile_env=profile.get("env"),
            account_env=account.env if account else None,
            account_id=account.id if account else None,
            home_tool=profiles.home_tool_for(params.profile, profile, account),
            extra_env=extra_env,
            tool=profiles.env_tool(params.profile, profile, account.tool if account else None),
        )
        argv = profiles.build_argv(profile)
        job = Job()
        try:
            pty = await asyncio.to_thread(ptymod.spawn, argv, str(cwd), env, DEFAULT_COLS, DEFAULT_ROWS)
        except Exception:
            job.close()
            LOG.exception("terminal başlatılamadı: profil %s", params.profile)
            raise ControlError("internal", "terminal başlatılamadı") from None
        if not job.assign_tree(pty.pid):  # S1: hemen ata, sonra soyu tara
            job.close()
            pty.close()
            raise ControlError("internal", "terminal Job'a atanamadı")
        detector = profiles.RateLimitDetector(muted="MASA_RESUME_ID" in (extra_env or {}))
        term_ref: list[Terminal | None] = [None]

        def on_output(data: bytes) -> None:
            rec, t0 = self.recorder, term_ref[0]
            if rec is not None and t0 is not None and not t0.hidden:
                rec.feed(tid, data)  # bloklamaz: kuyruk dolarsa parça düşer
            if detector.feed(data) and (t := term_ref[0]) is not None and not t.limit_reached:
                t.limit_reached, t.limit_at = True, time.monotonic()
                self.hub.publish("terminal.updated", t.model())

        session = Session(pty, job, asyncio.get_running_loop(), self._exited, DEFAULT_COLS, DEFAULT_ROWS,
                          on_output=on_output)
        hidden = params.hidden if params.hidden is not None else self.default_hidden(cwd)
        term = Terminal(
            tid, launch_id, params.project_id, params.profile, cwd, session,
            account_id=account.id if account else None,
            account_label=account.label if account else None,
            worktree_id=params.worktree_id,
            title=self._default_title(params.profile, params.project_id, cwd, hidden),
            has_active_process=not self._is_shell_profile(params.profile),
        )
        term.detector = detector
        term.hidden = hidden
        if term.hidden:
            self._mark_hidden(term)
        else:
            self._record_begin(term)
        term_ref[0] = term
        self.terminals[tid] = term
        LOG.info("terminal açıldı %s profil %s", tid, params.profile)
        self._notify(self.on_open, term)
        self._changed()
        model = term.model()
        self.hub.publish("terminal.opened", model)
        return model

    @property
    def max_exited(self) -> int:
        custom = getattr(self, "_custom_max_exited", None)
        if custom is not None and custom != 8:
            return custom
        return MAX_EXITED

    @max_exited.setter
    def max_exited(self, value: int) -> None:
        self._custom_max_exited = value

    def _exited(self, session: Session) -> None:
        for t in self.terminals.values():
            if t.session is session:
                t.exited_at = now_ms()
                LOG.info("terminal çıktı %s kod %s", t.id, session.exit_code)
                self.hub.publish("terminal.exited", p.TerminalExited(id=t.id, exit_code=session.exit_code))
                self._close_window(t.id)
                self._close_run(t)
                self._record_end(t.id)
                if t.seal in ("waiting", "sent"):  # elle çıkıldı: mühürleme biter
                    t.seal = None
                if t.seal_task is not None:
                    t.seal_task.cancel()
                    t.seal_task = None
                self._changed()
                break
        exited = sorted(
            ((t.exited_at if t.exited_at is not None else 0, i, tid)
             for i, (tid, t) in enumerate(self.terminals.items()) if t.session.exited))
        limit = self.max_exited
        for _at, _i, tid in exited[:max(0, len(exited) - limit)]:
            del self.terminals[tid]  # en eski çıkmış kayıtlar düşer

    def _require(self, tid: str) -> Terminal:
        term = self.terminals.get(tid)
        if term is None:
            raise ControlError("not_found", "terminal yok")
        return term

    async def close(self, params: p.TerminalCloseParams) -> p.Empty:
        term = self._require(params.id)
        self.terminals.pop(params.id, None)
        self._close_window(params.id)
        self._record_end(params.id)
        if term.seal_task is not None:
            term.seal_task.cancel()
            term.seal_task = None
        self._close_run(term)
        self._changed()
        self._start_close_task(term, params.force)
        return p.Empty()

    def _start_close_task(self, term: Terminal, force: bool) -> asyncio.Task[None]:
        session = term.session
        self._closing_sessions.add(session)

        async def _runner() -> None:
            try:
                await session.close(force)
            except Exception:
                LOG.exception("terminal arka plan kapatma başarısız: %s", term.id)
            finally:
                self._closing_sessions.discard(session)
                if term.id not in self.terminals:  # kapanırken gelen son çıktı (^C, exit) kaydı yeniden açmıştır
                    self._record_end(term.id)

        task = asyncio.create_task(_runner())
        self._closing_tasks.add(task)
        task.add_done_callback(self._closing_tasks.discard)
        return task

    async def wait_closing(self) -> None:
        """Arka planda süren tüm terminal kapatma görevlerinin bitmesini bekler."""
        while self._closing_tasks:
            await asyncio.gather(*list(self._closing_tasks), return_exceptions=True)

    async def rename(self, params: p.TerminalRenameParams) -> p.Terminal:
        from ..history.ingest import clean_title
        term = self._require(params.id)
        cleaned = clean_title(params.title, vault_name=Path(self.cfg.vault_root).name, max_len=80)
        term.title = cleaned or params.title.strip()[:80] or term.title
        term.title_full = None
        term.user_renamed = True
        term.user_title = term.title
        self._changed()
        model = term.model()
        self.hub.publish("terminal.updated", model)
        return model

    async def focus(self, params: p.TerminalFocusParams) -> p.Empty:
        self._require(params.id)
        self._notify(self.on_focus, params.id, "terminal dikkat temizliği")
        return p.Empty()

    async def shutdown(self, kill_terminals: bool) -> None:
        """daemon.shutdown kancası. kill_terminals değilse de daemon Job'u kapanınca terminaller ölür."""
        await self.stop_monitor()
        if kill_terminals:
            await self.close_all()
        else:
            await self.wait_closing()
        self.close_runs()  # db.close()'dan önce (kancalar sırayla çalışır): açık kalanlar kapalı işaretlenir

    async def close_all(self) -> None:
        for tid in list(self.terminals):
            await self.close(p.TerminalCloseParams(id=tid, force=True))
        await self.wait_closing()
