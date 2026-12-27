"""setup.* komutları: algılama, tek süreçli kurulum, iptal, ilerleme olayı.

Hiçbir şey kullanıcı `setup.install` demeden indirilmez/kurulmaz. Betikler gizli (CREATE_NO_WINDOW), zaman aşımlı.
Kurulum çıktısı yalnız log'a gider; arayüze sınıflandırılmış kısa Türkçe ileti gider.
"""

import asyncio
import json
import logging
import re
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import protocol as p
from ..ws_control import ControlError
from . import detect as det
from . import localcfg, project_scan, tanisma, vault_init, wizard
from .pathenv import refresh_process_path

LOG = logging.getLogger("masa.setup")
INSTALL_TIMEOUT_S = 900
NET_TIMEOUT_S = 5
NET_HOSTS = {"claude": "claude.ai", "agy": "antigravity.google", "obsidian": "obsidian.md"}
PS = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden"]
# Resmi komutlar: code.claude.com/docs/en/setup ve antigravity.google/docs/getting-started?tab=cli
SCRIPTS = {
    "claude": "irm https://claude.ai/install.ps1 | iex",
    "agy": "irm https://antigravity.google/cli/install.ps1 | iex",
}
NET_ERR = re.compile(r"could not be resolved|unable to connect|timed out|name resolution|no such host|"
                     r"connection (?:was )?(?:closed|reset|refused)|proxy", re.I)
BLOCK_ERR = re.compile(r"access (?:is )?denied|blocked|virus|malware|unauthorized|not digitally signed|"
                       r"execution of scripts is disabled|applocker|defender", re.I)


def net_ok(host: str) -> bool:
    try:
        socket.create_connection((host, 443), NET_TIMEOUT_S).close()
        return True
    except OSError:
        return False


def classify_failure(output: str) -> tuple[p.SetupPhase, str]:
    """Betik çıktısından (engellendi | ağ yok | genel) sınıf ve Türkçe ileti."""
    if BLOCK_ERR.search(output):
        return "hata", "Antivirüs ya da izin kurulumu engelledi. Elle kurulum bağlantısını kullan."
    if NET_ERR.search(output):
        return "atlandi-ag", "Ağa ulaşılamadı. Bağlantıyı denetleyip tekrar dene."
    return "hata", "Kurulum tamamlanamadı. Elle kurulum bağlantısını kullan."


UNVERIFIED_MSG = ("Kurulu ama sürüm doğrulanamadı (--version yanıt vermedi; antivirüs taraması olabilir). "
                  "Araç açılmazsa yeniden kur.")

# Makine okunur ilerleme kodu + parametreler; arayüz TR/EN metni üretir. `message` bilinmeyen kodda yedektir.
_PROGRESS_CODES: dict[str, str] = {
    "Kurulum başlıyor": "starting",
    "Zaten kurulu": "already_installed",
    UNVERIFIED_MSG: "unverified",
    "Ağa ulaşılamadı. Bağlantıyı denetleyip tekrar dene.": "net_unreachable",
    "Kurulum tamamlanamadı.": "install_failed",
    "winget bulunamadı. İndirme sayfasından elle kur.": "no_winget",
    "Kurulum iptal edildi": "cancelled",
    "Sürüm denetleniyor": "verifying",
    "Sürüm yeniden denetleniyor": "reverifying",
    "Kuruldu": "installed",
    "Kurulum bitti ama güncel sürüm doğrulanamadı (yarım kurulum olabilir). Tekrar dene.": "verify_mismatch",
    "Kurulum zaman aşımına uğradı.": "install_timeout",
    "Kurulum başlatılamadı. Elle kurulum bağlantısını kullan.": "start_failed",
    "Beklenmeyen hata. Elle kurulum bağlantısını kullan.": "unexpected_error",
    "Antivirüs ya da izin kurulumu engelledi. Elle kurulum bağlantısını kullan.": "blocked",
    "Önceki kurulum yarıda kaldı (Purrdesk kapanmış). Tekrar dene.": "interrupted",
}

_NOTE_CODES: dict[str, str] = {
    "Sürüm eski: Kur düğmesi `claude update` çalıştırır.": "outdated",
    "Sürüm doğrulanamadı (--version yanıt vermedi); kurulum yarım olabilir. Kur düğmesi yeniden dener.": "unverified_note",
    "Git for Windows yok: Claude Code PowerShell aracıyla çalışır; Git kurman önerilir.": "no_git",
}


