"""U7 bileşen yuvası: kapalı bileşen süreç açmaz, dinamik port, çökme izolasyonu ve geri çekilme, Job Object temizliği,
yanıtsız bileşen, acil durdur, yetim süreç. Sahte bileşen: tests/fake_component.py (Türkçe/boşluklu klasörde)."""

import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

import conftest
from conftest import Live, free_port
from masa_daemon.components.manager import ComponentManager
from masa_daemon.config import load_config
from masa_daemon.runtime import bind_exclusive
from masa_daemon.ws_control import ControlError, ControlHub

FAKE = Path(__file__).with_name("fake_component.py")
DIR_NAME = "Türkçe klasör ğ"


def free_range(n: int) -> tuple[int, int]:
    """n ardışık boş port (bulunduğu anda)."""
    for _ in range(50):
        base = free_port()
        socks = [bind_exclusive("127.0.0.1", base + i) for i in range(n)]
        for s in socks:
            if s:
                s.close()
        if all(socks) and base + n < 65535:
            return base, base + n - 1
    raise RuntimeError("ardışık boş port yok")


def toml_for(root: Path, comps: dict[str, dict]) -> None:
    """Fake betiği Türkçe/boşluklu klasöre koyup bileşenleri masa.toml'a yazar."""
    d = root / DIR_NAME
    d.mkdir(exist_ok=True)
    shutil.copy(FAKE, d / "fake_component.py")
    lines = ['[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n']
    for name, spec in comps.items():
        lines.append(f"[components.{name}]")
        for k, v in spec.items():
            lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
        lines.append("")
    (root / "masa.toml").write_text("\n".join(lines), encoding="utf-8")


def spec(mode: str = "normal", *, rng: tuple[int, int] | None = None, health: bool = True, extra: list[str] | None = None,
         **kw) -> dict:
    out = {"enabled": True, "cwd": DIR_NAME, "auto_restart": False, "stop_timeout_s": 1.0,
           "command": ["{runtime_python}", "fake_component.py", "--mode", mode, *(extra or [])]}
    if rng is not None:
        out["port_range"] = list(rng)
        if health:
            out["health_path"] = "/health"
    out.update(kw)
    return out


def make(tmp_path: Path, comps: dict[str, dict], **kw) -> ComponentManager:
    toml_for(tmp_path, comps)
    cfg = load_config(tmp_path, 8770)
    hub = ControlHub("t", frozenset(), "test")
    kw.setdefault("health_interval_s", 0.1)
    kw.setdefault("health_timeout_s", 0.5)
    kw.setdefault("backoff", (0.05,))
    mgr = ComponentManager(cfg, hub, **kw)
    mgr.register()
    return mgr


async def until(pred, timeout: float = 10.0, what: str = "koşul"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"zaman aşımı: {what}")


def status(mgr: ComponentManager, name: str) -> str:
    return mgr.info(mgr.slots[name]).status


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


async def dead(pids: list[int], timeout: float = 5.0) -> None:
    await until(lambda: not any(_alive(x) for x in pids), timeout, f"süreçler ölmedi: {pids}")


# --- kapalı bileşen ---

def test_varsayilan_kapali_ve_bozuk_tanim_kapali(tmp_path):
    toml_for(tmp_path, {"acik": spec(), "varsayilan": {"command": ["x"]}, "bozuk": {"enabled": True},
                        "portlu": spec(rng=(8770, 8775))})
    cfg = load_config(tmp_path, 8770)
    by = {c.name: c for c in cfg.components}
    assert by["acik"].enabled and not by["acik"].error
    assert not by["varsayilan"].enabled  # fail-closed
    assert by["bozuk"].error.startswith("bozuk tanım") and not by["bozuk"].enabled
    assert "daemon portunu" in by["portlu"].error and not by["portlu"].enabled


def test_kapali_bilesen_surec_baslatmaz(tmp_path):
    async def go():
        mgr = make(tmp_path, {"kapali": spec(enabled=False, rng=free_range(2))})
        await mgr.autostart()
        with pytest.raises(ControlError) as e:
            await mgr.start("kapali")
        assert e.value.code == "bad_request"
        with pytest.raises(ControlError):
            await mgr.restart("kapali")
        s = mgr.slots["kapali"]
        assert s.proc is None and s.job is None and s.task is None
        assert status(mgr, "kapali") == "disabled" and not mgr.infos()[0].enabled
        assert not mgr.cfg.logs_dir.joinpath("components").exists()  # spawn hiç denenmedi
        assert not mgr.state_dir.exists()
        mgr.emergency_stop()
        await mgr.shutdown()
        assert status(mgr, "kapali") == "disabled"
        with pytest.raises(ControlError) as e2:
            await mgr.start("yok")
        assert e2.value.code == "not_found"
    asyncio.run(go())


