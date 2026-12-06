"""W1-D: API anahtarı kasası = Windows Credential Manager (ctypes CredWriteW/CredReadW/CredDeleteW).

Anahtar YALNIZ burada durur: toml, SQLite, log, vault ve protokol yanıtlarına girmez. Kasaya erişilemezse
(Windows değil, API hatası) kayıt REDDEDİLİR (CredStoreError); düz metne geri düşme yoktur (fail-closed).
Testler `set_backend(FakeBackend())` ile sahte arka uç kullanır; gerçek kasaya yazılmaz.
"""

from __future__ import annotations

import os
import re
from typing import Protocol

TARGET_PREFIX = "Masa/api/"
MAX_KEY_LEN = 1280  # CRED_MAX_CREDENTIAL_BLOB_SIZE = 2560 bayt; UTF-16'da karakter başına 2 bayt
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class CredStoreError(Exception):
    """Mesaj asla anahtar içermez."""


class Backend(Protocol):
    def write(self, target: str, secret: str) -> None: ...
    def read(self, target: str) -> str | None: ...
    def delete(self, target: str) -> None: ...


def clean_key(raw: str) -> str:
    """Yapıştırma artıkları: baştaki/sondaki boşluk ve satır sonu kırpılır; içeride boşluk/denetim karakteri reddedilir."""
    key = raw.strip().strip("\"'").strip()
    if not key:
        raise CredStoreError("anahtar boş")
    if len(key) > MAX_KEY_LEN:
        raise CredStoreError("anahtar çok uzun")
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
        raise CredStoreError("anahtar boşluk ya da satır sonu içeremez (yanlış yapıştırma?)")
    return key


def last4(key: str) -> str:
    return key[-4:] if len(key) >= 8 else ""  # kısa anahtarda ipucu bile verilmez


def target_for(account_id: str) -> str:
    if not _ID_RE.match(account_id):
        raise CredStoreError("geçersiz hesap kimliği")
    return TARGET_PREFIX + account_id


class WinBackend:
    """ctypes ile advapi32. Windows dışında her işlem CredStoreError verir."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise CredStoreError("Windows Credential Manager yok; anahtar kaydedilemez")
        import ctypes
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                        ("UserName", wintypes.LPWSTR)]

        self.CRED = CREDENTIAL
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
        adv.CredWriteW.restype = wintypes.BOOL
        adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        adv.CredReadW.restype = wintypes.BOOL
        adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        adv.CredDeleteW.restype = wintypes.BOOL
        adv.CredFree.argtypes = [ctypes.c_void_p]
        self.adv = adv

    def write(self, target: str, secret: str) -> None:
        ct = self.ct
        blob = secret.encode("utf-16-le")
        buf = (ct.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self.CRED(Flags=0, Type=1, TargetName=target, CredentialBlobSize=len(blob),
                         CredentialBlob=ct.cast(buf, ct.POINTER(ct.c_ubyte)), Persist=2, UserName="masa")
        ok = self.adv.CredWriteW(ct.byref(cred), 0)
        if not ok:
            raise CredStoreError(f"Credential Manager yazma hatası (kod {ct.get_last_error()})")

    def read(self, target: str) -> str | None:
        ct = self.ct
        ptr = ct.POINTER(self.CRED)()
        if not self.adv.CredReadW(target, 1, 0, ct.byref(ptr)):
            err = ct.get_last_error()
            if err == 1168:  # ERROR_NOT_FOUND
                return None
            raise CredStoreError(f"Credential Manager okuma hatası (kod {err})")
        try:
            c = ptr.contents
            raw = bytes(ct.string_at(c.CredentialBlob, c.CredentialBlobSize))
            return raw.decode("utf-16-le")
        finally:
            self.adv.CredFree(ptr)

    def delete(self, target: str) -> None:
        if not self.adv.CredDeleteW(target, 1, 0):
            err = self.ct.get_last_error()
            if err != 1168:
                raise CredStoreError(f"Credential Manager silme hatası (kod {err})")


_backend: Backend | None = None


def set_backend(b: Backend | None) -> None:
    global _backend
    _backend = b


def backend() -> Backend:
    global _backend
    if _backend is None:
        _backend = WinBackend()
    return _backend


def save_key(account_id: str, raw_key: str) -> str:
    """Anahtarı kasaya yazar, geri okuyup doğrular; dönen: maskeli ipucu (son 4 karakter). Hata → CredStoreError."""
    key = clean_key(raw_key)
    target = target_for(account_id)
    b = backend()
    b.write(target, key)
    if b.read(target) != key:
        try:
            b.delete(target)
        except CredStoreError:
            pass
        raise CredStoreError("Credential Manager yazımı doğrulanamadı")
    return last4(key)


def load_key(account_id: str) -> str | None:
    return backend().read(target_for(account_id))


def key_hint(account_id: str) -> str | None:
    """Arayüz için son 4 karakter; kasa erişilemezse/anahtar yoksa None (hata mesajı yok)."""
    try:
        k = load_key(account_id)
    except CredStoreError:
        return None
    return None if k is None else last4(k)


def delete_key(account_id: str) -> None:
    backend().delete(target_for(account_id))
