"""H2 ve v0.3 tarayıcı paylaşım testleri: site eşleme, boru teslimi, MCP masa_kasa_doldur, kasa sitesi ve şifre alanlı SSO sayfası paylaşımı (serbest), şifre değeri sızmaz."""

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

    # Kasada kaydı olan sitede sayfa paylaşımı artık serbesttir (kasa_site engeli kalktı)
    sh_kasa = _call(ws_full, "browser.page.share", {
        "page_id": "p1", "shared": True, "url": "https://app.ornek.com/panel", "title": "Panel", "text": "içerik",
    }, "f4")
    assert sh_kasa["ok"] is True
    shared = _call(ws_full, "browser.page.shared", {}, "f4b")
    assert shared["ok"] is True
    assert any(p["page_id"] == "p1" and p["host"] == "app.ornek.com" for p in shared["data"]["pages"])
    assert "SifreGizli123" not in json.dumps(shared)

    # Şifre alanı içeren SSO giriş sayfası da paylaşılabilir (password_field engeli kalktı); değer metinde yok
    sh_pw = _call(ws_full, "browser.page.share", {
        "page_id": "p2", "shared": True, "url": "https://temiz.example/form", "title": "Giriş",
        "text": "Kullanıcı adı\nParola\nGiriş yap", "has_password_field": True,
    }, "f5")
    assert sh_pw["ok"] is True
    shared = _call(ws_full, "browser.page.shared", {}, "f5b")
    assert any(p["page_id"] == "p2" and p["host"] == "temiz.example" for p in shared["data"]["pages"])
    assert "SifreGizli123" not in json.dumps(shared)

    # tabs_sync şifre alanı bilgisini taşır ama açık paylaşımı düşürmez
    assert _call(ws_full, "browser.tabs.sync", {
        "tabs": [{"page_id": "p2", "url": "https://temiz.example/form", "title": "Giriş", "active": True,
                  "has_password_field": True}],
    }, "f5c")["ok"] is True
    shared = _call(ws_full, "browser.page.shared", {}, "f5d")
    assert any(p["page_id"] == "p2" for p in shared["data"]["pages"])

    # Kilitliyken ajan doldurma isteği reddedilir (kilit kuralı sürer)
    assert _call(ws_full, "kasa.lock", {}, "f6")["ok"] is True
    r_locked = _call(ws_read, "kasa.fill.request", {}, "f6b")
    assert r_locked["ok"] is True and r_locked["data"]["status"] == "locked"


def test_mcp_masa_kasa_doldur_sifre_sizdirmaz(monkeypatch):
    mcp = _load_mcp()
    monkeypatch.setattr(mcp, "daemon_call", lambda cmd, params=None, timeout=5.0: {
        "status": "pending_user_confirm", "page_id": "p1", "site": "ornek.com", "entry_name": "Ornek",
    })
    out = json.loads(mcp.tool_kasa_doldur({"sayfa_id": "p1", "kayit_adi": "Ornek"}))
    assert out["durum"] == "pending_user_confirm"
    assert out["site"] == "ornek.com"
    assert "password" not in out and "sifre" not in out


