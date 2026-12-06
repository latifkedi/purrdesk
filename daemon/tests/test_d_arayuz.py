"""24.11 paket D: hava konumu seçimi (arama, kalıcı yazım, toplayıcı yenileme), genel tablo yazıcısı, havuz durumu."""

import asyncio
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_collectors import runner
from masa_collectors.http import HttpError
from masa_collectors.panel import load_spec
from masa_daemon import protocol as p
from masa_daemon import weather as w
from masa_daemon.panels import PanelService, panel_settings
from masa_daemon.quota import QuotaService
from masa_daemon.setup import localcfg
from masa_daemon.ws_control import ControlError

from test_f3_toplayici import _cfg, make_panel


def _toml(root: Path) -> dict:
    return tomllib.loads((root / "masa.local.toml").read_text("utf-8"))


# ---------------- Türkçe katlama ve yerel il listesi ----------------

@pytest.mark.parametrize("q,expect", [
    ("izmir", "İzmir"), ("İZMİR", "İzmir"), ("IZMIR", "İzmir"), ("Iğdır", "Iğdır"), ("igdir", "Iğdır"),
    ("şanlıurfa", "Şanlıurfa"), ("SANLIURFA", "Şanlıurfa"), ("  istanbul  ", "İstanbul"), ("ÇANAKKALE", "Çanakkale"),
    ("gumushane", "Gümüşhane"), ("I\u0307zmir", "İzmir"),
])
def test_yerel_il_listesi_turkce_harf_duyarsiz(q, expect):
    assert w.local_matches(q)[0].name == expect


def test_il_listesi_81_il_benzersiz_ve_turkiye_sinirlari_icinde():
    names = [n for n, _, _ in w.TR_ILLER]
    assert len(names) == 81 == len(set(names))
    for _, lat, lon in w.TR_ILLER:
        assert 35.8 < lat < 42.2 and 25.6 < lon < 44.9


def test_bos_ve_anlamsiz_sorgu_bos_liste():
    assert w.local_matches("") == [] and w.local_matches("   ") == [] and w.local_matches("\x00\x07") == []
    assert w.local_matches("qqqq") == []


def test_onek_eslesmesi_icerenden_once():
    names = [x.name for x in w.local_matches("ar")]
    assert names[0] in {"Artvin", "Ardahan"} and "Kars" in names  # Kars "ar" içerir, önekten sonra
    assert names.index("Kars") > names.index("Artvin")


# ---------------- çevrim içi arama ----------------

class FakeHttp:
    def __init__(self, payload=None, exc=None):
        self.payload, self.exc, self.calls = payload, exc, []

    def get_json(self, url):
        self.calls.append(url)
        if self.exc:
            raise self.exc
        return self.payload


def _search(svc, q):
    return asyncio.run(svc.search(p.WeatherSearchParams(query=q)))


def test_cevrim_ici_sonuclar_yerelle_birlesir_turkiye_one():
    payload = {"results": [
        {"name": "Cankayak", "latitude": 55.1, "longitude": 73.9, "country_code": "RU", "country": "Rusya"},
        {"name": "Çankaya", "latitude": 39.92, "longitude": 32.85, "country_code": "TR", "admin1": "Ankara"},
    ]}
    svc = w.WeatherService(None, http=FakeHttp(payload))
    r = _search(svc, "Çankaya")
    assert r.online and [x.name for x in r.places] == ["Çankaya", "Cankayak"]


def test_ag_yokken_yerel_liste_ve_not_doner():
    svc = w.WeatherService(None, http=FakeHttp(exc=HttpError("URLError: ağ yok")))
    r = _search(svc, "izmir")
    assert not r.online and r.places[0].name == "İzmir" and "Çevrim içi arama yapılamadı" in r.note


def test_bulunamayan_sehir_bos_ve_cevrim_ici():
    svc = w.WeatherService(None, http=FakeHttp({"generationtime_ms": 0.1}))  # Open-Meteo sonuç yoksa results yok
    r = _search(svc, "Xqzzzv")
    assert r.online and r.places == []


def test_tek_harf_ve_bos_sorgu_aga_gitmez():
    http = FakeHttp({"results": []})
    svc = w.WeatherService(None, http=http)
    assert _search(svc, "").places == [] and _search(svc, "i").online is False
    assert http.calls == []


def test_bozuk_yanit_kayitlari_atlanir_ve_onbellek_calisir():
    payload = {"results": [
        {"name": "Tamam", "latitude": 10, "longitude": 20},
        {"name": "", "latitude": 1, "longitude": 1},
        {"name": "NaN", "latitude": float("nan"), "longitude": 1},
        {"name": "Sınır", "latitude": 91, "longitude": 1},
        {"name": "Bool", "latitude": True, "longitude": 1},
        "metin", {"name": "x" * 500 + "\x07", "latitude": 1, "longitude": 1, "country_code": "türkiye"},
    ]}
    http = FakeHttp(payload)
    svc = w.WeatherService(None, http=http)
    r = _search(svc, "Tamam")
    assert [x.name for x in r.places][:1] == ["Tamam"] and len(r.places) == 2
    assert len(r.places[1].name) == 60 and r.places[1].country_code is None
    _search(svc, "TAMAM")  # aynı katlanmış sorgu: ikinci ağ çağrısı yok
    assert len(http.calls) == 1


