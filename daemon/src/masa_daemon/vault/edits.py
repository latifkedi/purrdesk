"""P30: önerili yazmanın üç kullanımı (dönüşümler). Her biri metin → metin; yalnız hedef satırın içeriği değişir,
satır sonları ve diğer satırlar bayt bayt korunur. Hedef bulunamazsa EditError.

Eşleme okuyucularla AYNI kuralla yapılır (cards.parse_card, pano.parse_pano, devir.parse_handoff): arayüzde görünen
satır neyse yazılan satır odur.
"""

import hashlib
import re
import unicodedata
from datetime import datetime

from .cards import is_stale
from .devir import _ITEM, FIELD_MAX, NEXT_STEP
from .pano import is_closed, project_key, split_row
from .writer import EditError, body, ending, nfc, split_lines

WORKERS = "Şu an çalışan"
PANO = "Açık görevler"
STATUS_MAX = 100
NEXT_MAX = 2000
_H2 = re.compile(r"^##\s")


def _heading(line: str, title: str) -> bool:
    return re.fullmatch(rf"##\s+{re.escape(title)}\s*", nfc(body(line))) is not None


def _section(lines: list[str], title: str, *, unique: bool) -> tuple[int, int]:
    """Bölümün [başlık+1, son) aralığı. Yoksa ya da (unique) birden çoksa EditError."""
    heads = [i for i, line in enumerate(lines) if _heading(line, title)]
    if not heads:
        raise EditError("not_found", f"'{title}' bölümü yok")
    if unique and len(heads) > 1:
        raise EditError("bad_request", f"'{title}' bölümü dosyada birden çok kez var; elle düzeltin")
    start = heads[0] + 1
    end = next((j for j in range(start, len(lines)) if _H2.match(body(lines[j]))), len(lines))
    return start, end


_BIDI = frozenset("‪‫‬‭‮⁦⁧⁨⁩")  # görünüm yanıltan yön denetimleri


def _unbalanced_wikilink(value: str) -> bool:
    """Okuyucunun (split_row) bağlantı derinliği sayacıyla aynı: sonda açık '[[' kalırsa sonraki '|' hücreleri yutulur."""
    depth, i = 0, 0
    while i < len(value):
        if value.startswith("[[", i):
            depth += 1
            i += 2
        elif value.startswith("]]", i) and depth > 0:
            depth -= 1
            i += 2
        else:
            i += 1
    return depth != 0


def _one_line(value: str | None, limit: int, what: str) -> str:
    if value is None:
        raise EditError("bad_request", f"{what} boş olamaz")
    value = " ".join(nfc(value).split())  # satır sonu / sekme tek boşluğa: tablo ve madde bozulmasın
    if not value:
        raise EditError("bad_request", f"{what} boş olamaz")
    if any(unicodedata.category(c) == "Cc" or c in _BIDI for c in value):
        raise EditError("bad_request", f"{what} denetim ya da yön değiştirme karakteri içeremez")
    if _unbalanced_wikilink(value):
        raise EditError("bad_request", f"{what}: '[[' ile ']]' eşleşmiyor (tablo satırı bozulurdu)")
    if len(value) > limit:
        raise EditError("bad_request", f"{what} en çok {limit} karakter")
    return value


# --- (1) bayat "Şu an çalışan" satırını sil ---

def worker_text(line: str) -> str:
    return body(line).strip().removeprefix("- ")[:300]


def remove_worker(target: str | None, now: datetime | None = None):
    if not target:
        raise EditError("bad_request", "silinecek satır yok")
    want = nfc(target)

    def run(text: str) -> str:
        lines = split_lines(text)
        start, end = _section(lines, WORKERS, unique=True)
        for i in range(start, end):
            s = body(lines[i]).strip()
            if s and not s.startswith("<!--") and nfc(worker_text(lines[i])) == want:
                if not is_stale(worker_text(lines[i]), now or datetime.now()):
                    raise EditError("bad_request", "satır bayat değil (2 saatten yeni); çalışan bir oturumun olabilir")
                return "".join(lines[:i] + lines[i + 1:])
        raise EditError("not_found", "satır bulunamadı (dosyada değişmiş olabilir)")
    return run


# --- (2) görev panosunda satır durumunu değiştir ---

