"""Modüller arası bağlar (P5, P7, P8, P9). Modüller birbirini içe aktarmaz; bağ yalnız burada kurulur."""

import asyncio
import contextlib
import logging
import shutil
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from . import api_accounts, paths, protocol as p
from .agents.registry import AgentRegistry
from .db.store import Database
from .config import Config, expand_env
from .git import GitError, GitPoller, list_worktrees
from .git.poller import INTERVAL_S
from .terminal import profiles as terminal_profiles
from .terminal.manager import TerminalManager
from .vault.poller import Poller
from .ws_control import ControlError

LOG = logging.getLogger("masa.wiring")


def connect_runs(terminals: TerminalManager, db: Database) -> None:
    """P5 ↔ P9: terminal açılınca/çıkınca terminal_runs kaydı. Hata terminali engellemez (yönetici loglar)."""
    terminals.on_open = lambda t: db.open_run(
        t.launch_id, t.profile, str(t.cwd), project_id=t.project_id, started_at=t.started_at)
    terminals.on_close = lambda t: db.close_run(t.launch_id, t.session.exit_code)


def _worktrees(root: Path) -> list[p.Worktree]:
    try:
        return list_worktrees(root)
    except GitError:
        return []  # git çalışmıyorsa worktree seçilemez (forbidden_cwd); proje kökü yine açılır


def connect_worktrees(terminals: TerminalManager) -> None:
    """P5 ↔ P8: worktree listesi ve kimliği tek kaynaktan (git modülü)."""
    terminals.list_worktrees = _worktrees


def connect_roots(terminals: TerminalManager, vault: Poller) -> None:
    """P7 → P5: terminal kökleri yalnız görünür projelerin klasörlerinden; her açışta güncel listeden okunur,
    proje gizliye dönünce kök sonraki yoklamada kalkar (açık terminal kapatılmaz, yenisi açılamaz)."""
    terminals.project_roots = vault.folders
    terminals.project_names = lambda: {proj.id: proj.name for proj in vault.projects()}


def connect_git(vault: Poller, cfg: Config, terminals: TerminalManager | None = None,
                interval: float = INTERVAL_S) -> GitPoller:
    """P7 ↔ P8: git hedefleri yalnız terminali açık olan veya son bakılan görünür proje klasörleri (kod kökü içinde)."""
    def targets() -> dict[str, Path]:
        wanted: set[str] = set()
        if terminals is not None:
            wanted.update(t.project_id for t in terminals.terminals.values()
                          if t.project_id and not t.session.exited)
        if getattr(vault, "last_project_id", None):
            wanted.add(vault.last_project_id)
        return {pid: f for pid, f in vault.folders().items()
                if pid in wanted and paths.under(f, cfg.code_root)}

    git = GitPoller(targets, vault.git_changed, interval)
    vault.git_of = git.get
    return git


def connect_agents(agents: AgentRegistry, terminals: TerminalManager, vault: Poller, db: Database) -> None:
    """P11 ↔ P5/P7/P9: terminal/proje eşlemesi, etkinlik ve son oturum kaydı, terminal çıkışında kesilme."""
    agents.get_terminal = terminals.get
    agents.terminal_pids = lambda: {
        tid: t.pid for tid, t in terminals.terminals.items() if not t.session.exited
    }
    agents.project_roots = vault.folders
    agents.terminals_list = lambda: list(terminals.terminals.values())
    agents.on_activity = db.add_activity

    def on_session(launch_id: str, session_id: str) -> None:
        terminals.bind_session(launch_id, session_id)  # P26: devir için terminalin son oturumu
        db.set_run_session(launch_id, session_id)

    agents.on_session = on_session
    agents.on_state = terminals.agent_event  # P27 mühürleme + v0.3 canlı başlık tazeleme

    def session_file(tid: str, sid: str) -> Path | None:
        term = terminals.get(tid)
        return terminals.session_file(term, sid) if term is not None else None

    agents.session_file = session_file  # P27: bağlam göstergesi

    def account_envs(tids: set[str]) -> list[dict[str, str]]:
        """Bu terminallerin ayrı ayar dizini olan Claude hesapları (oturum yoklaması yalnız kendi dizinini görür)."""
        used = {t.account_id for tid in tids if (t := terminals.terminals.get(tid)) is not None}
        return [expand_env({"CLAUDE_CONFIG_DIR": d}) for a in getattr(terminals.cfg, "accounts", ())
                if a.id in used and a.tool == "claude" and (d := (a.env or {}).get("CLAUDE_CONFIG_DIR"))]

    agents.account_envs = account_envs

    def session_dirs() -> list[Path]:
        """Varsayılan hesap önce: onun Purrdesk dışındaki oturumları da listelenir."""
        from .history.service import claude_roots

        roots = [r.config_dir for r in claude_roots(terminals.cfg, terminals.home)]
        return [roots[-1], *roots[:-1]]

    agents.session_dirs = session_dirs
    agents.on_process = terminals.set_agent

    def agent_state(tid: str) -> str | None:
        states = [a.state for a in agents.list() if a.terminal_id == tid and a.state not in ("ended", "interrupted")]
        return states[-1] if states else None

    terminals.agent_state = agent_state
    prev_close = terminals.on_close

    def on_close(t: Any) -> None:
        try:
            prev_close(t)
        finally:
            agents.terminal_exited(t.id)

    def clear_for_terminal(tid: str) -> None:
        agents.clear_attention(terminal_id=tid)

    terminals.on_close = on_close
    terminals.on_input = clear_for_terminal
    terminals.on_enter = agents.note_enter
    terminals.on_focus = clear_for_terminal


