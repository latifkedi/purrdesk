"""PyYAML SafeLoader `compose` düğüm ağacı E4 ve frontmatter güvenlik kapısı.

Fail-closed: PyYAML eksikse, dosya okunamaz/UTF-8 değilse, satır sonu veya kontrol karakteri bozuksa,
frontmatter boyutu/derinliği/düğüm sayısı aşılırsa, YAML sözdizimi/yapısı belirsizse ya da `sensitivity`
tam olarak ASCII E0-E3 değilse not GİZLİ sayılır. Python nesnesi kurulmaz: yalnız PyYAML SafeLoader `compose`.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .fallback_scan import (
    MAX_FM_BYTES,
    _FOLDER_KEYS,
    GateResult,
    _extract_fallback_folders,
    _extract_fallback_ids,
    _hidden,
    extract_hidden_folders_bytes,
)
from .fs_safety import (
    CLOSED_DIRS,
    MAX_NOTE_BYTES,
    clean_text,
    decode_note_bytes,
    fold_part,
    is_closed,
    is_reparse_or_link,
    read_note_bytes,
    safe_name,
)

LOG = logging.getLogger("masa.vault.gate")

MAX_YAML_NODES = 1_000
MAX_YAML_DEPTH = 16

_SENS_VAL = re.compile(r"^[Ee][0-3]$")
_E4_TOKEN = re.compile(r"(?<![^\W_])e4(?![^\W_])")
_BAD_FM_CHARS = frozenset("\r\x00\x0b\x0c\x85\u2028\u2029\ufeff\ufffd")
_BAD_TEXT_CHARS = ("\x00", "\x85", "\u2028", "\u2029")
_TAB_NORM_KEYS = ("sensitivity:", "id:")

try:
    import yaml as _yaml
except Exception as _exc:  # noqa: BLE001
    _yaml = None
    _YAML_IMPORT_ERR: str | None = f"{type(_exc).__name__}: {_exc}"
else:
    _YAML_IMPORT_ERR = None

_yaml_error_logged = False
_loader_cache: dict[int, type] = {}


def _require_yaml() -> Any | None:
    global _yaml_error_logged
    if _yaml is not None:
        return _yaml
    if not _yaml_error_logged:
        _yaml_error_logged = True
        LOG.error(
            "PyYAML içe aktarılamadı (%s); E4 kapısı fail-closed kapalı, tüm vault notları gizli sayılıyor.",
            _YAML_IMPORT_ERR or "modül yok",
        )
    return None


def _normalize_kv_tab(block: str) -> str:
    """YAML 1.2'de geçerli `sensitivity:<TAB>...` ve `id:<TAB>...` (iki nokta sonrası/satır sonu/yorum öncesi
    sekme) biçimini PyYAML 1.1 için boşluğa çevirir. Yalnız 0. sütundaki boş olmayan satırlara uygulanır;
    girintili satıra, boş değere veya tırnak içi sekmelere dokunmaz. Ham `block` üzerindeki E4/çift sensitivity
    denetimleri değişmez.
    """
    if "\t" not in block:
        return block
    out: list[str] = []
    for line in block.split("\n"):
        matched_key = next((k for k in _TAB_NORM_KEYS if line.startswith(k)), None)
        if matched_key is not None and "\t" in line:
            rest = line[len(matched_key):]
            if rest and rest[0] in (" ", "\t"):
                stripped = rest.lstrip(" \t")
                if stripped:
                    if stripped[0] in ("'", '"'):
                        q = stripped[0]
                        i = 1
                        while i < len(stripped):
                            ch = stripped[i]
                            if q == '"' and ch == "\\" and i + 1 < len(stripped):
                                i += 2
                                continue
                            if q == "'" and ch == "'" and i + 1 < len(stripped) and stripped[i + 1] == "'":
                                i += 2
                                continue
                            if ch == q:
                                i += 1
                                break
                            i += 1
                        line = f"{matched_key} " + stripped[:i] + stripped[i:].replace("\t", " ")
                    else:
                        # Yalnız baştaki ayırıcı, satır sonu ve `#` yorumu öncesi sekmeleri boşluğa çevir
                        m_cmt = re.search(r"[ \t]+#", stripped)
                        if m_cmt is not None:
                            val_part = stripped[:m_cmt.start()].rstrip(" \t")
                            cmt_part = stripped[m_cmt.start():].replace("\t", " ")
                            line = f"{matched_key} " + val_part + cmt_part
                        else:
                            line = f"{matched_key} " + stripped.rstrip(" \t")
        out.append(line)
    return "\n".join(out)


def _split_frontmatter(text: str) -> tuple[str, str, str, str | None]:
    """Döner: `(fm_raw_with_fences, block, body, err)`. Yalnız tam `---` açılış/kapanış ve LF/CRLF."""
    if not isinstance(text, str):
        return "", "", "", "not_str"
    if "\r" in text.replace("\r\n", ""):
        return "", "", "", "bare_cr"
    if any(ch in text for ch in _BAD_TEXT_CHARS):
        return "", "", "", "bad_char"

    has_bom = text.startswith("\ufeff")
    work = text[1:] if has_bom else text
    first_nl = work.find("\n")
    if first_nl == -1:
        return "", "", "", "no_open_fence"
    open_line = work[:first_nl - 1] if first_nl > 0 and work[first_nl - 1] == "\r" else work[:first_nl]
    if open_line != "---":
        return "", "", "", "no_open_fence"

    pos = first_nl + 1
    n = len(work)
    block_lines: list[str] = []
    close_end = -1
    body_start = n
    while pos <= n:
        nl = work.find("\n", pos)
        if nl == -1:
            line = work[pos:]
            if line == "---":
                close_end = n
                body_start = n
                break
            return "", "", "", "no_close_fence"
        line = work[pos:nl - 1] if nl > pos and work[nl - 1] == "\r" else work[pos:nl]
        if line == "---":
            close_end = nl + 1
            body_start = nl + 1
            break
        block_lines.append(line)
        pos = nl + 1
    if close_end == -1:
        return "", "", "", "no_close_fence"

    fm_raw = text[:close_end + (1 if has_bom else 0)]
    block = "\n".join(block_lines)
    body = work[body_start:]
    return fm_raw, block, body, None


class _GateReject(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _get_loader_cls(yaml_mod: Any) -> type:
    key = id(yaml_mod)
    cached = _loader_cache.get(key)
    if cached is not None:
        return cached

    class _GateLoader(yaml_mod.SafeLoader):
        """Yalnız `compose` kullanan sıkı YAML yükleyici: anchor, alias, açık etiket, yönerge, çoklu belge,
        derinlik ve düğüm sınırı aşımı anında reddedilir. Python nesnesi asla kurulmaz.
        """

        def __init__(self, stream: str) -> None:
            super().__init__(stream)
            self._nodes = 0
            self._depth = 0

        def fetch_flow_collection_start(self, TokenClass: Any) -> None:
            if self.flow_level >= MAX_YAML_DEPTH:
                raise _GateReject("too_deep")
            super().fetch_flow_collection_start(TokenClass)

        def compose_document(self) -> Any:
            ev = self.get_event()
            if not isinstance(ev, yaml_mod.DocumentStartEvent):
                raise _GateReject("no_doc_start")
            if ev.explicit or ev.version is not None or ev.tags:
                raise _GateReject("directive_or_explicit_start")
            node = self.compose_node(None, None)
            ev_end = self.get_event()
            if not isinstance(ev_end, yaml_mod.DocumentEndEvent) or ev_end.explicit:
                raise _GateReject("explicit_doc_end")
            if not self.check_event(yaml_mod.StreamEndEvent):
                raise _GateReject("multi_doc")
            return node

        def compose_node(self, parent: Any, index: Any) -> Any:
            if self.check_event(yaml_mod.AliasEvent):
                raise _GateReject("alias")
            ev = self.peek_event()
            if getattr(ev, "anchor", None) is not None:
                raise _GateReject("anchor")
            if getattr(ev, "tag", None) is not None:
                raise _GateReject("explicit_tag")
            self._nodes += 1
            if self._nodes > MAX_YAML_NODES:
                raise _GateReject("too_many_nodes")
            self._depth += 1
            if self._depth > MAX_YAML_DEPTH:
                raise _GateReject("too_deep")
            try:
                return super().compose_node(parent, index)
            finally:
                self._depth -= 1

    _loader_cache[key] = _GateLoader
    return _GateLoader


def evaluate_text(text: str) -> GateResult:
    """Metin üzerindeki tek ortak E4 ve frontmatter kapısı."""
    yaml_mod = _require_yaml()
    if yaml_mod is None:
        return _hidden("yaml_missing")

    if isinstance(text, (bytes, bytearray)):
        return evaluate_bytes(bytes(text))

    fm_raw, block, body, split_err = _split_frontmatter(text)
    if split_err is not None:
        fb_ids: tuple[str, ...] = ()
        fb_folders: tuple[str, ...] = ()
        if isinstance(text, str) and text.lstrip("\ufeff").startswith("---"):
            head = text[:MAX_NOTE_BYTES]
            fb_ids = _extract_fallback_ids(head)
            fb_folders = _extract_fallback_folders(head)
        return _hidden(split_err, all_ids=fb_ids, all_folders=fb_folders)

    try:
        fm_bytes = fm_raw.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return _hidden("invalid_utf8")

    if len(fm_bytes) > MAX_FM_BYTES:
        return _hidden("fm_too_large", all_ids=_extract_fallback_ids(block), all_folders=_extract_fallback_folders(block))

    for c in block:
        if c in _BAD_FM_CHARS or (unicodedata.category(c) == "Cc" and c not in ("\t", "\n")):
            return _hidden("bad_char", all_ids=_extract_fallback_ids(block), all_folders=_extract_fallback_folders(block))

    loader_cls = _get_loader_cls(yaml_mod)
    loader = loader_cls(_normalize_kv_tab(block))
    try:
        if not loader.check_event(yaml_mod.StreamStartEvent):
            return _hidden("yaml_error", all_ids=_extract_fallback_ids(block), all_folders=_extract_fallback_folders(block))
        loader.get_event()
        if loader.check_event(yaml_mod.StreamEndEvent):
            return _hidden("empty_fm")
        root = loader.compose_document()
    except _GateReject as rej:
        return _hidden(rej.reason, all_ids=_extract_fallback_ids(block), all_folders=_extract_fallback_folders(block))
    except Exception:  # noqa: BLE001 - YAMLError, RecursionError ve her beklenmeyen hata gizli
        return _hidden("yaml_error", all_ids=_extract_fallback_ids(block), all_folders=_extract_fallback_folders(block))
    finally:
        loader.dispose()

    if not isinstance(root, yaml_mod.MappingNode):
        return _hidden("root_not_mapping")

    # Kök `id` ve `klasör` değerleri: çift anahtar/E4 yüzünden reddedilse bile karartma için toplanır.
    root_ids: list[str] = []
    root_folders: list[str] = []
    for k_node, v_node in root.value:
        if not isinstance(k_node, yaml_mod.ScalarNode):
            continue
        k_clean = clean_text(k_node.value)
        if k_clean == "id" and isinstance(v_node, yaml_mod.ScalarNode) and v_node.value.strip():
            root_ids.append(v_node.value.strip())
        elif k_clean in _FOLDER_KEYS and isinstance(v_node, yaml_mod.ScalarNode) and v_node.value.strip():
            root_folders.append(v_node.value.strip())
    all_ids = tuple(root_ids)
    all_folders = tuple(root_folders)

    fields: dict[str, str] = {}
    sens_val: str | None = None
    has_e4_scalar = False
    bad_sens_reason: str | None = None

    def walk(node: Any, is_root: bool) -> None:
        nonlocal sens_val, has_e4_scalar, bad_sens_reason
        if isinstance(node, yaml_mod.MappingNode):
            seen: set[str] = set()
            for k_node, v_node in node.value:
                if not isinstance(k_node, yaml_mod.ScalarNode):
                    raise _GateReject("complex_key")
                if is_root and getattr(k_node, "start_mark", None) is not None and k_node.start_mark.column != 0:
                    raise _GateReject("indented_root_key")
                if k_node.tag == "tag:yaml.org,2002:merge" or k_node.value == "<<":
                    raise _GateReject("merge_key")
                if k_node.tag == "tag:yaml.org,2002:null" or not k_node.value.strip():
                    raise _GateReject("empty_key")
                if (
                    k_node.style is None
                    and getattr(k_node, "start_mark", None) is not None
                    and getattr(k_node, "end_mark", None) is not None
                    and k_node.start_mark.line != k_node.end_mark.line
                ):
                    raise _GateReject("multiline_plain")
                if "\x00" in k_node.value:
                    raise _GateReject("nul_in_scalar")
                k_norm = clean_text(k_node.value)
                if k_norm in seen:
                    raise _GateReject("duplicate_key")
                seen.add(k_norm)
                if _E4_TOKEN.search(k_norm):
                    has_e4_scalar = True
                if k_norm == "sensitivity":
                    if not is_root or k_node.value != "sensitivity" or k_node.style is not None:
                        bad_sens_reason = "bad_sensitivity_key"
                    elif not isinstance(v_node, yaml_mod.ScalarNode) or v_node.style not in (None, "'", '"'):
                        bad_sens_reason = "bad_sensitivity_value"
                    else:
                        sens_val = v_node.value
                if is_root and isinstance(v_node, yaml_mod.ScalarNode):
                    fields[k_node.value] = v_node.value
                walk(v_node, False)
        elif isinstance(node, yaml_mod.SequenceNode):
            for item in node.value:
                walk(item, False)
        elif isinstance(node, yaml_mod.ScalarNode):
            if (
                node.style is None
                and getattr(node, "start_mark", None) is not None
                and getattr(node, "end_mark", None) is not None
                and node.start_mark.line != node.end_mark.line
            ):
                raise _GateReject("multiline_plain")
            if "\x00" in node.value:
                raise _GateReject("nul_in_scalar")
            if _E4_TOKEN.search(clean_text(node.value)):
                has_e4_scalar = True

    try:
        walk(root, True)
    except _GateReject as rej:
        return _hidden(rej.reason, all_ids=all_ids, all_folders=all_folders)
    except Exception:  # noqa: BLE001
        return _hidden("ast_error", all_ids=all_ids, all_folders=all_folders)

    if bad_sens_reason is not None:
        return _hidden(bad_sens_reason, all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)
    if sens_val is None:
        return _hidden("missing_sensitivity", all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)
    if not _SENS_VAL.fullmatch(sens_val):
        return _hidden("invalid_sensitivity", all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)
    if has_e4_scalar:
        return _hidden("e4_in_scalar", all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)

    raw_clean = clean_text(block)
    if raw_clean.count("sensitivity") != 1:
        return _hidden("extra_sensitivity", all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)
    if _E4_TOKEN.search(raw_clean):
        return _hidden("e4_in_raw", all_ids=all_ids, body=body, fields=fields, yaml_ok=True, all_folders=all_folders)

    raw_id = fields.get("id", "").strip()
    card_id = raw_id if raw_id else None
    return GateResult(
        visible=True,
        reason="ok",
        fields=fields,
        card_id=card_id,
        all_ids=all_ids,
        body=body,
        yaml_ok=True,
        all_folders=all_folders,
    )


def evaluate_bytes(raw: bytes, limit: int = MAX_NOTE_BYTES) -> GateResult:
    """Ham baytlar üzerindeki tek ortak E4 ve frontmatter kapısı."""
    if _require_yaml() is None:
        fb_folders, _ = extract_hidden_folders_bytes(raw, limit=limit)
        return _hidden("yaml_missing", all_folders=fb_folders)
    text = decode_note_bytes(raw, limit=limit)
    if text is None:
        head = raw[:limit].decode("utf-8", errors="replace")
        fb_ids = _extract_fallback_ids(head[:MAX_FM_BYTES])
        fb_folders, _ = extract_hidden_folders_bytes(raw, limit=limit)
        return _hidden("invalid_utf8", all_ids=fb_ids, all_folders=fb_folders)
    return evaluate_text(text)


def evaluate_file(path: Path, limit: int = MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> GateResult:
    """Diskteki dosyayı açılmış tanıtıcıdan doğrulayıp bayt olarak okuyarak değerlendirir."""
    if _require_yaml() is None:
        return _hidden("yaml_missing")
    try:
        raw = read_note_bytes(path, limit=limit, vault_root=vault_root)
    except OSError:
        return _hidden("read_error")
    return evaluate_bytes(raw, limit=limit)


def is_visible(text: str | bytes) -> bool:
    """Not görünür mü? Daemon ve MCP için tek karar noktası."""
    if isinstance(text, (bytes, bytearray)):
        return evaluate_bytes(bytes(text)).visible
    return evaluate_text(text).visible


def parse_frontmatter(text: str) -> dict[str, str] | None:
    """Sıkı YAML alt kümesinde kök skaler eşleme. Geçersiz/belirsiz/çok belgeli YAML'da None."""
    res = evaluate_text(text)
    return dict(res.fields) if res.yaml_ok else None


