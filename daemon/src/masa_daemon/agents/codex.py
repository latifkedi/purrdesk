"""Codex oturum okuyucu iskeleti (P28): `~/.codex/sessions/**/*.jsonl` → (sağlayıcı, oturum, durum, cwd).

Codex bu makinede kurulu değil (17.11.2026); biçim Codex CLI'nin rollout dosyalarına göre yazıldı ve fixture ile
sınanır: ilk satır `{"type": "session_meta", "payload": {"id", "cwd"}}`, olaylar `{"type": "event_msg",
"payload": {"type": ...}}`. Klasör yoksa sessizce boş döner. İçerik okunmaz: yalnız tür alanları.
"""

import json
import os
import re
from pathlib import Path

from .. import protocol as p

ACTIVE_WINDOW_S = 30 * 60
STALE_S = 10 * 60
TAIL_BYTES = 64 * 1024
_SESSION = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
EVENT_STATES: dict[str, p.AgentState] = {
    "task_started": "running",
    "user_message": "running",
    "agent_reasoning": "running",
    "exec_command_begin": "tool",
    "exec_command_end": "running",
    "patch_apply_begin": "tool",
    "patch_apply_end": "running",
    "exec_approval_request": "permission",
    "apply_patch_approval_request": "permission",
    "task_complete": "your_turn",
    "turn_aborted": "your_turn",
    "error": "error",
    "stream_error": "error",
}


def default_root() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path(os.path.expanduser("~")) / ".codex") / "sessions"


def read_session(path: Path) -> tuple[str, p.AgentState, str | None] | None:
    """(oturum, durum, cwd) ya da kanıt yoksa None."""
    try:
        with path.open("rb") as fh:
            head = fh.readline(TAIL_BYTES)
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TAIL_BYTES))
            tail = fh.read().splitlines()
    except OSError:
        return None
    sid, cwd = None, None
    try:
        meta = json.loads(head)
        if isinstance(meta, dict) and meta.get("type") == "session_meta" and isinstance(meta.get("payload"), dict):
            sid, cwd = meta["payload"].get("id"), meta["payload"].get("cwd")
    except ValueError:
        pass
    if not isinstance(sid, str) or not _SESSION.match(sid):
        return None
    state: p.AgentState | None = None
    for line in tail:
        try:
            item = json.loads(line)
        except ValueError:
            continue  # yarım satır (kuyruk sınırı ya da yazılmakta)
        if isinstance(item, dict) and item.get("type") == "event_msg" and isinstance(item.get("payload"), dict):
            state = EVENT_STATES.get(item["payload"].get("type"), state)
    if state is None:
        return None
    return sid, state, cwd if isinstance(cwd, str) else None


def scan(now: float, root: Path | None = None) -> list[tuple[str, str, p.AgentState, str | None]]:
    base = root or default_root()
    if not base.is_dir():
        return []
    out: list[tuple[str, str, p.AgentState, str | None]] = []
    for f in base.rglob("*.jsonl"):
        try:
            mtime = f.stat().st_mtime
        except OSError:
            continue
        if now - mtime > ACTIVE_WINDOW_S or (got := read_session(f)) is None:
            continue
        sid, state, cwd = got
        if state in ("running", "tool") and now - mtime > STALE_S:
            state = "ended"
        out.append(("codex", sid, state, cwd))
    return out