_PROFILE_LABELS = {
    "pwsh": "PowerShell",
    "claude": "Claude Code",
    "claude-devam": "Claude (devam)",
    "claude-surdur": "Claude (başka hesapta sürdür)",
    "claude-ilk": "Claude (ilk mesaj)",
    "claude-plan-ilk": "Claude (plan)",
    "claude-duzenle-ilk": "Claude (dosya düzenler)",
    "claude-plan-surdur": "Claude (plan, sürdür)",
    "agy": "Antigravity",
    "agy-plan-ilk": "Antigravity (plan)",
    "codex": "Codex",
    "codex-giris": "Codex (giriş)",
    "codex-surdur": "Codex (sürdür)",
    "opencode": "OpenCode",
    "opencode-ilk": "OpenCode (ilk mesaj)",
    "opencode-giris": "OpenCode (giriş)",
}


def _available(spec: Any) -> bool:
    """P24: profil `requires = "codex"` gibi bir komut istiyorsa PATH'te olup olmadığı (shutil.which)."""
    need = spec.get("requires") if isinstance(spec, dict) else None
    return not isinstance(need, str) or not need.strip() or shutil.which(need.strip()) is not None


def _first_prompt(spec: Any) -> bool:
    """P34: profil MASA_FIRST_PROMPT'u okuyor mu (şablon ilk mesajı yalnız bunlarda anlamlı)."""
    args = spec.get("args") if isinstance(spec, dict) else None
    return isinstance(args, list) and any("MASA_FIRST_PROMPT" in str(a) for a in args)


def profile_summaries(raw_profiles: dict[str, dict[str, Any]]) -> list[p.ProfileSummary]:
    """Profillerin yalnız ad ve etiket özetini döner; komut satırı ve ortam değişkeni sızdırılmaz."""
    return [
        p.ProfileSummary(
            name=name,
            label=str(spec.get("label") or _PROFILE_LABELS.get(name) or name.replace("-", " ").title()),
            available=_available(spec),
            first_prompt=_first_prompt(spec),
            plan_mode=terminal_profiles.plan_mode(spec),
        )
        for name, spec in raw_profiles.items()
    ]


def merge_usage(official: p.AccountUsage | None, cached: p.AccountUsage | None) -> p.AccountUsage | None:
    """P33: resmi veri (durum satırı `rate_limits`) varsa ve bayat değilse ya da önbellek yoksa/bayatsa o; yoksa
    P26 önbelleği (`measured`). Pencere kesinliği boşsa önbellek verisidir."""
    if official is not None and (not official.stale or cached is None or cached.stale):
        return official
    if cached is None:
        return None
    return cached.model_copy(update={
        "five_hour_certainty": "estimated" if cached.five_hour_pct == 0 and cached.five_hour_resets_at is None
        else ("measured" if cached.five_hour_pct is not None else None),
        "weekly_certainty": "estimated" if cached.weekly_pct == 0 and cached.weekly_resets_at is None
        else ("measured" if cached.weekly_pct is not None else None)})