def cell_spans(line: str) -> list[tuple[int, int]]:
    """split_row ile aynı bölme; her hücrenin satır içindeki [baş, son) aralığı (kenar boşlukları dahil)."""
    b = len(line) - len(line.lstrip())
    e = len(line.rstrip())
    if line[b:e].startswith("|"):
        b += 1
    if line[b:e].endswith("|") and not line[b:e].endswith("\\|"):
        e -= 1
    spans: list[tuple[int, int]] = []
    start, depth, i = b, 0, b
    while i < e:
        if line[i] == "\\" and i + 1 < e and line[i + 1] == "|":
            i += 2
            continue
        if line.startswith("[[", i):
            depth += 1
            i += 2
            continue
        if line.startswith("]]", i) and depth > 0:
            depth -= 1
            i += 2
            continue
        if line[i] == "|" and depth == 0:
            spans.append((start, i))
            start = i + 1
        i += 1
    spans.append((start, e))
    return spans


def task_ids(text: str) -> list[tuple[int, str]]:
    """(satır no, görev kimliği): parse_pano ile aynı kimlik üretimi (kapalı satırlar sayılmaz)."""
    lines = split_lines(text)
    try:
        start, end = _section(lines, PANO, unique=False)
    except EditError:
        return []
    out: list[tuple[int, str]] = []
    seen: dict[str, int] = {}
    for i in range(start, end):
        line = body(lines[i]).strip()
        if not line.startswith("|"):
            continue
        cells = split_row(line)
        if len(cells) < 6 or set(cells[0]) <= set("-: ") or cells[0].lower() == "tarih":
            continue
        tarih, proje, gorev, _yol, _model, durum = cells[:6]
        if is_closed(durum):
            continue
        digest = hashlib.sha1(f"{tarih}|{project_key(proje)}|{gorev}".encode()).hexdigest()[:10]
        n = seen[digest] = seen.get(digest, 0) + 1
        out.append((i, f"{digest}-{n}" if n > 1 else digest))
    return out


def set_task_status(task_id: str | None, status: str | None):
    if not task_id:
        raise EditError("bad_request", "görev kimliği yok")
    value = _one_line(status, STATUS_MAX, "durum").replace("|", "\\|")

    def run(text: str) -> str:
        lines = split_lines(text)
        row = next((i for i, tid in task_ids(text) if tid == task_id), None)
        if row is None:
            raise EditError("not_found", "görev satırı bulunamadı (kapanmış ya da değişmiş olabilir)")
        line = body(lines[row])
        spans = cell_spans(line)
        if len(spans) < 6:
            raise EditError("not_found", "görev satırı bulunamadı")
        a, b = spans[5]
        lines[row] = line[:a] + f" {value} " + line[b:] + ending(lines[row])
        return "".join(lines)
    return run


# --- (3) proje devir notunda "Sıradaki Adım"ı düzenle ---

_ITEM_SPAN = re.compile(r"^(\s*[-*]\s+\*\*(.+?):?\*\*:?\s*)(.*)$")


def _body_start(lines: list[str]) -> int:
    """devir._body ile aynı: frontmatter varsa kapanışından sonraki satır."""
    first = body(lines[0]).lstrip("﻿") if lines else ""
    if first.strip() == "---":
        for i in range(1, len(lines)):
            if body(lines[i]).strip() == "---":
                return i + 1
    return 0


def set_next_step(value: str | None):
    new = _one_line(value, NEXT_MAX, "sıradaki adım")

    def run(text: str) -> str:
        lines = split_lines(text)
        for i in range(_body_start(lines), len(lines)):
            line = body(lines[i])
            m = _ITEM.match(line)
            if m and m.group(1).strip().lower().startswith(NEXT_STEP):
                span = _ITEM_SPAN.match(line)
                if span is None:  # _ITEM ile aynı biçim; olmaz ama güvenli
                    break
                if len(m.group(2).strip()) > FIELD_MAX:  # arayüz kesik gösterir; yazmak görünmeyen kuyruğu silerdi
                    raise EditError("bad_request", f"satır {FIELD_MAX} karakterden uzun ve ekranda tamamı görünmüyor; "
                                                   "sonu silinmesin diye yazılmadı, notu elle düzenleyin")
                head = span.group(1) if span.group(1)[-1:].isspace() else span.group(1) + " "
                lines[i] = head + new + ending(lines[i])
                return "".join(lines)
        raise EditError("not_found", "'Sıradaki Adım' satırı yok; notu elle düzenleyin")
    return run