# --- dinamik port ---

def test_dinamik_port_dolu_portlari_atlar(tmp_path):
    async def go():
        lo, hi = free_range(4)
        held = [bind_exclusive("127.0.0.1", lo), bind_exclusive("127.0.0.1", lo + 1)]
        assert all(held)
        mgr = make(tmp_path, {"a": spec(rng=(lo, hi))})
        try:
            info = await mgr.start("a")
            await until(lambda: status(mgr, "a") == "running", what="running")
            info = mgr.info(mgr.slots["a"])
            assert info.port == lo + 2  # dolu ilk ikisi atlandı
            assert info.pid and psutil.pid_exists(info.pid)
            assert (mgr.state_dir / "a.json").is_file()
            pid = info.pid
            stopped = await mgr.stop("a")
            assert stopped.status == "stopped" and stopped.port is None and stopped.pid is None
            await dead([pid])
            assert not (mgr.state_dir / "a.json").exists()
        finally:
            await mgr.shutdown()
            for s in held:
                s.close()
    asyncio.run(go())


def test_iki_bilesen_ayni_port_almaz(tmp_path):
    async def go():
        rng = free_range(4)
        mgr = make(tmp_path, {"a": spec(rng=rng), "b": spec(rng=rng)})
        try:
            await mgr.autostart()
            await until(lambda: status(mgr, "a") == "running" and status(mgr, "b") == "running", what="ikisi de running")
            assert mgr.slots["a"].port != mgr.slots["b"].port
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_aralikta_bos_port_yoksa_failed_ve_daemon_yasar(tmp_path):
    async def go():
        lo, _ = free_range(1)
        held = bind_exclusive("127.0.0.1", lo)
        assert held
        mgr = make(tmp_path, {"a": spec(rng=(lo, lo), max_restarts=2, auto_restart=True)})
        try:
            await mgr.start("a")
            await until(lambda: status(mgr, "a") == "failed", what="failed")
            assert "boş port" in mgr.infos()[0].last_error
        finally:
            held.close()
            await mgr.shutdown()
    asyncio.run(go())


# --- çökme döngüsü ---

def test_cokme_dongusu_geri_cekilme_sonra_failed(tmp_path):
    async def go():
        mgr = make(tmp_path, {"c": spec("crash-immediate", auto_restart=True, max_restarts=3)}, backoff=(0.05, 0.1))
        seen: list[str] = []
        mgr.hub.publish = lambda ev, d: seen.append(d.status) if not seen or seen[-1] != d.status else None  # type: ignore[method-assign]
        try:
            await mgr.start("c")
            await until(lambda: status(mgr, "c") == "failed", what="failed")
            info = mgr.infos()[0]
            assert info.restarts == 3 and "kod 3" in info.last_error and info.pid is None
            assert seen.count("crashed") == 2 and seen.count("starting") == 3  # 2 geri çekilme, 3 deneme
            await asyncio.sleep(0.4)
            assert status(mgr, "c") == "failed"  # otomatik başlatma kesildi
            await mgr.start("c")  # elle başlatma sayaçları sıfırlar
            await until(lambda: status(mgr, "c") == "failed", what="tekrar failed")
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_otomatik_yeniden_baslatma_kapaliysa_crashed_kalir(tmp_path):
    async def go():
        mgr = make(tmp_path, {"c": spec("crash-immediate", auto_restart=False)})
        try:
            await mgr.start("c")
            await until(lambda: status(mgr, "c") == "crashed", what="crashed")
            await asyncio.sleep(0.3)
            assert status(mgr, "c") == "crashed" and mgr.slots["c"].proc is None
        finally:
            await mgr.shutdown()
    asyncio.run(go())


# --- Job Object ---

