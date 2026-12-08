"""W2-H denetim 1 K1: kasanın hassas komutları için kullanıcı onayı (kabuk kanalı).

Sorun: tam WS token'ı `data/runtime/daemon.json`'da durur; aynı kullanıcıdaki her süreç (terminaldeki ajan dahil)
onu okuyup `kasa.approve` → `kasa.copy` zincirini sorusuz yürütebiliyordu.

Çözüm: hassas komutlar (onay, kopyalama, hatırlanan kilitle açma, ayar, silme, kurulum; O4: listeleme ve içe aktarım) WS token'ına ek olarak
tek kullanımlık bir **onay belirteci** ister. Belirteci yalnız Masa kabuğu (Tauri, `masa.exe`) alabilir:

- Daemon `\\\\.\\pipe\\masa-kasa-onay-<port>` adlı isimli boruyu açar (ilk örnek, uzak istemci reddi).
- Bağlanan sürecin PID'i (`GetNamedPipeClientProcessId`) → exe yolu: Masa kökündeki bilinen konumlarda (kök, derleme çıktıları) `masa.exe`/`masa-yeni.exe`
  olmalı ve exe'nin sürüm bilgisinde ürün adı "Purrdesk" (0.4.2 öncesi "Masa") yazmalı. Değilse bağlantı hiçbir şey okunmadan kesilir
  (ajan boruyu tutup kabuğu kilitleyemez).
- Kabuk belirteci yalnız kendi penceresinde kullanıcı hareketinden sonra ister: onay/silme/ayar/kurulum/hatırlanan
  kilit için yerel Windows onay penceresi (varsayılan düğme İptal), kopyalama için ana pencere odakta olmalı.
- Belirteç (eylem, hedef)'e bağlıdır, 60 sn yaşar, bir kez kullanılır. Bellekte durur, diske yazılmaz.

Kapsam dışı (bilinçli): aynı kullanıcıda bilerek ikili dosya kurcalayan kötü niyetli kod (masa.exe yanına DLL
koymak, kabuk belleğini okumak, arayüzü UI Automation ile tıklamak). Kesin çözüm W2-P ajan yalıtımı (ayrı kullanıcı).
"""

from __future__ import annotations

import ctypes
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

LOG = logging.getLogger("masa.kasa")

GRANT_TTL_S = 60.0
MAX_PENDING = 32
REQUEST_MAX = 8192  # O4: içe aktarım hedefi tam dosya yolu (en çok 1024 karakter, UTF-8)
TARGET_MAX = 1024
URL_MAX = 2048
_ENTRY_ID_RE = re.compile(r"^[0-9a-f]{1,64}$")
# O4 (karar 26.11 23:15): list ve import da belirteç ister (yazma token'ı olan ajan dizini çıkaramasın / kayıt
# ekleyemesin). list sessizdir (diyalog yok, kabuk yalnız kendi ana penceresinden ister).
ACTIONS = frozenset({"approve", "copy", "unlock_remembered", "settings", "delete", "setup", "list", "import"})
SHELL_EXE_NAMES = frozenset({"masa.exe", "masa-yeni.exe"})
# 0.4.2 ad değişimi: ürün adı Purrdesk; yarım kalmış yükseltmede eski "Masa" kabuğu da kabul edilir (yol denetimi aynı).
SHELL_PRODUCTS = frozenset({"Purrdesk", "Masa"})
ALLOWED_EXE_DIRS = frozenset({
    (),  # kurulum kökü: <kök>\masa.exe
    ("shell", "src-tauri", "target", "release"), ("shell", "src-tauri", "target", "debug"),
    ("data", "paket-target", "release"), ("data", "kurulum-target", "release"),
})


def pipe_name(port: int) -> str:
    return rf"\\.\pipe\masa-kasa-onay-{int(port)}"


