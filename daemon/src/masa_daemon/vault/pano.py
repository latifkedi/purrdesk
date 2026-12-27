"""Yönetim panosu: `Yönetim - devir.md` "Açık görevler" bölümü. Plan §4.7, biçim: docs/pano-bicimi.md.

Üç biçim okunur, her açık iş TEK görev olur (kısa başlık; ayrıntı `details` içine katlanır):
1. Tablo satırı `| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |` (P26).
2. Alıntı girdisi `> **24.11 08:10 (şef, Masa):** metin` ve altındaki `>   - alt madde` satırları. Durum yalnız
   ters tırnaklı belirteçten (`çalışıyor`, `sırada`, `… bekliyor`) ya da büyük harf/kalın kapanıştan (BİTTİ, MÜHÜR,
   İPTAL, **bitti**, "açık ajan YOK") okunur; en son kapanıştan sonra açık belirteç yoksa girdi kapalıdır.
3. Kısa madde `- [durum] Proje · başlık · 24.11 08:10` ve altında girintili ayrıntı satırları.
"bitti…", "iptal", "birleşti" gibi kapalı işler atılır; 24 saatten eski "çalışıyor" "bayat" olarak işaretlenir.
Hücre içindeki kaçışlı `\\|` ve `[[a|b]]` bağlantısındaki `|` hücre ayırıcı sayılmaz.
"""

import hashlib
import re
import time
import unicodedata
from datetime import datetime

from .. import protocol as p
from .cards import _closed_target, _fold

TITLE_MAX = 110
CELL_MAX = 300
STATUS_MAX = 40
DETAIL_LINE_MAX = 1500
DETAIL_LINES_MAX = 30
STALE_RUNNING_MS = 24 * 60 * 60 * 1000
PRIVATE_MARK = "(gizli yol)"
NOTE_PROJECT_FALLBACK = "Yönetim"  # proje adı yazmayan şef girdisi panonun kendi projesine düşer
# Durum başı ASCII'ye katlanır (BİTTİ / İptal / ÇALIŞIYOR de tanınsın); kapalı sözcük tam sözcük olmalı
# ("tamamlanıyor" açık iştir, "tamam" değil).
_CLOSED_RE = re.compile(r"^(?:bitti|iptal|birlesti|tamam|kapandi|done|muhur\w*)(?![a-z0-9])(?!\s+degil)")
# Durumun ortasındaki kapanış ("birleştirme bitti: …", "(P) BİTTİ: …") yalnız açık sözcük yoksa sayılır.
_CLOSED_ANY = re.compile(r"(?<![a-z0-9])(?:bitti|iptal|birlesti|tamamlandi|kapandi|done|muhurlendi)(?![a-z0-9])(?!\s+degil)")
_OPEN_ANY = re.compile(r"(?<![a-z0-9])(?:calisiyor|bekliyor|sirada|yarim|yarida|hata)(?![a-z0-9])")
_OPEN_TOKEN = re.compile(r"^(?:calisiyor|sirada|bekliyor|test bekliyor|yarim|yarida|hata|durdu|beklemede)(?![a-z0-9])|bekliyor$")
_RUNNING = ("calisiyor",)
_ASCII = str.maketrans("İIıÇçĞğÖöŞşÜü", "iiiccggoossuu")
_DATE_RE = re.compile(r"^\s*~?(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?")  # "~": tarihsiz maddeye bölümden verilen taban
_DM_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?(?:\s+(\d{1,2})[:.](\d{2}))?(?!\d)")