def test_job_object_alt_surecleri_temizler(tmp_path):
    async def go():
        pidfile = tmp_path / DIR_NAME / "alt.pid"
        mgr = make(tmp_path, {"k": spec("spawn-children", rng=free_range(2), extra=["--pidfile", str(pidfile)])})
        try:
            await mgr.start("k")
            await until(lambda: status(mgr, "k") == "running" and pidfile.exists() and pidfile.read_text(), what="alt süreç")
            child, root = int(pidfile.read_text()), mgr.slots["k"].proc.pid
            assert psutil.pid_exists(child)
            await mgr.stop("k")
            await dead([root, child])
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_cokme_alt_surecleri_de_temizler(tmp_path):
    async def go():
        pidfile = tmp_path / DIR_NAME / "alt.pid"
        mgr = make(tmp_path, {"k": spec("spawn-children", rng=free_range(2), extra=["--pidfile", str(pidfile)])})
        try:
            await mgr.start("k")
            await until(lambda: status(mgr, "k") == "running" and pidfile.exists() and pidfile.read_text(), what="alt süreç")
            child = int(pidfile.read_text())
            psutil.Process(mgr.slots["k"].proc.pid).kill()  # kök dışarıdan öldürüldü
            await until(lambda: status(mgr, "k") == "crashed", what="crashed")
            await dead([child])  # yetim çocuk kalmadı
        finally:
            await mgr.shutdown()
    asyncio.run(go())


# --- yanıt vermeyen bileşen ---

def test_baslangicta_yanit_yoksa_zaman_asimi(tmp_path):
    async def go():
        mgr = make(tmp_path, {"h": spec("hang", rng=free_range(2), start_timeout_s=1.0)})
        try:
            await mgr.start("h")
            await until(lambda: status(mgr, "h") == "starting", what="starting")
            pid = mgr.slots["h"].proc.pid
            await until(lambda: status(mgr, "h") == "crashed", timeout=8, what="zaman aşımı")
            assert "zaman aşımı" in mgr.infos()[0].last_error
            await dead([pid])
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_calisirken_yanit_kesilirse_crashed(tmp_path):
    async def go():
        mgr = make(tmp_path, {"f": spec("freeze-later", rng=free_range(2))})
        try:
            await mgr.start("f")
            await until(lambda: status(mgr, "f") == "running", what="running")
            pid = mgr.slots["f"].proc.pid
            await until(lambda: status(mgr, "f") == "crashed", timeout=10, what="yanıtsız")
            assert "yanıt vermiyor" in mgr.infos()[0].last_error
            await dead([pid])
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_nazik_durdurmayi_yok_sayan_bilesen_job_ile_oldurulur(tmp_path):
    async def go():
        mgr = make(tmp_path, {"h": spec("hang", stop_timeout_s=0.5)})
        try:
            await mgr.start("h")
            await until(lambda: status(mgr, "h") == "running", what="running")
            pid = mgr.slots["h"].proc.pid
            t0 = time.monotonic()
            await mgr.stop("h")
            assert time.monotonic() - t0 < 3
            await dead([pid])
            assert status(mgr, "h") == "stopped"
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_nazik_durdurma_konsol_paylasilinca_ctrl_break_ulasir(tmp_path):
    """Denetim ORTA-1: CREATE_NO_WINDOW ile CTRL_BREAK hiç ulaşmıyordu; konsol paylaşılınca bileşen kendi çıkar."""
    from masa_daemon.components import manager as m
    if not m._has_console():
        pytest.skip("test süreci konsolsuz")

    async def go():
        mgr = make(tmp_path, {"n": spec(rng=free_range(2), stop_timeout_s=10.0)})
        try:
            await mgr.start("n")
            await until(lambda: status(mgr, "n") == "running", what="running")
            proc = mgr.slots["n"].proc
            t0 = time.monotonic()
            await mgr.stop("n")
            assert time.monotonic() - t0 < 5  # 10 sn zaman aşımını beklemedi: nazik çıkış
            assert proc.returncode == 0  # fake_component CTRL_BREAK'te os._exit(0)
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_konsolsuz_daemonda_durdurma_bosuna_beklemez(tmp_path, monkeypatch):
    from masa_daemon.components import manager as m
    monkeypatch.setattr(m, "_has_console", lambda: False)

    async def go():
        mgr = make(tmp_path, {"n": spec(rng=free_range(2), stop_timeout_s=10.0)})
        try:
            await mgr.start("n")
            await until(lambda: status(mgr, "n") == "running", what="running")
            pid = mgr.slots["n"].proc.pid
            t0 = time.monotonic()
            await mgr.stop("n")
            assert time.monotonic() - t0 < 3
            await dead([pid])
        finally:
            await mgr.shutdown()
    asyncio.run(go())


# --- acil durdur ---

