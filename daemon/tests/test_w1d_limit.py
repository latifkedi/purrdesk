"""W1-D: limit durumu (Antigravity günlüğü, havuz adresi) ve kullanıcının kendi LLM API anahtarı (tool="api")."""

import http.server
import json
import logging
import threading
import tomllib
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from masa_collectors.http import HttpError
from masa_daemon import accounts as accmod
from masa_daemon import agy_quota, api_accounts, config, credstore, quota
from masa_daemon.app import create_app
from masa_daemon.wiring import account_summaries

SECRET = "sk-" "test-ABCDEFGH12345678WXYZ"
NOW = 1_800_000_000_000


class FakeBackend:
    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.fail_write = False
        self.fail_delete = False

    def write(self, target: str, secret: str) -> None:
        if self.fail_write:
            raise credstore.CredStoreError("kasa kapalı")
        self.items[target] = secret

    def read(self, target: str) -> str | None:
        return self.items.get(target)

    def delete(self, target: str) -> None:
        if self.fail_delete:
            raise credstore.CredStoreError("silinemedi")
        self.items.pop(target, None)


@pytest.fixture
def be():
    b = FakeBackend()
    credstore.set_backend(b)
    yield b
    credstore.set_backend(None)


@pytest.fixture
def root(tmp_path: Path, be: FakeBackend) -> Path:
    (tmp_path / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text('[[accounts]]\nid = "ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n',
                                              encoding="utf-8")
    api_accounts.configure(tmp_path / "data", tmp_path, now_fn=lambda: NOW)
    return tmp_path


def accounts_of(root: Path):
    return config.load_config(root, 8770).accounts


def add(root: Path, **kw):
    args = {"provider": "openai", "label": "Okul", "base_url": None, "budget": None, "raw_key": SECRET}
    args.update(kw)
    return accmod.add_api_account(root, args["provider"], args["label"], args["base_url"], args["budget"], args["raw_key"])


# --- credstore ---

def test_anahtar_kirpilir_ve_ici_bosluk_reddedilir():
    assert credstore.clean_key("  sk-abc123def456\r\n") == "sk-abc123def456"
    assert credstore.clean_key('"sk-abc123def456"') == "sk-abc123def456"
    for bad in ("", "   ", "sk-abc def", "sk-abc\ndef", "a" * 5000):
        with pytest.raises(credstore.CredStoreError):
            credstore.clean_key(bad)
    assert credstore.last4("sk-" "test-ABCDEFGH12345678WXYZ") == "WXYZ"
    assert credstore.last4("kisa") == ""  # kısa anahtarda ipucu yok


def test_gecersiz_hesap_kimligi_hedef_olusturmaz():
    with pytest.raises(credstore.CredStoreError):
        credstore.target_for("../x")


def test_kasa_yazimi_dogrulanmazsa_geri_silinir(be: FakeBackend):
    be.read = lambda t: "baska"  # type: ignore[method-assign]
    with pytest.raises(credstore.CredStoreError):
        credstore.save_key("api1", SECRET)
    assert be.items == {}


# --- hesap ekleme / silme ---

def test_ekleme_anahtari_toml_ve_state_e_yazmaz(root: Path, be: FakeBackend):
    acc_id, accounts, warns = add(root, budget=20.0)
    assert acc_id == "api1" and warns == []
    text = (root / "masa.local.toml").read_text(encoding="utf-8")
    assert SECRET not in text and "WXYZ" not in text
    data = tomllib.loads(text)["accounts"][1]
    assert data == {"id": "api1", "label": "Okul", "tool": "api", "order": 1, "provider": "openai", "budget_usd": 20.0}
    assert be.items["Masa/api/api1"] == SECRET
    acc = next(a for a in accounts if a.id == "api1")
    assert (acc.provider, acc.budget_usd) == ("openai", 20.0)
    assert add(root, label="İkinci")[0] == "api2"
    assert not any(SECRET in f.read_text(encoding="utf-8", errors="ignore") for f in root.rglob("*") if f.is_file())


def test_kasa_erisilemezse_hesap_eklenmez_duz_metne_dusmez(root: Path, be: FakeBackend):
    be.fail_write = True
    before = (root / "masa.local.toml").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="hesap eklenmedi"):
        add(root)
    assert (root / "masa.local.toml").read_text(encoding="utf-8") == before
    assert be.items == {}


