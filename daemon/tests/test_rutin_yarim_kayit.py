"""Rutinler: açılışta veritabanı kilitliyken yarım kalan çalışma rutini kilitlemez."""

import asyncio
import sqlite3

from masa_daemon import protocol as p
from test_routines import cmd_routine, make_svc, wait_done


def test_acilista_kilitli_veritabani_yarim_rutini_takili_birakmaz(tmp_path):
    svc, db, _cfg = make_svc(tmp_path)
    try:
        r = cmd_routine(svc, tmp_path, "-c", "print(1)")
        db.with_conn(lambda c: (  # önceki daemon rutin çalışırken kapanmış
            c.execute("INSERT INTO routine_runs (id, routine_id, trigger_kind, status, started_at, output_summary)"
                      " VALUES ('run-eski', ?, 'schedule', 'running', 1, '')", (r.id,)),
            c.execute("UPDATE routines SET last_status = 'running', next_run_at = 1 WHERE id = ?", (r.id,))), write=True)

        async def ac():
            baska = sqlite3.connect(tmp_path / "masa.db", isolation_level=None)
            baska.execute("BEGIN IMMEDIATE")  # geçmiş taraması açılışta yazıyor
            svc.tick, tick = (lambda: []), svc.tick  # tur, kilit kalkınca elle atılır
            try:
                await svc.start()
            finally:
                baska.execute("COMMIT")
                baska.close()
                await svc.stop()
                svc.tick = tick

        asyncio.run(ac())
        assert svc.tick() == [r.id]
        yeni, eski = svc.runs(p.RoutineRunsParams(id=r.id)).runs
        assert (eski.id, eski.status) == ("run-eski", "error")
        assert wait_done(svc, yeni.id).status == "ok"
    finally:
        svc.stop_all()
        db.close()
