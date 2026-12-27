"""v0.4 P4: 5 salt-okur yerel ayrıştırıcı (Yer İmleri, YouTube, LinkedIn, Telegram, WhatsApp) + ham arşiv önizleme.

Güvenlik ve gizlilik sınırları:
- Salt okunur: hiçbir ayrıştırıcı vault'a veya ham-veri klasörüne tek bayt yazmaz.
- Ağ bağlantısı yok: tamamen yerel dosya akışı ile çalışır.
- E3 kaynaklar (`bookmarks`, `youtube`, `linkedin`, genel): `sensitivity: E3`, `allow_external_ai: false`, `03-kaynaklar/`.
- E4 sohbet kaynakları (`telegram`, `whatsapp`): `sensitivity: E4`, `allow_external_ai: false`, yalnız `ozel/`.
  Varsayılan olarak yalnız istatistik/özet çıkarılır; mesaj gövdesi yazılmaz.
"""

from __future__ import annotations

import contextlib
import csv
import datetime
import io
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from . import guvenlik as sec

IcerialLang = Literal["tr", "en"]

CSV_FIELD_MAX = 512 * 1024
MAX_JSON_ITEMS = 250_000
MAX_EXCERPT_ITEMS = 30
MAX_EXCERPT_CHARS = 240

_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", re.I)
_HASHTAG_RE = re.compile(r"(?<!\w)#([A-Za-z0-9_ÇĞİÖŞÜçğıöşü]{2,40})")
_WORD_RE = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü]{3,28}")

_STOP_WORDS = frozenset({
    # EN
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "how", "why", "who", "when", "where", "which",
    "all", "can", "will", "about", "into", "out", "new", "top", "best", "full", "part", "official",
    "video", "episode", "live", "short", "shorts", "watch", "watched", "tutorial", "guide",
    # TR
    "bir", "veya", "ile", "için", "icin", "olan", "olarak", "daha", "çok", "cok", "gibi",
    "ama", "fakat", "ancak", "nasıl", "nasil", "neden", "nedir", "bölüm", "bolum", "yeni",
    "izlediniz", "video", "canlı", "canli", "tam", "tüm", "tum", "her", "kadar", "sonra", "önce",
})

_WATCHED_PREFIXES = (
    "Watched ",
    "İzlediniz: ",
    "Izlediniz: ",
    "Angesehen: ",
    "Regardé : ",
    "Visto: ",
)

_REMOVED_YT_MARKERS = (
    "a video that has been removed",
    "kaldırılan bir videoyu",
    "kaldirilan bir videoyu",
    "https://www.youtube.com/watch?v=",
)

_MEDIA_OMITTED_PATTERNS = (
    "<media omitted>",
    "<medya dahil edilmedi>",
    "image omitted",
    "video omitted",
    "audio omitted",
    "sticker omitted",
    "document omitted",
    "gif omitted",
    "görüntü dahil edilmedi",
    "video dahil edilmedi",
    "ses dahil edilmedi",
    "belge dahil edilmedi",
    "çıkartma dahil edilmedi",
)

# WhatsApp çoklu yerel tarih/saat biçimleri (Android TR/EU/US 24h & 12h, iOS köşeli parantez, ISO).
_WA_PATTERNS = (
    # iOS köşeli parantez: [15.11.2026, 14:32:05] Gönderici: Mesaj  veya [11/15/26, 2:32:05 PM] Sender: Msg
    re.compile(
        r"^\[(?P<date>\d{1,4}[./-]\d{1,2}[./-]\d{2,4}),?\s+"
        r"(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:[\s\u202f]?(?:AM|PM|am|pm|ÖÖ|ÖS))?)\]\s+(?P<rest>.*)$"
    ),
    # Android tireli: 15.11.2026 14:32 - Gönderici: Mesaj  veya 11/15/26, 2:32 PM - Sender: Msg
    re.compile(
        r"^(?P<date>\d{1,4}[./-]\d{1,2}[./-]\d{2,4}),?\s+"
        r"(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:[\s\u202f]?(?:AM|PM|am|pm|ÖÖ|ÖS))?)\s+[-–—]\s+(?P<rest>.*)$"
    ),
)

_SENSITIVE_LINKEDIN_COLS = frozenset({
    "email", "email address", "e-mail", "phone", "phone number", "mobile", "address", "zip code", "birth date",
})


@dataclass
class OptionItem:
    id: str
    label: str
    count: int


@dataclass
class ParseOutput:
    source_id: str
    sensitivity: sec.Sensitivity
    target_dir: Literal["03-kaynaklar", "ozel"]
    item_count: int
    stats: dict[str, int]
    warnings: list[str] = field(default_factory=list)
    available_senders: list[OptionItem] = field(default_factory=list)
    available_chats: list[OptionItem] = field(default_factory=list)
    markdown_body: str = ""


