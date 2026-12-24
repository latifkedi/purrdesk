"""Dış araç komutları: liste, fastsh MCP bağla/ayır (önce kuru çalıştırma + onay), Obscura ile sayfa okuma, pmd ile PDF.

Güvenlik:
- Süreçler kabuksuz (argv listesi), gizli pencerede, stdin kapalı, UTF-8 çıktı (cp1252 değil), zaman aşımında ağaç
  öldürülür. Ortamdan Masa token'ı ve `OBSCURA_ALLOW_PRIVATE_NETWORK` çıkarılır.
- fastsh yalnız kullanıcı açıkça isteyince çalışır: `plan` kuru çalıştırma özetini döner, `apply` yalnız o planın
  kimliğiyle (tek kullanımlık, 5 dk) gerçek komutu koşar.
- Obscura: `--stealth` ve özel ağ izni asla geçirilmez; adres önce Masa'nın SSRF süzgecinden geçer (Obscura'nın kendi
  süzgeci yönlendirmeleri de keser). Ayar (`headless_read_enabled`) varsayılan kapalı.
- PDF: çıktı kullanıcının seçtiği klasöre; vault içine yazılmaz. Not içindeki görsel sözdizimi etkisizleştirilir (yerel
  dosya PDF'e gömülmesin).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from masa_collectors import http as mhttp

from .. import protocol as p
from ..loglama import log_ek
from ..setup import detect as det
from ..ws_control import ControlError
from . import bul

LOG = logging.getLogger("masa.araclar")

HEADLESS_READ_KEY = "headless_read_enabled"
RUN_TIMEOUT_S = 60.0
FETCH_PAGE_TIMEOUT_S = 20  # obscura --timeout
FETCH_TIMEOUT_S = 35.0  # süreç üst sınırı (sayfa + V8 açılışı)
PLAN_TTL_S = 300.0
PLAN_MAX = 16
MAX_STREAM_BYTES = 4 * 1024 * 1024  # araç çıktısı (stdout/stderr ayrı ayrı) bellekte en çok bu kadar tutulur
FETCH_PARALLEL = 2
FASTSH_AGENTS: dict[str, str] = {"claude-code": "Claude Code", "antigravity": "Antigravity"}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_output(raw: bytes | str, limit: int) -> str:
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    return _CTRL.sub("", _ANSI.sub("", text.replace("\r\n", "\n")))[:limit]


def _drain(stream: Any, sink: bytearray) -> None:
    """Boruyu sonuna kadar okur ama yalnız MAX_STREAM_BYTES saklar (sonsuz çıktı belleği tüketemez, boru tıkanmaz)."""
    try:
        while chunk := stream.read1(65536):
            room = MAX_STREAM_BYTES - len(sink)
            if room > 0:
                sink += chunk[:room]
    except (OSError, ValueError):
        pass


def run_tool(argv: list[str], *, cwd: Path | None = None, timeout: float = RUN_TIMEOUT_S) -> tuple[int | None, bytes, bytes]:
    """(dönüş kodu, stdout, stderr); zaman aşımında (None, b"", b"") ve süreç ağacı öldürülmüş olur.
    Windows'ta süreç tek kullanımlık Job'a (KILL_ON_JOB_CLOSE) girer: araç çıkınca geride kalan torunlar da ölür.
    Günlük yalnız araç adı, süre ve sonuç kodudur; argüman (URL/yol) ve çıktı yazılmaz."""
    t0 = time.monotonic()
    tool = Path(argv[0]).stem[:40] if argv else "?"
    env = bul.scrub_env(dict(os.environ))
    env["NO_COLOR"] = "1"
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, cwd=cwd, env=env,
            shell=False, creationflags=det.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except (OSError, ValueError) as e:
        dur = int((time.monotonic() - t0) * 1000)
        LOG.warning("araç başlatılamadı: %s (%s, %d ms)", tool, type(e).__name__, dur, extra=log_ek(
            category="arac", diag_name=tool, duration_ms=dur, ok=False, error_class=type(e).__name__))
        raise ControlError("internal", f"araç başlatılamadı: {type(e).__name__}") from None
    job = None
    if sys.platform == "win32":
        from ..terminal.job import Job  # noqa: PLC0415 - yalnız Windows'ta yüklenir

        with contextlib.suppress(OSError):
            job = Job()
            if not job.assign_tree(proc.pid):
                job.close()
                job = None
    out, err = bytearray(), bytearray()
    readers = [threading.Thread(target=_drain, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=_drain, args=(proc.stderr, err), daemon=True)]
    for t in readers:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        det.kill_tree(proc)
        with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
            proc.wait(timeout=det.DRAIN_TIMEOUT_S)
    finally:
        if job is not None:
            job.close()  # kalan torunları öldürür; borular kapanır
        for t, stream in zip(readers, (proc.stdout, proc.stderr), strict=True):
            t.join(det.DRAIN_TIMEOUT_S)
            if t.is_alive():  # torun boruyu tutuyor: close() okuyucunun kilidini süresiz bekler, okuyucu bırakılır
                continue
            with contextlib.suppress(OSError, ValueError):
                stream.close()
    dur = int((time.monotonic() - t0) * 1000)
    if timed_out:
        LOG.warning("araç zaman aşımı: %s %d ms", tool, dur, extra=log_ek(
            category="arac", diag_name=tool, duration_ms=dur, ok=False, error_class="timeout"))
        return None, b"", b""
    ok = proc.returncode == 0
    if ok:
        LOG.info("araç tamam: %s %d ms", tool, dur, extra=log_ek(
            category="arac", diag_name=tool, duration_ms=dur, ok=True))
    else:
        LOG.warning("araç başarısız: %s rc=%s %d ms", tool, proc.returncode, dur, extra=log_ek(
            category="arac", diag_name=tool, duration_ms=dur, ok=False, error_class=f"rc_{proc.returncode}"))
    return proc.returncode, bytes(out), bytes(err)


# --- fastsh ---

def parse_links(text: str) -> dict[str, str]:
    """`fastsh uninstall --dry-run` çıktısından ajan başına bağ durumu (bagli|bagli_degil|ajan_yok|bilinmiyor)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        body = re.sub(r"^[^A-Za-z]*", "", line)
        for agent, label in FASTSH_AGENTS.items():
            if agent in out or not re.match(re.escape(label) + r"\s{2,}", body):
                continue
            # Durum, etiketten hemen sonraki öbektedir; dosya yolundaki ("from ...", "(...)") metin sayılmaz.
            low = re.split(r"\(|\bfrom\b", body[len(label):])[0].lower()
            out[agent] = ("bagli" if "would remove fastsh" in low else "bagli_degil" if "not present" in low
                          else "ajan_yok" if "not found" in low else "bilinmiyor")
    return out


