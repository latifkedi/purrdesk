"""Gerçek daemon süreci: el sıkışma, tek örnek, daemon.json ömrü, günlükte token yok."""

import json
import socket
import time

import httpx
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from masa_daemon import protocol as p

ORIGIN = "http://tauri.localhost"


def hello(token: str, version: int = p.PROTOCOL_VERSION) -> str:
    return json.dumps({"v": 1, "id": "h1", "cmd": "hello",
                       "data": {"token": token, "protocol_version": version}})


def open_ws(port: int, **headers):
    return connect(f"ws://127.0.0.1:{port}/ws/control", additional_headers=headers or None)


def first_reply(port: int, text: str, **headers) -> dict:
    with open_ws(port, **headers) as ws:
        ws.send(text)
        return json.loads(ws.recv(timeout=5))


@pytest.fixture
def daemon(make_daemon):
    return make_daemon().start()


def test_hello_dogru_token(daemon):
    reply = first_reply(daemon.port, hello(daemon.info["token"]), Origin=ORIGIN)
    assert reply["ok"] is True
    assert reply["data"]["protocol_version"] == p.PROTOCOL_VERSION


def test_hello_yanlis_token(daemon):
    reply = first_reply(daemon.port, hello("yanlis"), Origin=ORIGIN)
    assert reply["ok"] is False and reply["error"]["code"] == "unauthorized"


def test_hello_surum_uyusmazligi(daemon):
    reply = first_reply(daemon.port, hello(daemon.info["token"], version=99), Origin=ORIGIN)
    assert reply["error"]["code"] == "version_mismatch"


def test_ilk_mesaj_hello_degilse_bad_request(daemon):
    reply = first_reply(daemon.port, json.dumps({"v": 1, "id": "x", "cmd": "snapshot", "data": {}}))
    assert reply["error"]["code"] == "bad_request" and reply["id"] == "x"


def test_yabanci_origin_reddedilir(daemon):
    with pytest.raises(InvalidStatus):
        # Token doğru olsa bile yabancı Origin el sıkışmadan önce kapanır
        with open_ws(daemon.port, Origin="http://evil.example") as ws:
            ws.send(hello(daemon.info["token"]))
            ws.recv(timeout=5)


def test_yabanci_host_reddedilir(daemon):
    with pytest.raises(InvalidStatus):
        with open_ws(daemon.port, Host="evil.example") as ws:
            ws.send(hello(daemon.info["token"]))
            ws.recv(timeout=5)
    r = httpx.get(f"http://127.0.0.1:{daemon.port}/health", headers={"Host": "evil.example"})
    assert r.status_code == 403


def test_originsiz_istek_kabul_ama_token_sart(daemon):
    # Bilinçli karar (auth.py): Origin'siz istek tarayıcı dışı yerel süreçtir; token yine zorunlu.
    assert first_reply(daemon.port, hello(daemon.info["token"]))["ok"] is True
    assert first_reply(daemon.port, hello("yanlis"))["error"]["code"] == "unauthorized"


def test_health(daemon):
    body = httpx.get(f"http://127.0.0.1:{daemon.port}/health").json()
    p.Health.model_validate(body)
    assert body["pid"] == daemon.info["pid"]


def test_snapshot_bos_bolumlerle_gecerli(daemon):
    with open_ws(daemon.port, Origin=ORIGIN) as ws:
        ws.send(hello(daemon.info["token"]))
        ws.recv(timeout=5)
        ws.send(json.dumps({"v": 1, "id": "s1", "cmd": "snapshot", "data": {}}))
        reply = json.loads(ws.recv(timeout=5))
    assert reply["ok"] is True
    p.Snapshot.model_validate(reply["data"])
    assert reply["data"]["projects"] == [] and reply["data"]["limit"] is None


def test_ikinci_baslatma_temiz_cikar(daemon):
    second = daemon.spawn()
    out, err = second.communicate(timeout=15)
    assert second.returncode == 0 and "zaten çalışıyor" in out
    assert daemon.proc.poll() is None
    assert httpx.get(f"http://127.0.0.1:{daemon.port}/health").status_code == 200


