"""P5 denetim düzeltmeleri: limit yarışı, worktree kök sınırı, olay döngüsü, ilk çerçeve zaman aşımı,
Ctrl+C bayrağı, çıkmış terminal üst sınırı, halka kesiminde UTF-8 hizası."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import psutil
import pytest
from websockets.exceptions import ConnectionClosed

from conftest import TERM_TOKEN, Live, ready, write_term_toml
from masa_daemon import protocol as p
from masa_daemon import ws_term
from masa_daemon.git import GitError, list_worktrees
from masa_daemon.git import status as gs
from masa_daemon.terminal import manager as mgr
from masa_daemon.terminal import profiles
from masa_daemon.terminal import pty as ptymod
from masa_daemon.terminal.session import Ring


@pytest.fixture
def live3(tmp_path):
    write_term_toml(tmp_path, max_terminals=3)
    srv = Live(tmp_path)
    yield srv
    srv.stop()


def _git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def _junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def _open_on_own_connection(live, results, i, barrier):
    ws = live.connect("/ws/control")
    ws.send(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TERM_TOKEN, "protocol_version": 1}}))
    ws.recv(timeout=10)
    barrier.wait()
    ws.send(json.dumps({"v": 1, "id": "o", "cmd": "terminal.open", "data": {"profile": "pwsh"}}))
    while True:
        msg = json.loads(ws.recv(timeout=60))
        if msg.get("id") == "o":
            results[i] = msg
            return


# --- 1. limit yarışı ---

def test_eszamanli_acma_siniri_asmaz(live3):
    n, results = 8, {}
    barrier = threading.Barrier(n)
    threads = [threading.Thread(target=_open_on_own_connection, args=(live3, results, i, barrier))
               for i in range(n)]
    [t.start() for t in threads]
    [t.join(90) for t in threads]
    assert len(results) == n
    ok = [r for r in results.values() if r["ok"]]
    refused = [r for r in results.values() if not r["ok"]]
    assert len(ok) == 3, [r.get("error") for r in refused]
    assert {r["error"]["code"] for r in refused} == {"limit_reached"}
    assert len(live3.manager.terminals) == 3


def test_basarisiz_baslatma_yeri_geri_verir(live3, monkeypatch):
    real = ptymod.spawn
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise OSError("sahte başlatma hatası")
        return real(*a, **kw)

    monkeypatch.setattr(ptymod, "spawn", flaky)
    for _ in range(3):
        assert live3.call("terminal.open", {"profile": "pwsh"})["error"]["code"] == "internal"
    for _ in range(3):  # üç başarısız deneme yer tutmamalı
        assert live3.call("terminal.open", {"profile": "pwsh"})["ok"]
    assert live3.call("terminal.open", {"profile": "pwsh"})["error"]["code"] == "limit_reached"


# --- 2. worktree kök sınırı ---

def test_kok_disi_worktree_reddedilir(live, tmp_path):
    code = live.cfg.code_root
    repo = code / "proje"
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("commit", "-q", "--allow-empty", "-m", "ilk", cwd=repo)
    outside = tmp_path / "disari-wt"
    _git("worktree", "add", "-q", "-b", "dis", str(outside), cwd=repo)
    live.manager.project_roots = lambda: {"p": repo}
    wid = next(w.id for w in list_worktrees(repo) if w.branch == "dis")  # P8 kimliği
    reply = live.call("terminal.open", {"profile": "pwsh", "project_id": "p", "worktree_id": wid})
    assert not reply["ok"] and reply["error"]["code"] == "forbidden_cwd", reply
    assert live.manager.terminals == {}


def test_sahte_worktree_yolu_ve_junction_reddedilir(live, tmp_path, monkeypatch):
    code = live.cfg.code_root
    (code / "proje").mkdir()
    outside = tmp_path / "disari"
    outside.mkdir()
    _junction(code / "bag-wt", outside)  # kök içinde duran ama dışarıyı gösteren bağ
    fake = {"a" * 12: Path(os.environ["SystemRoot"]) / "System32", "b" * 12: code / "bag-wt"}
    monkeypatch.setattr(live.manager, "list_worktrees", lambda root: [
        p.Worktree(id=k, path=str(v)) for k, v in fake.items()])
    live.manager.project_roots = lambda: {"p": code / "proje"}
    for wid in fake:
        reply = live.call("terminal.open", {"profile": "pwsh", "project_id": "p", "worktree_id": wid})
        assert not reply["ok"] and reply["error"]["code"] == "forbidden_cwd", (wid, reply)
    assert live.manager.terminals == {}


# --- 3. olay döngüsünde eşzamanlı subprocess ---

def _fake_git(tmp_path, pidfile) -> Path:
    cmd = tmp_path / "sahte-git.cmd"
    cmd.write_text(f'@echo off\r\n"{sys.executable}" -c "import os,time;'
                   f"open(r'{pidfile}','w').write(str(os.getpid()));time.sleep(60)\"\r\n", encoding="utf-8")
    return cmd


def test_yavas_git_olay_dongusunu_tutmaz(live, tmp_path, monkeypatch):
    code = live.cfg.code_root
    (code / "proje").mkdir()
    live.manager.project_roots = lambda: {"p": code / "proje"}
    monkeypatch.setattr(gs, "GIT_CMD", [str(_fake_git(tmp_path, tmp_path / "pid.txt"))])
    monkeypatch.setattr(gs, "TIMEOUT_S", 3)
    out = {}
    t = threading.Thread(target=lambda: out.update(live.call(
        "terminal.open", {"profile": "pwsh", "project_id": "p", "worktree_id": "x"})))
    t.start()
    time.sleep(1)  # git şimdi asılı
    t0 = time.monotonic()
    assert httpx.get(f"http://127.0.0.1:{live.cfg.port}/health", timeout=5).json()["ok"]
    assert time.monotonic() - t0 < 0.8, "olay döngüsü git beklerken yanıtsız kaldı"
    t.join(20)
    assert out["error"]["code"] == "forbidden_cwd"


def test_git_zaman_asiminda_cocuk_agaci_olur(tmp_path, monkeypatch):
    pidfile = tmp_path / "pid.txt"
    monkeypatch.setattr(gs, "GIT_CMD", [str(_fake_git(tmp_path, pidfile))])
    monkeypatch.setattr(gs, "TIMEOUT_S", 1.5)
    with pytest.raises(GitError):
        list_worktrees(tmp_path)
    pid = int(pidfile.read_text())
    time.sleep(0.3)
    assert not psutil.pid_exists(pid), "zaman aşımından sonra git çocuğu yaşıyor"


# --- 4. ilk çerçeve zaman aşımı ---

def test_ilk_cerceve_gelmezse_baglanti_kapanir(live, monkeypatch):
    monkeypatch.setattr(ws_term, "FIRST_FRAME_S", 0.5)
    tid = live.open()
    ws = live.connect(f"/ws/term/{tid}")  # hiçbir şey yollamaz
    with pytest.raises(ConnectionClosed):
        ws.recv(timeout=5)
    assert live.manager.get(tid) is not None  # terminal etkilenmez


# --- 5. Ctrl+C yok sayma bayrağı ---

_CTRL_PROBE = r"""
import ctypes, signal, sys, time
sys.path[:0] = [{src!r}]
from masa_daemon.terminal import pty as ptymod
hit = []
signal.signal(signal.SIGINT, lambda *a: hit.append(1))
k = ctypes.WinDLL('kernel32')
k.GenerateConsoleCtrlEvent(0, 0); time.sleep(0.5)
before = len(hit)
p = ptymod.spawn(["pwsh", "-NoLogo", "-NoProfile"], {cwd!r}, dict(__import__('os').environ), 80, 24)
time.sleep(0.5)
k.GenerateConsoleCtrlEvent(0, 0); time.sleep(0.7)
open({out!r}, 'w').write(f"{{before}} {{len(hit)}}")
p.close()
"""


def test_spawn_sonrasi_daemon_ctrl_c_yok_sayiyor(tmp_path):
    out = tmp_path / "sonuc.txt"
    script = tmp_path / "probe.py"
    src = str(Path(ptymod.__file__).resolve().parents[2])
    script.write_text(_CTRL_PROBE.format(src=src, cwd=str(tmp_path), out=str(out)), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
    try:
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
    before, after = map(int, out.read_text().split())
    assert before == 0, "ölçüm düzeneği: başlangıçta yok sayma açık olmalı"
    assert after == 0, "spawn sonrası daemon Ctrl+C'yi yok saymayı bıraktı"


def test_eszamanli_spawn_bayrak_yarisi_yok(monkeypatch):
    """Kilit: spawn'lar iç içe geçmez; her biri başlamadan önce bayrağı kapatıp bitince açar."""
    log, active, overlap = [], [0], []

    class K:
        def SetConsoleCtrlHandler(self, h, add):
            log.append(bool(add))
            return 1

    def fake_spawn(*a, **kw):
        active[0] += 1
        overlap.append(active[0])
        time.sleep(0.05)
        active[0] -= 1
        raise OSError("sahte")

    monkeypatch.setattr(ptymod, "_K32", K())
    monkeypatch.setattr(ptymod.PtyProcess, "spawn", fake_spawn)
    ts = [threading.Thread(target=lambda: pytest.raises(OSError, ptymod.spawn, ["x"], ".", {}, 80, 24))
          for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert max(overlap) == 1
    assert log == [False, True] * 6  # hata dahil her spawn bayrağı geri açar


def test_spawn_onceki_ctrl_c_durumunu_korur(monkeypatch):
    """P13a: SetConsoleCtrlHandler finally bloğunda önceki durumu saklayıp geri yükler."""
    log = []

    class K:
        def SetConsoleCtrlHandler(self, h, add):
            log.append(bool(add))
            return 1

    monkeypatch.setattr(ptymod, "_K32", K())
    fake_pty = type("FakePty", (), {"pid": 1234})()
    monkeypatch.setattr(ptymod.PtyProcess, "spawn", lambda *a, **kw: fake_pty)

    # 1. Önceki durum False ise spawn bitince False geri yüklenir
    ptymod.set_ctrl_c_ignored(False)
    log.clear()
    ptymod.spawn(["x"], ".", {}, 80, 24)
    assert log == [False, False]
    assert ptymod.get_ctrl_c_ignored() is False

    # 2. Önceki durum True ise spawn bitince True geri yüklenir
    ptymod.set_ctrl_c_ignored(True)
    log.clear()
    ptymod.spawn(["x"], ".", {}, 80, 24)
    assert log == [False, True]
    assert ptymod.get_ctrl_c_ignored() is True

    # 3. Spawn hata fırlatsa bile önceki durum geri yüklenir
    def fail_spawn(*a, **kw):
        raise RuntimeError("hata")

    monkeypatch.setattr(ptymod.PtyProcess, "spawn", fail_spawn)
    ptymod.set_ctrl_c_ignored(False)
    log.clear()
    with pytest.raises(RuntimeError):
        ptymod.spawn(["x"], ".", {}, 80, 24)
    assert log == [False, False]
    assert ptymod.get_ctrl_c_ignored() is False

    # Temizlik: varsayılan True durumuna döndür
    ptymod.set_ctrl_c_ignored(True)


def test_ctrl_c_durumu_ayarlayici_spawn_kilidini_bekler(monkeypatch):
    """P13a denetim: set_ctrl_c_ignored spawn sırasında araya girip durumu bozamaz."""
    import threading
    from masa_daemon.terminal import pty as ptymod

    class K:
        def SetConsoleCtrlHandler(self, h, add):
            return 1

    monkeypatch.setattr(ptymod, "_K32", K())
    ptymod.set_ctrl_c_ignored(True)
    done = threading.Event()
    with ptymod._SPAWN_LOCK:
        t = threading.Thread(target=lambda: (ptymod.set_ctrl_c_ignored(False), done.set()))
        t.start()
        assert not done.wait(0.3), "ayarlayıcı spawn kilidini beklemeliydi"
    assert done.wait(3)
    t.join()
    assert ptymod.get_ctrl_c_ignored() is False
    ptymod.set_ctrl_c_ignored(True)


# --- 6. çıkmış terminal üst sınırı ---

def test_cikmis_terminal_kayitlari_sinirli(live, monkeypatch):
    monkeypatch.setattr(mgr, "MAX_EXITED", 2)
    ids = []
    for _ in range(4):
        tid = live.open()
        s = live.attach(tid)
        ready(s)
        s.type("exit\r")
        s.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
        ids.append(tid)
        time.sleep(0.2)
    snap = live.call("snapshot", {})["data"]["terminals"]
    assert [t["id"] for t in snap] == ids[-2:]  # en eskiler düştü
    assert all(t["status"] == "exited" for t in snap)


def test_cikmis_terminal_siniri_saymaz(live3):
    for _ in range(3):
        tid = live3.open()
        s = live3.attach(tid)
        ready(s)
        s.type("exit\r")
        s.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
    for _ in range(3):  # çıkmışlar yer tutmuyor
        assert live3.call("terminal.open", {"profile": "pwsh"})["ok"]


def test_max_exited_yapilandirmadan_okunur_ve_uygulanir(tmp_path):
    """P13a: max_exited masa.toml üzerinden yapılandırılabilir; varsayılan 8 kalır."""
    from masa_daemon.config import load_config
    # 1. Varsayılan değer 8
    cfg_default = load_config(tmp_path)
    assert cfg_default.max_exited == 8

    # 2. masa.toml ile özel max_exited = 3 ayarı
    write_term_toml(tmp_path, max_terminals=8)
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        "[terminal]\nmax_terminals = 8\nmax_exited = 3\n"
        '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo"]\n',
        encoding="utf-8")
    cfg_custom = load_config(tmp_path)
    assert cfg_custom.max_exited == 3

    # 3. Canlı daemon üzerinde test: 4 terminal açılıp kapatılır, 3 tanesi tutulur
    srv = Live(tmp_path)
    try:
        assert srv.manager.max_exited == 3
        ids = []
        for _ in range(4):
            tid = srv.open()
            s = srv.attach(tid)
            ready(s)
            s.type("exit\r")
            s.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
            ids.append(tid)
            time.sleep(0.1)
        snap = srv.call("snapshot", {})["data"]["terminals"]
        assert [t["id"] for t in snap] == ids[-3:]  # son 3 tanesi kalır, en eskisi düşer
        assert all(t["status"] == "exited" for t in snap)
    finally:
        srv.stop()


# --- 7. halka kesimi UTF-8 sınırında ---

@pytest.mark.parametrize("text", ["ğüşıöçĞÜŞİÖÇ", "😀🎉🚀", "─│┌ş😀a"])
def test_halka_kesimi_karakter_sinirinda(text):
    for cap in range(5, 40):
        ring = Ring(cap=cap)
        data = (text * 10).encode("utf-8")
        for i in range(0, len(data), 7):  # parçalar karakter ortasından bölünür
            ring.append(data[i:i + 7])
        ring.get().decode("utf-8")  # strict: bölünmüş karakter varsa UnicodeDecodeError
        assert ring.size <= cap


# --- birleştirme: kapanış sırası ---

def test_kapanista_terminaller_db_den_once_kapanir(live):
    hooks = live.app.state.hub.shutdown_hooks
    names = [getattr(h, "__qualname__", "") for h in hooks]
    assert names.index("TerminalManager.shutdown") < next(i for i, n in enumerate(names) if "lambda" in n)
