"""Vault dosya sistemi güvenlik kontrolleri (daemon + MCP ortak katman).

Yol normalizasyonu, `fold_part`, `ozel`/`.depolar` dışlama, symlink/junction/hardlink reddi,
`projeler/` güvenli taraması ve açılmış dosya tanıtıcısı (TOCTOU) üzerinden katı UTF-8 okuma.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

CLOSED_DIRS = frozenset({"ozel", ".depolar"})
MAX_NOTE_BYTES = 400_000

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_SHORT_83 = re.compile(r"~\d")


# --- Metin ve ad normalizasyonu ---

def clean_text(text: str) -> str:
    """NFKC + Cf (sıfır genişlik, yön işareti) silme + casefold + birleşik nokta (İ) temizliği."""
    return "".join(
        c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
    ).casefold().replace("\u0307", "")


def fold_part(part: str) -> str:
    """Yol bileşeni ve kimlik eşleme katlaması: NFKC, Cf silme, casefold, ö->o, sondaki nokta/boşluk."""
    t = clean_text(part).replace("ö", "o").strip().rstrip(". ")
    return t or part


def safe_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and not re.search(r'[\\/:*?"<>|\x00]', name) and ".." not in name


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
        if _WIN_INFO_CLS is None or _WIN_BASIC_CLS is None:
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

            _WIN_INFO_CLS = _BY_HANDLE_FILE_INFORMATION
            _WIN_BASIC_CLS = _FILE_BASIC_INFO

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
            wintypes.HANDLE, ctypes.POINTER(_WIN_INFO_CLS),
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
