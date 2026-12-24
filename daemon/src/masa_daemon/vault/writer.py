"""P30: önerili yazma (Ö12, K5'in çıkış kapısı). Masa'nın vault'a yazdığı TEK yer.

- Kapalı liste: yalnız `projeler/<P>/<P>.md` ("## Şu an çalışan" bölümü) ve `projeler/<P>/<P> - devir.md`
  (Yönetim panosu `projeler/Yönetim/Yönetim - devir.md` bunun bir örneği). ozel/, .depolar/, E4 not, vault dışı,
  junction/symlink/`..` kaçışı, 8.3 kısa ad (`~`), NTFS akışı (`:`), UNC ve sabit bağ (hardlink) REDDEDİLİR.
- Öneri: okunan baytların sha256'sı + fark. Uygulama: dosya kilit altında yeniden okunur; sha farklıysa YAZILMAZ,
  güncel içerikle yeni fark döner (çakışma). Yazım aynı dizinde geçici dosya + fsync + os.replace (yarım dosya yok).
- Satır sonları (CRLF/LF, karışık), BOM ve UTF-8 korunur: yalnız değişen satırın içeriği değişir.
- Her yazma denetim izine (vault_writes) düşer: yol, önceki/yeni sha256, kim, ne. İçerik loglanmaz.
"""

import difflib
import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .cards import CLOSED_DIRS, _fold, is_visible
from .gate import read_note_bytes

