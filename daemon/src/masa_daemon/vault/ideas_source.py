"""Vault fikir okuyucusu (v0.3 madde 14): salt-okunur ayrıştırıcı, açık izin kapısı ve artımlı önbellek.

Kaynaklar:
- Açık izin listesindeki yollar (`[ideas] sources`, varsayılan: `inbox.md`, `02-notlar/Proje fikirleri.md`).
- `02-notlar/*.md` altında frontmatter'ında `type: fikir` ya da etiketlerinde tam `fikir` geçen notlar.

Güvenlik:
- `ozel/`, `.depolar/`, symlink, junction, hardlink, ADS, 8.3 kısa ad ve vault dışı yollar ASLA okunmaz (`gate.is_closed`
  + `gate.read_note_bytes(..., vault_root=...)`).
- Ortak E4/frontmatter kapısı (`gate.evaluate_bytes`) fail-closed korunur. Yalnız açık izin listesindeki yollar için
  frontmatter yoksa (`no_open_fence`) ya da geçerli YAML'da `sensitivity` eksik ve E4 geçmiyorsa okuma istisnası uygulanır.
  Herhangi bir E4 işareti (`sensitivity: E4`, `gizlilik: E4`, `tags: [e4]` vb.), bozuk YAML veya bare CR yine reddedilir.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import gate

LOG = logging.getLogger("masa.vault.ideas")

DEFAULT_IDEA_SOURCES: tuple[str, ...] = ("inbox.md", "02-notlar/Proje fikirleri.md")
TITLE_MAX = 120
NOTE_MAX = 2000
CATEGORY_MAX = 160
FILE_MAX = 160
MAX_IDEA_FILE_BYTES = 262_144  # 256 KiB üst sınır (büyük dosya koruması; güvenli UTF-8 kırpımı)
MAX_NOTE_FILES = 600
MAX_ITEMS_PER_FILE = 300
MAX_VAULT_IDEAS = 500
RECHECK_EVERY = 5  # tur: imza değişmese de periyodik yeniden doğrulama (E2->E4 kaçmasın)

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_HEADING_NUM = re.compile(r"^\d+[.)]\s+(?=\S)")
_FENCE = re.compile(r"^\s*(```+|~~~+)")
_LIST_ITEM = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
_CHECKBOX = re.compile(r"^\[([ xX])\]\s+(.*)$")
_BOLD_SPLIT = re.compile(r"^\*\*(.+?)\*\*\s*(?:[:—–-]\s*(.*))?$")
_BOLD_INNER_COLON = re.compile(r"^\*\*(.+?)[:—–]\*\*\s*(.*)$")
_PLAIN_COLON = re.compile(r"^([^:\n]{2,100}?)(?<!https)(?<!http):\s+(.+)$")
_PLAIN_DASH = re.compile(r"^([^—–\n]{2,100}?)\s+[—–]\s+(.+)$")
_INBOX_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}):(\d{2}))?(?:\s*[-·:–—]?\s*(.*))?$")
_WIKILINK = re.compile(r"\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)\s]+\)")
_MD_INLINE = re.compile(r"(\*\*|__|~~|`)")
_TAG_FIKIR = re.compile(r"(?<![\w-])fikir(?![\w-])")
_DONE_HEADING = ("hayata gecen", "aktif projeye", "plana alinan", "plana alindi")
_DROP_HEADING = ("birakilan", "birakildi", "vazgecilen")


def fold_tr(text: str) -> str:
    """Türkçe büyük/küçük harf duyarsız katlama (İ/I/ı/i, aksan/birleşik nokta, NFKC)."""
    s = unicodedata.normalize("NFKC", text)
    s = s.replace("İ", "i").replace("I", "ı").casefold().replace("\u0307", "").replace("ı", "i")
    return s


def fold_ascii(text: str) -> str:
    """Başlık durumu eşlemesi için aksansız Türkçe katlama."""
    return fold_tr(text).translate(str.maketrans({"ç": "c", "ğ": "g", "ö": "o", "ş": "s", "ü": "u"}))


def dedup_key(title: str) -> str:
    """Yinelenen fikir birleştirme anahtarı: Türkçe katlanmış, noktalama/boşluk sadeleştirilmiş."""
    folded = fold_tr(title)
    cleaned = re.sub(r"[^\w]+", " ", folded, flags=re.UNICODE).strip()
    return " ".join(cleaned.split())


def _digest(text: str) -> str:
    return hashlib.sha1(fold_tr(text).encode("utf-8")).hexdigest()[:12]


def _note_origin(stem_fold: str, item_key: str | None = None) -> str:
    if item_key is None:
        return f"not:{stem_fold}" if len(stem_fold) <= 70 else f"not:{stem_fold[:55]}:{_digest(stem_fold)}"
    return f"not:{stem_fold[:50]}:{_digest(item_key)}"


def _clean_inline(text: str) -> str:
    text = _CTRL.sub(" ", text)
    text = _WIKILINK.sub(lambda m: (m.group(2) or m.group(1)).strip(), text)
    text = _MD_LINK.sub(r"\1", text)
    text = _MD_INLINE.sub("", text)
    return " ".join(text.split())


def _clip(text: str, cap: int) -> str:
    text = " ".join(_CTRL.sub(" ", text).split())
    return text if len(text) <= cap else text[: cap - 1].rstrip() + "…"


def _clip_note(text: str, cap: int = NOTE_MAX) -> str:
    lines = [" ".join(_CTRL.sub(" ", ln).split()) for ln in text.replace("\r\n", "\n").replace("\r", "\n").splitlines()]
    joined = "\n".join(ln for ln in lines if ln).strip()
    return joined if len(joined) <= cap else joined[: cap - 1].rstrip() + "…"


def _normalize_rel(rel: str) -> str | None:
    if not isinstance(rel, str) or not rel.strip():
        return None
    cleaned = rel.replace("\\", "/").strip()
    if cleaned.startswith("/") or ":" in cleaned or "\x00" in cleaned:
        return None
    parts = cleaned.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    if any(gate.fold_part(p) in gate.CLOSED_DIRS for p in parts):
        return None
    return "/".join(parts)


def _is_inbox_rel(rel: str) -> bool:
    return rel.casefold() == "inbox.md" or rel.rsplit("/", 1)[-1].casefold() == "inbox.md"


def _evaluate_for_ideas(raw: bytes, *, allowlisted: bool) -> tuple[bool, str, str, dict[str, str]]:
    """Ortak E4 kapısı. Döner: `(ok, fm_block, body, fields)`.

    Fail-closed korunur:
    - Normal notlar yalnız `gate.evaluate_bytes(raw).visible` True ise geçer.
    - Yalnız açık izin listeli yollar (`inbox.md`, `02-notlar/Proje fikirleri.md` veya `masa.local.toml`)
      frontmatter yoksa (`no_open_fence`) ya da geçerli YAML'da `sensitivity` eksik ve E4 içermiyorsa okunur.
    """
    res = gate.evaluate_bytes(raw, limit=MAX_IDEA_FILE_BYTES)
    text = gate.decode_note_bytes(raw, limit=MAX_IDEA_FILE_BYTES)
    if text is None:
        return False, "", "", {}
    truncated = len(raw) > MAX_IDEA_FILE_BYTES
    if res.visible:
        body = res.body
        if truncated and "\n" in body:
            body = body.rsplit("\n", 1)[0]
        _, fm_block, _, _ = gate._split_frontmatter(text)
        return True, fm_block, body, dict(res.fields)
    if not allowlisted:
        return False, "", "", {}
    if res.reason == "no_open_fence":
        body = text.lstrip("\ufeff")
        if truncated and "\n" in body:
            body = body.rsplit("\n", 1)[0]
        return True, "", body, {}
    if res.yaml_ok and res.reason == "missing_sensitivity":
        _, fm_block, body, err = gate._split_frontmatter(text)
        if err is not None:
            return False, "", "", {}
        raw_clean = gate.clean_text(fm_block)
        if gate._E4_TOKEN.search(raw_clean) or "sensitivity" in raw_clean:
            return False, "", "", {}
        if truncated and "\n" in body:
            body = body.rsplit("\n", 1)[0]
        return True, fm_block, body, dict(res.fields)
    return False, "", "", {}


def _frontmatter_matches_idea(fm_block: str, fields: dict[str, str]) -> bool:
    """Frontmatter'da `type: fikir` ya da `tags` içinde tam kelime `fikir` var mı?"""
    typ = fields.get("type", "")
    if typ and fold_tr(typ.strip()) == "fikir":
        return True
    tags_inline = re.search(r"^\s*tags\s*:\s*(.*)$", fm_block, re.M)
    tag_block = re.search(r"^\s*tags\s*:\s*\n((?:\s+-\s*.*\n?)+)", fm_block + "\n", re.M)
    tag_text = (tags_inline.group(1) if tags_inline else "") + "\n" + (tag_block.group(1) if tag_block else "")
    return bool(_TAG_FIKIR.search(fold_tr(tag_text)))