def _message_code(message: str | None) -> tuple[str | None, dict[str, str] | None]:
    if not message:
        return None, None
    if message in _PROGRESS_CODES:
        return _PROGRESS_CODES[message], None
    if message.startswith("Kuruluyor (") and message.endswith(")"):
        return "installing", {"name": message[len("Kuruluyor ("):-1]}
    return None, None


class SetupService:
    def __init__(self, hub: Any, data_dir: Path, *, detect: Callable[[str], dict] = det.detect,
                 network: Callable[[str], bool] = net_ok, popen: Callable[..., Any] = subprocess.Popen,
                 refresh: Callable[[], Any] = refresh_process_path, config: Any = None) -> None:
        self.hub, self.detect, self.network, self.popen, self.refresh = hub, detect, network, popen, refresh
        self.data_dir = data_dir
        self.config = config  # Config (yoksa yapılandırma sağlığı bildirilmez)
        self.restart_needed = False
        self.marker = data_dir / "runtime" / "setup-running.json"
        self.busy: str | None = None
        self.last: dict[str, p.SetupProgress] = {}
        self._proc: Any = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()  # popen + _proc ataması ile iptal yarışmasın
        self._cfg_lock = asyncio.Lock()  # setup.configure yazımları sıralı
        self._tanisma_lock = asyncio.Lock()  # tanisma taslak/vault yazımları sıralı
        self._stopping = False  # daemon kapanıyor (kullanıcı iptali değil): işaret kalır, sonraki açılışta "yarıda kaldı"
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self.terminals_running: Callable[[], bool] = lambda: False
        self._recover()

    # --- durum ---

    def _recover(self) -> None:
        """Daemon kurulum sürerken kapandıysa işaret kalmıştır: yarıda kaldı diye bildirilir, tekrar denenebilir."""
        try:
            target = json.loads(self.marker.read_text(encoding="utf-8")).get("target")
            self.marker.unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError):
            return
        if target in det.TARGETS:
            msg = "Önceki kurulum yarıda kaldı (Purrdesk kapanmış). Tekrar dene."
            self.last[target] = p.SetupProgress(
                target=target, phase="hata", message=msg, message_code=_PROGRESS_CODES[msg])

    def status(self) -> p.SetupStatus:
        tools = []
        with ThreadPoolExecutor(max_workers=len(det.TARGETS)) as pool:  # saha(d): paralel algılama
            infos = list(pool.map(self.detect, det.TARGETS))
        for target, info in zip(det.TARGETS, infos, strict=True):
            note = None
            if target == "claude" and info["state"] == "eski":
                note = "Sürüm eski: Kur düğmesi `claude update` çalıştırır."
            elif info["state"] == "dogrulanamadi":
                note = "Sürüm doğrulanamadı (--version yanıt vermedi); kurulum yarım olabilir. Kur düğmesi yeniden dener."
            elif target == "claude" and info["state"] == "yok" and not det.git_for_windows():
                note = "Git for Windows yok: Claude Code PowerShell aracıyla çalışır; Git kurman önerilir."
            tools.append(p.SetupToolStatus(
                target=target, manual_url=det.MANUAL_URL[target], note=note,
                note_code=_NOTE_CODES.get(note or ""), **info))
        return p.SetupStatus(tools=tools, config=self.config_status(), busy=self.busy,  # type: ignore[arg-type]
                             last=list(self.last.values()))

    def config_status(self) -> p.SetupConfigStatus | None:
        c = self.config
        if c is None:
            return None
        return p.SetupConfigStatus(
            vault_root=str(c.vault_root), vault_ok=c.vault_root.is_dir(), code_root=str(c.code_root),
            code_ok=c.code_root.is_dir(), accounts=len(c.accounts), local_file=(c.root / "masa.local.toml").is_file(),
            restart_needed=self.restart_needed)

    def _emit(self, target: str, phase: p.SetupPhase, message: str | None = None) -> None:
        code, params = _message_code(message)
        prog = p.SetupProgress(
            target=target, phase=phase, message=message, message_code=code, message_params=params,
        )  # type: ignore[arg-type]
        self.last[target] = prog
        self.hub.publish("setup.progress", prog)

    def _emit_threadsafe(self, target: str, phase: p.SetupPhase, message: str) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._emit, target, phase, message)

    # --- komutlar ---

    async def cmd_status(self, _params: Any) -> p.SetupStatus:
        return await asyncio.to_thread(self.status)

    async def cmd_install(self, params: p.SetupInstallParams) -> p.SetupStatus:
        if self.busy is not None:  # iki kez tıklama / ikinci hedef: tek süreç
            raise ControlError("busy", "Başka bir kurulum sürüyor")
        self.busy = params.target
        self._cancel.clear()
        self._loop = asyncio.get_running_loop()
        self._emit(params.target, "hazirlaniyor", "Kurulum başlıyor")
        self._task = asyncio.create_task(self._run(params.target))
        return await asyncio.to_thread(self.status)

    async def cmd_configure(self, params: p.SetupConfigureParams) -> p.SetupStatus:
        """Vault (ve isteğe bağlı kod) klasörünü `masa.local.toml`a yazar; değerler yeniden açılışta geçerli olur."""
        if self.config is None:
            raise ControlError("internal", "Yapılandırma yazılamıyor")
        try:
            async with self._cfg_lock:
                await asyncio.to_thread(localcfg.write_paths, self.config.root, params.vault_root, params.code_root)
        except localcfg.LocalConfigError as e:
            raise ControlError("bad_request", str(e), message_code=e.code, message_params=e.params) from None
        except OSError:
            raise ControlError("internal", "masa.local.toml yazılamadı") from None
        self.restart_needed = True
        return await asyncio.to_thread(self.status)

    async def cmd_inspect_vault(self, params: p.SetupInspectVaultParams) -> p.VaultInspectResult:
        try:
            return await asyncio.to_thread(vault_init.inspect_vault, params.path)
        except vault_init.VaultInitError as e:
            raise ControlError("bad_request", str(e), message_code=e.code, message_params=e.params) from None

    async def cmd_scan_code_projects(self, params: p.SetupScanCodeParams) -> p.SetupScanCodeResult:
        try:
            items = await asyncio.to_thread(project_scan.scan_git_projects, params.code_root, params.vault_root)
            return p.SetupScanCodeResult(projects=items)
        except vault_init.VaultInitError as e:
            raise ControlError("bad_request", str(e), message_code=e.code, message_params=e.params) from None

    async def cmd_wizard_status(self, _params: Any) -> p.WizardState:
        return await asyncio.to_thread(wizard.build_wizard_state, self.data_dir, self.config, self.detect)

    async def cmd_wizard_submit(self, params: p.SetupWizardSubmitParams) -> p.SetupStatus:
        if self.config is None:
            raise ControlError("internal", "Yapılandırma yazılamıyor")
        try:
            async with self._cfg_lock:
                target_vault, vault_mode, _ = await asyncio.to_thread(
                    wizard.submit_wizard,
                    config_root=self.config.root,
                    data_dir=self.data_dir,
                    params=params,
                )
        except (vault_init.VaultInitError, localcfg.LocalConfigError) as e:
            raise ControlError("bad_request", str(e), message_code=e.code, message_params=e.params) from None
        except OSError:
            raise ControlError("internal", "Sihirbaz yapılandırması yazılamadı") from None
        # Yeni iskelet Masa'nındır: bekleyen cevaplar kendiliğinden aktarılır. Tanınan (kullanıcının) vault'a U3 gereği
        # sihirbaz hiçbir şey yazmaz; tek istisna kullanıcının işaretlediği "Tanışma cevaplarımı aktar" kutusudur.
        # Onay kutusu yalnız tanınan vault'ta geçerli: istemci ne gönderirse göndersin tanınmayan dolu klasöre yazılmaz.
        if vault_mode == "yeni_iskelet" or (params.tanisma_aktar and vault_mode == "taninan_vault"):
            try:
                async with self._tanisma_lock:
                    await asyncio.to_thread(
                        tanisma.sync_pending_to_vault,
                        self.data_dir,
                        target_vault,
                        vault_mode=vault_mode,
                        raw_data_dir=vault_init.default_raw_data_dir(self.data_dir, target_vault).as_posix(),
                    )
            except (tanisma.TanismaError, OSError):
                LOG.warning("bekleyen tanışma taslağı yeni vault'a aktarılamadı")
        status = await asyncio.to_thread(self.status)
        # Kapanışı yanıt hazırlandıktan sonra planla: yavaş status() sırasında zamanlayıcı erken ateşlenmesin.
        restarting = self._schedule_self_restart()
        self.restart_needed = not restarting
        if status.config is not None:
            status = status.model_copy(update={
                "config": status.config.model_copy(update={"restart_needed": self.restart_needed})})
        return status

    def _schedule_self_restart(self) -> bool:
        """Sihirbaz sonrası yeni yollar ancak yeniden açılışta geçerli (Config donuk). Daemon kabuk tarafından
        yönetiliyorsa (`--managed`) ve açık terminal yoksa yanıt gittikten sonra kendini kapatır; arayüz yeniden
        bağlanınca kabuk daemon'u yeni ayarlarla başlatır. Açık terminal varsa öldürülmez: `restart_needed` kalır."""
        if not getattr(self.hub, "managed", False) or self.terminals_running():
            return False
        LOG.info("sihirbaz tamamlandı: yeni ayarlar için daemon yeniden başlatılıyor")

        def _exit_if_idle() -> None:
            if self.terminals_running():
                LOG.info("sihirbaz yeniden başlatma ertelendi: açık terminal algılandı")
                self.restart_needed = True
                return
            self.hub.request_exit()

        asyncio.get_running_loop().call_later(1.0, _exit_if_idle)  # yanıt önce gitsin
        return True

    async def cmd_tanisma_get(self, params: p.TanismaGetParams) -> p.TanismaGetResult:
        try:
            async with self._tanisma_lock:
                data = await asyncio.to_thread(tanisma.get_tanisma, self.data_dir, self.config, lang=params.lang)
            return p.TanismaGetResult.model_validate(data)
        except tanisma.TanismaError as e:
            raise ControlError("bad_request", str(e)) from None
        except OSError:
            raise ControlError("internal", "Tanışma durumu okunamadı") from None

    async def cmd_tanisma_save_draft(self, params: p.TanismaSaveDraftParams) -> p.TanismaSaveDraftResult:
        try:
            async with self._tanisma_lock:
                data = await asyncio.to_thread(
                    tanisma.save_draft,
                    self.data_dir,
                    self.config,
                    lang=params.lang,
                    mode=params.mode,
                    current_index=params.current_index,
                    answers=params.answers,
                    skipped=params.skipped,
                )
            return p.TanismaSaveDraftResult.model_validate(data)
        except tanisma.TanismaError as e:
            raise ControlError("bad_request", str(e)) from None
        except OSError:
            raise ControlError("internal", "Tanışma taslağı kaydedilemedi") from None

    async def cmd_tanisma_finish(self, params: p.TanismaFinishParams) -> p.TanismaFinishResult:
        try:
            async with self._tanisma_lock:
                data = await asyncio.to_thread(
                    tanisma.finish_tanisma,
                    self.data_dir,
                    self.config,
                    lang=params.lang,
                    mode=params.mode,
                    answers=params.answers,
                    skipped=params.skipped,
                )
            return p.TanismaFinishResult.model_validate(data)
        except tanisma.TanismaError as e:
            raise ControlError("bad_request", str(e)) from None
        except OSError:
            raise ControlError("internal", "Tanışma profili vault'a yazılamadı") from None

    async def cmd_tanisma_dismiss(self, params: p.TanismaDismissParams) -> p.TanismaDismissResult:
        try:
            async with self._tanisma_lock:
                data = await asyncio.to_thread(
                    tanisma.dismiss_tanisma,
                    self.data_dir,
                    self.config,
                    reason=params.reason,
                )
            return p.TanismaDismissResult.model_validate(data)
        except tanisma.TanismaError as e:
            raise ControlError("bad_request", str(e)) from None
        except OSError:
            raise ControlError("internal", "Tanışma durumu güncellenemedi") from None

    async def cmd_cancel(self, _params: Any) -> p.SetupStatus:
        await asyncio.to_thread(self._request_cancel)
        return await asyncio.to_thread(self.status)

    def _request_cancel(self) -> None:
        self._cancel.set()  # önce bayrak: _exec popen sonrası bayrağı yeniden denetler
        with self._lock:
            if self._proc is not None:
                self._kill(self._proc)

    async def shutdown(self) -> None:
        self._stopping = True
        await asyncio.to_thread(self._request_cancel)

    # --- kurulum ---

    def _kill(self, proc: Any) -> None:
        try:
            if sys.platform == "win32":  # betik torunlarıyla birlikte
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10,
                               creationflags=det.CREATE_NO_WINDOW, check=False)
            else:
                proc.kill()
        except Exception:
            LOG.exception("kurulum süreci sonlandırılamadı")

    def _plan(self, target: str, info: dict) -> list[tuple[str, list[str]]]:
        """Sırayla denenecek (ad, argv); ağ dışı bir hatada sıradaki yedek denenir."""
        plan: list[tuple[str, list[str]]] = []
        if target == "obsidian":  # yalnız winget (kullanıcı Kur'a basınca); yoksa plan boş kalır, arayüz indirme sayfasını açar
            if shutil.which("winget"):
                plan.append(("winget", ["winget", "install", "--id", "Obsidian.Obsidian", "--silent", "--source", "winget",
                                        "--accept-package-agreements", "--accept-source-agreements"]))
            return plan
        if target == "claude" and info["state"] == "eski" and info["path"]:
            argv = [info["path"], "update"]
            if info["path"].lower().endswith((".cmd", ".bat")):  # npm kurulumu: .cmd doğrudan çalışmaz
                argv = ["cmd.exe", "/d", "/c", *argv]
            plan.append(("claude update", argv))  # işe yaramazsa (hâlâ eski) sıradaki yedeklere düşülür
        plan.append(("resmi betik", [*PS, "-Command", SCRIPTS[target]]))
        if target == "claude" and shutil.which("npm"):  # yedek: yalnız Node/npm varsa
            plan.append(("npm", ["cmd.exe", "/d", "/c", "npm", "install", "-g", "@anthropic-ai/claude-code@latest"]))
        if target == "agy" and shutil.which("winget"):  # yedek: masaüstü uygulaması
            plan.append(("winget", ["winget", "install", "--id", "Google.Antigravity", "--silent",
                                    "--accept-package-agreements", "--accept-source-agreements"]))
        return plan

    def _exec(self, argv: list[str]) -> tuple[int | None, str]:
        """Gizli çalıştırır: (çıkış kodu | None=zaman aşımı, çıktı kuyruğu)."""
        with self._lock:
            if self._cancel.is_set():
                return None, ""
            proc = self.popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              text=True, encoding="utf-8", errors="replace",
                              creationflags=det.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
            self._proc = proc
            if self._cancel.is_set():  # iptal tam popen sırasında geldi: yetim süreç kalmasın
                self._kill(proc)
        tail: list[str] = []
        timed_out: list[bool] = []

        def pump() -> None:
            try:
                for line in proc.stdout or ():
                    tail.append(line.rstrip())
                    del tail[:-40]
                    LOG.info("kurulum: %s", line.rstrip()[:300])
            except (OSError, ValueError):  # boru kapandı (zaman aşımı/iptal): okuyucu sessizce biter
                pass

        def expire() -> None:
            timed_out.append(True)
            self._kill(proc)

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        timer = threading.Timer(INSTALL_TIMEOUT_S, expire)
        timer.start()
        try:
            code = proc.wait()
        finally:
            timer.cancel()
            with self._lock:
                self._proc = None
            reader.join(2)
            stream = getattr(proc, "stdout", None)
            # Kurulum betiği arkada süreç bıraktıysa (güncelleyici, uygulamanın kendisi) boru açık kalır: okuyucu hâlâ
            # okurken close() onun kilidini süresiz bekler ve kurulum "sürüyor"da takılırdı; okuyucu bırakılır.
            if not reader.is_alive() and stream is not None and hasattr(stream, "close"):
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        return (None if timed_out else code), "\n".join(list(tail))

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except (OSError, ValueError):
            LOG.warning("kurulum öncesi/sonrası PATH tazeleme başarısız; mevcut PATH korunuyor")

    def _install_blocking(self, target: str) -> tuple[p.SetupPhase, str]:
        self._safe_refresh()
        info = self.detect(target)
        if info["state"] == "kurulu":
            return "bitti", "Zaten kurulu"
        if info["state"] == "dogrulanamadi" and info.get("path"):
            # Dosya var, yalnız `--version` yanıt vermedi: kurulum betiği yeniden koşturulmaz (aynı sonuca ve sonsuz
            # "kur" döngüsüne yol açar); önbellek temizlenip bir kez yeniden doğrulanır.
            self._emit_threadsafe(target, "dogrulaniyor", "Sürüm yeniden denetleniyor")
            det.clear_version_cache()
            again = self.detect(target)
            if again["state"] == "kurulu":
                return "bitti", "Zaten kurulu"
            if again["state"] == "dogrulanamadi":
                return "bitti", UNVERIFIED_MSG
            info = again  # "yok"/"eski" oldu: normal kurulum planı
        if not self.network(NET_HOSTS[target]):
            return "atlandi-ag", "Ağa ulaşılamadı. Bağlantıyı denetleyip tekrar dene."
        last: tuple[p.SetupPhase, str] = ("hata", "Kurulum tamamlanamadı.")
        plan = self._plan(target, info)
        if not plan:
            return "hata", "winget bulunamadı. İndirme sayfasından elle kur."
        failures: list[p.SetupPhase] = []
        for name, argv in plan:
            if self._cancel.is_set():
                return "iptal", "Kurulum iptal edildi"
            self._emit_threadsafe(target, "kuruluyor", f"Kuruluyor ({name})")
            try:
                code, output = self._exec(argv)
            except OSError:
                LOG.exception("kurulum süreci başlatılamadı: %s", name)
                last = ("hata", "Kurulum başlatılamadı. Elle kurulum bağlantısını kullan.")
                failures.append("hata")
                continue
            if self._cancel.is_set():
                return "iptal", "Kurulum iptal edildi"
            if code == 0:
                self._emit_threadsafe(target, "dogrulaniyor", "Sürüm denetleniyor")
                self._safe_refresh()
                det.clear_version_cache()
                after = self.detect(target)["state"]
                if after == "kurulu":  # "eski" ya da "yok" başarı sayılmaz
                    return "bitti", "Kuruldu"
                if after == "dogrulanamadi":  # dosya yerinde, yalnız --version yanıt vermedi: uyarılı bitti
                    return "bitti", UNVERIFIED_MSG
                last = ("hata", "Kurulum bitti ama güncel sürüm doğrulanamadı (yarım kurulum olabilir). Tekrar dene.")
                failures.append("hata")
                continue
            last = classify_failure(output) if code is not None else ("hata", "Kurulum zaman aşımına uğradı.")
            failures.append(last[0])  # ağ hatasında da sıradaki yedek denenir
        if failures and all(f == "atlandi-ag" for f in failures):
            return "atlandi-ag", "Ağa ulaşılamadı. Bağlantıyı denetleyip tekrar dene."
        return last

    async def _run(self, target: str) -> None:
        try:
            self.marker.parent.mkdir(parents=True, exist_ok=True)
            self.marker.write_text(json.dumps({"target": target}), encoding="utf-8")
        except OSError:
            LOG.warning("kurulum işareti yazılamadı")
        try:
            phase, message = await asyncio.to_thread(self._install_blocking, target)
        except Exception:
            LOG.exception("kurulum beklenmeyen hata")
            phase, message = "hata", "Beklenmeyen hata. Elle kurulum bağlantısını kullan."
        finally:
            self.busy = None
            if not self._stopping:  # daemon kapanırken kesilen kurulum sonraki açılışta "yarıda kaldı" diye bildirilir
                try:
                    self.marker.unlink(missing_ok=True)
                except OSError:  # dosya o an tutuluyor: sonuç yine bildirilir, ekran "kuruluyor"da kalmaz
                    LOG.warning("kurulum işareti silinemedi")
        if self._stopping:
            return
        self._emit(target, phase, message)


