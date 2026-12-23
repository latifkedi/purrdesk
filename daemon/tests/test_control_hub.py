"""ControlHub: komut kaydı, olay yayını (seq), snapshot sağlayıcıları, yavaş istemci, günlük sızıntısı."""

import asyncio
import json
import logging
import threading
import time

import pytest
from starlette.testclient import TestClient

from masa_daemon import auth, config, protocol as p, runtime
from masa_daemon.app import create_app
from masa_daemon.ws_control import QUEUE_MAX, Client, ControlError

TOKEN = "t0k"
HOST = "127.0.0.1:8770"


@pytest.fixture
def app(tmp_path):
    return create_app(config.load_config(tmp_path, 8770), TOKEN)


@pytest.fixture
def client(app):
    return TestClient(app, base_url=f"http://{HOST}")


def connect(client):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello",
                             "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    return ws.receive_json()


def test_kayitsiz_komut_not_found(app, client):
    app.state.hub.handlers.pop("settings.get", None)  # P9 kaydeder; kayıtsız durumu burada kur
    ws = connect(client)
    reply = call(ws, "settings.get", {})
    assert reply["ok"] is False and reply["error"]["code"] == "not_found"


def test_kayitli_komut_calisir_ve_control_error_kodu_doner(app, client):
    app.state.hub.register("settings.get", lambda params: p.SettingsValues(values={"a": 1}))

    async def rename(params):
        raise ControlError("not_found", "terminal yok")
    app.state.hub.register("terminal.rename", rename)
    ws = connect(client)
    assert call(ws, "settings.get", {})["data"] == {"values": {"a": 1}}
    err = call(ws, "terminal.rename", {"id": "x", "title": "y"}, rid="2")
    assert err["error"] == {"code": "not_found", "message": "terminal yok"}


def test_isleyici_hatasi_internal_ve_icerik_sizmaz(app, client, caplog):
    def boom(params):
        raise RuntimeError("gizli-icerik")
    app.state.hub.register("settings.get", boom)
    ws = connect(client)
    reply = call(ws, "settings.get", {})
    assert reply["error"]["code"] == "internal" and "gizli" not in reply["error"]["message"]


def test_uzun_suren_komut_oteki_alanlari_bekletmez_ayni_alanda_sira_korunur(app, client):
    """Açılışta araç sürümü sorgusu 15 sn sürebiliyor: o arada ayar, proje ve terminal komutları yanıt almalı."""
    hub, bitir, sira = app.state.hub, threading.Event(), []

    async def yavas(params):
        await asyncio.to_thread(bitir.wait, 20)
        sira.append("status")
        return {}

    async def ayni_alan(params):
        sira.append("cancel")
        return {}
    hub.register("setup.status", yavas)
    hub.register("setup.wizard_status", ayni_alan)
    hub.register("settings.get", lambda params: p.SettingsValues(values={"a": 1}))
    ws = connect(client)
    for rid, cmd in (("1", "setup.status"), ("2", "setup.wizard_status"), ("3", "settings.get")):
        ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": {}}))
    assert ws.receive_json()["id"] == "3" and sira == []
    bitir.set()
    assert [ws.receive_json()["id"] for _ in range(2)] == ["1", "2"]
    assert sira == ["status", "cancel"]


def test_baglanti_kopunca_suren_komut_yarida_kesilmez(app, monkeypatch):
    hub = app.state.hub

    async def go():
        bitir, bitti = asyncio.Event(), asyncio.Event()

        async def yavas(params):
            await bitir.wait()
            bitti.set()
            return {}
        hub.register("setup.status", yavas)
        gelen = [{"type": "websocket.receive", "text": json.dumps({"v": 1, "id": "1", "cmd": "setup.status", "data": {}})},
                 {"type": "websocket.disconnect"}]

        class Ws:
            headers = {"host": HOST, "origin": "http://tauri.localhost"}

            async def accept(self):
                pass

            async def receive(self):
                return gelen.pop(0)

        async def tamam(_ws):
            return "write"
        monkeypatch.setattr(hub, "_handshake", tamam)
        await asyncio.wait_for(hub.serve(Ws()), 5)  # komut sürerken kopar
        assert not bitti.is_set() and hub._running
        bitir.set()
        await asyncio.wait_for(bitti.wait(), 5)
    asyncio.run(go())


