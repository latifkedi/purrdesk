"""Skill incelemesi Paket 1: backend/güvenlik sertleştirmeleri (WS el sıkışma zaman aşımı, kilitler, async I/O,
günlük maskeleme, SSRF süzgeci, MCP toplam süre + denetim karakteri süzgeci, kurulum yürütücüsü)."""

import asyncio
import importlib.util
import io
import json
import logging
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_collectors import http as chttp
from masa_collectors.http import Http, HttpError, blocked_ip, check_url
from masa_daemon import accounts as accmod, protocol as p, quota, runtime, weather as w, wiring
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.panels import PanelService, setup_panels
from masa_daemon.setup.service import SetupService
from masa_daemon.ws_control import ControlError, ControlHub

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("masa_mcp_p1", ROOT / "tools" / "masa_mcp.py")
mcp = importlib.util.module_from_spec(_spec)
sys.modules["masa_mcp_p1"] = mcp
_spec.loader.exec_module(mcp)


# --- 1. WS el sıkışması zaman aşımı ---

class SilentWS:
    def __init__(self) -> None:
        self.closed: int | None = None

    async def receive_text(self) -> str:
        await asyncio.sleep(3600)  # hello hiç gelmez
        return ""

    async def close(self, code: int = 1000) -> None:
        self.closed = code


def test_el_sikisma_zaman_asimi_1008_ile_kapanir():
    hub = ControlHub("T", frozenset({"127.0.0.1:8770"}), "0")
    hub.handshake_timeout = 0.05
    ws = SilentWS()
    start = time.monotonic()
    assert asyncio.run(hub._handshake(ws)) is False
    assert ws.closed == 1008
    assert time.monotonic() - start < 2.0


# --- 3. snapshot: bloklayan sağlayıcılar iş parçacığında ---

def test_snapshot_bloklayan_saglayici_is_parcaciginda_kosar():
    hub = ControlHub("T", frozenset(), "0")
    seen: dict[str, int] = {}

    def blocking_provider():
        seen["blocking"] = threading.get_ident()
        return None

    def plain_provider():
        seen["plain"] = threading.get_ident()
        return []

    hub.register_snapshot("quota", blocking_provider, blocking=True)
    hub.register_snapshot("panels", plain_provider)

    async def run():
        await hub._snapshot(None)
        return threading.get_ident()

    main = asyncio.run(run())
    assert seen["blocking"] != main
    assert seen["plain"] == main


# --- 2. WeatherService önbellek kilidi ---

class _Http:
    def get_json(self, _url):
        time.sleep(0.0005)  # iş parçacıklarının iç içe geçmesi için
        return {"results": []}


def test_hava_onbellegi_eszamanli_erisimde_tutarli():
    svc = w.WeatherService(None, http=_Http())
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(60):
                svc._geocode(f"sehir-{n}-{i % 45}")
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(svc._cache) <= w.CACHE_SIZE
    assert isinstance(svc._cache_lock, type(threading.Lock()))


def test_hava_set_panel_yeniden_baslatmayi_is_parcaciginda_yapar(monkeypatch):
    seen: dict[str, int] = {}
    panels = SimpleNamespace(restart=lambda refresh: seen.setdefault("t", threading.get_ident()))
    monkeypatch.setattr(w.localcfg, "write_table", lambda *a, **k: None)
    svc = w.WeatherService(SimpleNamespace(root=Path(".")), panels=panels, http=_Http())

    async def run():
        await svc.set(p.WeatherPlace(name="Izmir", admin1="Izmir", country="Türkiye", country_code="TR",
                                     latitude=38.41, longitude=27.14))
        return threading.get_ident()

    assert seen.get("t") is None
    main = asyncio.run(run())
    assert seen["t"] != main


# --- 3+5. kota: async giriş, hata günlüğü ---