def account_summaries(accounts: tuple[Any, ...] | list[Any], home: Any = None,
                      now_ms: int | None = None, official: Any = None) -> list[p.AccountSummary]:
    """Hesapların kimlik, etiket, araç, sıra, varsayılan, giriş durumu, e-posta ve kullanım özeti; ortam
    değişkenleri ve kimlik verisi sızdırılmaz.

    Başlatma varsayılanı araç başına tektir: `default = true` olan ilk hesap, yoksa sıradaki ilk hesap.
    `uses_home_config` yalnız "ortam değişkeni yok, aracın ev dizinini kullanır" demektir (P26).
    """
    from .account_info import read_account_info
    from .accounts import login_state

    now = now_ms if now_ms is not None else int(time.time() * 1000)
    info = {acc.id: read_account_info(acc, now, home) for acc in accounts}

    launch: dict[str, str] = {}
    for acc in accounts:  # yapılandırma sırasıyla (order) gelir
        if getattr(acc, "default", False) and acc.tool not in launch:
            launch[acc.tool] = acc.id
    for acc in accounts:
        launch.setdefault(acc.tool, acc.id)
    return [
        p.AccountSummary(
            id=acc.id,
            label=acc.label,
            tool=acc.tool,
            order=acc.order,
            uses_home_config=not acc.env and acc.tool != "api",
            launch_default=launch.get(acc.tool) == acc.id,
            logged_in=login_state(acc, home=home),
            email=info[acc.id][0],
            usage=merge_usage(official(acc.id, now) if official and acc.tool == "claude" else None, info[acc.id][1]),
            api=api_accounts.info(acc) if acc.tool == "api" else None,
        )
        for acc in accounts
    ]


# P24: Codex girişi `codex login` çalıştıran profille; profil yoksa düz PowerShell
LOGIN_PROFILE = {"claude": "claude", "agy": "agy", "codex": "codex-giris", "opencode": "opencode-giris"}


def switch_model(cfg: Any) -> p.AccountSwitch:
    from .config import AccountSwitchConfig

    sw = getattr(cfg, "account_switch", None) or AccountSwitchConfig()
    return p.AccountSwitch(auto=sw.auto, threshold_pct=sw.threshold_pct, caps=dict(sw.caps))


ACCOUNTS_POLL_S = 30.0


class AccountWatcher:
    """P26: hesap listesini (e-posta, kullanım yüzdesi, giriş) 30 sn'de bir okur, değişince `accounts.changed`."""

    def __init__(self, hub: Any, cfg: Any, home: Any = None, interval: float = ACCOUNTS_POLL_S,
                 official: Any = None, note_logins: Any = None) -> None:
        self.hub, self.cfg, self.home, self.interval = hub, cfg, home, interval
        self.note_logins = note_logins  # {hesap_id: e-posta} -> giriş değişti mi (quota)
        self.official = official  # P33: (hesap_id, şimdi_ms) -> AccountUsage | None
        self._last: list[p.AccountSummary] | None = None
        self._task: asyncio.Task | None = None
        self._gen = 0

    def bump(self) -> int:
        self._gen += 1
        return self._gen

    def publish(self, summaries: list[p.AccountSummary]) -> None:
        self._last = summaries
        self.hub.publish("accounts.changed", p.AccountList(accounts=summaries, switch=switch_model(self.cfg)))

    async def poll_once(self) -> None:
        gen = self._gen
        summaries = await asyncio.to_thread(account_summaries, getattr(self.cfg, "accounts", ()), self.home,
                                            None, self.official)
        if self.note_logins is not None and await asyncio.to_thread(
                self.note_logins, {s.id: s.email for s in summaries if s.tool == "claude"}):
            summaries = await asyncio.to_thread(account_summaries, getattr(self.cfg, "accounts", ()), self.home,
                                                None, self.official)
        if self._gen != gen:
            return
        if summaries != self._last:
            self.publish(summaries)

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
            try:
                await self.poll_once()
            except Exception:
                LOG.exception("hesap yoklaması başarısız")
            await asyncio.sleep(self.interval)