def _fastsh_argv(exe: Path, agent: str, action: str, *, scoped: bool, dry: bool) -> list[str]:
    if action == "bagla":
        argv = [str(exe), "install", "--only", agent, "--no-hooks"]
    else:
        argv = [str(exe), "uninstall", *(["--only", agent] if scoped else [])]
    return [*argv, "--dry-run"] if dry else argv


def detach_scoped(exe: Path) -> bool:
    rc, out, err = run_tool([str(exe), "uninstall", "--help"], timeout=15)
    return rc == 0 and re.search(r"(?mi)^\s*(?:(?:-\w,\s*)?--only(?:[\s=,]|$)|usage:.*\buninstall\b.*\[--only\b)", clean_output(out + err, 20000)) is not None


# --- Obscura ---

def check_fetch_url(url: str, resolver: Callable[[str], list[str]] | None = None) -> tuple[str, str]:
    """Yalnız http(s), kullanıcı bilgisi yok, genel internet adresi (mevcut SSRF süzgeci). (url, host) döner."""
    url = url.strip(" \t\r\n")  # yalnız ASCII boşluk: U+0085 (NEL) gibi kontrol baytları silinmez, reddedilir
    if any(c.isspace() or ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F or c == "\\" for c in url):
        raise ControlError("bad_request", "adreste boşluk, denetim karakteri ya da ters eğik çizgi olamaz")
    try:
        parts = urlsplit(url)
        _ = parts.port  # geçersiz port (ör. 99999) ValueError verir
        hostname = parts.hostname
    except ValueError:
        raise ControlError("bad_request", "adres çözümlenemedi") from None
    if parts.scheme.lower() not in ("http", "https") or not hostname:
        raise ControlError("bad_request", "yalnız http/https adresi okunabilir")
    if "@" in parts.netloc:
        raise ControlError("bad_request", "adreste kullanıcı bilgisi olamaz")
    if parts.port == 0:
        raise ControlError("bad_request", "geçersiz port")
    try:
        mhttp.check_url(url, resolver)
    except mhttp.HttpError as e:
        raise ControlError("forbidden_path", str(e)) from None
    except OSError:
        raise ControlError("bad_request", "adres çözümlenemedi") from None
    return url, hostname