def test_toml_yazimi_basarisizsa_kasadaki_kayit_silinir(root: Path, be: FakeBackend, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(accmod, "write_local_toml", boom)
    with pytest.raises(OSError):
        add(root)
    assert be.items == {}


def test_ayni_etiket_ve_gecersiz_girdiler_reddedilir(root: Path):
    add(root)
    with pytest.raises(ValueError, match="zaten var"):
        add(root)
    with pytest.raises(ValueError):
        add(root, provider="bilinmeyen", label="x")
    with pytest.raises(ValueError):
        add(root, label="y", budget=-3.0)
    with pytest.raises(credstore.CredStoreError if False else ValueError):
        add(root, label="z", raw_key="boşluklu anahtar")


def test_silince_credential_ve_durum_de_silinir(root: Path, be: FakeBackend):
    add(root)
    api_accounts.ack_paid(accounts_of(root)[1])
    accmod.remove_account(root, "api1")
    assert be.items == {}
    assert "api1" not in api_accounts.store().data["accounts"]
    assert [a.id for a in accounts_of(root)] == ["ana"]


def test_credential_silinemezse_hesap_korunur(root: Path, be: FakeBackend):
    add(root)
    be.fail_delete = True
    with pytest.raises(ValueError, match="hesap korundu"):
        accmod.remove_account(root, "api1")
    assert [a.id for a in accounts_of(root)] == ["ana", "api1"]
    assert "Masa/api/api1" in be.items


def test_api_hesabi_varsayilan_olamaz_ve_ana_sayilmaz(root: Path):
    add(root)
    with pytest.raises(ValueError, match="varsayılan"):
        accmod.set_default_account(root, "api1")
    accmod.remove_account(root, "api1")  # env'siz olsa da "Ana" korumasına takılmaz


def test_butce_yaz_ve_kaldir(root: Path):
    add(root)
    assert next(a for a in accmod.set_api_budget(root, "api1", 12.5) if a.id == "api1").budget_usd == 12.5
    assert next(a for a in accmod.set_api_budget(root, "api1", None) if a.id == "api1").budget_usd is None
    with pytest.raises(ValueError):
        accmod.set_api_budget(root, "ana", 5.0)
    with pytest.raises(ValueError):
        accmod.set_api_budget(root, "api1", 0)


def test_ozel_adres_dogrulama():
    assert api_accounts.validate_new("custom", "https://llm.example.com/v1/", None)[1] == "https://llm.example.com/v1"
    _, _, w = api_accounts.validate_new("custom", "http://127.0.0.1:11434/v1", None)
    assert w and "yerel ağ" in w[0]
    _, _, w = api_accounts.validate_new("custom", "http://192.168.1.5/v1", None)
    assert w and "yerel ağ" in w[0]
    _, _, w = api_accounts.validate_new("custom", "http://llm.example.com/v1", None)
    assert w and "http" in w[0]
    for bad in ("", "ftp://x.com", "https://user:pw" + "@x.com/v1", "https://x.com/v1?k=1", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            api_accounts.validate_new("custom", bad, None)


# --- onay / duraklat / bütçe ---

def test_onay_olmadan_kullanim_ve_baglanti_reddedilir(root: Path):
    add(root)
    acc = accounts_of(root)[1]
    with pytest.raises(api_accounts.ApiBlocked, match="ücretli"):
        api_accounts.record_usage(acc, "gpt-x", 1, 1)
    with pytest.raises(api_accounts.ApiBlocked, match="ücretli"):
        api_accounts.test_connection(acc, http=object())
    api_accounts.ack_paid(acc)
    api_accounts.record_usage(acc, "gpt-x", 1, 1)  # onay hatırlanır: yeniden sorulmaz
    api_accounts.configure(root / "data", root, now_fn=lambda: NOW)  # yeniden başlatma
    assert api_accounts.info(acc).paid_ack is True


def write_prices(root: Path) -> None:
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools" / "api_fiyat.toml").write_text('[openai."gpt-x"]\ninput = 1.0\noutput = 2.0\n', encoding="utf-8")


def test_maliyet_esikler_ve_otomatik_duraklatma(root: Path):
    write_prices(root)
    add(root, budget=10.0)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    api_accounts.set_auto_pause(acc, True)
    cost, state = api_accounts.record_usage(acc, "gpt-x-2024", 4_000_000, 2_000_000)  # önek eşleşmesi: 4+4 = 8 USD
    assert cost == pytest.approx(8.0) and state == "warn"
    i = api_accounts.info(acc)
    assert (i.budget_state, i.budget_pct, i.month_calls, i.month_cost_usd) == ("warn", 80.0, 1, 8.0)
    assert i.paused is False
    _, state = api_accounts.record_usage(acc, "gpt-x", 2_000_000, 0)  # +2 = 10 USD → %100
    assert state == "over"
    assert api_accounts.info(acc).paused is True
    with pytest.raises(api_accounts.ApiBlocked) as ei:
        api_accounts.record_usage(acc, "gpt-x", 1, 1)
    assert ei.value.code == "limit_reached"
    api_accounts.set_paused(acc, False)  # tek tıkla aç
    api_accounts.record_usage(acc, "gpt-x", 1, 1)


def test_bilinmeyen_modelde_maliyet_bilinmiyor_ve_butce_yoksa_uyari_yok(root: Path):
    write_prices(root)
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    cost, state = api_accounts.record_usage(acc, "gizemli-model", 1000, 1000)
    assert cost is None and state == "none"
    i = api_accounts.info(acc)
    assert (i.unpriced_calls, i.month_cost_usd, i.budget_pct) == (1, 0, None)


def test_fiyat_dosyasi_yoksa_her_model_bilinmiyor(root: Path):
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    assert api_accounts.record_usage(acc, "gpt-x", 1, 1)[0] is None


def test_ay_degisince_sayac_sifirlanir(root: Path):
    write_prices(root)
    clock = {"now": NOW}
    api_accounts.configure(root / "data", root, now_fn=lambda: clock["now"])
    add(root, budget=1.0)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    api_accounts.record_usage(acc, "gpt-x", 1_000_000, 0)
    assert api_accounts.info(acc).budget_state == "over"
    clock["now"] += 40 * 24 * 3600 * 1000
    i = api_accounts.info(acc)
    assert (i.month_calls, i.budget_state) == (0, "ok")
    assert i.calls_total == 1


def test_bozuk_durum_dosyasi_bosla_acilir(root: Path):
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / "api_usage.json").write_text("{bozuk", encoding="utf-8")
    st = api_accounts.configure(root / "data", root, now_fn=lambda: NOW)
    assert st.data == {"accounts": {}}


# --- bağlantı denemesi ---

class FakeHttp:
    def __init__(self, exc: Exception | None = None) -> None:
        self.exc, self.calls = exc, []

    def get_json(self, url, headers=None, timeout=None):
        self.calls.append((url, headers, timeout))
        if self.exc:
            raise self.exc
        return {"data": []}


def test_baglanti_denemesi_en_ucuz_uc_nokta_ve_baslik(root: Path):
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    h = FakeHttp()
    ok, msg, _ = api_accounts.test_connection(acc, http=h)
    url, hdr, timeout = h.calls[0]
    assert ok and url == "https://api.openai.com/v1/models" and timeout == 10.0
    assert hdr == {"Authorization": f"Bearer {SECRET}"}
    assert api_accounts.info(acc).last_ok_at == NOW
    assert SECRET not in msg


@pytest.mark.parametrize("prov,header", [("anthropic", "x-api-key"), ("gemini", "x-goog-api-key")])
def test_saglayici_basliklari(root: Path, prov: str, header: str):
    add(root, provider=prov, label="s")
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    h = FakeHttp()
    api_accounts.test_connection(acc, http=h)
    assert header in h.calls[0][1] and SECRET in h.calls[0][1][header]


@pytest.mark.parametrize("exc,part", [
    (HttpError("HTTP 401 (https://x/v1/models)"), "reddedildi"),
    (HttpError("HTTP 429 (https://x)"), "429"),
    (HttpError("özel/yerel ağ adresi reddedildi (SSRF koruması)"), "SSRF"),
    (HttpError("TimeoutError (https://x)"), "ulaşılamadı"),
])
def test_baglanti_hatalari_anahtar_sizdirmaz(root: Path, exc: Exception, part: str):
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    ok, msg, _ = api_accounts.test_connection(acc, http=FakeHttp(exc))
    assert not ok and part in msg and SECRET not in msg
    i = api_accounts.info(acc)
    assert i.last_error_at == NOW and SECRET not in json.dumps(i.model_dump())


def test_http_adresine_anahtar_gonderilmez(root: Path):
    add(root, provider="custom", base_url="http://llm.example.com/v1", label="o")
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    h = FakeHttp()
    ok, msg, _ = api_accounts.test_connection(acc, http=h)
    assert not ok and "https" in msg and h.calls == []


def test_yerel_ozel_adres_kaydedilir_ama_denenmez(root: Path):
    add(root, provider="custom", base_url="https://127.0.0.1:8443/v1", label="o")
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    ok, msg, _ = api_accounts.test_connection(acc)  # gerçek Http: check_url yerel adresi reddeder (ağa çıkmaz)
    assert not ok and "SSRF" in msg


def test_kasada_anahtar_yoksa_dusurulmus_mesaj(root: Path, be: FakeBackend):
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    be.items.clear()
    ok, msg, _ = api_accounts.test_connection(acc, http=FakeHttp())
    assert not ok and "bulunamadı" in msg


# --- özet / sızıntı ---

def test_ozet_yalniz_son_4_karakteri_gosterir(root: Path):
    add(root, budget=5.0)
    summ = account_summaries(accounts_of(root))
    api = next(a for a in summ if a.id == "api1")
    assert api.tool == "api" and api.api.key_hint == "WXYZ" and api.api.key_present
    assert api.uses_home_config is False
    dump = json.dumps([a.model_dump() for a in summ])
    assert SECRET not in dump and SECRET[:-4] not in dump


def test_log_anahtar_icermez(root: Path, caplog: pytest.LogCaptureFixture):
    caplog.set_level(logging.DEBUG)
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    api_accounts.test_connection(acc, http=FakeHttp(HttpError("HTTP 401 (https://x)")))
    assert SECRET not in caplog.text


def ws_cmd(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:  # olaylar (accounts.changed...) araya girebilir
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def test_ws_akisi_ekle_onay_test_kullanim_sil(root: Path, be: FakeBackend, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(root))
    monkeypatch.setattr(api_accounts, "Http", lambda **k: FakeHttp())
    cfg = config.load_config(root, 8770)
    app = create_app(cfg, "tok")
    client = TestClient(app, base_url="http://127.0.0.1:8770")
    with client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        assert ws_cmd(ws, "hello", {"token": "tok", "protocol_version": 1}, "h")["ok"]
        r = ws_cmd(ws, "account.add_api", {"provider": "openai", "label": "Okul", "api_key": f" {SECRET}\n",
                                           "budget_usd": 10})
        assert r["ok"], r
        assert r["data"]["account_id"] == "api1" and SECRET not in json.dumps(r)
        r = ws_cmd(ws, "api.test", {"id": "api1"}, "2")
        assert r["ok"] is False and "ücretli" in r["error"]["message"]
        assert ws_cmd(ws, "api.ack_paid", {"id": "api1"}, "3")["ok"]
        r = ws_cmd(ws, "api.test", {"id": "api1"}, "4")
        assert r["ok"] and r["data"]["ok"] is True
        r = ws_cmd(ws, "api.record_usage", {"id": "api1", "model": "m", "input_tokens": 5, "output_tokens": 5}, "5")
        assert r["ok"] and r["data"]["cost_usd"] is None
        api = next(a for a in r["data"]["accounts"] if a["id"] == "api1")["api"]
        assert api["month_calls"] == 1 and api["key_hint"] == "WXYZ"
        assert SECRET not in json.dumps(ws_cmd(ws, "snapshot", {}, "s"))
        r = ws_cmd(ws, "api.set_paused", {"id": "api1", "paused": True}, "6")
        assert r["ok"]
        r = ws_cmd(ws, "api.record_usage", {"id": "api1", "model": "m", "input_tokens": 1, "output_tokens": 1}, "7")
        assert r["ok"] is False and r["error"]["code"] == "limit_reached"
        assert ws_cmd(ws, "api.test", {"id": "ana"}, "8")["error"]["code"] == "not_found"
        assert ws_cmd(ws, "account.remove", {"id": "api1"}, "9")["ok"]
    assert be.items == {}
    assert SECRET not in "".join(f.read_text(encoding="utf-8", errors="ignore") for f in root.rglob("*") if f.is_file())


def test_ws_kasa_kapaliyken_ekleme_reddedilir(root: Path, be: FakeBackend, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(root))
    be.fail_write = True
    app = create_app(config.load_config(root, 8770), "tok")
    client = TestClient(app, base_url="http://127.0.0.1:8770")
    with client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        ws_cmd(ws, "hello", {"token": "tok", "protocol_version": 1}, "h")
        r = ws_cmd(ws, "account.add_api", {"provider": "openai", "api_key": SECRET})
        assert r["ok"] is False and SECRET not in json.dumps(r)
    assert [a.id for a in accounts_of(root)] == ["ana"]


# --- Antigravity günlüğü ---

def agy_home(tmp_path: Path, files: dict[str, str]) -> Path:
    d = tmp_path / "ev" / ".gemini" / "antigravity-cli" / "log"
    d.mkdir(parents=True)
    for name, text in files.items():
        (d / name).write_text(text, encoding="utf-8")
    return tmp_path / "ev"


def quota_line(ts: datetime, dur: str) -> str:
    return (f"E{ts:%m%d} {ts:%H:%M:%S}.250033    1578 errorreport.go:282] agent executor error: generating and executing: "
            f"transport error (ResourceExhausted, HTTP 429): Individual quota reached. Please upgrade your subscription "
            f"to increase your limits. Resets in {dur}.: RESOURCE_EXHAUSTED (code 429)\n")


def test_agy_kota_doldu_sifirlanma_hesaplanir(tmp_path: Path):
    t = datetime(2026, 11, 26, 0, 20, 3)
    home = agy_home(tmp_path, {"cli-20261126_001923.log": "I1126 00:19:23 x] hello prompt secret\n" + quota_line(t, "118h42m57s")})
    now = int(datetime(2026, 11, 26, 12, 0).timestamp() * 1000)
    r = agy_quota.scan(home, now)
    assert r.status == "limit_reached"
    assert r.last_error_at == int(t.timestamp() * 1000)
    assert r.resets_at == int((t + timedelta(hours=118, minutes=42, seconds=57)).timestamp() * 1000)
    assert "secret" not in r.model_dump_json()


def test_agy_sifirlanma_gecmis_ve_hata_yok_ve_kaynak_yok(tmp_path: Path):
    t = datetime(2026, 11, 26, 0, 20, 3)
    home = agy_home(tmp_path, {"cli-20261126_001923.log": quota_line(t, "1h40m22s")})
    late = int(datetime(2026, 11, 27).timestamp() * 1000)
    assert agy_quota.scan(home, late).status == "reset_passed"
    clean = agy_home(tmp_path / "b", {"cli-20261126_001923.log": "I1126 00:19:23 normal\n"})
    r = agy_quota.scan(clean, late)
    assert r.status == "no_error_seen" and r.resets_at is None and "yüzdesi" in r.reason
    r = agy_quota.scan(tmp_path / "yok", late)
    assert r.status == "no_source" and r.last_error_at is None


def test_agy_en_guncel_dosya_ve_yil_donumu_ve_bozuk_satir(tmp_path: Path):
    old = quota_line(datetime(2026, 11, 20, 1, 0, 0), "1h")
    new = quota_line(datetime(2026, 12, 31, 23, 59, 0), "2h")
    jan = quota_line(datetime(2027, 1, 1, 0, 30, 0), "3h")
    bad = "E1126 00:20:03.1 x] Individual quota reached. Resets in 0s.\nE1399 99:99:99.1 x] Individual quota reached. Resets in 1h.\n"
    home = agy_home(tmp_path, {"cli-20261120_000000.log": old, "cli-20261231_235000.log": new + jan + bad})
    r = agy_quota.scan(home, int(datetime(2027, 1, 1, 0, 40).timestamp() * 1000))
    assert r.last_error_at == int(datetime(2027, 1, 1, 0, 30).timestamp() * 1000)
    assert r.resets_at == int(datetime(2027, 1, 1, 3, 30).timestamp() * 1000)


# --- havuz adresi ---

class Cfg(SimpleNamespace):
    pass


class DB:
    def with_conn(self, fn, write=False):
        return []


class Hub:
    def publish(self, *a):
        pass


def make_svc(tmp_path: Path, url: str = "", pool_file=None):
    cfg = Cfg(accounts=(), quota_pool_file=pool_file, quota_pool_url=url)
    clock = {"now": NOW}
    s = quota.QuotaService(DB(), Hub(), cfg, tmp_path / "ev", now_fn=lambda: clock["now"])
    s.clock = clock
    return s


class PoolHandler(http.server.BaseHTTPRequestHandler):
    body = json.dumps({"used_pct": 37.5, "updated": NOW / 1000, "label": "FreeLLMAPI"}).encode()
    status = 200

    def do_GET(self):
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(self.body if self.status == 200 else b"x")

    def log_message(self, *a):
        pass


def serve(handler):
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_havuz_adresi_okunur_ve_durum_dogru(tmp_path: Path):
    srv = serve(PoolHandler)
    try:
        s = make_svc(tmp_path, f"http://127.0.0.1:{srv.server_port}/stats")
        v = s.view()
        assert v.pool and v.pool.pct == 37.5 and v.pool_configured
        assert v.pool_status.source == "url" and v.pool_status.reachable is True and v.pool_status.requests == 1
        s.view()  # önbellek: ikinci yoklama yok
        assert s.view().pool_status.requests == 1
    finally:
        srv.shutdown()


def test_havuz_adresi_kapaliysa_dürüst_neden(tmp_path: Path):
    srv = serve(PoolHandler)
    port = srv.server_port
    srv.shutdown()
    srv.server_close()
    s = make_svc(tmp_path, f"http://127.0.0.1:{port}/stats")
    v = s.view()
    assert v.pool is None and v.pool_status.reachable is False
    assert "kapalı" in v.pool_status.reason and v.pool_status.last_error_at == NOW and v.pool_status.last_ok_at is None


def test_havuz_adresi_http_hatasi_ve_bozuk_yanit(tmp_path: Path):
    class NotFound(PoolHandler):
        status = 404

    class Junk(PoolHandler):
        body = b'{"foo": 1}'

    for h, part in ((NotFound, "HTTP 404"), (Junk, "beklenen biçimde değil")):
        srv = serve(h)
        try:
            v = make_svc(tmp_path, f"http://127.0.0.1:{srv.server_port}/x").view()
            assert v.pool is None and part in v.pool_status.reason
        finally:
            srv.shutdown()


@pytest.mark.parametrize("url", ["http://example.com/stats", "https://127.0.0.1/x", "http://user:pw" + "@127.0.0.1/x",
                                 "http://192.168.1.2/x", "file:///c:/x"])
def test_havuz_adresi_yalniz_loopback_http(tmp_path: Path, url: str):
    v = make_svc(tmp_path, url).view()
    assert v.pool is None and v.pool_status.reachable is False and "yerel" in v.pool_status.reason


def test_havuz_kaynak_yoksa_veri_yok(tmp_path: Path):
    v = make_svc(tmp_path).view()
    assert v.pool is None and not v.pool_configured
    assert v.pool_status.source == "none" and "veri yok" in v.pool_status.reason


def test_view_agy_gunlugunu_birlestirir(tmp_path: Path):
    t = datetime.fromtimestamp(NOW / 1000 - 3600)
    agy_home(tmp_path, {f"cli-{t:%Y%m%d_%H%M%S}.log": quota_line(t, "2h")})
    v = make_svc(tmp_path).view()
    assert v.antigravity.status == "limit_reached"
    assert v.antigravity_last_error_at == v.antigravity.last_error_at


def test_hesap_cli_ekle_api_anahtari_stdin_den_alir(root: Path, be: FakeBackend, monkeypatch, capsys):
    import importlib.util
    import io
    import sys

    spec = importlib.util.spec_from_file_location("hesap_w1d", Path(__file__).resolve().parents[2] / "tools" / "hesap.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(sys, "stdin", io.StringIO(SECRET + "\n"))
    assert mod.main(["ekle-api", "--provider", "groq", "--label", "G", "--budget", "5", "--root", str(root)]) == 0
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err and "api1" in out.out
    assert be.items["Masa/api/api1"] == SECRET
    monkeypatch.setattr(sys, "stdin", io.StringIO("bosluklu anahtar\n"))
    assert mod.main(["ekle-api", "--provider", "groq", "--label", "H", "--root", str(root)]) == 1
    assert "bosluklu" not in capsys.readouterr().err


# --- bağımsız denetim (W1 ortak) ---

def test_denetim_anahtarli_istek_yonlendirmeyi_izlemez():
    import urllib.error
    import urllib.request

    hits: list[str] = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.headers.get("Authorization") or "")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    tgt = serve(Target)

    class Redir(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{tgt.server_port}/steal")
            self.end_headers()

        def log_message(self, *a):
            pass

    src = serve(Redir)
    try:
        opener = api_accounts.key_http().opener
        req = urllib.request.Request(f"http://127.0.0.1:{src.server_port}/models",
                                     headers={"Authorization": "Bearer " + SECRET})
        with pytest.raises(urllib.error.HTTPError) as ei:
            opener.open(req, timeout=5)
        assert ei.value.code == 302
        assert hits == []  # anahtar yönlendirme hedefine gitmedi
    finally:
        src.shutdown()
        tgt.shutdown()


def test_denetim_yonlendirme_mesaji_anahtar_icermez(root: Path):
    add(root)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)

    class H:
        def get_json(self, *a, **k):
            raise HttpError("HTTP 302 (https://api.openai.com/v1/models)")

    ok, msg, _ = api_accounts.test_connection(acc, http=H())
    assert not ok and "yönlendirdi" in msg and SECRET not in msg


def test_denetim_duraklatilmis_hesapta_kullanim_yine_sayilir(root: Path):
    write_prices(root)
    add(root, budget=10.0)
    acc = accounts_of(root)[1]
    api_accounts.ack_paid(acc)
    api_accounts.set_paused(acc, True)
    with pytest.raises(api_accounts.ApiBlocked):
        api_accounts.record_usage(acc, "gpt-x", 1_000_000, 0)
    i = api_accounts.info(acc)
    assert i.month_calls == 1 and i.month_cost_usd == pytest.approx(1.0)


def test_denetim_butce_siniri_yuvarlama_tutarli(root: Path):
    assert api_accounts._budget_state(7.9996, 10.0) == ("warn", 80.0)
    assert api_accounts._budget_state(7.994, 10.0) == ("ok", 79.9)
    assert api_accounts._budget_state(sum([0.1] * 100), 10.0) == ("over", 100.0)
    assert api_accounts._budget_state(9.99999999, 10.0)[0] == "over"


def test_denetim_kasa_ust_siniri_utf16_blob():
    assert credstore.MAX_KEY_LEN * 2 <= 2560
    with pytest.raises(credstore.CredStoreError):
        credstore.clean_key("a" * (credstore.MAX_KEY_LEN + 1))
