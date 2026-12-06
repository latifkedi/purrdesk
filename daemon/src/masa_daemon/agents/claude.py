"""Claude hook yükü → AgentEvent. Tek eşleme tablosu (P11 şartnamesi, plan §4.6).

Yalnız üst veri alınır: prompt metni, araç girdisi/çıktısı, mesaj metni ve dosya yolları atılır (§4.8).
Bilinmeyen olay ya da bilinmeyen bildirim türü yok sayılır (K7: kanıt yoksa durum uydurulmaz).
"""

import re

from .. import protocol as p

EVENTS: dict[str, p.AgentEventKind] = {
    "SessionStart": "session.start",
    "UserPromptSubmit": "prompt",
    "PreToolUse": "tool.start",
    "PostToolUse": "tool.end",
    "PostToolUseFailure": "tool.error",
    "PermissionRequest": "permission.request",
    "Stop": "turn.end",
    "StopFailure": "turn.error",
    "SubagentStart": "subagent.start",
    "SubagentStop": "subagent.end",
    "PreCompact": "compact",
    "PostCompact": "compact",
    "SessionEnd": "session.end",
}
# Notification yükünde tür alanı `notification_type`; listede olmayan tür (auth_success vb.) durum değiştirmez.
NOTIFICATIONS: dict[str, p.AgentEventKind] = {
    "permission_prompt": "permission.request",
    "idle_prompt": "waiting.user",
    "agent_needs_input": "waiting.user",
    "elicitation_dialog": "waiting.user",
}
# Yükten alınan kısa üst veri alanları (değerleri de _SAFE kalıbına uymalı)
_META = ("tool_name", "tool_use_id", "agent_id", "agent_type", "source", "reason", "trigger")
_SAFE = re.compile(r"^[A-Za-z0-9_.:\-]{1,96}$")  # yol ve metin geçmez (\ / boşluk yok)
_SESSION = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")


class HookPayloadError(ValueError):
    """Yük bir Claude hook yükü değil (oturum ya da olay adı eksik/bozuk)."""


def _safe(value: object) -> str | None:
    return value if isinstance(value, str) and _SAFE.match(value) else None


def _error_reason(payload: dict) -> str | None:
    # StopFailure alanının adı belgede yok (P11 "ölçülecek"); bilinen adaylar sırayla denenir
    for key in ("error_type", "reason", "error"):
        value = payload.get(key)
        if isinstance(value, dict):
            value = value.get("type")
        if (found := _safe(value)) is not None:
            return found
    return None


def to_event(payload: object, ts: int) -> p.AgentEvent | None:
    """Hook yükünü olaya çevirir; desteklenmeyen olayda None, bozuk yükte HookPayloadError."""
    if not isinstance(payload, dict):
        raise HookPayloadError("yük JSON nesnesi olmalı")
    session_id = payload.get("session_id")
    name = payload.get("hook_event_name")
    if not isinstance(session_id, str) or not _SESSION.match(session_id):
        raise HookPayloadError("session_id yok ya da bozuk")
    if not isinstance(name, str) or not name:
        raise HookPayloadError("hook_event_name yok")
    detail: dict[str, str | int | bool | None] = {}
    if name == "Notification":
        kind = NOTIFICATIONS.get(payload.get("notification_type"))  # type: ignore[arg-type]
        if kind is None:
            return None
        detail["via"] = "notification"
    else:
        kind = EVENTS.get(name)
        if kind is None:
            return None
        if name == "PermissionRequest":
            detail["via"] = "permission_request"
    for key in _META:
        if (value := _safe(payload.get(key))) is not None:
            detail[key] = value
    if kind == "turn.error":
        detail["reason"] = _error_reason(payload)
    return p.AgentEvent(ts=ts, provider="claude", kind=kind, source="hook", confidence="external",
                        session_id=session_id, detail=detail)
