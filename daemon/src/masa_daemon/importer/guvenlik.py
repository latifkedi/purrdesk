"""v0.4 P4: Yerel veri içe aktarma güvenlik ve dosya sistemi sınırları.

Kurallar (plan §4.2, §4.3):
- Ham dosyalar ASLA vault içine kopyalanmaz; yalnızca vault dışındaki `raw_data_dir/<kaynak>/<tarih>/`
  klasörüne akışlı SHA-256 manifestiyle kaydedilir.
- Zip bombası (≤256 MiB açılmış toplam, ≤5000 giriş, oran sınırı + gerçek akışlı bayt sayacı),
  zip-slip (`..`, mutlak/sürücülü yol, kontrol karakteri), zip içi symlink ve dosya sistemi
  symlink/junction/hardlink kesin reddedilir.
- Hata iletileri asla dosya içeriği, sohbet satırı veya kişisel veri taşımaz.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..setup import vault_init
from ..vault.fs_safety import CLOSED_DIRS, fold_part, long_path

MAX_ARCHIVE_BYTES = 256 * 1024 * 1024  # 256 MiB ham dosya / zip üst sınırı
MAX_ZIP_UNCOMPRESSED = 256 * 1024 * 1024  # 256 MiB açılmış toplam üst sınır
MAX_ZIP_ENTRIES = 5_000
MAX_ZIP_RATIO = 100.0
ZIP_RATIO_MIN_BYTES = 1 * 1024 * 1024  # 1 MiB üstü üyelerde sıkıştırma oranı denetlenir
MAX_TEXT_MEMBER_BYTES = 64 * 1024 * 1024  # 64 MiB tek metin/JSON/CSV/HTML akış okuma sınırı
STREAM_CHUNK_BYTES = 65_536
TMP_SUFFIX = ".masa-tmp"

Sensitivity = Literal["E3", "E4"]

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class ImporterError(ValueError):
    """Kullanıcıya gösterilebilir güvenli hata (dosya içeriği veya kişisel veri taşımaz)."""


def clean_text(raw: str, *, max_len: int = 4096, allow_newlines: bool = True) -> str:
    """BOM, NUL, C0/C1 kontrol, bidi (Cf) ve lone surrogate (Cs) karakterlerini temizler; emoji korunur."""
    if not isinstance(raw, str):
        return ""
    s = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for ch in s:
        if ch == "\n":
            out.append("\n" if allow_newlines else " ")
            continue
        if ch == "\t":
            out.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs"):
            continue
        out.append(ch)
    cleaned = "".join(out)
    cleaned = unicodedata.normalize("NFC", cleaned)
    if not allow_newlines:
        cleaned = " ".join(cleaned.split())
    else:
        cleaned = cleaned.strip()
    if len(cleaned) > max_len:
        return cleaned[:max_len].rstrip()
    return cleaned


def clean_inline(raw: str, *, max_len: int = 200) -> str:
    return clean_text(raw, max_len=max_len, allow_newlines=False)


def sanitize_filename(name: str, fallback: str = "export.dat") -> str:
    """Ham dosya adını güvenli, yol ayracı ve kontrol karaktersiz dosya adına indirger."""
    base = clean_inline(Path(name).name, max_len=120)
    base = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not base or base in (".", ".."):
        return fallback
    return base[:120]


def _check_ancestors_no_link(path: Path) -> None:
    """Var olan tüm üst dizinlerde symlink veya NTFS junction olmadığını doğrular."""
    cur = Path(os.path.abspath(str(path)))
    seen: set[str] = set()
    while True:
        key = str(cur).casefold()
        if key in seen:
            break
        seen.add(key)
        if os.path.lexists(vault_init._win_long_str(cur)):
            if vault_init._is_junction_or_symlink(cur):
                raise ImporterError("Dosya yolunda sembolik bağ veya junction bulunamaz")
        if cur.parent == cur:
            break
        cur = cur.parent


def validate_input_file(raw_path: str) -> Path:
    """Kullanıcının seçtiği yerel dışa aktarım dosyasını doğrular (salt okunur; symlink/junction/hardlink/kapalı klasör/UNC reddi)."""
    if not isinstance(raw_path, str) or not raw_path.strip() or any(ord(c) < 32 for c in raw_path):
        raise ImporterError("Dosya yolu boş veya geçersiz")
    raw = unicodedata.normalize("NFC", os.path.expandvars(raw_path.strip().strip('"')))
    if raw.startswith(("\\\\", "//")):
        raise ImporterError("Ağ (UNC) dosya yolları desteklenmez; yerel diskte bir dosya seç")
    path = Path(raw)
    if not path.is_absolute():
        raise ImporterError("Dosya yolu tam yol olmalıdır")
    norm_abs = Path(os.path.abspath(str(path)))
    if norm_abs.parent == norm_abs:
        raise ImporterError("Sürücü kökü seçilemez")

    # Yol parçalarında kapalı klasör (ozel, .depolar) veya üst dizin geçişi olmasın
    if any(part == ".." for part in path.parts):
        raise ImporterError("Dosya yolunda '..' bulunamaz")
    for cand in (path, norm_abs):
        if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
            raise ImporterError("Kapalı/özel klasörlerden (ozel, .depolar) içe aktarma yapılamaz")

    win_path = vault_init._win_long_str(norm_abs)
    if not os.path.lexists(win_path):
        raise ImporterError("Seçilen dosya bulunamadı")

    _check_ancestors_no_link(norm_abs)
    if vault_init._is_junction_or_symlink(norm_abs):
        raise ImporterError("Sembolik bağ veya junction dosyası içe aktarılamaz")

    try:
        st = os.lstat(win_path)
    except OSError as exc:
        raise ImporterError("Seçilen dosya okunamadı") from exc

    if not stat.S_ISREG(st.st_mode):
        raise ImporterError("Seçilen yol normal bir dosya olmalıdır")
    if st.st_nlink > 1:
        raise ImporterError("Hardlink (çoklu bağlantı) içeren dosya reddedildi")
    if st.st_size <= 0:
        raise ImporterError("Seçilen dosya boş")
    if st.st_size > MAX_ARCHIVE_BYTES:
        raise ImporterError(f"Dosya boyutu sınırı ({MAX_ARCHIVE_BYTES // (1024 * 1024)} MiB) aşıldı")

    real = Path(vault_init._strip_win_long(os.path.realpath(win_path)))
    long_real = Path(vault_init._strip_win_long(str(long_path(real))))
    for cand in (real, long_real):
        if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
            raise ImporterError("Kapalı/özel klasörlerden (ozel, .depolar) içe aktarma yapılamaz")
    return real


def validate_raw_data_dir(raw_dir: str | Path, vault_root: Path | None) -> Path:
    """Ham veri klasörünü doğrular; vault içi veya vault'u kapsayan yol kesin reddedilir."""
    try:
        validated = vault_init.validate_vault_path(str(raw_dir), "Ham veri", must_exist=False)
    except vault_init.VaultInitError as exc:
        raise ImporterError(str(exc)) from None
    _check_ancestors_no_link(validated)
    if vault_root is not None:
        v_abs = Path(os.path.abspath(str(vault_root)))
        if vault_init._is_under_prefix(validated, v_abs) or vault_init._is_under_prefix(v_abs, validated):
            raise ImporterError(
                "Ham veri klasörü vault klasörünün içinde (veya vault'u kapsayacak biçimde) olamaz; vault dışında yerel bir klasör seç"
            )
    return validated


