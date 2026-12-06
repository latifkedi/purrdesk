"""Ortak vault E4 ve yol güvenlik kapısı (daemon + MCP tek kaynak).

Fail-closed: PyYAML eksikse, dosya okunamaz/UTF-8 değilse, satır sonu veya kontrol karakteri bozuksa,
frontmatter boyutu/derinliği/düğüm sayısı aşılırsa, YAML sözdizimi/yapısı belirsizse ya da `sensitivity`
tam olarak ASCII E0-E3 değilse not GİZLİ sayılır. Python nesnesi kurulmaz: yalnız PyYAML SafeLoader `compose`.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LOG = logging.getLogger("masa.vault.gate")

CLOSED_DIRS = frozenset({"ozel", ".depolar"})
MAX_NOTE_BYTES = 400_000
MAX_FM_BYTES = 64_000  # BOM + açılış `---` + blok + kapanış `---` toplam UTF-8 bayt sınırı
MAX_YAML_NODES = 1_000
MAX_YAML_DEPTH = 16

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_SHORT_83 = re.compile(r"~\d")
_SENS_VAL = re.compile(r"^[Ee][0-3]$")
_E4_TOKEN = re.compile(r"(?<![^\W_])e4(?![^\W_])")
_ID_KEYS = frozenset({"id"})
_FOLDER_KEYS = frozenset({"klasör", "klasor"})
_EMPTY_FOLDER_VALS = frozenset({"", "~", "null", "none", "yok", "-", "—"})
_BLOCK_SCALAR_HDR = re.compile(r"^[|>][+-]?\d*[+-]?$")
_BAD_FM_CHARS = frozenset("\r\x00\x0b\x0c\x85\u2028\u2029\ufeff\ufffd")
_BAD_TEXT_CHARS = ("\x00", "\x85", "\u2028", "\u2029")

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


def _hidden(reason: str, *, all_ids: tuple[str, ...] = (), body: str = "",
            fields: dict[str, str] | None = None, yaml_ok: bool = False,
            all_folders: tuple[str, ...] = ()) -> GateResult:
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


# --- Metin normalizasyonu ---

def clean_text(text: str) -> str:
    """NFKC + Cf (sıfır genişlik, yön işareti) silme + casefold + birleşik nokta (İ) temizliği."""
    return "".join(
        c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
    ).casefold().replace("\u0307", "")


def fold_part(part: str) -> str:
    """Yol bileşeni ve kimlik eşleme katlaması: NFKC, Cf silme, casefold, ö->o, sondaki nokta/boşluk."""
    t = clean_text(part).replace("ö", "o").strip().rstrip(". ")
    return t or part


# --- Yol güvenliği (junction, symlink, 8.3, ADS, ozel/, .depolar/, büyük-küçük harf) ---

def long_path(path: Path) -> Path:
    """Windows 8.3 kısa adlarını uzun ada çevirir (GetLongPathNameW). Olmayan yolda var olan en uzun üst dizin çevrilir."""
    if os.name != "nt":
        return path
    import ctypes  # noqa: PLC0415

    def conv(pth: Path) -> Path | None:
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(str(pth), buf, len(buf))
        return Path(buf.value) if 0 < n < len(buf) else None

    tail: list[str] = []
    cur = path
    while True:
        got = conv(cur)
        if got is not None:
            return got.joinpath(*reversed(tail)) if tail else got
        if cur.parent == cur:
            return path
        tail.append(cur.name)
        cur = cur.parent


def is_hardlink(path: Path) -> bool:
    """Düz dosyanın birden fazla sabit bağı (`st_nlink > 1`) var mı? Erişilemiyorsa fail-closed True."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def is_reparse_or_link(path: Path) -> bool:
    """Dosya veya dizin symlink, NTFS junction ya da reparse point mi? Erişilemiyorsa fail-closed True."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & _REPARSE:
        return True
    if os.name != "nt":
        is_junc = getattr(path, "is_junction", None)
        if is_junc is not None:
            try:
                if is_junc():
                    return True
            except OSError:
                return True
    return False


def _lstat_link_or_hardlink(path: Path) -> bool:
    """Tek `lstat` ile: dosya/dizin yoksa False; symlink/reparse/hardlink veya erişim hatasında True."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _REPARSE):
        return True
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def _lstat_link_only(path: Path) -> bool:
    """Tek `lstat` ile: yoksa False; symlink/reparse veya erişim hatasında True."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def _rel_parts_ci(child: Path, parent: Path) -> tuple[str, ...] | None:
    c_parts, p_parts = child.parts, parent.parts
    if len(c_parts) < len(p_parts):
        return None
    if os.name == "nt":
        if [x.casefold() for x in c_parts[:len(p_parts)]] != [x.casefold() for x in p_parts]:
            return None
    elif c_parts[:len(p_parts)] != p_parts:
        return None
    return c_parts[len(p_parts):]


def inside(child: Path, parent: Path) -> bool:
    """`child`, `parent` altında mı (Windows'ta büyük-küçük harf duyarsız)?"""
    return _rel_parts_ci(child, parent) is not None


def _parts_forbidden(parts: tuple[str, ...]) -> bool:
    for part in parts:
        if ":" in part or _SHORT_83.search(part):
            return True
        if fold_part(part) in CLOSED_DIRS:
            return True
    return False


def _maybe_long_path(path: Path) -> Path:
    return long_path(path) if (os.name == "nt" and "~" in str(path)) else path


def _raw_prefix_has_link(vault_root: Path, path: Path) -> bool:
    """`abspath` `..` parçalarını çökertmeden önce vault içi ham yol bileşenlerinde junction/symlink var mı?"""
    raw_rel = _rel_parts_ci(path, vault_root)
    if raw_rel is None:
        return False
    cur = vault_root
    for part in raw_rel:
        if part in (".", ".."):
            cur = cur / part
            continue
        cur = cur / part
        if _lstat_link_only(cur):
            return True
    return False


def is_closed(vault_root: Path, path: Path) -> bool:
    """Yol vault dışında, kapalı klasörde (ozel/.depolar), ADS/8.3, hardlink ya da junction/symlink üzerinden mi?"""
    s_path = str(path)
    if not s_path or "\x00" in s_path or s_path.startswith("\\\\"):
        return True
    if ".." in path.parts and _raw_prefix_has_link(vault_root, path):
        return True
    try:
        abs_vault = Path(os.path.abspath(_maybe_long_path(vault_root)))
        abs_path = Path(os.path.abspath(_maybe_long_path(path)))
    except OSError:
        return True
    if _lstat_link_only(abs_vault):
        return True
    lex_rel = _rel_parts_ci(abs_path, abs_vault)
    if lex_rel is None or _parts_forbidden(lex_rel):
        return True
    cur = abs_vault
    for part in lex_rel:
        cur = cur / part
        if _lstat_link_or_hardlink(cur):
            return True
    try:
        real_vault = _maybe_long_path(Path(os.path.realpath(vault_root)))
        real_path = _maybe_long_path(Path(os.path.realpath(path)))
    except OSError:
        return True
    real_rel = _rel_parts_ci(real_path, real_vault)
    if real_rel is None or _parts_forbidden(real_rel):
        return True
    if _lstat_link_or_hardlink(real_path):
        return True
    return False


def vault_forbidden(path: Path, vault_root: Path) -> bool:
    """MCP/git yol denetimi: UNC/`\\\\?\\` yasak; vault içindeki her yol `is_closed` ile denetlenir.
    Vault dışındaki normal yollar (ör. code_root) için False döner; onları çağıran kök denetimi kısıtlar.
    """
    s_path = str(path)
    if not s_path or "\x00" in s_path or s_path.startswith("\\\\"):
        return True
    try:
        lp_vault = Path(os.path.abspath(long_path(vault_root)))
        lp_path = Path(os.path.abspath(long_path(path)))
        rp_vault = long_path(Path(os.path.realpath(vault_root)))
        rp_path = long_path(Path(os.path.realpath(path)))
    except OSError:
        return True
    in_vault_lex = _rel_parts_ci(lp_path, lp_vault) is not None
    in_vault_real = _rel_parts_ci(rp_path, rp_vault) is not None
    if in_vault_lex or in_vault_real:
        return is_closed(vault_root, path)
    return False


def stat_sig(st: os.stat_result, path: Path | None = None) -> tuple[int, int, int, int, int, int, int, int | None]:
    """Önbellek imzası: mtime_ns, boyut, dosya kimliği (dev, ino), st_nlink, reparse, symlink, ChangeTime/ctime_ns.
    Windows'ta `st_ctime_ns` doğum zamanı olduğundan güvenilmez; NTFS `ChangeTime` okunur, okunamazsa None (fail-closed).
    """
    reparse = getattr(st, "st_file_attributes", 0) & _REPARSE
    is_lnk = 1 if stat.S_ISLNK(st.st_mode) else 0
    if os.name == "nt":
        change_time = win_change_time(path) if path is not None else None
    else:
        change_time = st.st_ctime_ns
    return (st.st_mtime_ns, st.st_size, st.st_dev, st.st_ino, st.st_nlink, reparse, is_lnk, change_time)


def scan_projeler(
    vault_root: Path,
    *,
    kind_fn: Callable[[Path], str] | None = None,
    vault_check_cache: dict[str, Any] | None = None,
) -> tuple[dict[Path, tuple[int | None, ...]], set[Path], bool, tuple[int | None, ...] | None]:
    """`projeler/` altındaki notları tek `lstat` ile tarar; kapalı/hardlink/reparse kartları AÇMADAN raporlar.

    Döner: `(ok_sigs, closed_cards, scan_restricted, vault_sig)`.
    """
    if not os.path.lexists(vault_root):
        return {}, set(), False, None
    try:
        st_root = os.lstat(vault_root)
    except OSError:
        return {}, {vault_root}, True, None
    if stat.S_ISLNK(st_root.st_mode) or (getattr(st_root, "st_file_attributes", 0) & _REPARSE) or not stat.S_ISDIR(st_root.st_mode):
        return {}, {vault_root}, True, None

    projeler = vault_root / "projeler"
    if not os.path.lexists(projeler):
        return {}, set(), False, stat_sig(st_root, vault_root)
    try:
        st_proj = os.lstat(projeler)
    except OSError:
        return {}, {projeler}, True, None
    if stat.S_ISLNK(st_proj.st_mode) or (getattr(st_proj, "st_file_attributes", 0) & _REPARSE) or not stat.S_ISDIR(st_proj.st_mode):
        return {}, {projeler}, True, None

    vault_sig = (*stat_sig(st_root, vault_root), *stat_sig(st_proj, projeler))
    vault_sig_ok = None not in vault_sig
    if vault_check_cache is None or not vault_sig_ok or vault_check_cache.get("sig") != vault_sig:
        closed_root = is_closed(vault_root, projeler)
        if vault_check_cache is not None:
            if vault_sig_ok:
                vault_check_cache["sig"] = vault_sig
                vault_check_cache["closed"] = closed_root
            else:
                vault_check_cache.clear()
    else:
        closed_root = bool(vault_check_cache.get("closed", True))
    if closed_root:
        return {}, {projeler}, True, vault_sig

    ok_sigs: dict[Path, tuple[int | None, ...]] = {}
    closed_cards: set[Path] = set()
    scan_restricted = False

    stack: list[tuple[Path, int, int, int]] = [
        (projeler, st_proj.st_dev, st_proj.st_ino, getattr(st_proj, "st_file_attributes", 0) & _REPARSE)
    ]
    while stack:
        base, p_dev, p_ino, p_rep = stack.pop()
        try:
            with os.scandir(base) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            scan_restricted = True
            closed_cards.add(base)
            continue
        sub_dirs: list[tuple[Path, int, int, int]] = []
        for entry in entries:
            name = entry.name
            cand = base / name
            try:
                is_dir_hint = entry.is_dir(follow_symlinks=False)
                is_lnk_hint = entry.is_symlink()
            except OSError:
                scan_restricted = True
                closed_cards.add(cand)
                continue
            if is_dir_hint and not is_lnk_hint:
                if fold_part(name) in CLOSED_DIRS:
                    continue
                if ":" in name or _SHORT_83.search(name):
                    closed_cards.add(cand)
                    continue
                try:
                    st_d = os.lstat(cand)
                except OSError:
                    closed_cards.add(cand)
                    continue
                d_rep = getattr(st_d, "st_file_attributes", 0) & _REPARSE
                if stat.S_ISLNK(st_d.st_mode) or d_rep or not stat.S_ISDIR(st_d.st_mode):
                    closed_cards.add(cand)
                    continue
                sub_dirs.append((cand, st_d.st_dev, st_d.st_ino, d_rep))
                continue

            if not name.casefold().endswith(".md"):
                # Reparse dizin (junction/symlink) olabilir: kapalı klasör adı değilse kısıtlı mod bildir
                if is_lnk_hint:
                    if fold_part(name) not in CLOSED_DIRS:
                        closed_cards.add(cand)
                else:
                    try:
                        st_x = entry.stat(follow_symlinks=False)
                        if (getattr(st_x, "st_file_attributes", 0) & _REPARSE) and fold_part(name) not in CLOSED_DIRS:
                            closed_cards.add(cand)
                    except OSError:
                        pass
                continue

            kind = kind_fn(cand) if kind_fn is not None else "card"
            if not kind:
                continue
            if ":" in name or _SHORT_83.search(name):
                if kind == "card":
                    closed_cards.add(cand)
                continue
            try:
                st = os.lstat(cand)
            except OSError:
                if kind == "card":
                    closed_cards.add(cand)
                continue
            f_sig = stat_sig(st, cand)
            if not stat.S_ISREG(st.st_mode) or f_sig[4] != 1 or f_sig[5] or f_sig[6]:
                if kind == "card":
                    closed_cards.add(cand)
                continue
            ok_sigs[cand] = (*f_sig, p_dev, p_ino, p_rep)
        for sd in reversed(sub_dirs):
            stack.append(sd)

    return ok_sigs, closed_cards, scan_restricted, vault_sig


def walk_projeler(vault_root: Path) -> Iterator[Path]:
    """`projeler/` altındaki `.md` dosyaları; junction, symlink, kapalı klasör, hardlink ve vault dışına asla girmez."""
    ok_sigs, _closed, _restricted, _vsig = scan_projeler(vault_root)
    for path in sorted(ok_sigs):
        yield path


# --- Bayt okuma (açılmış tanıtıcı doğrulaması, TOCTOU + hardlink + reparse reddi) ve katı UTF-8 çözme ---

_WIN_K32: Any = None
_WIN_INFO_CLS: Any = None
_WIN_BASIC_CLS: Any = None
_GENERIC_READ = 0x80000000
_FILE_READ_ATTRIBUTES = 0x00000080
_FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_TYPE_DISK = 1
_FILE_BASIC_INFO_CLASS = 0


def _win_api() -> tuple[Any, Any, int]:
    global _WIN_K32, _WIN_INFO_CLS, _WIN_BASIC_CLS
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    if _WIN_K32 is None:
        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("dwFileAttributes", wintypes.DWORD),
                ("ftCreationTime", _FILETIME),
                ("ftLastAccessTime", _FILETIME),
                ("ftLastWriteTime", _FILETIME),
                ("dwVolumeSerialNumber", wintypes.DWORD),
                ("nFileSizeHigh", wintypes.DWORD),
                ("nFileSizeLow", wintypes.DWORD),
                ("nNumberOfLinks", wintypes.DWORD),
                ("nFileIndexHigh", wintypes.DWORD),
                ("nFileIndexLow", wintypes.DWORD),
            ]

        class _FILE_BASIC_INFO(ctypes.Structure):
            _fields_ = [
                ("CreationTime", ctypes.c_int64),
                ("LastAccessTime", ctypes.c_int64),
                ("LastWriteTime", ctypes.c_int64),
                ("ChangeTime", ctypes.c_int64),
                ("FileAttributes", wintypes.DWORD),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.GetFileType.argtypes = [wintypes.HANDLE]
        k32.GetFileType.restype = wintypes.DWORD
        k32.GetFileInformationByHandle.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
        ]
        k32.GetFileInformationByHandle.restype = wintypes.BOOL
        k32.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
        k32.GetFinalPathNameByHandleW.argtypes = [
            wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
        ]
        k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
        _WIN_K32 = k32
        _WIN_INFO_CLS = _BY_HANDLE_FILE_INFORMATION
        _WIN_BASIC_CLS = _FILE_BASIC_INFO
    return _WIN_K32, _WIN_INFO_CLS, ctypes.c_void_p(-1).value


