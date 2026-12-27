"""W2-H: Windows yardımcıları (ctypes, ek bağımlılık yok): DPAPI ve pano.

DPAPI yalnız "bu PC'de kilidi hatırla" kolaylığıdır: kasa dosyası makineye bağlı değildir.
Pano: kopyalanan şifre Windows pano geçmişine ve bulut eşitlemesine girmesin diye
`ExcludeClipboardContentFromMonitorProcessing`, `CanIncludeInClipboardHistory=0`, `CanUploadToCloudClipboard=0`
biçimleri eklenir; süre dolunca pano hâlâ bizim yazdığımızı taşıyorsa (sıra numarası değişmemişse) boşaltılır.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Protocol

ENTROPY = b"masa-kasa-dpapi-v1"
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


class Clipboard(Protocol):
    def set_text(self, text: str) -> int: ...  # dönen: pano sıra numarası
    def clear_if(self, seq: int) -> bool: ...


class DpapiError(Exception):
    pass


class ClipboardError(Exception):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise DpapiError("DPAPI yalnız Windows'ta var")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    src, _keep1 = _blob(data)
    ent, _keep2 = _blob(ENTROPY)
    out = _Blob()
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (ctypes.byref(src), "masa-kasa" if protect else None, ctypes.byref(ent), None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not fn(*args):
        raise DpapiError("DPAPI işlemi başarısız")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        if not protect:
            ctypes.memset(out.pbData, 0, out.cbData)
        kernel32.LocalFree(out.pbData)
        ctypes.memset(_keep1, 0, len(data))


def dpapi_protect(data: bytes) -> bytes:
    return _dpapi(data, True)


def dpapi_unprotect(data: bytes) -> bytes:
    return _dpapi(data, False)


class WinClipboard:
    """Gerçek Windows panosu. Testlerde kullanılmaz (kullanıcının panosunu ezmesin); sahte pano enjekte edilir."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise ClipboardError("pano yalnız Windows'ta destekleniyor")
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u.OpenClipboard.argtypes = [wintypes.HWND]
        self.u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        self.u.SetClipboardData.restype = wintypes.HANDLE
        self.u.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        self.u.RegisterClipboardFormatW.restype = wintypes.UINT
        self.u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        self.u.CreateWindowExW.restype = wintypes.HWND
        self.u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        self.u.DestroyWindow.argtypes = [wintypes.HWND]
        self.k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        self.k.GlobalAlloc.restype = wintypes.HGLOBAL
        self.k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self.k.GlobalLock.restype = wintypes.LPVOID
        self.k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self.k.GlobalFree.argtypes = [wintypes.HGLOBAL]

    def _open(self) -> wintypes.HWND:
        # EmptyClipboard sahibi NULL olursa SetClipboardData başarısız olur: gizli pencere sahip olur
        hwnd = self.u.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)
        for _ in range(10):  # başka süreç panoyu tutuyorsa kısa bekle
            if self.u.OpenClipboard(hwnd):
                return hwnd
            time.sleep(0.05)
        if hwnd:
            self.u.DestroyWindow(hwnd)
        raise ClipboardError("pano başka bir uygulamada açık")

    def _close(self, hwnd: wintypes.HWND) -> None:
        self.u.CloseClipboard()
        if hwnd:
            self.u.DestroyWindow(hwnd)

    def _put(self, fmt: int, data: bytes) -> None:
        h = self.k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise ClipboardError("bellek ayrılamadı")
        ptr = self.k.GlobalLock(h)
        ctypes.memmove(ptr, data, len(data))
        self.k.GlobalUnlock(h)
        if not self.u.SetClipboardData(fmt, h):
            self.k.GlobalFree(h)
            raise ClipboardError("panoya yazılamadı")

    def set_text(self, text: str) -> int:
        hwnd = self._open()
        try:
            self.u.EmptyClipboard()
            zero = (0).to_bytes(4, "little")
            for name, data in (("ExcludeClipboardContentFromMonitorProcessing", b"\0"),
                               ("CanIncludeInClipboardHistory", zero), ("CanUploadToCloudClipboard", zero)):
                fmt = self.u.RegisterClipboardFormatW(name)
                if fmt:
                    self._put(fmt, data)
            # Metin en son: işaretlerden biri yazılamazsa hata dönülür ve temizleme sayacı kurulmaz, şifre panoda kalırdı
            self._put(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"))
        finally:
            self._close(hwnd)
        return int(self.u.GetClipboardSequenceNumber())

    def clear_if(self, seq: int) -> bool:
        if int(self.u.GetClipboardSequenceNumber()) != seq:
            return False  # kullanıcı bu arada başka bir şey kopyaladı: dokunma
        hwnd = self._open()
        try:
            self.u.EmptyClipboard()
        finally:
            self._close(hwnd)
        return True
