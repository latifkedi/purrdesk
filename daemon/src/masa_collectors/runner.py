"""Toplayıcı süreci: zamanlayıcı + panel başına ayrı alt süreç.

- `run`: daemon başlatır. stdin'den {"parent_pid", "parent_ctime", "settings": {panel: {...}}} okur.
  Her panelin `collect.py`'si kendi alt sürecinde, kendi zaman aşımıyla koşar: biri çöker ya da asılı kalırsa
  yalnız o panel hata alır. Daemon ölünce (ebeveyn yok) çıkar.
- `once`: tek panel koşusu (alt süreç). stdout'a tek JSON: {"ok": true, "data": {...}} | {"ok": false, "error"}.

Çıktılar (yalnız bu süreç yazar): `<out>/<ad>.json` = {"panel", "generated_at" (ms), "data"} ve
`<out>/<ad>.health.json` = {"panel", "last_success", "last_error", "last_error_at", "failures", "stale", "updated_at"}.
"""

import contextlib
import datetime
import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from .http import Http
from .panel import PanelSpec, check, discover

LOG = logging.getLogger("masa.collectors")
SRC = str(Path(__file__).resolve().parents[1])
# Alt süreçlere geçen ortam: beyaz liste. MASA_*, vault ya da token taşıyabilecek hiçbir değişken geçmez.
SAFE_ENV = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "LOCALAPPDATA",
            "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE")
_NO_WINDOW = 0x08000000
_BELOW_NORMAL = 0x00004000
RESCAN_S = 60.0
MAX_ERROR = 300