def test_port_baska_programdaysa_net_hata(make_daemon):
    d = make_daemon()
    with socket.socket() as s:
        s.bind(("127.0.0.1", d.port))
        s.listen()
        proc = d.spawn()
        _, err = proc.communicate(timeout=15)
    assert proc.returncode == 2 and "başka bir program" in err
    assert not d.json_path.exists()


def test_shutdown_daemon_json_siler_ve_cikar(daemon):
    info = daemon.info
    assert set(info) == {"port", "pid", "token", "read_token"} and info["port"] == daemon.port
    with open_ws(daemon.port, Origin=ORIGIN) as ws:
        ws.send(hello(info["token"]))
        ws.recv(timeout=5)
        ws.send(json.dumps({"v": 1, "id": "d1", "cmd": "daemon.shutdown",
                            "data": {"kill_terminals": True}}))
        assert json.loads(ws.recv(timeout=5))["ok"] is True
    daemon.proc.wait(timeout=15)
    assert daemon.proc.returncode == 0
    assert not daemon.json_path.exists()


def test_zorla_kapanista_bayat_dosya_yeniden_baslangicta_degisir(make_daemon):
    d = make_daemon().start()
    old = d.info
    d.kill()
    assert d.json_path.exists()  # öldürülünce silinemez; bayat kalır
    d.start()
    new = d.info
    assert new["pid"] != old["pid"]
    assert new["token"] != old["token"]


def test_gunlukte_token_yok(daemon):
    token = daemon.info["token"]
    first_reply(daemon.port, hello("gizli-yanlis-token-123"), Origin=ORIGIN)
    first_reply(daemon.port, hello(token), Origin=ORIGIN)
    with pytest.raises(InvalidStatus):
        with open_ws(daemon.port, Origin="http://evil.example"):
            pass
    time.sleep(0.3)
    log = daemon.log_path.read_text("utf-8")
    assert "daemon başlıyor" in log and "token geçersiz" in log
    assert token not in log and "gizli-yanlis-token-123" not in log


def test_ctrl_break_ile_zarif_kapanis(tmp_path):
    """P13a: Gerçek pwsh süreci açıkken CTRL_BREAK ile daemon zarifçe kapanır (exit 0, daemon.json silinir)."""
    import os
    import signal
    import subprocess
    import sys
    from conftest import DAEMON_SRC, DaemonProc, free_port, ready, Screen, write_term_toml

    root = tmp_path / "ctrl_break"
    root.mkdir(parents=True, exist_ok=True)
    write_term_toml(root)
    port = free_port()
    d = DaemonProc(root, port)
    d.proc = subprocess.Popen(
        [sys.executable, "-m", "masa_daemon", "--root", str(root), "--port", str(port)],
        cwd=DAEMON_SRC, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        d.wait_ready()
        info = d.info
        # 1. Kontrol soketi üzerinden pwsh terminali aç
        with open_ws(port, Origin=ORIGIN) as ws:
            ws.send(hello(info["token"]))
            while True:
                m = json.loads(ws.recv(timeout=5))
                if m.get("id") == "h1":
                    assert m["ok"] is True
                    break

            rid = f"t{time.monotonic_ns()}"
            ws.send(json.dumps({"v": 1, "id": rid, "cmd": "terminal.open", "data": {"profile": "pwsh"}}))
            while True:
                opened = json.loads(ws.recv(timeout=10))
                if opened.get("id") == rid:
                    assert opened["ok"] is True
                    tid = opened["data"]["id"]
                    break

            # 2. Terminal soketine bağlanıp gerçek pwsh'ın yanıt verdiğini doğrula
            with connect(f"ws://127.0.0.1:{port}/ws/term/{tid}", proxy=None) as term_ws:
                term_ws.send(json.dumps({"type": "attach", "token": info["token"], "cols": 80, "rows": 24}))
                screen = Screen(term_ws)
                ready(screen)

        # 3. CTRL_BREAK gönder: uvicorn kapanmalı, Job Object temizlenmeli, daemon.json silinmeli
        os.kill(d.proc.pid, signal.CTRL_BREAK_EVENT)
        d.proc.wait(timeout=10)
        assert d.proc.returncode == 0
        assert not d.json_path.exists()
    finally:
        d.stop()
