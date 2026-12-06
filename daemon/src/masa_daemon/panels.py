"""F3-1: toplayıcı panelleri, daemon tarafı (docs/gelistirici/paneller.md).

Daemon `masa-collectors` sürecini başlatır ve yönetir (ölürse artan beklemeyle yeniden başlatır; daemon ölürse süreç
ebeveyn izlemesiyle kendini kapatır) ve yalnız `data/panels/*.json` dosyalarını yoklar (K16).
Toplayıcıya vault yolu, masa.toml ve token hiçbir yoldan geçmez: argv yalnız panel ve çıktı klasörü, ortam beyaz
liste (runner.clean_env), stdin yalnız ebeveyn kimliği + vault'a işaret etmeyen `[panels.<ad>]` ayarları.
"""

import asyncio
import contextlib
import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil
from pydantic import JsonValue, TypeAdapter, ValidationError
from masa_collectors.panel import NAME_RE, PanelSpec, discover
from masa_collectors.runner import clean_env, kill_tree, read_json, spawn_flags

from . import protocol as p
from .config import Config, _merge, _read
from .paths import under
from .ws_control import ControlError

LOG = logging.getLogger("masa.panels")
POLL_S = 2.0
RESCAN_S = 30.0
FUTURE_MS = 5 * 60_000  # bu kadar ileri tarihli veri: saat geri gitmiş, güvenilmez
LOG_MAX = 1_000_000
ALIVE_RESET_S = 300.0
_JSON = TypeAdapter(JsonValue)


def _ms(v: Any) -> int | None:
    """Sağlık dosyasındaki zaman: yalnız negatif olmayan tam sayı (bool değil); yoksa None (DataPanel doğrulaması
    patlayıp tüm snapshot'ı düşürmesin)."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _vaultish(v: Any, cfg: Config) -> bool:
    """Değer (ya da içindeki herhangi bir metin) vault köküne işaret ediyorsa."""
    if isinstance(v, str):
        if not v.strip():
            return False
        if os.path.normcase(str(cfg.vault_root)) in os.path.normcase(v):
            return True
        with contextlib.suppress(OSError, ValueError):
            path = Path(v)
            return under(path if path.is_absolute() else cfg.root / path, cfg.vault_root)
        return False
    if isinstance(v, list):
        return any(_vaultish(x, cfg) for x in v)
    if isinstance(v, dict):
        return any(_vaultish(x, cfg) for x in v.values())
    return False


def panel_settings(cfg: Config) -> dict[str, dict[str, Any]]:
    """masa.toml + masa.local.toml `[panels.<ad>]`; vault'a işaret eden değer düşer (uyarı loglanır, değer değil)."""
    try:
        raw = _merge(_read(cfg.root / "masa.toml"), _read(cfg.root / "masa.local.toml")).get("panels", {})
    except (OSError, ValueError):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, vals in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(vals, dict) or not NAME_RE.match(str(name)):
            continue
        out[name] = {}
        for k, v in vals.items():
            if _vaultish(v, cfg):
                LOG.warning("panel ayarı vault'a işaret ediyor, toplayıcıya geçmedi: %s.%s", name, k)
            else:
                out[name][k] = v
    return out


def collector_command(panels_dir: Path, out_dir: Path) -> list[str]:
    return [sys.executable, "-m", "masa_collectors", "run", "--panels", str(panels_dir), "--out", str(out_dir)]