def _heading_category(stack: list[tuple[int, str]], fallback: str) -> str:
    subs = [title for lvl, title in stack if lvl >= 2]
    if subs:
        return _clip(" / ".join(subs), CATEGORY_MAX)
    if stack:
        return _clip(stack[-1][1], CATEGORY_MAX)
    return _clip(fallback, CATEGORY_MAX)


def _heading_status(stack: list[tuple[int, str]]) -> str:
    joined = fold_ascii(" ".join(title for _, title in stack))
    if any(k in joined for k in _DONE_HEADING):
        return "plana_alindi"
    if any(k in joined for k in _DROP_HEADING):
        return "birakildi"
    return "demleniyor"


def _parse_date_ms(part: str, fallback_ms: int) -> tuple[int, str]:
    m = _INBOX_DATE.match(part.strip())
    if not m:
        return fallback_ms, part.strip()
    try:
        yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hr = int(m.group(4)) if m.group(4) else 12
        mn = int(m.group(5)) if m.group(5) else 0
        dt = datetime(yr, mo, dy, hr, mn, tzinfo=timezone.utc)
        ts = int(dt.timestamp() * 1000)
    except ValueError:
        return fallback_ms, part.strip()
    return ts, (m.group(6) or "").strip()


def _split_item_title_note(raw_body: str) -> tuple[str, str]:
    """Madde satırını `(başlık, not)` ikilisine ayırır (`**Başlık:** not`, `**Başlık**: not`, `Başlık: not`)."""
    body = raw_body.strip()
    m = _BOLD_INNER_COLON.match(body)
    if m:
        title = _clip(_clean_inline(m.group(1)).rstrip(":—–- "), TITLE_MAX)
        note = _clip_note(_clean_inline(m.group(2))) if m.group(2).strip() else ""
        if title:
            return title, note
    m = _BOLD_SPLIT.match(body)
    if m:
        title = _clip(_clean_inline(m.group(1)).rstrip(":—–- "), TITLE_MAX)
        rest = (m.group(2) or "").strip()
        note = _clip_note(_clean_inline(rest)) if rest else ""
        if title:
            return title, note
    clean = _clean_inline(body)
    m = _PLAIN_COLON.match(clean) or _PLAIN_DASH.match(clean)
    if m:
        title = _clip(m.group(1).strip().rstrip(":—–- "), TITLE_MAX)
        note = _clip_note(m.group(2).strip())
        if title:
            return title, note
    title = _clip(clean, TITLE_MAX)
    note = _clip_note(clean) if len(clean) > TITLE_MAX else ""
    return title, note