def _quota_svc(tmp_path: Path):
    mig = tmp_path / "mig"
    shutil.copytree(MIGRATIONS_DIR, mig)
    if not list(mig.glob("0007_*.sql")):
        (mig / "0007_test.sql").write_text("SELECT 1;", encoding="utf-8")
    events: list[tuple[str, object]] = []
    hub = SimpleNamespace(publish=lambda e, d: events.append((e, d)))
    cfg = SimpleNamespace(accounts=(), quota_pool_file=None)
    return quota.QuotaService(Database(tmp_path / "m.db", mig), hub, cfg, tmp_path / "home"), events


def test_kota_async_giris_is_parcaciginda_isler_ve_olay_dongusunde_yayinlar(tmp_path, monkeypatch):
    svc, events = _quota_svc(tmp_path)
    seen: dict[str, int] = {}

    def fake_ingest(payload):
        seen["t"] = threading.get_ident()
        return 1

    monkeypatch.setattr(svc, "_ingest", fake_ingest)

    async def run():
        n = await svc.ingest_claude_async({"x": 1})
        return n, threading.get_ident()

    n, main = asyncio.run(run())
    assert n == 1 and seen["t"] != main
    assert [e for e, _ in events] == ["quota.updated"]


def test_kota_degisiklik_kancasi_hatasi_loglanir(tmp_path, caplog):
    svc, _ = _quota_svc(tmp_path)

    def boom():
        raise RuntimeError("kanca")

    svc.on_change = boom
    with caplog.at_level(logging.ERROR, logger="masa.quota"):
        svc.changed()
    assert any("kota değişiklik kancası başarısız" in r.getMessage() for r in caplog.records)


# --- 5. panel döngüsü sessiz yutmaz ---

def test_panel_dongusu_gozetim_hatasini_loglar_ve_surer(tmp_path, caplog):
    cfg = SimpleNamespace(root=tmp_path, data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=False, poll_s=0.01)
    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise RuntimeError("gözetim")

    svc.supervise_once = boom
    svc.poll_once = lambda: []

    async def run():
        task = asyncio.create_task(svc._loop())
        await asyncio.sleep(0.15)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    with caplog.at_level(logging.ERROR, logger="masa.panels"):
        asyncio.run(run())
    assert calls["n"] >= 2  # hata döngüyü öldürmedi
    assert any("toplayıcı gözetimi başarısız" in r.getMessage() for r in caplog.records)


def test_panel_restart_ve_gozetim_ayni_kilidi_kullanir(tmp_path):
    cfg = SimpleNamespace(root=tmp_path, data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=False)
    svc.restart({"hava"})
    assert svc._refresh == {"hava"} and svc.proc is None and svc.restarts == 0
    svc._stop_proc()
    assert svc.proc is None


# --- 7. günlük maskeleme ---

def _fmt(rec: logging.LogRecord) -> str:
    return logging.Formatter("%(message)s").format(rec)


def test_redact_read_token_ve_traceback_maskelenir():
    flt = runtime._Redact("ANA-TOKEN", "OKU-TOKEN")
    rec = logging.LogRecord("masa", logging.INFO, "", 0, "a=%s b=%s", ("ANA-TOKEN", "OKU-TOKEN"), None)
    flt.filter(rec)
    out = _fmt(rec)
    assert "ANA-TOKEN" not in out and "OKU-TOKEN" not in out and out.count("***") == 2

    try:
        raise RuntimeError("kimlik OKU-TOKEN ve ANA-TOKEN sızdı")
    except RuntimeError:
        import sys as _sys
        rec = logging.LogRecord("masa", logging.ERROR, "", 0, "başarısız", None, _sys.exc_info())
    flt.filter(rec)
    out = _fmt(rec)
    assert "Traceback" in out and "RuntimeError" in out
    assert "OKU-TOKEN" not in out and "ANA-TOKEN" not in out and "***" in out


def test_redact_sirsiz_kayit_degismez_ve_gecer():
    flt = runtime._Redact("S", None)
    rec = logging.LogRecord("masa", logging.INFO, "", 0, "düz %s", ("metin",), None)
    assert flt.filter(rec) is True and _fmt(rec) == "düz metin"


# --- 8. SSRF ---