def test_acil_durdur_500ms_ve_alt_surecler(tmp_path):
    async def go():
        pidfile = tmp_path / DIR_NAME / "alt.pid"
        mgr = make(tmp_path, {"k": spec("spawn-children", rng=free_range(2), extra=["--pidfile", str(pidfile)]),
                              "n": spec(rng=free_range(2))})
        try:
            await mgr.autostart()
            await until(lambda: status(mgr, "k") == "running" and status(mgr, "n") == "running" and pidfile.read_text(),
                        what="ikisi running")
            pids = [mgr.slots["k"].proc.pid, mgr.slots["n"].proc.pid, int(pidfile.read_text())]
            t0 = time.monotonic()
            res = mgr.emergency_stop()
            assert time.monotonic() - t0 < 0.5
            assert {c.status for c in res.components} == {"stopped"}
            await dead(pids, 1.5)
            await asyncio.sleep(0.4)
            assert {status(mgr, "k"), status(mgr, "n")} == {"stopped"}  # denetçi geri getirmedi
        finally:
            await mgr.shutdown()
    asyncio.run(go())


def test_acil_durdur_yarim_isi_ve_geri_cekilmeyi_iptal_eder(tmp_path):
    async def go():
        mgr = make(tmp_path, {"b": spec("hang", rng=free_range(2), start_timeout_s=30),
                              "c": spec("crash-immediate", auto_restart=True, max_restarts=10)}, backoff=(5.0,))
        try:
            await mgr.start("b")  # spawn edildi, sağlık bekleniyor (yarım iş)
            await mgr.start("c")
            await until(lambda: status(mgr, "c") == "crashed" and mgr.slots["c"].next_retry_at, what="geri çekilme")
            pid = mgr.slots["b"].proc.pid
            mgr.emergency_stop()
            await dead([pid], 1.5)
            await asyncio.sleep(0.3)
            assert [status(mgr, "b"), status(mgr, "c")] == ["stopped", "stopped"]
            assert all(s.task is None for s in mgr.slots.values())
            await mgr.start("b")  # acil durdurdan sonra elle başlatma çalışır
            assert status(mgr, "b") in ("starting", "running")
        finally:
            await mgr.shutdown()
    asyncio.run(go())


# --- daemon yeniden başlarken ---

def test_yetim_surec_yeniden_baslarken_temizlenir_ve_kapanista_durur(tmp_path):
    async def go():
        mgr = make(tmp_path, {"n": spec(rng=free_range(2))})
        orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        try:
            mgr.state_dir.mkdir(parents=True)
            created = psutil.Process(orphan.pid).create_time()
            (mgr.state_dir / "n.json").write_text(
                json.dumps({"name": "n", "pid": orphan.pid, "port": 1, "created": created}), encoding="utf-8")
            reused = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
            (mgr.state_dir / "x.json").write_text(  # pid yeniden kullanılmış gibi: oluşma zamanı uyuşmaz
                json.dumps({"name": "x", "pid": reused.pid, "port": 1, "created": created - 100}), encoding="utf-8")
            await mgr.autostart()  # önce yetimi öldürür, sonra bileşeni başlatır
            await dead([orphan.pid])
            assert psutil.pid_exists(reused.pid) and reused.poll() is None  # yanlış süreç öldürülmedi
            reused.kill()
            await until(lambda: status(mgr, "n") == "running", what="running")
            pid = mgr.slots["n"].proc.pid
            await mgr.shutdown()  # daemon.shutdown kancası
            await dead([pid])
            assert status(mgr, "n") == "stopped"
        finally:
            orphan.kill()
            await mgr.shutdown()
    asyncio.run(go())


# --- gerçek daemon: terminaller bileşenden bağımsız ---

def _daemon_port() -> int:
    """Daemon portu efemeral aralığın (bileşen portları) dışından: aralıkla çakışıp bileşeni kapatmasın."""
    for port in range(30000, 30500):
        s = bind_exclusive("127.0.0.1", port)
        if s:
            s.close()
            return port
    raise RuntimeError("boş port yok")


def _live(tmp_path: Path, comps: dict[str, dict], monkeypatch: pytest.MonkeyPatch) -> Live:
    monkeypatch.setattr(conftest, "free_port", _daemon_port)
    toml_for(tmp_path, comps)
    (tmp_path / "vault").mkdir(exist_ok=True)
    (tmp_path / "code").mkdir(exist_ok=True)
    with (tmp_path / "masa.toml").open("a", encoding="utf-8") as f:
        f.write('[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n')
    return Live(tmp_path)