_QUOTE_PREFIX = re.compile(r"^\s*(?:>\s?)+")
_NOTE_HEAD = re.compile(r"^\*\*\s*(\d{1,2}\.\d{1,2}(?:\.\d{4})?(?:\s+\d{1,2}[:.]\d{2})?)(?!\d)(.*?)\*\*(.*)$")
_SHORT_ITEM = re.compile(r"^ ?[-*]\s+\[(?!\[)([^\]]*)\](?!\])\s*(.*)$")
_WIKILINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
_HASH = re.compile(r"(?<![\w/.-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![\w/-])")
_LEAD_ACTOR = re.compile(r"^\((?:şef|sef|Şef)[^)]*\)\s*")
_CUT = re.compile(r"\.\s|;\s|\s·\s|\s—\s|\s\|\s")
_BACKTICK = re.compile(r"`([^`\n]{1,80})`")
_BOLD = re.compile(r"\*\*([^*\n]{1,80})\*\*")
_UPPER_CLOSED = re.compile(r"(?<!\w)(?:BİTTİ|BITTI|MÜHÜR|MUHUR|İPTAL|IPTAL|BİRLEŞTİ|BIRLESTI|KAPANDI)(?!\w)")
_NO_AGENT = re.compile(r"acik ajan yok")
_PRIVATE_PATH = re.compile(r"(?:^|[^\w.])(?:ozel|özel|\.depolar)[\\/]", re.I)


def project_key(name: str) -> str:
    """Pano "Proje" hücresi -> kart adı anahtarı: `[[..|takma ad]]` soyulur, parantez içi ek atılır,
    NFKC + casefold. Hücre metni yayına girmez; yayınlanan ad eşleşen kartın kanonik adıdır."""
    name = name.strip()
    if name.startswith("[[") and name.endswith("]]"):
        name = name[2:-2].split("|", 1)[0]
    return _fold(name.split("(", 1)[0])