def split_frontmatter_body(text: str) -> tuple[str, str]:
    """MCP devir özeti için frontmatter bloğu ve gövdeyi tek çit kuralıyla ayırır."""
    _, block, body, err = _split_frontmatter(text)
    if err is not None:
        return "", text
    return block, body.lstrip("\n")


def frontmatter_ids(content: str | bytes) -> list[str]:
    """Frontmatter'daki katlanmış `id` değerleri (YAML düğümünden; gizli/bozuk kartlarda çakışma karartması dahil)."""
    res = evaluate_bytes(bytes(content)) if isinstance(content, (bytes, bytearray)) else evaluate_text(content)
    return [fold_part(v) for v in res.all_ids]


def card_state(
    vault: Path,
    key: str,
    *,
    reader: Callable[[Path, int], bytes | str] | None = None,
) -> str:
    """`"hidden" | "visible" | "missing"`. FAIL-CLOSED.

    `projeler/` altında (junction, symlink, kapalı klasör ve vault dışı okunmadan reddedilir) dosya adı ya da
    YAML `id` değeri `key` ile eşleşen her kart denetlenir; biri gizliyse veya adı eşleşen kart/bağ okunamaz/yasaksa
    `"hidden"`, hiç kart bulunamazsa `"missing"`.
    """
    if _require_yaml() is None:
        return "hidden"
    if not isinstance(key, str) or not safe_name(key):
        return "hidden"
    key_cf = fold_part(key)
    projeler = vault / "projeler"
    if not os.path.lexists(projeler):
        return "missing"
    if is_closed(vault, projeler) or not projeler.is_dir():
        return "hidden"

    read_fn = reader
    found = False
    try:
        for dirpath, dirnames, filenames in os.walk(projeler, followlinks=False):
            base = Path(dirpath)
            safe_dirs: list[str] = []
            for d in sorted(dirnames):
                cand_dir = base / d
                if fold_part(d) in CLOSED_DIRS or is_reparse_or_link(cand_dir) or is_closed(vault, cand_dir):
                    if fold_part(d) == key_cf:
                        return "hidden"
                    continue
                safe_dirs.append(d)
            dirnames[:] = safe_dirs

            for fname in sorted(filenames):
                if not fname.casefold().endswith(".md"):
                    continue
                cand = base / fname
                stem_match = key_cf in (fold_part(cand.stem), fold_part(f"projeler-{cand.stem}"))
                if is_reparse_or_link(cand) or is_closed(vault, cand):
                    if stem_match:
                        return "hidden"
                    continue
                if " - " in cand.stem and not stem_match:
                    continue
                try:
                    data = read_note_bytes(cand, MAX_NOTE_BYTES, vault_root=vault) if read_fn is None else read_fn(cand, MAX_NOTE_BYTES)
                except OSError:
                    if stem_match:
                        return "hidden"
                    continue
                res = evaluate_bytes(bytes(data)) if isinstance(data, (bytes, bytearray)) else evaluate_text(data)
                ids_folded = [fold_part(v) for v in res.all_ids]
                if stem_match or key_cf in ids_folded:
                    found = True
                    if not res.visible:
                        return "hidden"
    except OSError:
        return "hidden"
    return "visible" if found else "missing"
