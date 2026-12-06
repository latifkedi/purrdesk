"""P5 kabul: süreç ağacı temizliği, daemon ölümü, yeniden bağlanma, yavaş istemci, 10 terminal sızıntısı."""

import gc
import base64
import dataclasses
import json
import os
import re
import socket
import sys
import threading
import time

import psutil
import pytest
from websockets.sync.client import connect

from conftest import TERM_TOKEN, DaemonProc, Screen, free_port, ready, write_term_toml
from masa_daemon.terminal import session as sessmod

PY = getattr(sys, "_base_executable", sys.executable)  # venv başlatıcısı ağaca ek süreç katmasın
# pwsh → python → python (konsoldan kopuk torun: S1'de geç atamada kaçan durum)
TREE = (
    "import subprocess, sys, time\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'], creationflags=8)\n"
    "print('AGAC' + 'HAZIR', flush=True)\n"
    "time.sleep(300)\n")


def _tree_cmd(tmp_path) -> str:
    script = tmp_path / "agac.py"
    script.write_text(TREE, encoding="utf-8")
    return f"& '{PY}' '{script}'\r"


def _wait_dead(pids, timeout: float = 15) -> list[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = [p for p in pids if _running(p)]
        if not alive:
            return []
        time.sleep(0.2)
    return alive


def _frame(opcode: int, payload: bytes) -> bytes:
    """İstemciden sunucuya maskeli tek WebSocket çerçevesi."""
    n, mask = len(payload), os.urandom(4)
    size = bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big")
    return bytes([0x80 | opcode]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def _running(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _tree(pid: int) -> list[int]:
    return [pid, *(c.pid for c in psutil.Process(pid).children(recursive=True))]


def _wait_tree(pid: int, n: int, timeout: float = 15) -> list[int]:
    deadline = time.monotonic() + timeout
    while len(pids := _tree(pid)) < n:
        assert time.monotonic() < deadline, f"ağaç kurulmadı: {pids}"
        time.sleep(0.1)
    return pids


@pytest.mark.parametrize("force", [False, True])
def test_kapatinca_alt_surec_agaci_olur(live, tmp_path, force):
    tid = live.open()
    s = live.attach(tid)
    ready(s)
    s.type(_tree_cmd(tmp_path))
    s.until_text("AGACHAZIR")
    pids = _wait_tree(live.manager.get(tid).session.pty.pid, 3)
    assert live.call("terminal.close", {"id": tid, "force": force})["ok"]
    assert _wait_dead(pids) == []
    assert live.manager.get(tid) is None


def test_daemon_olunce_terminal_agaci_olur(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    d = DaemonProc(root, free_port()).start()
    try:
        info = d.info
        url = f"ws://127.0.0.1:{d.port}"
        with connect(f"{url}/ws/control", proxy=None) as ctl:
            ctl.send(json.dumps({"v": 1, "id": "h", "cmd": "hello",
                                 "data": {"token": info["token"], "protocol_version": 1}}))
            assert json.loads(ctl.recv(timeout=10))["ok"]
            ctl.send(json.dumps({"v": 1, "id": "o", "cmd": "terminal.open", "data": {"profile": "pwsh"}}))
            while (reply := json.loads(ctl.recv(timeout=30))).get("id") != "o":
                pass
            assert reply["ok"], reply
            with connect(f"{url}/ws/term/{reply['data']['id']}", proxy=None, max_size=None) as ws:
                ws.send(json.dumps({"type": "attach", "token": info["token"], "cols": 100, "rows": 30}))
                s = Screen(ws)
                ready(s)
                s.type(_tree_cmd(tmp_path))
                s.until_text("AGACHAZIR")
                daemon = psutil.Process(info["pid"])
                kids = [c.pid for c in daemon.children(recursive=True)]
                names = {psutil.Process(k).name().lower() for k in kids}
                assert {"pwsh.exe", "python.exe"} <= names, names
                daemon.kill()  # yalnız daemon; ağaç öldürme (taskkill /T) yok, temizliği Job yapmalı
        assert _wait_dead([info["pid"], *kids]) == []
    finally:
        d.stop()


def test_kopup_baglaninca_cikti_kaybi_yok(live):
    tid = live.open()
    try:
        s = live.attach(tid)
        ready(s)
        s.type("1..400 | % { Write-Output ('SATIR' + $_ + 'X'); Start-Sleep -Milliseconds 5 }; "
               "Write-Output ('BIT'+'TI')\r")
        s.until_text("SATIR40X")
        session = live.manager.get(tid).session
        onceki_boyut = session.ring.size
        s.ws.close()  # istemci koptu; çıktı sürüyor, oturum yaşıyor
        deadline = time.monotonic() + 10
        while session.ring.size <= onceki_boyut and time.monotonic() < deadline:
            time.sleep(0.05)
        assert session.exited is False
        s2 = live.attach(tid)
        s2.until_text("BITTI", 60)
        assert s2.raw.startswith(sessmod.RESET)
        assert {int(n) for n in re.findall(r"SATIR(\d+)X", s2.text())} == set(range(1, 401))
    finally:
        try:
            live.call("terminal.close", {"id": tid, "force": True})
        except Exception:
            pass


def test_yavas_istemcide_kuyruk_sinirli_ve_resync(live, tmp_path, monkeypatch):
    limit = 256 * 1024
    monkeypatch.setattr(sessmod, "CLIENT_BYTES", limit)
    flood = tmp_path / "sel.py"
    flood.write_text("import sys\nline = 'Z' * 190 + '\\n'\nfor _ in range(60000):\n    sys.stdout.write(line)\n"
                     "sys.stdout.flush()\nprint('SEL' + 'BITTI')\n", encoding="utf-8")
    tid = live.open()
    ready(live.attach(tid))
    session = live.manager.get(tid).session
    # Ham soketli istemci: attach eder, komutu yollar, sonra hiç okumaz (küçük alma tamponu).
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.connect(("127.0.0.1", live.cfg.port))
    sock.sendall((f"GET /ws/term/{tid} HTTP/1.1\r\nHost: 127.0.0.1:{live.cfg.port}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n"
                  "Sec-WebSocket-Version: 13\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        head += sock.recv(1)
    assert head.startswith(b"HTTP/1.1 101")
    sock.sendall(_frame(1, json.dumps({"type": "attach", "token": TERM_TOKEN, "cols": 100, "rows": 30}).encode()))
    deadline = time.monotonic() + 10
    while len(session.clients) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    peak, stop = [0], threading.Event()

    def sample():
        while not stop.is_set():
            peak[0] = max([peak[0], *(c.bytes for c in list(session.clients))])
            time.sleep(0.002)
    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    sock.sendall(_frame(2, f"& '{PY}' '{flood}'\r".encode()))
    deadline = time.monotonic() + 90
    while not any(c.overflow for c in list(session.clients)) and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(1)  # taşmadan sonra da çıktı sürerken kuyruk sınırda kalmalı
    stop.set()
    sampler.join()
    assert any(c.overflow for c in session.clients)
    assert 0 < peak[0] <= limit
    # şimdi oku: resync çerçevesi ve ardından yeniden oynatma gelmeli
    sock.settimeout(1)
    got, deadline = bytearray(), time.monotonic() + 90
    while b"SELBITTI" not in got and time.monotonic() < deadline:
        try:
            got += sock.recv(1 << 20)
        except TimeoutError:
            pass
    sock.close()
    assert b'{"type":"resync"}' in got
    assert session.resyncs >= 1
    assert b"SELBITTI" in got  # resync sonrası akış sürüyor


def test_on_terminal_ac_kapa_sizintisiz(live):
    me = psutil.Process()

    def round_trip():
        ids = [live.open() for _ in range(10)]
        screens = [live.attach(tid) for tid in ids]
        for sc in screens:
            ready(sc)
        for i, tid in enumerate(ids):
            assert live.call("terminal.close", {"id": tid, "force": i % 2 == 0})["ok"]
        for sc in screens:
            sc.ws.close()
        assert live.manager.terminals == {}

    def own_threads() -> int:
        # asyncio varsayılan yürütücüsünün iş parçacıkları (ad öneki "asyncio_") havuzdur, sızıntı değil:
        # P16'dan beri kapatma to_thread kullanır ve havuz yük altında tembelce büyüyebilir.
        return sum(1 for t in threading.enumerate() if not t.name.startswith("asyncio_"))

    def settled(base_threads: int) -> None:
        deadline = time.monotonic() + 15
        # P16: kapatma arka planda; tutamaklar ölçülmeden önce kapatma görevleri bitmiş olmalı
        while (me.children(recursive=True) or own_threads() > base_threads or live.manager._closing_tasks) \
                and time.monotonic() < deadline:
            time.sleep(0.2)
        assert me.children(recursive=True) == []
        assert own_threads() <= base_threads, [t.name for t in threading.enumerate()]

    # ilk tur havuz iş parçacıklarını (asyncio varsayılan yürütücüsü) ısıtır; sızıntı ikinci turda ölçülür
    round_trip()
    settled(own_threads() + 1)
    base_threads, handles = own_threads(), me.num_handles()
    round_trip()
    settled(base_threads)
    gc.collect()  # P16 arka plan kapatma görevleri döngüsel referansla tutabilir; gerçek sızıntı gc sonrası da kalır
    assert me.num_handles() - handles < 100


def test_ust_sinir_limit_reached(live):
    live.manager.cfg = dataclasses.replace(live.cfg, max_terminals=2)
    live.open()
    live.open()
    reply = live.call("terminal.open", {"profile": "pwsh"})
    assert reply["error"]["code"] == "limit_reached"


def test_kapatma_cagrisi_hemen_doner_surec_arka_planda_sonlanir(live, tmp_path):
    """P16d: terminal.close (force=False) nazik bekleme süresini bekletmeden döner; süreç arka planda ölür."""
    tid = live.open()
    s = live.attach(tid)
    ready(s)
    s.type(_tree_cmd(tmp_path))
    s.until_text("AGACHAZIR")
    pids = _wait_tree(live.manager.get(tid).session.pty.pid, 3)

    t0 = time.monotonic()
    reply = live.call("terminal.close", {"id": tid, "force": False})
    elapsed = time.monotonic() - t0

    assert reply["ok"] is True
    assert elapsed < 0.8, f"kapatma yanıtı arka planı bekledi: {elapsed:.2f}s"
    assert live.manager.get(tid) is None
    assert _wait_dead(pids) == []
