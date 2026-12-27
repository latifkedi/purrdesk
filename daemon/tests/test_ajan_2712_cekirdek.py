"""27.12 taraması: paralel/sırasız hook olayları ve kontrol soketinde geçersiz istek."""

import json

from fastapi.testclient import TestClient

from masa_daemon import config
from masa_daemon.agents import AgentRegistry, claude
from masa_daemon.agents.registry import START_CONFIRM_MS
from masa_daemon.app import create_app
from masa_daemon.ws_control import ControlHub

TOKEN = "gizli-2712-token"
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


# --- kontrol soketi: doğrulamadan geçmeyen istek ---

def test_gecersiz_istegin_yaniti_kendi_kimligiyle_doner(tmp_path):
    client = TestClient(create_app(config.load_config(tmp_path, 8770), TOKEN), base_url=f"http://{HOST}")
    with client.websocket_connect("/ws/control", headers={"host": HOST}) as ws:
        ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
        assert ws.receive_json()["ok"] is True
        ws.send_text(json.dumps({"v": 1, "id": "7", "cmd": "inbox.append", "data": {"text": "gizli" * 500}}))
        got = ws.receive_json()
        assert (got["id"], got["ok"], got["error"]["code"]) == ("7", False, "bad_request")
        assert "2000" in got["error"]["message"] and "gizli" not in got["error"]["message"]
        ws.send_text(json.dumps({"v": 1, "id": "8", "cmd": "boyle.komut.yok", "data": {}}))
        assert ws.receive_json()["id"] == "8"
        for bad in ("{bozuk", "[]", json.dumps({"v": 1, "id": 9, "cmd": "snapshot", "data": {}})):
            ws.send_text(bad)  # kimlik okunamıyorsa eskisi gibi "0"; bağlantı açık kalır
            got = ws.receive_json()
            assert (got["id"], got["error"]["message"]) == ("0", "geçersiz istek")