LOG = logging.getLogger("masa.vault.write")
MAX_BYTES = 2_000_000
MAX_DIFF_LINES = 300
LOCK_WAIT_S = 5.0
REPLACE_TRIES = 6
TMP_SUFFIX = ".masa-tmp"
TMP_STALE_S = 60.0
_BOM = b"\xef\xbb\xbf"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class WriteRefused(Exception):
    """code: forbidden | not_found | too_large | encoding | busy | bad_request"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _key(text: str) -> str:
    return nfc(text).casefold()


# --- yol denetimi ---

def _is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def check_path(vault_root: Path, rel: str) -> Path:
    """`rel` kapalı listedeyse dosyanın gerçek yolunu döner; değilse WriteRefused('forbidden'|'not_found')."""
    if not isinstance(rel, str) or not rel or len(rel) > 400 or "\x00" in rel:
        raise WriteRefused("forbidden", "geçersiz yol")
    raw_parts = PureWindowsPath(rel).parts  # diske bu biçimle erişilir (NFD klasör adı NFC'ye çevrilirse bulunmaz)
    rel = nfc(rel)
    if ":" in rel or rel.startswith(("\\", "/")) or "~" in rel:
        raise WriteRefused("forbidden", "yol izinli değil (sürücü, akış, UNC ya da kısa ad)")
    pure = PureWindowsPath(rel)
    if pure.is_absolute() or pure.drive or pure.root:
        raise WriteRefused("forbidden", "mutlak yol izinli değil")
    parts = pure.parts
    if any(p in (".", "..") or p != p.strip() or p.endswith(".") for p in parts):
        raise WriteRefused("forbidden", "yol izinli değil")
    if any(_fold(p) in CLOSED_DIRS for p in parts):
        raise WriteRefused("forbidden", "kapalı klasör")
    if len(parts) != 3 or parts[0] != "projeler" or parts[2] not in (f"{parts[1]}.md", f"{parts[1]} - devir.md"):
        raise WriteRefused("forbidden", "kapalı liste dışında")
    if len(raw_parts) != len(parts):
        raise WriteRefused("forbidden", "yol izinli değil")
    root = Path(vault_root)
    cur = root
    for part in raw_parts:  # hiçbir bileşen bağlantı (junction/symlink) olamaz
        cur = cur / part
        if _is_link(cur):
            raise WriteRefused("forbidden", "bağlantı üzerinden yazma izinli değil")
    try:
        real_root = Path(os.path.realpath(root, strict=True))
        real = Path(os.path.realpath(root / Path(*raw_parts), strict=True))
    except OSError:
        raise WriteRefused("not_found", "dosya yok") from None
    try:
        real_parts = real.relative_to(real_root).parts
    except ValueError:
        raise WriteRefused("forbidden", "vault dışında") from None
    if [_key(p) for p in real_parts] != [_key(p) for p in parts]:
        raise WriteRefused("forbidden", "yol başka bir dosyaya çözülüyor")
    st = os.lstat(real)
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & _REPARSE:
        raise WriteRefused("forbidden", "düz dosya değil")
    if st.st_nlink > 1:
        raise WriteRefused("forbidden", "sabit bağlı dosyaya yazılmaz")
    return real


# --- metin ---

@dataclass
class Doc:
    raw: bytes
    sha: str
    bom: bool
    text: str
    nl: str


def read_doc(path: Path, *, vault_root: Path | None = None) -> Doc:
    try:
        raw = read_note_bytes(path, MAX_BYTES, vault_root=vault_root)
    except FileNotFoundError:
        raise WriteRefused("not_found", "dosya yok") from None
    except OSError:
        raise WriteRefused("forbidden", "dosya güvenli okunamadı (bağ/değişim)") from None
    if len(raw) > MAX_BYTES:
        raise WriteRefused("too_large", "dosya çok büyük (2 MB üstü); elle düzenleyin")
    bom = raw.startswith(_BOM)
    try:
        text = raw[3:].decode("utf-8") if bom else raw.decode("utf-8")
    except UnicodeDecodeError:
        raise WriteRefused("encoding", "dosya UTF-8 değil; bozmamak için yazılmadı") from None
    return Doc(raw, sha256(raw), bom, text, "\r\n" if "\r\n" in text else "\n")


def encode(doc: Doc, text: str) -> bytes:
    return (_BOM if doc.bom else b"") + text.encode("utf-8")


_LINE = re.compile(r"[^\n]*\n|[^\n]+$")


def split_lines(text: str) -> list[str]:
    """Satırlar sonlarıyla (\\r\\n, \\n ya da yok); "".join(...) == text."""
    return _LINE.findall(text)


def body(line: str) -> str:
    return line.rstrip("\r\n")


def ending(line: str) -> str:
    return line[len(body(line)):]


class EditError(WriteRefused):
    pass


def diff(old: str, new: str) -> tuple[list[tuple[str, str]], bool]:
    """(işlem, metin) listesi: ctx | del | add | hunk; çok uzunsa kesilir."""
    out: list[tuple[str, str]] = []
    a = [body(x) for x in split_lines(old)]
    b = [body(x) for x in split_lines(new)]
    for line in difflib.unified_diff(a, b, n=2, lineterm=""):
        if line.startswith(("---", "+++")):
            continue
        op = {"@": "hunk", "-": "del", "+": "add"}.get(line[:1], "ctx")
        out.append((op, line[1:] if op != "hunk" else line))
    if len(out) > MAX_DIFF_LINES:
        return out[:MAX_DIFF_LINES], True
    return out, False


# --- kilit ve atomik yazım ---

_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


@contextmanager
def file_lock(real: Path, lock_dir: Path | None) -> Iterator[None]:
    """Süreç içi kilit + (lock_dir varsa) süreçler arası kilit dosyası. Kilit dosyası vault'a yazılmaz."""
    key = _key(str(real))
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=LOCK_WAIT_S):
        raise WriteRefused("busy", "aynı dosyaya başka bir yazma sürüyor")
    fh = None
    try:
        if lock_dir is not None:
            lock_dir.mkdir(parents=True, exist_ok=True)
            fh = open(lock_dir / (hashlib.sha1(key.encode()).hexdigest() + ".lock"), "a+b")
            _os_lock(fh)
        yield
    finally:
        if fh is not None:
            _os_unlock(fh)
            fh.close()
        lock.release()


def _os_lock(fh) -> None:
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() > deadline:
                raise WriteRefused("busy", "dosya kilidi alınamadı (başka bir Purrdesk yazıyor)") from None
            time.sleep(0.05)