class GrantStore:
    """Tek kullanımlık, (eylem, hedef)'e bağlı onay belirteçleri."""

    def __init__(self, ttl_s: float = GRANT_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl_s = ttl_s
        self.clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, tuple[str, str, float]] = {}

    def issue(self, action: str, target: str) -> str:
        if action not in ACTIONS:
            raise ValueError("bilinmeyen eylem")
        tok = secrets.token_urlsafe(32)
        now = self.clock()
        with self._lock:
            self._items = {k: v for k, v in self._items.items() if v[2] > now}
            while len(self._items) >= MAX_PENDING:  # en eskisi düşer
                self._items.pop(min(self._items, key=lambda k: self._items[k][2]))
            self._items[tok] = (action, target, now + self.ttl_s)
        return tok

    def consume(self, action: str, target: str, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            # Sabit zamanlı karşılaştırma: belirteç sözlükte aranmadan önce adaylarla tek tek kıyaslanır
            found = next((k for k in self._items if hmac.compare_digest(k.encode(), token.encode())), None)
            if found is None:
                return False
            act, tgt, exp = self._items.pop(found)  # yanlış eylemle denense de yanar (yeniden kullanılamaz)
        return act == action and tgt == target and exp > self.clock()


# ---------------------------------------------------------------- istemci süreç doğrulaması

def _image_path(pid: int) -> str | None:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return None
        return buf.value
    finally:
        k.CloseHandle(h)


def product_name(exe: str) -> str | None:
    """Exe'nin sürüm kaynağındaki ProductName (ilk dil/kod sayfası). Okunamazsa None."""
    v = ctypes.WinDLL("version", use_last_error=True)
    v.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    v.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    v.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                 ctypes.POINTER(wintypes.UINT)]
    size = v.GetFileVersionInfoSizeW(exe, None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not v.GetFileVersionInfoW(exe, 0, size, data):
        return None
    ptr, n = ctypes.c_void_p(), wintypes.UINT()
    if not v.VerQueryValueW(data, r"\VarFileInfo\Translation", ctypes.byref(ptr), ctypes.byref(n)) or n.value < 4:
        return None
    lang, cp = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint16))[0], ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint16))[1]
    key = rf"\StringFileInfo\{lang:04x}{cp:04x}\ProductName"
    if not v.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(n)) or not n.value:
        return None
    return ctypes.wstring_at(ptr.value, n.value).rstrip("\0")


def shell_exe_ok(exe: str | None, root: Path, *, names: frozenset[str] = SHELL_EXE_NAMES,
                 products: frozenset[str] | None = SHELL_PRODUCTS,
                 read_product: Callable[[str], str | None] = product_name) -> bool:
    """Bağlanan süreç Masa kabuğu mu: kök altında, adı masa.exe/masa-yeni.exe, ürün adı Purrdesk (ya da eski Masa)."""
    if not exe:
        return False
    try:
        real = Path(os.path.realpath(exe))
        base = Path(os.path.realpath(root))
    except (OSError, ValueError):
        return False
    if real.name.casefold() not in names:
        return False
    rc, bc = os.path.normcase(str(real)), os.path.normcase(str(base))
    if not rc.startswith(bc.rstrip("\\/") + os.sep):
        return False
    # Denetim 2: kökün HERHANGİ bir alt klasörü değil, bilinen konumlar (kurulum kökü ve derleme çıktıları).
    # Ajan kök altında yazabildiği başka bir klasöre masa.exe adlı sahte ikili koyamaz.
    rel = tuple(p for p in os.path.dirname(rc[len(bc.rstrip("\\/")) + 1:]).casefold().split(os.sep) if p)
    if rel not in ALLOWED_EXE_DIRS:
        return False
    return products is None or read_product(str(real)) in products


# ---------------------------------------------------------------- isimli boru sunucusu

PIPE_ACCESS_DUPLEX = 0x3
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_TYPE_BYTE = 0x0
PIPE_WAIT = 0x0
PIPE_REJECT_REMOTE_CLIENTS = 0x8
ERROR_PIPE_CONNECTED = 535
INVALID_HANDLE = wintypes.HANDLE(-1).value