def validate_vault_target(vault_root: Path, rel_posix: str, *, sensitivity: Sensitivity) -> Path:
    """Vault yazım hedefini kapalı izin listesiyle doğrular: E3 yalnız `03-kaynaklar/`, E4 yalnız `ozel/`."""
    if not rel_posix or "\\" in rel_posix or rel_posix.startswith("/") or any(ord(c) < 32 for c in rel_posix):
        raise ImporterError("Geçersiz vault hedef yolu")
    parts = [p for p in rel_posix.split("/") if p]
    if len(parts) < 2 or any(p in (".", "..") for p in parts) or not parts[-1].endswith(".md"):
        raise ImporterError("Geçersiz vault not yolu")

    top = fold_part(parts[0])
    if sensitivity == "E4":
        if top != "ozel":
            raise ImporterError("E4 hassas özet notu yalnızca ozel/ klasörüne yazılabilir")
    else:
        if top != "03-kaynaklar":
            raise ImporterError("E3 kaynak özet notu yalnızca 03-kaynaklar/ klasörüne yazılabilir")
        if any(fold_part(p) in CLOSED_DIRS for p in parts):
            raise ImporterError("E3 notu kapalı klasöre yazılamaz")

    _check_ancestors_no_link(vault_root)
    cur = vault_root
    for part in parts[:-1]:
        cur = cur / part
        if os.path.lexists(vault_init._win_long_str(cur)) and vault_init._is_junction_or_symlink(cur):
            raise ImporterError("Vault alt klasörü sembolik bağ veya junction olamaz")
    dest = vault_root / Path(*parts)
    dest_win = vault_init._win_long_str(dest)
    if os.path.lexists(dest_win):
        if vault_init._is_junction_or_symlink(dest):
            raise ImporterError("Hedef vault notu sembolik bağ veya junction olamaz")
        try:
            st = os.lstat(dest_win)
        except OSError as exc:
            raise ImporterError("Hedef vault notu denetlenemedi") from exc
        if st.st_nlink > 1:
            raise ImporterError("Hedef vault notu hardlink olamaz")
    return dest