def clean_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
    env.update(PYTHONPATH=SRC, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return env


def spawn_flags() -> int:
    return (_NO_WINDOW | _BELOW_NORMAL) if os.name == "nt" else 0


def kill_tree(proc: subprocess.Popen) -> None:
    """Süreci alt süreçleriyle öldürür (venv python.exe gerçek yorumlayıcıyı alt süreç olarak açar)."""
    try:
        parent = psutil.Process(proc.pid)
        victims = [*parent.children(recursive=True), parent]
    except psutil.Error:
        victims = []
    for v in victims:
        with contextlib.suppress(psutil.Error):
            v.kill()
    with contextlib.suppress(OSError):
        proc.kill()


def parent_gone(pid: int | None, ctime: float | None) -> bool:
    if pid is None:
        return False
    try:
        return ctime is not None and abs(psutil.Process(pid).create_time() - ctime) > 1.0
    except psutil.Error:
        return True


def now_ms() -> int:
    return int(time.time() * 1000)


def atomic_write(path: Path, obj: Any, attempts: int = 10, sleep: Callable[[float], None] = time.sleep) -> None:
    """Geçici dosya + os.replace. Eşzamanlı yazanlar ayrı geçici adlar kullanır; okuyan hep bütün dosya görür.
    Windows'ta hedef o an açıksa (okuyucu, virüs tarayıcı) replace PermissionError verir: artan beklemeyle yeniden."""
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for i in range(attempts):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == attempts - 1:
                    raise
                sleep(min(0.5, 0.02 * 2 ** i))
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _no_constant(val: str) -> Any:
    raise ValueError(f"JSON sabiti kabul edilmez: {val}")


def read_json(path: Path, max_bytes: int) -> Any:
    """Bozuk, yarım, çok büyük, NaN/Infinity içeren, aşırı iç içe ya da normal dosya olmayan → None.
    (Denetim: NaN tarayıcıda JSON.parse'ı kırar; derin iç içe dizi RecursionError ile okuyucuyu düşürür.)"""
    try:
        if not path.is_file() or path.is_symlink():
            return None
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
        return None if len(raw) > max_bytes else json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None


def _previous(out: Path, spec: PanelSpec) -> Any:
    env = read_json(out / f"{spec.name}.json", spec.max_bytes + 4096)
    return env.get("data") if isinstance(env, dict) and env.get("panel") == spec.name else None


def run_panel(spec: PanelSpec, out: Path, settings: dict[str, Any]) -> str | None:
    """Paneli alt süreçte bir kez koşturur; başarılıysa veriyi yazar. Hata metnini (yoksa None) döner."""
    job = json.dumps({"panel_dir": str(spec.dir), "settings": settings, "previous": _previous(out, spec),
                      "timeout_s": spec.timeout_s, "max_bytes": spec.max_bytes}).encode("utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "masa_collectors", "once"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=clean_env(), cwd=str(out),
                            creationflags=spawn_flags())
    fired = threading.Event()

    def expire() -> None:
        fired.set()
        kill_tree(proc)

    timer = threading.Timer(spec.timeout_s, expire)
    timer.start()
    try:
        with contextlib.suppress(OSError):
            proc.stdin.write(job)
            proc.stdin.close()
        raw = proc.stdout.read(spec.max_bytes + 4096)
        too_big = len(raw) > spec.max_bytes + 1024
        if too_big:
            kill_tree(proc)
        proc.stdout.close()
        proc.wait()
    finally:
        timer.cancel()
    if fired.is_set():
        return f"zaman aşımı ({spec.timeout_s:g} sn)"
    if too_big:
        return f"yanıt çok büyük (>{spec.max_bytes} bayt)"
    try:
        res = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return f"toplayıcı çıktısı okunamadı (çıkış kodu {proc.returncode})"
    if not isinstance(res, dict) or res.get("ok") is not True:
        err = res.get("error") if isinstance(res, dict) else None
        return str(err or "toplayıcı başarısız")[:MAX_ERROR]
    data = res.get("data")
    if not isinstance(data, dict):
        return "collect() bir sözlük döndürmeli"
    if err := check(spec.schema, data):
        return f"şemaya uymuyor: {err}"[:MAX_ERROR]
    try:
        atomic_write(out / f"{spec.name}.json", {"panel": spec.name, "generated_at": now_ms(), "data": data})
    except (OSError, ValueError) as e:
        return f"yazılamadı: {type(e).__name__}"
    return None


class Context:
    """collect(ctx) argümanı: http, settings, previous (son başarılı veri ya da None), panel_dir, now()."""

    def __init__(self, job: dict[str, Any]) -> None:
        self.panel_dir = Path(job["panel_dir"])
        self.settings: dict[str, Any] = job.get("settings") or {}
        self.previous: Any = job.get("previous")
        self.http = Http(timeout=max(1.0, min(10.0, float(job.get("timeout_s", 30)) / 3)))

    @staticmethod
    def now() -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


def once() -> int:
    real_out = sys.stdout
    sys.stdout = sys.stderr  # collect.py içindeki print() sonucu bozmasın
    try:
        job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        ctx = Context(job)
        mod_spec = importlib.util.spec_from_file_location(f"masa_panel_{ctx.panel_dir.name.replace('-', '_')}",
                                                          ctx.panel_dir / "collect.py")
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)
        data = mod.collect(ctx)
        text = json.dumps({"ok": True, "data": data}, ensure_ascii=False, allow_nan=False)
        code = 0
    except BaseException as e:  # SystemExit dahil: her durumda tek satır sonuç
        text = json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"[:MAX_ERROR]}, ensure_ascii=False)
        code = 1
    real_out.buffer.write(text.encode("utf-8"))
    real_out.flush()
    return code


