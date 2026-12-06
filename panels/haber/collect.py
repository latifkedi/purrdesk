"""Haber toplayıcısı: RSS 2.0 ve Atom, kategori başına sekme. Başlıklar düz metindir (etiket yok); bağlantı yalnız http/https.

Ayar: `categories = [{id, label}]` sekmeleri, `feeds = [{name, url, cat, type?, limit?}]` kaynakları tanımlar. `type` varsayılan "rss";
tanınmayan tür (ileride twitter/youtube/instagram) o kaynağı "desteklenmiyor" diye işaretler, diğerlerini etkilemez.

`url = "ahbar:<yol>"` (örn. `ahbar:feed/all.xml`) Ahbar yayınına göre çözülür: taban adres kişisel olduğundan depoda yazılmaz,
makineye özgü `masa.local.toml [panels.haber] ahbar_base = "https://.../ahbar"` ile verilir; verilmemişse o kaynak sessizce atlanır."""

import datetime
import email.utils
import html
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET

TITLE_MAX = 200
URL_MAX = 2000
MAX_FEEDS = 30
MAX_CATS = 8
CAT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,19}$")
FEED_TYPES = ("rss", "atom")  # twitter/instagram/youtube gibi türler sonra eklenir; şimdilik "desteklenmiyor" sayılır
FUTURE_SLACK = datetime.timedelta(hours=1)
KEEP_PREVIOUS = datetime.timedelta(days=3)  # düşen kaynağın eski başlığı en çok bu kadar tutulur
TAG_RE = re.compile(r"<[^>]*>")
SPACE_RE = re.compile(r"\s+")
ATOM = "{http://www.w3.org/2005/Atom}"


def clean_title(raw):
    t = html.unescape(TAG_RE.sub(" ", raw or ""))
    t = "".join(c for c in t if unicodedata.category(c)[0] != "C" or c in "\t\n ")
    t = SPACE_RE.sub(" ", t).strip()
    return t if len(t) <= TITLE_MAX else t[:TITLE_MAX - 1].rstrip() + "…"


def safe_url(raw):
    u = (raw or "").strip()
    if not u or len(u) > URL_MAX or any(ord(c) < 33 for c in u):
        return ""
    try:
        parts = urllib.parse.urlsplit(u)
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            return ""  # user:pw@ içeren adres (UI ile tutarlı)
        return u if parts.scheme.lower() in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def parse_time(raw, now):
    """RFC 822 ya da ISO 8601 → UTC ISO metni; saat dilimi yoksa UTC varsayılır; gelecekteki tarih '' (uydurma yok)."""
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00"))
        except ValueError:
            return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    try:
        dt = dt.astimezone(datetime.UTC)
    except (OverflowError, ValueError):
        return ""
    if dt.year < 1900 or dt > now + FUTURE_SLACK:
        return ""
    return min(dt, now).replace(microsecond=0).isoformat()