# ---------------- kalıcı yazım ve toplayıcı yenileme ----------------

class FakePanels:
    def __init__(self):
        self.restarts = []

    def restart(self, refresh):
        self.restarts.append(set(refresh))


def _place(**k):
    base = {"name": "Çankaya", "admin1": "Ankara", "country": "Türkiye", "country_code": "TR",
            "latitude": 39.12, "longitude": 27.18}
    return p.WeatherPlace(**{**base, **k})


def test_secim_masa_local_tomla_yazilir_digerleri_korunur_panel_yenilenir(tmp_path):
    cfg = _cfg(tmp_path, '[[accounts]]\nid = "a"\nlabel = "Ana"\ntool = "claude"\n\n[panels.hava]\nlocation = "Eski"\n'
                         'latitude = 1.0\nlongitude = 2.0\nnot_dokunma = 7\n\n[panels.piyasa]\nwatchlist = ["USD/TRY"]\n')
    panels = FakePanels()
    svc = w.WeatherService(cfg, panels)
    got = asyncio.run(svc.set(_place(name="  Şanlı\u200burfa  ")))
    data = _toml(tmp_path)
    assert data["panels"]["hava"] == {"location": "Şanlıurfa", "latitude": 39.12, "longitude": 27.18, "not_dokunma": 7}
    assert data["panels"]["piyasa"] == {"watchlist": ["USD/TRY"]} and data["accounts"][0]["id"] == "a"
    assert got.name == "Şanlıurfa" and panels.restarts == [{"hava"}]
    assert panel_settings(cfg)["hava"]["location"] == "Şanlıurfa"


def test_dosya_yokken_olusturulur_ve_ikinci_secim_ustune_yazar(tmp_path):
    cfg = _cfg(tmp_path)
    svc = w.WeatherService(cfg, None)
    asyncio.run(svc.set(_place()))
    asyncio.run(svc.set(_place(name="İzmir", latitude=38.41, longitude=27.14)))
    text = (tmp_path / "masa.local.toml").read_text("utf-8")
    assert text.count("[panels.hava]") == 1 and text.count("location") == 1
    assert _toml(tmp_path)["panels"]["hava"]["location"] == "İzmir"


@pytest.mark.parametrize("local", [
    'panels = { hava = { location = "x" } }\n',  # satır içi tablo: güvenle eklenemez
    '[panels]\nhava = "metin"\n',  # yol üstünde tablo olmayan değer
    'panels.hava.location = "x"\n',  # noktalı anahtarla tanımlı tablo: başlık eklemek çakışır
])
def test_beklenmeyen_bicimde_dosya_ezilmez(tmp_path, local):
    cfg = _cfg(tmp_path, local)
    with pytest.raises(ControlError) as e:
        asyncio.run(w.WeatherService(cfg, FakePanels()).set(_place()))
    assert e.value.code == "bad_request"
    assert (tmp_path / "masa.local.toml").read_text("utf-8") == local


def test_bos_ad_reddedilir_ve_yazmaz(tmp_path):
    cfg = _cfg(tmp_path)
    with pytest.raises(ControlError):
        asyncio.run(w.WeatherService(cfg, None).set(_place(name="\u200b\x07")))
    assert not (tmp_path / "masa.local.toml").exists()