def parse_inbox_ideas(body: str, *, rel_path: str = "inbox.md", mtime_ms: int = 0) -> list[dict[str, Any]]:
    """`inbox.md` madde satırlarının tamamını (fikir kelimesi şartı olmadan) gelen kutusu/fikir olarak ayrıştırır."""
    ts_default = mtime_ms if mtime_ms > 0 else int(time.time() * 1000)
    rel_clean = _clip(rel_path, FILE_MAX)
    out: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""

    for raw in body.splitlines():
        fm = _FENCE.match(raw)
        if fm:
            ch = fm.group(1)[0]
            if not in_fence:
                in_fence, fence_char = True, ch
            elif ch == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        hm = _HEADING.match(raw)
        if hm:
            lvl = len(hm.group(1))
            htext = _clean_inline(hm.group(2).rstrip("#").strip())
            htext = _HEADING_NUM.sub("", htext).strip() or htext
            if htext:
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                stack.append((lvl, htext))
            continue
        lm = _LIST_ITEM.match(raw)
        if not lm:
            continue
        item_raw = lm.group(2).strip()
        status = "demleniyor"
        cb = _CHECKBOX.match(item_raw)
        if cb:
            if cb.group(1) in ("x", "X"):
                status = "plana_alindi"
            item_raw = cb.group(2).strip()
        if not item_raw:
            continue
        parts = [p.strip() for p in item_raw.split("·") if p.strip()]
        ts = ts_default
        if parts:
            ts, rest0 = _parse_date_ms(parts[0], ts_default)
            if rest0 != parts[0]:
                if rest0:
                    parts[0] = rest0
                else:
                    parts = parts[1:]
        clean_parts = [_clean_inline(p) for p in parts if _clean_inline(p)]
        if not clean_parts:
            clean_all = _clean_inline(item_raw)
            if not clean_all:
                continue
            title = _clip(clean_all, TITLE_MAX)
            note = _clip_note(clean_all) if len(clean_all) > TITLE_MAX else ""
        elif len(clean_parts) == 1:
            title, note = _split_item_title_note(clean_parts[0])
        else:
            joined = " · ".join(clean_parts[:2])
            title = _clip(joined, TITLE_MAX)
            full_clean = _clean_inline(" · ".join(clean_parts))
            if len(clean_parts) > 2:
                note = _clip_note(" · ".join(clean_parts[2:]))
            elif len(joined) > TITLE_MAX:
                note = _clip_note(full_clean)
            else:
                note = ""
        if not title:
            continue
        subs = [t for lvl, t in stack if lvl >= 2]
        category = _clip(" / ".join(["Gelen kutusu", *subs]) if subs else "Gelen kutusu", CATEGORY_MAX)
        out.append({
            "origin": f"inbox:{_digest(item_raw)}",
            "title": title,
            "note": note,
            "status": status,
            "source": "vault_inbox",
            "file": rel_clean,
            "category": category,
            "created_at": ts,
            "updated_at": ts,
        })
        if len(out) >= MAX_ITEMS_PER_FILE:
            break
    return out


