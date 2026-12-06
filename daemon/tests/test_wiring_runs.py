"""Bağlama: P5 terminal ↔ P9 terminal_runs. Gerçek pwsh, geçici kök; gerçek vault'a dokunulmaz."""

import time

from conftest import Live, ready, write_term_toml


def _wait(cond, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("koşul gerçekleşmedi")


_RUN_COLS = ("id", "launch_id", "project_id", "profile", "cwd", "started_at", "ended_at", "exit_code", "last_session_id")


def _get_run(db, launch_id):
    rows = db._exec(f"SELECT {', '.join(_RUN_COLS)} FROM terminal_runs WHERE launch_id = ?", (launch_id,))
    return dict(zip(_RUN_COLS, rows[0])) if rows else None


def _run(live, launch_id):
    return _get_run(live.app.state.db, launch_id)


def test_acilinca_satir_acik_cikinca_cikis_kodu_yazili(live):
    reply = live.call("terminal.open", {"profile": "pwsh"})
    assert reply["ok"], reply
    launch_id = reply["data"]["launch_id"]
    run = _run(live, launch_id)
    assert run is not None and run["ended_at"] is None and run["profile"] == "pwsh"
    assert run["cwd"].lower() == str(live.cfg.vault_root.resolve()).lower()
    s = live.attach(reply["data"]["id"])
    ready(s)
    s.type("exit 7\r")
    run = _wait(lambda: (r := _run(live, launch_id))["ended_at"] is not None and r)
    assert run["exit_code"] == 7


def test_terminal_close_kaydi_kapatir(live):
    tid = live.open()
    launch_id = next(t for t in live.app.state.terminals.list() if t.id == tid).launch_id
    assert _run(live, launch_id)["ended_at"] is None
    assert live.call("terminal.close", {"id": tid, "force": True})["ok"]
    assert _wait(lambda: _run(live, launch_id)["ended_at"] is not None)


def test_guvenli_kipte_terminal_yine_acilir_ve_kapanir(tmp_path):
    write_term_toml(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "masa.db").write_bytes(b"bu bir sqlite dosyasi degil" * 500)
    srv = Live(tmp_path)
    try:
        assert srv.app.state.db.safe_mode
        reply = srv.call("terminal.open", {"profile": "pwsh"})
        assert reply["ok"], reply
        s = srv.attach(reply["data"]["id"])
        ready(s)
        s.type("exit 0\r")
        s.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
        assert srv.call("snapshot", {})["data"]["terminals"][0]["status"] == "exited"
    finally:
        srv.stop()


def test_db_hatasi_terminali_engellemez(live, monkeypatch):
    def patla(*a, **k):
        raise RuntimeError("db bozuk")
    monkeypatch.setattr(live.app.state.db, "open_run", patla)
    monkeypatch.setattr(live.app.state.db, "close_run", patla)
    tid = live.open()
    assert live.call("terminal.close", {"id": tid, "force": True})["ok"]


def test_daemon_kapanisinda_acik_kalan_kayit_kapanir(live):
    db = live.app.state.db
    launch_id = next(t for t in [live.app.state.terminals.get(live.open())]).launch_id
    seen = {}
    real_close = db.close

    def close_once():
        seen["run"] = _get_run(db, launch_id)  # db.close() çalışırken kayıt zaten kapanmış olmalı
        real_close()

    db.close = close_once
    assert live.call("daemon.shutdown", {"kill_terminals": False})["ok"]
    assert seen["run"]["ended_at"] is not None