def test_eszamanli_secimler_kayipsiz_ve_gecerli_toml(tmp_path):
    cfg = _cfg(tmp_path, '[[accounts]]\nid = "a"\nlabel = "Ana"\ntool = "claude"\n')

    def one(i):
        localcfg.write_table(tmp_path, "panels.hava", {"location": f"Şehir {i}", "latitude": float(i), "longitude": 1.0})

    ths = [threading.Thread(target=one, args=(i,)) for i in range(12)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    data = _toml(tmp_path)
    assert data["accounts"][0]["id"] == "a" and data["panels"]["hava"]["location"].startswith("Şehir ")
    assert not list(tmp_path.glob("masa.local.*.tmp"))
    assert cfg is not None


def test_dizi_tablosu_sonrasi_anahtar_yanlis_tabloya_sayilmaz(tmp_path):
    (tmp_path / "masa.local.toml").write_text(
        '[paths]\nvault_root = "C:/v"\n\n[[accounts]]\nid = "a"\nvault_root = "hesaba-ait"\n', "utf-8")
    localcfg.write_table(tmp_path, "paths", {"vault_root": "D:/yeni"}, prepend=True)
    data = _toml(tmp_path)
    assert data["paths"]["vault_root"] == "D:/yeni" and data["accounts"][0]["vault_root"] == "hesaba-ait"


def test_deger_kacisi_ve_denetim_karakteri(tmp_path):
    localcfg.write_table(tmp_path, "panels.hava", {"location": 'Tırnak " ve \\ ters'})
    assert _toml(tmp_path)["panels"]["hava"]["location"] == 'Tırnak " ve \\ ters'
    with pytest.raises(localcfg.LocalConfigError):
        localcfg.write_table(tmp_path, "panels.hava", {"location": "a\nb"})
    with pytest.raises(localcfg.LocalConfigError):
        localcfg.write_table(tmp_path, "panels.hava", {"latitude": float("inf")})


# ---------------- toplayıcı: yenileme ----------------

def test_yenileme_istenen_panel_taze_veri_olsa_da_hemen_kosar(tmp_path):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir()
    spec = load_spec(make_panel(panels, "hava", "", interval_s=600), panels)
    runner.atomic_write(out / "hava.json", {"panel": "hava", "generated_at": runner.now_ms(), "data": {}})
    assert runner.Scheduler(panels, out, {}, lambda: True)._first_delay(spec) > 500
    assert runner.Scheduler(panels, out, {}, lambda: True, refresh=frozenset({"hava"}))._first_delay(spec) == 0


def test_servis_yeniden_baslatma_sureci_oldurur_sayaci_sifirlar_ve_yenilemeyi_iletir(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=False)
    killed = []
    monkeypatch.setattr("masa_daemon.panels.kill_tree", lambda proc: killed.append(proc))
    proc = SimpleNamespace(poll=lambda: None)
    svc.proc, svc.restarts, svc._next_spawn = proc, 4, 1e12
    svc.restart({"hava", "../kötü"})
    assert killed == [proc] and svc.proc is None and svc.restarts == 0 and svc._next_spawn == 0.0
    assert svc._refresh == {"hava"}


def test_spawn_isi_yenileme_listesini_tasir_ve_bir_kez_kullanir(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=True)
    jobs = []

    class P:
        pid = 1

        def __init__(self, *a, **k):
            self.stdin = SimpleNamespace(write=lambda b: jobs.append(b), close=lambda: None)

    monkeypatch.setattr("masa_daemon.panels.subprocess.Popen", P)
    svc._refresh = {"hava"}
    svc._spawn()
    svc._spawn()
    import json
    assert json.loads(jobs[0])["refresh"] == ["hava"] and json.loads(jobs[1])["refresh"] == []


# ---------------- havuz durumu ----------------

def test_havuz_yapilandirma_bayragi(tmp_path):
    db = SimpleNamespace(with_conn=lambda fn, write=False: [])
    hub = SimpleNamespace(publish=lambda *a: None)
    off = QuotaService(db, hub, SimpleNamespace(accounts=(), quota_pool_file=None)).view()
    assert off.pool is None and off.pool_configured is False
    on = QuotaService(db, hub, SimpleNamespace(accounts=(), quota_pool_file=tmp_path / "yok.json")).view()
    assert on.pool is None and on.pool_configured is True


# ---------------- küçük işler (pano DÜŞÜK bulguları) ----------------

def test_surucu_koku_vault_olamaz(tmp_path):
    root = Path(tmp_path.anchor)
    with pytest.raises(localcfg.LocalConfigError) as e:
        localcfg.write_paths(tmp_path, str(root))
    assert "sürücü kökü" in str(e.value)
    assert not (tmp_path / "masa.local.toml").exists()


def test_crlf_dosya_crlf_kalir(tmp_path):
    (tmp_path / "masa.local.toml").write_bytes(b'[[accounts]]\r\nid = "a"\r\n')
    localcfg.write_table(tmp_path, "panels.hava", {"location": "Van"})
    raw = (tmp_path / "masa.local.toml").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert _toml(tmp_path)["panels"]["hava"]["location"] == "Van"


# ---------------- denetim 1 düzeltmeleri ----------------

def test_beklenmeyen_istisnada_da_yerel_liste_ve_not():
    svc = w.WeatherService(None, http=FakeHttp(exc=RuntimeError("beklenmeyen")))
    r = _search(svc, "izmir")
    assert not r.online and r.places[0].name == "İzmir" and r.note


@pytest.mark.parametrize("sub", ["ozel", "Ozel.", ".depolar", "OZEL"])
def test_havuz_dosyasi_kapali_klasorde_okunmaz(tmp_path, sub):
    d = tmp_path / sub
    d.mkdir(exist_ok=True)
    f = d / "havuz.json"
    f.write_text('{"used_pct": 40, "updated": 1795549724}', "utf-8")
    db = SimpleNamespace(with_conn=lambda fn, write=False: [])
    svc = QuotaService(db, SimpleNamespace(publish=lambda *a: None), SimpleNamespace(accounts=(), quota_pool_file=f))
    assert svc.pool() is None and svc.view().pool_configured is True


def test_havuz_dosyasi_normal_klasorde_okunur_zaman_yoksa_none(tmp_path):
    f = tmp_path / "havuz.json"
    f.write_text('{"used_pct": 40}', "utf-8")
    db = SimpleNamespace(with_conn=lambda fn, write=False: [])
    pool = QuotaService(db, SimpleNamespace(publish=lambda *a: None), SimpleNamespace(accounts=(), quota_pool_file=f)).pool()
    assert pool is not None and pool.pct == 40 and pool.measured_at is None
