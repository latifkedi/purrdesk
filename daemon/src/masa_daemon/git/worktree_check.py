"""`worktree.check`: kullanıcının yazdığı komutu (test, lint, derleme) worktree klasöründe penceresiz çalıştırır.

Komut yalnız kullanıcının düğmeye basmasıyla koşar ve açtığı terminalle aynı kabukta, aynı ortamda çalışır; ajan API
anahtarları geçmez. Çıktının yalnız sonu tutulur, sırlar maskelenir. Süre dolarsa ya da durdurulursa süreç ağacı kapanır.
"""

import contextlib
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Any

from ..routines.security import mask_output, spawn_flags
from ..routines.service import _kill_tree
from ..terminal.profiles import build_argv, build_env

TIMEOUT_S = 20 * 60
READ_BYTES = 256 * 1024
OUTPUT_CHARS = 6000
# Kabuk komutunun sonucu: yerel programın çıkış kodu, yoksa PowerShell'in kendi hatası. Komut ayrı satırda durur:
# sonuna yazılan `#` yorumu denetimi yutmasın.
_PS = "$global:LASTEXITCODE = 0\n{command}\n$masaOk = $?\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}\nif (-not $masaOk) {{ exit 1 }}"


@dataclass(frozen=True)
class CheckOut:
    ok: bool
    exit_code: int | None
    timed_out: bool
    stopped: bool
    output: str
    duration_ms: int


def _argv(command: str) -> list[str]:
    return build_argv({"command": "pwsh", "args": ["-NoLogo", "-NonInteractive", "-Command", _PS.format(command=command)]})


def _env() -> dict[str, str]:
    env = {k: v for k, v in build_env("", "", None, "").items() if not k.upper().startswith("MASA_")}
    env.update(CI="true", NO_COLOR="1", TERM="dumb")  # testler izleme kipine girmesin, çıktı renk kodu taşımasın
    return env


class CheckRun:
    """Tek koşu. `run` iş parçacığında bekler; `stop` başka parçacıktan çağrılabilir."""

    def __init__(self, folder: str, command: str, cfg: Any = None, timeout_s: float = TIMEOUT_S) -> None:
        self.folder, self.command, self.cfg, self.timeout_s = folder, command, cfg, timeout_s
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stopped = False

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            _kill_tree(proc)

    def run(self) -> CheckOut:
        began = time.monotonic()
        timed_out = False
        with tempfile.TemporaryFile() as tmp:
            with self._lock:
                if self._stopped:
                    return CheckOut(False, None, False, True, "", 0)
                self._proc = proc = subprocess.Popen(
                    _argv(self.command), cwd=self.folder, env=_env(), stdin=subprocess.DEVNULL, stdout=tmp,
                    stderr=subprocess.STDOUT, creationflags=spawn_flags())
            try:
                code: int | None = proc.wait(timeout=self.timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_tree(proc)
                with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                    proc.wait(timeout=5)
                code = None
            size = tmp.seek(0, 2)
            tmp.seek(max(0, size - READ_BYTES))
            text = mask_output(tmp.read(READ_BYTES).decode("utf-8", errors="replace"), self.cfg, OUTPUT_CHARS)
        with self._lock:
            stopped = self._stopped and not timed_out
        return CheckOut(ok=code == 0 and not stopped, exit_code=None if stopped else code, timed_out=timed_out,
                        stopped=stopped, output=text, duration_ms=int((time.monotonic() - began) * 1000))