def validate_zip_member_name(name: str) -> str:
    """Zip-slip (`..`, mutlak yol, sürücü öneki, kontrol karakteri) reddeder; temiz POSIX yol döner."""
    if not isinstance(name, str) or not name or any(ord(c) < 32 for c in name):
        raise ImporterError("Arşiv geçersiz giriş adı içeriyor")
    norm = name.replace("\\", "/")
    if norm.startswith("/") or _WINDOWS_DRIVE_RE.match(norm):
        raise ImporterError("Arşiv mutlak yol içeriyor (zip-slip engellendi)")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ImporterError("Arşiv üst dizin geçişi ('..') içeriyor (zip-slip engellendi)")
    return "/".join(parts)


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


@dataclass
class SafeZipEntry:
    info: zipfile.ZipInfo
    clean_name: str


class SafeZipArchive:
    """Zip bombası, zip-slip ve symlink korumalı akışlı zip okuyucu."""

    def __init__(self, path: Path, *, max_entries: int = MAX_ZIP_ENTRIES, max_total_bytes: int = MAX_ZIP_UNCOMPRESSED) -> None:
        self.path = path
        self.max_entries = max_entries
        self.max_total_bytes = max_total_bytes
        self._zf: zipfile.ZipFile | None = None
        self._entries: list[SafeZipEntry] = []
        self._bytes_read_total = 0

    def __enter__(self) -> SafeZipArchive:
        try:
            zf = zipfile.ZipFile(vault_init._win_long_str(self.path), "r")
        except (zipfile.BadZipFile, OSError, EOFError, ValueError) as exc:
            raise ImporterError("ZIP arşivi bozuk veya okunamadı") from exc
        self._zf = zf
        try:
            infos = zf.infolist()
            if len(infos) > self.max_entries:
                raise ImporterError(f"ZIP arşivi giriş sınırı ({self.max_entries}) aşıldı")
            declared_total = 0
            entries: list[SafeZipEntry] = []
            for info in infos:
                if _is_zip_symlink(info):
                    raise ImporterError("ZIP arşivi sembolik bağ içeriyor (reddedildi)")
                clean_name = validate_zip_member_name(info.filename)
                if info.is_dir():
                    continue
                if not clean_name:
                    continue
                declared_total += max(0, info.file_size)
                if declared_total > self.max_total_bytes:
                    raise ImporterError("ZIP arşivi açılmış boyut sınırı (256 MiB) aşıldı")
                if info.file_size > ZIP_RATIO_MIN_BYTES:
                    ratio = info.file_size / max(1, info.compress_size)
                    if ratio > MAX_ZIP_RATIO:
                        raise ImporterError("ZIP arşivi aşırı sıkıştırma oranı taşıyor (zip bombası engellendi)")
                entries.append(SafeZipEntry(info=info, clean_name=clean_name))
            self._entries = entries
        except Exception:
            zf.close()
            self._zf = None
            raise
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._zf is not None:
            self._zf.close()
            self._zf = None

    @property
    def entries(self) -> list[SafeZipEntry]:
        return self._entries

    def iter_chunks(self, entry: SafeZipEntry, *, max_member_bytes: int = MAX_TEXT_MEMBER_BYTES) -> Iterator[bytes]:
        """Üyeyi 64 KiB parçalar halinde akışla okur; sahte zip başlıklarına karşı gerçek açılan baytı sayar."""
        if self._zf is None:
            raise ImporterError("ZIP arşivi açık değil")
        member_bytes = 0
        try:
            with self._zf.open(entry.info, "r") as stream:
                while True:
                    chunk = stream.read(STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    member_bytes += len(chunk)
                    self._bytes_read_total += len(chunk)
                    if member_bytes > max_member_bytes:
                        raise ImporterError("Arşiv içi dosya okuma boyutu sınırı aşıldı")
                    if self._bytes_read_total > self.max_total_bytes:
                        raise ImporterError("ZIP arşivi gerçek açılmış boyut sınırı (256 MiB) aşıldı")
                    yield chunk
        except ImporterError:
            raise
        except (zipfile.BadZipFile, zlib.error, RuntimeError, OSError, EOFError) as exc:
            raise ImporterError("ZIP içeriği bozuk, şifreli veya okunamadı") from exc

    def read_bytes(self, entry: SafeZipEntry, *, max_member_bytes: int = MAX_TEXT_MEMBER_BYTES) -> bytes:
        buf = bytearray()
        for chunk in self.iter_chunks(entry, max_member_bytes=max_member_bytes):
            buf.extend(chunk)
        return bytes(buf)


def stream_file_sha256_and_size(path: Path) -> tuple[str, int]:
    """Dosyayı 64 KiB akışla okuyup `(sha256_hex, size_bytes)` döner."""
    h = hashlib.sha256()
    total = 0
    try:
        with open(vault_init._win_long_str(path), "rb") as f:
            while True:
                chunk = f.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise ImporterError("Dosya boyutu sınırı aşıldı")
                h.update(chunk)
    except OSError as exc:
        raise ImporterError("Dosya okunamadı") from exc
    return h.hexdigest(), total


def read_regular_file_bytes(path: Path, *, max_bytes: int = MAX_TEXT_MEMBER_BYTES) -> bytes:
    """Normal dosyayı akışla okuyup boyut sınırı içinde döner."""
    buf = bytearray()
    try:
        with open(vault_init._win_long_str(path), "rb") as f:
            while True:
                chunk = f.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                if len(buf) + len(chunk) > max_bytes:
                    raise ImporterError(f"Metin dosyası boyut sınırı ({max_bytes // (1024 * 1024)} MiB) aşıldı")
                buf.extend(chunk)
    except OSError as exc:
        raise ImporterError("Dosya okunamadı") from exc
    return bytes(buf)


def decode_bytes_safe(data: bytes) -> str:
    """UTF-8 BOM / UTF-8 / UTF-16 / cp1254 / latin-1 güvenli metin çözücü."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1254")
        except UnicodeDecodeError:
            return data.decode("latin-1", errors="replace")


def _load_json_dict(path: Path, *, yazilacak: bool = False) -> dict[str, Any]:
    """index/manifest kaydını okur. Dosya var ama okunamıyorsa (kilit, izin) boş saymaz, durur: çağıran boş kaydı
    üstüne yazıp önceki tüm içe aktarma kayıtlarını silerdi. İçerik bozuksa `yazilacak` iken önce yanına yedeklenir."""
    win = vault_init._win_long_str(path)
    if not os.path.isfile(win):
        return {}
    try:
        data = Path(win).read_bytes()
    except OSError as exc:
        raise ImporterError("Ham veri klasöründeki kayıt dosyası okunamadı (başka bir program kullanıyor olabilir); "
                            "biraz sonra yeniden dene") from exc
    try:
        doc = json.loads(data.decode("utf-8-sig"))  # Not Defteri/PowerShell BOM ekleyebilir
    except (ValueError, RecursionError):
        doc = None
    if isinstance(doc, dict):
        return doc
    if yazilacak:
        yedek = path.with_name(f"{path.stem}.bozuk-{hashlib.sha256(data).hexdigest()[:8]}{path.suffix}")
        Path(vault_init._win_long_str(yedek)).write_bytes(data)
    return {}


@dataclass(frozen=True)
class RawArchiveRecord:
    raw_archive_path: Path
    manifest_path: Path
    sha256: str
    size_bytes: int
    copied: bool


def archive_raw_file(
    src: Path,
    raw_data_dir: Path,
    source_id: str,
    today: str,
    *,
    vault_note_rel: str | None,
    import_key: str,
    imported_at: str,
) -> RawArchiveRecord:
    """Ham dosyayı vault dışı `<raw_data_dir>/<source_id>/<today>/` altına akışla ve idempotent arşivler."""
    sha256, size_bytes = stream_file_sha256_and_size(src)
    source_dir = raw_data_dir / source_id
    day_dir = source_dir / today
    index_path = raw_data_dir / "index.json"
    manifest_path = day_dir / "manifest.json"

    index_doc = _load_json_dict(index_path, yazilacak=True)
    by_sha: dict[str, Any] = index_doc.get("by_sha256") if isinstance(index_doc.get("by_sha256"), dict) else {}
    by_key: dict[str, Any] = index_doc.get("by_import_key") if isinstance(index_doc.get("by_import_key"), dict) else {}

    existing_raw_entry = by_sha.get(f"{source_id}:{sha256}")
    copied = False
    archive_path: Path | None = None
    if isinstance(existing_raw_entry, dict) and isinstance(existing_raw_entry.get("archive_path"), str):
        cand = Path(existing_raw_entry["archive_path"])
        if os.path.isfile(vault_init._win_long_str(cand)) and not vault_init._is_junction_or_symlink(cand):
            archive_path = cand
            if isinstance(existing_raw_entry.get("manifest_path"), str):
                manifest_path = Path(existing_raw_entry["manifest_path"])

    if archive_path is None:
        os.makedirs(vault_init._win_long_str(day_dir), exist_ok=True)
        _check_ancestors_no_link(day_dir)
        clean_name = sanitize_filename(src.name, fallback=f"{source_id}.dat")
        dest = day_dir / clean_name
        if os.path.lexists(vault_init._win_long_str(dest)):
            stem = dest.stem
            suffix = dest.suffix
            dest = day_dir / f"{stem}_{sha256[:8]}{suffix}"
        fd, tmp_name = tempfile.mkstemp(prefix=".masa.", suffix=TMP_SUFFIX, dir=vault_init._win_long_str(day_dir))
        tmp_path: str | None = tmp_name
        try:
            with os.fdopen(fd, "wb") as dst_f, open(vault_init._win_long_str(src), "rb") as src_f:
                while True:
                    chunk = src_f.read(STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    dst_f.write(chunk)
                dst_f.flush()
                os.fsync(dst_f.fileno())
            os.replace(tmp_name, vault_init._win_long_str(dest))
            tmp_path = None
        finally:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)
        archive_path = dest
        copied = True

    # Günlük manifest.json güncelle
    os.makedirs(vault_init._win_long_str(manifest_path.parent), exist_ok=True)
    manifest_doc = _load_json_dict(manifest_path, yazilacak=True)
    items: list[dict[str, Any]] = manifest_doc.get("items") if isinstance(manifest_doc.get("items"), list) else []
    item_record = {
        "source_id": source_id,
        "original_name": sanitize_filename(src.name),
        "archive_name": archive_path.name,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "import_key": import_key,
        "vault_note_rel": vault_note_rel,
        "imported_at": imported_at,
    }
    replaced = False
    for i, existing in enumerate(items):
        if isinstance(existing, dict) and existing.get("import_key") == import_key:
            items[i] = item_record
            replaced = True
            break
    if not replaced:
        items.append(item_record)
    manifest_doc = {"surum": 1, "source_id": source_id, "date": today, "items": items}
    vault_init._atomic_write_text(manifest_path, json.dumps(manifest_doc, ensure_ascii=False, indent=2) + "\n")

    # Genel index.json güncelle (yinelenen içe aktarmayı tek adımda bulmak için)
    by_sha[f"{source_id}:{sha256}"] = {
        "archive_path": str(archive_path),
        "manifest_path": str(manifest_path),
        "size_bytes": size_bytes,
        "imported_at": imported_at,
    }
    by_key[import_key] = {
        "source_id": source_id,
        "sha256": sha256,
        "archive_path": str(archive_path),
        "manifest_path": str(manifest_path),
        "vault_note_rel": vault_note_rel,
        "imported_at": imported_at,
    }
    index_out = {"surum": 1, "by_sha256": by_sha, "by_import_key": by_key}
    vault_init._atomic_write_text(index_path, json.dumps(index_out, ensure_ascii=False, indent=2) + "\n")

    return RawArchiveRecord(
        raw_archive_path=archive_path,
        manifest_path=manifest_path,
        sha256=sha256,
        size_bytes=size_bytes,
        copied=copied,
    )


def find_existing_import(raw_data_dir: Path, import_key: str) -> dict[str, Any] | None:
    """`raw_data_dir/index.json` içinde aynı `import_key` kaydı var mı bakar."""
    index_doc = _load_json_dict(raw_data_dir / "index.json")
    by_key = index_doc.get("by_import_key")
    if isinstance(by_key, dict):
        rec = by_key.get(import_key)
        if isinstance(rec, dict):
            return rec
    return None
