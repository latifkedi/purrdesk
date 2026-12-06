"""Paket B: piyasa, haber, hava panelleri. Sabit örnek yanıtlar; gerçek ağa çıkılmaz."""

import datetime
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_collectors.http import HttpError
from masa_collectors.panel import check, discover, load_spec

REPO = Path(__file__).resolve().parents[2]
NOW = datetime.datetime(2026, 11, 24, 12, 0, tzinfo=datetime.UTC)


def load(name):
    spec = importlib.util.spec_from_file_location(f"b_{name}", REPO / "panels" / name / "collect.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, load_spec(REPO / "panels" / name)


class FakeHttp:
    """URL öneki → bayt / JSON nesnesi / istisna. Eşleşmeyen adres HttpError (ağ yok)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _find(self, url):
        self.calls.append(url)
        for prefix, val in self.routes.items():
            if url.startswith(prefix):
                if isinstance(val, Exception):
                    raise val
                return val
        raise HttpError("ağ yok")

    def get(self, url, headers=None, timeout=None):
        val = self._find(url)
        return val if isinstance(val, bytes) else json.dumps(val).encode()

    def get_json(self, url, headers=None, timeout=None):
        val = self._find(url)
        return json.loads(val) if isinstance(val, bytes) else val


def ctx(routes=None, settings=None, previous=None):
    return SimpleNamespace(http=FakeHttp(routes or {}), settings=settings or {}, previous=previous, now=lambda: NOW)


def validate(spec, data):
    assert check(spec.schema, json.loads(json.dumps(data))) is None


def test_uc_panel_kesfedilir_ve_gecerli():
    specs, errors = discover(REPO / "panels")
    assert errors == {}
    assert {"piyasa", "haber", "hava"} <= {s.name for s in specs}
    for s in specs:
        assert s.privacy == "E0"


# ---------------- hava ----------------

def meteo(**over):
    base = {"timezone": "Europe/Istanbul",
            "current": {"temperature_2m": 8.4, "weather_code": 3, "wind_speed_10m": 12.0},
            "daily": {"time": ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"],
                      "weather_code": [3, 61, 0, 95], "temperature_2m_max": [10.1, 9, 12, 7],
                      "temperature_2m_min": [4, 3.5, 5, 1], "precipitation_probability_max": [10, 80, None, 55]}}
    base.update(over)
    return base


def test_hava_bugun_arti_3_gun():
    mod, spec = load("hava")
    c = ctx({"https://api.open-meteo.com/": meteo()}, {"location": "  Deneme   Şehri ", "latitude": 41.0, "longitude": 29.0})
    data = mod.collect(c)
    validate(spec, data)
    assert len(data["days"]) == 4 and data["location"] == "Deneme Şehri"
    assert data["days"][2]["precip"] is None and data["days"][1]["precip"] == 80
    assert "latitude=41.0000" in c.http.calls[0] and "timezone=auto" in c.http.calls[0]


def test_hava_varsayilan_konum_notr():
    mod, spec = load("hava")
    data = mod.collect(ctx({"https://api.open-meteo.com/": meteo()}))
    validate(spec, data)
    assert data["location"] == "Ankara"


@pytest.mark.parametrize("bad", [
    {"latitude": 91}, {"latitude": "41"}, {"longitude": float("nan")}, {"longitude": True}, {"latitude": -90.5},
    {"location": ""}, {"location": 5},
])
def test_hava_gecersiz_ayar_hata(bad):
    mod, _ = load("hava")
    with pytest.raises(ValueError, match="ayar geçersiz"):
        mod.collect(ctx({"https://api.open-meteo.com/": meteo()}, bad))


@pytest.mark.parametrize("raw", [
    [], {}, {"current": {}, "daily": {}}, meteo(current={"temperature_2m": "sıcak", "weather_code": 3}),
    meteo(current={"temperature_2m": 5, "weather_code": 500}),
    meteo(daily={"time": ["2026-11-24"], "weather_code": [1, 2]}),
    meteo(daily={"time": ["bozuk"], "weather_code": [1], "temperature_2m_max": [1], "temperature_2m_min": [0],
                 "precipitation_probability_max": [1]}),
])
def test_hava_sema_degisince_istisna_uydurma_yok(raw):
    mod, _ = load("hava")
    with pytest.raises(ValueError, match="şeması değişti"):
        mod.collect(ctx({"https://api.open-meteo.com/": raw}))


def test_hava_ag_yok_istisna():
    mod, _ = load("hava")
    with pytest.raises(HttpError):
        mod.collect(ctx({}))


def test_hava_bozuk_gun_atlanir_digerleri_kalir():
    mod, spec = load("hava")
    raw = meteo()
    raw["daily"]["temperature_2m_max"][1] = None
    data = mod.collect(ctx({"https://api.open-meteo.com/": raw}))
    validate(spec, data)
    assert [d["date"] for d in data["days"]] == ["2026-11-24", "2026-11-26", "2026-11-27"]


# ---------------- haber ----------------

RSS = b"""<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>
<item><title>  Birinci   &lt;b&gt;haber&lt;/b&gt; &amp; fazlasi </title><link>https://a.example/1</link>
<pubDate>Tue, 24 Nov 2026 10:00:00 +0300</pubDate></item>
<item><title>Tehlikeli</title><link>javascript:alert(1)</link><pubDate>Tue, 24 Nov 2026 09:00:00 GMT</pubDate></item>
<item><title>Dosya</title><link>file:///c:/x</link></item>
<item><title></title><link>https://a.example/bos</link></item>
<item><title>Gelecek</title><link>https://a.example/gelecek</link><pubDate>Wed, 30 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Saatsiz</title><link>https://a.example/saatsiz</link></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom basligi</title><link rel="alternate" href="https://b.example/x"/><updated>2026-11-24T11:30:00Z</updated></entry>
<entry><title>birinci haber &amp; fazlasi</title><link href="https://b.example/kopya"/><updated>2026-11-24T08:00:00</updated></entry>
</feed>"""


def feeds(*pairs):
    return {"feeds": [{"name": n, "url": u} for n, u in pairs]}


def test_haber_rss_atom_temizlik_ve_siralama():
    mod, spec = load("haber")
    c = ctx({"https://a.example/": RSS, "https://b.example/": ATOM},
            feeds(("A", "https://a.example/rss"), ("B", "https://b.example/atom")))
    data = mod.collect(c)
    validate(spec, data)
    titles = [i["title"] for i in data["items"]]
    assert titles[0] == "Atom basligi"  # 11:30Z en yeni
    assert not any("<" in t or "  " in t or "&amp;" in t for t in titles)  # etiket, fazla boşluk gitti; varlık çözüldü
    assert [t.casefold() for t in titles].count("birinci haber & fazlasi") == 1  # aynı başlık tekrarı elendi (yeni olan kalır)
    assert not any(i["url"].startswith(("javascript:", "file:")) for i in data["items"])
    assert "Tehlikeli" not in titles and "Dosya" not in titles
    by = {i["title"]: i for i in data["items"]}
    assert by["Gelecek"]["published_at"] == "" and by["Saatsiz"]["published_at"] == ""  # uydurma saat yok
    assert titles[-2:] == ["Gelecek", "Saatsiz"] or titles[-2:] == ["Saatsiz", "Gelecek"]  # zamansızlar sonda
    assert by["birinci haber & fazlasi"]["published_at"] == "2026-11-24T08:00:00+00:00"  # saatsiz Atom UTC varsayılır


def test_haber_cok_uzun_baslik_kisaltilir():
    mod, spec = load("haber")
    long = ("<rss><channel><item><title>" + "ş" * 5000 + "</title><link>https://a.example/u</link></item></channel></rss>").encode()
    data = mod.collect(ctx({"https://a.example/": long}, feeds(("A", "https://a.example/rss"))))
    validate(spec, data)
    assert len(data["items"][0]["title"]) == 200 and data["items"][0]["title"].endswith("…")


def test_haber_bos_liste_hata_degil():
    mod, spec = load("haber")
    empty = b"<rss><channel></channel></rss>"
    data = mod.collect(ctx({"https://a.example/": empty}, feeds(("A", "https://a.example/rss"))))
    validate(spec, data)
    assert data["items"] == [] and data["sources"][0]["ok"] is True


@pytest.mark.parametrize("raw", [
    b"<rss><channel><item>", b"bu xml degil", b"", b"<html><body>x</body></html>",
    b'<!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss><channel><item><title>&b;</title></item></channel></rss>',
])
def test_haber_bozuk_kaynak_digerleri_surer(raw):
    mod, spec = load("haber")
    c = ctx({"https://a.example/": raw, "https://b.example/": ATOM},
            feeds(("A", "https://a.example/rss"), ("B", "https://b.example/atom")))
    data = mod.collect(c)
    validate(spec, data)
    assert [s["ok"] for s in data["sources"]] == [False, True]
    assert data["sources"][0]["error"]
    assert all(i["source"] == "B" for i in data["items"])


def test_haber_kaynak_dusunce_son_gecerli_bayat_isaretli():
    mod, spec = load("haber")
    first = mod.collect(ctx({"https://a.example/": RSS.replace(b"Dosya", b"Dosya2"), "https://b.example/": ATOM.replace(b"birinci haber &amp; fazlasi", b"B ikinci")},
                            feeds(("A", "https://a.example/rss"), ("B", "https://b.example/atom"))))
    assert any(i["source"] == "A" for i in first["items"] if i["published_at"])
    again = mod.collect(ctx({"https://b.example/": ATOM.replace(b"birinci haber &amp; fazlasi", b"B ikinci")}, feeds(("A", "https://a.example/rss"), ("B", "https://b.example/atom")),
                            previous=first))
    validate(spec, again)
    stale = [i for i in again["items"] if i["stale"]]
    assert stale and all(i["source"] == "A" for i in stale)
    assert all(not i["stale"] for i in again["items"] if i["source"] == "B")


def test_haber_hepsi_dusunce_istisna_son_veri_dosyada_kalir():
    mod, _ = load("haber")
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        mod.collect(ctx({}, feeds(("A", "https://a.example/rss")), previous={"items": []}))


def test_haber_gecersiz_ayar():
    mod, spec = load("haber")
    with pytest.raises(ValueError, match="ayar geçersiz"):
        mod.collect(ctx({}, {"feeds": [{"name": "x", "url": "ftp://a/b"}, {"name": 5, "url": "https://a"}, "s"]}))
    with pytest.raises(ValueError, match="ayar geçersiz"):
        mod.collect(ctx({}, {"feeds": "https://a.example"}))
    data = mod.collect(ctx({"https://a.example/": RSS}, {**feeds(("A", "https://a.example/rss")), "max_items": -3, "per_feed": "x"}))
    validate(spec, data)
    assert len(data["items"]) <= 20


def test_haber_max_items_sinirlar():
    mod, _ = load("haber")
    many = ("<rss><channel>" + "".join(
        f"<item><title>Baslik {i}</title><link>https://a.example/{i}</link></item>" for i in range(100)) + "</channel></rss>").encode()
    data = mod.collect(ctx({"https://a.example/": many}, {**feeds(("A", "https://a.example/rss")), "max_items": 5, "per_feed": 30}))
    assert len(data["items"]) == 5


def test_haber_varsayilan_kaynaklar_http_ve_turkce_teknoloji():
    _, spec = load("haber")
    fs = spec.settings["feeds"]
    assert len(fs) >= 3 and all(f["url"].startswith(("https://", "ahbar:")) for f in fs)  # ahbar: yayın adresi yerel ayardan çözülür (W1-C)


# ---------------- piyasa ----------------

DAY = 86400
T0 = 1_700_006_400 // DAY * DAY  # bir gün sınırı (UTC)


def chart(closes, price=None, today=True, off=0):
    n = len(closes)
    ts = [T0 + i * DAY + 3600 for i in range(n)]
    rt = ts[-1] if today else ts[-1] + 2 * DAY
    meta = {"regularMarketPrice": closes[-1] if price is None else price, "regularMarketTime": rt, "gmtoffset": off}
    return {"chart": {"result": [{"meta": meta, "timestamp": ts, "indicators": {"quote": [{"close": closes}]}}]}}


YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"


def test_piyasa_varsayilan_liste_ve_cizgi():
    mod, spec = load("piyasa")
    series = [30 + i * 0.1 for i in range(31)]
    routes = {YAHOO + "USDTRY%3DX": chart(series), YAHOO + "EURTRY%3DX": chart([x * 1.1 for x in series]),
              YAHOO + "GC%3DF": chart([2000 + i for i in range(31)]), YAHOO + "XU100.IS": chart([9000.0, 9090.0]),
              YAHOO + "BTC-USD": chart([60000.0, 59400.0])}
    data = mod.collect(ctx(routes))
    validate(spec, data)
    keys = [i["key"] for i in data["items"]]
    assert keys == ["USD/TRY", "EUR/TRY", "GRAM-ALTIN", "BIST100", "BTC/USD"]
    by = {i["key"]: i for i in data["items"]}
    assert len(by["USD/TRY"]["spark"]) == 30 and not any(i["stale"] for i in data["items"])
    assert by["BIST100"]["change_pct"] == 1.0 and by["BTC/USD"]["change_pct"] == -1.0
    assert by["GRAM-ALTIN"]["value"] == pytest.approx(2030 * 33.0 / 31.1035, rel=1e-3)
    assert data["notes"] == []


def test_piyasa_bugunku_bar_yoksa_degisim_son_kapanisa_gore():
    mod, _ = load("piyasa")
    r = mod.parse_chart(chart([100.0, 110.0], price=121.0, today=False))
    assert r[0] == 121.0 and r[1] == 10.0
    r = mod.parse_chart(chart([100.0]))  # tek bar, bugünün barı: karşılaştırma yok → uydurma yok
    assert r[1] is None


def test_piyasa_kaynak_dusunce_onceki_stale_yoksa_listede_yok():
    mod, spec = load("piyasa")
    ok = {YAHOO + "USDTRY%3DX": chart([30.0, 31.0]), YAHOO + "BTC-USD": chart([1.0, 2.0])}
    first = mod.collect(ctx(ok, {"watchlist": ["USD/TRY", "BTC/USD"]}))
    second = mod.collect(ctx({YAHOO + "USDTRY%3DX": chart([30.0, 32.0])}, {"watchlist": ["USD/TRY", "BTC/USD"]}, previous=first))
    validate(spec, second)
    by = {i["key"]: i for i in second["items"]}
    assert by["BTC/USD"]["stale"] is True and by["BTC/USD"]["value"] == 2.0 and by["USD/TRY"]["stale"] is False
    assert second["notes"] and second["notes"][0].startswith("BTC/USD")
    third = mod.collect(ctx({YAHOO + "USDTRY%3DX": chart([30.0, 32.0])}, {"watchlist": ["USD/TRY", "BTC/USD"]}))
    assert [i["key"] for i in third["items"]] == ["USD/TRY"]  # önceki yok → uydurma değer yok


def test_piyasa_hepsi_dusunce_istisna():
    mod, _ = load("piyasa")
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        mod.collect(ctx({}, {"watchlist": ["BIST100"]}))


def test_piyasa_yahoo_dusunce_truncgil_ve_tcmb_yedegi():
    mod, spec = load("piyasa")
    tg = {"USD": {"Satış": "34,1234", "Değişim": "%0,85"}, "gram-altin": {"Satış": "3.050,50", "Değişim": "%-0,20"}}
    data = mod.collect(ctx({"https://finans.truncgil.com/": tg}, {"watchlist": ["USD/TRY", "GRAM-ALTIN"]}))
    validate(spec, data)
    by = {i["key"]: i for i in data["items"]}
    assert by["USD/TRY"]["value"] == 34.1234 and by["USD/TRY"]["change_pct"] == 0.85 and by["USD/TRY"]["spark"] == []
    assert by["GRAM-ALTIN"]["value"] == 3050.5 and by["GRAM-ALTIN"]["change_pct"] == -0.2
    xml = b'<Tarih_Date><Currency CurrencyCode="EUR"><ForexSelling>36,5000</ForexSelling></Currency></Tarih_Date>'
    data = mod.collect(ctx({"https://www.tcmb.gov.tr/": xml}, {"watchlist": ["EUR/TRY"]}))
    assert data["items"][0]["value"] == 36.5 and data["items"][0]["change_pct"] is None


@pytest.mark.parametrize("raw", [
    {}, {"chart": {"result": []}}, {"chart": {"result": None}}, [],
    chart([1.0, 2.0]) | {"chart": {"result": [{"meta": {}, "timestamp": [1, 2], "indicators": {"quote": [{"close": [1]}]}}]}},
    chart([None, None]), chart([0.0, -1.0]), chart([float("nan")]),
])
def test_piyasa_bozuk_yahoo_yaniti_deger_uydurmaz(raw):
    mod, _ = load("piyasa")
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        mod.collect(ctx({YAHOO: raw}, {"watchlist": ["BIST100"]}))


def test_piyasa_ayar_gecersiz_degerler_varsayilana_doner():
    mod, _ = load("piyasa")
    assert mod.read_watchlist({}) == mod.DEFAULT_WATCHLIST
    assert mod.read_watchlist({"watchlist": "USD/TRY"}) == mod.DEFAULT_WATCHLIST
    assert mod.read_watchlist({"watchlist": [5, None, "bilinmeyen", "../x"]}) == mod.DEFAULT_WATCHLIST
    assert mod.read_watchlist({"watchlist": ["usd/try", "USD/TRY", " btc/usd "]}) == ["USD/TRY", "BTC/USD"]


def test_piyasa_tr_sayi_bicimleri():
    mod, _ = load("piyasa")
    assert mod._tr_num("1.234,56") == 1234.56 and mod._tr_num("34,5") == 34.5 and mod._tr_num("34.5") == 34.5
    assert mod._tr_num("abc") is None and mod._tr_num("0") is None and mod._tr_num("nan") is None


# ---------------- denetim 1 düzeltmeleri ----------------

@pytest.mark.parametrize("change", ["%nan", "%inf", "%-inf", "%1e999", "abc", "%999999"])
def test_piyasa_kotu_degisim_paneli_dusurmaz(change):
    mod, spec = load("piyasa")
    tg = {"USD": {"Satış": "34,5", "Değişim": change}, "EUR": {"Satış": "36,5", "Değişim": "%0,5"}}
    data = mod.collect(ctx({"https://finans.truncgil.com/": tg}, {"watchlist": ["USD/TRY", "EUR/TRY"]}))
    validate(spec, data)
    json.dumps(data, allow_nan=False)  # runner ile aynı katılık
    by = {i["key"]: i for i in data["items"]}
    assert by["USD/TRY"]["change_pct"] is None and by["USD/TRY"]["value"] == 34.5
    assert by["EUR/TRY"]["change_pct"] == 0.5


def test_piyasa_denormal_taban_inf_degisim_none():
    mod, spec = load("piyasa")
    data = mod.collect(ctx({YAHOO + "BTC-USD": chart([100.0, 5e-324], price=100.0, today=False)}, {"watchlist": ["BTC/USD"]}))
    validate(spec, data)
    json.dumps(data, allow_nan=False)
    assert data["items"][0]["change_pct"] is None


def test_piyasa_sonsuz_deger_kalemi_dusurur_panel_surer():
    mod, spec = load("piyasa")
    tg = {"USD": {"Satış": "inf", "Değişim": "0"}, "EUR": {"Satış": "36,5", "Değişim": "0"}}
    data = mod.collect(ctx({"https://finans.truncgil.com/": tg}, {"watchlist": ["USD/TRY", "EUR/TRY"]}))
    json.dumps(data, allow_nan=False)
    assert [i["key"] for i in data["items"]] == ["EUR/TRY"]


def test_haber_kullanici_sifreli_url_reddedilir():
    mod, _ = load("haber")
    assert mod.safe_url("https://user:pw" + "@a.example/x") == ""
    assert mod.safe_url("https://user" + "@a.example/x") == ""
    assert mod.safe_url("https://a.example/x?q=a@b") == "https://a.example/x?q=a@b"


@pytest.mark.parametrize("raw", ["0001-01-01T00:00:00Z", "0001-01-01T00:00:00+03:00", "1850-05-01T00:00:00Z"])
def test_haber_1900_oncesi_yil_saat_bos(raw):
    mod, _ = load("haber")
    assert mod.parse_time(raw, NOW) == ""