def test_sifre_degeri_sayfa_metni_ajan_ozeti_ve_mcp_ciktisinda_gorunmez(monkeypatch):
    """Şifre değeri (normal ve dolum sonrası) sayfa metni/özet/MCP çıktısında yok: shell input value okumaz,
    password alanını maskeler; MCP de password satırı/input value'sunu savunma olarak maskeler."""
    secret = "SahteGizliParola-XYZ9!"
    shell = (ROOT / "shell" / "src-tauri" / "src" / "browser.rs").read_text(encoding="utf-8")
    extract = shell.split('const EXTRACT_JS: &str = r#"', 1)[1].split('"#;', 1)[0]
    snapshot = shell.split('pub(crate) const AGENT_SNAPSHOT_JS: &str = r##"', 1)[1].split('"##;', 1)[0]
    fill = shell.split("pub(crate) fn build_fill_js", 1)[1].split("/// Her belgede", 1)[0]
    assert "[type=\"password\"]" in extract and "input" in extract
    assert ".value" not in extract, "sayfa metni çıkarma input değerlerini okumamalı"
    filled = '(el.value ? " [dolu]" : "")'  # yalnız dolu olup olmadığı yazılır
    assert "isPw" in snapshot and f'password \\"•••\\""  + {filled}'.replace("  ", " ") in snapshot, "şifre satırı sabit maskeli olmalı (lbl/title/aria-label değil)"
    assert ".value" not in snapshot.replace(filled, ""), "ajan özeti password değerini okumamalı"
    assert 'return ask("secret", el);' in shell, "kart alanı kullanıcıya sorulmadan yazılmaz"
    assert "return passTo(el);" in shell, "şifre, nereye gideceği denetlenmeden yazılmaz"
    assert "desc.set.call(el, v)" in fill and '"ok:both"' in fill and '"ok:password"' in fill
    assert "document.body.innerHTML" not in extract

    mcp = _load_mcp()
    monkeypatch.setattr(mcp, "daemon_call", lambda cmd, params=None, timeout=5.0: {
        "ok": True, "page_id": "p1", "url": "https://kimlik.ege.edu.tr/", "host": "kimlik.ege.edu.tr",
        "title": "Ege Giriş", "message": "özet alındı",
        # Kabuk gerçekte password alanını "" ile maskeler; en kötü durumda değer gelse bile MCP maskeler.
        "snapshot": f'[ref=e1] textbox "Kullanıcı adı"\n[ref=e2] password "{secret}" (kullanıcıya sorulur)\nGiriş yap',
    })
    out = mcp.tool_tarayici_ozet({"sayfa_id": "p1"})
    assert secret not in out and "•••" in out and "kullanıcıya sorulur" in out

    framed = mcp.format_untrusted_web_data(
        "https://kimlik.ege.edu.tr/", "kimlik.ege.edu.tr",
        f'<input type="password" value="{secret}"> Giriş yap',
    )
    assert secret not in framed and "•••" in framed
    # B3 PoC girdileri: öznitelik sırası, boşluklu/tırnaksız type, karışık tırnaklı value ve kaçışlı snapshot etiketi
    poc = [
        '<input value="S3CR3T" type="password">',
        '<input value="S3CR3T" type=password/>',
        '<input value="S3CR3T"type="password">',
        '<input/type="password" value="S3CR3T">',
        '<input type="text" autocomplete="current-password" value="S3CR3T">',
        '<input autocomplete="new-password" value="S3CR3T">',
        '<input placeholder="enter type=text here" type="password" value="S3CR3T">',
        '<input title=it\'s type=\'password\' value=\'S3CR3T\'>',
        '<input type=" password " value="S3CR3T">',
        '<input type=password value=S3CR3T>',
        '<input type="password" value="a\'bS3CR3T">',
        '<input value=\'a"bS3CR3T\' type=password>',
        '<input\n  TYPE = "Password"\n  VALUE = "S3CR3T">',
        '<input type="password" value="S3CR3T"',
        '[ref=e2] password "foo\\"S3CR3T" (kullanıcıya sorulur)',
        "[ref=e2] password 'foo\\'S3CR3T' (kullanıcıya sorulur)",
        '[ref=e2] password foo S3CR3T (kullanıcıya sorulur)',
    ]
    for bad in poc:
        masked = mcp._mask_password_values(bad)
        assert "S3CR3T" not in masked, (bad, masked)
        assert "•••" in masked, (bad, masked)
    # B3-R2: Türkçe İ (U+0130) indeks kayması ve kapanmamış tırnak yutması
    b3r2 = [
        'Ege Üniversitesi GİRİŞ\n<input type="password" value="S3CR3T">',
        'İ\n<input type="password" value="S3CR3T">',
        '<input placeholder="ŞİFRE" type="text" value="ok"><input type="password" value="S3CR3T">',
        '<input title="kesik\n<input type="password" value="S3CR3T">',
    ]
    for bad in b3r2:
        masked = mcp._mask_password_values(bad)
        assert "S3CR3T" not in masked, (bad, masked)
        assert "•••" in masked, (bad, masked)
    framed_tr = mcp.format_untrusted_web_data(
        "https://kimlik.ege.edu.tr/login", "kimlik.ege.edu.tr",
        'Ege Üniversitesi GİRİŞ\n<input type="password" value="S3CR3T">',
    )
    assert "S3CR3T" not in framed_tr and "•••" in framed_tr and "GİRİŞ" in framed_tr
    # Kabuk çıktısındaki sabit maskeli password satırı MCP'de de ••• kalır
    assert mcp._mask_password_values('[ref=e2] password "" (kullanıcıya sorulur)') == '[ref=e2] password "•••" (kullanıcıya sorulur)'
    assert mcp._mask_password_values('[ref=e2] password "•••" (kullanıcıya sorulur)') == '[ref=e2] password "•••" (kullanıcıya sorulur)'
    # Şifre olmayan meşru input/satırlar değişmez
    for legit in (
        '<input type="text" value="gorunur">',
        '<input name="q" value="arama" placeholder="type=password yaz">',
        '<p>password: yönetici paneli</p>',
        '[ref=e1] textbox "Kullanıcı adı"',
        '[ref=e2] button "Giriş yap"',
    ):
        assert mcp._mask_password_values(legit) == legit, legit

    # Paylaşılan SSO giriş sayfası metni de MCP'de şifre değerini taşımaz; maske vardır
    monkeypatch.setattr(mcp, "daemon_call", lambda cmd, params=None, timeout=5.0: {
        "pages": [{
            "page_id": "p1", "url": "https://kimlik.ege.edu.tr/login", "host": "kimlik.ege.edu.tr",
            "text": f'Kullanıcı adı\n[ref=e2] password "{secret}" (kullanıcıya sorulur)\nGiriş yap',
        }],
    })
    shared_out = mcp.tool_acik_sayfa_metni({})
    assert secret not in shared_out and "•••" in shared_out and "Giriş yap" in shared_out