def setup_setup(app: Any) -> SetupService:
    svc = SetupService(app.state.hub, app.state.config.data_dir, config=app.state.config)
    app.state.setup = svc
    terms = getattr(app.state, "terminals", None)
    if terms is not None:
        # Çalışan rutin de iştir: sihirbaz sonrası yeniden başlatma onu yarıda keserdi.
        svc.terminals_running = lambda: (any(not t.session.exited for t in list(terms.terminals.values()))
                                         or bool(getattr(getattr(app.state, "routines", None), "running", False)))
    hub = app.state.hub
    hub.register("setup.status", svc.cmd_status)
    hub.register("setup.install", svc.cmd_install)
    hub.register("setup.cancel", svc.cmd_cancel)
    hub.register("setup.configure", svc.cmd_configure)
    hub.register("setup.inspect_vault", svc.cmd_inspect_vault)
    hub.register("setup.scan_code_projects", svc.cmd_scan_code_projects)
    hub.register("setup.wizard_status", svc.cmd_wizard_status)
    hub.register("setup.wizard_submit", svc.cmd_wizard_submit)
    hub.register("tanisma.get", svc.cmd_tanisma_get)
    hub.register("tanisma.save_draft", svc.cmd_tanisma_save_draft)
    hub.register("tanisma.finish", svc.cmd_tanisma_finish)
    hub.register("tanisma.dismiss", svc.cmd_tanisma_dismiss)
    app.router.add_event_handler("shutdown", svc.shutdown)
    return svc