def parse_note_ideas(body: str, *, name: str, rel_path: str, mtime_ms: int = 0) -> list[dict[str, Any]]:
    """Yapılandırılmış nottan her alt maddeyi ayrı fikir olarak ayrıştırır (başlık hiyerarşisi kategori olur).

    Notun içinde hiç madde yoksa, notun kendisi tek fikir olarak döner (tekil fikir notu geriye uyumluluğu).
    """
    ts = mtime_ms if mtime_ms > 0 else int(time.time() * 1000)
    rel_clean = _clip(rel_path, FILE_MAX)
    stem_fold = fold_tr(name)
    out: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    h1_title = ""
    first_para = ""
    pending_group: tuple[int, str] | None = None  # girintili alt maddeler için grup etiketi

    for raw in body.splitlines():
        fm = _FENCE.match(raw)
        if fm:
            ch = fm.group(1)[0]
            if not in_fence:
                in_fence, fence_char = True, ch
            elif ch == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        hm = _HEADING.match(raw)
        if hm:
            lvl = len(hm.group(1))
            htext = _clean_inline(hm.group(2).rstrip("#").strip())
            if lvl == 1 and not h1_title and htext:
                h1_title = htext
            htext = _HEADING_NUM.sub("", htext).strip() or htext
            if htext:
                while stack and stack[-1][0] >= lvl:
                    stack.pop()
                stack.append((lvl, htext))
                pending_group = None
            continue
        lm = _LIST_ITEM.match(raw)
        if lm:
            indent = len(lm.group(1).expandtabs(2))
            item_raw = lm.group(2).strip()
            cb = _CHECKBOX.match(item_raw)
            checked = False
            if cb:
                checked = cb.group(1) in ("x", "X")
                item_raw = cb.group(2).strip()
            if not item_raw:
                continue
            # Üst grup etiketi (ör. "- Oyunlar:" ardından girintili alt maddeler)
            if indent == 0 and item_raw.endswith(":") and not _BOLD_INNER_COLON.match(item_raw):
                grp = _clean_inline(item_raw.rstrip(":"))
                if grp and len(grp) <= 80:
                    pending_group = (indent, grp)
                    continue
            if indent > 0 and pending_group is None and out:
                # Önceki fikrin girintili alt notu
                extra = _clean_inline(item_raw)
                if extra:
                    prev = out[-1]
                    prev["note"] = _clip_note(f"{prev['note']}\n• {extra}" if prev["note"] else f"• {extra}")
                continue
            if indent == 0:
                pending_group = None
            title, note = _split_item_title_note(item_raw)
            if not title:
                continue
            cat = _heading_category(stack, name)
            if pending_group is not None and indent > pending_group[0]:
                cat = _clip(f"{cat} / {pending_group[1]}" if cat else pending_group[1], CATEGORY_MAX)
            status = "plana_alindi" if checked else _heading_status(stack)
            out.append({
                "origin": _note_origin(stem_fold, title + "|" + item_raw),
                "title": title,
                "note": note,
                "status": status,
                "source": "vault_not",
                "file": rel_clean,
                "category": cat,
                "created_at": ts,
                "updated_at": ts,
            })
            if len(out) >= MAX_ITEMS_PER_FILE:
                break
            continue
        stripped = raw.strip()
        if not first_para and stripped and not stripped.startswith((">", "---", "***", "___", "|")):
            first_para = _clean_inline(stripped)

    if not out:
        fallback_title = _clip(name, TITLE_MAX)
        if fallback_title:
            out.append({
                "origin": _note_origin(stem_fold),
                "title": fallback_title,
                "note": _clip_note(first_para, 400) if first_para else "",
                "status": "demleniyor",
                "source": "vault_not",
                "file": rel_clean,
                "category": _clip(h1_title or name, CATEGORY_MAX),
                "created_at": ts,
                "updated_at": ts,
            })
    return out