class ShellChannel:
    """Kabuğa onay belirteci veren isimli boru (tek örnek, sırayla bir istemci)."""

    def __init__(self, grants: GrantStore, root: Path, port: int, *,
                 verify: Callable[[str | None], bool] | None = None, name: str | None = None,
                 fill_fn: Callable[[str, str], dict[str, str]] | None = None) -> None:
        self.grants = grants
        self.root = Path(root)
        self.name = name or pipe_name(port)
        self.verify = verify or (lambda exe: shell_exe_ok(exe, self.root))
        self.fill_fn = fill_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handle: int | None = None
        self.ready = threading.Event()
        self.error: str | None = None

    # -- Win32
    def _k(self) -> ctypes.WinDLL:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateNamedPipeW.restype = wintypes.HANDLE
        k.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                       wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
        k.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
        k.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        k.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                               wintypes.LPVOID]
        k.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                wintypes.LPVOID]
        k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        return k

    def start(self) -> None:
        if sys.platform != "win32":
            self.error = "yalnız Windows"
            self.ready.set()
            return
        self._thread = threading.Thread(target=self._run, name="kasa-onay-borusu", daemon=True)
        self._thread.start()
        self.ready.wait(5)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            try:  # ConnectNamedPipe'ı uyandır: kendimiz bağlanırız (doğrulamadan geçmez, hemen kesilir)
                with open(self.name, "r+b", buffering=0):
                    pass
            except OSError:
                pass
            self._thread.join(2)

    def _run(self) -> None:
        k = self._k()
        h = k.CreateNamedPipeW(self.name, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
                               PIPE_TYPE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, None)
        if not h or h == INVALID_HANDLE:
            # Ad başkasında (boru gaspı) ya da ikinci daemon: onay kanalı yok, hassas komutlar çalışmaz (güvenli taraf)
            self.error = f"onay borusu açılamadı (hata {ctypes.get_last_error()})"
            LOG.warning("kasa: %s; kasa onayları bu oturumda kullanılamaz", self.error)
            self.ready.set()
            return
        self._handle = h
        self.ready.set()
        try:
            while not self._stop.is_set():
                ok = k.ConnectNamedPipe(h, None) or ctypes.get_last_error() == ERROR_PIPE_CONNECTED
                if self._stop.is_set():
                    break
                if ok:
                    try:
                        self._serve(k, h)
                    except Exception:  # noqa: BLE001 - tek istemci hatası kanalı düşürmesin; içerik loglanmaz
                        LOG.exception("kasa onay borusu: istemci hatası")
                k.DisconnectNamedPipe(h)
        finally:
            k.CloseHandle(h)
            self._handle = None

    def _serve(self, k: ctypes.WinDLL, h: int) -> None:
        pid = wintypes.ULONG()
        if not k.GetNamedPipeClientProcessId(h, ctypes.byref(pid)):
            return
        exe = _image_path(pid.value)
        if not self.verify(exe):
            LOG.warning("kasa onay borusu: yetkisiz istemci reddedildi (%s)", Path(exe).name if exe else "?")
            return  # hiçbir şey okunmadan kesilir
        raw = b""
        buf = ctypes.create_string_buffer(1024)
        n = wintypes.DWORD()
        while b"\n" not in raw and len(raw) < REQUEST_MAX:
            if not k.ReadFile(h, buf, len(buf), ctypes.byref(n), None) or n.value == 0:
                break
            raw += buf.raw[: n.value]
        reply = self.handle_request(raw.split(b"\n", 1)[0])
        out = (json.dumps(reply) + "\n").encode()
        k.WriteFile(h, out, len(out), ctypes.byref(n), None)
        k.FlushFileBuffers(h)

    def handle_request(self, line: bytes) -> dict[str, str]:
        try:
            req = json.loads(line.decode("utf-8"))
            if not isinstance(req, dict):
                raise ValueError
            action = req["action"]
            if not isinstance(action, str):
                raise ValueError
            if action == "fill":
                entry_id, page_url = req["entry_id"], req["page_url"]
                if (
                    not isinstance(entry_id, str)
                    or not _ENTRY_ID_RE.match(entry_id)
                    or not isinstance(page_url, str)
                    or not (1 <= len(page_url) <= URL_MAX)
                ):
                    raise ValueError
                if self.fill_fn is None:
                    return {"error": "doldurma desteklenmiyor"}
                try:
                    return self.fill_fn(entry_id, page_url)
                except Exception as exc:  # noqa: BLE001 - hata metni sır taşımaz
                    msg = getattr(exc, "message", None) or str(exc) or "doldurma reddedildi"
                    return {"error": str(msg)[:200]}
            target = req["target"]
            if not isinstance(target, str) or len(target) > TARGET_MAX:
                raise ValueError
            return {"grant": self.grants.issue(action, target)}
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return {"error": "geçersiz istek"}
