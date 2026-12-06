"""Piyasa toplayıcısı: Yahoo chart (30 gün), yedek olarak Truncgil/TCMB. Okunamayan kalem uydurulmaz:
önceki değer "stale" işaretiyle kalır, önceki de yoksa kalem listede yer almaz ve `notes`'a tek satır düşer.

W1-C: `items` ana ekran özeti (watchlist) olarak kalır; `groups` sekmeleri (BIST, S&P 500, Kripto, Döviz/Emtia) ayrıca üretilir.
Grup sembolleri bilinen anahtarlar (USD/TRY, GRAM-ALTIN...) ya da Yahoo sembolleridir (THYAO.IS, AAPL, BTC-USD, ^GSPC); Yahoo
sembolleri `spark` ucundan 20'şerli TEK istekle çekilir (oran sınırı dostu). Yahoo'da olmayan sembol atlanır ve `notes`'a düşer."""

import datetime
import math
import re
import urllib.parse
import xml.etree.ElementTree as ET

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}?interval=1d&range=1mo"
TRUNCGIL = "https://finans.truncgil.com/today.json"
TCMB = "https://www.tcmb.gov.tr/kurlar/today.xml"
OUNCE_G = 31.1035
SPARK_MAX = 30

# anahtar → (etiket, Yahoo sembolü, Truncgil/TCMB kodu ya da None)
KNOWN = {
    "USD/TRY": ("USD/TRY", "USDTRY=X", "USD"),
    "EUR/TRY": ("EUR/TRY", "EURTRY=X", "EUR"),
    "GBP/TRY": ("GBP/TRY", "GBPTRY=X", "GBP"),
    "EUR/USD": ("EUR/USD", "EURUSD=X", None),
    "GRAM-ALTIN": ("Gram altın", None, None),  # ons altın × USD/TRY ÷ 31,1035; Truncgil yedeği
    "ONS-ALTIN": ("Ons altın", "GC=F", None),
    "BIST100": ("BIST 100", "XU100.IS", None),
    "BTC/USD": ("BTC/USD", "BTC-USD", None),
    "ETH/USD": ("ETH/USD", "ETH-USD", None),
    "BRENT": ("Brent petrol", "BZ=F", None),
    "GUMUS": ("Gümüş (ons)", "SI=F", None),
}
SPARK_URL = "https://query1.finance.yahoo.com/v8/finance/spark?range=1mo&interval=1d&symbols={}"
SPARK_BATCH = 20  # Yahoo spark üst sınırı (21+ sembolde 400)
MAX_GROUPS, MAX_GROUP_SYMBOLS = 6, 40
SYMBOL_RE = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9^.=\-]{0,14}$")
LABELS = {"XU100.IS": "BIST 100", "XU030.IS": "BIST 30", "^GSPC": "S&P 500", "^IXIC": "Nasdaq", "^DJI": "Dow Jones"}
DEFAULT_WATCHLIST = ["USD/TRY", "EUR/TRY", "GRAM-ALTIN", "BIST100", "BTC/USD"]


