"""Vault proje kartları: keşif, frontmatter, "Şu an çalışan" satırları. Plan §4.7, K5.

Kimlik kartın YAML `id` alanıdır. Görünürlük, yol güvenliği ve frontmatter ayrıştırması tek ortak
kapıdan (`vault/gate.py`, PyYAML SafeLoader `compose`) gelir.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath

from .. import protocol as p
from .fs_safety import clean_text
from .gate import (
    CLOSED_DIRS,
    MAX_FM_BYTES,
    MAX_NOTE_BYTES,
    MAX_YAML_DEPTH,
    MAX_YAML_NODES,
    GateResult,
    evaluate_bytes,
    evaluate_file,
    evaluate_text,
    fold_part as _fold,
    is_closed,
    is_visible,
    parse_frontmatter,
    read_note,
    walk_projeler,
)
from .yaml_gate import _E4_TOKEN

MAX_FM_CHARS = MAX_FM_BYTES
STALE_AFTER = timedelta(hours=2)
DESCRIPTION_MAX = 400
_WIKILINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
_MDLINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_INVALID_PATH_CHARS = set('<>"|?*')
_STAMP = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})")

__all__ = [
    "CLOSED_DIRS",
    "Card",
    "GateResult",
    "MAX_FM_BYTES",
    "MAX_FM_CHARS",
    "MAX_NOTE_BYTES",
    "MAX_YAML_DEPTH",
    "MAX_YAML_NODES",
    "STALE_AFTER",
    "_fold",
    "evaluate_bytes",
    "evaluate_file",
    "evaluate_text",
    "is_closed",
    "is_card_path",
    "is_stale",
    "is_visible",
    "card_rel_path",
    "clean_description",
    "note_kind",
    "parse_card",
    "parse_frontmatter",
    "read_note",
    "resolve_card_folder",
    "section",
    "skip_reason",
    "to_project",
    "walk_notes",
]


def _plausible_abs_path(text: str) -> bool:
    """`klasör:` alanı gerçekten yol mu? (Yol sonrası açıklama içeren metin yol değildir.)"""
    rest = text
    for prefix in (r"\\?\UNC" + "\\", r"\\?" + "\\", r"\\." + "\\"):
        if rest.startswith(prefix):
            rest = rest[len(prefix):]
            break
    if len(rest) >= 2 and rest[1] == ":" and rest[0].isalpha():
        rest = rest[2:]
    if ":" in rest or any(ch in _INVALID_PATH_CHARS for ch in rest) or "\n" in rest or "\r" in rest:
        return False
    return "·" not in rest


def resolve_card_folder(raw: str | None, code_root: Path | None = None) -> Path | None:
    """Karttaki `klasör:` değerini mutlak Path'e çözer: mutlak yolu doğrudan kabul eder, göreli yolu `code_root`'a bağlar.

    Mutlak yol (UNC ve uzun yol öneki dahil) eskisi gibi kabul edilir (gizleme yönünde kaybolmasın); göreli çözümde
    UNC, sürücü, `..` kaçışı ve kapalı klasörler (`ozel`, `.depolar`) reddedilir (None).
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or "\x00" in text:
        return None
    p = Path(text)
    if p.is_absolute():
        return p if _plausible_abs_path(text) else None
    if code_root is None:
        return None
    pure = PureWindowsPath(text)
    if pure.is_absolute() or pure.drive or pure.root or ":" in text:
        return None
    parts = pure.parts
    if not parts or any(part in (".", "..") for part in parts):
        return None
    if any(_fold(part) in CLOSED_DIRS for part in parts):
        return None
    base_abs = os.path.abspath(str(code_root))
    cand_abs = os.path.abspath(str(code_root.joinpath(*parts)))
    base_norm = os.path.normcase(base_abs).rstrip("\\/") + os.sep
    if os.path.normcase(cand_abs) == os.path.normcase(base_abs) or not os.path.normcase(cand_abs).startswith(base_norm):
        return None
    return Path(cand_abs)


@dataclass(frozen=True)
class Card:
    id: str
    name: str
    status: str | None
    phase: str | None
    next_action: str | None
    folder: str | None
    updated: str | None
    workers: tuple[str, ...] = field(default=())
    description: str | None = None


