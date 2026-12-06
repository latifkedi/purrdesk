"""U7 bileşen yöneticisi: başlat/durdur/yeniden başlat, Job Object, çökme izolasyonu, geri çekilme, sağlık yoklaması.

Her bileşen kendi KILL_ON_JOB_CLOSE Job Object'inde yaşar (terminallerinkinden ayrı): bileşen çökse ya da öldürülse
terminallere ve daemon'a dokunulmaz; bileşen durunca alt süreç ağacı da temizlenir. Kapalı bileşen hiç süreç başlatmaz.
Yarış notu: Popen ile Job ataması arasındaki ~ms içinde doğan çocuk Job'a girmez; atamadan hemen sonra soy taranıp
atanır (Job.assign_tree).
"""

import asyncio
import contextlib
import ctypes
import json
import logging
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from .. import protocol as p
from ..config import ComponentConfig, Config
from ..terminal.job import Job
from ..terminal.yalitim import daemon_python_izini_ayikla
from ..ws_control import ControlError, ControlHub
from . import ports

LOG = logging.getLogger("masa.components")
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0)
CRASH_WINDOW_S = 60.0
HEALTH_FAILS = 3
LOG_MAX = 1024 * 1024
_SECRET_ENV = ("MASA_TOKEN", "MASA_HOOK_URL")


@dataclass
class Slot:
    cfg: ComponentConfig
    status: p.ComponentStatus = "stopped"
    proc: subprocess.Popen | None = None
    job: Job | None = None
    port: int | None = None
    restarts: int = 0
    crashes: list[float] = field(default_factory=list)
    started_at: int | None = None
    next_retry_at: int | None = None
    last_error: str = ""
    task: asyncio.Task | None = None
    gen: int = 0  # her durdurma/başlatmada artar: eski denetçi turu yeni duruma yazamaz
    graceful: bool = False  # süreç daemon'un konsolunu paylaşıyor: CTRL_BREAK ulaşır


def _has_console() -> bool:
    """Daemon bir konsola bağlı mı? CTRL_BREAK yalnız aynı konsolu paylaşan süreç grubuna ulaşır. Kurulu sürümde
    daemon DETACHED (konsolsuz) koşar: o zaman bileşen kendi gizli konsolunda doğar ve nazik durdurma
    gönderilemez (denetim U4/U6/U7 ORTA-1: CREATE_NO_WINDOW ile CTRL_BREAK hiç ulaşmıyor, durdurma boşuna
    stop_timeout_s bekliyordu)."""
    try:
        return bool(ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_uint32 * 1)(), 1))
    except (AttributeError, OSError):
        return False


def _ms() -> int:
    return int(time.time() * 1000)