@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.8.8.8", "[::1]", "169.254.169.254", "10.0.0.5", "172.16.3.4", "192.168.1.1", "0.0.0.0",
    "224.0.0.1", "[::ffff:127.0.0.1]", "100.64.0.1"])
def test_ssrf_ozel_ve_yerel_adresler_reddedilir(host):
    with pytest.raises(HttpError):
        check_url(f"http://{host}/x")


def test_ssrf_genel_ip_gecer():
    check_url("https://93.184.216.34/yol")
    check_url("http://[2606:2800:220:1:248:1893:25c8:1946]/")


def test_ssrf_dns_cozumlemesi_denetlenir():
    check_url("https://ornek.test/", resolver=lambda _h: ["93.184.216.34"])
    with pytest.raises(HttpError):
        check_url("https://ornek.test/", resolver=lambda _h: ["127.0.0.1"])
    with pytest.raises(HttpError):  # karma sonuç: biri bile özelse ret
        check_url("https://ornek.test/", resolver=lambda _h: ["93.184.216.34", "169.254.169.254"])


def test_ssrf_http_olmayan_sema_ve_hostsuz_adres_reddedilir():
    for bad in ("file:///etc/passwd", "ftp://93.184.216.34/", "http:///yol"):
        with pytest.raises(HttpError):
            check_url(bad)


def test_ssrf_yonlendirme_hedefi_denetlenir():
    h = chttp._Redirects()
    req = urllib.request.Request("http://93.184.216.34/baslangic")
    with pytest.raises(HttpError):
        h.redirect_request(req, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data")
    with pytest.raises(HttpError):
        h.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:8770/health")
    ok = h.redirect_request(req, None, 302, "Found", {}, "/hedef")  # göreli yönlendirme genel host üzerinde
    assert ok is not None and ok.full_url == "http://93.184.216.34/hedef"


def test_http_istemcisi_yerel_hedefi_aga_cikmadan_reddeder():
    with pytest.raises(HttpError, match="reddedildi"):
        Http(retries=0).get("http://127.0.0.1:9/x")
    assert blocked_ip(__import__("ipaddress").ip_address("::ffff:10.1.2.3"))


def test_resolve_host_getaddrinfo_takilirsa_zaman_asimi(monkeypatch):
    import masa_collectors.http as h

    release = threading.Event()
    monkeypatch.setattr(h.socket, "getaddrinfo", lambda *a, **k: release.wait(5) or [])
    monkeypatch.setattr(h, "DNS_TIMEOUT_S", 0.2)
    t0 = time.monotonic()
    try:
        with pytest.raises(TimeoutError, match="DNS"):
            h.resolve_host("ornek.test")
        assert time.monotonic() - t0 < 2
        with pytest.raises(TimeoutError):
            h.check_url("http://ornek.test/x")
    finally:
        release.set()


def test_resolve_host_hata_ve_sonuc_aktarilir(monkeypatch):
    import masa_collectors.http as h

    monkeypatch.setattr(h.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 0))])
    assert h.resolve_host("ornek.test") == ["93.184.216.34"]

    def boom(*a, **k):
        raise h.socket.gaierror(11001, "yok")

    monkeypatch.setattr(h.socket, "getaddrinfo", boom)
    with pytest.raises(h.socket.gaierror):
        h.resolve_host("ornek.test")


# --- 9. MCP ---

def test_strip_control_ansi_ve_denetim_karakterlerini_siler_satir_ve_sekmeyi_korur():
    raw = "ok\x1b[31mkirmizi\x1b[0m\ta\x00b\x07c\x1b]0;baslik\x07d\rx\x7fy\x85z\nson"
    assert mcp.strip_control(raw) == "okkirmizi\tabcdxyz\nson"
    assert mcp.strip_control("Türkçe şğüİ — düz") == "Türkçe şğüİ — düz"


