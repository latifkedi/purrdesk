"""W1-C: haber kategori sekmeleri ve piyasa grupları (BIST, S&P 500, Kripto, Döviz/Emtia). Gerçek ağa çıkılmaz."""

import json

from test_f3_paketb_paneller import NOW, ctx, load, validate  # noqa: F401  (ortak sahte ağ)

RSS_A = b"""<rss><channel>
<item><title>Ekonomi <script>alert(1)</script> baslik</title><link>https://a.example/1</link><pubDate>Tue, 24 Nov 2026 08:00:00 GMT</pubDate></item>
<item><title>Ortak baslik</title><link>https://a.example/2</link><pubDate>Tue, 24 Nov 2026 07:00:00 GMT</pubDate></item>
</channel></rss>"""
RSS_B = b"""<rss><channel>
<item><title>Ortak baslik</title><link>https://b.example/9</link><pubDate>Tue, 24 Nov 2026 06:00:00 GMT</pubDate></item>
<item><title>Tarim haberi</title><link>https://b.example/10</link><pubDate>Tue, 24 Nov 2026 09:00:00 GMT</pubDate></item>
</channel></rss>"""


def cat_settings(**extra):
    return {
        "categories": [{"id": "ekonomi", "label": "Ekonomi"}, {"id": "tarim", "label": "Tarım"}],
        "feeds": [
            {"name": "A", "url": "https://a.example/rss", "cat": "ekonomi"},
            {"name": "A", "url": "https://a.example/rss", "cat": "tarim"},
            {"name": "B", "url": "https://b.example/rss", "cat": "tarim"},
        ],
        **extra,
    }


def test_haber_kategori_sekmeleri_ve_sema():
    mod, spec = load("haber")
    data = mod.collect(ctx({"https://a.example/": RSS_A, "https://b.example/": RSS_B}, cat_settings()))
    validate(spec, data)
    assert [c["id"] for c in data["categories"]] == ["ekonomi", "tarim"]
    by_cat = {c: [i["title"] for i in data["items"] if i["cat"] == c] for c in ("ekonomi", "tarim")}
    assert len(by_cat["ekonomi"]) == 2 and len(by_cat["tarim"]) == 3  # "Ortak baslik" kategori içinde tekilleşir, kategoriler arası değil
    assert not any("<script" in i["title"] for i in data["items"])  # HTML düz metin olur, etiket kalmaz


def test_haber_desteklenmeyen_kaynak_turu_digerlerini_etkilemez():
    mod, spec = load("haber")
    s = cat_settings()
    s["feeds"].append({"name": "X", "url": "https://x.example/u", "cat": "tarim", "type": "twitter"})
    data = mod.collect(ctx({"https://a.example/": RSS_A, "https://b.example/": RSS_B}, s))
    validate(spec, data)
    bad = [x for x in data["sources"] if not x["ok"]]
    assert len(bad) == 1 and bad[0]["name"] == "X" and "desteklenmiyor" in bad[0]["error"]
    assert len(data["items"]) == 5


def test_haber_kaynak_dusunce_yalniz_o_sekme_bayat_kalir():
    mod, _ = load("haber")
    first = mod.collect(ctx({"https://a.example/": RSS_A, "https://b.example/": RSS_B}, cat_settings()))
    again = mod.collect(ctx({"https://a.example/": RSS_A}, cat_settings(), previous=first))  # B düştü
    stale = {(i["cat"], i["source"]) for i in again["items"] if i["stale"]}
    assert stale == {("tarim", "B")}


def test_haber_tanimsiz_kategori_kendi_sekmesini_alir():
    mod, _ = load("haber")
    s = {"feeds": [{"name": "A", "url": "https://a.example/rss", "cat": "spor"}]}
    data = mod.collect(ctx({"https://a.example/": RSS_A}, s))
    assert [c["id"] for c in data["categories"]] == ["spor"]


def test_haber_kategorisiz_eski_ayar_calisir():
    mod, spec = load("haber")
    s = {"feeds": [{"name": "A", "url": "https://a.example/rss"}]}
    data = mod.collect(ctx({"https://a.example/": RSS_A}, s))
    validate(spec, data)
    assert {i["cat"] for i in data["items"]} == {"genel"} and data["categories"][0]["id"] == "genel"


