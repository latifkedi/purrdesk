"""0.7.0 daemon denetimi, ikinci tur: bağımsız denetçi bulgularının regresyon testleri."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.store import Database
from masa_daemon.terminal.manager import Terminal, TerminalManager
from masa_daemon.terminal.session import Session
from masa_daemon.ws_control import ControlHub

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
HOST = "127.0.0.1:8770"


def _hub() -> ControlHub:
    return ControlHub("tok", frozenset({HOST}), "0")


class _GatePty:
    """Yazımı kapı açılana dek bloklayan sahte PTY; `written` yalnız tamamlanan yazımları tutar."""

    pid = 1
    exit_code = 0

    def __init__(self) -> None:
        self.write_gate = threading.Event()
        self.read_gate = threading.Event()
        self.entered = threading.Event()
        self.written: list[str] = []

    def read(self):
        self.read_gate.wait(5.0)
        raise EOFError

    def write(self, text):
        self.entered.set()
        self.write_gate.wait(5.0)
        self.written.append(text)

    def resize(self, _c, _r):
        pass

    def wait(self, _t):
        return 0

    def close(self):
        pass


class _Job:
    """Job kapanınca süreç ölür: okuyucu EOF görür, bloklu yazım döner."""

    def __init__(self, pty: _GatePty) -> None:
        self.pty, self.closed = pty, 0

    def close(self):
        self.closed += 1
        self.pty.read_gate.set()
        self.pty.write_gate.set()


def _session(timeout: float = 0.05, limit: int = 64) -> tuple[Session, _GatePty, _Job]:
    pty = _GatePty()
    job = _Job(pty)
    sess = Session(pty, job, asyncio.get_running_loop(), lambda _s: None, 80, 24)  # type: ignore[arg-type]
    sess.write_timeout_s, sess.max_write_queue = timeout, limit
    return sess, pty, job


async def _end(sess: Session, pty: _GatePty) -> None:
    pty.write_gate.set()
    pty.read_gate.set()
    await asyncio.wait_for(sess._done.wait(), 3.0)


async def _until(cond, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "koşul gerçekleşmedi"
        await asyncio.sleep(0.01)


# --- 1: acil durdurma ve döngü durumuna dokunan komutlar olay döngüsünde koşar ---

def test_acil_durdur_komutu_olay_dongusunde_kosar(tmp_path):
    from masa_daemon.components.manager import ComponentManager

    async def go():
        hub = _hub()
        cfg = SimpleNamespace(components=(), runtime_dir=tmp_path)
        mgr = ComponentManager(cfg, hub)  # type: ignore[arg-type]
        seen: list[int] = []
        real = mgr.emergency_stop
        mgr.emergency_stop = lambda: (seen.append(threading.get_ident()), real())[1]  # type: ignore[method-assign]
        mgr.register()
        resp = await hub._dispatch(SimpleNamespace(id="1", cmd="component.emergency_stop", data=p.Empty()))
        assert resp["ok"] is True
        assert seen == [threading.get_ident()]
    asyncio.run(go())


def test_isaretsiz_senkron_komut_dongude_isaretli_is_parcaciginda():
    async def go():
        hub, seen = _hub(), {}
        hub.register("component.list", lambda _d: seen.setdefault("dongu", threading.get_ident()) and {})
        hub.register("settings.get", lambda _d: seen.setdefault("disk", threading.get_ident()) and {}, blocking=True)
        for cmd in ("component.list", "settings.get"):
            assert (await hub._dispatch(SimpleNamespace(id="1", cmd=cmd, data=p.Empty())))["ok"] is True
        assert seen["dongu"] == threading.get_ident() != seen["disk"]
    asyncio.run(go())


def test_uygulamadaki_senkron_komutlarin_siniflandirmasi(tmp_path):
    import inspect

    from masa_daemon import config
    from masa_daemon.app import create_app

    app = create_app(config.load_config(tmp_path, 8770), "tok")
    try:
        hub = app.state.hub
        sync = {c for c, h in hub.handlers.items() if not inspect.iscoroutinefunction(h)}
        # yeni senkron komut eklenince burada bilinçli karar verilir: döngü durumu mu, saf disk/SQLite mı
        assert sync - hub.blocking_commands == {
            "project.get", "component.list", "component.start", "component.stop", "component.restart",
            "browser.tabs.sync", "browser.agent.reply", "browser.agent.stop"}
        assert hub.blocking_commands == {
            "settings.get", "settings.set", "activity.list", "diag.report", "diag.export", "diag.clear",
            "browser.visit.record", "browser.visit.recent", "browser.visit.search", "browser.visit.clear",
            "browser.exclusions.get", "browser.exclusions.set", "browser.page.share", "browser.page.shared",
            "routines.list", "routines.create", "routines.update", "routines.delete", "routines.run_now",
            "routines.runs", "routines.stop"}
    finally:
        app.state.db.close()


# --- 2: donmuş terminal kapatılınca Job her durumda kapanır ---

def test_donmus_terminal_nazik_kapatmada_job_kapanir():
    async def go():
        sess, _pty, job = _session()
        await asyncio.wait_for(sess.close(False, grace=0.05, finish_timeout=2.0), 4.0)
        assert job.closed >= 1 and sess.exited
    asyncio.run(go())


def test_kapatma_gorevi_iptal_edilse_de_job_kapanir():
    async def go():
        sess, _pty, job = _session(timeout=5.0)
        task = asyncio.create_task(sess.close(False))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert job.closed >= 1
        await asyncio.wait_for(sess._done.wait(), 3.0)
    asyncio.run(go())


# --- 3: kuyruk sınırı gerçek bekleyen yazımları sayar; girdi kaybolmaz, çiftlenmez ---

def test_zaman_asimina_dusen_yazim_kuyrukta_sayilir():
    async def go():
        sess, pty, _job = _session(limit=2)
        try:
            for text in ("a", "b", "c"):
                with pytest.raises(TimeoutError):
                    await sess.write(text)
            pty.write_gate.set()
            await _until(lambda: len(pty.written) == 2)
            await sess.write("d")
            assert pty.written == ["a", "b", "d"]  # "c" sınırda reddedildi; a ve b bir kez yazıldı
        finally:
            await _end(sess, pty)
    asyncio.run(go())


def test_dolu_kuyruk_yer_acilinca_yazimi_kabul_eder():
    async def go():
        sess, pty, _job = _session(timeout=1.0, limit=1)
        try:
            first = asyncio.create_task(sess.write("a"))
            await asyncio.sleep(0.02)
            second = asyncio.create_task(sess.write("b"))
            await asyncio.sleep(0.02)
            pty.write_gate.set()
            await asyncio.gather(first, second)
            assert pty.written == ["a", "b"]
        finally:
            await _end(sess, pty)
    asyncio.run(go())


def test_ws_buyuk_yapistirma_kaybolmaz_ciftlenmez_ve_kodlar_ayrilir():
    from starlette.websockets import WebSocketDisconnect

    from masa_daemon import ws_term

    async def go():
        sess, pty, _job = _session(limit=2)
        paste = "ğ" * 200_000
        frames: list = [{"type": "websocket.receive", "bytes": x.encode()} for x in (paste, "x", "kayip")]
        sent: list[dict] = []
        parked = asyncio.Event()

        class _WS:
            headers = {"host": HOST}

            async def accept(self):
                pass

            async def receive_text(self):
                return json.dumps({"type": "attach", "token": "tok", "cols": 80, "rows": 24})

            async def receive(self):
                if frames:
                    return frames.pop(0)
                await parked.wait()
                raise WebSocketDisconnect(1000)

            async def send_text(self, text):
                sent.append(json.loads(text))

            async def send_bytes(self, _b):
                pass

            async def close(self, code=1000):
                pass

        mgr = SimpleNamespace(hub=_hub(), get=lambda _i: SimpleNamespace(session=sess), notify_input=lambda _i, **_k: None)
        task = asyncio.create_task(ws_term.serve(_WS(), "t1", mgr))  # type: ignore[arg-type]
        try:
            await _until(lambda: len(sent) == 3)
            # busy = girdi sırada (yeniden yapıştırma), limit_reached = girdi alınmadı
            assert [f["code"] for f in sent] == ["busy", "busy", "limit_reached"]
            pty.write_gate.set()
            await _until(lambda: len(pty.written) == 2)
            assert pty.written == [paste, "x"]
        finally:
            parked.set()
            await task
            await _end(sess, pty)
    asyncio.run(go())


# --- 4: gizlilik işaretleri ---

def _flaky(db: Database, monkeypatch, table: str) -> dict:
    real, st = db._exec, {"on": True}

    def run(sql, args=(), **kw):
        if st["on"] and table in sql and sql.lstrip().upper().startswith("INSERT"):
            raise sqlite3.OperationalError("database is locked")
        return real(sql, args, **kw)

    monkeypatch.setattr(db, "_exec", run)
    return st


def _window(db: Database, tid: str = "t1"):
    return db.with_conn(lambda c: c.execute(
        "SELECT until FROM hidden_windows WHERE terminal_id=?", (tid,)).fetchone())


def test_gizli_isaret_okuma_ile_yeniden_deneme_arasinda_kaybolmaz(tmp_path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    st = _flaky(db, monkeypatch, "hidden_marks")
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.add_hidden_mark("session", "s1")
        flaky = db._exec

        def select_sonrasi_bekle(sql, args=(), **kw):
            rows = flaky(sql, args, **kw)
            if sql.startswith("SELECT id FROM hidden_marks"):
                st["on"] = False  # yeniden deneme tam bu arada başarabilir
                deadline = time.monotonic() + 1.2
                while db._hidden_pending["session"] and time.monotonic() < deadline:
                    time.sleep(0.01)
            return rows

        monkeypatch.setattr(db, "_exec", select_sonrasi_bekle)
        assert "s1" in db.hidden_marks("session")
    finally:
        db.close()


def test_gizli_isaret_ilk_denemeden_itibaren_gorunur(tmp_path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    real, seen = db._exec, []

    def run(sql, args=(), **kw):
        if "INSERT OR IGNORE INTO hidden_marks" in sql and len(seen) < 2:
            seen.append("s1" in db.hidden_marks("session"))
            raise sqlite3.OperationalError("database is locked")
        return real(sql, args, **kw)

    monkeypatch.setattr(db, "_exec", run)
    try:
        db.add_hidden_mark("session", "s1")
        assert seen == [True, True]
    finally:
        db.close()


def test_kapanis_bekleyen_isaret_ve_pencereyi_yazar(tmp_path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    marks = _flaky(db, monkeypatch, "hidden_marks")
    wins = _flaky(db, monkeypatch, "hidden_windows")
    with pytest.raises(sqlite3.OperationalError):
        db.add_hidden_mark("session", "s1")
    with pytest.raises(sqlite3.OperationalError):
        db.set_hidden_window("t1", "C--code-alfa", 1.0, 2.0)
    marks["on"] = wins["on"] = False
    db.close()
    db.close()  # ikinci çağrı zararsız
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    try:
        assert db.hidden_marks("session") == {"s1"}
        assert _window(db) == (2.0,)
    finally:
        db.close()


def test_gizli_pencere_yeniden_denenir_eski_deger_yeniyi_ezmez(tmp_path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    st = _flaky(db, monkeypatch, "hidden_windows")
    try:
        for tid in ("t1", "t2"):
            with pytest.raises(sqlite3.OperationalError):
                db.set_hidden_window(tid, "C--code-alfa", 1.0, None)
        st["on"] = False
        db.set_hidden_window("t1", "C--code-alfa", 1.0, 5.0)  # pencere kapandı
        deadline = time.monotonic() + 3.0
        while _window(db, "t2") is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _window(db, "t2") == (None,)
        time.sleep(0.6)  # bir tur daha: bekleyen eski (açık) değer geri yazılmamalı
        assert _window(db, "t1") == (5.0,)
    finally:
        db.close()


# --- 5: izin olayında agent_id yoksa sahibi bilinmiyor ---

def test_sahibi_bilinmeyen_izni_alt_ajan_olayi_cozer():
    from masa_daemon.agents import AgentRegistry, claude

    reg = AgentRegistry(_hub())

    def send(ts: int, name: str, **kw):
        ev = claude.to_event({"session_id": "s1", "hook_event_name": name, **kw}, ts)
        assert ev is not None
        reg.apply(ev)
        return next(a for a in reg.list() if a.session_id == "s1").state

    send(1, "SessionStart")
    send(2, "UserPromptSubmit")
    send(3, "SubagentStart", agent_id="sub1")
    assert send(4, "PermissionRequest", tool_name="Bash") == "permission"
    # izinden sonra doğan alt ajan izni istemiş olamaz: dikkat sürer
    send(5, "SubagentStart", agent_id="sub2")
    assert send(6, "PostToolUse", agent_id="sub2", tool_name="Read", tool_use_id="t1") == "permission"
    assert send(7, "PostToolUse", agent_id="sub1", tool_name="Bash", tool_use_id="t2") == "running"
    assert reg.attention() == []
    # sahibi bilinen izin: yalnız sahibi çözer
    assert send(8, "PermissionRequest", agent_id="sub1", tool_name="Bash") == "permission"
    assert send(9, "PostToolUse", agent_id="sub2", tool_name="Read", tool_use_id="t3") == "permission"
    assert send(10, "PostToolUse", agent_id="sub1", tool_name="Bash", tool_use_id="t4") == "running"


# --- 6: süreç çıkınca kuyruktaki yazım CancelledError fırlatmaz ---

def test_surec_cikinca_kuyruktaki_yazim_sessizce_biter():
    async def go():
        sess, pty, _job = _session(timeout=2.0)
        writes = [asyncio.create_task(sess.write(x)) for x in ("a", "b")]
        await asyncio.sleep(0.05)
        sess._finish(0)
        assert await asyncio.gather(*writes, return_exceptions=True) == [None, None]
        assert pty.written == ["a"]
    asyncio.run(go())


# --- 7: ikinci kapanış çağrısı süren kancaları bekler ---

def test_ikinci_kapanis_cagrisi_ortak_gorevi_bekler():
    async def go():
        hub, log = _hub(), []

        async def slow(kill):
            await asyncio.sleep(0.1)
            log.append(kill)

        hub.shutdown_hooks.append(slow)
        first = asyncio.create_task(hub.run_shutdown_hooks(True))
        await asyncio.sleep(0.02)
        first.cancel()  # isteği yollayan soket koptu: kancalar yine tamamlanır
        await hub.run_shutdown_hooks(False)
        assert log == [True]
        await hub.run_shutdown_hooks(False)
        assert log == [True]
    asyncio.run(go())


# --- 8: zaman aşımına düşen mühürleme metni sonradan yarım yazılmaz ---

def _seal_manager(sess: Session) -> TerminalManager:
    cfg = SimpleNamespace(profiles={"claude": {"command": "pwsh"}}, accounts=(), seal_prompt="Devir.",
                          seal_timeout_s=300.0, host="127.0.0.1", port=1, max_exited=8)
    mgr = TerminalManager(cfg, SimpleNamespace(publish=lambda *a, **k: None))  # type: ignore[arg-type]
    mgr.terminals["t1"] = Terminal("t1", "l1", None, "claude", Path("."), sess)
    return mgr


def test_muhur_zaman_asiminda_siradaki_metin_geri_cekilir():
    async def go():
        sess, pty, _job = _session()
        try:
            with pytest.raises(TimeoutError):
                await sess.write("kullanici")
            assert (await _seal_manager(sess).seal(p.TerminalSealParams(id="t1"))).seal == "timeout"
            pty.write_gate.set()
            await sess.write("son")
            assert pty.written == ["kullanici", "son"]
        finally:
            await _end(sess, pty)
    asyncio.run(go())


def test_muhur_yazimi_baslamissa_enter_ile_tamamlanir():
    async def go():
        sess, pty, _job = _session()
        try:
            assert (await _seal_manager(sess).seal(p.TerminalSealParams(id="t1"))).seal == "timeout"
            pty.write_gate.set()
            await sess.write("son")
            assert pty.written == ["Devir.", "\r", "son"]
        finally:
            await _end(sess, pty)
    asyncio.run(go())