def section(text: str, title: str) -> str:
    m = re.search(rf"^##\s+{re.escape(title)}\s*$", text, re.M)
    if not m:
        return ""
    rest = text[m.end():]
    n = re.search(r"^##\s", rest, re.M)
    return rest[: n.start()] if n else rest


def _closed_target(target: str) -> bool:
    """Bağlantı hedefi kapalı klasöre (`ozel`, `.depolar`) mi gidiyor? Öyleyse adı bile açıklamaya girmez."""
    return any(_fold(part) in CLOSED_DIRS for part in re.split(r"[\\/]", target) if part)


def _wikilink_text(m: re.Match[str]) -> str:
    if _closed_target(m.group(1) or ""):
        return ""
    return (m.group(2) or m.group(1) or "").strip()


def _mdlink_text(m: re.Match[str]) -> str:
    whole = m.group(0)
    target = whole[whole.rfind("](") + 2:-1]
    return "" if _closed_target(target) else m.group(1)


def clean_description(raw: str | None) -> str | None:
    """Markdown ve wikilink işaretlerini temizler, boşlukları sadeleştirir, en çok 400 karakter.

    Kapalı klasöre (`ozel`, `.depolar`) giden bağlantıların hedefi de etiketi de atılır."""
    if not raw:
        return None
    t = _HTML_COMMENT.sub(" ", raw)
    t = _WIKILINK.sub(_wikilink_text, t)
    t = _MDLINK.sub(_mdlink_text, t)
    t = re.sub(r"^\s{0,3}(?:#{1,6}|[-*+]|\d+[.)]|>)\s+", "", t, flags=re.M)
    t = re.sub(r"[`*~]|(?<!\w)_|_(?!\w)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return None
    if len(t) > DESCRIPTION_MAX:
        t = t[: DESCRIPTION_MAX - 1].rstrip() + "…"
    return t


def _first_paragraph(body: str) -> str:
    """`## Özet…` başlıklı ilk bölümün ilk paragrafı (tablo ve kod blokları atlanır)."""
    m = re.search(r"^##\s+Özet[^\n]*$", body, re.M)
    if not m:
        return ""
    rest = body[m.end():]
    n = re.search(r"^##\s", rest, re.M)
    rest = rest[: n.start()] if n else rest
    rest = re.sub(r"```.*?```", "", _HTML_COMMENT.sub("", rest), flags=re.S)
    for block in re.split(r"\n\s*\n", rest):
        lines = [ln for ln in block.strip().splitlines() if ln.strip()]
        if lines and not lines[0].lstrip().startswith(("|", "---", "#")):
            return "\n".join(lines)
    return ""


def parse_card(path: Path, text: str) -> Card | None:
    """Geçerli, görünür (E0-E3), `id` taşıyan `type: proje` kartı; aksi halde None."""
    res = evaluate_text(text)
    if not res.visible or res.fields.get("type") != "proje" or not res.card_id:
        return None
    workers = tuple(
        line.strip().removeprefix("- ")[:300]
        for line in section(res.body, "Şu an çalışan").split("\n")
        if line.strip() and not line.strip().startswith("<!--")
    )
    return Card(
        id=res.card_id,
        name=path.stem,
        status=res.fields.get("durum") or None,
        phase=res.fields.get("faz") or None,
        next_action=res.fields.get("sonraki_eylem") or None,
        folder=res.fields.get("klasör") or None,
        updated=res.fields.get("guncelleme") or None,
        workers=workers,
        description=(clean_description(res.fields.get("aciklama")) or clean_description(res.fields.get("ozet"))
                     or clean_description(_first_paragraph(res.body))),
    )


def skip_reason(path: Path, text: str | None, res: GateResult) -> str | None:
    """Proje kartı gibi duran ama listeye giremeyen dosyanın eksiği: SkippedCards alan adı; sayılmayacaksa None.

    Bilerek gizlenen (E4 geçen) ve türü başka olan notlar sayılmaz. Tek dosyalı biçimde (`projeler/<Ad>.md`)
    frontmatter'ı olmayan not sıradan not sayılır; klasör kartında (`projeler/<Ad>/<Ad>.md`) eksiktir."""
    if text is None or not is_card_path(path) or res.reason in ("yaml_missing", "read_error"):
        return None
    has_fm = text.lstrip("\ufeff").startswith("---")
    if has_fm and _E4_TOKEN.search(clean_text(text[:MAX_FM_BYTES].split("\n---", 1)[0])):
        return None
    if not has_fm:
        return "frontmatter" if _fold(path.parent.name) == _fold(path.stem) else None
    if not res.yaml_ok:
        return "frontmatter"
    kind = (res.fields.get("type") or "").strip()
    if kind not in ("", "proje"):
        return None
    if not res.visible:
        return "sensitivity"
    if not kind:
        return "type"
    return None if res.card_id else "id"


def is_stale(line: str, now: datetime) -> bool:
    """`YYYY-AA-GG SS:DD · ...` başlangıcı 2 saatten eskiyse bayat; saatsiz satır bayat sayılmaz."""
    m = _STAMP.match(line)
    if not m:
        return False
    try:
        return now - datetime(*map(int, m.groups())) > STALE_AFTER
    except ValueError:
        return False


CARD_PATH_MAX = 500  # kabuk obsidian.rs FILE_MAX ile aynı


def card_rel_path(root: Path, path: Path) -> str | None:
    """Kart dosyasının vault köküne göreli, "/" ayraçlı, uzantısız yolu; güvenli değilse None (fail-closed).

    Kabuk (obsidian.rs) aynı süzgeci ayrıca uygular; burada daemon tarafında: kök dışı/`..`, mutlak, sürücü, UNC,
    kapalı klasör (ozel/özel/.depolar, her derinlikte, sondaki nokta/boşlukla dahil), denetim karakteri, ters eğik
    çizgi ve iki nokta.
    """
    # Normalleştirme YOK (abspath Windows'ta sondaki noktayı siler: "a." başka klasöre çözülürdü); kök parça parça,
    # büyük/küçük harf duyarsız karşılaştırılır. Farklı sürücü/UNC kökte eşleşmez.
    full, base = PureWindowsPath(str(path)).parts, PureWindowsPath(str(root)).parts
    if len(full) <= len(base) or [x.casefold() for x in full[:len(base)]] != [x.casefold() for x in base]:
        return None
    parts = list(full[len(base):])
    if any(x in (".", "..") for x in parts) or not parts[-1].lower().endswith(".md") or len(parts[-1]) <= 3:
        return None
    parts[-1] = parts[-1][:-3]  # ".md"
    for part in parts:
        if (not part or part != part.strip() or part.endswith(".") or ":" in part or "/" in part
                or any(ord(c) < 32 or 0x7F <= ord(c) < 0xA0 for c in part) or _fold(part) in CLOSED_DIRS):
            return None
    out = "/".join(parts)
    return out if len(out) <= CARD_PATH_MAX else None


def to_project(card: Card, now: datetime, card_path: str | None = None) -> p.Project:
    return p.Project(
        id=card.id,
        name=card.name,
        status=card.status,
        phase=card.phase,
        next_action=card.next_action,
        folder=card.folder,
        updated=card.updated,
        workers=[p.WorkerLine(text=w, stale=is_stale(w, now)) for w in card.workers],
        description=card.description,
        card_path=card_path,
    )


def is_card_path(path: Path) -> bool:
    """Proje kartı yalnız `projeler/<Ad>/<Ad>.md` (klasör adıyla aynı ad) ya da eski tek dosya `projeler/<Ad>.md`.

    Ek not, şartname ve arsiv/ altı bu kurala uymaz: görünür proje olmaz. (Gizli/E4 izleme yine aday dosyaların
    hepsini kapsar: fail-closed.)"""
    if path.suffix.lower() != ".md" or " - " in path.stem:
        return False
    parent = path.parent
    return _fold(parent.name) == "projeler" or (
        _fold(parent.name) == _fold(path.stem) and _fold(parent.parent.name) == "projeler"
    )


def note_kind(path: Path) -> str:
    """'devir' | 'kararlar' | 'card' (aday) | '' (izlenmez). Ek notlar `<Ad> - <konu>.md`."""
    if path.suffix.lower() != ".md":
        return ""
    if " - " not in path.stem:
        return "card"
    return {"devir": "devir", "kararlar": "kararlar"}.get(path.stem.rsplit(" - ", 1)[1], "")


def walk_notes(vault_root: Path):
    """projeler/ altındaki izlenen notlar; kapalı klasörlere ve junction/symlink bağlantılara girmez."""
    for path in walk_projeler(vault_root):
        if note_kind(path):
            yield path
