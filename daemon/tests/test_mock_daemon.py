"""Sahte daemon (P1b): gerçek süreçle hello -> snapshot -> olay akışı ve güvenlik denetimleri."""

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from pydantic import TypeAdapter
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from masa_daemon import protocol as p

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "test-token"
ORIGIN = "http://tauri.localhost"
EVT = TypeAdapter(p.ControlEvent)
TERM_OUT = TypeAdapter(p.TermServerFrame)
RESP = TypeAdapter(p.ControlResponse)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def stderr_log(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("mock") / "stderr.txt"


@pytest.fixture(scope="module")
def port(stderr_log: Path):
    port = _free_port()
    err = stderr_log.open("wb")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "tools" / "mock_daemon.py"), "--port", str(port),
         "--interval", "0.1", "--token", TOKEN],
        stdout=subprocess.DEVNULL, stderr=err,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.5)
                break
            except httpx.TransportError:
                assert proc.poll() is None, "mock_daemon erken kapandı"
                assert time.monotonic() < deadline, "mock_daemon açılmadı"
                time.sleep(0.1)
        yield port
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        err.close()


def _hello(ws, token: str = TOKEN, version: int = 1) -> p.OkResponse | p.ErrorResponse:
    ws.send(json.dumps({"v": version, "id": "h", "cmd": "hello",
                        "data": {"token": token, "protocol_version": version}}))
    return RESP.validate_json(ws.recv(timeout=5))


def test_health(port: int) -> None:
    health = p.Health.model_validate_json(httpx.get(f"http://127.0.0.1:{port}/health").text)
    assert health.ok and health.protocol_version == p.PROTOCOL_VERSION


def test_hello_snapshot_olay(port: int) -> None:
    with connect(f"ws://127.0.0.1:{port}/ws/control", origin=ORIGIN) as ws:
        hello = _hello(ws)
        assert hello.ok and p.parse_result("hello", hello.data).protocol_version == 1
        ws.send(json.dumps({"v": 1, "id": "s1", "cmd": "snapshot", "data": {}}))
        seen = []
        snap = None
        while snap is None or len(seen) < 2:
            msg = json.loads(ws.recv(timeout=5))
            if "seq" in msg:
                seen.append(EVT.validate_python(msg))
            else:
                resp = RESP.validate_python(msg)
                assert resp.id == "s1" and resp.ok
                snap = p.parse_result("snapshot", resp.data)
        assert len(snap.projects) == 6
        assert [e.seq for e in seen] == sorted(e.seq for e in seen)


def test_gecersiz_istek_bad_request(port: int) -> None:
    with connect(f"ws://127.0.0.1:{port}/ws/control") as ws:
        assert _hello(ws).ok
        ws.send(json.dumps({"v": 1, "id": "x", "cmd": "terminal.kill", "data": {}}))
        while True:
            msg = json.loads(ws.recv(timeout=5))
            if "seq" not in msg:
                break
        assert msg["error"]["code"] == "bad_request"


@pytest.mark.parametrize(("token", "version", "code"),
                         [("yanlis", 1, "unauthorized"), (TOKEN, 2, "version_mismatch")])
def test_el_sikisma_reddi(port: int, token: str, version: int, code: str) -> None:
    with connect(f"ws://127.0.0.1:{port}/ws/control", origin=ORIGIN) as ws:
        resp = _hello(ws, token, version)
        assert not resp.ok and resp.error.code == code


def _raw_upgrade(port: int, path: str, host: str) -> bytes:
    req = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(req.encode())
        return s.recv(64)


def test_yabanci_origin_ve_host_reddedilir(port: int) -> None:
    for path in ("/ws/control", "/ws/term/t1"):
        with pytest.raises(InvalidStatus) as exc:
            connect(f"ws://127.0.0.1:{port}{path}", origin="http://evil.example")
        assert exc.value.response.status_code == 403
        assert _raw_upgrade(port, path, f"localhost:{port}").startswith(b"HTTP/1.1 403")
        assert _raw_upgrade(port, path, "evil.example").startswith(b"HTTP/1.1 403")
        assert _raw_upgrade(port, path, f"127.0.0.1:{port}").startswith(b"HTTP/1.1 101")
    r = httpx.get(f"http://127.0.0.1:{port}/health", headers={"Host": "evil.example"})
    assert r.status_code == 403
    r_local = httpx.get(f"http://127.0.0.1:{port}/health", headers={"Host": f"localhost:{port}"})
    assert r_local.status_code == 403
    r_org = httpx.get(f"http://127.0.0.1:{port}/health", headers={"Origin": "http://evil.example"})
    assert r_org.status_code == 403


def test_terminal_oynatma_ve_yanki(port: int) -> None:
    with connect(f"ws://127.0.0.1:{port}/ws/term/t1", origin=ORIGIN) as ws:
        ws.send(json.dumps({"type": "attach", "token": TOKEN, "cols": 120, "rows": 32}))
        out = ws.recv(timeout=5)
        assert isinstance(out, bytes) and out.startswith(b"\x1bc") and "çğıöşü".encode() in out
        ws.send("ğü\r".encode())
        assert ws.recv(timeout=5) == "ğü\r".encode()
        ws.send(json.dumps({"type": "resize", "cols": 0, "rows": 1}))
        err = TERM_OUT.validate_json(ws.recv(timeout=5))
        assert isinstance(err, p.ErrorFrame) and err.code == "bad_request"


@pytest.mark.parametrize(("tid", "token", "code"),
                         [("t1", "yanlis", "unauthorized"), ("t99", TOKEN, "not_found")])
def test_terminal_attach_reddi(port: int, tid: str, token: str, code: str) -> None:
    with connect(f"ws://127.0.0.1:{port}/ws/term/{tid}") as ws:
        ws.send(json.dumps({"type": "attach", "token": token, "cols": 80, "rows": 24}))
        err = TERM_OUT.validate_json(ws.recv(timeout=5))
        assert isinstance(err, p.ErrorFrame) and err.code == code


def test_selamsiz_kopma_sessiz_ve_traceback_yok(port: int, stderr_log: Path) -> None:
    # Dosyanın sonunda: önceki testlerin kopmaları da günlükte denetlenir.
    for path in ("/ws/control", "/ws/term/t1"):
        with connect(f"ws://127.0.0.1:{port}{path}", origin=ORIGIN):
            pass  # hello/attach göndermeden kapat
    with connect(f"ws://127.0.0.1:{port}/ws/control", origin=ORIGIN) as ws:
        assert _hello(ws).ok
    time.sleep(0.5)
    log = stderr_log.read_text(encoding="utf-8", errors="replace")
    assert "Traceback" not in log and "Exception" not in log, log