def obscura_fetch(exe: Path, url: str, fmt: str, *, resolver: Callable[[str], list[str]] | None = None,
                  timeout: float = FETCH_TIMEOUT_S) -> p.ObscuraFetchResult:
    url, host = check_fetch_url(url, resolver)
    argv = [str(exe), "fetch", "--dump", fmt, "--timeout", str(FETCH_PAGE_TIMEOUT_S), "--", url]
    rc, out, err = run_tool(argv, cwd=exe.parent, timeout=timeout)
    if rc is None:
        raise ControlError("internal", "sayfa okuma zaman aşımına uğradı")
    text = clean_output(out, p.ARAC_FETCH_MAX + 1).strip()
    if not text:
        lines = [ln for ln in clean_output(err, 4000).splitlines() if ln.lower().startswith("error")]
        raise ControlError("bad_request", (lines[0] if lines else "sayfa boş ya da okunamadı")[:300])
    return p.ObscuraFetchResult(url=url, host=host, text=text[:p.ARAC_FETCH_MAX], truncated=len(text) > p.ARAC_FETCH_MAX)


# --- Servis ---

class AracServisi:
    def __init__(self, cfg: Any, db: Any, *, resolver: Callable[[str], list[str]] | None = None) -> None:
        self.cfg = cfg
        self.db = db
        self.resolver = resolver
        self._plans: dict[str, tuple[str, str, str, bool, float, tuple[int, int] | None]] = {}
        self._plan_lock = threading.Lock()
        self._apply_lock = threading.Lock()
        self._fetch_slots = threading.BoundedSemaphore(FETCH_PARALLEL)

    def _info(self, name: str) -> dict[str, Any]:
        return bul.detect(name, self.cfg.araclar)

    def _exe(self, name: str) -> Path:
        exe = bul.usable(self._info(name))
        if exe is None:
            raise ControlError("not_found", f"{bul.LABELS[name]} kurulu değil ya da yolu yanlış")
        return exe

    def _setting(self, key: str) -> bool:
        if getattr(self.db, "safe_mode", None):
            return False
        try:
            return self.db.settings().get(key) is True
        except Exception:  # noqa: BLE001 - okunamayan ayar kapalı sayılır (fail-closed)
            return False

    def export_dir(self) -> str:
        home = Path.home()
        for cand in (home / "Documents", home / "Belgeler", home):
            if cand.is_dir():
                return str(cand)
        return ""

    def list(self) -> p.ExternalToolList:
        for n in bul.TOOLS:
            bul.forget_versions(n, self.cfg.araclar)
        infos = {n: self._info(n) for n in bul.TOOLS}
        links: list[p.FastshLink] = []
        scoped = False
        fexe = bul.usable(infos["fastsh"])
        if fexe is not None:
            rc, out, err = run_tool([str(fexe), "uninstall", "--dry-run"], timeout=20)
            states = parse_links(clean_output(out + err, 50000)) if rc == 0 else {}
            links = [p.FastshLink(agent=a, label=lb, state=states.get(a, "bilinmiyor"))  # type: ignore[arg-type]
                     for a, lb in FASTSH_AGENTS.items()]
            scoped = detach_scoped(fexe)
        style = self.cfg.araclar.pmd_stil
        return p.ExternalToolList(
            tools=[p.ExternalTool(**infos[n]) for n in bul.TOOLS], fastsh_links=links, fastsh_detach_scoped=scoped,
            headless_read_enabled=self._setting(HEADLESS_READ_KEY), obscura_serve=self.cfg.araclar.obscura_serve,
            pmd_style_custom=bool(style) and (bul._expand(style) or Path("\0")).is_file(), export_dir=self.export_dir())

    def plan(self, params: p.FastshPlanParams) -> p.FastshPlan:
        LOG.info("fastsh plan: %s %s", params.action, params.agent, extra=log_ek(
            category="arac", diag_name="fastsh.plan"))
        exe = self._exe("fastsh")
        scoped = params.action == "ayir" and detach_scoped(exe)
        rc, out, err = run_tool(_fastsh_argv(exe, params.agent, params.action, scoped=scoped, dry=True), timeout=30)
        if rc != 0:
            raise ControlError("internal", "fastsh kuru çalıştırma başarısız" + ("" if rc is not None else " (zaman aşımı)"))
        pid = secrets.token_urlsafe(12)
        expires_wall = time.time() + PLAN_TTL_S  # yalnız arayüze (epoch ms); süre denetimi monotonic saatle
        expires = time.monotonic() + PLAN_TTL_S
        with self._plan_lock:
            now = time.monotonic()
            live = sorted(((k, v) for k, v in self._plans.items() if v[4] > now), key=lambda kv: kv[1][4])
            self._plans = dict(live[-(PLAN_MAX - 1):])  # sınırsız büyümesin: en yeni PLAN_MAX plan
            self._plans[pid] = (params.agent, params.action, str(exe), scoped, expires, det._stat_key(exe))
        return p.FastshPlan(plan_id=pid, agent=params.agent, action=params.action,
                            summary=clean_output(out + err, p.ARAC_SUMMARY_MAX),
                            all_agents=params.action == "ayir" and not scoped, expires_at=int(expires_wall * 1000))

    def apply(self, params: p.FastshApplyParams) -> p.FastshApplyResult:
        # Önce kilit: eşzamanlı ikinci istek "meşgul" alır ve geçerli planı tüketmez.
        if not self._apply_lock.acquire(blocking=False):
            raise ControlError("busy", "başka bir fastsh işlemi sürüyor")
        try:
            with self._plan_lock:
                plan = self._plans.pop(params.plan_id, None)
            if plan is None or plan[4] < time.monotonic():
                raise ControlError("confirm_required", "önce kuru çalıştırma özetini görün (plan yok ya da süresi doldu)")
            agent, action, exe_s, scoped, _exp, key = plan
            exe = self._exe("fastsh")
            if str(exe) != exe_s or det._stat_key(exe) != key:
                raise ControlError("confirm_required", "fastsh yolu ya da dosyası değişti; özeti yeniden alın")
            rc, out, err = run_tool(_fastsh_argv(exe, agent, action, scoped=scoped, dry=False), timeout=RUN_TIMEOUT_S)
        finally:
            self._apply_lock.release()
        tail = "" if rc is not None else "\n(zaman aşımı)"
        if rc != 0:
            LOG.warning("fastsh uygulama başarısız: %s %s rc=%s", action, agent, rc, extra=log_ek(
                category="arac", diag_name="fastsh.apply", ok=False, error_class=f"rc_{rc}"))
        else:
            LOG.info("fastsh uygulandı: %s %s", action, agent, extra=log_ek(
                category="arac", diag_name="fastsh.apply", ok=True))
        return p.FastshApplyResult(ok=rc == 0, summary=clean_output(out + err, p.ARAC_SUMMARY_MAX - 20) + tail,
                                   tools=self.list())

    def obscura_status(self) -> p.ObscuraStatus:
        return p.ObscuraStatus(available=bul.usable(self._info("obscura")) is not None,
                               enabled=self._setting(HEADLESS_READ_KEY))

    def fetch(self, params: p.ObscuraFetchParams) -> p.ObscuraFetchResult:
        if not self._setting(HEADLESS_READ_KEY):
            raise ControlError("approval_required", "başsız sayfa okuma kapalı (Ayarlar > Araçlar)")
        exe = self._exe("obscura")
        if not self._fetch_slots.acquire(blocking=False):
            raise ControlError("busy", "aynı anda en çok iki sayfa okunur")
        try:
            res = obscura_fetch(exe, params.url, params.format, resolver=self.resolver)
            LOG.info("obscura okuma: %s", res.host, extra=log_ek(category="arac", diag_name="obscura.fetch", ok=True))
            return res
        except ControlError as e:
            LOG.warning("obscura okuma başarısız: %s", e.code, extra=log_ek(
                category="arac", diag_name="obscura.fetch", ok=False, error_class=e.code))
            raise
        finally:
            self._fetch_slots.release()


def _threaded(fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
    async def run(params: Any) -> Any:
        return await asyncio.to_thread(fn, params)
    return run


def setup_araclar(app: Any) -> AracServisi:
    svc = AracServisi(app.state.config, app.state.db)
    hub = app.state.hub
    hub.register("arac.list", _threaded(lambda _p: svc.list()))
    hub.register("arac.fastsh.plan", _threaded(svc.plan))
    hub.register("arac.fastsh.apply", _threaded(svc.apply))
    hub.register("arac.obscura.status", _threaded(lambda _p: svc.obscura_status()))
    hub.register("arac.obscura.fetch", _threaded(svc.fetch))
    app.state.araclar = svc
    return svc