def test_haber_varsayilan_ayar_bes_sekme_ve_ahbar():
    _, spec = load("haber")
    ids = [c["id"] for c in spec.settings["categories"]]
    assert ids == ["yurtici", "yurtdisi", "ekonomi", "tarim", "bilim"]
    assert any(f["url"].startswith("ahbar:") and f["cat"] == "bilim" for f in spec.settings["feeds"])
    assert not any("github.io" in f["url"] for f in spec.settings["feeds"])  # kişisel yayın adresi depoda yok
    assert {f["cat"] for f in spec.settings["feeds"]} <= set(ids)


# ---------------- piyasa grupları ----------------

TS = [1_790_000_000 + i * 86400 for i in range(5)]


def spark_entry(sym, closes, pct=None):
    e = {"symbol": sym, "timestamp": TS[: len(closes)], "close": closes}
    if pct is not None:
        e["fulldayChangePercent"] = pct
    return e


def groups_settings(**extra):
    return {"watchlist": ["BIST100"], "groups": [
        {"id": "bist", "label": "BIST", "note": "15 dk gecikmeli", "symbols": ["XU100.IS", "THYAO.IS", "YOKYOK.IS"]},
        {"id": "abd", "label": "S&P 500", "symbols": ["^GSPC", "AAPL"]},
    ], "names": {"THYAO": "Türk Hava Yolları"}, **extra}


SPARK = {
    "XU100.IS": spark_entry("XU100.IS", [100.0, 101.0, 103.0], 1.98),
    "THYAO.IS": spark_entry("THYAO.IS", [300.0, 306.0, None, 309.0]),
    "^GSPC": spark_entry("^GSPC", [7000.0, 7100.0]),
    "AAPL": spark_entry("AAPL", [350.0, 355.0], 0.29),
}
YAHOO_CHART = {"chart": {"result": [{"meta": {"regularMarketPrice": 100.0, "gmtoffset": 0},
                                     "timestamp": TS[:2], "indicators": {"quote": [{"close": [99.0, 100.0]}]}}]}}


def piyasa_ctx(spark=SPARK, settings=None, previous=None):
    return ctx({"https://query1.finance.yahoo.com/v8/finance/spark": spark,
                "https://query1.finance.yahoo.com/v8/finance/chart": YAHOO_CHART},
               settings or groups_settings(), previous=previous)


def test_piyasa_gruplar_sema_ad_degisim_ve_eksik_sembol():
    mod, spec = load("piyasa")
    c = piyasa_ctx()
    data = mod.collect(c)
    validate(spec, data)
    g = {x["id"]: x for x in data["groups"]}
    assert [i["key"] for i in g["bist"]["items"]] == ["XU100.IS", "THYAO.IS"]  # bulunamayan sembol listede yok
    assert g["bist"]["note"] == "15 dk gecikmeli"
    thy = g["bist"]["items"][1]
    assert thy["label"] == "THYAO" and thy["name"] == "Türk Hava Yolları" and thy["value"] == 309.0
    assert thy["change_pct"] == round((309 - 306) / 306 * 100, 2)  # fulldayChangePercent yoksa son iki kapanıştan
    assert g["bist"]["items"][0]["label"] == "BIST 100" and g["bist"]["items"][0]["change_pct"] == 1.98
    assert any("YOKYOK" in n and "bulunamadı" in n for n in data["notes"])
    assert thy["as_of"].startswith("2026-")  # piyasa kapalıyken son işlem zamanı (uydurma 'şimdi' değil)
    spark_calls = [u for u in c.http.calls if "/spark" in u]
    assert len(spark_calls) == 1  # iki grup, tek toplu istek
    assert "%5EGSPC" in spark_calls[0]


def test_piyasa_21_yahoo_sembolu_20_20_bolunur():
    mod, _ = load("piyasa")
    syms = [f"S{i}" for i in range(25)]
    s = {"watchlist": ["BIST100"], "groups": [{"id": "x", "label": "X", "symbols": syms}]}
    c = piyasa_ctx(spark={}, settings=s)
    mod.collect(c)
    batches = [u for u in c.http.calls if "/spark" in u]
    assert len(batches) == 2 and all(u.count(",") + 1 <= 20 for u in batches)


def test_piyasa_spark_dusunce_onceki_deger_bayat_kalir_ve_gruplar_bagimsiz():
    mod, _ = load("piyasa")
    first = mod.collect(piyasa_ctx())
    first["groups_at"] = "2000-01-01T00:00:00+00:00"  # grup aralığı dolmuş: yeniden çekilir
    again = mod.collect(piyasa_ctx(spark={"AAPL": SPARK["AAPL"]}, previous=first))  # BIST sembolleri ve ^GSPC kayıp
    g = {x["id"]: x for x in again["groups"]}
    assert all(i["stale"] for i in g["bist"]["items"])  # önceki değer korunur, bayat işaretli
    assert [i["stale"] for i in g["abd"]["items"]] == [True, False]  # ^GSPC bayat, AAPL taze


