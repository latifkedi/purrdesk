"""0.6.0 / #12: zamanlanmış rutinler — migration, cron, güvenlik, zamanlayıcı, kilit, zaman aşımı, kill-switch, API."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
import tomllib
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.agents.registry import AgentRegistry
from masa_daemon.app import create_app
from masa_daemon.db import Database
from masa_daemon.routines import RoutineService, fold_component, is_closed_path, mask_output, validate_command, validate_cwd
from masa_daemon.routines import repo
from masa_daemon.routines.security import validate_agent
from masa_daemon.routines.cron import CronError, next_cron_time, parse_cron
from masa_daemon.routines.service import _clean_cron, end_session, routine_account
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "rutin-test"
HOST = "127.0.0.1:8770"


def make_db(tmp_path: Path) -> Database:
    return Database(tmp_path / "masa.db", ROOT / "migrations", tmp_path / "backups")


def make_cfg(tmp_path: Path, **extra):
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ndata_dir = "data"\ncode_root = "."\n'
        '[profiles.ajan-test]\ncommand = "' + sys.executable.replace("\\", "\\\\") + '"\n'
        'args = ["-c", "print(1)"]\n',
        encoding="utf-8",
    )
    (tmp_path / "vault").mkdir(exist_ok=True)
    return config.load_config(tmp_path, 8770)


def make_svc(tmp_path: Path):
    db = make_db(tmp_path)
    cfg = make_cfg(tmp_path)
    return RoutineService(cfg, db), db, cfg


def script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def cmd_routine(svc: RoutineService, tmp_path: Path, *args: str, **kw) -> p.Routine:
    params = {
        "name": kw.pop("name", "t"),
        "schedule": kw.pop("schedule", "interval"),
        "interval_s": kw.pop("interval_s", 3600),
        "action": "command",
        "command": sys.executable,
        "args": [str(a) for a in args],
        **kw,
    }
    return svc.create(p.RoutineCreateParams(**params))


def wait_done(svc: RoutineService, run_id: str, timeout: float = 10.0) -> p.RoutineRun:
    run = svc.wait_for_run(run_id, timeout)
    assert run is not None and run.status != "running", run
    return run


# --- migration ---

def test_migration_0019_tablolari_ve_tek_aktif_kilit_indeksi(tmp_path):
    db = make_db(tmp_path)
    assert db.safe_mode is None
    with db.with_conn(lambda c: c, write=False) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"routines", "routine_runs"} <= tables
        idx = {r[1] for r in conn.execute("PRAGMA index_list(routine_runs)")}
        assert "routine_runs_single_active" in idx
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 20
    db.close()


# --- cron ---

def test_cron_ayristirma_ve_sonraki_an():
    mins, hours, doms, months, dows, dw, ww = parse_cron("*/15 9-10 * * 1-5")
    assert sorted(mins) == [0, 15, 30, 45] and sorted(hours) == [9, 10] and dw and not ww
    base = int(time.mktime((2026, 12, 16, 9, 7, 0, 0, 0, -1)) * 1000)
    nxt = next_cron_time("*/15 9-10 * * 1-5", base)
    assert nxt == int(time.mktime((2026, 12, 16, 9, 15, 0, 0, 0, -1)) * 1000)
    # Pazar 7 ve 0 aynı; gün aralığı dışındaki cumartesiyi atlar
    sat = int(time.mktime((2026, 12, 19, 10, 50, 0, 0, 0, -1)) * 1000)
    mon = next_cron_time("0 9 * * 1-5", sat)
    assert time.localtime(mon / 1000).tm_wday == 0
    for bad in ("", "* * * *", "60 * * * *", "* 24 * * *", "*/0 * * * *", "a b c d e", "5-2 * * * *"):
        with pytest.raises(CronError):
            parse_cron(bad)


# --- cwd güvenliği ---

def test_cwd_ozel_ve_depolar_varyantlari_fail_closed(tmp_path):
    cfg = make_cfg(tmp_path)
    vault = tmp_path / "vault"
    for name in ("ozel", "özel", "o\u200bzel", "o\u0308zel", ".depolar", "depolar"):
        path = vault / name if name != "depolar" else vault / ".depolar" / "depolar"
        path.mkdir(parents=True, exist_ok=True)
        with pytest.raises(ControlError) as exc:
            validate_cwd(str(path), cfg)
        assert exc.value.code == "forbidden_cwd", name
    safe = vault / "projeler"
    safe.mkdir(parents=True, exist_ok=True)
    assert validate_cwd(str(safe), cfg) == safe.resolve()
    # alt dizinden .. ile özele giriş de reddedilir
    with pytest.raises(ControlError):
        validate_cwd(str(safe / ".." / "özel"), cfg)
    assert fold_component(" Ö\u200bZEL. ") == "ozel"
    assert is_closed_path(str(vault / "a" / "o\u0308zel" / "b"))
    assert not is_closed_path(str(safe))
    for bad in ("\\\\127.0.0.1\\paylasim", str(safe) + "\\..\\..\\", str(safe) + "\\x:stream"):
        with pytest.raises(ControlError):
            validate_cwd(bad, cfg)
    with pytest.raises(ControlError):
        validate_cwd(str(tmp_path / "yok-boyle-yer"), cfg)


def test_cwd_junction_ozel_hedefine_reddedilir(tmp_path):
    cfg = make_cfg(tmp_path)
    real = tmp_path / "vault" / "ozel"
    real.mkdir(parents=True)
    link = tmp_path / "vault" / "projeler" / "kisayol"
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
    else:
        os.symlink(real, link, target_is_directory=True)
    try:
        with pytest.raises(ControlError) as exc:
            validate_cwd(str(link), cfg)
        assert exc.value.code == "forbidden_cwd"
    finally:
        if link.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True) if sys.platform == "win32" else link.unlink()


# --- komut güvenliği ve maskeleme ---

def test_komut_ve_arguman_enjeksiyonu_reddedilir():
    for bad in ("cmd", "cmd.exe", "pwsh", "powershell.exe", "bash", "x && calc", "python;calc", "python|more", "a>b", "a`b", "$(calc)"):
        with pytest.raises(ControlError):
            validate_command(bad, [])
    with pytest.raises(ControlError):
        validate_command("x/y.exe", [])
    exe, args = validate_command(sys.executable, ["-c", "print(1)", "a & b; c"])
    assert Path(exe).name.lower() in (Path(sys.executable).name.lower(), "python.exe", "python")
    assert args == ["-c", "print(1)", "a & b; c"]
    with pytest.raises(ControlError):
        validate_command(sys.executable, ["ok\x00", "x"])
    with pytest.raises(ControlError):
        validate_command(sys.executable, ["satir\nsonu"])


def test_cikti_ozeti_sirlari_ve_ozel_yolu_maskeler(tmp_path):
    cfg = make_cfg(tmp_path)
    raw = "Authorization: Bearer abcdefgh12345678 password=hunter2 C:\\x\\ozel\\gizli.md mail kisi@example.org"
    out = mask_output(raw, cfg)
    for secret in ("abcdefgh12345678", "hunter2", "ozel", "kisi@example.org"):
        assert secret not in out
    assert "***" in out


# --- servis: CRUD, doğrulama ---

def test_crud_dogrulama_ve_gecmis(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    r = cmd_routine(svc, tmp_path, "-c", "print('merhaba')", timeout_s=20)
    assert r.enabled and r.next_run_at is not None and r.action == "command"
    assert [x.id for x in svc.list().routines] == [r.id]
    up = svc.update(p.RoutineUpdateParams(id=r.id, enabled=False, name="yeni ad"))
    assert not up.enabled and up.next_run_at is None and up.name == "yeni ad"
    up2 = svc.update(p.RoutineUpdateParams(id=r.id, enabled=True))
    assert up2.enabled and up2.next_run_at is not None
    with pytest.raises(ControlError) as exc:
        svc.update(p.RoutineUpdateParams(id="yok", name="x"))
    assert exc.value.code == "not_found"
    with pytest.raises(ControlError):
        svc.create(p.RoutineCreateParams(name="x", schedule="interval", interval_s=60, action="command", command="cmd"))
    with pytest.raises(ControlError):
        svc.create(p.RoutineCreateParams(name="x", schedule="cron", cron="bozuk", action="command", command=sys.executable))
    with pytest.raises(ControlError) as exc:
        svc.create(p.RoutineCreateParams(name="x", schedule="interval", interval_s=60, action="command",
                                         command=sys.executable, cwd=str(tmp_path / "vault" / "ozel")))
    assert exc.value.code == "forbidden_cwd"
    with pytest.raises(ControlError) as exc:
        svc.create(p.RoutineCreateParams(name="x", schedule="interval", interval_s=60, action="agent", profile="yok", prompt="m"))
    assert exc.value.code == "forbidden_profile"
    svc.delete(p.RoutineIdParams(id=r.id))
    with pytest.raises(ControlError) as exc:
        svc.delete(p.RoutineIdParams(id=r.id))
    assert exc.value.code == "not_found"
    db.close()


def test_klasoru_ya_da_profili_gecersizlesen_rutin_kapatilabilir(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    folder = tmp_path / "silinecek"
    folder.mkdir()
    r = cmd_routine(svc, tmp_path, "-c", "print(1)", cwd=str(folder))
    agent = svc.create(p.RoutineCreateParams(name="a", schedule="interval", interval_s=3600, action="agent",
                                             profile="ajan-test", prompt="özet"))
    folder.rmdir()
    del svc.cfg.profiles["ajan-test"]
    for rid in (r.id, agent.id):
        off = svc.update(p.RoutineUpdateParams(id=rid, enabled=False))
        assert not off.enabled and off.next_run_at is None
    with pytest.raises(ControlError) as exc:  # açmak yine doğrulanır
        svc.update(p.RoutineUpdateParams(id=r.id, enabled=True))
    assert exc.value.code == "forbidden_cwd"
    db.close()


def test_calistir_cikti_gecmisi_ve_hata_sayaci(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    ok = cmd_routine(svc, tmp_path, "-c", "print('selam')")
    run = svc.run_now(p.RoutineIdParams(id=ok.id))
    done = wait_done(svc, run.id)
    assert done.status == "ok" and done.exit_code == 0 and "selam" in done.output_summary
    runs = svc.runs(p.RoutineRunsParams(id=ok.id)).runs
    assert len(runs) == 1 and runs[0].id == done.id and runs[0].trigger == "manual"
    fail = cmd_routine(svc, tmp_path, "-c", "import sys; sys.exit(3)", max_failures=2)
    d1 = wait_done(svc, svc.run_now(p.RoutineIdParams(id=fail.id)).id)
    assert d1.status == "error" and d1.exit_code == 3
    mid = svc.list().routines
    f1 = next(x for x in mid if x.id == fail.id)
    assert f1.failure_count == 1 and f1.enabled
    d2 = wait_done(svc, svc.run_now(p.RoutineIdParams(id=fail.id)).id)
    assert d2.status == "error"
    f2 = next(x for x in svc.list().routines if x.id == fail.id)
    assert f2.failure_count == 2 and not f2.enabled and "otomatik kapat" in (f2.last_error or "")
    # başarılı çalışma sayacı sıfırlar
    ok2 = cmd_routine(svc, tmp_path, "-c", "print('ok')")
    wait_done(svc, svc.run_now(p.RoutineIdParams(id=ok2.id)).id)
    assert next(x for x in svc.list().routines if x.id == ok2.id).failure_count == 0
    db.close()


def test_tekil_calisma_kilidi_overlap_engeli(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    slow = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(0.8); print('bitti')", timeout_s=20)
    first = svc.run_now(p.RoutineIdParams(id=slow.id))
    assert first.status == "running"
    with pytest.raises(ControlError) as exc:
        svc.run_now(p.RoutineIdParams(id=slow.id))
    assert exc.value.code == "busy"
    # zamanlanmış tur da çalışanı ikinci kez başlatmaz
    assert svc.tick(now_ms=int(time.time() * 1000) + 10_000_000) == []
    with pytest.raises(ControlError) as exc:
        svc.delete(p.RoutineIdParams(id=slow.id))
    assert exc.value.code == "busy"
    done = wait_done(svc, first.id)
    assert done.status == "ok"
    assert len(svc.runs(p.RoutineRunsParams(id=slow.id)).runs) == 1
    db.close()


def test_zaman_asimi_sureci_oldurur(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    r = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(10)", timeout_s=1)
    t0 = time.monotonic()
    done = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id, timeout=8)
    assert done.status == "timeout" and "zaman aşımı" in (done.error or "")
    assert time.monotonic() - t0 < 7
    db.close()


def test_suren_calisma_durdurulur_rutin_acik_kalir(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    r = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(30)", timeout_s=60)
    run = svc.run_now(p.RoutineIdParams(id=r.id))
    out = svc.stop_one(p.RoutineIdParams(id=r.id))
    assert (out.running, out.enabled, out.last_status, out.failure_count) == (False, True, "cancelled", 0)
    assert out.next_run_at == r.next_run_at and wait_done(svc, run.id).status == "cancelled"
    assert svc.stop_one(p.RoutineIdParams(id=r.id)).last_status == "cancelled"  # çalışmıyorken hata vermez
    with pytest.raises(ControlError):
        svc.stop_one(p.RoutineIdParams(id="r-yok"))
    db.close()


def test_kill_switch_ve_durdurma(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    r = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(5)", timeout_s=20)
    run = svc.run_now(p.RoutineIdParams(id=r.id))
    assert svc.set_kill_switch(True) is True
    done = wait_done(svc, run.id, timeout=8)
    assert done.status == "cancelled"
    assert svc.list().kill_switch is True
    with pytest.raises(ControlError) as exc:
        svc.run_now(p.RoutineIdParams(id=r.id))
    assert exc.value.code == "busy"
    r2 = cmd_routine(svc, tmp_path, "-c", "print('x')")
    assert svc.tick(now_ms=int(time.time() * 1000) + 10_000_000) == []
    svc.set_kill_switch(False)
    assert svc.list().kill_switch is False
    due = svc.tick(now_ms=int(time.time() * 1000) + 10_000_000)
    assert r2.id in due
    for rid in due:
        first_run = svc.runs(p.RoutineRunsParams(id=rid)).runs[0]
        wait_done(svc, first_run.id, timeout=8)
    db.close()


def test_zamanlayici_interval_cron_ve_once(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    now = int(time.time() * 1000)
    r_int = svc.create(p.RoutineCreateParams(
        name="aralik", schedule="interval", interval_s=60, action="command", command=sys.executable,
        args=["-c", "print('i')"]))
    started = svc.tick(now_ms=r_int.next_run_at)
    assert started == [r_int.id]
    runs = svc.runs(p.RoutineRunsParams(id=r_int.id)).runs
    done = wait_done(svc, runs[0].id)
    assert done.status == "ok" and done.trigger == "schedule"
    after = next(x for x in svc.list().routines if x.id == r_int.id)
    assert after.next_run_at >= r_int.next_run_at + 60_000
    # henüz vadesi gelmeyen aralık tekrar çalışmaz
    assert svc.tick(now_ms=r_int.next_run_at + 1000) == [] or r_int.id not in svc.tick(now_ms=r_int.next_run_at + 1000)
    r_once = svc.create(p.RoutineCreateParams(
        name="tek", schedule="once", run_at=now + 5000, action="command", command=sys.executable,
        args=["-c", "print('bir')"]))
    assert r_once.next_run_at == now + 5000
    assert r_once.id not in svc.tick(now_ms=now + 4999)
    assert svc.tick(now_ms=now + 5000) == [r_once.id]
    wait_done(svc, svc.runs(p.RoutineRunsParams(id=r_once.id)).runs[0].id)
    finished = next(x for x in svc.list().routines if x.id == r_once.id)
    assert finished.enabled is False and finished.next_run_at is None and finished.last_status == "ok"
    r_cron = svc.create(p.RoutineCreateParams(
        name="cron", schedule="cron", cron="0 9 * * *", action="command", command=sys.executable,
        args=["-c", "print('c')"]))
    assert r_cron.next_run_at is not None
    db.close()


def test_ajan_rutini_profil_ve_istem_env_ile_calisir(tmp_path):
    cfg = make_cfg(tmp_path)
    out = tmp_path / "ajan-cikti.txt"
    script_path = script(tmp_path, "ajan.py", "import os, pathlib, sys\npathlib.Path(sys.argv[1]).write_text(os.environ.get('MASA_FIRST_PROMPT', '') + os.environ.get('MASA_ROUTINE', '-'), encoding='utf-8')\n")
    spec = cfg.profiles["ajan-test"]
    spec["args"] = [str(script_path), str(out)]
    db = make_db(tmp_path)
    svc = RoutineService(cfg, db)
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="ajan-test", prompt="günlük özet çıkar"))
    done = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    assert done.status == "ok", done
    assert out.read_text(encoding="utf-8") == "günlük özet çıkar1"
    with pytest.raises(ControlError):
        svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="ajan-test", prompt="-bayrak"))
    db.close()


# --- API ---

def connect(client: TestClient):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def call(ws, cmd: str, data: dict, rid: str = "1") -> dict:
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if "event" in msg:
            continue
        assert msg["id"] == rid
        return msg


def test_api_rutinler_komutlari_ve_ayarlar_kill_switch(tmp_path):
    make_cfg(tmp_path)
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        r = call(ws, "routines.list", {}, "a")
        assert r["ok"] and r["data"] == {"routines": [], "kill_switch": False}
        c = call(ws, "routines.create", {"name": "api", "schedule": "interval", "interval_s": 30,
                                         "action": "command", "command": sys.executable, "args": ["-c", "print('api')"]}, "b")
        assert c["ok"], c
        rid = c["data"]["id"]
        assert c["data"]["next_run_at"] is not None
        u = call(ws, "routines.update", {"id": rid, "enabled": False}, "c")
        assert u["ok"] and u["data"]["enabled"] is False
        run = call(ws, "routines.run_now", {"id": rid}, "d")
        assert run["ok"] and run["data"]["status"] == "running"
        server = app.state.routines.wait_for_run(run["data"]["id"], 10)
        assert server is not None and server.status == "ok"
        runs = call(ws, "routines.runs", {"id": rid, "limit": 10}, "e")
        assert runs["ok"] and len(runs["data"]["runs"]) == 1
        assert runs["data"]["runs"][0]["status"] == "ok" and "api" in runs["data"]["runs"][0]["output_summary"]
        bad = call(ws, "routines.create", {"name": "k", "schedule": "interval", "interval_s": 10,
                                           "command": "cmd"}, "f")
        assert bad["ok"] is False and bad["error"]["code"] == "bad_request"
        call(ws, "settings.set", {"key": "routines_kill_switch", "value": True}, "g")
        assert call(ws, "routines.list", {}, "h")["data"]["kill_switch"] is True
        d = call(ws, "routines.delete", {"id": rid}, "i")
        assert d["ok"] and d["data"]["deleted"] is True
        assert call(ws, "routines.runs", {"id": rid}, "j")["error"]["code"] == "not_found"
        ws.__exit__(None, None, None)


# --- Tur 1 kırmızı düzeltmeleri ---

class _GeriSaatTz(tzinfo):
    """2026-11-01 ABD doğu: 02:00 EDT → 01:00 EST geri dönüşü (01:00-01:59 belirsiz)."""

    _GECIS_UTC = datetime(2026, 11, 1, 6, 0)
    _BIR = datetime(2026, 11, 1, 1, 0)
    _IKI = datetime(2026, 11, 1, 2, 0)

    def utcoffset(self, dt):
        if dt is None:
            return timedelta(hours=-5)
        naive = dt.replace(tzinfo=None)
        day = naive.date()
        if day < self._BIR.date():
            return timedelta(hours=-4)
        if day > self._BIR.date():
            return timedelta(hours=-5)
        if naive < self._BIR:
            return timedelta(hours=-4)
        if naive < self._IKI:
            return timedelta(hours=-4 if dt.fold == 0 else -5)
        return timedelta(hours=-5)

    def dst(self, dt):
        return timedelta(hours=1) if self.utcoffset(dt) == timedelta(hours=-4) else timedelta(0)

    def tzname(self, dt):
        return "test"

    def fromutc(self, dt):
        utc = dt.replace(tzinfo=None)
        if utc < self._GECIS_UTC:
            local, fold = utc + timedelta(hours=-4), 0
        else:
            local = utc + timedelta(hours=-5)
            fold = 1 if self._BIR <= local < self._IKI else 0
        return local.replace(tzinfo=self, fold=fold)


def test_once_elle_calistirilinca_etkin_ve_planli_kalir(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    now = int(time.time() * 1000)
    run_at = now + 60_000
    r = svc.create(p.RoutineCreateParams(
        name="tek-eller", schedule="once", run_at=run_at, action="command", command=sys.executable,
        args=["-c", "print('bir')"]))
    assert r.enabled and r.next_run_at == run_at
    done = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    assert done.status == "ok" and done.trigger == "manual"
    cur = next(x for x in svc.list().routines if x.id == r.id)
    assert cur.enabled is True and cur.next_run_at == run_at and cur.last_status == "ok"
    db.close()


def test_cron_dst_geri_donusunde_after_ms_ten_buyuk_uretilir():
    tz = _GeriSaatTz()
    # 01:15 EST (ikinci tekrar) = 06:15 UTC; eski kod 01:30 için 05:30 UTC (geçmiş) döndürüyordu
    after_ms = int(datetime(2026, 11, 1, 1, 15, tzinfo=tz, fold=1).timestamp() * 1000)
    nxt = next_cron_time("30 1 * * *", after_ms, tz=tz)
    beklenen = int(datetime(2026, 11, 1, 1, 30, tzinfo=tz, fold=1).timestamp() * 1000)
    assert nxt == beklenen and nxt > after_ms
    # İlk tekrardan sonra ilk 01:30 (EDT) gelir
    first = int(datetime(2026, 11, 1, 1, 15, tzinfo=tz, fold=0).timestamp() * 1000)
    nxt0 = next_cron_time("30 1 * * *", first, tz=tz)
    assert nxt0 == int(datetime(2026, 11, 1, 1, 30, tzinfo=tz, fold=0).timestamp() * 1000)


def test_tick_gecmis_next_at_ile_tekrar_tetiklenmez(tmp_path, monkeypatch):
    svc, db, _ = make_svc(tmp_path)
    r = svc.create(p.RoutineCreateParams(
        name="cron-tekrar", schedule="cron", cron="0 9 * * *", action="command", command=sys.executable,
        args=["-c", "print('c')"]))
    now = r.next_run_at
    assert now is not None
    import masa_daemon.routines.service as service_mod

    monkeypatch.setattr(service_mod, "next_cron_time", lambda expr, after: after)
    assert svc.tick(now_ms=now) == [r.id]
    run = svc.runs(p.RoutineRunsParams(id=r.id)).runs[0]
    assert wait_done(svc, run.id).status == "ok"
    cur = next(x for x in svc.list().routines if x.id == r.id)
    assert cur.next_run_at is None or cur.next_run_at > now
    assert svc.tick(now_ms=now) == []
    db.close()


def test_settings_set_kill_switch_calisan_sureci_hemen_durdurur(tmp_path):
    make_cfg(tmp_path)
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    svc = app.state.routines
    r = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(30)", timeout_s=60)
    run = svc.run_now(p.RoutineIdParams(id=r.id))
    assert run.status == "running"
    try:
        app.state.hub.handlers["settings.set"](p.SettingsSetParams(key="routines_kill_switch", value=True))
        assert svc.is_kill_switch() is True
        done = svc.wait_for_run(run.id, timeout=3)
        assert done is not None and done.status == "cancelled"
    finally:
        svc.stop_all("temizlik")
        svc.wait_for_run(run.id, timeout=3)
        app.state.db.close()


def test_cron_gecersiz_adim_ve_uzun_ifade_reddedilir(tmp_path):
    for bad in ("*/60 * * * *", "*/61 * * * *", "* */24 * * *", "* * */31 * *", "* * * */12 *"):
        with pytest.raises(CronError):
            parse_cron(bad)
    assert sorted(parse_cron("*/59 * * * *")[0]) == [0, 59]
    long_expr = "0 9 " + ",".join(["1"] * 80) + " * *"
    assert len(long_expr) > 128
    with pytest.raises(ControlError) as exc:
        _clean_cron(long_expr)
    assert exc.value.code == "bad_request"
    assert _clean_cron(" 0 9 * * * ") == "0 9 * * *"


def test_yarim_kalan_rutin_satirda_calisiyor_kalmaz(tmp_path):
    """Daemon çalışma sırasında kapanınca listede rutin sonsuza dek 'çalışıyor' görünüyordu."""
    from masa_daemon.db.register import MIGRATIONS_DIR
    from masa_daemon.db.store import Database
    from masa_daemon.routines import repo as _repo

    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    base = {c: None for c in _repo.ROUTINE_COLS} | {
        "name": "x", "description": "", "action": "command", "command": "cmd", "args_json": "[]", "timeout_s": 5,
        "enabled": 1, "failure_count": 0, "max_failures": 3, "created_at": 1, "updated_at": 1, "last_status": "running"}
    db.with_conn(lambda c: _repo.insert_routine(c, base | {"id": "r-1", "schedule": "once", "run_at": 5}), write=True)
    db.with_conn(lambda c: _repo.insert_routine(c, base | {"id": "r-2", "schedule": "interval", "interval_s": 60,
                                                           "next_run_at": 99}), write=True)
    db.with_conn(lambda c: _repo.recover_stale_runs(c, 50), write=True)
    rows = db.with_conn(lambda c: c.execute("SELECT id, last_status, enabled FROM routines ORDER BY id").fetchall())
    db.close()
    assert [tuple(r) for r in rows] == [("r-1", "error", 0), ("r-2", "error", 1)]


def test_biten_calisma_olay_olarak_yayilir(tmp_path):
    """Zamanı gelen rutin hata verince arayüz sayfa açılmadan haber alır; ad dışında içerik taşınmaz."""
    svc, db, _ = make_svc(tmp_path)
    olaylar: list[tuple[str, p.RoutineFinished]] = []
    svc.hub = SimpleNamespace(publish=lambda ad, veri: olaylar.append((ad, veri)))
    r = cmd_routine(svc, tmp_path, "-c", "import sys; print('gizli'); sys.exit(3)", name="yedek", max_failures=2)

    async def go():
        svc._loop_ref = asyncio.get_running_loop()
        for _ in range(2):
            now = svc._now_ms() + 4_000_000 * (len(olaylar) + 1)
            assert svc.tick(now) == [r.id]
            son = len(olaylar) + 1
            for _ in range(200):
                if len(olaylar) >= son:
                    break
                await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [(a, v.name, v.action, v.trigger, v.status, v.failures, v.disabled) for a, v in olaylar] == [
        ("routine.finished", "yedek", "command", "schedule", "error", 1, False),
        ("routine.finished", "yedek", "command", "schedule", "error", 2, True)]
    assert "gizli" not in str([v.model_dump() for _, v in olaylar])
    db.close()


def test_tek_seferlik_rutin_calisirken_verilen_yeni_saat_korunur(tmp_path):
    svc, db, _ = make_svc(tmp_path)
    now = svc._now_ms()
    r = cmd_routine(svc, tmp_path, "-c", "import time; time.sleep(1.5)", schedule="once", interval_s=None, run_at=now + 1000)
    assert svc.tick(now + 2000) == [r.id]
    yeni = now + 3_600_000
    svc.update(p.RoutineUpdateParams(id=r.id, run_at=yeni))
    wait_done(svc, svc.runs(p.RoutineRunsParams(id=r.id)).runs[0].id)
    son = svc.list().routines[0]
    assert son.enabled and son.next_run_at == yeni
    db.close()


def _gercek_profiller() -> dict:
    return tomllib.loads((ROOT / "masa.toml").read_text(encoding="utf-8"))["profiles"]


def test_ajan_rutini_istemi_almayan_kabuk_profilini_kabul_etmez():
    """`claude` ve `pwsh` profilleri istemi yok sayar: rutin hiçbir şey yapmadan "başarılı" görünürdü."""
    cfg = SimpleNamespace(profiles=_gercek_profiller())
    for ad in ("pwsh", "codex", "claude-devam", "opencode-giris"):
        with pytest.raises(ControlError) as e:
            validate_agent(ad, "özet çıkar", cfg)
        assert e.value.code == "bad_request", ad
    # Eskiden `claude` ile kaydedilmiş rutin istemli eşine geçer; Claude penceresiz (`-p`) çalışır.
    komut, args, _ = validate_agent("claude", "özet çıkar", cfg)
    assert (komut, args) == validate_agent("claude-ilk", "özet çıkar", cfg)[:2]
    assert "& $cl.Source -p --session-id $env:MASA_SESSION_ID $s $env:MASA_FIRST_PROMPT" in args[-1]
    assert "& $cl.Source -p --session-id $env:MASA_SESSION_ID --permission-mode acceptEdits $s" in validate_agent("claude-duzenle-ilk", "özet", cfg)[1][-1]
    assert "& $cl.Source -p --session-id $env:MASA_SESSION_ID --permission-mode plan $s" in validate_agent("claude-plan-ilk", "özet", cfg)[1][-1]


def test_ajan_rutini_gercek_profil_komutuyla_istemi_claude_a_iletir(tmp_path, monkeypatch):
    """Yayındaki masa.toml satırı + PowerShell + yerine geçen claude: istem tek argüman, `-p` ile."""
    cfg = make_cfg(tmp_path)
    cfg.profiles.update(_gercek_profiller())
    kutu = tmp_path / "kutu"
    kutu.mkdir()
    (kutu / "claude.ps1").write_text("$args | ForEach-Object { 'ARG:[' + $_ + ']' }", encoding="utf-8-sig")
    monkeypatch.setenv("PATH", f"{kutu}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr("masa_daemon.setup.pathenv.refresh_process_path", lambda *a, **k: None)
    db = make_db(tmp_path)
    svc = RoutineService(cfg, db)
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="claude", prompt="günlük özet & plan çıkar"))
    done = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id, 60)
    assert done.status == "ok", done
    assert [x.strip() for x in done.output_summary.splitlines() if x.strip()] == [
        "ARG:[-p]", "ARG:[--session-id]", f"ARG:[{done.session_id}]", "ARG:[--]", "ARG:[günlük özet & plan çıkar]"], done
    db.close()


def test_claude_calismasinin_oturum_kimligi_bellidir(tmp_path):
    """Kimlik önceden verilir ve çalışma kaydından türetilir; istemi `-p` ile almayan profilde ve komutta yoktur."""
    svc, db, cfg = make_svc(tmp_path)
    cfg.profiles["claude-ilk"] = {"command": sys.executable, "args": [
        "-c", "import os; print(os.environ['MASA_SESSION_ID'])  # & $cl.Source $s $env:MASA_FIRST_PROMPT"]}

    def calistir(profil: str):
        r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent", profile=profil, prompt="özet"))
        return wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    ilk, ikinci = calistir("claude-ilk"), calistir("claude-ilk")
    assert ilk.output_summary == ilk.session_id and str(uuid.UUID(ilk.session_id)) == ilk.session_id
    assert ikinci.output_summary == ikinci.session_id != ilk.session_id
    assert calistir("ajan-test").session_id is None
    k = cmd_routine(svc, tmp_path, "-c", "print('x')")
    assert wait_done(svc, svc.run_now(p.RoutineIdParams(id=k.id)).id).session_id is None
    db.close()


def test_durdurulan_claude_ana_ekranda_calisiyor_kalmaz(tmp_path):
    """Öldürülen Claude SessionEnd yollayamaz; kaydı rutin kapatır. Terminalde sürdürülen oturuma dokunulmaz."""
    svc, db, cfg = make_svc(tmp_path)
    cfg.profiles["claude-ilk"] = {"command": sys.executable, "args": [
        "-c", "import time; time.sleep(30)  # & $cl.Source $s $env:MASA_FIRST_PROMPT"]}
    reg = AgentRegistry(SimpleNamespace(publish=lambda *_: None, register_snapshot=lambda *_: None))
    st = SimpleNamespace(agents=reg)
    svc._on_session_end = lambda sid: end_session(st, sid)

    def olay(sid: str, kind: str):
        reg.apply(p.AgentEvent(ts=reg.now_fn(), provider="claude", kind=kind, source="hook", confidence="external", session_id=sid, detail={}))

    async def go():
        svc._loop_ref = asyncio.get_running_loop()
        r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent", profile="claude-ilk", prompt="özet"))
        sid = svc.run_now(p.RoutineIdParams(id=r.id)).session_id
        olay(sid, "session.start")
        olay(sid, "prompt")
        assert [a.session_id for a in reg.list()] == [sid]
        await asyncio.to_thread(svc.stop_one, p.RoutineIdParams(id=r.id))
        await asyncio.sleep(0.05)
        assert not [a for a in reg.list() if a.state not in ("ended", "interrupted")]
    asyncio.run(go())
    db.close()


def test_saat_ileri_kacip_duzelince_rutin_beklemede_kalmaz(tmp_path):
    db, cfg = make_db(tmp_path), make_cfg(tmp_path)
    now, mono = int(datetime(2026, 12, 27, 8, 0).timestamp() * 1000), [0.0]
    saat = [now + 400 * 24 * 3600 * 1000]  # saat bir yıldan fazla ileride
    svc = RoutineService(cfg, db, now_fn=lambda: saat[0], mono_fn=lambda: mono[0])
    aralik = cmd_routine(svc, tmp_path, "-c", "print(1)", interval_s=600)
    gunluk = cmd_routine(svc, tmp_path, "-c", "print(1)", schedule="cron", interval_s=None, cron="0 9 * * *")
    uzak = cmd_routine(svc, tmp_path, "-c", "print(1)", schedule="once", interval_s=None, run_at=saat[0] + 5000)
    saat[0] = now
    assert svc.tick() == []
    sonraki = {r.id: r.next_run_at for r in svc.list().routines}
    assert sonraki == {aralik.id: now + 600_000, gunluk.id: now + 3600_000, uzak.id: uzak.next_run_at}
    db.close()


def test_saat_az_geri_alininca_gunluk_rutin_ayni_gun_iki_kez_calismaz(tmp_path):
    db, cfg = make_db(tmp_path), make_cfg(tmp_path)
    dokuz, mono = int(datetime(2026, 12, 27, 9, 0).timestamp() * 1000), [0.0]
    saat = [dokuz - 1000]
    svc = RoutineService(cfg, db, now_fn=lambda: saat[0], mono_fn=lambda: mono[0])
    r = cmd_routine(svc, tmp_path, "-c", "print(1)", schedule="cron", interval_s=None, cron="0 9 * * *")
    saat[0] = dokuz + 200
    assert svc.tick() == [r.id]
    wait_done(svc, svc.runs(p.RoutineRunsParams(id=r.id)).runs[0].id)
    saat[0], mono[0] = dokuz - 2000, 100.0
    assert svc.tick() == []
    assert svc.list().routines[0].next_run_at == dokuz + 24 * 3600 * 1000
    db.close()


def test_ajan_yaniti_komut_ciktisi_gibi_kisaltilmaz(tmp_path):
    svc, db, cfg = make_svc(tmp_path)
    cfg.profiles["ajan-test"]["args"] = ["-c", "print('BAS ' + 'a' * 5000)"]
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="ajan-test", prompt="özet"))
    ajan = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    assert ajan.output_summary.startswith("BAS ") and len(ajan.output_summary) == 5004
    k = cmd_routine(svc, tmp_path, "-c", "print('BAS ' + 'a' * 5000)")
    assert len(wait_done(svc, svc.run_now(p.RoutineIdParams(id=k.id)).id).output_summary) == 1200
    db.close()


def test_yazilamayan_bitis_kaydi_yeniden_denenir(tmp_path, monkeypatch):
    """Bitiş yazılamazsa çıktı kayboluyor, "sürüyor" kalan kayıt rutini yeniden başlatmaya dek kilitliyordu."""
    svc, db, _cfg = make_svc(tmp_path)
    r = svc.create(p.RoutineCreateParams(name="rutin", schedule="interval", interval_s=60, action="command",
                                         command=sys.executable, args=["-c", "print('sonuç')"]))
    asil, bozuk = repo.finish_run, [True]

    def yaz(*a, **k):
        if bozuk[0]:
            raise sqlite3.OperationalError("database is locked")
        return asil(*a, **k)

    monkeypatch.setattr(repo, "finish_run", yaz)
    run = svc.run_now(p.RoutineIdParams(id=r.id))
    son = time.monotonic() + 10
    while not svc._unsaved and time.monotonic() < son:
        time.sleep(0.02)
    svc.tick()  # hâlâ yazılamıyor: kayıt atılmaz
    assert len(svc._unsaved) == 1
    bozuk[0] = False
    svc.tick()
    biten = wait_done(svc, run.id)
    assert (biten.status, "sonuç" in biten.output_summary, svc._unsaved) == ("ok", True, [])
    assert wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id).status == "ok"
    db.close()


def test_limiti_dolu_hesap_rutini_kapattirmaz(tmp_path):
    svc, db, cfg = make_svc(tmp_path)
    spec = cfg.profiles["ajan-test"]
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="ajan-test", prompt="özet", max_failures=2))

    def calistir(kod: str) -> p.Routine:
        spec["args"] = ["-c", kod]
        assert wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id).status == "error"
        return svc.list().routines[0]

    dolu = "print(\"You've hit your limit · resets 3pm\"); raise SystemExit(1)"
    for _ in range(3):
        son = calistir(dolu)
        assert (son.enabled, son.failure_count, son.last_status, son.last_error) == (True, 0, "error", "çıkış kodu 1")
    # başka hatalar eskisi gibi sayılır; araya giren limit sayacı sıfırlamaz
    assert calistir("raise SystemExit(2)").failure_count == 1
    assert calistir(dolu).failure_count == 1
    assert calistir("raise SystemExit(2)").enabled is False
    db.close()


def test_limit_dolu_kaldikca_bildirim_yinelenmez(tmp_path):
    svc, db, cfg = make_svc(tmp_path)
    olaylar: list[p.RoutineFinished] = []
    svc.hub = SimpleNamespace(publish=lambda _ad, veri: olaylar.append(veri))
    svc._loop_ref = SimpleNamespace(call_soon_threadsafe=lambda fn, *a: fn(*a))
    cfg.profiles["ajan-test"]["args"] = ["-c", "print('Claude usage limit reached'); raise SystemExit(1)"]
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="ajan-test", prompt="özet"))
    for n in (1, 2, 3):
        wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
        bekle = time.monotonic() + 5
        while len(olaylar) < n and time.monotonic() < bekle:
            time.sleep(0.02)
    # arayüz (routineNotice) failures > 1 iken susar
    assert [(o.status, o.failures > 1, o.disabled) for o in olaylar] == [
        ("error", False, False), ("error", True, False), ("error", True, False)]
    db.close()


def _hesap(kimlik: str, klasor: str | None = None, *, tool: str = "claude", default: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id=kimlik, tool=tool, default=default, env={"CLAUDE_CONFIG_DIR": klasor} if klasor else {})


def test_ajan_rutini_varsayilan_hesapla_calisir(tmp_path):
    """Terminaldeki gibi: kullanıcının varsayılan yaptığı hesap; önceden hep ev dizinindeki hesap kullanılıyordu."""
    cfg = make_cfg(tmp_path)
    cfg.profiles["claude-ilk"] = {"command": sys.executable, "args": ["-c", "import os; print(os.environ.get('CLAUDE_CONFIG_DIR'))"]}
    db = make_db(tmp_path)
    secilen: list[str] = []
    svc = RoutineService(cfg, db, account_for=lambda tool, _chosen: secilen.append(tool) or _hesap("iki", str(tmp_path / "iki")))
    r = svc.create(p.RoutineCreateParams(name="ajan", schedule="interval", interval_s=60, action="agent",
                                         profile="claude-ilk", prompt="özet"))
    done = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    assert (done.status, done.output_summary) == ("ok", str(tmp_path / "iki")) and secilen == ["claude"]
    db.close()


def test_rutin_hesabi_varsayilan_ve_otomatik_gecis():
    ana, iki, uc = _hesap("ana"), _hesap("iki", "/iki", default=True), _hesap("uc", "/uc")
    doluluk = {"iki": 97.0, "uc": 10.0, "ana": 100.0}
    durum = SimpleNamespace(_account_state=lambda: (
        {k: p.AccountUsage(five_hour_pct=v, stale=False) for k, v in doluluk.items()}, {"ana": True, "iki": True, "uc": True}))

    def st(auto: bool, *hesaplar):
        return SimpleNamespace(terminals=durum, config=SimpleNamespace(
            accounts=hesaplar, account_switch=config.AccountSwitchConfig(auto=auto)))
    assert routine_account(st(False, ana, iki, uc), "claude") is iki
    assert routine_account(st(True, ana, iki, uc), "claude") is uc  # varsayılan dolu: sıradaki uygun hesap
    doluluk["uc"] = 100.0
    assert routine_account(st(True, ana, iki, uc), "claude") is iki  # hepsi dolu: seçim değişmez
    assert routine_account(st(True, ana), "claude") is ana
    assert routine_account(st(True, ana), "codex") is None


def test_uzun_ajan_yaniti_kesildigini_soyler(tmp_path):
    """Sığmayan yanıtın yalnız sonu tutuluyordu ama hiçbir yerde yazmıyordu: eksik özet tam sanılırdı."""
    svc = SimpleNamespace(cfg=None)
    svc._read_output = lambda tmp, limit: RoutineService._read_output(svc, tmp, limit)

    def oku(metin: str) -> str:
        with open(tmp_path / "cikti", "w+b") as f:
            f.write(metin.encode())
            return RoutineService._read_answer(svc, f)

    assert oku("kısa yanıt") == "kısa yanıt"
    uzun = oku("ş" * 20_000 + "SON")
    assert uzun.startswith("[…]\n\n") and uzun.endswith("SON") and len(uzun) == 12_000
    assert mask_output(uzun, None, 12_000) == uzun  # kayda geçerken işaret kaybolmaz


def test_rutine_secilen_hesap_saklanir_ve_kullanilir(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.profiles["claude-ilk"] = {"command": sys.executable, "args": ["-c", "import os; print(os.environ.get('CLAUDE_CONFIG_DIR'))"]}
    object.__setattr__(cfg, "accounts", (_hesap("ana", str(tmp_path / "ana"), default=True), _hesap("iki", str(tmp_path / "iki")), _hesap("cx", tool="codex")))
    db = make_db(tmp_path)
    st = SimpleNamespace(config=cfg, terminals=None)
    svc = RoutineService(cfg, db, account_for=lambda tool, chosen: routine_account(st, tool, chosen))
    ortak = dict(name="ajan", schedule="interval", interval_s=60, action="agent", profile="claude-ilk", prompt="özet")
    for olmaz in ("yok", "cx"):  # silinmiş hesap ya da başka aracın hesabı
        with pytest.raises(ControlError, match="hesabı artık yok"):
            svc.create(p.RoutineCreateParams(**ortak, account_id=olmaz))
    r = svc.create(p.RoutineCreateParams(**ortak, account_id="iki"))
    assert r.account_id == "iki" and [x.account_id for x in svc.list().routines] == ["iki"]
    assert wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id).output_summary == str(tmp_path / "iki")
    assert svc.update(p.RoutineUpdateParams(id=r.id, name="yeni ad")).account_id == "iki"  # verilmeyen alan korunur
    object.__setattr__(cfg, "accounts", cfg.accounts[:1])
    biten = wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id)
    assert biten.status == "error" and "hesabı artık yok" in biten.error
    assert svc.update(p.RoutineUpdateParams(id=r.id, enabled=False)).enabled is False  # kapatmak hesaba takılmaz
    assert svc.update(p.RoutineUpdateParams(id=r.id, account_id=None)).account_id is None
    assert wait_done(svc, svc.run_now(p.RoutineIdParams(id=r.id)).id).output_summary == str(tmp_path / "ana")
    svc.delete(p.RoutineIdParams(id=r.id))
    assert db.settings()["routine_accounts"] == {}
    db.close()