def _pos(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 else None


def parse_chart(raw):
    """Yahoo v8 chart → (fiyat, günlük değişim % ya da None, [(tarih_gün_no, kapanış)…]). Şekil bozuksa ValueError."""
    try:
        res = raw["chart"]["result"][0]
        meta, ts = res["meta"], res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("Yahoo şeması değişti") from None
    if not isinstance(ts, list) or not isinstance(closes, list) or len(ts) != len(closes):
        raise ValueError("Yahoo şeması değişti: zaman/kapanış uyumsuz")
    off = meta.get("gmtoffset") if isinstance(meta.get("gmtoffset"), int) else 0
    series = [((int(t) + off) // 86400, c) for t, c in zip(ts, closes)
              if isinstance(t, (int, float)) and not isinstance(t, bool) and _pos(c)]
    price = _pos(meta.get("regularMarketPrice"))
    if price is None and series:
        price = float(series[-1][1])
    if price is None or not series:
        raise ValueError("Yahoo şeması değişti: fiyat yok")
    rt = meta.get("regularMarketTime")
    today_bar = isinstance(rt, (int, float)) and series[-1][0] == (int(rt) + off) // 86400
    base = series[-2] if today_bar and len(series) > 1 else (None if today_bar else series[-1])
    change = round((price - base[1]) / base[1] * 100, 2) if base else None
    return price, change, [(d, float(c)) for d, c in series]


def _tr_num(v):
    s = str(v).strip().replace("%", "")
    s = s.replace(".", "").replace(",", ".") if "," in s else s
    try:
        return _pos(float(s))
    except ValueError:
        return None


def truncgil(raw, code):
    row = raw.get(code) if isinstance(raw, dict) else None
    if not isinstance(row, dict):
        raise ValueError("Truncgil şeması değişti")
    price = _tr_num(row.get("Satış") or row.get("satis"))
    if price is None:
        raise ValueError("Truncgil şeması değişti: satış yok")
    try:
        change = round(float(str(row.get("Değişim", "")).replace("%", "").replace(",", ".").strip()), 2)
    except ValueError:
        change = None
    return price, change


def tcmb(raw_xml, code):
    try:
        for cur in ET.fromstring(raw_xml).findall("Currency"):
            if cur.get("CurrencyCode") == code or cur.get("Kod") == code:
                v = _tr_num(cur.findtext("ForexSelling") or cur.findtext("BanknoteSelling") or "")
                if v is not None:
                    return v
    except ET.ParseError:
        pass
    raise ValueError("TCMB şeması değişti")


def spark_of(series):
    return [round(c, 4) for _, c in series if _sane(c, 1e12)][-SPARK_MAX:]


def _sane(v, bound):
    """Sonlu ve |v| ≤ bound; değilse False (inf/nan runner'da tüm paneli düşürürdü)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= bound


def fetch(ctx, key, cache):
    """Tek kalem: (değer, değişim %, çizgi). Başarısızlıkta sıradaki kaynak; hepsi düşerse son hata fırlar."""
    _, ysym, code = KNOWN[key]
    errors = []

    def yahoo(sym):
        if sym not in cache:
            cache[sym] = parse_chart(ctx.http.get_json(YAHOO.format(sym.replace("=", "%3D"))))
        return cache[sym]

    def tg():
        return truncgil(ctx.http.get_json(TRUNCGIL), code if code else "gram-altin")

    if key == "GRAM-ALTIN":
        try:
            (gp, gc, gs), (up, _, us) = yahoo("GC=F"), yahoo("USDTRY=X")
            usd = dict(us)
            series = [(d, c * usd[d] / OUNCE_G) for d, c in gs if d in usd]
            price = gp * up / OUNCE_G
            return price, gc, spark_of(series)  # değişim ons altın değişimidir (kur günlük oynaması ihmal)
        except Exception as e:
            errors.append(e)
        try:
            price, change = tg()
            return price, change, []
        except Exception as e:
            errors.append(e)
    else:
        try:
            price, change, series = yahoo(ysym)
            return price, change, spark_of(series)
        except Exception as e:
            errors.append(e)
        if code:
            for src in (tg, lambda: (tcmb(ctx.http.get(TCMB), code), None)):
                try:
                    price, change = src()
                    return price, change, []
                except Exception as e:
                    errors.append(e)
    raise ValueError(f"{type(errors[0]).__name__}: {errors[0]}"[:100])


def read_watchlist(s):
    raw = s.get("watchlist")
    keys = []
    for k in raw if isinstance(raw, list) else []:
        k = k.strip().upper().replace(" ", "") if isinstance(k, str) else ""
        if k in KNOWN and k not in keys:
            keys.append(k)
    return keys or list(DEFAULT_WATCHLIST)


def parse_spark(raw, sym):
    """Yahoo spark → (fiyat, değişim % ya da None, çizgi, son işlem zamanı ISO). Sembol yok/şema bozuksa ValueError."""
    ent = raw.get(sym) if isinstance(raw, dict) else None
    if not isinstance(ent, dict):
        raise ValueError("bulunamadı")
    ts, closes = ent.get("timestamp"), ent.get("close")
    if not isinstance(ts, list) or not isinstance(closes, list) or len(ts) != len(closes):
        raise ValueError("Yahoo şeması değişti")
    pts = [(int(t), float(c)) for t, c in zip(ts, closes)
           if isinstance(t, (int, float)) and not isinstance(t, bool) and _pos(c)]
    if not pts:
        raise ValueError("veri yok")
    price = pts[-1][1]
    change = ent.get("fulldayChangePercent")
    if not _sane(change, 100000):
        change = (price - pts[-2][1]) / pts[-2][1] * 100 if len(pts) > 1 else None
    try:
        as_of = datetime.datetime.fromtimestamp(pts[-1][0], datetime.UTC).replace(microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        as_of = ""
    return price, change, [round(c, 4) for _, c in pts][-SPARK_MAX:], as_of


def read_groups(s):
    """Geçersiz grup/sembol düşer (ayar bozukluğu toplayıcıyı çökertmez)."""
    names = s.get("names") if isinstance(s.get("names"), dict) else {}
    out = []
    for g in s.get("groups") if isinstance(s.get("groups"), list) else []:
        if not (isinstance(g, dict) and isinstance(g.get("id"), str) and re.fullmatch(r"[a-z0-9-]{1,20}", g["id"])):
            continue
        if any(o["id"] == g["id"] for o in out):
            continue
        label = " ".join(str(g.get("label") or g["id"]).split())[:24]
        note = " ".join(str(g.get("note") or "").split())[:40]
        syms = []
        for raw in g.get("symbols") if isinstance(g.get("symbols"), list) else []:
            k = raw.strip().upper().replace(" ", "") if isinstance(raw, str) else ""
            if k in KNOWN:
                syms.append((k, "known"))
            elif SYMBOL_RE.match(k):
                syms.append((k, "yahoo"))
        syms = list(dict.fromkeys(syms))[:MAX_GROUP_SYMBOLS]
        if syms:
            out.append({"id": g["id"], "label": label, "note": note, "symbols": syms, "names": names})
    return out[:MAX_GROUPS]


def _label(sym):
    return LABELS.get(sym) or (sym[:-3] if sym.endswith(".IS") else sym[:-4] if sym.endswith("-USD") else sym)


def collect_groups(ctx, prev_groups, now_iso, cache):
    """Her grup için kalemler; bir sembol okunamazsa önceki değer 'stale' kalır, o da yoksa atlanır. → (gruplar, notlar, başarı sayısı)"""
    groups, notes, ok = [], [], 0
    old = {g.get("id"): {i.get("key"): i for i in g.get("items", []) if isinstance(i, dict)}
           for g in prev_groups if isinstance(g, dict)}
    spec = read_groups(ctx.settings)
    spark_cache = {}  # sembol -> sonuç (tuple) ya da hata metni; gruplar arası tekrar eden sembol tek kez çekilir
    wanted = list(dict.fromkeys(k for g in spec for k, kind in g["symbols"] if kind == "yahoo"))
    for i in range(0, len(wanted), SPARK_BATCH):
        batch = wanted[i:i + SPARK_BATCH]
        try:
            raw = ctx.http.get_json(SPARK_URL.format(",".join(urllib.parse.quote(b, safe="") for b in batch)))
        except Exception as e:  # tüm parti düştü: kalemler önceki değere döner
            for b in batch:
                spark_cache[b] = f"{type(e).__name__}: {e}"[:80]
            continue
        for b in batch:
            try:
                spark_cache[b] = parse_spark(raw, b)
            except Exception as e:
                spark_cache[b] = str(e)[:80]
    for g in spec:
        items = []
        for key, kind in g["symbols"]:
            label, name = _label(key), g["names"].get(key) or g["names"].get(_label(key))
            res, err = None, ""
            if kind == "known":
                label = KNOWN[key][0]
                try:
                    price, change, spark = fetch(ctx, key, cache)
                    res = (price, change, spark, now_iso)
                except Exception as e:
                    err = str(e)[:80]
            else:
                got = spark_cache.get(key)
                res, err = (got, "") if isinstance(got, tuple) else (None, got or "okunamadı")
            if res is not None and _sane(res[0], 1e12) and res[0] > 0:
                price, change, spark, as_of = res
                item = {"key": key, "label": label, "value": round(price, 4),
                        "change_pct": round(change, 2) if _sane(change, 100000) else None,
                        "spark": spark, "as_of": as_of or now_iso, "stale": False}
                if isinstance(name, str) and name.strip():
                    item["name"] = " ".join(name.split())[:40]
                items.append(item)
                ok += 1
            else:
                notes.append(f"{label}: {err or 'okunamadı'}"[:120])
                prev = old.get(g["id"], {}).get(key)
                if prev:
                    items.append({**prev, "stale": True})
        groups.append({"id": g["id"], "label": g["label"], "note": g["note"], "items": items})
    return groups, notes, ok


def collect(ctx):
    keys = read_watchlist(ctx.settings)
    prev = ctx.previous if isinstance(ctx.previous, dict) else {}
    need = ("key", "label", "value", "change_pct", "spark", "as_of")
    prev_items = {i["key"]: i for i in prev.get("items", []) if isinstance(i, dict) and all(k in i for k in need)}
    now_iso = ctx.now().isoformat()
    cache, items, notes = {}, [], []
    for key in keys:
        label = KNOWN[key][0]
        try:
            price, change, spark = fetch(ctx, key, cache)
            if not _sane(price, 1e12) or price <= 0:
                raise ValueError("değer geçersiz")
            change = round(change, 2) if _sane(change, 100000) else None  # kötü değişim yalnız o alanı düşürür
            items.append({"key": key, "label": label, "value": round(price, 4), "change_pct": change,
                          "spark": spark, "as_of": now_iso, "stale": False})
        except Exception as e:
            notes.append(f"{label}: {e}"[:120])
            old = prev_items.get(key)
            if old:
                items.append({**old, "stale": True})
    prev_groups = prev.get("groups", []) if isinstance(prev.get("groups"), list) else []
    groups_at = prev.get("groups_at") if isinstance(prev.get("groups_at"), str) else ""
    if prev_groups and _groups_fresh(groups_at, ctx.now(), groups_interval(ctx.settings)):
        # Denetim (W1 ortak): sekme grupları (~60 sembol) her 15 dk koşuda değil, `groups_interval_s`'de bir çekilir;
        # aradaki koşular önceki grupları aynen taşır (her kalem kendi as_of'unu korur). Ana ekran özeti her koşuda taze.
        groups, gnotes, gok = prev_groups, [], 0
    else:
        groups, gnotes, gok = collect_groups(ctx, prev_groups, now_iso, cache)
        groups_at = now_iso
    if gok == 0 and not any(not i["stale"] for i in items):
        raise RuntimeError("hiçbir kaynağa ulaşılamadı: " + ((notes + gnotes)[0] if notes + gnotes else "kalem yok"))
    out = {"generated_at": now_iso, "items": items, "groups": groups, "notes": (notes + gnotes)[:12]}
    if groups_at:
        out["groups_at"] = groups_at
    return out


GROUPS_INTERVAL_DEFAULT = 3600


def groups_interval(s):
    v = s.get("groups_interval_s", GROUPS_INTERVAL_DEFAULT)
    return v if isinstance(v, int) and not isinstance(v, bool) and 600 <= v <= 86400 else GROUPS_INTERVAL_DEFAULT


def _groups_fresh(groups_at, now, interval_s):
    """Önceki grup çekimi `interval_s`'den yeni mi? Bozuk/gelecek zaman → hayır (yeniden çekilir)."""
    try:
        t = datetime.datetime.fromisoformat(groups_at)
        age = (now - t).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 <= age < interval_s