class ComponentManager:
    def __init__(self, cfg: Config, hub: ControlHub, *, backoff: tuple[float, ...] = BACKOFF_S,
                 window_s: float = CRASH_WINDOW_S, health_interval_s: float = 2.0,
                 health_timeout_s: float = 2.0) -> None:
        self.cfg, self.hub = cfg, hub
        self.backoff, self.window_s, self.health_interval_s = backoff, window_s, health_interval_s
        self.health_timeout_s = health_timeout_s
        self.slots: dict[str, Slot] = {}
        for c in cfg.components:
            s = Slot(c, "stopped" if c.enabled and not c.error else "disabled")
            s.last_error = c.error
            self.slots[c.name] = s
        self.state_dir = cfg.runtime_dir / "components"

    # --- kayıt ve görünüm ---

    def register(self) -> None:
        self.hub.register("component.list", self._list)
        self.hub.register("component.start", lambda d: self.start(d.name))
        self.hub.register("component.stop", lambda d: self.stop(d.name))
        self.hub.register("component.restart", lambda d: self.restart(d.name))
        self.hub.register("component.emergency_stop", lambda _d: self.emergency_stop())
        self.hub.register_snapshot("components", self.infos)
        self.hub.shutdown_hooks.append(lambda _kill: self.shutdown())

    def info(self, s: Slot) -> p.ComponentInfo:
        alive = s.proc is not None and s.proc.poll() is None
        return p.ComponentInfo(
            name=s.cfg.name, label=s.cfg.label, enabled=s.status != "disabled", status=s.status, mcp=s.cfg.mcp,
            port=s.port, pid=s.proc.pid if alive and s.proc is not None else None,
            restarts=s.restarts, started_at=s.started_at, next_retry_at=s.next_retry_at, last_error=s.last_error)

    def infos(self) -> list[p.ComponentInfo]:
        return [self.info(s) for s in self.slots.values()]

    def _list(self, _d: Any) -> p.ComponentList:
        return p.ComponentList(components=self.infos())

    def _slot(self, name: str) -> Slot:
        s = self.slots.get(name)
        if s is None:
            raise ControlError("not_found", f"bileşen yok: {name}")
        return s

    def _set(self, s: Slot, status: p.ComponentStatus | None = None, **kw: Any) -> None:
        if status is not None:
            s.status = status
        for k, v in kw.items():
            setattr(s, k, v)
        with contextlib.suppress(Exception):  # yayın hatası süreç denetimini bozmaz
            self.hub.publish("component.changed", self.info(s))

    # --- komutlar ---

    async def start(self, name: str) -> p.ComponentInfo:
        s = self._slot(name)
        if s.status == "disabled":
            raise ControlError("bad_request", f"bileşen kapalı: {name} (masa.local.toml [components.{name}] enabled)")
        if s.task is not None and not s.task.done():
            return self.info(s)  # zaten çalışıyor/başlıyor/geri çekiliyor
        s.crashes.clear()
        self._set(s, restarts=0, next_retry_at=None, last_error="")
        s.gen += 1
        s.task = asyncio.get_running_loop().create_task(self._supervise(s, s.gen))
        await asyncio.sleep(0)  # ilk adım (spawn) koşsun
        return self.info(s)

    async def stop(self, name: str) -> p.ComponentInfo:
        s = self._slot(name)
        await self._halt(s)
        return self.info(s)

    async def restart(self, name: str) -> p.ComponentInfo:
        s = self._slot(name)
        if s.status == "disabled":
            raise ControlError("bad_request", f"bileşen kapalı: {name}")
        await self._halt(s)
        return await self.start(name)

    def emergency_stop(self) -> p.ComponentList:
        """Anında ve beklemeden: tüm bileşen Job'larını kapatır (yalnız bileşenler; terminaller ayrı Job'larda).
        Senkron bölümdür: yarım bir spawn/atama olamaz (denetçi gen ile geçersizlenir)."""
        for s in self.slots.values():
            if s.status == "disabled":
                continue
            s.gen += 1
            if s.task is not None:
                s.task.cancel()
                s.task = None
            self._kill(s)
            self._set(s, "stopped", port=None, started_at=None, next_retry_at=None, restarts=0,
                      last_error="acil durduruldu")
        return self._list(None)

    async def shutdown(self) -> None:
        for s in self.slots.values():
            if s.status != "disabled":
                await self._halt(s)

    async def autostart(self) -> None:
        self.reap_stale()
        for s in self.slots.values():
            if s.status == "stopped":
                await self.start(s.cfg.name)

    # --- süreç denetimi ---

    async def _halt(self, s: Slot) -> None:
        """Nazik durdurma (CTRL_BREAK, stop_timeout_s bekler); yanıt yoksa Job doğrudan kapanır."""
        s.gen += 1
        task, s.task = s.task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        proc = s.proc
        if proc is not None and proc.poll() is None and s.graceful:
            with contextlib.suppress(OSError, ValueError):
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            deadline = time.monotonic() + s.cfg.stop_timeout_s
            while proc.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
        self._kill(s)  # alt süreç ağacı da Job kapanınca gider
        if s.status != "disabled":
            self._set(s, "stopped", port=None, started_at=None, next_retry_at=None)

    def _kill(self, s: Slot) -> None:
        job, proc, s.job, s.proc = s.job, s.proc, None, None
        if job is not None:
            job.close()  # KILL_ON_JOB_CLOSE: kök ve tüm alt süreçler
        if proc is not None:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2)
        self._state_file(s, remove=True)

    def _argv(self, s: Slot, port: int | None) -> list[str]:
        sub = {"{runtime_python}": sys.executable, "{port}": str(port or "")}
        out = []
        for a in s.cfg.command:
            for k, v in sub.items():
                a = a.replace(k, v)
            out.append(a)
        return out

    def _cwd(self, s: Slot) -> Path:
        c = Path(os.path.expandvars(s.cfg.cwd)) if s.cfg.cwd else Path(".")
        return (c if c.is_absolute() else self.cfg.root / c).resolve()

    def _spawn(self, s: Slot) -> None:
        """Senkron: Popen + Job ataması arasında await yok (acil durdur araya giremez)."""
        cwd = self._cwd(s)
        if not cwd.is_dir():
            raise OSError(f"çalışma klasörü yok: {cwd}")
        port = None
        if s.cfg.port_range is not None:
            taken = {o.port for o in self.slots.values() if o is not s and o.port is not None}
            port = ports.pick(self.cfg.host, s.cfg.port_range, taken, self.cfg.port)
            if port is None:
                raise OSError("aralıkta boş port yok")
        env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
        daemon_python_izini_ayikla(env)
        env.update(s.cfg.env)
        env.update(MASA_COMPONENT_NAME=s.cfg.name, MASA_DAEMON_JSON=str(self.cfg.daemon_json),
                   PYTHONIOENCODING="utf-8")
        if port is not None:
            env["MASA_COMPONENT_PORT"] = str(port)
        log_dir = self.cfg.logs_dir / "components"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{s.cfg.name}.log"
        mode = "wb" if log_path.exists() and log_path.stat().st_size > LOG_MAX else "ab"
        # Konsol varsa paylaşılır (yeni grup: CTRL_BREAK yalnız bu bileşene gider, pencere açılmaz); yoksa gizli konsol.
        graceful = _has_console()
        flags = CREATE_NEW_PROCESS_GROUP | (0 if graceful else CREATE_NO_WINDOW)
        with log_path.open(mode) as out:
            proc = subprocess.Popen(
                self._argv(s, port), cwd=cwd, env=env, shell=False, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT, creationflags=flags)
        job = Job()
        if not job.assign_tree(proc.pid):
            job.close()
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2)
            raise OSError("Job Object'e atanamadı")
        s.proc, s.job, s.port, s.graceful = proc, job, port, graceful
        self._state_file(s, port=port)

    def _state_file(self, s: Slot, *, port: int | None = None, remove: bool = False) -> None:
        path = self.state_dir / f"{s.cfg.name}.json"
        try:
            if remove:
                path.unlink(missing_ok=True)
                return
            self.state_dir.mkdir(parents=True, exist_ok=True)
            pid = s.proc.pid if s.proc is not None else 0
            created = psutil.Process(pid).create_time() if pid else 0
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"name": s.cfg.name, "pid": pid, "port": port, "created": created}),
                           encoding="utf-8")
            os.replace(tmp, path)
        except (OSError, psutil.Error):
            LOG.warning("bileşen durum dosyası yazılamadı/silinemedi: %s", s.cfg.name)

    def reap_stale(self) -> int:
        """Daemon bir önceki çalışmada ölürse kalan bileşen sürecini (pid + oluşma zamanı eşleşirse) temizler."""
        n = 0
        for f in self.state_dir.glob("*.json") if self.state_dir.is_dir() else ():
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                proc = psutil.Process(int(d["pid"]))
                if abs(proc.create_time() - float(d["created"])) < 1.0:
                    for child in proc.children(recursive=True):
                        child.kill()
                    proc.kill()
                    n += 1
            except (OSError, ValueError, KeyError, TypeError, psutil.Error):
                pass
            with contextlib.suppress(OSError):
                f.unlink()
        return n

    async def _health(self, s: Slot) -> bool:
        if s.port is None:
            return False

        async def probe() -> bool:
            r, w = await asyncio.open_connection(self.cfg.host, s.port)
            try:
                w.write(f"GET {s.cfg.health_path} HTTP/1.0\r\nHost: {self.cfg.host}\r\n\r\n".encode())
                await w.drain()
                line = await r.readline()
                return line.startswith(b"HTTP/") and line[9:10] == b"2"
            finally:
                w.close()

        try:
            return await asyncio.wait_for(probe(), timeout=self.health_timeout_s)
        except (OSError, TimeoutError):
            return False

    async def _supervise(self, s: Slot, gen: int) -> None:
        """Bir bileşenin yaşam döngüsü: başlat → izle → çökerse geri çekilmeyle yeniden başlat ya da `failed`."""
        while True:
            try:
                self._set(s, "starting", last_error="", next_retry_at=None)
                self._spawn(s)
                self._set(s, started_at=_ms())
                error = await self._watch(s)
            except (OSError, ValueError) as e:
                error = str(e)
            if s.gen != gen:
                return
            self._kill(s)  # çökme: kalan alt süreç ağacı da temizlenir
            now = time.monotonic()
            s.crashes = [t for t in s.crashes if now - t < self.window_s] + [now]
            n = len(s.crashes)
            if n >= s.cfg.max_restarts or not s.cfg.auto_restart:
                state: p.ComponentStatus = "failed" if n >= s.cfg.max_restarts else "crashed"
                LOG.warning("bileşen %s: %s", s.cfg.name, state)
                self._set(s, state, port=None, restarts=n, last_error=error[:300], next_retry_at=None)
                return
            delay = self.backoff[min(n - 1, len(self.backoff) - 1)]
            self._set(s, "crashed", port=None, restarts=n, last_error=error[:300],
                      next_retry_at=_ms() + int(delay * 1000))
            await asyncio.sleep(delay)
            if s.gen != gen:
                return

    async def _watch(self, s: Slot) -> str:
        """Süreç ölene ya da yanıtsız kalana dek izler; çökme nedenini döner."""
        proc = s.proc
        assert proc is not None
        check = bool(s.cfg.health_path)
        if not check:
            self._set(s, "running")
        deadline = time.monotonic() + s.cfg.start_timeout_s
        fails = 0
        next_probe = 0.0
        while True:
            code = proc.poll()
            if code is not None:
                return f"süreç çıktı (kod {code})"
            if check and time.monotonic() >= next_probe:
                ok = await self._health(s)
                next_probe = time.monotonic() + self.health_interval_s
                if s.status == "starting":
                    if ok:
                        self._set(s, "running")
                    elif time.monotonic() > deadline:
                        return "başlangıç zaman aşımı (sağlık yanıtı yok)"
                else:
                    fails = 0 if ok else fails + 1
                    if fails >= HEALTH_FAILS:
                        return "yanıt vermiyor (sağlık zaman aşımı)"
            await asyncio.sleep(0.1)


def setup(app: Any) -> ComponentManager:
    cfg, hub = app.state.config, app.state.hub
    mgr = ComponentManager(cfg, hub)
    mgr.register()
    app.state.components = mgr
    app.router.add_event_handler("startup", mgr.autostart)
    app.router.add_event_handler("shutdown", mgr.shutdown)
    return mgr