def _extract_host(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return ""
    host = parts.hostname.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host[:120]


def _parse_iso_day(raw: str) -> str | None:
    s = raw.strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        cand = s[:10]
        try:
            datetime.date.fromisoformat(cand)
        except ValueError:
            return None
        # Saat dilimi yazılıysa (YouTube geçmişi UTC verir) kullanıcının günü: gece izlenen önceki güne yazılmasın.
        with contextlib.suppress(ValueError, OverflowError, OSError):
            when = datetime.datetime.fromisoformat(s)
            if when.tzinfo is not None:
                return when.astimezone().date().isoformat()
        return cand
    return None


def _wa_slash_order(raw_dates: Iterable[str]) -> str | None:
    """"/" ile yazılmış tarihlerde gün/ay sırası tüm dosya için bir kez seçilir: satır satır karar vermek aynı
    sohbette 03/11 ile 15/11'i farklı sırayla okuyordu. Dönen: "gun_ay", "ay_gun" ya da None (belirsiz)."""
    ilk_buyuk = ikinci_buyuk = False
    for raw in raw_dates:
        if "/" not in raw:
            continue
        parts = raw.strip().split("/")
        if len(parts) != 3 or not all(x.isdigit() for x in parts) or len(parts[0]) == 4:
            continue
        ilk_buyuk = ilk_buyuk or int(parts[0]) > 12
        ikinci_buyuk = ikinci_buyuk or int(parts[1]) > 12
    if ilk_buyuk and not ikinci_buyuk:
        return "gun_ay"
    if ikinci_buyuk and not ilk_buyuk:
        return "ay_gun"
    return None


def _parse_wa_date(raw_date: str, slash_order: str | None = None) -> str | None:
    """GG.AA.YYYY, AA/GG/YY, YYYY-AA-GG vb. WhatsApp tarihini YYYY-AA-GG'ye dönüştürür."""
    parts = re.split(r"[./-]", raw_date.strip())
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    a, b, c = (int(parts[0]), int(parts[1]), int(parts[2]))
    if len(parts[0]) == 4:
        year, month, day = a, b, c
    else:
        year = c + 2000 if c < 100 else c
        if "." in raw_date:
            # Noktalı biçim (TR/EU): GG.AA.YYYY
            day, month = a, b
        elif slash_order == "gun_ay":
            day, month = a, b
        elif slash_order == "ay_gun":
            month, day = a, b
        elif a > 12:
            day, month = a, b
        elif b > 12:
            month, day = a, b
        else:
            # "/" ile belirsizse (örn. 11/05/26): ay/gün (US) veya gün/ay — geçerli olanı seç
            month, day = a, b
    try:
        return datetime.date(year, month, day).isoformat()
    except ValueError:
        try:
            return datetime.date(year, day, month).isoformat()
        except ValueError:
            return None


def _load_json_safe(data: bytes) -> Any:
    text = sec.decode_bytes_safe(data)
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise sec.ImporterError("JSON dosyası bozuk veya eksik") from exc


def _is_zip_file(path: Path) -> bool:
    if path.suffix.lower() == ".zip":
        return True
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
        return magic == b"PK\x03\x04"
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 1. Tarayıcı Yer İmleri (Netscape HTML / Chrome-Edge JSON / ZIP)
# ---------------------------------------------------------------------------

class _NetscapeBookmarkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_stack: list[str] = []
        self._pending_folder: str | None = None
        self._in_h3 = False
        self._h3_buf: list[str] = []
        self._in_a = False
        self._a_href = ""
        self._a_buf: list[str] = []
        self.items: list[tuple[str, str, str]] = []  # (folder, title, url)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "dl":
            if self._pending_folder is not None:
                self.folder_stack.append(self._pending_folder)
                self._pending_folder = None
        elif t == "h3":
            self._in_h3 = True
            self._h3_buf = []
        elif t == "a":
            self._in_a = True
            self._a_buf = []
            self._a_href = ""
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self._a_href = v.strip()
                    break

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "h3" and self._in_h3:
            self._in_h3 = False
            name = sec.clean_inline("".join(self._h3_buf), max_len=100)
            self._pending_folder = name or "Root"
        elif t == "dl":
            if self.folder_stack:
                self.folder_stack.pop()
        elif t == "a" and self._in_a:
            self._in_a = False
            title = sec.clean_inline("".join(self._a_buf), max_len=160)
            folder = " / ".join(self.folder_stack) if self.folder_stack else "Root"
            if self._a_href and len(self.items) < MAX_JSON_ITEMS:
                self.items.append((folder, title, self._a_href))

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_buf.append(data)
        elif self._in_a:
            self._a_buf.append(data)


def _walk_chrome_bookmarks(node: Any, path_parts: list[str], out: list[tuple[str, str, str]], depth: int = 0) -> None:
    if depth > 48 or not isinstance(node, dict) or len(out) >= MAX_JSON_ITEMS:
        return
    ntype = str(node.get("type") or "").lower()
    name = sec.clean_inline(str(node.get("name") or ""), max_len=100)
    if ntype == "url" or ("url" in node and isinstance(node.get("url"), str)):
        url = str(node.get("url") or "").strip()
        folder = " / ".join(path_parts) if path_parts else "Root"
        out.append((folder, name, url))
        return
    children = node.get("children")
    if isinstance(children, list):
        next_parts = [*path_parts, name] if name else path_parts
        for ch in children:
            _walk_chrome_bookmarks(ch, next_parts, out, depth + 1)


def parse_bookmarks(path: Path, lang: IcerialLang = "tr") -> ParseOutput:
    raw_bytes: bytes | None = None
    is_json_hint = False
    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            candidates = [
                e for e in zf.entries
                if e.clean_name.lower().endswith((".html", ".htm", ".json"))
                or Path(e.clean_name).name.lower() == "bookmarks"
            ]
            # Öncelik: bookmarks içeren ad
            candidates.sort(key=lambda e: (0 if "bookmark" in e.clean_name.lower() else 1, e.clean_name.lower()))
            if not candidates:
                raise sec.ImporterError("ZIP içinde yer imi (HTML veya JSON) dosyası bulunamadı")
            chosen = candidates[0]
            raw_bytes = zf.read_bytes(chosen)
            is_json_hint = chosen.clean_name.lower().endswith(".json") or Path(chosen.clean_name).name.lower() == "bookmarks"
    else:
        raw_bytes = sec.read_regular_file_bytes(path)
        is_json_hint = path.suffix.lower() == ".json" or path.name.lower() == "bookmarks"

    text = sec.decode_bytes_safe(raw_bytes)
    stripped = text.lstrip()
    items: list[tuple[str, str, str]] = []
    warnings: list[str] = []

    if is_json_hint or stripped.startswith("{"):
        doc = _load_json_safe(raw_bytes)
        if not isinstance(doc, dict):
            raise sec.ImporterError("Yer imi JSON biçimi geçersiz")
        roots = doc.get("roots")
        if isinstance(roots, dict):
            for key, node in roots.items():
                if isinstance(node, dict):
                    _walk_chrome_bookmarks(node, [], items)
        elif isinstance(doc.get("children"), list):
            _walk_chrome_bookmarks(doc, [], items)
        else:
            raise sec.ImporterError("Chrome/Edge Bookmarks JSON yapısı tanınmadı")
    else:
        parser = _NetscapeBookmarkParser()
        try:
            parser.feed(text)
            parser.close()
        except Exception:
            warnings.append(
                "HTML dosya kısmen bozuk; okunabilen yer imleri alındı."
                if lang == "tr"
                else "HTML file was partially malformed; valid bookmarks were extracted."
            )
        items = parser.items

    valid_items: list[tuple[str, str, str, str]] = []
    skipped_non_http = 0
    for folder, title, url in items:
        host = _extract_host(url)
        if not host:
            skipped_non_http += 1
            continue
        valid_items.append((folder or "Root", title or host, host, url))

    if not valid_items:
        raise sec.ImporterError("Dosyada geçerli http/https yer imi bulunamadı")

    folder_counts = Counter(f for f, _, _, _ in valid_items)
    domain_counts = Counter(h for _, _, h, _ in valid_items)
    samples_by_folder: dict[str, list[str]] = {}
    for folder, title, host, _ in valid_items:
        bucket = samples_by_folder.setdefault(folder, [])
        if len(bucket) < 5:
            entry = f"{title} ({host})" if title.lower() != host else host
            if entry not in bucket:
                bucket.append(entry)

    if skipped_non_http:
        warnings.append(
            f"{skipped_non_http} adet http/https dışı bağlantı (ör. javascript:/about:) atlandı."
            if lang == "tr"
            else f"Skipped {skipped_non_http} non-http(s) links (e.g. javascript:/about:)."
        )

    lines: list[str] = []
    if lang == "en":
        lines.extend([
            "## Summary",
            f"- Total bookmarks: **{len(valid_items)}**",
            f"- Unique domains: **{len(domain_counts)}**",
            f"- Folders: **{len(folder_counts)}**",
            "",
            "## Top Domains",
        ])
    else:
        lines.extend([
            "## Özet",
            f"- Toplam yer imi: **{len(valid_items)}**",
            f"- Benzersiz alan adı: **{len(domain_counts)}**",
            f"- Klasör sayısı: **{len(folder_counts)}**",
            "",
            "## En Sık Alan Adları",
        ])

    for domain, cnt in domain_counts.most_common(20):
        lines.append(f"- `{domain}` — {cnt}")

    lines.append("")
    lines.append("## Top Folders" if lang == "en" else "## Klasör Dağılımı")
    for folder, cnt in folder_counts.most_common(15):
        lines.append(f"- **{folder}** ({cnt})")
        for sample in samples_by_folder.get(folder, [])[:3]:
            lines.append(f"  - {sample}")

    return ParseOutput(
        source_id="bookmarks",
        sensitivity="E3",
        target_dir="03-kaynaklar",
        item_count=len(valid_items),
        stats={
            "bookmarks": len(valid_items),
            "unique_domains": len(domain_counts),
            "folders": len(folder_counts),
            "skipped_non_http": skipped_non_http,
        },
        warnings=warnings,
        markdown_body="\n".join(lines),
    )


# ---------------------------------------------------------------------------
# 2. YouTube İzleme Geçmişi (Takeout JSON / HTML / ZIP)
# ---------------------------------------------------------------------------

class _YouTubeHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_cell = False
        self._cell_depth = 0
        self._in_a = False
        self._a_href = ""
        self._a_buf: list[str] = []
        self._cell_links: list[tuple[str, str]] = []
        self._cell_text: list[str] = []
        self.entries: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "div":
            cls = attr_map.get("class", "")
            if not self._in_cell and "content-cell" in cls:
                self._in_cell = True
                self._cell_depth = 1
                self._cell_links = []
                self._cell_text = []
                return
            if self._in_cell:
                self._cell_depth += 1
        elif t == "a" and self._in_cell:
            self._in_a = True
            self._a_href = attr_map.get("href", "")
            self._a_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "a" and self._in_a:
            self._in_a = False
            self._cell_links.append((self._a_href, sec.clean_inline("".join(self._a_buf), max_len=200)))
        elif t == "div" and self._in_cell:
            self._cell_depth -= 1
            if self._cell_depth <= 0:
                self._in_cell = False
                if self._cell_links and len(self.entries) < MAX_JSON_ITEMS:
                    video_title = ""
                    channel_name = ""
                    for href, txt in self._cell_links:
                        if ("watch?" in href or "youtu.be/" in href) and not video_title:
                            video_title = txt
                        elif ("/channel/" in href or "/@" in href or "/user/" in href) and not channel_name:
                            channel_name = txt
                    if video_title:
                        raw_txt = " ".join(self._cell_text)
                        self.entries.append({
                            "title": video_title,
                            "subtitles": [{"name": channel_name}] if channel_name else [],
                            "time": raw_txt,
                        })

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._a_buf.append(data)
        elif self._in_cell:
            self._cell_text.append(data)


# Türkçe Takeout izleme sözcüğünü başa değil sona koyar: "<başlık> başlıklı videoyu izlediniz"
_WATCHED_SUFFIX_RE = re.compile(r"\s+(?:(?:adlı|başlıklı)\s+(?:videoyu|içeriği)\s+)?(?:izlediniz|izlendi)\s*$", re.I)


def _strip_watched_prefix(title: str) -> str:
    t = sec.clean_inline(title, max_len=220)
    for pref in _WATCHED_PREFIXES:
        if t.startswith(pref):
            return t[len(pref):].strip()
    return _WATCHED_SUFFIX_RE.sub("", t).strip()


_MONTHS = {
    name: i
    for i, names in enumerate((
        ("oca", "jan"), ("şub", "feb"), ("mar", "mar"), ("nis", "apr"), ("may", "may"), ("haz", "jun"),
        ("tem", "jul"), ("ağu", "aug"), ("eyl", "sep"), ("eki", "oct"), ("kas", "nov"), ("ara", "dec"),
    ), 1)
    for name in names
}
_DAY_MONTH_YEAR_RE = re.compile(r"(?<!\d)(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]{3,9})\.?,?\s+(\d{4})(?!\d)")
_MONTH_DAY_YEAR_RE = re.compile(r"(?<!\w)([A-Za-z]{3,9})\.?\s+(\d{1,2}),\s+(\d{4})(?!\d)")


def _parse_long_day(raw: str) -> str | None:
    """HTML dışa aktarımdaki yazılı tarih: `15 Kas 2026 14:32` ya da `Nov 15, 2026, 2:32 PM`."""
    m = _DAY_MONTH_YEAR_RE.search(raw)
    if m:
        day, month, year = m.group(1), m.group(2), m.group(3)
    else:
        m = _MONTH_DAY_YEAR_RE.search(raw)
        if not m:
            return None
        month, day, year = m.group(1), m.group(2), m.group(3)
    num = _MONTHS.get(month.replace("İ", "i").lower()[:3])
    if num is None:
        return None
    try:
        return datetime.date(int(year), num, int(day)).isoformat()
    except ValueError:
        return None


def parse_youtube(path: Path, lang: IcerialLang = "tr") -> ParseOutput:
    raw_bytes: bytes | None = None
    is_html = False
    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            candidates = [
                e for e in zf.entries
                if e.clean_name.lower().endswith((".json", ".html", ".htm"))
                and ("watch-history" in e.clean_name.lower() or "izleme" in e.clean_name.lower() or "youtube" in e.clean_name.lower())
            ]
            # Takeout aynı klasöre arama geçmişini ve yorumları da koyar; varsayılan HTML dışa aktarımda alfabetik ilk
            # sırada "search-history.html" gelir ve "izleme kaydı yok" hatası veriyordu. Önce izleme geçmişi, sonra JSON.
            candidates.sort(
                key=lambda e: (
                    0 if any(k in Path(e.clean_name).name.lower() for k in ("watch-history", "izleme")) else 1,
                    0 if e.clean_name.lower().endswith(".json") else 1,
                    e.clean_name.lower(),
                )
            )
            if not candidates:
                raise sec.ImporterError("ZIP içinde YouTube watch-history.json / .html bulunamadı")
            chosen = candidates[0]
            raw_bytes = zf.read_bytes(chosen)
            is_html = chosen.clean_name.lower().endswith((".html", ".htm"))
    else:
        raw_bytes = sec.read_regular_file_bytes(path)
        is_html = path.suffix.lower() in (".html", ".htm")

    warnings: list[str] = []
    entries: list[dict[str, Any]]
    if is_html or sec.decode_bytes_safe(raw_bytes[:256]).lstrip().startswith("<"):
        hp = _YouTubeHtmlParser()
        try:
            hp.feed(sec.decode_bytes_safe(raw_bytes))
            hp.close()
        except Exception:
            warnings.append(
                "HTML geçmişi kısmen bozuk; okunabilen kayıtlar alındı."
                if lang == "tr"
                else "HTML history was partially malformed; valid records were extracted."
            )
        entries = hp.entries
    else:
        parsed = _load_json_safe(raw_bytes)
        if not isinstance(parsed, list):
            raise sec.ImporterError("YouTube watch-history.json bir liste olmalıdır")
        entries = [x for x in parsed[:MAX_JSON_ITEMS] if isinstance(x, dict)]

    if not entries:
        raise sec.ImporterError("YouTube izleme geçmişinde kayıt bulunamadı")

    channels: Counter[str] = Counter()
    keywords: Counter[str] = Counter()
    months: Counter[str] = Counter()
    days: list[str] = []
    watched_count = 0
    removed_count = 0
    ad_count = 0

    for item in entries:
        details = item.get("details")
        if isinstance(details, list) and any(
            isinstance(d, dict) and "google ads" in str(d.get("name", "")).lower() for d in details
        ):
            ad_count += 1
            continue

        raw_title = str(item.get("title") or "")
        title = _strip_watched_prefix(raw_title)
        low_title = title.lower()
        if not title or any(m in low_title for m in _REMOVED_YT_MARKERS):
            removed_count += 1
            continue

        watched_count += 1
        subs = item.get("subtitles")
        if isinstance(subs, list) and subs and isinstance(subs[0], dict):
            ch = sec.clean_inline(str(subs[0].get("name") or ""), max_len=120)
            if ch:
                channels[ch] += 1

        raw_time = str(item.get("time") or "")
        day = _parse_iso_day(raw_time) or _parse_long_day(raw_time)
        if day:
            days.append(day)
            months[day[:7]] += 1

        for tok in _WORD_RE.findall(title):
            w = tok.lower()
            if w not in _STOP_WORDS:
                keywords[w] += 1

    if watched_count == 0:
        raise sec.ImporterError("Geçerli izleme kaydı bulunamadı")

    date_span = f"{min(days)} → {max(days)}" if days else ("Bilinmiyor" if lang == "tr" else "Unknown")
    lines: list[str] = []
    if lang == "en":
        lines.extend([
            "## Summary",
            f"- Watched videos: **{watched_count}**",
            f"- Unique channels: **{len(channels)}**",
            f"- Date range: **{date_span}**",
            f"- Removed/unavailable entries skipped: **{removed_count}**",
            "",
            "## Top Channels",
        ])
    else:
        lines.extend([
            "## Özet",
            f"- İzlenen video: **{watched_count}**",
            f"- Benzersiz kanal: **{len(channels)}**",
            f"- Tarih aralığı: **{date_span}**",
            f"- Kaldırılan/eksik kayıt: **{removed_count}**",
            "",
            "## En Çok İzlenen Kanallar",
        ])

    for ch, cnt in channels.most_common(25):
        lines.append(f"- **{ch}** — {cnt}")

    lines.append("")
    lines.append("## Frequent Topic Keywords" if lang == "en" else "## Öne Çıkan Konu Öbekleri")
    for kw, cnt in keywords.most_common(20):
        lines.append(f"- `{kw}` ({cnt})")

    if months:
        lines.append("")
        lines.append("## Recent Monthly Activity" if lang == "en" else "## Son Aylık Dağılım")
        for ym, cnt in sorted(months.items(), reverse=True)[:12]:
            lines.append(f"- `{ym}`: {cnt}")

    return ParseOutput(
        source_id="youtube",
        sensitivity="E3",
        target_dir="03-kaynaklar",
        item_count=watched_count,
        stats={
            "watched": watched_count,
            "unique_channels": len(channels),
            "removed": removed_count,
            "ads_filtered": ad_count,
        },
        warnings=warnings,
        markdown_body="\n".join(lines),
    )


# ---------------------------------------------------------------------------
# 3. LinkedIn Arşivi (ZIP veya CSV: Profile, Positions, Education, Skills)
# ---------------------------------------------------------------------------

def _parse_csv_rows(data: bytes) -> list[dict[str, str]]:
    text = sec.decode_bytes_safe(data)
    lines = text.splitlines()
    # Bazı LinkedIn CSV'leri başta "Notes:" açıklama satırları içerir; ilk virgüllü başlık satırını bul.
    start_idx = 0
    for idx, ln in enumerate(lines[:10]):
        if "," in ln and not ln.strip().lower().startswith("notes:"):
            start_idx = idx
            break
    sliced = "\n".join(lines[start_idx:])
    prev_limit = csv.field_size_limit()
    try:
        csv.field_size_limit(CSV_FIELD_MAX)
        reader = csv.DictReader(io.StringIO(sliced))
        rows: list[dict[str, str]] = []
        for row in reader:
            if len(rows) >= MAX_JSON_ITEMS:
                break
            if not isinstance(row, dict):
                continue
            clean_row: dict[str, str] = {}
            for k, v in row.items():
                if not isinstance(k, str):
                    continue
                key = sec.clean_inline(k, max_len=80)
                if not key or key.lower() in _SENSITIVE_LINKEDIN_COLS:
                    continue
                val = sec.clean_inline(v if isinstance(v, str) else "", max_len=300)
                if val:
                    clean_row[key] = val
            if clean_row:
                rows.append(clean_row)
        return rows
    except csv.Error as exc:
        raise sec.ImporterError("CSV dosyası bozuk veya okunamadı") from exc
    finally:
        csv.field_size_limit(prev_limit)


def _detect_linkedin_table(filename: str, rows: list[dict[str, str]]) -> str | None:
    low = Path(filename).name.lower()
    if low == "profile.csv":
        return "profile"
    if low == "positions.csv":
        return "positions"
    if low == "education.csv":
        return "education"
    if low == "skills.csv":
        return "skills"
    if low == "certifications.csv":
        return "certifications"
    if low == "languages.csv":
        return "languages"
    if not rows:
        return None
    cols = {k.lower() for k in rows[0]}
    if "company name" in cols or "title" in cols and "started on" in cols:
        return "positions"
    if "school name" in cols or "degree name" in cols:
        return "education"
    if "headline" in cols or "industry" in cols or "first name" in cols:
        return "profile"
    if cols == {"name"} or "skill" in cols:
        return "skills"
    return None


def parse_linkedin(path: Path, lang: IcerialLang = "tr") -> ParseOutput:
    tables: dict[str, list[dict[str, str]]] = {}
    warnings: list[str] = []

    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            for entry in zf.entries:
                if not entry.clean_name.lower().endswith(".csv"):
                    continue
                base = Path(entry.clean_name).name.lower()
                if base not in ("profile.csv", "positions.csv", "education.csv", "skills.csv", "certifications.csv", "languages.csv"):
                    continue
                rows = _parse_csv_rows(zf.read_bytes(entry))
                kind = _detect_linkedin_table(entry.clean_name, rows)
                if kind and rows:
                    tables[kind] = rows
    else:
        rows = _parse_csv_rows(sec.read_regular_file_bytes(path))
        kind = _detect_linkedin_table(path.name, rows)
        if kind and rows:
            tables[kind] = rows

    if not tables:
        raise sec.ImporterError("LinkedIn CSV tabloları (Profile, Positions, Education, Skills) bulunamadı")

    profile = tables.get("profile", [])
    positions = tables.get("positions", [])
    education = tables.get("education", [])
    skills = tables.get("skills", [])
    certs = tables.get("certifications", [])
    langs = tables.get("languages", [])

    lines: list[str] = []
    if profile:
        p0 = profile[0]
        lines.append("## Profile" if lang == "en" else "## Profil")
        for field_name in ("Headline", "Industry", "Geo Location", "Summary"):
            if p0.get(field_name):
                lines.append(f"- **{field_name}:** {p0[field_name]}")
        lines.append("")

    if positions:
        lines.append("## Experience" if lang == "en" else "## Deneyimler")
        for pos in positions[:40]:
            title = pos.get("Title") or pos.get("Position") or "-"
            company = pos.get("Company Name") or pos.get("Company") or "-"
            start = pos.get("Started On") or ""
            end = pos.get("Finished On") or ("Present" if lang == "en" else "Devam")
            span = f" ({start} – {end})" if start else ""
            lines.append(f"- **{title}** — {company}{span}")
        lines.append("")

    if education:
        lines.append("## Education" if lang == "en" else "## Eğitim")
        for edu in education[:20]:
            school = edu.get("School Name") or "-"
            degree = edu.get("Degree Name") or ""
            start = edu.get("Start Date") or ""
            end = edu.get("End Date") or ""
            span = f" ({start}–{end})" if (start or end) else ""
            deg_str = f" — {degree}" if degree else ""
            lines.append(f"- **{school}**{deg_str}{span}")
        lines.append("")

    skill_names: list[str] = []
    seen_skills: set[str] = set()
    for sk in skills:
        val = sk.get("Name") or sk.get("Skill") or next(iter(sk.values()), "")
        if val and val.casefold() not in seen_skills:
            seen_skills.add(val.casefold())
            skill_names.append(val)
    if skill_names:
        lines.append("## Skills" if lang == "en" else "## Beceriler")
        lines.append(", ".join(skill_names[:80]))
        lines.append("")

    if certs:
        lines.append("## Certifications" if lang == "en" else "## Sertifikalar")
        for cert in certs[:20]:
            cname = cert.get("Name") or "-"
            auth = cert.get("Authority") or ""
            lines.append(f"- {cname}" + (f" ({auth})" if auth else ""))
        lines.append("")

    if langs:
        lines.append("## Languages" if lang == "en" else "## Diller")
        for lg in langs[:15]:
            lname = lg.get("Name") or "-"
            prof = lg.get("Proficiency") or ""
            lines.append(f"- {lname}" + (f" — {prof}" if prof else ""))
        lines.append("")

    total = len(profile) + len(positions) + len(education) + len(skill_names) + len(certs) + len(langs)
    return ParseOutput(
        source_id="linkedin",
        sensitivity="E3",
        target_dir="03-kaynaklar",
        item_count=total,
        stats={
            "profile_rows": len(profile),
            "positions": len(positions),
            "education": len(education),
            "skills": len(skill_names),
        },
        warnings=warnings,
        markdown_body="\n".join(lines).strip(),
    )


# ---------------------------------------------------------------------------
# 4. Telegram Desktop (`result.json` — E4, varsayılan Saved Messages + istatistik)
# ---------------------------------------------------------------------------

def _flatten_telegram_text(raw: Any) -> str:
    if isinstance(raw, str):
        return sec.clean_text(raw, max_len=2048)
    if isinstance(raw, list):
        parts: list[str] = []
        for seg in raw:
            if isinstance(seg, str):
                parts.append(seg)
            elif isinstance(seg, dict) and isinstance(seg.get("text"), str):
                parts.append(seg["text"])
        return sec.clean_text("".join(parts), max_len=2048)
    return ""


def _is_saved_messages_chat(chat: dict[str, Any]) -> bool:
    ctype = str(chat.get("type") or "").lower()
    if ctype == "saved_messages":
        return True
    name = sec.clean_inline(str(chat.get("name") or ""), max_len=120).casefold()
    return name in ("saved messages", "kayıtlı mesajlar", "kayitli mesajlar")


def parse_telegram(
    path: Path,
    lang: IcerialLang = "tr",
    *,
    selected_chat: str | None = None,
    include_messages: bool = False,
) -> ParseOutput:
    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            candidates = [e for e in zf.entries if e.clean_name.lower().endswith(".json")]
            candidates.sort(key=lambda e: (0 if Path(e.clean_name).name.lower() == "result.json" else 1, e.clean_name.lower()))
            if not candidates:
                raise sec.ImporterError("ZIP içinde Telegram result.json bulunamadı")
            raw_bytes = zf.read_bytes(candidates[0])
    else:
        raw_bytes = sec.read_regular_file_bytes(path)

    doc = _load_json_safe(raw_bytes)
    if not isinstance(doc, dict):
        raise sec.ImporterError("Telegram result.json geçersiz biçimde")

    chats_list: list[dict[str, Any]] = []
    if isinstance(doc.get("chats"), dict) and isinstance(doc["chats"].get("list"), list):
        chats_list = [c for c in doc["chats"]["list"] if isinstance(c, dict)]
    elif isinstance(doc.get("messages"), list):
        chats_list = [doc]
    else:
        raise sec.ImporterError("Telegram JSON içinde 'chats.list' veya 'messages' alanı bulunamadı")

    if not chats_list:
        raise sec.ImporterError("Telegram dışa aktarımında sohbet bulunamadı")

    available_chats: list[OptionItem] = []
    chat_by_key: dict[str, dict[str, Any]] = {}
    for idx, ch in enumerate(chats_list):
        cid = str(ch.get("id") if ch.get("id") is not None else idx)
        cname = sec.clean_inline(str(ch.get("name") or ("Saved Messages" if _is_saved_messages_chat(ch) else f"Chat #{idx + 1}")), max_len=100)
        msgs = ch.get("messages") if isinstance(ch.get("messages"), list) else []
        msg_count = sum(1 for m in msgs if isinstance(m, dict) and m.get("type", "message") == "message")
        available_chats.append(OptionItem(id=cid, label=cname, count=msg_count))
        chat_by_key[cid] = ch
        chat_by_key[cname.casefold()] = ch

    target_chat: dict[str, Any] | None = None
    warnings: list[str] = []
    if selected_chat and selected_chat.strip():
        key = selected_chat.strip()
        target_chat = chat_by_key.get(key) or chat_by_key.get(key.casefold())
        if target_chat is None:
            raise sec.ImporterError("Seçilen Telegram sohbeti bulunamadı")
    else:
        # Varsayılan: yalnız Kayıtlı Mesajlar (Saved Messages), yoksa tek sohbet dışa aktarımı.
        for ch in chats_list:
            if _is_saved_messages_chat(ch):
                target_chat = ch
                break
        if target_chat is None:
            if len(chats_list) == 1:
                target_chat = chats_list[0]
            else:
                if include_messages:
                    raise sec.ImporterError(
                        "Kayıtlı Mesajlar bulunamadı; mesaj alıntısı için önce tek bir sohbet seçmelisin"
                        if lang == "tr"
                        else "Saved Messages not found; pick a single chat before including message excerpts"
                    )
                target_chat = chats_list[0]
                warnings.append(
                    "Kayıtlı Mesajlar bulunamadı; ilk sohbet yalnız istatistik olarak özetlendi. İstersen sohbet seçebilirsin."
                    if lang == "tr"
                    else "Saved Messages not found; first chat summarized as statistics only. You can pick another chat."
                )

    chat_name = sec.clean_inline(str(target_chat.get("name") or ("Saved Messages" if _is_saved_messages_chat(target_chat) else "Chat")), max_len=100)
    raw_msgs = target_chat.get("messages") if isinstance(target_chat.get("messages"), list) else []

    msg_count = 0
    service_count = 0
    media_count = 0
    senders: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    hashtags: Counter[str] = Counter()
    months: Counter[str] = Counter()
    days: list[str] = []
    excerpts: list[tuple[str, str]] = []

    for m in raw_msgs[:MAX_JSON_ITEMS]:
        if not isinstance(m, dict):
            continue
        if m.get("type", "message") != "message":
            service_count += 1
            continue
        msg_count += 1
        sender = sec.clean_inline(str(m.get("from") or ""), max_len=80)
        if sender:
            senders[sender] += 1
        if m.get("media_type") or m.get("photo") or m.get("file"):
            media_count += 1
        day = _parse_iso_day(str(m.get("date") or ""))
        if day:
            days.append(day)
            months[day[:7]] += 1
        txt = _flatten_telegram_text(m.get("text"))
        if txt:
            for u in _URL_RE.findall(txt):
                h = _extract_host(u)
                if h:
                    domains[h] += 1
            for tag in _HASHTAG_RE.findall(txt):
                hashtags[f"#{tag.lower()}"] += 1
            if include_messages:
                excerpts.append((day or "", sec.clean_inline(txt, max_len=MAX_EXCERPT_CHARS)))

    date_span = f"{min(days)} → {max(days)}" if days else ("Bilinmiyor" if lang == "tr" else "Unknown")
    lines: list[str] = []
    if lang == "en":
        lines.extend([
            "> Privacy: Strictly **E4** (`ozel/`, `allow_external_ai: false`). Default mode exports metadata & statistics only.",
            "",
            "## Summary",
            f"- Selected chat: **{chat_name}**",
            f"- Messages: **{msg_count}** (service notices skipped: {service_count})",
            f"- Media attachments referenced: **{media_count}**",
            f"- Date range: **{date_span}**",
            f"- Mode: **{'Statistics + Excerpt (opt-in)' if include_messages else 'Statistics only (default)'}**",
        ])
    else:
        lines.extend([
            "> Gizlilik: Kesin **E4** (`ozel/`, `allow_external_ai: false`). Varsayılan kipte mesaj gövdesi değil yalnız istatistik yazılır.",
            "",
            "## Özet",
            f"- Seçilen sohbet: **{chat_name}**",
            f"- Mesaj sayısı: **{msg_count}** (sistem bildirimi: {service_count})",
            f"- Medya kaydı: **{media_count}**",
            f"- Tarih aralığı: **{date_span}**",
            f"- Kip: **{'İstatistik + seçili alıntı (açık onaylı)' if include_messages else 'Yalnız istatistik (varsayılan)'}**",
        ])

    if domains:
        lines.append("")
        lines.append("## Shared Domains" if lang == "en" else "## Paylaşılan Alan Adları")
        for dom, cnt in domains.most_common(15):
            lines.append(f"- `{dom}` — {cnt}")

    if hashtags:
        lines.append("")
        lines.append("## Hashtags" if lang == "en" else "## Etiketler")
        lines.append(", ".join(f"`{t}` ({c})" for t, c in hashtags.most_common(15)))

    if months:
        lines.append("")
        lines.append("## Monthly Activity" if lang == "en" else "## Aylık Dağılım")
        for ym, cnt in sorted(months.items(), reverse=True)[:12]:
            lines.append(f"- `{ym}`: {cnt}")

    if include_messages and excerpts:
        lines.append("")
        lines.append("## Recent Excerpts (E4)" if lang == "en" else "## Son Alıntılar (E4)")
        for d, snippet in excerpts[-MAX_EXCERPT_ITEMS:]:
            prefix = f"[{d}] " if d else ""
            lines.append(f"- {prefix}{snippet}")

    return ParseOutput(
        source_id="telegram",
        sensitivity="E4",
        target_dir="ozel",
        item_count=msg_count,
        stats={
            "messages": msg_count,
            "chats_total": len(available_chats),
            "media": media_count,
            "unique_domains": len(domains),
        },
        warnings=warnings,
        available_chats=available_chats[:100],
        markdown_body="\n".join(lines),
    )


# ---------------------------------------------------------------------------
# 5. WhatsApp Sohbet Metni (`.txt` / `.zip` — E4, 3. kişi süzgeci + istatistik)
# ---------------------------------------------------------------------------

def _is_media_omitted(body: str) -> bool:
    low = body.strip().lstrip("\u200e\u200f").lower()
    return any(pat in low for pat in _MEDIA_OMITTED_PATTERNS)


def parse_whatsapp(
    path: Path,
    lang: IcerialLang = "tr",
    *,
    selected_sender: str | None = None,
    include_messages: bool = False,
) -> ParseOutput:
    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            txt_entries = [e for e in zf.entries if e.clean_name.lower().endswith(".txt")]
            txt_entries.sort(key=lambda e: (0 if "chat" in e.clean_name.lower() else 1, e.clean_name.lower()))
            if not txt_entries:
                raise sec.ImporterError("ZIP içinde WhatsApp sohbet .txt dosyası bulunamadı")
            raw_bytes = zf.read_bytes(txt_entries[0])
    else:
        raw_bytes = sec.read_regular_file_bytes(path)

    text = sec.decode_bytes_safe(raw_bytes)
    lines_in = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    parsed_msgs: list[tuple[str | None, str, str]] = []  # (iso_day, sender, body)
    system_count = 0

    for raw_line in lines_in:
        # WhatsApp iOS/Android satır başında LRM/RLM (\u200e/\u200f) ve BOM bırakabilir
        line = raw_line.lstrip("\ufeff\u200e\u200f")
        matched = None
        for pat in _WA_PATTERNS:
            m = pat.match(line)
            if m:
                matched = m
                break
        if matched is not None:
            iso_day = matched.group("date")  # ham; sıra tüm dosyaya bakılarak aşağıda çözülür
            rest = matched.group("rest")
            if ": " in rest:
                sender_raw, body_raw = rest.split(": ", 1)
                sender = sec.clean_inline(sender_raw, max_len=100)
                body = sec.clean_text(body_raw, max_len=2048)
                if sender:
                    parsed_msgs.append((iso_day, sender, body))
                    continue
            system_count += 1
        elif parsed_msgs and line.strip():
            prev_day, prev_sender, prev_body = parsed_msgs[-1]
            extra = sec.clean_text(line, max_len=1024)
            if extra and len(prev_body) < 2048:
                parsed_msgs[-1] = (prev_day, prev_sender, (prev_body + "\n" + extra)[:2048])

    if not parsed_msgs:
        raise sec.ImporterError("WhatsApp sohbet satırı tanınamadı (boş veya desteklenmeyen biçim)")
    slash_order = _wa_slash_order(d for d, _, _ in parsed_msgs if d)
    parsed_msgs = [(_parse_wa_date(d, slash_order) if d else None, snd, bd) for d, snd, bd in parsed_msgs]

    sender_counts = Counter(s for _, s, _ in parsed_msgs)
    available_senders = [
        OptionItem(id=name, label=name, count=cnt)
        for name, cnt in sender_counts.most_common(50)
    ]

    chosen_sender: str | None = None
    if selected_sender and selected_sender.strip():
        target_cf = sec.clean_inline(selected_sender, max_len=100).casefold()
        for name in sender_counts:
            if name.casefold() == target_cf:
                chosen_sender = name
                break
        if chosen_sender is None:
            raise sec.ImporterError("Seçilen gönderici adı sohbette bulunamadı")

    if include_messages and chosen_sender is None:
        raise sec.ImporterError(
            "Üçüncü kişi gizliliği nedeniyle mesaj metni yalnız kendi gönderici adın seçildiğinde dahil edilebilir"
        )

    warnings: list[str] = []
    if chosen_sender is None:
        warnings.append(
            "Üçüncü kişi gizliliği: Kendi gönderici adını seçmediğin için yalnız genel mesaj istatistiği gösteriliyor."
            if lang == "tr"
            else "Third-party privacy: Pick your own sender name to filter out third-party messages; showing aggregate counts only."
        )
        active_msgs = parsed_msgs
        excluded_third_party = 0
    else:
        active_msgs = [m for m in parsed_msgs if m[1] == chosen_sender]
        excluded_third_party = len(parsed_msgs) - len(active_msgs)

    days: list[str] = []
    months: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    media_count = 0
    excerpts: list[tuple[str, str]] = []

    for iso_day, _sender, body in active_msgs:
        if iso_day:
            days.append(iso_day)
            months[iso_day[:7]] += 1
        if _is_media_omitted(body):
            media_count += 1
            continue
        if chosen_sender is not None:
            for u in _URL_RE.findall(body):
                h = _extract_host(u)
                if h:
                    domains[h] += 1
            if include_messages and body.strip():
                excerpts.append((iso_day or "", sec.clean_inline(body, max_len=MAX_EXCERPT_CHARS)))

    date_span = f"{min(days)} → {max(days)}" if days else ("Bilinmiyor" if lang == "tr" else "Unknown")
    lines_out: list[str] = []
    if lang == "en":
        lines_out.extend([
            "> Privacy: Strictly **E4** (`ozel/`, `allow_external_ai: false`). Third-party messages are never extracted.",
            "",
            "## Summary",
            f"- Selected own sender: **{chosen_sender or '(none selected — stats only)'}**",
            f"- Included messages: **{len(active_msgs)}**",
            f"- Excluded third-party messages: **{excluded_third_party}**",
            f"- System notices skipped: **{system_count}**",
            f"- Media placeholders: **{media_count}**",
            f"- Date range: **{date_span}**",
            f"- Mode: **{'Own excerpts + stats (opt-in)' if include_messages else 'Statistics only (default)'}**",
        ])
    else:
        lines_out.extend([
            "> Gizlilik: Kesin **E4** (`ozel/`, `allow_external_ai: false`). Üçüncü kişi mesaj içerikleri asla çıkarılmaz.",
            "",
            "## Özet",
            f"- Seçilen kendi gönderici adın: **{chosen_sender or '(seçilmedi — yalnız istatistik)'}**",
            f"- İşlenen mesaj sayısı: **{len(active_msgs)}**",
            f"- Hariç tutulan 3. kişi mesajları: **{excluded_third_party}**",
            f"- Sistem bildirimi: **{system_count}**",
            f"- Medya yer tutucu: **{media_count}**",
            f"- Tarih aralığı: **{date_span}**",
            f"- Kip: **{'İstatistik + kendi satırların (açık onaylı)' if include_messages else 'Yalnız istatistik (varsayılan)'}**",
        ])

    if domains:
        lines_out.append("")
        lines_out.append("## Shared Domains (Own Messages)" if lang == "en" else "## Paylaşılan Alan Adları (Kendi Mesajların)")
        for dom, cnt in domains.most_common(15):
            lines_out.append(f"- `{dom}` — {cnt}")

    if months:
        lines_out.append("")
        lines_out.append("## Monthly Activity" if lang == "en" else "## Aylık Dağılım")
        for ym, cnt in sorted(months.items(), reverse=True)[:12]:
            lines_out.append(f"- `{ym}`: {cnt}")

    if include_messages and excerpts:
        lines_out.append("")
        lines_out.append("## Own Message Excerpts (E4)" if lang == "en" else "## Kendi Mesaj Alıntıların (E4)")
        for d, snippet in excerpts[-MAX_EXCERPT_ITEMS:]:
            prefix = f"[{d}] " if d else ""
            lines_out.append(f"- {prefix}{snippet}")

    return ParseOutput(
        source_id="whatsapp",
        sensitivity="E4",
        target_dir="ozel",
        item_count=len(active_msgs),
        stats={
            "total_messages": len(parsed_msgs),
            "included_messages": len(active_msgs),
            "excluded_third_party": excluded_third_party,
            "system_notices": system_count,
            "senders": len(available_senders),
        },
        warnings=warnings,
        available_senders=available_senders,
        markdown_body="\n".join(lines_out),
    )


# ---------------------------------------------------------------------------
# 6. Kalan 8 kaynak (yalnız güvenli doğrulama + ham arşiv katalog özeti)
# ---------------------------------------------------------------------------

def parse_raw_archive_metadata(
    path: Path,
    source_id: str,
    *,
    sensitivity: sec.Sensitivity,
    target_dir: Literal["03-kaynaklar", "ozel"],
    lang: IcerialLang = "tr",
) -> ParseOutput:
    """v0.4'te otomatik ayrıştırıcısı olmayan 8 kaynak için zip güvenlik taraması ve katalog meta özeti."""
    ext_counts: Counter[str] = Counter()
    file_count = 1
    uncompressed_total = path.stat().st_size
    if _is_zip_file(path):
        with sec.SafeZipArchive(path) as zf:
            file_count = len(zf.entries)
            uncompressed_total = sum(max(0, e.info.file_size) for e in zf.entries)
            for e in zf.entries:
                ext = Path(e.clean_name).suffix.lower() or "(none)"
                ext_counts[ext] += 1
    else:
        ext_counts[path.suffix.lower() or "(none)"] = 1

    lines: list[str] = []
    if lang == "en":
        lines.extend([
            "## Archived Export Metadata",
            "- Purrdesk can't read this source's contents yet; the raw export is safely stored outside your vault with a SHA-256 manifest.",
            f"- Files inside export: **{file_count}**",
            f"- Uncompressed size: **{uncompressed_total} bytes**",
        ])
    else:
        lines.extend([
            "## Arşivlenen Dışa Aktarım Üst Verisi",
            "- Purrdesk bu kaynağın içini henüz okuyamıyor; ham dosya SHA-256 manifestiyle vault dışındaki ham-veri klasörüne kaydedilir.",
            f"- Arşivdeki dosya sayısı: **{file_count}**",
            f"- Açılmış toplam boyut: **{uncompressed_total} bayt**",
        ])

    if ext_counts:
        lines.append("")
        lines.append("## File Extensions" if lang == "en" else "## Dosya Uzantıları")
        for ext, cnt in ext_counts.most_common(12):
            lines.append(f"- `{ext}`: {cnt}")

    return ParseOutput(
        source_id=source_id,
        sensitivity=sensitivity,
        target_dir=target_dir,
        item_count=file_count,
        stats={
            "files": file_count,
            "uncompressed_bytes": uncompressed_total,
        },
        warnings=[
            "Bu kaynak için yalnız ham dosya saklanır ve dosya listesi özetlenir; içeriği henüz okunmaz."
            if lang == "tr"
            else "For this source the raw file is stored and its file list summarised; the contents aren't read yet."
        ],
        markdown_body="\n".join(lines),
    )


def render_vault_markdown(
    *,
    source_id: str,
    source_name: str,
    sensitivity: sec.Sensitivity,
    content_sha256: str,
    import_key: str,
    raw_archive_hint: str,
    body: str,
    lang: IcerialLang = "tr",
    today: str | None = None,
) -> str:
    """Vault'a yazılacak temiz özet notunu (E3/E4, `allow_external_ai: false`) üretir."""
    day = today or datetime.date.today().isoformat()
    note_type = "ozel-not" if sensitivity == "E4" else "kaynak"
    title = (
        f"# Imported Data: {source_name}"
        if lang == "en"
        else f"# İçe Aktarılan Veri: {source_name}"
    )
    meta_line = (
        f"- Source: `{source_id}` · SHA-256: `{content_sha256[:16]}` · Raw archive (outside vault): `{raw_archive_hint}`"
        if lang == "en"
        else f"- Kaynak: `{source_id}` · SHA-256: `{content_sha256[:16]}` · Ham arşiv (vault dışı): `{raw_archive_hint}`"
    )
    return "\n".join([
        "---",
        f"type: {note_type}",
        "tags: [kaynak, icerial]",
        "status: extracted",
        f"sensitivity: {sensitivity}",
        "allow_external_ai: false",
        f"source_id: {source_id}",
        f"import_sha256: {content_sha256}",
        f"import_key: {import_key}",
        f'guncelleme: "{day}"',
        "---",
        title,
        "",
        meta_line,
        "",
        body.strip(),
        "",
    ])
