"""Rutin deposu: SQLite erişimi (migration 0017). Tüm işlemler `Database.with_conn` kilidi altında çağrılır."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .. import protocol as p

ROUTINE_COLS = (
    "id", "name", "description", "schedule", "interval_s", "cron", "run_at", "action", "command", "args_json",
    "profile", "prompt", "cwd", "timeout_s", "enabled", "failure_count", "max_failures", "next_run_at",
    "last_run_at", "last_status", "last_error", "created_at", "updated_at",
)
RUN_COLS = (
    "id", "routine_id", "trigger_kind", "status", "started_at", "finished_at", "exit_code", "duration_ms",
    "output_summary", "error",
)
_FIELDS = (frozenset(ROUTINE_COLS) - {"id", "created_at", "args_json"}) | {"args"}
KEEP_RUNS = 200


def _routine_from_row(row: tuple, *, running: bool = False) -> p.Routine:
    rec = dict(zip(ROUTINE_COLS, row, strict=True))
    try:
        args = json.loads(rec.pop("args_json") or "[]")
    except (TypeError, ValueError):
        args = []
    if not isinstance(args, list):
        args = []
    rec["args"] = [str(x) for x in args][:64]
    rec["enabled"] = bool(rec.get("enabled"))
    rec["running"] = bool(running)
    return p.Routine.model_validate(rec)


SESSION_RUN = "run-s"  # oturum kimliği verilerek başlatılan ajan çalışmasının kimlik öneki
_SESSION_NS = uuid.UUID("6f0b9a52-6f0e-4c1d-9a53-0d6d2c1f7b11")


def run_session_id(run_id: str) -> str | None:
    """Claude oturum kimliği çalışma kimliğinden türer (ayrı sütun yok); öneksiz eski çalışmalarda None."""
    return str(uuid.uuid5(_SESSION_NS, run_id)) if run_id.startswith(SESSION_RUN) else None


def _run_from_row(row: tuple) -> p.RoutineRun:
    rec = dict(zip(RUN_COLS, row, strict=True))
    rec["trigger"] = rec.pop("trigger_kind")
    rec["session_id"] = run_session_id(rec["id"])
    return p.RoutineRun.model_validate(rec)


def list_routines(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(f"SELECT {', '.join(ROUTINE_COLS)} FROM routines ORDER BY created_at DESC, id DESC").fetchall()
    return [dict(zip(ROUTINE_COLS, r, strict=True)) for r in rows]


def get_routine_row(conn: sqlite3.Connection, routine_id: str) -> dict[str, Any] | None:
    row = conn.execute(f"SELECT {', '.join(ROUTINE_COLS)} FROM routines WHERE id = ?", (routine_id,)).fetchone()
    return dict(zip(ROUTINE_COLS, row, strict=True)) if row else None


def get_routine(conn: sqlite3.Connection, routine_id: str, *, running: bool = False) -> p.Routine | None:
    row = conn.execute(f"SELECT {', '.join(ROUTINE_COLS)} FROM routines WHERE id = ?", (routine_id,)).fetchone()
    return _routine_from_row(row, running=running) if row else None


def insert_routine(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    values = [rec[c] for c in ROUTINE_COLS]
    conn.execute(f"INSERT INTO routines ({', '.join(ROUTINE_COLS)}) VALUES ({', '.join('?' for _ in ROUTINE_COLS)})", values)


def update_routine_fields(conn: sqlite3.Connection, routine_id: str, patch: dict[str, Any]) -> None:
    if not patch:
        return
    sets: list[str] = []
    values: list[Any] = []
    for key, value in patch.items():
        if key not in _FIELDS:
            raise ValueError(f"bilinmeyen rutin alanı: {key}")
        col = key
        if key == "args":
            col, value = "args_json", json.dumps(list(value or []), ensure_ascii=False, separators=(",", ":"))
        elif key == "enabled":
            value = int(bool(value))
        sets.append(f"{col} = ?")
        values.append(value)
    values.append(routine_id)
    conn.execute(f"UPDATE routines SET {', '.join(sets)} WHERE id = ?", values)


def delete_routine(conn: sqlite3.Connection, routine_id: str) -> bool:
    cur = conn.execute("DELETE FROM routines WHERE id = ?", (routine_id,))
    return bool(cur.rowcount and cur.rowcount > 0)


def due_routines(conn: sqlite3.Connection, now_ms: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {', '.join(ROUTINE_COLS)} FROM routines "
        "WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ? ORDER BY next_run_at ASC, id ASC",
        (now_ms,),
    ).fetchall()
    return [dict(zip(ROUTINE_COLS, r, strict=True)) for r in rows]


def waiting_routines(conn: sqlite3.Connection, now_ms: int) -> list[dict[str, Any]]:
    """Sırasını bekleyen yinelenen rutinler (tek seferlik rutinin anını kullanıcı verir)."""
    rows = conn.execute(
        f"SELECT {', '.join(ROUTINE_COLS)} FROM routines "
        "WHERE enabled = 1 AND next_run_at > ? AND schedule IN ('interval', 'cron')", (now_ms,),
    ).fetchall()
    return [dict(zip(ROUTINE_COLS, r, strict=True)) for r in rows]


def row_to_routine(rec: dict[str, Any], *, running: bool = False) -> p.Routine:
    r = dict(rec)
    raw_args = r.pop("args_json", None)
    try:
        args = json.loads(raw_args or "[]")
    except (TypeError, ValueError):
        args = []
    r["args"] = [str(x) for x in args] if isinstance(args, list) else []
    r.pop("running", None)
    r["enabled"] = bool(r.get("enabled"))
    r["running"] = bool(running)
    return p.Routine.model_validate(r)


def insert_run(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    values = [rec[c] for c in RUN_COLS]
    conn.execute(f"INSERT INTO routine_runs ({', '.join(RUN_COLS)}) VALUES ({', '.join('?' for _ in RUN_COLS)})", values)


def get_run(conn: sqlite3.Connection, run_id: str) -> p.RoutineRun | None:
    row = conn.execute(f"SELECT {', '.join(RUN_COLS)} FROM routine_runs WHERE id = ?", (run_id,)).fetchone()
    return _run_from_row(row) if row else None


def finish_run(conn: sqlite3.Connection, run_id: str, *, status: str, finished_at: int, exit_code: int | None,
               duration_ms: int, output_summary: str, error: str | None) -> None:
    conn.execute(
        "UPDATE routine_runs SET status = ?, finished_at = ?, exit_code = ?, duration_ms = ?, output_summary = ?, error = ? "
        "WHERE id = ? AND status = 'running'",
        (status, finished_at, exit_code, max(0, int(duration_ms)), output_summary, error, run_id),
    )


def list_runs(conn: sqlite3.Connection, routine_id: str, limit: int = 50) -> list[p.RoutineRun]:
    rows = conn.execute(
        f"SELECT {', '.join(RUN_COLS)} FROM routine_runs WHERE routine_id = ? "
        "ORDER BY started_at DESC, rowid DESC LIMIT ?",
        (routine_id, max(1, min(200, int(limit)))),
    ).fetchall()
    return [_run_from_row(r) for r in rows]


def prune_runs(conn: sqlite3.Connection, routine_id: str, keep: int = KEEP_RUNS) -> None:
    conn.execute(
        "DELETE FROM routine_runs WHERE routine_id = ? AND id NOT IN ("
        "SELECT id FROM routine_runs WHERE routine_id = ? ORDER BY started_at DESC, rowid DESC LIMIT ?)",
        (routine_id, routine_id, keep),
    )


def recover_stale_runs(conn: sqlite3.Connection, now_ms: int) -> int:
    """Daemon çökmüşse 'running' kalmış kayıtları kapatır (tek aktif çalışma kilidini açar)."""
    cur = conn.execute(
        "UPDATE routine_runs SET status = 'error', finished_at = ?, error = ? WHERE status = 'running'",
        (now_ms, "daemon yeniden başladı; yarım kalan çalışma kesildi"),
    )
    # Rutin satırındaki son durum da kapanır (yoksa listede sonsuza dek "çalışıyor" görünür); başlatılıp yarım kalan
    # tek seferlik rutin bitmiş sayılır: etkin kalırsa adı değiştirilince hemen yeniden çalışırdı.
    conn.execute(
        "UPDATE routines SET last_status = 'error', last_error = ?, updated_at = ?,"
        " enabled = CASE WHEN schedule = 'once' AND next_run_at IS NULL THEN 0 ELSE enabled END"
        " WHERE last_status = 'running'",
        ("daemon yeniden başladı; yarım kalan çalışma kesildi", now_ms),
    )
    return int(cur.rowcount or 0)