def _os_unlock(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _clean_stale_tmp(target: Path) -> None:
    """Önceki çöküşten kalan geçici dosyalar (yalnız bu dosyanınkiler, 60 sn'den eski)."""
    now = time.time()
    try:
        for f in target.parent.glob(f".{glob_escape(target.name)}.*{TMP_SUFFIX}"):
            try:
                if now - f.stat().st_mtime > TMP_STALE_S:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def glob_escape(name: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", name)


class Conflict(Exception):
    pass


def _current_sha(target: Path, vault_root: Path | None) -> str:
    try:
        return sha256(read_note_bytes(target, MAX_BYTES, vault_root=vault_root))
    except PermissionError:
        raise  # başka program tutuyor: çağıran bekleyip yeniden dener
    except OSError:
        raise WriteRefused("forbidden", "hedef dosya güvenli doğrulanamadı") from None


def atomic_replace(target: Path, data: bytes, expect_sha: str, *, before_replace: Callable[[], None] = lambda: None,
                   vault_root: Path | None = None) -> None:
    """Aynı dizinde geçici dosya → fsync → son an sha denetimi → os.replace. Hata olursa hedef olduğu gibi kalır."""
    _clean_stale_tmp(target)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=TMP_SUFFIX, dir=target.parent)
    tmp_path: Path | None = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        before_replace()  # testler için: tam burada güç kesilmesi / araya giren yazma
        for attempt in range(REPLACE_TRIES):
            try:
                # Her denemede yeniden bakılır: dosyayı tutan editör, biz beklerken notu kaydetmiş olabilir.
                if _current_sha(target, vault_root) != expect_sha:
                    raise Conflict()
                os.replace(tmp_path, target)
                tmp_path = None
                return
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise WriteRefused("busy", "dosya başka bir program tarafından kilitli; biraz sonra yeniden "
                                               "deneyin") from None
                time.sleep(0.05 * (attempt + 1))
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


# --- öneri ve uygulama ---

@dataclass
class Proposal:
    path: str
    sha: str
    diff: list[tuple[str, str]]
    truncated: bool


@dataclass
class Applied:
    status: str  # written | conflict | unchanged
    sha: str
    proposal: Proposal | None = None
    message: str | None = None


Transform = Callable[[str], str]
Audit = Callable[[str, str, str, str, str], None]  # yol, önceki sha, yeni sha, kim, ne


class VaultWriter:
    def __init__(self, vault_root: Path, lock_dir: Path | None = None,
                 audit: Audit = lambda *_a: None) -> None:
        self.root, self.lock_dir, self.audit = Path(vault_root), lock_dir, audit
        self.before_replace: Callable[[], None] = lambda: None  # testler için kanca

    def _load(self, rel: str) -> tuple[Path, Doc]:
        real = check_path(self.root, rel)
        doc = read_doc(real, vault_root=self.root)
        if not is_visible(doc.raw):
            raise WriteRefused("forbidden", "not E4 ya da gizlilik alanı okunamıyor")
        return real, doc

    def _proposal(self, rel: str, doc: Doc, transform: Transform) -> tuple[Proposal, str]:
        new = transform(doc.text)
        lines, cut = diff(doc.text, new)
        return Proposal(nfc(rel).replace("\\", "/"), doc.sha, lines, cut), new

    def read(self, rel: str) -> Doc:
        return self._load(rel)[1]

    def propose(self, rel: str, transform: Transform) -> Proposal:
        _real, doc = self._load(rel)
        prop = self._proposal(rel, doc, transform)[0]
        LOG.info("vault önerisi: %s (%d fark satırı, kesik=%s)", prop.path, len(prop.diff), prop.truncated)
        return prop

    def apply(self, rel: str, transform: Transform, base_sha: str, actor: str, action: str) -> Applied:
        real = check_path(self.root, rel)
        with file_lock(real, self.lock_dir):
            _real, doc = self._load(rel)
            if doc.sha != base_sha:
                try:
                    prop = self._proposal(rel, doc, transform)[0]
                except EditError as e:
                    return Applied("conflict", doc.sha, None, e.message)
                LOG.warning("vault çakışması: %s (dosya bakarken değişti)", prop.path)
                return Applied("conflict", doc.sha, prop, "dosya siz bakarken değişti")
            prop, new = self._proposal(rel, doc, transform)
            if new == doc.text:
                return Applied("unchanged", doc.sha)
            data = encode(doc, new)
            try:
                atomic_replace(real, data, doc.sha, before_replace=self.before_replace, vault_root=self.root)
            except Conflict:
                cur = read_doc(real, vault_root=self.root)
                try:
                    fresh = self._proposal(rel, cur, transform)[0]
                except EditError as e:
                    return Applied("conflict", cur.sha, None, e.message)
                LOG.warning("vault çakışması: %s (yazım sırasında değişti)", fresh.path)
                return Applied("conflict", cur.sha, fresh, "dosya yazım sırasında değişti")
            new_sha = sha256(data)
            self.audit(prop.path, doc.sha, new_sha, actor, action)
            # Yalnız göreli yol, eylem ve kısa sha; dosya içeriği asla loglanmaz.
            LOG.info("vault yazıldı: %s (%s) %s→%s", prop.path, action, doc.sha[:8], new_sha[:8])
            return Applied("written", new_sha)
