"""`<Ad> - devir.md` ve `<Ad> - kararlar.md` ayrıştırıcıları. Plan §4.7."""

import re

from .. import protocol as p

_ITEM = re.compile(r"^\s*[-*]\s+\*\*(.+?):?\*\*:?\s*(.*)$")
# İngilizce kurulumun kartları ve şablonu İngilizce başlık yazar.
_FIELDS = (
    ("aktif hedef", "active_goal"), ("son yapılan adım", "last_step"),
    ("sıradaki adım", "next_step"), ("açık soru", "open_question"),
    ("active goal", "active_goal"), ("last step", "last_step"),
    ("next step", "next_step"), ("open question", "open_question"),
)
NEXT_STEP = tuple(prefix for prefix, key in _FIELDS if key == "next_step")
FIELD_MAX = 2000
RAW_LINES = 20
RAW_MAX = 4000
DECISIONS = 5


def _body(text: str) -> list[str]:
    # Yalnız \n'de bölünür (yazan edits gibi): splitlines Word/webden yapışan U+2028 ve \x0b'de de böler, düzenleme kutusuna
    # satırın başı gelir, kaydedince görünmeyen devamı silinirdi.
    lines = [x.rstrip("\r") for x in text.lstrip("﻿").split("\n")]
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return lines[i + 1:]
    return lines


def parse_handoff(text: str) -> p.Handoff:
    """Kalın başlıklı maddeleri alır; hiçbiri tutmazsa ham ilk 20 satır."""
    found: dict[str, str] = {}
    for line in _body(text):
        m = _ITEM.match(line)
        if not m:
            continue
        title = m.group(1).strip().lower()
        for prefix, key in _FIELDS:
            if title.startswith(prefix) and key not in found:
                found[key] = m.group(2).strip()[:FIELD_MAX]
    if found:
        return p.Handoff(**found)
    raw = "\n".join(_body(text)[:RAW_LINES]).strip()[:RAW_MAX]
    return p.Handoff(raw=raw or None)


def parse_decisions(text: str) -> list[str]:
    """Son 5 `##` başlığı (dosya sırasıyla; yeni karar sonda)."""
    heads = [m.group(1).strip() for m in re.finditer(r"^##\s+(.+?)\s*$", "\n".join(_body(text)), re.M)]
    return heads[-DECISIONS:]