def test_piyasa_hicbir_sey_okunamazsa_hata():
    mod, _ = load("piyasa")
    import pytest
    c = ctx({}, groups_settings())  # ağ yok
    with pytest.raises(RuntimeError):
        mod.collect(c)


def test_piyasa_bozuk_grup_ayari_cokertmez():
    mod, spec = load("piyasa")
    s = {"watchlist": ["BIST100"], "groups": ["x", {"id": "../x", "symbols": ["A"]}, {"id": "ok", "symbols": ["<b>", "A;B", 5, "THYAO.IS"]}]}
    data = mod.collect(piyasa_ctx(settings=s))
    validate(spec, data)
    assert [g["id"] for g in data["groups"]] == ["ok"]
    assert [i["key"] for i in data["groups"][0]["items"]] == ["THYAO.IS"]


def test_piyasa_varsayilan_ayar_kapsami():
    _, spec = load("piyasa")
    g = {x["id"]: x["symbols"] for x in spec.settings["groups"]}
    assert set(g) == {"bist", "abd", "kripto", "doviz"}
    assert len(g["bist"]) >= 26 and "XU100.IS" in g["bist"] and "THYAO.IS" in g["bist"]
    assert "^GSPC" in g["abd"] and len(g["abd"]) >= 20
    assert len(g["kripto"]) >= 15 and "BTC-USD" in g["kripto"]
    assert max(len(s) for s in g.values()) <= 40
    json.dumps(spec.settings)


def test_haber_ahbar_taban_adres_yoksa_atlanir_varsa_cozulur():
    mod, _ = load("haber")
    atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Ahbar basligi</title>'
            b'<link rel="alternate" href="https://pub.example/ahbar/?item=1"/><updated>2026-11-24T08:00:00Z</updated></entry></feed>')
    s = {"categories": [{"id": "bilim", "label": "Bilim"}],
         "feeds": [{"name": "Ahbar", "url": "ahbar:feed/all.xml", "cat": "bilim"},
                   {"name": "A", "url": "https://a.example/rss", "cat": "bilim"}]}
    no_base = mod.collect(ctx({"https://a.example/": RSS_A}, s))
    assert [x["name"] for x in no_base["sources"]] == ["A"]  # taban yok: Ahbar sessizce atlandı, hata gürültüsü yok
    c = ctx({"https://a.example/": RSS_A, "https://pub.example/ahbar/feed/all.xml": atom}, {**s, "ahbar_base": "https://pub.example/ahbar/"})
    data = mod.collect(c)
    assert {x["name"] for x in data["sources"]} == {"Ahbar", "A"} and all(x["ok"] for x in data["sources"])
    assert any(i["source"] == "Ahbar" for i in data["items"])
    for bad in ("ahbar:../gizli", "ahbar:", "ahbar:feed/../../x"):
        assert mod.resolve_ahbar(bad, "https://pub.example/ahbar") == ""
    assert mod.resolve_ahbar("ahbar:feed/all.xml", "javascript:alert(1)") == ""


def test_denetim_piyasa_gruplari_aralik_dolmadan_yeniden_cekilmez():
    mod, spec = load("piyasa")
    first = mod.collect(piyasa_ctx())
    assert first["groups_at"] == first["generated_at"]
    c = piyasa_ctx(previous=first)
    again = mod.collect(c)
    assert not [u for u in c.http.calls if "/spark" in u]  # aralık içinde Yahoo spark isteği yok
    assert again["groups"] == first["groups"] and again["groups_at"] == first["groups_at"]
    validate(spec, again)
    for bozuk in ("", "dun", "2999-01-01T00:00:00+00:00", "2026-01-01T00:00:00"):  # boş, bozuk, gelecek, saat dilimsiz
        prev = {**first, "groups_at": bozuk}
        c = piyasa_ctx(previous=prev)
        mod.collect(c)
        assert [u for u in c.http.calls if "/spark" in u], bozuk
    assert mod.groups_interval({"groups_interval_s": 5}) == mod.GROUPS_INTERVAL_DEFAULT
    assert mod.groups_interval({"groups_interval_s": True}) == mod.GROUPS_INTERVAL_DEFAULT
