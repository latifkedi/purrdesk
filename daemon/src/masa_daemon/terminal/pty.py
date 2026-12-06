"""PTY'nin dar arayüzü (P5 §1): spawn, read, write, resize, pid, wait, close.

Arkasında S1'in seçtiği pywinpty (PtyProcess) var. Başka hiçbir modül PTY kütüphanesini içe aktarmaz;
ctypes ConPTY'ye geçilirse (K2) değişen tek dosya budur. pywinpty read() metin döndürür (D2);
burada UTF-8 bayta çevrilir, soket bayt taşır.
"""

import ctypes
import threading
import time

from winpty import PtyProcess

_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
_SPAWN_LOCK = threading.Lock()
_ctrl_c_ignored: bool = True


def set_ctrl_c_ignored(ignored: bool) -> None:
    """Ctrl+C yalıtım durumunu (SetConsoleCtrlHandler) ayarlar ve saklar."""
    global _ctrl_c_ignored
    with _SPAWN_LOCK:  # spawn'ın "önceki durum" okuması/geri yüklemesiyle yarışmasın
        _ctrl_c_ignored = bool(ignored)
        _K32.SetConsoleCtrlHandler(None, _ctrl_c_ignored)


def get_ctrl_c_ignored() -> bool:
    """Geçerli Ctrl+C yalıtım durumunu döndürür (varsayılan True)."""
    return _ctrl_c_ignored


class Pty:
    def __init__(self, proc: PtyProcess) -> None:
        self._p = proc

    @property
    def pid(self) -> int:
        return self._p.pid

    def read(self, size: int = 65536) -> bytes:
        """Gelen kadarını okur (bloklar). Kapanınca EOFError."""
        return self._p.read(size).encode("utf-8")

    def write(self, text: str) -> None:
        self._p.write(text)

    def resize(self, cols: int, rows: int) -> None:
        self._p.setwinsize(rows, cols)

    def alive(self) -> bool:
        return self._p.isalive()

    def wait(self, timeout: float) -> int | None:
        """Süreç en çok `timeout` sn içinde çıkarsa çıkış kodu, yoksa None."""
        deadline = time.monotonic() + timeout
        while self._p.isalive():
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.02)
        return self._p.exitstatus

    def close(self) -> None:
        """Tutamakları bırakır. Süreç ağacını Job öldürür; bu yalnız artığı temizler."""
        try:
            self._p.close(force=True)
        except Exception:  # süreç zaten ölü ya da tutamak kapalı: temizlik amaçlı
            pass


def spawn(argv: list[str], cwd: str, env: dict[str, str], cols: int, rows: int) -> Pty:
    # "Ctrl+C'yi yok say" özniteliği çocuklara miras geçer. Daemon yeni süreç grubuyla (kopuk)
    # başlatılınca bu öznitelik açık gelir ve terminalde Ctrl+C çalışmaz. Bayrak süreç geneli olduğundan
    # yalnız başlatma anında, kilit altında kapatılır; dönünce (hata dahil) önceki durum geri yüklenir.
    with _SPAWN_LOCK:
        prev_ignored = get_ctrl_c_ignored()
        _K32.SetConsoleCtrlHandler(None, False)
        try:
            return Pty(PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols)))
        finally:
            _K32.SetConsoleCtrlHandler(None, prev_ignored)