def _read_single_idea_file(
    vault_root: Path,
    path: Path,
    rel_path: str,
    *,
    allowlisted: bool,
    mtime_ms: int,
) -> list[dict[str, Any]]:
    if gate.is_closed(vault_root, path):
        return []
    try:
        raw = gate.read_note_bytes(path, limit=MAX_IDEA_FILE_BYTES, vault_root=vault_root)
    except OSError:
        return []
    ok, fm_block, body, fields = _evaluate_for_ideas(raw, allowlisted=allowlisted)
    if not ok:
        return []
    if not allowlisted and not _frontmatter_matches_idea(fm_block, fields):
        return []
    if _is_inbox_rel(rel_path):
        return parse_inbox_ideas(body, rel_path=rel_path, mtime_ms=mtime_ms)
    return parse_note_ideas(body, name=path.stem, rel_path=rel_path, mtime_ms=mtime_ms)


def _safe_lstat(path: Path) -> tuple[os.stat_result, tuple[int | None, ...]] | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
        return None
    sig = gate.stat_sig(st, path)
    if sig[4] != 1 or sig[5] or sig[6]:  # hardlink / reparse / symlink reddi
        return None
    return st, sig


def _discover_targets(
    vault_root: Path,
    allowlist: tuple[str, ...],
) -> list[tuple[Path, str, bool, os.stat_result, tuple[int | None, ...]]]:
    """Taranacak (yol, göreli_yol, izin_listeli_mi, stat, imza) listesini sırayla üretir."""
    if not os.path.lexists(vault_root):
        return []
    try:
        st_root = os.lstat(vault_root)
    except OSError:
        return []
    if stat.S_ISLNK(st_root.st_mode) or (getattr(st_root, "st_file_attributes", 0) & gate._REPARSE) or not stat.S_ISDIR(st_root.st_mode):
        return []

    targets: list[tuple[Path, str, bool, os.stat_result, tuple[int | None, ...]]] = []
    seen_rel: set[str] = set()

    for raw_rel in allowlist:
        norm = _normalize_rel(raw_rel)
        if not norm:
            continue
        key = fold_tr(norm)
        if key in seen_rel:
            continue
        p = vault_root.joinpath(*norm.split("/"))
        if gate.is_closed(vault_root, p):
            continue
        info = _safe_lstat(p)
        if info is None:
            continue
        seen_rel.add(key)
        targets.append((p, norm, True, info[0], info[1]))

    notes_dir = vault_root / "02-notlar"
    if os.path.lexists(notes_dir) and not gate.is_closed(vault_root, notes_dir) and notes_dir.is_dir():
        try:
            with os.scandir(notes_dir) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            entries = []
        count = 0
        for entry in entries:
            if count >= MAX_NOTE_FILES:
                break
            if not entry.name.casefold().endswith(".md"):
                continue
            count += 1
            rel = f"02-notlar/{entry.name}"
            key = fold_tr(rel)
            if key in seen_rel:
                continue
            p = notes_dir / entry.name
            if gate.is_closed(vault_root, p):
                continue
            info = _safe_lstat(p)
            if info is None:
                continue
            seen_rel.add(key)
            targets.append((p, rel, False, info[0], info[1]))

    return targets


