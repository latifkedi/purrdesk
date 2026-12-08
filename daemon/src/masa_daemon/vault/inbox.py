"""Vault'a tek yazma: `inbox.md` sonuna tek satır (ADR 0020). v1 `append_inbox` taşındı.

Süreçler arası güvenlik: oku-değiştir-yaz yok. Ekleme kipinde (O_APPEND) tek `write` çağrısıyla tam satır
yazılır; sondaki satır sonu kontrolü ile yazım, vault dışındaki bir kilit dosyasıyla (msvcrt) sıralanır.
Kilit dosyası geçici klasördedir: vault'a ek dosya düşmez.
"""

import hashlib
import msvcrt
import os
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import date
from pathlib import Path

TEXT_MAX = 2000
LOCK_TIMEOUT = 3.0
_LOCK = threading.Lock()  # süreç içi tek yazıcı
_KEEP_FORMAT = frozenset("\u200c\u200d")  # ZWNJ/ZWJ: Farsça/Arapça yazım için kalır


def _clean(text: str) -> str:
    """Denetim (Cc) ve biçim (Cf: çift yönlü, sıfır genişlikli, etiket...) karakterlerini atar
    (ZWNJ/ZWJ hariç); boşlukları tek aralığa indirir."""
    kept = "".join(
        c for c in text
        if c.isspace() or c in _KEEP_FORMAT or unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(kept.split())[:TEXT_MAX]


@contextmanager
def _file_lock(inbox: Path):
    key = hashlib.sha1(str(inbox.resolve()).casefold().encode("utf-8")).hexdigest()[:16]
    fd = os.open(Path(tempfile.gettempdir()) / f"masa-inbox-{key}.lock", os.O_RDWR | os.O_CREAT | os.O_BINARY)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("inbox kilidi alınamadı") from None
                time.sleep(0.005)
        try:
            yield
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def append_inbox(inbox: Path, text: str, source: str = "Purrdesk", today: date | None = None) -> str:
    """Yalnız sona ekler; dosyanın satır sonu biçimini korur. Eklenen satırı döner."""
    text = _clean(text)
    if not text:
        raise ValueError("boş metin")
    line = f"- {(today or date.today()).isoformat()} · {source} · {text}"
    if not _LOCK.acquire(timeout=LOCK_TIMEOUT):
        raise TimeoutError("inbox kilidi alınamadı")
    try:
        with _file_lock(inbox):
            _write(inbox, line)
    finally:
        _LOCK.release()
    return line


def _write(inbox: Path, line: str) -> None:
    with open(inbox, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 2000))
        tail = f.read()
    nl = "\r\n" if b"\r\n" in tail else "\n"
    prefix = b"" if (not tail or tail.endswith(b"\n")) else nl.encode()
    fd = os.open(inbox, os.O_WRONLY | os.O_APPEND | os.O_BINARY)
    try:
        payload = prefix + (line + nl).encode("utf-8")
        if os.write(fd, payload) != len(payload):  # tek write çağrısı; kısa yazım sessiz kalmaz
            raise OSError("inbox satırı eksik yazıldı")
    finally:
        os.close(fd)