def win_change_time(path: Path) -> int | None:
    """Windows NTFS `ChangeTime` (GetFileInformationByHandleEx / FileBasicInfo).
    Okunamazsa ya da <=0 ise None döner (fail-closed; önbellek kullanılmaz).
    """
    if os.name != "nt":
        return None
    import ctypes  # noqa: PLC0415

    k32, _info_cls, invalid = _win_api()
    try:
        handle = k32.CreateFileW(
            str(path),
            _FILE_READ_ATTRIBUTES,
            _FILE_SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
    except (OSError, ValueError):
        return None
    if handle == invalid:
        return None
    try:
        basic = _WIN_BASIC_CLS()
        if not k32.GetFileInformationByHandleEx(
            handle, _FILE_BASIC_INFO_CLASS, ctypes.byref(basic), ctypes.sizeof(basic)
        ):
            return None
        ct = int(basic.ChangeTime)
        return ct if ct > 0 else None
    finally:
        k32.CloseHandle(handle)


def _strip_win_final_path(raw: str) -> Path | None:
    if not raw.startswith("\\\\?\\"):
        return None
    rest = raw[4:]
    if len(rest) < 3 or not (rest[0].isascii() and rest[0].isalpha()) or rest[1] != ":" or rest[2] != "\\":
        return None
    if ":" in rest[2:]:
        return None
    return Path(rest)


def _win_final_dir(path: Path) -> Path:
    import ctypes  # noqa: PLC0415

    k32, info_cls, invalid = _win_api()
    handle = k32.CreateFileW(
        str(path), 0, _FILE_SHARE_ALL, None, _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == invalid:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = info_cls()
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError("vault root reparse point refused")
        if not (info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY):
            raise OSError("vault root is not a directory")
        buf = ctypes.create_unicode_buffer(32768)
        n = k32.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if n == 0 or n >= len(buf):
            raise OSError("vault root final path unavailable")
        final_p = _strip_win_final_path(buf.value)
        if final_p is None:
            raise OSError("vault root non-local path refused")
        return final_p
    finally:
        k32.CloseHandle(handle)


def _read_note_bytes_win(path: Path, limit: int, vault_root: Path | None) -> bytes:
    import ctypes  # noqa: PLC0415
    import msvcrt  # noqa: PLC0415

    s_path = str(path)
    if not s_path or "\x00" in s_path or s_path.startswith("\\\\"):
        raise OSError("invalid note path")
    final_vault: Path | None = None
    lex_rel: tuple[str, ...] | None = None
    if vault_root is not None:
        if is_closed(vault_root, path):
            raise OSError("closed vault path")
        final_vault = _win_final_dir(vault_root)
        abs_vault = Path(os.path.abspath(_maybe_long_path(vault_root)))
        abs_path = Path(os.path.abspath(_maybe_long_path(path)))
        lex_rel = _rel_parts_ci(abs_path, abs_vault)
        if lex_rel is None or _parts_forbidden(lex_rel):
            raise OSError("closed vault path")

    k32, info_cls, invalid = _win_api()
    handle = k32.CreateFileW(
        s_path, _GENERIC_READ, _FILE_SHARE_ALL, None, _OPEN_EXISTING,
        _FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == invalid:
        raise ctypes.WinError(ctypes.get_last_error())

    owned = True
    try:
        if k32.GetFileType(handle) != _FILE_TYPE_DISK:
            raise OSError("non-disk file refused")
        info = info_cls()
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.dwFileAttributes & (_FILE_ATTRIBUTE_REPARSE_POINT | _FILE_ATTRIBUTE_DIRECTORY):
            raise OSError("reparse point or directory refused")
        if info.nNumberOfLinks != 1:
            raise OSError("hardlink refused")
        buf = ctypes.create_unicode_buffer(32768)
        n = k32.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if n == 0 or n >= len(buf):
            raise OSError("final path unavailable")
        final_path = _strip_win_final_path(buf.value)
        if final_path is None:
            raise OSError("non-local final path refused")
        if final_vault is not None and lex_rel is not None:
            final_rel = _rel_parts_ci(final_path, final_vault)
            if final_rel is None or _parts_forbidden(final_rel):
                raise OSError("final path escaped vault or entered closed dir")
            if [x.casefold() for x in final_rel] != [x.casefold() for x in lex_rel]:
                raise OSError("final path diverged from requested path")
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        owned = False
        with os.fdopen(fd, "rb") as f:
            return f.read(limit + 1)
    finally:
        if owned:
            k32.CloseHandle(handle)


def _read_note_bytes_posix(path: Path, limit: int, vault_root: Path | None) -> bytes:
    if vault_root is not None and is_closed(vault_root, path):
        raise OSError("closed vault path")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not nofollow:
        raise OSError("O_NOFOLLOW unavailable (fail-closed)")
    fd = os.open(path, os.O_RDONLY | nofollow)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError("non-regular or hardlinked file refused")
        if vault_root is not None:
            proc_fd = Path(f"/proc/self/fd/{fd}")
            if not proc_fd.exists():
                raise OSError("fd final path unavailable (fail-closed)")
            final_str = os.readlink(proc_fd)
            if final_str.endswith(" (deleted)"):
                raise OSError("deleted file refused")
            final_path = Path(final_str)
            real_vault = Path(os.path.realpath(vault_root))
            final_rel = _rel_parts_ci(final_path, real_vault)
            if final_rel is None or _parts_forbidden(final_rel):
                raise OSError("final path escaped vault or entered closed dir")
            abs_vault = Path(os.path.abspath(vault_root))
            abs_path = Path(os.path.abspath(path))
            lex_rel = _rel_parts_ci(abs_path, abs_vault)
            if lex_rel is None or list(final_rel) != list(lex_rel):
                raise OSError("final path diverged from requested path")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as f:
        return f.read(limit + 1)


def read_note_bytes(path: Path, limit: int = MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> bytes:
    """Dosyayı açılmış tanıtıcı üzerinden doğrular (reparse/hardlink/son yol) ve aynı tanıtıcıdan ham bayt okur.
    Evrensel satır sonu çevirisi yok; kesilme tespiti için `limit + 1` bayt okur.
    """
    if os.name == "nt":
        return _read_note_bytes_win(path, limit, vault_root)
    return _read_note_bytes_posix(path, limit, vault_root)


def decode_note_bytes(raw: bytes, limit: int = MAX_NOTE_BYTES) -> str | None:
    """Katı UTF-8 çözümü. Yalnız `limit` kesme sınırında bölünen son çok-baytlı UTF-8 karakteri kırpılabilir."""
    if not isinstance(raw, (bytes, bytearray)):
        return None
    truncated = len(raw) > limit
    data = bytes(raw[:limit]) if truncated else bytes(raw)
    if not truncated:
        try:
            return data.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return None
    for trim in range(4):
        chunk = data if trim == 0 else data[:-trim]
        try:
            return chunk.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            if exc.reason == "unexpected end of data" and exc.start >= len(chunk) - 3:
                continue
            return None
    return None


def read_note(path: Path, limit: int = MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> str:
    """Notu açılmış tanıtıcıdan katı UTF-8 ile okur; bozuk UTF-8'de boş dize döner (fail-closed, `\\r` korunur)."""
    decoded = decode_note_bytes(read_note_bytes(path, limit, vault_root=vault_root), limit=limit)
    return "" if decoded is None else decoded


# --- Frontmatter çitleri ve PyYAML SafeLoader compose ---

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


_TAB_NORM_KEYS = ("sensitivity:", "id:")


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


def safe_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and not re.search(r'[\\/:*?"<>|\x00]', name) and ".." not in name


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