def test_gecersiz_istek_bad_request(client):
    ws = connect(client)
    ws.send_text(json.dumps({"v": 1, "id": "z", "cmd": "yok", "data": {}}))
    assert ws.receive_json()["error"]["code"] == "bad_request"


def test_olaylar_seq_ile_artar_ve_sema_gecerli(app, client):
    ws = connect(client)
    hub = app.state.hub
    hub.publish("limit.updated", p.Limit(five_hour_pct=1.5, weekly_pct=2.0, measured_at=5, stale=False))
    hub.publish("tasks.changed", {"tasks": []})
    first, second = ws.receive_json(), ws.receive_json()
    assert (first["seq"], second["seq"]) == (1, 2)
    from pydantic import TypeAdapter
    adapter = TypeAdapter(p.ControlEvent)
    adapter.validate_python(first)
    adapter.validate_python(second)


def test_snapshot_saglayicilar_ve_bozuk_saglayici(app, client):
    hub = app.state.hub
    hub.register_snapshot("settings", lambda: {"tema": "koyu"})

    async def tasks():
        return []
    hub.register_snapshot("tasks", tasks)

    def bad():
        raise RuntimeError("x")
    hub.register_snapshot("projects", bad)
    ws = connect(client)
    data = call(ws, "snapshot", {})["data"]
    assert data["settings"] == {"tema": "koyu"} and data["projects"] == [] and data["tasks"] == []
    p.Snapshot.model_validate(data)


def test_snapshot_bilinmeyen_bolum_reddedilir(app):
    with pytest.raises(ValueError):
        app.state.hub.register_snapshot("yok", lambda: [])


def test_yavas_istemci_kuyrugu_sinirli(app):
    c = Client()
    for i in range(QUEUE_MAX + 5):
        c.push({"n": i})
    assert c.overflowed and c.queue.qsize() == 1 and c.queue.get_nowait() is None


def test_token_ok_sabit_zamanli_karsilastirma():
    assert auth.token_ok("a", "a") and not auth.token_ok("a", "b")


def test_yapilandirma_yerel_dosya_ustune_biner(tmp_path):
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "v"\ndata_dir = "d"\n[daemon]\nport = 1111\n'
        '[profiles.pwsh]\ncommand = "pwsh"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text('[paths]\nvault_root = "Y"\n[daemon]\nport = 2222\n',
                                              encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert cfg.port == 2222
    assert cfg.vault_root == (tmp_path / "Y").resolve() and cfg.data_dir == (tmp_path / "d").resolve()
    assert cfg.profiles["pwsh"]["command"] == "pwsh"
    assert cfg.daemon_json == cfg.data_dir / "runtime" / "daemon.json"
    assert config.load_config(tmp_path, port=9).port == 9


def test_yapilandirma_dosyasiz_varsayilanlar(tmp_path):
    cfg = config.load_config(tmp_path)
    # Port ayarı yoksa kullanıcıya özgü otomatik aralıktan ilk aday (sabit 8770 değil)
    assert cfg.port == runtime.port_candidates(cfg.data_dir)[0] and cfg.port_pref is None and not cfg.port_fixed
    assert cfg.host == "127.0.0.1" and cfg.max_terminals == 16


def test_redact_filtresi_tokeni_maskeler():
    from masa_daemon.runtime import _Redact
    rec = logging.LogRecord("masa", logging.INFO, "", 0, "token=%s", ("SECRET123",), None)
    _Redact("SECRET123").filter(rec)
    assert "SECRET123" not in rec.getMessage() and "***" in rec.getMessage()


@pytest.mark.parametrize("host", ["0.0.0.0", "localhost", "::1", "192.168.1.20"])
def test_host_yalniz_127_0_0_1_kabul_edilir(tmp_path, host):
    (tmp_path / "masa.toml").write_text(f'[daemon]\nhost = "{host}"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="127.0.0.1"):
        config.load_config(tmp_path)


def test_127_0_0_1_kabul_ve_izinli_host_listesi_dar(tmp_path):
    (tmp_path / "masa.toml").write_text('[daemon]\nhost = "127.0.0.1"\n', encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    assert cfg.host == "127.0.0.1"
    assert auth.allowed_hosts(cfg.host, cfg.port) == frozenset({"127.0.0.1:8770"})