def test_strip_control_cf_dcs_pm_apc_ve_c1_csi_kacaklarini_siler():
    esc = chr(27)
    # Cf: bidi, sıfır genişlik, BOM, soft hyphen, Unicode etiketleri (U+E0000 bloğu)
    assert mcp.strip_control("a‮b⁦c​d‍e﻿­f") == "abcdef"
    assert mcp.strip_control("x" + "".join(chr(0xE0000 + i) for i in range(0x20, 0x7F)) + "y") == "xy"
    # ESC tabanlı DCS/PM/APC/SOS/OSC dizileri yükleriyle birlikte gider
    for intro in "P^_X]":
        assert mcp.strip_control(f"a{esc}{intro}q#0;payload{esc}\\b") == "ab", intro
    assert mcp.strip_control(f"a{esc}]0;t{chr(7)}b") == "ab"
    # C1 biçimleri: CSI 0x9B ve DCS/OSC/PM/APC (ST 0x9C)
    assert mcp.strip_control("a\x9b31mb") == "ab"
    assert mcp.strip_control("a\x90q#0\x9cb\x9d0;t\x9cc\x9eZ\x9cd\x9fY\x9ce") == "abcde"
    assert mcp.strip_control("\x9b\x80\x9f") == ""
    # Satır sonu, sekme ve Türkçe harfler kalır
    assert mcp.strip_control("Çalışma\tşğüİıÖ\nson") == "Çalışma\tşğüİıÖ\nson"


def test_tool_ajanlar_proje_adini_ve_alanlari_temizler(monkeypatch):
    monkeypatch.setattr(mcp, "_snapshot", lambda: {
        "projects": [{"id": "p1", "name": "Masa\x1b]0;x\x07‮\x9b31m"}],
        "agents": [{"session_id": "s​1", "state": "running", "attention": "a\x1b[31m", "project_id": "p1",
                    "provider": "claude\x85", "subagents": 0, "context_pct": 1}],
    })
    out = json.loads(mcp.tool_ajanlar({}))
    assert out[0]["proje"] == "Masa" and out[0]["oturum"] == "s1"
    assert out[0]["dikkat"] == "a" and out[0]["saglayici"] == "claude"


class _FakeWS:
    def __init__(self, clock, step, msgs):
        self.clock, self.step, self.msgs, self.timeouts = clock, step, list(msgs), []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send(self, _data):
        pass

    def recv(self, timeout=None):
        self.timeouts.append(timeout)
        self.clock["t"] += self.step  # her alım zaman harcar
        return self.msgs.pop(0)