class Scheduler:
    def __init__(self, panels_dir: Path, out: Path, settings: dict[str, dict[str, Any]],
                 should_stop: Callable[[], bool], clock: Callable[[], float] = time.monotonic,
                 refresh: frozenset[str] = frozenset()) -> None:
        self.panels_dir, self.out, self.settings, self.should_stop, self.clock = panels_dir, out, settings, should_stop, clock
        self.refresh = refresh  # ayarı yeni değişen paneller: taze veri olsa da ilk turda koşar
        self.specs: dict[str, PanelSpec] = {}
        self.next_at: dict[str, float] = {}
        self.running: set[str] = set()
        self.health: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    def rescan(self) -> None:
        specs, errors = discover(self.panels_dir)
        for name, msg in errors.items():
            LOG.warning("panel atlandı %s: %s", name, msg)
        with self.lock:
            self.specs = {s.name: s for s in specs}
            for s in specs:
                if s.name not in self.next_at:
                    self.next_at[s.name] = self.clock() + self._first_delay(s)
                    old = read_json(self.out / f"{s.name}.health.json", 16_384)
                    self.health[s.name] = old if isinstance(old, dict) and old.get("panel") == s.name else {
                        "panel": s.name, "last_success": None, "last_error": None, "last_error_at": None, "failures": 0}

    def _first_delay(self, spec: PanelSpec) -> float:
        """Taze veri varsa kalan süre kadar bekler; yok, bozuk ya da saat geri gitmişse (gelecek tarihli) hemen."""
        if spec.name in self.refresh:
            return 0.0
        env = read_json(self.out / f"{spec.name}.json", spec.max_bytes + 4096)
        gen = env.get("generated_at") if isinstance(env, dict) else None
        if not isinstance(gen, int) or isinstance(gen, bool):
            return 0.0
        age = (now_ms() - gen) / 1000
        return 0.0 if age < 0 or age >= spec.interval_s else spec.interval_s - age

    def _job(self, spec: PanelSpec) -> None:
        try:
            err = run_panel(spec, self.out, {**spec.settings, **(self.settings.get(spec.name) or {})})
        except Exception as e:  # Popen başarısız vb.: zamanlayıcı ölmesin
            err = f"başlatılamadı: {type(e).__name__}"
        t = now_ms()
        with self.lock:
            h = self.health[spec.name]
            if err is None:
                h.update(last_success=t, failures=0)
                delay = spec.interval_s
            else:
                h.update(last_error=err, last_error_at=t, failures=int(h.get("failures") or 0) + 1)
                delay = min(spec.interval_s, 30.0 * 2 ** min(h["failures"] - 1, 6))  # artan bekleme
                LOG.warning("panel %s: %s", spec.name, err)
            last = h.get("last_success")
            h.update(updated_at=t, stale=not isinstance(last, int) or (t - last) / 1000 > spec.stale_after_s)
            self.next_at[spec.name] = self.clock() + delay
            self.running.discard(spec.name)
            snapshot = dict(h)
        with contextlib.suppress(OSError, ValueError):
            atomic_write(self.out / f"{spec.name}.health.json", snapshot)

    def tick(self) -> list[threading.Thread]:
        started = []
        with self.lock:
            due = [s for n, s in self.specs.items() if n not in self.running and self.next_at.get(n, 0) <= self.clock()]
            self.running.update(s.name for s in due)
        for spec in due:
            t = threading.Thread(target=self._job, args=(spec,), daemon=True, name=f"panel-{spec.name}")
            t.start()
            started.append(t)
        return started

    def loop(self, step: float = 0.5) -> None:
        last_scan = -RESCAN_S
        while not self.should_stop():
            if self.clock() - last_scan >= RESCAN_S:
                self.rescan()
                last_scan = self.clock()
            self.tick()
            time.sleep(step)


def run(panels_dir: Path, out: Path) -> int:
    job = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    pid, ctime = job.get("parent_pid"), job.get("parent_ctime")
    out.mkdir(parents=True, exist_ok=True)
    refresh = job.get("refresh")
    names = frozenset(n for n in refresh if isinstance(n, str)) if isinstance(refresh, list) else frozenset()
    sched = Scheduler(panels_dir, out, job.get("settings") or {}, lambda: parent_gone(pid, ctime), refresh=names)
    sched.loop()
    LOG.info("ebeveyn yok, toplayıcı çıkıyor")
    for child in psutil.Process().children(recursive=True):  # koşan panel alt süreçleri yetim kalmasın
        with contextlib.suppress(psutil.Error):
            child.kill()
    return 0
