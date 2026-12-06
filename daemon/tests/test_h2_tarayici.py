"""H2 ve v0.3 tarayıcı paylaşım koruması testleri: site eşleme, boru teslimi, MCP masa_kasa_doldur, kasa/şifre paylaşım engeli."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.app import create_app
from masa_daemon.kasa.onay import ShellChannel
from masa_daemon.kasa.service import KasaService, verify_fill_origin
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
FAST_KDF = {"t": 1, "m_kib": 8 * 1024, "p": 1}
TOKEN, READ = "yaz-h2-token", "oku-h2-token"
HOST = "127.0.0.1:8770"


def _load_mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_h2", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _connect(client: TestClient, token: str):
    ws = client.websocket_connect("/ws/control", headers={"host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
    return ws, ws.receive_json()


def _call(ws, cmd: str, data: dict, rid: str = "1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def _setup_kasa_with_entries(tmp_path: Path, entries: list[dict], *, publish_fill=None, get_open_tab=None) -> KasaService:
    svc = KasaService(tmp_path, kdf=FAST_KDF, publish_fill=publish_fill, get_open_tab=get_open_tab)
    g = svc.grants.issue("setup", "")
    svc.setup(p.KasaSetupParams(password="CokGucluParola123!", grant=g))
    if entries:
        export = tmp_path / "bw.json"
        export.write_text(json.dumps({"items": entries}), encoding="utf-8")
        ig = svc.grants.issue("import", str(export))
        svc.import_file(p.KasaImportParams(path=str(export), format="bitwarden_json", grant=ig))
    return svc


def _bw_login(name: str, uri: str, user: str, pw: str) -> dict:
    return {
        "type": 1,
        "name": name,
        "login": {"uris": [{"uri": uri}], "username": user, "password": pw},
    }


def test_verify_fill_origin_kurallari():
    # eTLD+1 ve alt alan adı eşleşmesi
    assert verify_fill_origin("https://login.ornek.com.tr/giris", "ornek.com.tr") == ("login.ornek.com.tr", "ornek.com.tr")
    assert verify_fill_origin("https://a.ornek.com/login", "b.ornek.com") == ("a.ornek.com", "ornek.com")

    # HTTP reddedilir (fail-closed)
    with pytest.raises(ControlError, match="https"):
        verify_fill_origin("http://login.ornek.com.tr/giris", "ornek.com.tr")

    # Çok kiracılı public suffix izolasyonu
    with pytest.raises(ControlError):
        verify_fill_origin("https://a.github.io/login", "b.github.io")
    assert verify_fill_origin("https://a.github.io/login", "a.github.io") == ("a.github.io", "a.github.io")

    # Farklı alan adı / sonek sahteciliği
    with pytest.raises(ControlError):
        verify_fill_origin("https://not-ornek.com/login", "ornek.com")

    # Punycode / IDN homograf koruması: diakritik katlama YOK!
    with pytest.raises(ControlError):
        verify_fill_origin("https://xn--trkiye-3ya.gov.tr/giris", "turkiye.gov.tr")
    assert verify_fill_origin("https://xn--trkiye-3ya.gov.tr/giris", "türkiye.gov.tr")[0] == "xn--trkiye-3ya.gov.tr"

    # URL'siz kayıt veya userinfo'lu adres reddedilir
    with pytest.raises(ControlError):
        verify_fill_origin("https://ornek.com/", "")
    with pytest.raises(ControlError):
        verify_fill_origin("https://user:pass@example.com/", "example.com")


def test_shell_channel_fill_ve_origin_dogrulamasi(tmp_path):
    svc = _setup_kasa_with_entries(tmp_path, [
        _bw_login("Ornek", "https://ornek.com/login", "kullanici-ornek", "CokGizliSifre99!"),
    ])
    lg = svc.grants.issue("list", "")
    eid = svc.list(p.KasaListParams(grant=lg)).entries[0].id
    ch = ShellChannel(svc.grants, tmp_path, 8770, fill_fn=svc.fill_secret_for_shell)

    # Geçerli https eşleşmesi borudan döner
    ok = ch.handle_request(json.dumps({"action": "fill", "entry_id": eid, "page_url": "https://login.ornek.com/auth"}).encode())
    assert ok["username"] == "kullanici-ornek"
    assert ok["password"] == "CokGizliSifre99!"
    assert ok["site"] == "ornek.com"

    # HTTP veya yanlış site reddedilir
    bad_http = ch.handle_request(json.dumps({"action": "fill", "entry_id": eid, "page_url": "http://ornek.com/auth"}).encode())
    assert "error" in bad_http and "password" not in bad_http
    bad_host = ch.handle_request(json.dumps({"action": "fill", "entry_id": eid, "page_url": "https://evil.example/auth"}).encode())
    assert "error" in bad_host and "password" not in bad_host
    bad_id = ch.handle_request(json.dumps({"action": "fill", "entry_id": "../hack", "page_url": "https://ornek.com"}).encode())
    assert "error" in bad_id


def test_fill_request_rate_limit_ve_bos_sayac_ve_sifre_sizmaz(tmp_path):
    prompts: list[p.KasaFillPrompt] = []
    tab = {"page_id": "p1", "url": "https://login.ornek.com/signin", "host": "login.ornek.com", "https": True}
    svc = _setup_kasa_with_entries(
        tmp_path,
        [_bw_login("Ornek", "https://ornek.com", "ali", "AslaSizmamali!123")],
        publish_fill=prompts.append,
        get_open_tab=lambda pid: tab if pid in (None, "p1") else None,
    )
    before_act = svc._last_activity
    svc.monotonic = lambda: before_act + 10.0

    for _ in range(6):
        res = svc.fill_request(p.KasaFillRequestParams(page_id="p1"))
        assert res.status == "pending_user_confirm"
        dumped = res.model_dump_json()
        assert "AslaSizmamali" not in dumped
        assert "ali" not in dumped
    assert svc._last_activity == before_act, "ajan isteği boşta kilit sayacını uzatmamalı"
    assert len(prompts) == 6
    assert "AslaSizmamali" not in prompts[0].model_dump_json()

    # 7. istek 1 dakikada hız sınırına takılır
    with pytest.raises(ControlError) as exc:
        svc.fill_request(p.KasaFillRequestParams(page_id="p1"))
    assert exc.value.code == "busy"


def test_read_token_yetki_siniri_ve_paylasim_korumasi(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.hub.read_token = READ
    app.state.kasa._kdf_overrides = FAST_KDF
    client = TestClient(app, base_url=f"http://{HOST}")

    ws_full, _ = _connect(client, TOKEN)
    ws_read, _ = _connect(client, READ)

    # read_token kasa.fill.candidates ve browser.tabs.sync çağıramaz
    assert _call(ws_read, "kasa.fill.candidates", {"url": "https://ornek.com"}, "r1")["error"]["code"] == "unauthorized"
    assert _call(ws_read, "browser.tabs.sync", {"tabs": []}, "r2")["error"]["code"] == "unauthorized"

    # Kasa kur ve kayıt ekle
    g = app.state.kasa.grants.issue("setup", "")
    assert _call(ws_full, "kasa.setup", {"password": "CokGucluParola123!", "grant": g}, "f1")["ok"] is True
    export = tmp_path / "bw.json"
    export.write_text(json.dumps({"items": [_bw_login("Ornek", "https://ornek.com", "ali", "SifreGizli123!")]}), encoding="utf-8")
    ig = app.state.kasa.grants.issue("import", str(export))
    assert _call(ws_full, "kasa.import", {"path": str(export), "format": "bitwarden_json", "grant": ig}, "f2")["ok"] is True

    # Açık sekme senkronu + read_token fill.request
    assert _call(ws_full, "browser.tabs.sync", {
        "tabs": [{"page_id": "p1", "url": "https://login.ornek.com/giris?tok=secret", "title": "Giriş", "active": True}],
    }, "f3")["ok"] is True
    r3 = _call(ws_read, "kasa.fill.request", {}, "r3")
    assert r3["ok"] is True and r3["data"]["status"] == "pending_user_confirm"
    assert "SifreGizli123" not in json.dumps(r3)

    # Kasada kaydı olan sitede ve şifre alanlı sayfada browser.page.share reddedilir
    sh_kasa = _call(ws_full, "browser.page.share", {
        "page_id": "p1", "shared": True, "url": "https://app.ornek.com/panel", "title": "Panel", "text": "içerik",
    }, "f4")
    assert sh_kasa["ok"] is False and sh_kasa["error"]["code"] == "forbidden_path"

    sh_pw = _call(ws_full, "browser.page.share", {
        "page_id": "p2", "shared": True, "url": "https://temiz.example/form", "title": "Form", "text": "içerik",
        "has_password_field": True,
    }, "f5")
    assert sh_pw["ok"] is False and sh_pw["error"]["code"] == "forbidden_path"


def test_mcp_masa_kasa_doldur_sifre_sizdirmaz(monkeypatch):
    mcp = _load_mcp()
    monkeypatch.setattr(mcp, "daemon_call", lambda cmd, params=None: {
        "status": "pending_user_confirm", "page_id": "p1", "site": "ornek.com", "entry_name": "Ornek",
    })
    out = json.loads(mcp.tool_kasa_doldur({"sayfa_id": "p1", "kayit_adi": "Ornek"}))
    assert out["durum"] == "pending_user_confirm"
    assert out["site"] == "ornek.com"
    assert "password" not in out and "sifre" not in out
