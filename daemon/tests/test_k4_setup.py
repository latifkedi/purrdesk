"""K4: setup algılama, PATH tazeleme, gizli süreç bayrakları, tek süreç/iptal/yarım kalma. Gerçek indirme/kurma YOK."""

import asyncio
import io
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.setup import detect as det
from masa_daemon.setup import pathenv, service as svc_mod
from masa_daemon.setup.service import SetupService, classify_failure
from masa_daemon.terminal import profiles
from masa_daemon.ws_control import ControlError


def arun(fn):
    """pytest-asyncio yok: eşzamansız testi asyncio.run ile koşturur (fixture'lar kwargs olarak geçer)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        return asyncio.run(fn(*a, **k))
    wrapper.__signature__ = __import__("inspect").signature(fn)
    return wrapper


class Hub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event, data) -> None:
        self.events.append((event, data))


def test_surum_ayristirma() -> None:
    assert det.parse_version("2.1.326 (Claude Code)") == (2, 1, 326)
    assert det.parse_version("1.5.10") == (1, 5, 10)
    assert det.parse_version("hata") is None


class FakeVersionProc:
    """`run_version`'ın Popen'ı: communicate davranışı sırayla verilir (metin ya da istisna)."""

    pid = 4242

    def __init__(self, *results, returncode: int = 0) -> None:
        self.results = list(results)
        self.returncode = returncode
        self.timeouts: list[float | None] = []
        self.killed = False

    def communicate(self, timeout=None):
        self.timeouts.append(timeout)
        r = self.results.pop(0) if self.results else ""
        if isinstance(r, BaseException):
            raise r
        return r, ""

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout=None) -> int:
        self.waits = [*getattr(self, "waits", []), timeout]
        return self.returncode


def _popen(monkeypatch, *procs: FakeVersionProc, seen: dict | None = None) -> list[FakeVersionProc]:
    queue = list(procs)

    def fake(argv, **kw):
        if seen is not None:
            seen.update(argv=argv, **kw)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(det.subprocess, "Popen", fake)
    return list(procs)


def test_version_bayraklari_gizli_ve_zaman_asimli(monkeypatch, tmp_path) -> None:
    seen: dict = {}
    proc = FakeVersionProc("2.1.3 (Claude Code)\n", "2.1.3\n")
    _popen(monkeypatch, proc, seen=seen)
    monkeypatch.setattr(det.sys, "platform", "win32")
    assert det.run_version(tmp_path / "claude.exe") == "2.1.3"
    assert proc.timeouts == [det.VERSION_TIMEOUT_S] and det.VERSION_TIMEOUT_S == 15
    assert seen["creationflags"] == det.CREATE_NO_WINDOW
    assert seen["stdin"] == subprocess.DEVNULL and seen["argv"][-1] == "--version"
    det.run_version(tmp_path / "claude.cmd")
    assert seen["argv"][:3] == ["cmd.exe", "/d", "/c"]  # .cmd doğrudan çalışmaz


def test_version_zaman_asimi_ve_bozuk_cikti(monkeypatch, tmp_path) -> None:
    killed: list = []
    monkeypatch.setattr(det, "kill_tree", lambda proc: killed.append(proc))
    proc = FakeVersionProc(subprocess.TimeoutExpired("x", 5), "")
    _popen(monkeypatch, proc)
    assert det.run_version(tmp_path / "agy.exe") is None
    assert killed == [proc], "zaman aşımında süreç ağacı öldürülür"
    _popen(monkeypatch, FakeVersionProc("1.2.3", returncode=1))
    assert det.run_version(tmp_path / "agy2.exe") is None


def test_zaman_asimi_sonrasi_boru_kapanmasa_da_suresiz_beklemez(monkeypatch, tmp_path) -> None:
    """ORTA-2: ağaç öldürülemese (torun boruyu tutuyor) bile kill sonrası communicate en çok DRAIN_TIMEOUT_S bekler."""
    det.clear_version_cache()
    monkeypatch.setattr(det, "kill_tree", lambda proc: proc.kill())
    proc = FakeVersionProc(subprocess.TimeoutExpired("x", 15), subprocess.TimeoutExpired("x", 2))
    _popen(monkeypatch, proc)
    exe = tmp_path / "claude.cmd"
    exe.write_bytes(b"x")
    assert det.run_version(exe) is None
    assert proc.killed and proc.timeouts == [det.VERSION_TIMEOUT_S, det.DRAIN_TIMEOUT_S] and det.DRAIN_TIMEOUT_S == 2
    assert proc.waits == [det.DRAIN_TIMEOUT_S], "denetim2: ikinci zaman aşımından sonra süreç sınırlı beklenir (tanıtıcı)"
    assert det.version_timed_out(exe)
    det.clear_version_cache()


def test_cmd_araci_zaman_asiminda_torun_surec_yetim_kalmaz(monkeypatch, tmp_path) -> None:
    """ORTA-2 gerçek süreç: .cmd (cmd.exe /c) -> python torunu boruyu tutup uyur. Zaman aşımında bütün ağaç ölür,
    çağrı zaman aşımı + birkaç saniyede döner."""
    import sys
    import time

    import psutil

    det.clear_version_cache()
    pid_file = tmp_path / "torun.pid"
    script = tmp_path / "uyu.py"
    script.write_text("import os, time\nopen(os.environ['TORUN_PID'], 'w').write(str(os.getpid()))\n"
                      "time.sleep(120)\n", encoding="utf-8")
    tool = tmp_path / "yavas arac.cmd"
    tool.write_text(f'@echo off\r\n"{sys.executable}" "{script}"\r\n', encoding="utf-8")
    monkeypatch.setenv("TORUN_PID", str(pid_file))
    monkeypatch.setattr(det, "VERSION_TIMEOUT_S", 4)
    t0 = time.monotonic()
    assert det.run_version(tool) is None
    elapsed = time.monotonic() - t0
    assert det.version_timed_out(tool)
    assert elapsed < 4 + det.DRAIN_TIMEOUT_S + 3, elapsed
    torun = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and psutil.pid_exists(torun):
        try:
            if psutil.Process(torun).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.Error:
            break
        time.sleep(0.1)
    assert not psutil.pid_exists(torun), "node.exe benzeri torun süreç yetim kaldı"
    det.clear_version_cache()


def test_zaman_asimi_kurulu_dosyayi_yok_gostermez_ve_onbellege_alinir(monkeypatch, tmp_path) -> None:
    """saha(d): dosya var ama `--version` zaman aşımı -> "yok" değil "dogrulanamadi" (yarım kurulum olabilir; kurulum
    sonrası doğrulama bunu "bitti" saymaz); ikinci çağrı yeniden beklemez."""
    det.clear_version_cache()
    exe = tmp_path / ".local" / "bin" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"x")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(det.shutil, "which", lambda _n: None)
    monkeypatch.setattr(det, "kill_tree", lambda proc: None)
    calls = {"n": 0}

    def slow(*a, **k):
        calls["n"] += 1
        return FakeVersionProc(subprocess.TimeoutExpired("x", det.VERSION_TIMEOUT_S), "")

    monkeypatch.setattr(det.subprocess, "Popen", slow)
    info = det.detect("claude")
    assert info == {"state": "dogrulanamadi", "version": None, "path": str(exe)}
    assert det.detect("claude")["state"] == "dogrulanamadi" and calls["n"] == 1  # önbellek: ikinci kez beklemez
    exe.write_bytes(b"yeni surum")  # dosya değişti (güncelleme): önbellek geçersiz, yeniden denenir
    _popen(monkeypatch, FakeVersionProc("2.3.4\n"))
    assert det.detect("claude") == {"state": "kurulu", "version": "2.3.4", "path": str(exe)}
    det.clear_version_cache()


def test_sihirbaz_araclari_paralel_algilar(tmp_path) -> None:
    """saha(d): sihirbaz algılaması araç başına sıralı beklemez (5 araç x 0.4 sn yerine ~0.4 sn)."""
    import time as _t

    from masa_daemon.setup import wizard as wz

    def slow_detect(_t_name):
        _t.sleep(0.4)
        return {"state": "yok", "version": None, "path": None}

    t0 = _t.monotonic()
    out = wz.detect_wizard_tools(slow_detect)
    assert len(out) == len(det.WIZARD_TARGETS) and _t.monotonic() - t0 < 1.5  # 5 x 0.4 = 2 sn olurdu


def test_algilama_bilinen_yol_ve_eski_surum(monkeypatch, tmp_path) -> None:
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "claude.exe").write_bytes(b"")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(det.shutil, "which", lambda _n: None)
    monkeypatch.setattr(det, "run_version", lambda _p: "1.9.0")
    info = det.detect("claude")
    assert info["state"] == "eski" and info["version"] == "1.9.0"
    monkeypatch.setattr(det, "run_version", lambda _p: "2.1.0")
    assert det.detect("claude")["state"] == "kurulu"
    assert det.detect("agy")["state"] == "yok"


def test_agy_local_appdata_yolu(monkeypatch, tmp_path) -> None:
    (tmp_path / "agy" / "bin").mkdir(parents=True)
    (tmp_path / "agy" / "bin" / "agy.exe").write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "yok"))
    monkeypatch.setattr(det.shutil, "which", lambda _n: None)
    monkeypatch.setattr(det, "run_version", lambda _p: "1.5.10")
    assert det.detect("agy")["path"].endswith("agy.exe")


def test_path_birlestirme_sirayi_tekrar_ve_sinir() -> None:
    sep = os.pathsep
    out = pathenv.merge_path(f"C:\\a{sep}C:\\b", [f"c:\\B{sep}C:\\yeni{sep}", f"C:\\a{sep}\"C:\\q\""])
    assert out.split(sep) == ["C:\\a", "C:\\b", "C:\\yeni", "C:\\q"]  # büyük/küçük harf tekrarı atılır
    uzun = sep.join(f"C:\\mevcut{i}" for i in range(50))
    kesilmis = pathenv.merge_path(uzun, ["C:\\yeni-girdi-sigmaz"], limit=len(uzun))
    assert kesilmis == uzun  # mevcut girdiler asla kesilmez, sığmayan yeni girdi atlanır


def test_path_tazeleme_env_gunceller() -> None:
    env = {"PATH": "C:\\a"}
    assert pathenv.refresh_process_path(lambda: ["C:\\yeni"], env) == f"C:\\a{os.pathsep}C:\\yeni"
    assert env["PATH"].endswith("C:\\yeni")


def test_path_tazeleme_null_bayt_temizler_ve_service_refresh_guvenli(tmp_path: Path) -> None:
    sep = os.pathsep
    env = {"PATH": f"C:\\a\x00{sep}C:\\b"}
    out = pathenv.refresh_process_path(lambda: [f"C:\\yeni\x00{sep}\x00C:\\temiz"], env)
    assert "\x00" not in out
    assert out.split(sep) == ["C:\\a", "C:\\b", "C:\\yeni", "C:\\temiz"]

    hub = SimpleNamespace(publish=lambda *a, **k: None)
    svc = svc_mod.SetupService(
        hub,
        tmp_path,
        detect=lambda _t: {"state": "kurulu", "version": "1.0.0", "path": "C:\\bin\\claude.exe"},
        refresh=lambda: (_ for _ in ()).throw(ValueError("embedded null character")),
    )
    assert svc._install_blocking("claude") == ("bitti", "Zaten kurulu")


def test_pwsh_yoksa_powershell(monkeypatch) -> None:
    monkeypatch.setattr(profiles.shutil, "which", lambda _c: None)
    argv = profiles.build_argv({"command": "pwsh", "args": ["-NoLogo", "-NoExit", "-Command", "claude"]})
    assert argv[0] == "powershell.exe" and argv[-1].endswith("; claude")
    monkeypatch.setattr(profiles.shutil, "which", lambda c: "C:\\pwsh.exe")
    assert profiles.build_argv({"command": "pwsh", "args": []})[0] == "pwsh"
    monkeypatch.setattr(profiles.shutil, "which", lambda _c: None)
    assert profiles.build_argv({"command": "cmd.exe", "args": []})[0] == "cmd.exe"


def test_hata_siniflandirma() -> None:
    assert classify_failure("The remote name could not be resolved: 'claude.ai'")[0] == "atlandi-ag"
    assert classify_failure("Access is denied")[0] == "hata"
    assert "Antivirüs" in classify_failure("blocked by Windows Defender")[1]
    assert classify_failure("garip")[0] == "hata"


class FakeProc:
    def __init__(self, code: int, out: str = "", block: bool = False) -> None:
        self.pid, self.stdout, self.code = 4242, io.StringIO(out), code
        self._block = block

    def wait(self) -> int:
        if self._block:
            import time
            for _ in range(200):
                if self.code == -9:
                    break
                time.sleep(0.01)
        return self.code

    def kill(self) -> None:
        self.code = -9


def make(tmp_path, *, states, popen, network=lambda _h: True):
    """`states`: [başlangıç, kurulum sonrası]. Algılama kutusu, popen başarıyla (kod 0) dönünce ikinci duruma geçer."""
    box = {"v": states[0] if states else YOK}

    def wrapped(*a, **k):
        proc = popen(*a, **k)
        if proc.code == 0 and len(states) > 1:
            box["v"] = states[1]
        return proc

    hub = Hub()
    return SetupService(hub, tmp_path, detect=lambda _t: box["v"], network=network,
                        popen=wrapped if popen else None, refresh=lambda: None), hub


YOK = {"state": "yok", "version": None, "path": None}
OK = {"state": "kurulu", "version": "1.0.0", "path": "C:/x/agy.exe"}


@arun
async def test_kurulum_basarili_bayraklar_gizli(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.sys, "platform", "win32")
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    calls = []

    def popen(argv, **kw):
        calls.append((argv, kw))
        return FakeProc(0, "ok\n")

    s, hub = make(tmp_path, states=[YOK, OK], popen=popen)
    await s.cmd_install(p.SetupInstallParams(target="agy"))
    await s._task
    argv, kw = calls[0]
    assert argv[0] == "powershell.exe" and "-WindowStyle" in argv and "Hidden" in argv
    assert argv[-1] == "irm https://antigravity.google/cli/install.ps1 | iex"
    assert kw["creationflags"] == det.CREATE_NO_WINDOW and kw["stdin"] == subprocess.DEVNULL
    phases = [d.phase for e, d in hub.events if e == "setup.progress"]
    assert phases[0] == "hazirlaniyor" and phases[-1] == "bitti" and "dogrulaniyor" in phases
    assert s.busy is None and not s.marker.exists()


DOGRULANAMADI = {"state": "dogrulanamadi", "version": None, "path": "C:/x/agy.exe"}


def test_dogrulanamadi_arac_yeniden_kurulmaz_yalniz_yeniden_dogrulanir(tmp_path) -> None:
    """Denetim2 ORTA-B: dosya var, --version yanıt vermiyor -> kurulum betiği hiç koşmaz (sonsuz "kur" döngüsü yok);
    yeniden doğrulamada hâlâ doğrulanamıyorsa uyarılı bitti, kurulu çıktıysa bitti."""
    calls: list = []
    s, _ = make(tmp_path, states=[DOGRULANAMADI], popen=lambda a, **k: (calls.append(a), FakeProc(0))[1])
    for _ in range(3):  # kullanıcı Kur'a tekrar tekrar bassa da aynı sonuç, süreç yok
        phase, msg = s._install_blocking("agy")
        assert phase == "bitti" and "doğrulanamadı" in msg
    assert calls == []
    seq = iter([DOGRULANAMADI, OK])
    s2 = SetupService(Hub(), tmp_path, detect=lambda _t: next(seq), network=lambda _h: True,
                      popen=lambda a, **k: (calls.append(a), FakeProc(0))[1], refresh=lambda: None)
    assert s2._install_blocking("agy") == ("bitti", "Zaten kurulu") and calls == []


def test_kurulum_sonrasi_dogrulanamadi_uyarili_bitti_ve_tek_deneme(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: "C:/winget.exe")  # yedek planlar da var
    calls: list = []
    s, _ = make(tmp_path, states=[YOK, DOGRULANAMADI], popen=lambda a, **k: (calls.append(a), FakeProc(0))[1])
    phase, msg = s._install_blocking("agy")
    assert phase == "bitti" and "doğrulanamadı" in msg
    assert len(calls) == 1, "doğrulanamayan kurulumdan sonra yedek planlar koşmaz"


@arun
async def test_ag_yok_atlandi_ve_surec_baslamaz(tmp_path) -> None:
    def popen(*a, **k):
        raise AssertionError("ağ yokken süreç başlatılmamalı")

    s, hub = make(tmp_path, states=[YOK], popen=popen, network=lambda _h: False)
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert s.last["claude"].phase == "atlandi-ag"
    await s.cmd_install(p.SetupInstallParams(target="claude"))  # tekrar denenebilir
    await s._task


@arun
async def test_iki_kez_tiklama_tek_surec(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    s, _ = make(tmp_path, states=[YOK], popen=lambda *a, **k: FakeProc(0, block=False))
    first = await s.cmd_install(p.SetupInstallParams(target="agy"))
    assert first.busy == "agy"
    with pytest.raises(ControlError) as e:
        await s.cmd_install(p.SetupInstallParams(target="claude"))
    assert e.value.code == "busy"
    await s._task


@arun
async def test_iptal(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    monkeypatch.setattr(svc_mod.subprocess, "run", lambda *a, **k: None)
    proc = FakeProc(1, block=True)
    s, _ = make(tmp_path, states=[YOK], popen=lambda *a, **k: proc)
    monkeypatch.setattr(s, "_kill", lambda pr: pr.kill())  # taskkill sonucu: bayraktan SONRA çıkış kodu -9
    await s.cmd_install(p.SetupInstallParams(target="agy"))
    for _ in range(1000):  # yüklü makinede iş parçacığı geç başlayabilir
        if s._proc is not None:
            break
        await asyncio.sleep(0.01)
    assert s._proc is not None
    await s.cmd_cancel(None)
    await s._task
    assert s.last["agy"].phase == "iptal" and s.busy is None


@arun
async def test_basarisiz_betik_yedege_duser_ve_dogrulama_hatasi(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda n: "C:/npm.cmd" if n == "npm" else None)
    calls = []

    def popen(argv, **kw):
        calls.append(argv)
        return FakeProc(1 if len(calls) == 1 else 0, "garip hata\n")

    s, _ = make(tmp_path, states=[YOK, YOK], popen=popen)
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert calls[1][:4] == ["cmd.exe", "/d", "/c", "npm"]
    assert s.last["claude"].phase == "hata" and "yarım" in s.last["claude"].message  # çıkış 0 ama komut yok


@arun
async def test_eski_claude_update_calistirir(tmp_path, monkeypatch) -> None:
    calls = []
    eski = {"state": "eski", "version": "1.0.0", "path": "C:/x/claude.exe"}
    s, _ = make(tmp_path, states=[eski, {**eski, "state": "kurulu"}], popen=lambda a, **k: (calls.append(a), FakeProc(0))[1])
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert calls == [["C:/x/claude.exe", "update"]]


def test_yari_kalan_kurulum_bildirilir(tmp_path) -> None:
    marker = tmp_path / "runtime" / "setup-running.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"target": "agy"}), encoding="utf-8")
    s, _ = make(tmp_path, states=[], popen=None)
    assert s.last["agy"].phase == "hata" and "yarıda" in s.last["agy"].message and not marker.exists()
    marker.write_text("bozuk", encoding="utf-8")
    make(tmp_path, states=[], popen=None)  # bozuk işaret çökmez


def test_status_git_notu(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(det, "git_for_windows", lambda: False)
    s, _ = make(tmp_path, states=[YOK], popen=None)
    st = s.status()
    assert "Git for Windows" in st.tools[0].note and st.tools[1].note is None
    assert [t.target for t in st.tools] == ["claude", "agy"]


@arun
async def test_eski_cmd_sarmalanir_ve_etkisiz_update_basari_sayilmaz(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    calls = []
    eski = {"state": "eski", "version": "1.0.0", "path": "C:/arac/npm/claude.cmd"}
    s, _ = make(tmp_path, states=[eski], popen=lambda a, **k: (calls.append(a), FakeProc(0))[1])
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert calls[0] == ["cmd.exe", "/d", "/c", eski["path"], "update"]
    assert calls[1][0] == "powershell.exe"  # güncelleme etkisiz: resmi betiğe düşülür
    assert s.last["claude"].phase == "hata"  # hâlâ "eski": başarı sayılmaz


@arun
async def test_ag_hatasinda_yedege_dusulur_hepsi_agsa_atlandi(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda n: "C:/npm.cmd" if n == "npm" else None)
    outs = iter([FakeProc(1, "The remote name could not be resolved\n"), FakeProc(0)])
    s, _ = make(tmp_path, states=[YOK, OK], popen=lambda *a, **k: next(outs))
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert s.last["claude"].phase == "bitti"  # betik ağ hatası verdi, npm yedeği başardı
    outs = iter([FakeProc(1, "connection was closed\n"), FakeProc(1, "proxy error\n")])
    s, _ = make(tmp_path, states=[YOK], popen=lambda *a, **k: next(outs))
    await s.cmd_install(p.SetupInstallParams(target="claude"))
    await s._task
    assert s.last["claude"].phase == "atlandi-ag"


@arun
async def test_iptal_popen_sirasinda_gelirse_surec_oldurulur(tmp_path, monkeypatch) -> None:
    import threading
    import time
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    holder = {}

    def popen(*a, **k):
        t = threading.Thread(target=lambda: holder["s"]._request_cancel())
        t.start()  # iptal, popen sürerken gelir; kilit yüzünden popen bitince işlenir
        time.sleep(0.1)
        holder["proc"] = FakeProc(0)
        return holder["proc"]

    s, _ = make(tmp_path, states=[YOK], popen=popen)
    holder["s"] = s
    monkeypatch.setattr(s, "_kill", lambda proc: proc.kill())
    await s.cmd_install(p.SetupInstallParams(target="agy"))
    await s._task
    assert holder["proc"].code == -9  # yetim süreç kalmadı
    assert s.last["agy"].phase == "iptal"


@arun
async def test_daemon_kapanisinda_isaret_kalir(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(svc_mod.shutil, "which", lambda _n: None)
    proc = FakeProc(1, block=True)
    s, hub = make(tmp_path, states=[YOK], popen=lambda *a, **k: proc)
    monkeypatch.setattr(s, "_kill", lambda pr: pr.kill())
    await s.cmd_install(p.SetupInstallParams(target="agy"))
    for _ in range(100):
        if s._proc is not None:
            break
        await asyncio.sleep(0.01)
    await s.shutdown()
    await s._task
    assert s.marker.exists()
    assert json.loads(s.marker.read_text(encoding="utf-8")) == {"target": "agy"}
    s2, _ = make(tmp_path, states=[YOK], popen=None)  # sonraki açılış
    assert s2.last["agy"].phase == "hata" and "yarıda" in s2.last["agy"].message


# --- kurulu sürüm yapılandırma sağlığı (24.11): sessiz boş liste yerine görünür durum, makineden bağımsız yazım ---

def _cfg(tmp_path, vault="yok", accounts=0):
    from masa_daemon.config import load_config
    root = tmp_path / "kurulum"
    root.mkdir()
    (root / "masa.toml").write_text(f'[paths]\nvault_root = "{vault}"\ncode_root = "code"\ndata_dir = "data"\n', encoding="utf-8")
    if accounts:
        (root / "masa.local.toml").write_text('[[accounts]]\nid = "a"\ntool = "claude"\n', encoding="utf-8")
    return load_config(root)


def _svc_cfg(tmp_path, cfg):
    return SetupService(Hub(), tmp_path, detect=lambda _t: {"state": "kurulu", "version": "1", "path": None}, config=cfg)


def test_yapilandirma_vault_yoksa_gorunur_durum(tmp_path) -> None:
    st = _svc_cfg(tmp_path, _cfg(tmp_path)).status()
    assert st.config is not None and st.config.vault_ok is False and st.config.accounts == 0
    assert st.config.local_file is False and st.config.restart_needed is False


def test_yapilandirma_vault_varsa_ok(tmp_path) -> None:
    v = tmp_path / "v"
    v.mkdir()
    cfg = _cfg(tmp_path, vault=v.as_posix(), accounts=1)
    c = _svc_cfg(tmp_path, cfg).status().config
    assert c.vault_ok is True and c.accounts == 1 and c.local_file is True


@arun
async def test_configure_yeni_dosya_yazar_ve_yeniden_acilis_ister(tmp_path) -> None:
    from masa_daemon.config import load_config
    cfg = _cfg(tmp_path)
    vault = tmp_path / "Benim Vault"
    vault.mkdir()
    svc = _svc_cfg(tmp_path, cfg)
    st = await svc.cmd_configure(p.SetupConfigureParams(vault_root=str(vault)))
    assert st.config.restart_needed is True
    assert load_config(cfg.root).vault_root == vault.resolve()


@arun
async def test_configure_mevcut_hesaplari_ve_digerlerini_korur(tmp_path) -> None:
    from masa_daemon.config import load_config
    cfg = _cfg(tmp_path, accounts=1)
    vault = tmp_path / "v"
    vault.mkdir()
    await _svc_cfg(tmp_path, cfg).cmd_configure(p.SetupConfigureParams(vault_root=str(vault)))
    again = load_config(cfg.root)
    assert [a.id for a in again.accounts] == ["a"] and again.vault_root == vault.resolve()
    other = tmp_path / "w"
    other.mkdir()
    await _svc_cfg(tmp_path, again).cmd_configure(p.SetupConfigureParams(vault_root=str(other)))  # ikinci yazım: tek anahtar
    text = (cfg.root / "masa.local.toml").read_text(encoding="utf-8")
    assert text.count("vault_root") == 1 and load_config(cfg.root).vault_root == other.resolve()


@arun
@pytest.mark.parametrize("bad", ["", "   ", "gorece/yol", "C:/yok/boyle/klasor", "x\ny"])
async def test_configure_gecersiz_yolu_reddeder_ve_yazmaz(tmp_path, bad) -> None:
    cfg = _cfg(tmp_path)
    with pytest.raises(ControlError) as e:
        await _svc_cfg(tmp_path, cfg).cmd_configure(p.SetupConfigureParams(vault_root=bad))
    assert e.value.code == "bad_request"
    assert not (cfg.root / "masa.local.toml").exists()


@arun
async def test_configure_bozuk_yerel_dosyayi_ezmez(tmp_path) -> None:
    cfg = _cfg(tmp_path)
    (cfg.root / "masa.local.toml").write_text("[[accounts\nbozuk", encoding="utf-8")
    v = tmp_path / "v"
    v.mkdir()
    with pytest.raises(ControlError):
        await _svc_cfg(tmp_path, cfg).cmd_configure(p.SetupConfigureParams(vault_root=str(v)))
    assert (cfg.root / "masa.local.toml").read_text(encoding="utf-8") == "[[accounts\nbozuk"


# --- tur 1: gizlilik (ozel/.depolar), kilit, ileti sınıfları ---

def _wp(root, vault, code=None):
    from masa_daemon.setup import localcfg
    return localcfg.write_paths(root, str(vault), code)


@pytest.mark.parametrize("name", ["ozel", "Ozel.", "OZEL", ".depolar ", ".DEPOLAR", "Özel"])
def test_localcfg_ozel_depolar_varyantlari_reddedilir(tmp_path, name) -> None:
    from masa_daemon.setup import localcfg
    bad = tmp_path / "vault" / name
    try:
        bad.mkdir(parents=True)
    except OSError:
        pytest.skip("bu ad dosya sisteminde oluşturulamıyor")
    with pytest.raises(localcfg.LocalConfigError):
        _wp(tmp_path, bad)
    with pytest.raises(localcfg.LocalConfigError):
        _wp(tmp_path, tmp_path, str(bad))  # code_root da
    assert not (tmp_path / "masa.local.toml").exists()


def test_localcfg_ozel_ust_parca_ve_alt_klasor_reddedilir(tmp_path) -> None:
    from masa_daemon.setup import localcfg
    deep = tmp_path / "ozel" / "x" / "vault"
    deep.mkdir(parents=True)
    with pytest.raises(localcfg.LocalConfigError):
        _wp(tmp_path, deep)


@pytest.mark.skipif(os.name != "nt", reason="junction yalnız Windows")
def test_localcfg_ozele_giden_junction_reddedilir(tmp_path) -> None:
    import subprocess
    from masa_daemon.setup import localcfg
    real = tmp_path / "ozel"
    real.mkdir()
    link = tmp_path / "guzel"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
    with pytest.raises(localcfg.LocalConfigError):
        _wp(tmp_path, link)


def test_localcfg_normal_yol_ve_repo_gorece_yol_calisir(tmp_path) -> None:
    ok = tmp_path / "ozellik" / "vault"  # "ozel" ile başlayan ama farklı ad
    ok.mkdir(parents=True)
    _wp(tmp_path, ok)
    assert "ozellik" in (tmp_path / "masa.local.toml").read_text(encoding="utf-8")


def test_localcfg_eszamanli_20_yazma_kayipsiz(tmp_path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    vs = []
    for i in range(20):
        v = tmp_path / f"v{i}"
        v.mkdir()
        vs.append(v)
    with ThreadPoolExecutor(20) as ex:
        list(ex.map(lambda v: _wp(tmp_path, v), vs))  # hata fırlatırsa test düşer
    import tomllib
    data = tomllib.loads((tmp_path / "masa.local.toml").read_text(encoding="utf-8"))
    assert data["paths"]["vault_root"] in {v.resolve().as_posix() for v in vs}
    assert not [f for f in tmp_path.iterdir() if f.suffix == ".tmp"]


def test_localcfg_salt_okunur_tmp_birakmaz_ve_iletisi_acik(tmp_path) -> None:
    import stat
    from masa_daemon.setup import localcfg
    f = tmp_path / "masa.local.toml"
    f.write_text("[paths]\n", encoding="utf-8")
    f.chmod(stat.S_IREAD)
    v = tmp_path / "v"
    v.mkdir()
    try:
        with pytest.raises(localcfg.LocalConfigError, match="salt okunur"):
            _wp(tmp_path, v)
    finally:
        f.chmod(stat.S_IWRITE | stat.S_IREAD)
    assert not [x for x in tmp_path.iterdir() if x.suffix == ".tmp"]


def test_localcfg_bom_iletisi_bomu_soyler(tmp_path) -> None:
    from masa_daemon.setup import localcfg
    (tmp_path / "masa.local.toml").write_bytes(b"\xef\xbb\xbf[paths]\n")
    v = tmp_path / "v"
    v.mkdir()
    with pytest.raises(localcfg.LocalConfigError, match="BOM"):
        _wp(tmp_path, v)


@pytest.mark.parametrize("unc", [r"\\sunucu\pay", "//sunucu/pay"])
def test_localcfg_unc_iletisi_ag_yolu_der(tmp_path, unc) -> None:
    from masa_daemon.setup import localcfg
    with pytest.raises(localcfg.LocalConfigError, match="ağ yolu"):
        localcfg.write_paths(tmp_path, unc)