def _components(live: Live) -> dict[str, dict]:
    reply = live.call("component.list", {})
    assert reply["ok"], reply
    return {c["name"]: c for c in reply["data"]["components"]}


def _wait(pred, timeout: float = 15.0, what: str = "koşul"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if (v := pred()):
            return v
        time.sleep(0.1)
    raise AssertionError(f"zaman aşımı: {what}")


def _terminal_running(live: Live, tid: str) -> bool:
    snap = live.call("snapshot", {})["data"]
    return any(t["id"] == tid and t["status"] == "running" for t in snap["terminals"])


def test_bilesen_cokunce_terminal_ve_daemon_yasar(tmp_path, monkeypatch):
    live = _live(tmp_path, {"c": spec("crash-immediate", auto_restart=True, max_restarts=2),
                            "n": spec(rng=free_range(2))}, monkeypatch)
    try:
        tid = live.open()
        _wait(lambda: _components(live)["c"]["status"] == "failed", what="bileşen failed")
        comps = _components(live)
        assert comps["n"]["status"] == "running" and comps["n"]["port"]  # öbür bileşen etkilenmedi
        assert _terminal_running(live, tid)
        assert live.call("snapshot", {})["data"]["components"]  # daemon yanıt veriyor, snapshot bileşenleri taşıyor
        sc = live.attach(tid)
        sc.type("Write-Output ('SAG'+'LAM')\r")
        sc.until_text("SAGLAM", 30)  # terminal girdi/çıktısı sürüyor
    finally:
        live.stop()


def test_acil_durdur_terminallere_dokunmaz(tmp_path, monkeypatch):
    live = _live(tmp_path, {"n": spec(rng=free_range(2))}, monkeypatch)
    try:
        tid = live.open()
        _wait(lambda: _components(live)["n"]["status"] == "running", what=f"running {_components(live)}")
        pid = _components(live)["n"]["pid"]
        t0 = time.monotonic()
        reply = live.call("component.emergency_stop", {})
        assert reply["ok"] and time.monotonic() - t0 < 1.0
        assert {c["status"] for c in reply["data"]["components"]} == {"stopped"}
        _wait(lambda: not psutil.pid_exists(pid), 3, "bileşen süreci ölmedi")
        assert _terminal_running(live, tid)  # terminal yaşıyor
        again = live.call("component.start", {"name": "n"})
        assert again["ok"]
        bad = live.call("component.start", {"name": "yok"})
        assert bad["error"]["code"] == "not_found"
    finally:
        live.stop()


# --- MCP kapsamı ---

def _mcp():
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    sp = importlib.util.spec_from_file_location("masa_mcp_u7", root / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(sp)
    sys.modules["masa_mcp_u7"] = mod
    sp.loader.exec_module(mod)
    return mod


def _comp(**o) -> dict:
    return {"name": "asistan", "label": "Asistan", "enabled": True, "mcp": True, "status": "running", "port": 8771,
            "restarts": 0, "last_error": "", **o}


@pytest.mark.parametrize("comps,gorunur", [
    ([_comp()], True),
    ([_comp(mcp=False)], False),  # kapsam dışı
    ([_comp(enabled=False, status="disabled")], False),  # kapalı
    ([], False),
    (None, False),  # eski daemon: alan yok
])
def test_mcp_bilesen_araci_kapsama_gore_gorunur(monkeypatch, comps, gorunur):
    mcp = _mcp()
    snap = {} if comps is None else {"components": comps}
    monkeypatch.setattr(mcp, "_snapshot", lambda: snap)
    listed = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert ("masa_bilesenler" in {t["name"] for t in listed}) is gorunur
    called = mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "masa_bilesenler"}})
    if gorunur:
        text = called["result"]["content"][0]["text"]
        assert json.loads(text)[0]["ad"] == "asistan"
    else:
        assert called["error"]["code"] == mcp.INVALID_PARAMS  # kapalıyken çağrılamaz


def test_mcp_daemon_yoksa_bilesen_araci_gizli(monkeypatch):
    mcp = _mcp()

    def yok():
        raise mcp.ToolError("daemon yok")

    monkeypatch.setattr(mcp, "_snapshot", yok)
    listed = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert "masa_bilesenler" not in {t["name"] for t in listed}


def test_salt_okuma_token_yalniz_bilesen_listeler():
    from masa_daemon import auth
    assert "component.list" in auth.READ_COMMANDS
    assert not {"component.start", "component.stop", "component.restart", "component.emergency_stop"} & auth.READ_COMMANDS