def test_daemon_call_toplam_sure_olaylarla_sifirlanmaz(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(mcp.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(mcp, "_read_daemon_json", lambda: (8770, "tok"))
    events = ['{"seq": %d, "event": "x"}' % i for i in range(10)]
    ws = _FakeWS(clock, 2.0, ['{"ok": true}'] + events + ['{"id": "1", "ok": true, "data": {}}'])
    import websockets.sync.client as wsc
    monkeypatch.setattr(wsc, "connect", lambda *a, **k: ws)
    with pytest.raises(mcp.ToolError, match="bağlanılamadı"):
        mcp.daemon_call("snapshot", None, timeout=5.0)
    assert len(ws.timeouts) == 3  # 5 sn bütçe: 2+2 sonra kalan 1 sn; üçüncü alım bütçeyi aştı
    assert ws.timeouts == sorted(ws.timeouts, reverse=True) and ws.timeouts[0] <= 5.0


def test_daemon_call_zamaninda_yanit_doner(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(mcp.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(mcp, "_read_daemon_json", lambda: (8770, "tok"))
    ws = _FakeWS(clock, 0.5, ['{"ok": true}', '{"seq": 1}', '{"id": "1", "ok": true, "data": {"a": 1}}'])
    import websockets.sync.client as wsc
    monkeypatch.setattr(wsc, "connect", lambda *a, **k: ws)
    assert mcp.daemon_call("snapshot", None, timeout=5.0) == {"a": 1}


# --- 10. kurulum yürütücüsü ---

class _Out(io.StringIO):
    def __init__(self, text=""):
        super().__init__(text)
        self.was_closed = False

    def close(self):
        self.was_closed = True
        super().close()


class _Proc:
    pid = 4242

    def __init__(self, code=0, out="satir\n"):
        self.stdout, self.code = _Out(out), code

    def wait(self):
        return self.code

    def kill(self):
        self.code = -9


def test_kurulum_exec_stdout_kapatir_ve_proc_kilit_altinda_sifirlanir(tmp_path):
    proc = _Proc(0, "bir\niki\n")
    hub = SimpleNamespace(publish=lambda *a: None)
    svc = SetupService(hub, tmp_path, popen=lambda *a, **k: proc, refresh=lambda: None)
    code, tail = svc._exec(["x"])
    assert code == 0 and tail == "bir\niki"
    assert proc.stdout.was_closed is True
    assert svc._proc is None


def test_kurulum_exec_wait_hata_verse_de_stdout_kapanir(tmp_path):
    class Boom(_Proc):
        def wait(self):
            raise RuntimeError("wait")

    proc = Boom()
    svc = SetupService(SimpleNamespace(publish=lambda *a: None), tmp_path, popen=lambda *a, **k: proc,
                       refresh=lambda: None)
    with pytest.raises(RuntimeError):
        svc._exec(["x"])
    assert proc.stdout.was_closed is True and svc._proc is None


# --- Denetim 1 iyileştirmeleri: ORTA-1, ORTA-2, DÜŞÜK-2 ---

def _acc_summary(aid: str, label: str) -> p.AccountSummary:
    return p.AccountSummary(id=aid, label=label, tool="claude", order=0, uses_home_config=True,
                            launch_default=True, logged_in=True)


def test_account_watcher_eski_poll_apply_sonrasini_ezmez_ve_apply_thread_kullanir(tmp_path, monkeypatch):
    published: list[list[p.AccountSummary]] = []
    handlers: dict[str, object] = {}
    hub = SimpleNamespace(
        publish=lambda ev, data: published.append(list(data.accounts)) if ev == "accounts.changed" else None,
        register=lambda name, fn: handlers.__setitem__(name, fn),
    )
    cfg = SimpleNamespace(root=tmp_path, accounts=(SimpleNamespace(id="a1", label="Eski"),), profiles={})
    watcher = wiring.AccountWatcher(hub, cfg)
    wiring.register_account_add(hub, cfg, watcher=watcher)

    poll_entered = threading.Event()
    release_poll = threading.Event()
    apply_threads: list[int] = []

    def fake_summaries(accounts, _home=None, _now=None, _official=None):
        label = accounts[0].label
        if label == "Eski":
            poll_entered.set()
            assert release_poll.wait(timeout=5.0)
            return [_acc_summary("a1", "Eski")]
        apply_threads.append(threading.get_ident())
        return [_acc_summary("a1", "Yeni")]

    monkeypatch.setattr(wiring, "account_summaries", fake_summaries)
    monkeypatch.setattr(accmod, "rename_account", lambda _root, _aid, lbl: (SimpleNamespace(id="a1", label=lbl),))

    async def run():
        main_tid = threading.get_ident()
        poll_task = asyncio.create_task(watcher.poll_once())
        await asyncio.to_thread(poll_entered.wait, 5.0)
        res = await handlers["account.rename"](p.AccountRenameParams(id="a1", label="Yeni"))
        release_poll.set()
        await poll_task
        return main_tid, res

    main_tid, res = asyncio.run(run())
    assert [a.label for a in res.accounts] == ["Yeni"]
    assert apply_threads and apply_threads[0] != main_tid
    assert [[a.label for a in snap] for snap in published] == [["Yeni"]]
    assert [a.label for a in watcher._last] == ["Yeni"]


def test_panel_state_lock_eszamanli_rescan_ve_okumada_keyerror_vermez(tmp_path):
    cfg = SimpleNamespace(root=tmp_path, data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=False)
    svc.out.mkdir(parents=True, exist_ok=True)
    for name in ("p1", "p2"):
        d = svc.panels_dir / name
        d.mkdir(parents=True)
        (d / "panel.toml").write_text('interval_s = 10\nstale_after_s = 60\ntimeout_s = 10\nprivacy = "E0"\n', "utf-8")
        (d / "collect.py").write_text("def collect(ctx): return {}\n", "utf-8")
        (d / "schema.json").write_text('{"type": "object"}\n', "utf-8")
    svc.rescan()
    errors: list[BaseException] = []
    stop = threading.Event()

    def reader():
        try:
            while not stop.is_set():
                svc.panels()
                try:
                    svc.get(p.DataPanelGetParams(name="p1"))
                except ControlError:
                    pass
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def mutator():
        try:
            p1 = svc.panels_dir / "p1"
            p1_off = svc.panels_dir / "_p1"
            for _ in range(25):
                p1.rename(p1_off)
                svc.rescan()
                p1_off.rename(p1)
                svc.rescan()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            stop.set()

    threads = [threading.Thread(target=reader) for _ in range(3)] + [threading.Thread(target=mutator)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert not errors
    assert isinstance(svc._state_lock, type(threading.RLock()))


def test_panel_ws_komutlari_is_parcaciginda_kosar(tmp_path, monkeypatch):
    handlers: dict[str, object] = {}
    hub = SimpleNamespace(
        register=lambda name, fn: handlers.__setitem__(name, fn),
        register_snapshot=lambda *a, **k: None,
        publish=lambda *a, **k: None,
    )
    app = SimpleNamespace(
        state=SimpleNamespace(config=SimpleNamespace(root=tmp_path, data_dir=tmp_path / "data", logs_dir=tmp_path / "logs"), hub=hub),
        router=SimpleNamespace(add_event_handler=lambda *a, **k: None),
    )
    svc = setup_panels(app)
    seen: dict[str, int] = {}
    sample = p.DataPanel(name="hava", title="Hava", privacy="E0", interval_s=60, stale_after_s=120)

    def fake_panels():
        seen["list"] = threading.get_ident()
        return [sample]

    def fake_get(_params):
        seen["get"] = threading.get_ident()
        return sample

    monkeypatch.setattr(svc, "panels", fake_panels)
    monkeypatch.setattr(svc, "get", fake_get)

    async def run():
        main = threading.get_ident()
        lst = await handlers["panel.list"](p.Empty())
        got = await handlers["panel.get"](p.DataPanelGetParams(name="hava"))
        return main, lst, got

    main, lst, got = asyncio.run(run())
    assert seen["list"] != main and seen["get"] != main
    assert lst.panels == [sample] and got == sample


def test_mcp_projeler_ve_gecmis_ara_denetim_karakterlerini_temizler(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "_proj_hidden", lambda _v, _p: False)
    monkeypatch.setattr(mcp, "_project_card_e4", lambda _v, _k: False)
    monkeypatch.setattr(mcp, "_snapshot", lambda: {
        "vault_root": str(tmp_path),
        "projects": [{
            "id": "p\x1b[31m1",
            "name": "Masa\x07\x1b]0;baslik\x07",
            "status": "aktif\x00",
            "phase": "faz\x1b[1m1\x1b[0m",
            "next_action": "adim\x7f\x85son",
        }],
    })
    projeler = json.loads(mcp.tool_projeler({}))
    assert projeler == [{
        "id": "p1",
        "ad": "Masa",
        "durum": "aktif",
        "faz": "faz1",
        "sonraki_eylem": "adimson",
    }]

    monkeypatch.setattr(mcp, "daemon_call", lambda _cmd, _params: {
        "hits": [{
            "session_id": "s1",
            "seq": 1,
            "title": "Baslik\x1b[31mX\x07",
            "project": "Masa\x00",
            "provider": "claude",
            "snippet": [{"text": "mer\x1b[32mhaba"}, {"text": "\x00dunya\x85"}],
        }],
        "more": False,
        "indexing": False,
    })
    gecmis = json.loads(mcp.tool_gecmis_ara({"sorgu": "merhaba"}))
    assert gecmis["sonuclar"] == [{
        "oturum": "s1",
        "tur": 1,
        "baslik": "BaslikX",
        "proje": "Masa",
        "saglayici": "claude",
        "parca": "merhabadunya",
    }]