def split_row(line: str) -> list[str]:
    """Markdown tablo satırını hücrelere böler: `\\|` kaçışı ve `[[..|..]]` içindeki `|` ayırıcı değildir."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells: list[str] = []
    buf: list[str] = []
    depth = 0
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body) and body[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if body.startswith("[[", i):
            depth += 1
            buf.append("[[")
            i += 2
            continue
        if body.startswith("]]", i) and depth > 0:
            depth -= 1
            buf.append("]]")
            i += 2
            continue
        if ch == "|" and depth == 0:
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _fold_tr(text: str) -> str:
    return text.translate(_ASCII).casefold()


def _status_head(status: str) -> str:
    return _fold_tr(re.sub(r"[`*_~]", "", status)).strip()


def is_closed(status: str) -> bool:
    head = _status_head(status)
    if _CLOSED_RE.match(head):
        return True
    return _OPEN_ANY.search(head) is None and _CLOSED_ANY.search(head) is not None


def _date_ms(tarih: str) -> int | None:
    m = _DATE_RE.match(tarih)
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    try:
        return int(datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0)).timestamp() * 1000)
    except ValueError:
        return None


def normalize_status(status: str, tarih: str, now_ms: int) -> str:
    head = _status_head(status)
    if any(head.startswith(w) for w in _RUNNING):
        started = _date_ms(tarih)
        if started is not None and now_ms - started > STALE_RUNNING_MS:
            return "bayat"
    return status


def _names_private(text: str) -> bool:
    """`ozel/` ya da `.depolar/` yolu geçiyor mu (bağlantı hedefi ve ayrışık yazılmış "ö" dahil)?"""
    return _PRIVATE_PATH.search(unicodedata.normalize("NFC", text)) is not None


def _public(text: str) -> str:
    """Kapalı klasöre giden bağlantı etiketiyle birlikte, düz yol ise satırın kalanıyla atılır (boşluklu ad sızmasın)."""
    if not _names_private(text):
        return text
    text = _WIKILINK.sub(lambda m: PRIVATE_MARK if _closed_target(m.group(1)) else m.group(0),
                         unicodedata.normalize("NFC", text))
    m = _PRIVATE_PATH.search(text)
    return text if m is None else f"{text[:m.start()].rstrip()} {PRIVATE_MARK}".strip()


def _clean(text: str) -> str:
    """Görüntü metni: wikilink takma adı, kalın/ters tırnak işaretleri soyulur, boşluk tekilleşir."""
    text = _WIKILINK.sub(lambda m: (m.group(2) or m.group(1)).strip(), text)
    text = re.sub(r"[*`]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _paren_depth(s: str) -> int:
    depth = 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
    return depth


def _unclosed_paren(s: str) -> int | None:
    """Kapanmamış en dıştaki "(" konumu; hepsi kapalıysa None."""
    stack: list[int] = []
    for i, ch in enumerate(s):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            stack.pop()
    return stack[0] if stack else None


def short_text(text: str, limit: int = TITLE_MAX) -> tuple[str, bool]:
    """(kısa başlık, kısaltıldı mı): öndeki "(şef…)" eki ve commit kimlikleri atılır, ilk cümlede kesilir."""
    full = _clean(text)
    t = _LEAD_ACTOR.sub("", full)
    t = _HASH.sub("", t)
    t = re.sub(r"\(\s*[,;·]?\s*\)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    for m in _CUT.finditer(t):
        if m.start() >= 12 and _paren_depth(t[: m.start()]) == 0:  # parantez içindeki ". " başlığı kesmez
            t = t[: m.start()]
            break
    if len(t) > limit:
        t = t[: limit - 1].rstrip()
        open_at = _unclosed_paren(t)
        if open_at is not None and open_at >= 12:  # "… (birleştirici-4" yerine parantezden önce kes
            t = t[:open_at].rstrip()
        t += "…"
    t = t.strip(" .,:;·-") or full[:limit]
    return t, t != full


def _iso_from_dm(head: str, now_ms: int) -> str | None:
    """"24.11 08:10" -> "2026-11-24 08:10" (yıl yazılmamışsa şimdiki yıl; 2 günden ilerideyse geçen yıl)."""
    m = _DM_RE.match(head)
    if not m:
        return None
    d, mo, y, hh, mm = m.groups()
    now = datetime.fromtimestamp(now_ms / 1000)
    year = int(y) if y else now.year
    try:
        dt = datetime(year, int(mo), int(d), int(hh or 0), int(mm or 0))
        if not y and (dt - now).total_seconds() > 2 * 86400:
            dt = dt.replace(year=year - 1)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d %H:%M") if hh else dt.strftime("%Y-%m-%d")


def _note_status(raw: str) -> tuple[str | None, bool]:
    """(açık durum, belirteç var mı). Kapanıştan sonra açık belirteç yoksa durum None (kapalı)."""
    marks: list[tuple[int, bool, str]] = []  # (konum, açık mı, metin)
    for m in _BACKTICK.finditer(raw):
        f = _status_head(m.group(1))
        if _OPEN_TOKEN.search(f):
            marks.append((m.start(), True, m.group(1).strip()))
        elif _CLOSED_RE.match(f):
            marks.append((m.start(), False, ""))
    for m in _BOLD.finditer(raw):
        if _CLOSED_RE.match(_status_head(m.group(1))):
            marks.append((m.start(), False, ""))
    marks += [(m.start(), False, "") for m in _UPPER_CLOSED.finditer(raw)]
    marks += [(m.start(), False, "") for m in _NO_AGENT.finditer(_fold_tr(raw))]  # katlama uzunluğu korur
    if not marks:
        return None, False
    marks.sort(key=lambda x: x[0])
    last_closed = max((pos for pos, is_open, _ in marks if not is_open), default=-1)
    opens = [text for pos, is_open, text in marks if is_open and pos > last_closed]
    if not opens:
        return None, True
    running = next((t for t in opens if _status_head(t).startswith(_RUNNING)), None)
    return (running or opens[-1])[:STATUS_MAX], True


def _details(lines: list[str]) -> list[str]:
    # ozel/ ve .depolar/ yolu geçen satır yayınlanmaz; ham metne bakılır (temizlik bağlantı hedefini siler, etiketi kalırdı)
    out = [_clean(x)[:DETAIL_LINE_MAX] for x in lines if not _names_private(x)]
    out = [x for x in out if x and not _names_private(x)]
    if len(out) > DETAIL_LINES_MAX:
        rest = len(out) - DETAIL_LINES_MAX + 1
        out = out[: DETAIL_LINES_MAX - 1] + [f"… (+{rest} satır)"]
    return out


class _Entry:
    __slots__ = ("kind", "started", "project", "text", "status", "children")

    def __init__(self, kind: str, started: str | None, project: str, text: str, status: str | None):
        self.kind, self.started, self.project, self.text, self.status = kind, started, project, text, status
        self.children: list[str] = []


def _note_entry(qs: str, now: int) -> _Entry | None:
    m = _NOTE_HEAD.match(qs)
    if not m:
        return None
    when, head_rest, line_rest = m.groups()
    cand = ""
    paren = re.search(r"\(([^)]*)\)", head_rest)
    if paren:
        parts = [x.strip() for x in re.split(r"[,;]", paren.group(1))]
        if parts and _fold_tr(parts[0]).startswith("sef"):
            parts = parts[1:]
        cand = ", ".join(x for x in parts if x)
        head_rest = head_rest[: paren.start()] + head_rest[paren.end():]
    text = f"{head_rest.strip().strip(':').strip()} {line_rest.strip().lstrip(':').strip()}".strip()
    entry = _Entry("note", _iso_from_dm(when, now), cand or NOTE_PROJECT_FALLBACK, text, None)
    entry.children.append(qs)  # durum taraması için ham başlık satırı (ayrıntıya girmez, aşağıda ayıklanır)
    return entry


def _short_entry(status: str, rest: str, now: int) -> _Entry | None:
    st = status.strip()
    if st.lower() == "x" or is_closed(st):
        return None
    parts = [x.strip() for x in rest.split(" · ")]
    started = None
    if len(parts) >= 2:
        last = parts[-1]
        started = _iso_from_dm(last, now) or (last if _DATE_RE.match(last) else None)
        if started is None and re.fullmatch(r"\d{1,2}[:.]\d{2}", last):
            started = last
        if started is not None:
            parts = parts[:-1]
    project = parts[0] if len(parts) >= 2 else NOTE_PROJECT_FALLBACK
    title = " · ".join(parts[1:] if len(parts) >= 2 else parts)
    return _Entry("short", started, project, title, st or "açık")


def _finish(entry: _Entry | None, now: int, out: list[list[str] | _Entry]) -> None:
    if entry is None:
        return
    if entry.kind == "note":
        # Başlık satırı girdinin özetidir: kapanışla bitiyorsa alt maddeler ne derse desin kapalı.
        # Alt maddeler bağımsız alt işlerdir: biri açıksa girdi açıktır (D bitti, A çalışıyor -> çalışıyor).
        head_status, head_marked = _note_status(entry.children[0])
        subs = [_note_status(c) for c in entry.children[1:]]
        entry.children = entry.children[1:]
        if head_marked and head_status is None:
            return
        opens = [s for s, _ in subs if s is not None] + ([head_status] if head_status else [])
        if not opens:
            return  # kapalı ya da durum belirteci olmayan günlük notu
        entry.status = next((s for s in opens if _status_head(s).startswith(_RUNNING)), opens[0])
    out.append(entry)


def _parse_entries(sec: str, now: int) -> list[list[str] | _Entry]:
    """Bölümü dosya sırasıyla dolaşır: tablo satırları (ham hücreler) ve alıntı / kısa madde girdileri."""
    entries: list[list[str] | _Entry] = []
    cur: _Entry | None = None
    for raw in sec.split("\n"):  # splitlines değil: U+2028 geçen tablo satırı bölünür, görev panoda görünmezdi
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(">"):
            q = _QUOTE_PREFIX.sub("", line)
            qs = q.strip()
            if not qs:
                continue
            new = _note_entry(qs, now) if qs.startswith("**") else None
            if new is not None:
                _finish(cur, now, entries)
                cur = new
            elif cur is not None and cur.kind == "note":
                cur.children.append(qs)
            continue  # başlıksız alıntı (ya da alıntı içindeki tablo) görev değildir
        if stripped.startswith("|"):
            _finish(cur, now, entries)
            cur = None
            entries.append(split_row(stripped))
            continue
        sm = _SHORT_ITEM.match(line)
        if sm:
            _finish(cur, now, entries)
            cur = _short_entry(sm.group(1), sm.group(2), now)
            continue
        if line[:1] in (" ", "\t") and cur is not None and cur.kind == "short":
            cur.children.append(stripped)
            continue
        _finish(cur, now, entries)
        cur = None
    _finish(cur, now, entries)
    return entries



def parse_pano(text: str, now_ms: int | None = None) -> list[p.Task]:
    """"Açık görevler" bölümünü AÇIK görevlere çevirir: önce tablo satırları (kimlik edits.task_ids ile aynı),
    sonra alıntı ve kısa madde girdileri (yalnız okunur, `editable=False`)."""
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    tasks: list[p.Task] = []
    seen: dict[str, int] = {}
    items = _parse_entries(_section(text), now)
    # Tarihsiz kısa maddenin tabanı: bölümdeki en yeni tarihli girdi ("~" ile; arayüz eskiliği buna göre ölçer)
    dated = [x.started for x in items if isinstance(x, _Entry) and x.started and _DATE_RE.match(x.started)]
    dated += [x[0] for x in items if not isinstance(x, _Entry) and x and _DATE_RE.match(x[0])]
    base = "~" + max(d.lstrip("~").strip()[:10] for d in dated) if dated else None
    for item in items:
        if isinstance(item, _Entry):
            task = _entry_task(item, now, seen, base)
            if task is not None:
                tasks.append(task)
            continue
        cells = item
        if len(cells) < 6 or set(cells[0]) <= set("-: ") or cells[0].lower() == "tarih":
            continue
        tarih, proje, gorev, yol, model, durum = cells[:6]
        if is_closed(durum):
            continue
        digest = hashlib.sha1(f"{tarih}|{project_key(proje)}|{gorev}".encode()).hexdigest()[:10]  # ham hücre özete girmez
        n = seen[digest] = seen.get(digest, 0) + 1  # aynı satır iki kez geçerse kimlik çakışmasın
        title, cut = short_text(_public(gorev))
        yol = _public(yol)
        status = normalize_status(_public(durum), tarih, now)
        extra = [gorev] if cut else []
        if len(status) > STATUS_MAX:
            extra.append(f"Durum: {status}")
            status = short_text(status, STATUS_MAX)[0]
        if len(cells) > 6 and any(x.strip() for x in cells[6:]):
            extra.append(f"Sonuç: {' | '.join(cells[6:])}")
        tasks.append(p.Task(
            id=f"{digest}-{n}" if n > 1 else digest, project=proje, title=title,
            path=yol[:CELL_MAX] or None, model=model[:CELL_MAX] or None,
            status=status[:CELL_MAX], started=tarih or None, details=_details(extra)))
    return tasks


def _section(text: str) -> str:
    """cards.section gibi, ama başlık NFC karşılaştırılır (NFD yazılmış "Açık görevler" de bulunur; edits._heading
    ile tutarlı). Gövde olduğu gibi döner: tablo kimliği edits.task_ids ile aynı ham hücrelerden üretilir."""
    lines = [x + "\n" for x in text.split("\n")]
    for i, line in enumerate(lines):
        if re.match(r"^##\s+Açık görevler\s*$", unicodedata.normalize("NFC", line.rstrip("\r\n"))):
            body = []
            for rest in lines[i + 1:]:
                if re.match(r"^##\s", rest):
                    break
                body.append(rest)
            return "".join(body)
    return ""


def _entry_task(e: _Entry, now: int, seen: dict[str, int], base: str | None = None) -> p.Task | None:
    text = e.text
    status = _status_head(e.status or "")
    if status and _status_head(text).startswith(status):  # "`çalışıyor` 4 ajan …" -> "4 ajan …"
        text = re.sub(r"^[`*\s]*" + re.escape((e.status or "").strip()) + r"[`*]*[\s:,-]*", "", text, flags=re.I) or text
    title, cut = short_text(_public(text))
    if not title:
        return None
    digest = "n" + hashlib.sha1(f"{e.started}|{project_key(e.project)}|{e.text}".encode()).hexdigest()[:9]
    n = seen[digest] = seen.get(digest, 0) + 1
    extra = ([e.text] if cut else []) + [re.sub(r"^[-*]\s+", "", c) for c in e.children]
    return p.Task(
        id=f"{digest}-{n}" if n > 1 else digest, project=e.project[:CELL_MAX], title=title,
        status=normalize_status(e.status or "", e.started or "", now)[:CELL_MAX],
        started=e.started or (base if e.kind == "short" else None),
        details=_details(extra), editable=False)
