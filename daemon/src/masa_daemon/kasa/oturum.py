"""W2-H denetim 1 D6: Windows oturum kilidi (Win+L), oturum kapatma ve uykuda kasayı kilitler.

Görünmez bir üst düzey pencere `WTSRegisterSessionNotification` ile oturum olaylarını,
`WM_POWERBROADCAST` ile uyku olayını alır. Mesaj döngüsü ayrı iş parçacığında döner.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

LOG = logging.getLogger("masa.kasa")

WM_WTSSESSION_CHANGE = 0x02B1
WM_POWERBROADCAST = 0x0218
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WTS_CONSOLE_DISCONNECT = 0x2
WTS_REMOTE_DISCONNECT = 0x4
WTS_SESSION_LOGOFF = 0x6
WTS_SESSION_LOCK = 0x7
PBT_APMSUSPEND = 0x4
NOTIFY_FOR_THIS_SESSION = 0

LOCK_EVENTS = {WTS_SESSION_LOCK: "oturum kilidi", WTS_SESSION_LOGOFF: "oturum kapandı",
               WTS_CONSOLE_DISCONNECT: "oturum ayrıldı", WTS_REMOTE_DISCONNECT: "oturum ayrıldı"}


def reason_for(msg: int, wparam: int) -> str | None:
    """Kasayı kilitlemesi gereken ileti ise neden metni (test edilebilir saf işlev)."""
    if msg == WM_WTSSESSION_CHANGE:
        return LOCK_EVENTS.get(wparam)
    if msg == WM_POWERBROADCAST and wparam == PBT_APMSUSPEND:
        return "uyku"
    return None


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


class SessionWatcher:
    def __init__(self, on_lock: Callable[[str], None]) -> None:
        self.on_lock = on_lock
        self._thread: threading.Thread | None = None
        self._hwnd: int | None = None
        self._u: ctypes.WinDLL | None = None
        self._proc = WNDPROC(self._wndproc)  # referans tutulmalı (GC'ye gitmesin)
        self.ready = threading.Event()

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        reason = reason_for(msg, wparam)
        if reason:
            try:
                self.on_lock(reason)
            except Exception:  # noqa: BLE001 - mesaj döngüsü düşmesin
                LOG.exception("kasa: oturum olayında kilitlenemedi")
        u = self._u
        if msg == WM_CLOSE:
            u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            u.PostQuitMessage(0)
            return 0
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = threading.Thread(target=self._run, name="kasa-oturum", daemon=True)
        self._thread.start()
        self.ready.wait(5)

    def stop(self) -> None:
        if self._hwnd and self._u is not None:
            self._u.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            self._thread.join(2)

    def _run(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.DefWindowProcW.restype = LRESULT
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                      wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._u = u
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetModuleHandleW.restype = wintypes.HMODULE
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        wts.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
        wts.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
        u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = LRESULT
        hinst = k.GetModuleHandleW(None)
        cls = _WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName=f"MasaKasaOturum{id(self)}")
        try:
            if not u.RegisterClassW(ctypes.byref(cls)):
                raise OSError("RegisterClassW")
            # Görünmez üst düzey pencere (yalnız-ileti penceresi WM_POWERBROADCAST yayınını almaz)
            hwnd = u.CreateWindowExW(0, cls.lpszClassName, None, 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd:
                raise OSError("CreateWindowExW")
            self._hwnd = hwnd
            if not wts.WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION):
                LOG.warning("kasa: oturum bildirimi kaydedilemedi; yalnız uyku ve boşta kilidi")
        except OSError as e:
            LOG.warning("kasa: oturum izleyicisi kurulamadı (%s); yalnız boşta kilidi", e)
            self.ready.set()
            return
        self.ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        wts.WTSUnRegisterSessionNotification(hwnd)
        self._hwnd = None
