"""Ham frontmatter bayt/metin yedek tarayıcısı (fail-closed karartma katmanı).

Yalnız gizli, ayrıştırılamayan veya boyut aşan kartlarda `id` çakışma karartması ve
`klasör` yolu kapatması için O(N) yedek çıkarım yapar; hiçbir zaman görünürlük vermez.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .fs_safety import MAX_NOTE_BYTES, clean_text

MAX_FM_BYTES = 64_000  # BOM + açılış `---` + blok + kapanış `---` toplam UTF-8 bayt sınırı

_ID_KEYS = frozenset({"id"})
_FOLDER_KEYS = frozenset({"klasör", "klasor"})
_EMPTY_FOLDER_VALS = frozenset({"", "~", "null", "none", "yok", "-", "—"})
_BLOCK_SCALAR_HDR = re.compile(r"^[|>][+-]?\d*[+-]?$")


@dataclass(frozen=True)
class GateResult:
    visible: bool
    reason: str
    fields: dict[str, str]
    card_id: str | None
    all_ids: tuple[str, ...]
    body: str
    yaml_ok: bool
    all_folders: tuple[str, ...] = ()


def _hidden(
    reason: str,
    *,
    all_ids: tuple[str, ...] = (),
    body: str = "",
    fields: dict[str, str] | None = None,
    yaml_ok: bool = False,
    all_folders: tuple[str, ...] = (),
) -> GateResult:
    return GateResult(
        visible=False,
        reason=reason,
        fields=fields or {},
        card_id=None,
        all_ids=all_ids,
        body=body,
        yaml_ok=yaml_ok,
        all_folders=all_folders,
    )


def _strip_yaml_props(s: str) -> str:
    """Baştaki YAML etiket (!..., !<...>) ve çapa (&...) öneklerini O(N) taramayla soyar."""
    cur = s.lstrip(" \t")
    for _ in range(6):
        if cur.startswith("!<"):
            end = cur.find(">")
            if end == -1:
                break
            cur = cur[end + 1:].lstrip(" \t")
        elif cur.startswith(("!", "&")):
            i = 1
            n = len(cur)
            while i < n and cur[i] not in " \t,}]":
                i += 1
            cur = cur[i:].lstrip(" \t")
        else:
            break
    return cur


def _clean_fallback_val(raw: str) -> str:
    cur = _strip_yaml_props(raw)
    if not cur:
        return ""
    if cur[0] in ("'", '"'):
        q = cur[0]
        i = 1
        n = len(cur)
        buf: list[str] = []
        while i < n:
            ch = cur[i]
            if q == '"' and ch == "\\" and i + 1 < n:
                buf.append(cur[i + 1])
                i += 2
                continue
            if q == "'" and ch == "'" and i + 1 < n and cur[i + 1] == "'":
                buf.append("'")
                i += 2
                continue
            if ch == q:
                return "".join(buf).strip()
            buf.append(ch)
            i += 1
        return "".join(buf).strip()
    return re.split(r"[ \t]#", cur, maxsplit=1)[0].strip(" \t")


def _extract_fallback_fields(block: str, target_keys: frozenset[str]) -> tuple[str, ...]:
    """Yalnız gizli/ayrıştırılamayan/boyut aşan kartlarda `id` çakışması ve `klasör` kapatması için O(N) yedek çıkarım.
    Hiçbir zaman görünürlük vermez ve `card_id` olarak dönmez.
    """
    out: list[str] = []
    for line in re.split(r"\r\n|\r|\n", block):
        s = _strip_yaml_props(line)
        colon = s.find(":")
        if colon > 0:
            raw_k = s[:colon].strip(" \t")
            if len(raw_k) >= 2 and raw_k[0] == raw_k[-1] and raw_k[0] in ("'", '"'):
                raw_k = raw_k[1:-1]
            if clean_text(raw_k) in target_keys:
                val = _clean_fallback_val(s[colon + 1:])
                if val:
                    out.append(val)
        if "{" in line and ":" in line:
            i = 0
            n = len(line)
            while i < n:
                if line[i] in ("{", ","):
                    i += 1
                    start = i
                    in_q: str | None = None
                    while i < n:
                        c = line[i]
                        if in_q is not None:
                            if in_q == '"' and c == "\\" and i + 1 < n:
                                i += 2
                                continue
                            if c == in_q:
                                in_q = None
                        else:
                            if c in ("'", '"'):
                                in_q = c
                            elif c in (",", "}", "#"):
                                break
                        i += 1
                    seg = _strip_yaml_props(line[start:i])
                    sc = seg.find(":")
                    if sc > 0:
                        rk = seg[:sc].strip(" \t")
                        if len(rk) >= 2 and rk[0] == rk[-1] and rk[0] in ("'", '"'):
                            rk = rk[1:-1]
                        if clean_text(rk) in target_keys:
                            val = _clean_fallback_val(seg[sc + 1:])
                            if val:
                                out.append(val)
                    continue
                i += 1
    return tuple(out)


def _clean_folder_scalar_no_escape(raw: str) -> tuple[tuple[str, ...], bool]:
    """Gizli kartın `klasör` değerini yalnız GİZLEMEK için temizler: ters bölüyü korur, YAML kaçışı çözmez,
    tırnak ve satır içi yorumu temizler. Bozuk UTF-8 (`\\ufffd`), NUL veya alias/eşleme görürse uncertain=True."""
    cur = _strip_yaml_props(raw)
    if not cur:
        return (), False
    if cur[0] == '"':
        end = cur.find('"', 1)
        if end != -1:
            inner = cur[1:end].strip()
        else:
            inner = re.split(r"[ \t]+#", cur[1:], maxsplit=1)[0].strip().rstrip('"').strip()
        if "\ufffd" in inner or "\x00" in inner:
            return (), True
        if not inner:
            return (), False
        if "\\\\" in inner:
            un = inner.replace("\\\\", "\\")
            return (inner, un) if un != inner else (inner,), False
        return (inner,), False
    if cur[0] == "'":
        i = 1
        n = len(cur)
        buf: list[str] = []
        while i < n:
            ch = cur[i]
            if ch == "'" and i + 1 < n and cur[i + 1] == "'":
                buf.append("'")
                i += 2
                continue
            if ch == "'":
                break
            buf.append(ch)
            i += 1
        inner = "".join(buf).strip()
        if "\ufffd" in inner or "\x00" in inner:
            return (), True
        return ((inner,), False) if inner else ((), False)
    val = re.split(r"[ \t]+#", cur, maxsplit=1)[0].strip(" \t")
    if "\ufffd" in val or "\x00" in val:
        return (), True
    if not val:
        return (), False
    if val.startswith(("*", "{")):
        return (), True
    cands: list[str] = []
    for raw_v in (val, val.rstrip(",} \t")) if val.endswith((",", "}")) else (val,):
        if not raw_v:
            continue
        if raw_v not in cands:
            cands.append(raw_v)
        if "\\\\" in raw_v:
            un = raw_v.replace("\\\\", "\\")
            if un and un not in cands:
                cands.append(un)
    return tuple(cands), False


def _split_flow_items_no_escape(seq_text: str) -> list[str]:
    """`[...]` akış listesini ters bölüyü kaçış saymadan öğelerine böler."""
    s = seq_text.strip()
    if s.startswith("["):
        s = s[1:]
    end = s.rfind("]")
    if end != -1:
        s = s[:end]
    items: list[str] = []
    start = 0
    in_q: str | None = None
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if in_q is not None:
            if in_q == "'" and ch == "'" and i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            if ch == in_q:
                in_q = None
        else:
            if ch in ("'", '"'):
                in_q = ch
            elif ch == ",":
                items.append(s[start:i])
                start = i + 1
        i += 1
    items.append(s[start:])
    return items


def _scan_raw_folders(text: str, *, in_fm: bool) -> tuple[list[str], bool]:
    """Ham frontmatter metninden ters bölüyü koruyarak `klasör`/`klasor` adaylarını çıkarır."""
    vals: list[str] = []
    uncertain = False
    lines = re.split(r"\r\n|\r|\n", text)
    n_lines = len(lines)
    idx = 0
    while idx < n_lines:
        line = lines[idx]
        stripped_l = line.lstrip(" \t")
        indent = len(line) - len(stripped_l)
        s = _strip_yaml_props(line)
        colon = s.find(":")
        if colon > 0:
            raw_k = s[:colon].strip(" \t")
            if len(raw_k) >= 2 and raw_k[0] == raw_k[-1] and raw_k[0] in ("'", '"'):
                raw_k = raw_k[1:-1]
            if "\ufffd" in raw_k and indent == 0:
                uncertain = True
            if "\\" in raw_k and clean_text(raw_k).startswith("klas"):
                uncertain = True
            if clean_text(raw_k) in _FOLDER_KEYS:
                after = s[colon + 1:]
                cur = _strip_yaml_props(after)
                no_comment = re.split(r"[ \t]+#", cur, maxsplit=1)[0].strip(" \t")
                if not no_comment or no_comment.startswith("#"):
                    # Çok satırlı blok liste (`- ...`) veya girintili skaler olabilir
                    j = idx + 1
                    collected: list[str] = []
                    while j < n_lines:
                        nxt = lines[j]
                        nxt_l = nxt.lstrip(" \t")
                        if not nxt_l or nxt_l.startswith("#"):
                            j += 1
                            continue
                        n_ind = len(nxt) - len(nxt_l)
                        if nxt_l.startswith("- ") and n_ind >= indent:
                            vs, u = _clean_folder_scalar_no_escape(nxt_l[2:])
                            collected.extend(vs)
                            uncertain = uncertain or u
                            j += 1
                            continue
                        if n_ind > indent and ":" not in nxt_l:
                            vs, u = _clean_folder_scalar_no_escape(nxt_l)
                            collected.extend(vs)
                            uncertain = uncertain or u
                            j += 1
                            continue
                        if n_ind > indent and ":" in nxt_l:
                            uncertain = True
                        break
                    vals.extend(collected)
                elif _BLOCK_SCALAR_HDR.fullmatch(no_comment):
                    j = idx + 1
                    blk_parts: list[str] = []
                    while j < n_lines:
                        nxt = lines[j]
                        nxt_l = nxt.lstrip(" \t")
                        if not nxt_l:
                            j += 1
                            continue
                        n_ind = len(nxt) - len(nxt_l)
                        if n_ind <= indent:
                            break
                        if "\ufffd" in nxt_l or "\x00" in nxt_l:
                            uncertain = True
                        else:
                            blk_parts.append(nxt_l.strip())
                        j += 1
                    if blk_parts:
                        joined = " ".join(blk_parts).strip()
                        if joined:
                            vals.append(joined)
                        for part in blk_parts:
                            if part != joined:
                                vals.append(part)
                elif cur.startswith("["):
                    for item in _split_flow_items_no_escape(cur):
                        vs, u = _clean_folder_scalar_no_escape(item)
                        vals.extend(vs)
                        uncertain = uncertain or u
                else:
                    vs, u = _clean_folder_scalar_no_escape(after)
                    vals.extend(vs)
                    uncertain = uncertain or u
        elif in_fm and indent == 0 and stripped_l and not stripped_l.startswith("#"):
            if "\ufffd" in stripped_l or (stripped_l.startswith("?") and "klas" in clean_text(stripped_l)):
                uncertain = True

        if "{" in line and ":" in line:
            i = 0
            ln = len(line)
            while i < ln:
                if line[i] in ("{", ","):
                    i += 1
                    start = i
                    in_q: str | None = None
                    while i < ln:
                        c = line[i]
                        if in_q is not None:
                            if in_q == "'" and c == "'" and i + 1 < ln and line[i + 1] == "'":
                                i += 2
                                continue
                            if c == in_q:
                                in_q = None
                        else:
                            if c in ("'", '"'):
                                in_q = c
                            elif c in (",", "}", "#"):
                                break
                        i += 1
                    seg = _strip_yaml_props(line[start:i])
                    sc = seg.find(":")
                    if sc > 0:
                        rk = seg[:sc].strip(" \t")
                        if len(rk) >= 2 and rk[0] == rk[-1] and rk[0] in ("'", '"'):
                            rk = rk[1:-1]
                        if "\ufffd" in rk:
                            uncertain = True
                        if clean_text(rk) in _FOLDER_KEYS:
                            vs, u = _clean_folder_scalar_no_escape(seg[sc + 1:])
                            vals.extend(vs)
                            uncertain = uncertain or u
                    continue
                i += 1
        idx += 1
    return vals, uncertain


def _slice_fm_bytes(raw: bytes, limit: int = MAX_NOTE_BYTES) -> tuple[bytes, bool, bool]:
    """Ham baytlardan frontmatter bölümünü ayırır: `(fm_bytes, has_open_fence, overflow)`."""
    head = raw[:limit]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    # Satır sonlarına göre tara (CR, LF, CRLF hepsi desteklenir)
    n = len(head)
    pos = 0
    first_end = -1
    while pos < n:
        b = head[pos]
        if b == 10:  # \n
            first_end = pos
            pos += 1
            break
        if b == 13:  # \r
            first_end = pos
            pos += 2 if pos + 1 < n and head[pos + 1] == 10 else 1
            break
        pos += 1
    if first_end == -1:
        first_line = head
        pos = n
    else:
        first_line = head[:first_end]
    if first_line.strip(b" \t") != b"---":
        return head[:MAX_FM_BYTES], False, False

    fm_start = pos
    cap = min(n, fm_start + MAX_FM_BYTES)
    cur = fm_start
    while cur < cap:
        eol = cur
        while eol < cap and head[eol] not in (10, 13):
            eol += 1
        line_b = head[cur:eol]
        if line_b.strip(b" \t") in (b"---", b"..."):
            return head[fm_start:cur], True, False
        if eol >= cap:
            break
        cur = eol + 2 if (head[eol] == 13 and eol + 1 < cap and head[eol + 1] == 10) else eol + 1
    overflow = (n - fm_start) > MAX_FM_BYTES
    return head[fm_start:cap], True, overflow


def extract_hidden_folders_bytes(
    raw: bytes,
    res: GateResult | None = None,
    *,
    limit: int = MAX_NOTE_BYTES,
) -> tuple[tuple[str, ...], bool]:
    """Gizli kartın ham baytlarından yalnız GİZLEMEK için mutlak `klasör` yollarını çıkarır.

    Döner: `(abs_folders, uncertain)`.
    - Bozuk UTF-8'e dayanıklı, ters bölüyü korur, YAML kaçışı çözmez, tırnak ve satır içi yorumu temizler.
    - Boyut aşımı, NUL/UTF-16 baytı, bozuk/belirsiz klasör ya da çıkarım hatasında `uncertain=True` (kısıtlı mod).
    - Dosya başarıyla okunup `klasör` alanı gerçekten yoksa `uncertain=False`.
    """
    try:
        uncertain = False
        found: list[str] = []
        seen: set[str] = set()

        def add_val(v: str) -> None:
            nonlocal uncertain
            vc = v.strip()
            if not vc or vc.casefold() in _EMPTY_FOLDER_VALS:
                return
            if "\ufffd" in vc or "\x00" in vc:
                uncertain = True
                return
            if Path(vc).is_absolute():
                if vc not in seen:
                    seen.add(vc)
                    found.append(vc)
            else:
                uncertain = True

        if len(raw) > limit or (res is not None and res.reason in ("fm_too_large", "yaml_missing")):
            uncertain = True

        if res is not None and res.all_folders:
            for f in res.all_folders:
                add_val(f)

        head_prefix = raw[: min(len(raw), MAX_FM_BYTES)]
        if head_prefix.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in head_prefix:
            uncertain = True

        fm_bytes, has_open, fm_overflow = _slice_fm_bytes(raw, limit=limit)
        if fm_overflow:
            uncertain = True

        try:
            fm_text = fm_bytes.decode("utf-8", errors="strict")
            utf8_broken = False
        except UnicodeDecodeError:
            fm_text = fm_bytes.decode("utf-8", errors="replace")
            utf8_broken = True

        raw_vals, raw_unc = _scan_raw_folders(fm_text, in_fm=has_open)
        if raw_unc:
            uncertain = True
        for v in raw_vals:
            add_val(v)

        if utf8_broken:
            # CP1254 (ör. klas\xf6r) ek savunma katmanı: kaçırılan klasör varsa yakala
            cp_text = fm_bytes.decode("cp1254", errors="replace")
            cp_vals, _ = _scan_raw_folders(cp_text, in_fm=has_open)
            for v in cp_vals:
                vc = v.strip()
                if vc and vc.casefold() not in _EMPTY_FOLDER_VALS and "\ufffd" not in vc and "\x00" not in vc:
                    if Path(vc).is_absolute() and vc not in seen:
                        seen.add(vc)
                        found.append(vc)

        return tuple(found), uncertain
    except Exception:  # noqa: BLE001 - çıkarım hatasında fail-closed kısıtlı mod
        return (), True


def _extract_fallback_ids(block: str) -> tuple[str, ...]:
    return _extract_fallback_fields(block, _ID_KEYS)


def _extract_fallback_folders(block: str) -> tuple[str, ...]:
    vals, _ = _scan_raw_folders(block, in_fm=True)
    out: list[str] = []
    seen: set[str] = set()
    for v in vals:
        vc = v.strip()
        if vc and vc not in seen:
            seen.add(vc)
            out.append(vc)
    return tuple(out)