def scan_vault_ideas(
    vault_root: Path,
    allowlist: tuple[str, ...] = DEFAULT_IDEA_SOURCES,
) -> list[dict[str, Any]]:
    """Tek seferlik tam vault fikir taraması (salt okunur)."""
    out: list[dict[str, Any]] = []
    for path, rel, allowlisted, st, _sig in _discover_targets(vault_root, allowlist):
        mtime_ms = int(st.st_mtime_ns // 1_000_000)
        out.extend(_read_single_idea_file(vault_root, path, rel, allowlisted=allowlisted, mtime_ms=mtime_ms))
        if len(out) >= MAX_VAULT_IDEAS:
            break
    return out[:MAX_VAULT_IDEAS]


class VaultIdeasIndex:
    """Artımlı, iş parçacığı güvenli vault fikir önbelleği (Poller her turda tazeler)."""

    def __init__(self, vault_root: Path, allowlist: tuple[str, ...] = DEFAULT_IDEA_SOURCES) -> None:
        self.root = vault_root
        self.allowlist = tuple(allowlist)
        self._lock = threading.RLock()
        self._sigs: dict[Path, tuple[int | None, ...]] = {}
        self._by_file: dict[Path, list[dict[str, Any]]] = {}
        self._order: list[Path] = []
        self._items: list[dict[str, Any]] = []
        self._turn = 0
        self._initialized = False

    def refresh(self) -> bool:
        """Değişen/eklenen/silinen dosyaları yeniden okur; türetilen liste değiştiyse True döner."""
        targets = _discover_targets(self.root, self.allowlist)
        with self._lock:
            self._turn += 1
            force = (self._turn % RECHECK_EVERY == 0) or not self._initialized
            prev_sigs = dict(self._sigs)
            prev_by_file = dict(self._by_file)

        new_sigs: dict[Path, tuple[int | None, ...]] = {}
        new_by_file: dict[Path, list[dict[str, Any]]] = {}
        new_order: list[Path] = []

        for path, rel, allowlisted, st, sig in targets:
            new_order.append(path)
            cacheable = None not in sig
            if not force and cacheable and prev_sigs.get(path) == sig and path in prev_by_file:
                new_sigs[path] = sig
                new_by_file[path] = prev_by_file[path]
                continue
            try:
                mtime_ms = int(st.st_mtime_ns // 1_000_000)
                parsed = _read_single_idea_file(self.root, path, rel, allowlisted=allowlisted, mtime_ms=mtime_ms)
                new_by_file[path] = parsed
                if cacheable:
                    new_sigs[path] = sig
            except Exception as e:  # fail-closed: eski içerik yayından kalkar
                LOG.warning("vault fikir dosyası okunamadı (%s)", type(e).__name__)
                new_by_file[path] = []

        flat: list[dict[str, Any]] = []
        for path in new_order:
            flat.extend(new_by_file.get(path, ()))
            if len(flat) >= MAX_VAULT_IDEAS:
                flat = flat[:MAX_VAULT_IDEAS]
                break

        with self._lock:
            changed = (not self._initialized) or (flat != self._items)
            self._sigs = new_sigs
            self._by_file = new_by_file
            self._order = new_order
            self._items = flat
            self._initialized = True
            return changed

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self._initialized:
                self.refresh()
            return [dict(x) for x in self._items]