def parse_feed(raw, source, now):
    """Bozuk XML, ENTITY tanımı (genişletme saldırısı) ya da tanınmayan kök → ValueError."""
    if b"<!entity" in raw.lower():
        raise ValueError("ENTITY reddedildi")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise ValueError("XML bozuk") from None
    rows = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = next((ln.get("href", "") for ln in e.findall(f"{ATOM}link") if ln.get("rel", "alternate") == "alternate"), "")
            rows.append((e.findtext(f"{ATOM}title"), link, e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")))
    elif root.tag.rpartition("}")[2] in ("rss", "RDF"):
        for it in root.iter():
            if it.tag.rpartition("}")[2] == "item":
                kids = {c.tag.rpartition("}")[2]: (c.text or "") for c in it}
                rows.append((kids.get("title"), kids.get("link") or kids.get("guid"), kids.get("pubDate") or kids.get("date")))
    else:
        raise ValueError("RSS/Atom değil")
    items = []
    for title, link, when in rows:
        t, u = clean_title(title), safe_url(link)
        if t and u:
            items.append({"title": t, "source": source, "url": u, "published_at": parse_time(when, now), "stale": False})
    return items


def norm(title):
    return re.sub(r"[\W_]+", "", title.casefold())


DEFAULT_CATEGORIES = [{"id": "genel", "label": "Genel"}]


def read_categories(raw):
    cats, seen = [], set()
    for c in raw if isinstance(raw, list) else []:
        if isinstance(c, dict) and isinstance(c.get("id"), str) and CAT_RE.match(c["id"]) and c["id"] not in seen:
            label = SPACE_RE.sub(" ", c.get("label") if isinstance(c.get("label"), str) else "").strip()[:24]
            cats.append({"id": c["id"], "label": label or c["id"]})
            seen.add(c["id"])
    return cats[:MAX_CATS]


def resolve_ahbar(url, base):
    """`ahbar:<yol>` → taban adres + yol; taban yoksa/geçersizse '' (kaynak atlanır)."""
    b = safe_url(base) if isinstance(base, str) else ""
    path = url[len("ahbar:"):].strip().lstrip("/")
    return safe_url(b.rstrip("/") + "/" + path) if b and path and ".." not in path else ""


def read_settings(s):
    """Geçersiz kaynak düşer, geçersiz sayı varsayılana döner; ayar bozukluğu toplayıcıyı çökertmez.
    Dönüş: (kaynaklar, kategoriler, kategori başına üst sınır, kaynak başına üst sınır)."""
    cats = read_categories(s.get("categories"))
    feeds = []
    for f in s.get("feeds") if isinstance(s.get("feeds"), list) else []:
        if isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("url"), str):
            name = SPACE_RE.sub(" ", f["name"]).strip()[:40]
            url = resolve_ahbar(f["url"], s.get("ahbar_base")) if f["url"].startswith("ahbar:") else safe_url(f["url"])
            cat = f.get("cat") if isinstance(f.get("cat"), str) and CAT_RE.match(f["cat"]) else "genel"
            kind = f.get("type") if isinstance(f.get("type"), str) else "rss"
            lim = f.get("limit")
            lim = lim if isinstance(lim, int) and not isinstance(lim, bool) and 1 <= lim <= 50 else None
            if name and url:
                feeds.append({"name": name, "url": url, "cat": cat, "type": kind.strip().lower()[:20], "limit": lim})
    feeds = feeds[:MAX_FEEDS]
    known = {c["id"] for c in cats}
    for f in feeds:  # tanımsız kategori sessizce kaybolmaz: kendi sekmesini alır
        if f["cat"] not in known and len(cats) < MAX_CATS:
            cats.append({"id": f["cat"], "label": "Genel" if f["cat"] == "genel" else f["cat"]})
            known.add(f["cat"])
        elif f["cat"] not in known:
            f["cat"] = cats[0]["id"] if cats else "genel"
    nums = []
    for key, default, hi in (("per_cat", 15, 30), ("per_feed", 8, 50)):
        v = s.get(key, s.get("max_items", default) if key == "per_cat" else default)  # max_items: eski ad
        nums.append(v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= hi else default)
    return feeds, cats or list(DEFAULT_CATEGORIES), nums[0], nums[1]


def collect(ctx):
    feeds, cats, per_cat, per_feed = read_settings(ctx.settings)
    if not feeds:
        raise ValueError("ayar geçersiz: geçerli http/https kaynak yok")
    now = ctx.now()
    prev = ctx.previous if isinstance(ctx.previous, dict) else {}
    prev_items = [i for i in prev.get("items", []) if isinstance(i, dict)]
    cutoff = (now - KEEP_PREVIOUS).isoformat()
    items, sources = [], []
    for f in feeds:
        name, cat = f["name"], f["cat"]
        try:
            if f["type"] not in FEED_TYPES:
                raise ValueError(f"kaynak türü desteklenmiyor: {f['type']}")
            got = parse_feed(ctx.http.get(f["url"]), name, now)[:f["limit"] or per_feed]
            items += [{**i, "cat": cat} for i in got]
            sources.append({"name": name, "cat": cat, "ok": True, "error": ""})
        except Exception as e:  # tek kaynak düşer; diğerleri sürer
            sources.append({"name": name, "cat": cat, "ok": False, "error": f"{type(e).__name__}: {e}"[:120]})
            items += [{**i, "stale": True} for i in prev_items
                      if i.get("source") == name and i.get("cat", "genel") == cat and str(i.get("published_at", "")) >= cutoff]
    if not any(s["ok"] for s in sources):
        raise RuntimeError("hiçbir kaynağa ulaşılamadı: " + sources[0]["error"])
    items.sort(key=lambda x: x["published_at"], reverse=True)  # yeni → eski
    items.sort(key=lambda x: (x["stale"], x["published_at"] == ""))  # kararlı: taze önce, zamansız sona
    seen, unique, count = set(), [], {}
    for i in items:
        keys = (i["cat"], norm(i["title"])), (i["cat"], i["url"])  # tekilleştirme kategori içinde
        if keys[0] in seen or keys[1] in seen or count.get(i["cat"], 0) >= per_cat:
            continue
        seen.update(keys)
        count[i["cat"]] = count.get(i["cat"], 0) + 1
        unique.append(i)
    return {"generated_at": now.isoformat(), "categories": cats, "items": unique, "sources": sources}