class PanelService:
    def __init__(self, cfg: Config, hub: Any, spawn: bool = True, poll_s: float = POLL_S,
                 mono: Callable[[], float] = time.monotonic, wall_ms: Callable[[], int] = lambda: int(time.time() * 1000)) -> None:
        self.cfg, self.hub, self.spawn_enabled, self.poll_s, self.mono, self.wall_ms = cfg, hub, spawn, poll_s, mono, wall_ms
        self.panels_dir = cfg.root / "panels"
        self.out = cfg.data_dir / "panels"
        self.specs: dict[str, PanelSpec] = {}
        self.errors: dict[str, str] = {}
        self._sigs: dict[str, tuple[int, int] | None] = {}  # gözlenen dosya imzaları (yok = None)
        self._data: dict[str, tuple[int, dict[str, Any], float | None]] = {}  # ad -> (generated_at, data, gözlem anı)
        self._published: dict[str, dict[str, Any]] = {}
        self.proc: subprocess.Popen | None = None
        self.restarts = 0
        self._next_spawn = 0.0
        self._spawned_at = 0.0
        self._task: asyncio.Task | None = None
        self._refresh: set[str] = set()  # bir sonraki süreçte beklemeden koşacak paneller
        self._proc_lock = threading.RLock()  # supervise_once/restart/stop iş parçacıklarında koşar: süreç durumu tek yazıcı
        self._state_lock = threading.RLock()  # specs/errors/_sigs/_data/_published eşzamanlı okuma-yazma koruması

    # --- okuma ---
    def rescan(self) -> None:
        specs, errors = discover(self.panels_dir)
        with self._state_lock:
            self.errors = errors
            self.specs = {s.name: s for s in specs}

    def _load(self, spec: PanelSpec) -> None:
        path = self.out / f"{spec.name}.json"
        try:
            st = os.lstat(path)
            sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            sig = None
        except OSError:
            return  # kilitli vb.: bir sonraki yoklamada
        with self._state_lock:
            if spec.name in self._sigs and self._sigs[spec.name] == sig:
                return
            observed = spec.name in self._sigs  # açılıştan sonra değişti: yaşı monoton saatle ölçülür
            self._sigs[spec.name] = sig
            if sig is None:
                self._data.pop(spec.name, None)
                return
        env = read_json(path, spec.max_bytes + 4096)
        gen = env.get("generated_at") if isinstance(env, dict) else None
        if (isinstance(env, dict) and env.get("panel") == spec.name and isinstance(env.get("data"), dict)
                and isinstance(gen, int) and not isinstance(gen, bool) and gen >= 0):
            try:  # denetim: protokolün kabul etmeyeceği veri (aşırı iç içe vb.) son iyi veriyi ezmesin
                _JSON.validate_python(env["data"])
            except (ValidationError, RecursionError):
                return
            with self._state_lock:
                self._data[spec.name] = (gen, env["data"], self.mono() if observed else None)
        # bozuk/yarım dosya: son iyi veri kalır

    def _build_from(self, spec: PanelSpec, got: tuple[int, dict[str, Any], float | None] | None) -> p.DataPanel:
        name = spec.name
        stale, gen, data = True, None, None
        if got is not None:
            gen, data, seen = got
            now = self.wall_ms()
            if seen is not None:
                age = self.mono() - seen
            elif gen > now + FUTURE_MS:
                age = math.inf
            else:
                age = max(0, now - gen) / 1000
            stale = age > spec.stale_after_s
        h = read_json(self.out / f"{name}.health.json", 16_384)
        h = h if isinstance(h, dict) and h.get("panel") == name else {}
        err, err_at, ok_at = h.get("last_error"), _ms(h.get("last_error_at")), _ms(h.get("last_success"))
        failing = err_at is not None and (ok_at is None or err_at > ok_at)
        return p.DataPanel(name=name, title=spec.title, privacy=spec.privacy, interval_s=spec.interval_s,
                           stale_after_s=spec.stale_after_s, stale=stale, generated_at=gen,
                           last_error=str(err)[:300] if failing and err else None,
                           last_error_at=err_at if failing else None, data=data)

    def build(self, name: str) -> p.DataPanel:
        with self._state_lock:
            spec = self.specs[name]
            got = self._data.get(name)
        return self._build_from(spec, got)

    def _safe_build(self, spec: PanelSpec, got: tuple[int, dict[str, Any], float | None] | None) -> p.DataPanel:
        """Tek panelin sorunu (beklenmeyen dosya içeriği) snapshot'ı ve öbür panelleri düşürmez."""
        try:
            return self._build_from(spec, got)
        except Exception:  # noqa: BLE001
            LOG.exception("panel kurulamadı: %s", spec.name)
            return p.DataPanel(name=spec.name, title=spec.title, privacy=spec.privacy, interval_s=spec.interval_s,
                               stale_after_s=spec.stale_after_s, problem="panel verisi okunamadı")

    def panels(self) -> list[p.DataPanel]:
        with self._state_lock:
            specs = sorted(self.specs.values(), key=lambda s: s.name)
            data_snap = dict(self._data)
            errors = sorted(self.errors.items())
        out = [self._safe_build(spec, data_snap.get(spec.name)) for spec in specs]
        out += [p.DataPanel(name=n, title=n, privacy="", interval_s=0, stale_after_s=0, problem=msg)
                for n, msg in errors]
        return out

    def poll_once(self) -> list[p.DataPanel]:
        """Değişen panelleri döner (veri, bayatlık ya da hata değiştiyse)."""
        with self._state_lock:
            specs = list(self.specs.values())
        for spec in specs:
            self._load(spec)
        changed = []
        for panel in self.panels():
            dump = panel.model_dump(mode="json")
            with self._state_lock:
                if self._published.get(panel.name) != dump:
                    self._published[panel.name] = dump
                    changed.append(panel)
        return changed

    def get(self, params: p.DataPanelGetParams) -> p.DataPanel:
        if not NAME_RE.match(params.name):
            raise ControlError("not_found", "panel yok")
        with self._state_lock:
            spec = self.specs.get(params.name)
            got = self._data.get(params.name) if spec is not None else None
        if spec is None:
            raise ControlError("not_found", "panel yok")
        return self._build_from(spec, got)

    # --- süreç yönetimi ---
    def restart(self, refresh: set[str] | frozenset[str] = frozenset()) -> None:
        """Ayar değişti (ör. hava konumu): süreç yeni ayarlarla hemen yeniden başlar; `refresh` paneller taze veri
        olsa da ilk turda koşar. Yeniden başlatma sayacı sıfırlanır (kullanıcı isteği çökme sayılmaz)."""
        with self._proc_lock:
            self._refresh |= {n for n in refresh if NAME_RE.match(n)}
            proc, self.proc = self.proc, None
            if proc is not None and proc.poll() is None:
                kill_tree(proc)
            self.restarts, self._next_spawn = 0, 0.0

    def _spawn(self) -> None:
        me = psutil.Process()
        job = json.dumps({"parent_pid": me.pid, "parent_ctime": me.create_time(), "settings": panel_settings(self.cfg),
                          "refresh": sorted(self._refresh)})
        self._refresh = set()
        self.out.mkdir(parents=True, exist_ok=True)
        log_path = self.cfg.logs_dir / "collectors.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        big = log_path.is_file() and log_path.stat().st_size > LOG_MAX
        with open(log_path, "wb" if big else "ab") as log:
            self.proc = subprocess.Popen(collector_command(self.panels_dir, self.out), stdin=subprocess.PIPE,
                                         stdout=subprocess.DEVNULL, stderr=log, env=clean_env(), cwd=str(self.out),
                                         creationflags=spawn_flags())
        with contextlib.suppress(OSError):
            self.proc.stdin.write(job.encode("utf-8"))
            self.proc.stdin.close()
        self._spawned_at = self.mono()

    def supervise_once(self) -> None:
        with self._proc_lock:
            self._supervise_locked()

    def _supervise_locked(self) -> None:
        with self._state_lock:
            has_specs = bool(self.specs)
        if not self.spawn_enabled or not has_specs:
            return
        if self.proc is not None:
            if self.proc.poll() is None:
                return
            if self.mono() - self._spawned_at > ALIVE_RESET_S:
                self.restarts = 0
            self.restarts += 1
            LOG.warning("toplayıcı süreci çıktı (kod %s), %d. yeniden başlatma", self.proc.returncode, self.restarts)
            self._next_spawn = self.mono() + min(60.0, 2.0 ** min(self.restarts, 6))
            self.proc = None
        if self.mono() >= self._next_spawn:
            try:
                self._spawn()
            except OSError:
                LOG.exception("toplayıcı başlatılamadı")
                self._next_spawn = self.mono() + 60.0

    async def _loop(self) -> None:
        last_scan = self.mono()
        while True:
            if self.mono() - last_scan >= RESCAN_S:
                await asyncio.to_thread(self.rescan)
                last_scan = self.mono()
            try:
                await asyncio.to_thread(self.supervise_once)  # poll()/Popen/kill_tree bloklar
            except Exception:
                LOG.exception("toplayıcı gözetimi başarısız")
            try:
                for panel in await asyncio.to_thread(self.poll_once):
                    self.hub.publish("panel.updated", panel)
            except Exception:
                LOG.exception("panel yoklaması başarısız")
            await asyncio.sleep(self.poll_s)

    async def start(self) -> None:
        self.rescan()
        self.poll_once()  # açılışta son veri hemen hazır (ağ yokken bile)
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await asyncio.to_thread(self._stop_proc)

    def _stop_proc(self) -> None:
        with self._proc_lock:
            if self.proc is not None and self.proc.poll() is None:
                kill_tree(self.proc)
            self.proc = None


def setup_panels(app: Any) -> PanelService:
    st = app.state
    svc = PanelService(st.config, st.hub, spawn=os.environ.get("MASA_COLLECTORS", "1") != "0")
    st.panels = svc

    async def panel_list(_params: p.Empty) -> p.DataPanelList:
        return p.DataPanelList(panels=await asyncio.to_thread(svc.panels))

    async def panel_get(params: p.DataPanelGetParams) -> p.DataPanel:
        return await asyncio.to_thread(svc.get, params)

    st.hub.register("panel.list", panel_list)
    st.hub.register("panel.get", panel_get)
    st.hub.register_snapshot("panels", svc.panels, blocking=True)  # panel/health dosyalarını okur
    app.router.add_event_handler("startup", svc.start)
    app.router.add_event_handler("shutdown", svc.stop)
    return svc
