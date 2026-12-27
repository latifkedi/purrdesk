"""27.12 taraması: paralel/sırasız hook olayları ve kontrol soketinde geçersiz istek."""

from masa_daemon.agents import AgentRegistry, claude
from masa_daemon.agents.registry import START_CONFIRM_MS
from masa_daemon.ws_control import ControlHub

HOST = "127.0.0.1:8770"


def _reg() -> AgentRegistry:
    return AgentRegistry(ControlHub("t", frozenset({HOST}), "0"))


def _send(reg: AgentRegistry, ts: int, name: str, **kw) -> str:
    ev = claude.to_event({"session_id": "s1", "hook_event_name": name, **kw}, ts)
    assert ev is not None
    reg.apply(ev)
    return next(a for a in reg.list() if a.session_id == "s1").state


# --- izin: paralel ve geç gelen araç olayları ---

def test_paralel_aracin_bitisi_bekleyen_izni_dusurmez():
    reg = _reg()
    _send(reg, 1, "SessionStart", source="startup")
    _send(reg, 2, "UserPromptSubmit")
    _send(reg, 3, "PreToolUse", tool_name="Grep", tool_use_id="t1")
    _send(reg, 4, "PreToolUse", tool_name="WebFetch", tool_use_id="t2")
    assert _send(reg, 5, "PermissionRequest", tool_name="WebFetch") == "permission"
    assert _send(reg, 5000, "PostToolUse", tool_name="Grep", tool_use_id="t1") == "permission"
    assert [x.state for x in reg.attention()] == ["permission"]
    # izin isteyen aracın kendisi bitince çözülür
    assert _send(reg, 9000, "PostToolUse", tool_name="WebFetch", tool_use_id="t2") == "running"
    assert reg.attention() == []


def test_izinden_sonra_gelen_ayni_anin_pretooluse_olayi_izni_dusurmez():
    reg = _reg()
    _send(reg, 1, "SessionStart", source="startup")
    _send(reg, 2, "UserPromptSubmit")
    assert _send(reg, 100, "PermissionRequest", tool_name="Bash") == "permission"
    assert _send(reg, 140, "PreToolUse", tool_name="Bash", tool_use_id="t1") == "permission"
    assert [x.state for x in reg.attention()] == ["permission"]
    # izin reddedilip ajan başka araca geçince eskisi gibi çözülür
    assert _send(reg, 9000, "PreToolUse", tool_name="Read", tool_use_id="t2") == "tool"
    assert reg.attention() == []


# --- ilk mesajla açılan oturum: istem SessionStart'tan önce gelir ---

def test_gec_gelen_session_start_suren_turu_basa_almaz():
    reg = _reg()
    now = [0]
    reg.now_fn = lambda: now[0]
    assert _send(reg, 1000, "UserPromptSubmit") == "running"
    assert _send(reg, 1060, "SessionStart", source="startup") == "running"
    now[0] = 1060 + START_CONFIRM_MS + 100
    reg._settle_starts()  # eskiden burada "sıra sende" oluyor, ardından gelen Stop haber vermiyordu
    assert reg.list()[0].state == "running"
    assert _send(reg, 9000, "Stop") == "your_turn"
    assert [x.state for x in reg.attention()] == ["your_turn"]
    assert reg.list()[0].turns_done == 1
    # aynı oturum sonradan yeniden başlatılırsa (devam) durum yine başa döner
    assert _send(reg, 60_000, "SessionStart", source="resume") == "starting"