def register_account_add(hub: Any, cfg: Any, home: Any = None, terminals: Any = None,
                         watcher: AccountWatcher | None = None, official: Any = None) -> None:
    """`account.*`: ekle, listele, sil, adlandır, varsayılan yap. Hepsi masa.local.toml'u kilit içinde okuyup
    doğrulayarak atomik yazar ve hesapları daemon'u yeniden başlatmadan yükler."""
    from . import accounts as accmod

    async def _apply(new_accounts: tuple[Any, ...]) -> list[p.AccountSummary]:
        object.__setattr__(cfg, "accounts", new_accounts)  # Config dondurulmuş; yalnız hesaplar canlı yenilenir
        gen = watcher.bump() if watcher is not None else 0
        summaries = await asyncio.to_thread(account_summaries, new_accounts, home, None, official)
        if terminals is not None:
            terminals.relabel()  # P26: açık terminal rozetleri yeni adı alır (terminal.updated)
        if watcher is not None and watcher._gen == gen:
            watcher.publish(summaries)
        return summaries

    def _list(summaries: list[p.AccountSummary]) -> p.AccountList:
        return p.AccountList(accounts=summaries, switch=switch_model(cfg))

    async def _run(what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except accmod.AccountNotFound as exc:
            raise ControlError("not_found", str(exc)) from None
        except (ValueError, OSError) as exc:
            raise ControlError("bad_request", f"hesap {what}: {exc}") from None

    async def account_add(params: p.AccountAddParams) -> p.AccountAddResult:
        out = await _run("eklenemedi", accmod.add_ui_account, cfg.root, params.tool, params.label, home=home)
        want = LOGIN_PROFILE.get(params.tool, "pwsh")
        spec = cfg.profiles.get(want)
        login = want if spec is not None and _available(spec) else "pwsh"
        return p.AccountAddResult(account_id=out.plan.account_id, accounts=await _apply(out.accounts),
                                  login_profile=login, warnings=out.warnings)

    async def account_list(_: p.Empty) -> p.AccountList:
        summaries = await asyncio.to_thread(account_summaries, getattr(cfg, "accounts", ()), home, None, official)
        return _list(summaries)

    async def account_remove(params: p.AccountIdParams) -> p.AccountList:
        # açık terminaller kendi hesap ortamıyla çalışmaya devam eder; yalnız yeni açılışlar hesabı görmez
        accounts = await _run("silinemedi", accmod.remove_account, cfg.root, params.id)
        sw = getattr(cfg, "account_switch", None)
        if sw is not None:  # tavanı dosyadan da silindi
            object.__setattr__(cfg, "account_switch", replace(sw, caps=tuple(c for c in sw.caps if c[0] != params.id)))
        return _list(await _apply(accounts))

    async def account_rename(params: p.AccountRenameParams) -> p.AccountList:
        accounts = await _run("adlandırılamadı", accmod.rename_account, cfg.root, params.id, params.label)
        return _list(await _apply(accounts))

    async def account_set_default(params: p.AccountIdParams) -> p.AccountList:
        accounts = await _run("varsayılan yapılamadı", accmod.set_default_account, cfg.root, params.id)
        return _list(await _apply(accounts))

    async def account_set_switch(params: p.AccountSwitch) -> p.AccountList:
        accounts, sw = await _run("geçiş ayarı kaydedilemedi", accmod.set_switch, cfg.root, params.auto,
                                  params.threshold_pct, dict(params.caps))
        object.__setattr__(cfg, "account_switch", sw)
        return _list(await _apply(accounts))

    hub.register("account.add", account_add)
    hub.register("account.list", account_list)
    hub.register("account.remove", account_remove)
    hub.register("account.rename", account_rename)
    hub.register("account.set_default", account_set_default)
    hub.register("account.set_switch", account_set_switch)
    api_accounts.register(hub, cfg, _apply, _list, _run)


def wire(app: FastAPI) -> None:
    cfg = app.state.config
    hub = app.state.hub
    api_accounts.configure(cfg.data_dir, cfg.root)
    hub.register_snapshot("vault_root", lambda: str(cfg.vault_root))
    hub.register_snapshot("code_root", lambda: str(cfg.code_root))
    hub.register_snapshot("profiles", lambda: profile_summaries(cfg.profiles))
    quota = getattr(app.state, "quota", None)
    official = quota.official_usage if quota is not None else None
    hub.register_snapshot("accounts", lambda: account_summaries(getattr(cfg, "accounts", ()), None, None, official), blocking=True)
    hub.register_snapshot("account_switch", lambda: switch_model(cfg))
    watcher = AccountWatcher(hub, cfg, official=official, note_logins=quota.note_logins if quota is not None else None)
    app.state.account_watcher = watcher
    app.router.add_event_handler("startup", watcher.start)
    app.router.add_event_handler("shutdown", watcher.stop)
    register_account_add(hub, cfg, terminals=app.state.terminals, watcher=watcher, official=official)
    if quota is not None:  # P33: yeni resmi örnek gelince hesap listesi (kullanım yüzdeleri) hemen yenilenir
        loop_ref: dict[str, Any] = {}

        async def _grab() -> None:
            loop_ref["loop"] = asyncio.get_running_loop()

        app.router.add_event_handler("startup", _grab)
        quota.on_change = lambda: (
            loop_ref["loop"].call_soon_threadsafe(lambda: asyncio.ensure_future(watcher.poll_once()))
            if "loop" in loop_ref else None)
    connect_roots(app.state.terminals, app.state.vault)
    app.router.add_event_handler("startup", app.state.terminals.start_monitor)
    app.router.add_event_handler("shutdown", app.state.terminals.stop_monitor)
    app.state.git = git = connect_git(app.state.vault, cfg, app.state.terminals)
    app.router.add_event_handler("startup", git.start)
    app.router.add_event_handler("shutdown", git.stop)
    connect_runs(app.state.terminals, app.state.db)
    # P30: MCP'ye gizli oturum gitmez. Canlı terminaller + kalıcı işaretler (kapanan terminalin ve eski oturumun
    # etkinlikleri/ajan satırları da gizli kalır; daemon yeniden başlasa da)
    _terms, _db = app.state.terminals, app.state.db
    _terms.on_hidden_mark = _db.add_hidden_mark
    _terms.on_window = _db.set_hidden_window
    hub.hidden_terminals = lambda: _terms.hidden_terminal_ids() | _db.hidden_marks("terminal")
    hub.hidden_sessions = lambda: _terms.hidden_session_ids() | _db.hidden_marks("session")
    hub.hidden_projects = lambda: app.state.vault.hidden_project_ids()
    connect_worktrees(app.state.terminals)
    from .templates import setup_templates
    from .worktree_api import setup_worktrees

    setup_worktrees(app)  # P34: worktree görünümü + güvenli silme
    from .worktree_view_api import setup_worktree_view

    setup_worktree_view(app)  # W2-W: dal görünümü (ahead/behind, dosyalar, diff; salt okunur)
    setup_templates(app)  # P34: başlatma şablonları
    from .slash_commands import setup_slash_commands

    setup_slash_commands(app)  # sohbet kutusunda kullanıcının kendi "/" komutları
    if hasattr(app.state, "agents"):
        connect_agents(app.state.agents, app.state.terminals, app.state.vault, app.state.db)
    from .restore import setup_restore

    setup_restore(app)  # P27: oturum geri yükleme
    from .history.service import setup_history

    setup_history(app)  # P29: oturum geçmişi ve arama
    from .sohbet.canli import setup_canli
    from .sohbet.service import setup_sohbet

    setup_canli(app)
    setup_sohbet(app)  # 0.5.0: sağlayıcıdan bağımsız sohbet arşivi
    from .search_global import setup_search_global

    setup_search_global(app)  # 0.6.0 #14: küresel arama
    from .panels import setup_panels

    setup_panels(app)  # F3-1: toplayıcı panelleri

    from .routines import setup_routines

    setup_routines(app)  # 0.6.0 / #12: zamanlanmış rutinler (otomasyonlar)

    from .setup.service import setup_setup

    setup_setup(app)  # K4: Claude/Antigravity algılama ve kurulum

    from .importer.servis import setup_importer

    setup_importer(app)  # v0.4 P4: veri kaynakları rehberi ve yerel ayrıştırıcılar

    from .termlog import setup as setup_termlog

    setup_termlog(app)  # P32: kalıcı terminal kaydı
    from .browser import setup_browser

    setup_browser(app)  # P49: dahili tarayıcı gezinme kaydı ve sayfa paylaşımı
    from .kasa.service import setup_kasa

    setup_kasa(app)  # W2-H: şifreli kasa (ajan şifreyi görmez)
    from .araclar.servis import setup_araclar

    setup_araclar(app)  # dış araçlar: fastsh, Obscura, pmd (hepsi isteğe bağlı)
    from .araclar.mcp_servis import setup_mcp

    setup_mcp(app)  # 0.5.0: Masa MCP köprüsü (arac.mcp.durum/plan/apply/remove)
    from .araclar.mcp_dis import setup as setup_mcp_external

    setup_mcp_external(app)  # 0.6.0 #11: dış MCP sunucusu kayıt defteri + istemci (stdio/yerel SSE)
    # uvicorn'un kendi kapanışında (daemon.shutdown kancası çalışmadan) da açık kalan kayıtlar kapanır
    app.router.add_event_handler("shutdown", app.state.terminals.close_runs)

    from .components.manager import setup as setup_components

    setup_components(app)  # U7: bileşen yuvası (kapalı bileşen süreç başlatmaz)

    async def _hub_shutdown_cleanup() -> None:
        # request_exit / SIGBREAK gibi daemon.shutdown komutu olmadan gelen kapanışlarda da
        # kancalar (db.close, terminal kapanışı, gizli pencere kapatma) çalışsın.
        await hub.run_shutdown_hooks(False)

    app.router.add_event_handler("shutdown", _hub_shutdown_cleanup)
