"""Paket C: Notlara eklenen resim ve videolar için içerik-adresli depo, sihirli bayt doğrulama ve imzalı URL.

Depolama yolu: `<data_dir>/notes-media/<ilk2>/<sha256>.<uzantı>` (git dışı).
Güvenlik:
- Tür yalnız sihirli baytlardan belirlenir (uzantı ve istemci Content-Type güvenilmez); SVG/HTML reddedilir.
- Akışla yazma + akışla SHA-256 + geçici dosya (.tmp/*.part) + atomik os.replace: sınır aşımında veya disk
  hatasında yarım dosya kalmaz.
- Kısa ömürlü medyaya özgü HMAC-SHA256 URL'ler: ana daemon token'ı URL'de taşınmaz; süresi dolmuş/oynanmış URL 403.
- Yol geçişi koruması: sha256 yalnız 64 küçük hex, çözülen yol media_dir altında doğrulanır.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import hmac
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from .config import NoteMediaConfig
from .db.store import Database, SafeModeError

LOG = logging.getLogger("masa.note_media")

SIGN_TTL_S = 300  # 5 dakika: <img>/<video> başlık gönderemez, ana token URL'de taşınmaz
SNIFF_BYTES = 4096
STREAM_CHUNK = 64 * 1024
MAX_FILENAME_CHARS = 255

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_SIG_RE = re.compile(r"^[0-9a-f]{64}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_RANGE_RE = re.compile(r"bytes=([0-9]{0,15})-([0-9]{0,15})")
_EXP_RE = re.compile(r"[0-9]{1,12}")

# ISO BMFF / MP4 video markaları (SVG/AVIF/HEIC vb. değil)
_MP4_BRANDS = frozenset({
    b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6",
    b"mp41", b"mp42", b"avc1", b"M4V ", b"M4VH", b"M4VP",
    b"MSNV", b"f4v ", b"dash", b"qt  ",
    b"NDAS", b"NDSC", b"NDSH", b"NDSM", b"NDSP", b"NDSS",
    b"NDXC", b"NDXH", b"NDXM", b"NDXP", b"NDXS",
})

_ALLOWED_EXTS = frozenset({"png", "jpg", "gif", "webp", "mp4", "webm"})


@dataclass(frozen=True)
class MediaSpec:
    mime: str
    ext: str
    kind: Literal["image", "video"]


@dataclass(frozen=True)
class UploadedMedia:
    sha256: str
    mime: str
    ext: str
    kind: Literal["image", "video"]
    size_bytes: int
    original_name: str
    created_at: int
    url: str
    url_expires_at: int


class MediaError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now_s() -> int:
    return int(time.time())


def _now_ms() -> int:
    return int(time.time() * 1000)


def validate_sha256(raw: object) -> str:
    """Yalnız 64 küçük hex karakter kabul eder; yol geçişi ('..', '/', '\\') anında reddedilir."""
    if not isinstance(raw, str) or not _SHA_RE.fullmatch(raw):
        raise MediaError("bad_request", "geçersiz medya kimliği", 400)
    return raw


def detect_media(head: bytes) -> MediaSpec | None:
    """İlk baytlardan izinli medya türünü çıkarır; uzantıya güvenmez. SVG/HTML vb. None döner."""
    if not head:
        return None
    # Asgari uzunluk: kesik görüntü (başlık yarım) kabul edilmez; akışta head büyüdükçe yeniden denenir.
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        # IHDR parçası (4 bayt uzunluk + "IHDR" + 13 bayt) ve sıfır olmayan genişlik/yükseklik
        if (len(head) >= 33 and head[12:16] == b"IHDR"
                and int.from_bytes(head[16:20], "big") > 0 and int.from_bytes(head[20:24], "big") > 0):
            return MediaSpec("image/png", "png", "image")
        return None
    if len(head) >= 11 and head[:3] == b"\xff\xd8\xff" and head[3] >= 0xC0:
        return MediaSpec("image/jpeg", "jpg", "image")
    if len(head) >= 13 and head[:6] in (b"GIF87a", b"GIF89a"):
        return MediaSpec("image/gif", "gif", "image")
    if len(head) >= 20 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return MediaSpec("image/webp", "webp", "image")
    if len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in _MP4_BRANDS:
        return MediaSpec("video/mp4", "mp4", "video")
    if len(head) >= 16 and head[:4] == b"\x1a\x45\xdf\xa3":
        # EBML DocType elemanı (0x42 0x82 + boyut baytı + "webm") ilk 4 KiB içinde olmalı
        idx = head.find(b"\x42\x82", 4, SNIFF_BYTES)
        if idx != -1 and idx + 7 <= len(head) and head[idx + 3:idx + 7] == b"webm":
            return MediaSpec("video/webm", "webm", "video")
    return None


def kind_for_mime(mime: str) -> Literal["image", "video"]:
    return "video" if mime.startswith("video/") else "image"


def sanitize_original_name(raw: str | None, fallback_ext: str) -> str:
    """Özgün dosya adını temizler: Türkçe ve boşluklar korunur, yol/kontrol karakterleri atılır."""
    if not isinstance(raw, str):
        return f"medya.{fallback_ext}"
    cleaned = _CTRL_RE.sub("", raw).strip()
    # Hem POSIX hem Windows ayırıcılarını kes; yalnız son bileşen kalsın
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if cleaned in ("", ".", ".."):
        return f"medya.{fallback_ext}"
    if len(cleaned) > MAX_FILENAME_CHARS:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and len(ext) <= 10:
            cleaned = stem[: MAX_FILENAME_CHARS - len(ext) - 1] + "." + ext
        else:
            cleaned = cleaned[:MAX_FILENAME_CHARS]
    return cleaned


def parse_range(header: str, total_size: int) -> tuple[int, int] | None:
    """HTTP Range başlığını (tek bayt aralığı) ayrıştırır. Geçersiz/sınır dışıysa None."""
    if total_size <= 0:
        return None
    m = _RANGE_RE.fullmatch(header.strip())
    if not m:
        return None
    start_s, end_s = m.group(1), m.group(2)
    if not start_s and not end_s:
        return None
    if not start_s:
        suffix = int(end_s)
        if suffix <= 0:
            return None
        start = max(0, total_size - suffix)
        end = total_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else total_size - 1
        if start >= total_size or start > end:
            return None
        end = min(end, total_size - 1)
    return start, end


class MediaSigner:
    """Kısa ömürlü, medyaya özgü HMAC-SHA256 URL imzalayıcı. Ana token'ı URL'de taşımaz."""

    def __init__(self, token: str, *, ttl_s: int = SIGN_TTL_S, now_fn: Callable[[], int] = _now_s) -> None:
        self._key = hmac.new(token.encode("utf-8"), b"masa-note-media-v1", hashlib.sha256).digest()
        self.ttl_s = ttl_s
        self._now = now_fn

    def _mac(self, sha256: str, exp: int) -> str:
        return hmac.new(self._key, f"{sha256}:{exp}".encode("ascii"), hashlib.sha256).hexdigest()

    def sign(self, sha256: str, *, ttl_s: int | None = None) -> tuple[str, int]:
        sha = validate_sha256(sha256)
        exp = self._now() + (self.ttl_s if ttl_s is None else ttl_s)
        sig = self._mac(sha, exp)
        return f"/media/notes/{sha}?exp={exp}&sig={sig}", exp * 1000

    def verify(self, sha256: str, exp_raw: str | None, sig_raw: str | None) -> bool:
        if not isinstance(sha256, str) or not _SHA_RE.fullmatch(sha256):
            return False
        if not isinstance(sig_raw, str) or not _SIG_RE.fullmatch(sig_raw):
            return False
        if not isinstance(exp_raw, str) or not _EXP_RE.fullmatch(exp_raw):
            return False
        exp = int(exp_raw)
        if exp < self._now():
            return False
        expected = self._mac(sha256, exp)
        return hmac.compare_digest(sig_raw, expected)


class NoteMediaStore:
    """İçerik-adresli medya deposu: akışla yazma, atomik yerleştirme, çöp toplayıcı ve sunum."""

    def __init__(self, media_dir: Path, db: Database, cfg: NoteMediaConfig, signer: MediaSigner) -> None:
        self.media_dir = media_dir.resolve()
        self.tmp_dir = self.media_dir / ".tmp"
        self.db = db
        self.cfg = cfg
        self.signer = signer
        self._io_lock = threading.RLock()
        self._now_ms: Callable[[], int] = _now_ms

    def _safe_blob_path(self, sha256: str, ext: str) -> Path:
        sha = validate_sha256(sha256)
        if ext not in _ALLOWED_EXTS:
            raise MediaError("bad_request", "geçersiz medya uzantısı", 400)
        target = (self.media_dir / sha[:2] / f"{sha}.{ext}").resolve()
        if not target.is_relative_to(self.media_dir):
            raise MediaError("bad_request", "geçersiz medya yolu", 400)
        return target

    def _limit_for(self, kind: Literal["image", "video"]) -> tuple[int, str]:
        if kind == "image":
            return self.cfg.max_image_bytes, f"resim çok büyük (en çok {self.cfg.max_image_mb} MB)"
        return self.cfg.max_video_bytes, f"video çok büyük (en çok {self.cfg.max_video_mb} MB)"

    def _open_tmp(self) -> tuple[Path, object]:
        try:
            self.tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = self.tmp_dir / f"{uuid.uuid4().hex}.part"
            return tmp_path, tmp_path.open("wb")
        except OSError as e:
            raise self._os_error(e) from None

    @staticmethod
    def _os_error(exc: OSError) -> MediaError:
        if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (112, 39):
            return MediaError("disk_full", "disk dolu: medya kaydedilemedi", 507)
        return MediaError("io_error", "medya diske yazılamadı", 500)

    def _write_chunk(self, fh, data: bytes) -> None:
        try:
            fh.write(data)
        except OSError as e:
            raise self._os_error(e) from None

    def _finalize_file(self, tmp_path: Path, sha: str, spec: MediaSpec, total: int, ts_ms: int) -> None:
        """Geçici dosyayı atomik olarak hedefe taşır ve media_blobs tablosuna kaydeder."""
        with self._io_lock:
            dest = self._safe_blob_path(sha, spec.ext)
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() and dest.stat().st_size == total:
                    tmp_path.unlink(missing_ok=True)
                else:
                    try:
                        os.replace(tmp_path, dest)
                    except OSError as e:
                        # Windows eşzamanlı aynı içerik yarışı: diğer yazıcı atomik olarak yerleştirdiyse koru
                        if dest.exists() and dest.stat().st_size == total:
                            tmp_path.unlink(missing_ok=True)
                        else:
                            raise self._os_error(e) from None
            except OSError as e:
                raise self._os_error(e) from None

            try:
                self.db.with_conn(
                    lambda c: c.execute(
                        "INSERT INTO media_blobs (sha256, mime, ext, size_bytes, created_at, last_uploaded_at) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(sha256) DO UPDATE SET last_uploaded_at = excluded.last_uploaded_at",
                        (sha, spec.mime, spec.ext, total, ts_ms, ts_ms),
                    ),
                    write=True,
                )
            except SafeModeError:
                raise MediaError("internal", "veritabanı güvenli kipte, medya kaydedilmedi", 503) from None
            except sqlite3.Error as e:
                raise MediaError("internal", f"medya kaydedilemedi: {type(e).__name__}", 500) from None

    async def save_stream(
        self,
        chunks: AsyncIterator[bytes],
        *,
        original_name: str | None = None,
        content_length: int | None = None,
    ) -> UploadedMedia:
        """Akışı belleğe tümüyle almadan doğrular, SHA-256 hesaplar ve atomik olarak kaydeder."""
        if self.db.safe_mode:
            raise MediaError("internal", "veritabanı güvenli kipte, medya kaydedilmedi", 503)
        head = bytearray()
        spec: MediaSpec | None = None
        limit = 0
        limit_msg = ""
        hasher = hashlib.sha256()
        total = 0
        tmp_path: Path | None = None
        fh = None

        try:
            async for raw_chunk in chunks:
                if not raw_chunk:
                    continue
                if spec is None:
                    head.extend(raw_chunk)
                    # İlk 4 KiB gelmeden kesin tanınabiliyorsa (PNG/JPEG/GIF/WEBP/MP4) hemen geç;
                    # WEBM/red için en az SNIFF_BYTES topla ya da akış bitince kontrol et.
                    detected = detect_media(bytes(head))
                    if detected is None and len(head) < SNIFF_BYTES:
                        continue
                    if detected is None:
                        raise MediaError(
                            "unsupported_media",
                            "desteklenmeyen dosya türü (yalnız PNG, JPEG, GIF, WEBP, MP4, WEBM)",
                            415,
                        )
                    spec = detected
                    limit, limit_msg = self._limit_for(spec.kind)
                    if content_length is not None and content_length > limit:
                        raise MediaError("payload_too_large", limit_msg, 413)
                    if len(head) > limit:
                        raise MediaError("payload_too_large", limit_msg, 413)
                    tmp_path, fh = await asyncio.to_thread(self._open_tmp)
                    data = bytes(head)
                    head.clear()
                    hasher.update(data)
                    total += len(data)
                    await asyncio.to_thread(self._write_chunk, fh, data)
                else:
                    total += len(raw_chunk)
                    if total > limit:
                        raise MediaError("payload_too_large", limit_msg, 413)
                    hasher.update(raw_chunk)
                    await asyncio.to_thread(self._write_chunk, fh, raw_chunk)

            if spec is None:
                if not head:
                    raise MediaError("bad_request", "boş dosya yüklenemez", 400)
                detected = detect_media(bytes(head))
                if detected is None:
                    raise MediaError(
                        "unsupported_media",
                        "desteklenmeyen dosya türü (yalnız PNG, JPEG, GIF, WEBP, MP4, WEBM)",
                        415,
                    )
                spec = detected
                limit, limit_msg = self._limit_for(spec.kind)
                if len(head) > limit:
                    raise MediaError("payload_too_large", limit_msg, 413)
                tmp_path, fh = await asyncio.to_thread(self._open_tmp)
                data = bytes(head)
                head.clear()
                hasher.update(data)
                total += len(data)
                await asyncio.to_thread(self._write_chunk, fh, data)

            assert fh is not None and tmp_path is not None

            def _flush_close(file_obj) -> None:
                try:
                    file_obj.flush()
                    os.fsync(file_obj.fileno())
                except OSError as e:
                    raise self._os_error(e) from None
                finally:
                    file_obj.close()

            await asyncio.to_thread(_flush_close, fh)
            fh = None

            sha = hasher.hexdigest()
            ts_ms = self._now_ms()
            await asyncio.to_thread(self._finalize_file, tmp_path, sha, spec, total, ts_ms)
            tmp_path = None  # taşındı ya da temizlendi
            clean_name = sanitize_original_name(original_name, spec.ext)
            url, exp_ms = self.signer.sign(sha)
            return UploadedMedia(
                sha256=sha, mime=spec.mime, ext=spec.ext, kind=spec.kind,
                size_bytes=total, original_name=clean_name, created_at=ts_ms,
                url=url, url_expires_at=exp_ms,
            )
        finally:
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def lookup_blob(self, sha256: str) -> tuple[Path, str, int] | None:
        """Geçerli bir sha256 için (dosya_yolu, mime, boyut) döner; yoksa None."""
        sha = validate_sha256(sha256)
        try:
            row = self.db.with_conn(
                lambda c: c.execute(
                    "SELECT mime, ext, size_bytes FROM media_blobs WHERE sha256 = ?", (sha,)
                ).fetchone(),
                write=False,
            )
        except sqlite3.Error:
            return None
        if not row:
            return None
        mime, ext, _size = row
        try:
            path = self._safe_blob_path(sha, ext)
        except MediaError:
            return None
        if not path.is_file():
            return None
        return path, mime, path.stat().st_size

    def open_blob(self, sha256: str) -> tuple[BinaryIO, str, int] | None:
        """Blob dosyasını yanıt başlamadan açar: (tutamak, mime, boyut). Yoksa/silindiyse None."""
        found = self.lookup_blob(sha256)
        if found is None:
            return None
        path, mime, _size = found
        try:
            fh = path.open("rb")
        except OSError:
            return None
        try:
            size = os.fstat(fh.fileno()).st_size
        except OSError:
            fh.close()
            return None
        return fh, mime, size

    def _grace_cutoff_ms(self) -> int:
        """Bu damgadan eski (<=) başvurusuz blob silinebilir. Saat geri giderse damga kesim noktasından büyük
        kalır ve blob korunur (muafiyet asla negatif/erken bitmez)."""
        return self._now_ms() - self.cfg.gc_grace_s * 1000

    def _remove_file_and_empty_dir(self, path: Path) -> bool:
        removed = False
        try:
            if path.exists():
                path.unlink()
                removed = True
        except OSError:
            LOG.warning("medya dosyası silinemedi: %s", path.name)
            return False
        parent = path.parent
        if parent != self.media_dir:
            try:
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
        return removed

    def gc_candidates(self, shas: Iterable[str]) -> int:
        """Verilen sha256'lardan hiçbir notun başvurmadıklarını DB ve diskten siler."""
        unique = [s for s in dict.fromkeys(shas) if isinstance(s, str) and _SHA_RE.fullmatch(s)]
        if not unique or self.db.safe_mode:
            return 0
        removed = 0
        cutoff = self._grace_cutoff_ms()
        with self._io_lock:
            for sha in unique:
                try:
                    ext = self.db.with_conn(
                        lambda c, h=sha: self._delete_if_unreferenced(c, h, cutoff), write=True)
                except (SafeModeError, sqlite3.Error):
                    continue
                if ext is not None:
                    try:
                        path = self._safe_blob_path(sha, ext)
                    except MediaError:
                        continue
                    if self._remove_file_and_empty_dir(path):
                        removed += 1
        return removed

    @staticmethod
    def _delete_if_unreferenced(conn: sqlite3.Connection, sha: str, cutoff_ms: int) -> str | None:
        conn.execute("BEGIN IMMEDIATE")
        try:
            (refs,) = conn.execute("SELECT COUNT(*) FROM note_media WHERE sha256 = ?", (sha,)).fetchone()
            if refs > 0:
                conn.execute("COMMIT")
                return None
            row = conn.execute("SELECT ext FROM media_blobs WHERE sha256 = ? AND last_uploaded_at <= ?", (sha, cutoff_ms)
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute("DELETE FROM media_blobs WHERE sha256 = ?", (sha,))
            conn.execute("COMMIT")
            return str(row[0])
        except BaseException:
            conn.execute("ROLLBACK")
            raise

    def gc_startup(self) -> int:
        """Açılış çöp toplayıcısı: yarım .part dosyaları, başvurusuz media_blobs ve yetim disk dosyaları."""
        removed = 0
        with self._io_lock:
            if self.tmp_dir.is_dir():
                for part in self.tmp_dir.iterdir():
                    if part.is_file():
                        try:
                            part.unlink()
                            removed += 1
                        except OSError:
                            pass
            if self.db.safe_mode:
                return removed
            try:
                cutoff = self._grace_cutoff_ms()
                orphan_rows = self.db.with_conn(lambda c: self._purge_unreferenced_blobs(c, cutoff), write=True)
                live_shas = self.db.with_conn(
                    lambda c: {r[0] for r in c.execute("SELECT sha256 FROM media_blobs").fetchall()},
                    write=False,
                )
            except (SafeModeError, sqlite3.Error):
                return removed

            for sha, ext in orphan_rows:
                try:
                    path = self._safe_blob_path(sha, ext)
                except MediaError:
                    continue
                if self._remove_file_and_empty_dir(path):
                    removed += 1

            # Diskte kalıp DB'de hiç olmayan yetim dosyaları da temizle
            if self.media_dir.is_dir():
                for sub in list(self.media_dir.iterdir()):
                    if sub.name == ".tmp" or not sub.is_dir():
                        continue
                    for f in list(sub.iterdir()):
                        if not f.is_file():
                            continue
                        stem = f.stem
                        if not _SHA_RE.fullmatch(stem) or stem not in live_shas:
                            if self._remove_file_and_empty_dir(f):
                                removed += 1
        return removed

    @staticmethod
    def _purge_unreferenced_blobs(conn: sqlite3.Connection, cutoff_ms: int) -> list[tuple[str, str]]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(
                "SELECT b.sha256, b.ext FROM media_blobs b "
                "WHERE b.last_uploaded_at <= ? "
                "AND NOT EXISTS (SELECT 1 FROM note_media nm WHERE nm.sha256 = b.sha256)",
                (cutoff_ms,),
            ).fetchall()
            if rows:
                conn.execute(
                    "DELETE FROM media_blobs WHERE NOT EXISTS "
                    "(SELECT 1 FROM note_media nm WHERE nm.sha256 = media_blobs.sha256) "
                    "AND last_uploaded_at <= ?",
                    (cutoff_ms,),
                )
            conn.execute("COMMIT")
            return [(str(r[0]), str(r[1])) for r in rows]
        except BaseException:
            conn.execute("ROLLBACK")
            raise
