"""P11 — Ajan olayları, durum makinesi, kayıt defteri, /hook/claude ucu ve masa_hook.py testleri."""

import asyncio
import http.server
import importlib.util
import io
import json
import logging
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.agents import AgentRegistry, claude, state
from masa_daemon.app import create_app
from masa_daemon.ws_control import ControlHub

TOKEN = "gizli-p11-token-998877"
HOST = "127.0.0.1:8770"
ROOT = Path(__file__).resolve().parents[2]


def _load_masa_hook():
    spec = importlib.util.spec_from_file_location("masa_hook", ROOT / "tools" / "masa_hook.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@dataclass
class _FakeTerm:
    id: str
    launch_id: str
    project_id: str | None = "masa"


@pytest.fixture
def app(tmp_path: Path):
    return create_app(config.load_config(tmp_path, 8770), TOKEN)


@pytest.fixture
def client(app):
    return TestClient(app, base_url=f"http://{HOST}")


def _post_hook(client: TestClient, payload: object, *, token: str | None = TOKEN,
               headers: dict[str, str] | None = None):
    hdrs = {"host": HOST}
    if token is not None:
        hdrs["x-masa-token"] = token
    if headers:
        hdrs.update(headers)
    body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    return client.post("/hook/claude", content=body, headers=hdrs)


# --- 1. claude.py: eşleme tablosu ve üst veri süzgeci ---


def test_claude_tum_olay_ve_bildirim_eslemeleri():
    cases = [
        ({"session_id": "s1", "hook_event_name": "SessionStart", "source": "startup"}, "session.start"),
        ({"session_id": "s1", "hook_event_name": "UserPromptSubmit", "prompt": "gizli soru"}, "prompt"),
        ({"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "tu_1"}, "tool.start"),
        ({"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_use_id": "tu_1"}, "tool.end"),
        ({"session_id": "s1", "hook_event_name": "PostToolUseFailure", "tool_name": "Bash"}, "tool.error"),
        ({"session_id": "s1", "hook_event_name": "PermissionRequest", "tool_name": "Edit"}, "permission.request"),
        ({"session_id": "s1", "hook_event_name": "Notification", "notification_type": "permission_prompt"}, "permission.request"),
        ({"session_id": "s1", "hook_event_name": "Notification", "notification_type": "idle_prompt"}, "waiting.user"),
        ({"session_id": "s1", "hook_event_name": "Notification", "notification_type": "agent_needs_input"}, "waiting.user"),
        ({"session_id": "s1", "hook_event_name": "Notification", "notification_type": "elicitation_dialog"}, "waiting.user"),
        ({"session_id": "s1", "hook_event_name": "Stop"}, "turn.end"),
        ({"session_id": "s1", "hook_event_name": "StopFailure", "error_type": "rate_limit"}, "turn.error"),
        ({"session_id": "s1", "hook_event_name": "SubagentStart", "agent_id": "a1", "agent_type": "Explore"}, "subagent.start"),
        ({"session_id": "s1", "hook_event_name": "SubagentStop", "agent_id": "a1"}, "subagent.end"),
        ({"session_id": "s1", "hook_event_name": "PreCompact", "trigger": "auto"}, "compact"),
        ({"session_id": "s1", "hook_event_name": "PostCompact", "trigger": "manual"}, "compact"),
        ({"session_id": "s1", "hook_event_name": "SessionEnd", "reason": "exit"}, "session.end"),
    ]
    for raw, expected_kind in cases:
        ev = claude.to_event(raw, 1000)
        assert ev is not None and ev.kind == expected_kind and ev.session_id == "s1"


def test_claude_gizli_icerik_ve_yol_asla_saklanmaz():
    raw = {
        "session_id": "s1",
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_use_id": "toolu_01ABC",
        "tool_input": {"file_path": "C:\\Users\\kullanici\\Documents\\ornek-vault\\ozel\\gizli.md"},
        "prompt": "çok gizli kullanıcı metni",
        "transcript_path": "C:\\Users\\kullanici\\.claude\\projects\\s1.jsonl",
        "cwd": "C:\\Users\\kullanici\\Documents\\code\\masa",
        "reason": "C:\\gizli\\yol veya boşluklu metin geçmemeli",
    }
    ev = claude.to_event(raw, 1234)
    assert ev is not None
    assert ev.detail == {"tool_name": "Read", "tool_use_id": "toolu_01ABC"}
    dumped = json.dumps(ev.model_dump())
    assert "gizli" not in dumped and "ozel" not in dumped and "transcript" not in dumped


def test_claude_bilinmeyen_olay_ve_bozuk_yuk():
    assert claude.to_event({"session_id": "s1", "hook_event_name": "BilinmeyenOlay"}, 1) is None
    assert claude.to_event({"session_id": "s1", "hook_event_name": "Notification", "notification_type": "auth_success"}, 1) is None
    for bad in ([], "metin", {}, {"session_id": ""}, {"session_id": "../bad", "hook_event_name": "Stop"},
                {"session_id": "s1"}):
        with pytest.raises(claude.HookPayloadError):
            claude.to_event(bad, 1)


def test_claude_stop_failure_hata_sebebi_adaylari():
    ev1 = claude.to_event({"session_id": "s1", "hook_event_name": "StopFailure", "error": {"type": "overloaded_error"}}, 1)
    ev2 = claude.to_event({"session_id": "s1", "hook_event_name": "StopFailure", "reason": "rate_limit"}, 1)
    assert ev1 and ev1.detail["reason"] == "overloaded_error"
    assert ev2 and ev2.detail["reason"] == "rate_limit"


def _make_hub() -> ControlHub:
    return ControlHub(TOKEN, {HOST}, "0.1.0")


# --- 2. state.py: durum geçişleri ve yanlış pozitif koruması ---


def test_state_duz_izinli_hatali_alt_ajanli_ve_sikistirma_turlari():
    # Düz tur
    s, att = state.step("unknown", "session.start", {"source": "startup"})
    assert (s, att) == ("starting", False)
    s, att = state.step(s, "prompt")
    assert (s, att) == ("running", False)
    s, att = state.step(s, "tool.start", {"tool_name": "Bash"})
    assert (s, att) == ("tool", False)
    s, att = state.step(s, "tool.end", {"tool_name": "Bash"})
    assert (s, att) == ("running", False)
    s, att = state.step(s, "turn.end")
    assert (s, att) == ("your_turn", True)

    # İzinli tur: tool -> permission -> tool.end -> running
    s, att = state.step("tool", "permission.request", {"via": "permission_request"})
    assert (s, att) == ("permission", True)
    s, att = state.step(s, "tool.end")
    assert (s, att) == ("running", False)

    # Hatalı tur: StopFailure sonrası gelen Stop hatayı ezmemeli
    s, att = state.step("running", "turn.error", {"reason": "rate_limit"})
    assert (s, att) == ("error", True)
    s2, att2 = state.step(s, "turn.end")
    assert (s2, att2) == ("error", None)

    # Alt ajanlı tur: alt ajanın tool.start/end/turn.end olayları ana durumu değiştirmez
    s, att = state.step("running", "tool.start", {"agent_id": "sub1", "tool_name": "Read"})
    assert (s, att) == ("running", None)
    s, att = state.step("running", "turn.end", {"agent_id": "sub1"})
    assert (s, att) == ("running", None)
    # Alt ajanın izin isteği ise kullanıcı onayı gerektirdiğinden permission'a geçer
    s, att = state.step("running", "permission.request", {"agent_id": "sub1", "via": "permission_request"})
    assert (s, att) == ("permission", True)

    # Sıkıştırma: turun ortasında compact kaynaklı SessionStart durumu sıfırlamaz
    assert state.step("running", "compact") == ("running", None)
    assert state.step("running", "session.start", {"source": "compact"}) == ("running", None)


def test_state_yanlis_pozitif_izin_ve_sira_sende_vermez():
    # Notification(permission_prompt) yalnız `tool` (veya zaten `permission`) durumunda geçerlidir
    for cur in ("starting", "running", "your_turn", "error", "unknown", "ended", "interrupted"):
        new_s, att = state.step(cur, "permission.request", {"via": "notification"})
        assert new_s == cur and att is None

    # starting veya alt ajan için waiting.user (idle_prompt) yanlış "your_turn" üretmez
    assert state.step("starting", "waiting.user") == ("starting", None)
    assert state.step("running", "waiting.user", {"agent_id": "sub1"}) == ("running", None)

    # Sıra dışı olay: Stop (your_turn) sonrası geç gelen PreToolUse/PostToolUse durumu bozmaz
    assert state.step("your_turn", "tool.start", {"tool_name": "Bash"}) == ("your_turn", None)
    assert state.step("your_turn", "tool.end", {"tool_name": "Bash"}) == ("your_turn", None)
    assert state.step("error", "tool.start", {"tool_name": "Bash"}) == ("error", None)

    # Kapanmış / kesilmiş oturum geç gelen olayla dirilmez
    for final in ("ended", "interrupted"):
        for kind in ("prompt", "tool.start", "permission.request", "turn.end", "waiting.user"):
            assert state.step(final, kind) == (final, None)  # type: ignore[arg-type]
        assert state.step(final, "session.start")[0] == "starting"


def _send(reg: AgentRegistry, payload: dict, *, ts: int, terminal_id: str | None = None,
          launch_id: str | None = None) -> p.Agent | None:
    ev = claude.to_event(payload, ts)
    if ev is None:
        return None
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    return reg.apply(ev, terminal_id=terminal_id, launch_id=launch_id, cwd=cwd)


def _get(reg: AgentRegistry, sid: str) -> p.Agent | None:
    return next((a for a in reg.list() if a.session_id == sid), None)


def test_o5_yirmi_turluk_akis_sifir_yanlis_pozitif():
    hub = _make_hub()
    reg = AgentRegistry(hub)
    _send(reg, {"session_id": "s20", "hook_event_name": "SessionStart", "source": "startup"}, ts=10)
    false_positives = 0
    ts = 20
    for turn in range(20):
        _send(reg, {"session_id": "s20", "hook_event_name": "UserPromptSubmit"}, ts=ts)
        ts += 5
        # Çalışırken geç gelen eski permission_prompt bildirimi yanlış "permission" vermemeli
        _send(reg, {"session_id": "s20", "hook_event_name": "Notification",
                    "notification_type": "permission_prompt"}, ts=ts)
        if _get(reg, "s20").state == "permission":
            false_positives += 1
        ts += 5
        # Alt ajan başlar, araç çalıştırır ve biter: yanlış "your_turn" vermemeli
        _send(reg, {"session_id": "s20", "hook_event_name": "SubagentStart", "agent_id": f"a{turn}"}, ts=ts)
        _send(reg, {"session_id": "s20", "hook_event_name": "PreToolUse",
                    "tool_name": "Grep", "agent_id": f"a{turn}"}, ts=ts + 1)
        _send(reg, {"session_id": "s20", "hook_event_name": "Stop", "agent_id": f"a{turn}"}, ts=ts + 2)
        _send(reg, {"session_id": "s20", "hook_event_name": "SubagentStop", "agent_id": f"a{turn}"}, ts=ts + 3)
        if _get(reg, "s20").state in ("your_turn", "permission"):
            false_positives += 1
        ts += 10
        # Ana ajan aracı çalıştırır
        _send(reg, {"session_id": "s20", "hook_event_name": "PreToolUse",
                    "tool_name": "Edit", "tool_use_id": f"tu_{turn}"}, ts=ts)
        _send(reg, {"session_id": "s20", "hook_event_name": "PostToolUse",
                    "tool_name": "Edit", "tool_use_id": f"tu_{turn}"}, ts=ts + 2)
        if turn % 5 == 0:
            _send(reg, {"session_id": "s20", "hook_event_name": "PreCompact", "trigger": "auto"}, ts=ts + 3)
            _send(reg, {"session_id": "s20", "hook_event_name": "SessionStart", "source": "compact"}, ts=ts + 4)
            if _get(reg, "s20").state != "running":
                false_positives += 1
        # Tur biter -> şimdi gerçek your_turn olmalı
        _send(reg, {"session_id": "s20", "hook_event_name": "Stop"}, ts=ts + 5)
        assert _get(reg, "s20").state == "your_turn"
        # Stop'tan sonra sırası karışık gelen PreToolUse durumu bozmamalı
        _send(reg, {"session_id": "s20", "hook_event_name": "PreToolUse",
                    "tool_name": "Read", "tool_use_id": f"late_{turn}"}, ts=ts + 6)
        if _get(reg, "s20").state != "your_turn":
            false_positives += 1
        ts += 10
    assert false_positives == 0


# --- 3. registry.py: tekilleştirme, karışık sıra, dış oturum, kapanış ve süreç doğrulaması ---


def test_registry_ayni_olay_iki_kez_tekillestirilir():
    hub = _make_hub()
    events: list[tuple[str, object]] = []
    hub.publish = lambda name, data: events.append((name, data))  # type: ignore[method-assign]
    reg = AgentRegistry(hub)

    _send(reg, {"session_id": "s1", "hook_event_name": "SessionStart"}, ts=100)
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=110)
    # Aynı tool_use_id iki kez
    r1 = _send(reg, {"session_id": "s1", "hook_event_name": "PreToolUse",
                     "tool_name": "Bash", "tool_use_id": "tu_dup"}, ts=120)
    r2 = _send(reg, {"session_id": "s1", "hook_event_name": "PreToolUse",
                     "tool_name": "Bash", "tool_use_id": "tu_dup"}, ts=121)
    assert r1 is not None and r2 is None

    # PermissionRequest + Notification(permission_prompt) peş peşe -> ikincisi yok sayılır
    p1 = _send(reg, {"session_id": "s1", "hook_event_name": "PermissionRequest", "tool_name": "Bash"}, ts=130)
    p2 = _send(reg, {"session_id": "s1", "hook_event_name": "Notification",
                     "notification_type": "permission_prompt"}, ts=131)
    assert p1 is not None and p1.state == "permission" and p2 is None

    # Aynı SubagentStart ve SubagentStop iki kez
    sa1 = _send(reg, {"session_id": "s1", "hook_event_name": "SubagentStart", "agent_id": "sub_1"}, ts=140)
    sa2 = _send(reg, {"session_id": "s1", "hook_event_name": "SubagentStart", "agent_id": "sub_1"}, ts=141)
    assert sa1 is not None and sa1.subagents == 1 and sa2 is None
    se1 = _send(reg, {"session_id": "s1", "hook_event_name": "SubagentStop", "agent_id": "sub_1"}, ts=150)
    se2 = _send(reg, {"session_id": "s1", "hook_event_name": "SubagentStop", "agent_id": "sub_1"}, ts=151)
    assert se1 is not None and se1.subagents == 0 and se2 is None

    # Aynı Stop iki kez
    st1 = _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=160)
    st2 = _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=161)
    assert st1 is not None and st1.state == "your_turn" and st2 is None


def test_registry_olay_sirasi_karisik_stop_once_pretooluse_sonra():
    hub = _make_hub()
    reg = AgentRegistry(hub)
    _send(reg, {"session_id": "s1", "hook_event_name": "SessionStart"}, ts=100)
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=110)
    _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=120)
    assert _get(reg, "s1").state == "your_turn" and _get(reg, "s1").attention is True

    # Stop'tan sonra gecikmeli gelen PreToolUse ve PostToolUse durumu değiştirmemeli
    assert _send(reg, {"session_id": "s1", "hook_event_name": "PreToolUse",
                       "tool_name": "Bash", "tool_use_id": "t_late"}, ts=125) is None
    assert _send(reg, {"session_id": "s1", "hook_event_name": "PostToolUse",
                       "tool_name": "Bash", "tool_use_id": "t_late"}, ts=126) is None
    assert _get(reg, "s1").state == "your_turn" and _get(reg, "s1").attention is True


def test_registry_bilinmeyen_dis_oturum_ve_oturum_kapaninca_temizlenir(tmp_path: Path):
    hub = _make_hub()
    reg = AgentRegistry(hub)
    masa_dir = tmp_path / "masa"
    masa_dir.mkdir()
    reg.project_roots = lambda: {"masa": masa_dir}

    # Masa dışından açılmış (terminal_id yok) bilinmeyen oturum -> confidence="external", cwd ile proje eşleşir
    ag = _send(reg, {
        "session_id": "ext_1",
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(masa_dir / "alt"),
    }, ts=200)
    assert ag is not None
    assert ag.confidence == "external" and ag.terminal_id is None and ag.project_id == "masa"
    assert ag.state == "running"

    # Stop ile dikkat listesine girer
    _send(reg, {"session_id": "ext_1", "hook_event_name": "Stop"}, ts=210)
    assert len(reg.attention()) == 1

    # SessionEnd gelince kayıt temizlenir ve dikkat listesinden düşer; geç gelen olay diriltmez
    ended = _send(reg, {"session_id": "ext_1", "hook_event_name": "SessionEnd"}, ts=220)
    assert ended is not None and ended.state == "ended"
    assert _get(reg, "ext_1") is None and reg.list() == [] and reg.attention() == []
    assert _send(reg, {"session_id": "ext_1", "hook_event_name": "Stop"}, ts=230) is None
    assert _get(reg, "ext_1") is None


def test_registry_terminal_olunce_interrupted_ve_dikkat_siralamasi():
    hub = _make_hub()
    reg = AgentRegistry(hub)
    terms = {
        "t1": _FakeTerm(id="t1", launch_id="l1", project_id="p1"),
        "t2": _FakeTerm(id="t2", launch_id="l2", project_id="p1"),
        "t3": _FakeTerm(id="t3", launch_id="l3", project_id="p2"),
    }
    reg.get_terminal = terms.get
    sessions_recorded: list[tuple[str, str]] = []
    reg.on_session = lambda lid, sid: sessions_recorded.append((lid, sid))

    # s1: your_turn (ts=100), s2: error (ts=200), s3: permission (ts=300)
    _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, terminal_id="t1", launch_id="l1", ts=100)
    _send(reg, {"session_id": "s2", "hook_event_name": "StopFailure", "reason": "rate_limit"},
          terminal_id="t2", launch_id="l2", ts=200)
    _send(reg, {"session_id": "s3", "hook_event_name": "PermissionRequest", "tool_name": "Bash"},
          terminal_id="t3", launch_id="l3", ts=300)

    assert ("l1", "s1") in sessions_recorded
    assert _get(reg, "s1").confidence == "certain"
    # Sıralama: izin > hata > sıra sende
    att = reg.attention()
    assert [x.session_id for x in att] == ["s3", "s2", "s1"]

    # Terminal t3 kapanınca (SessionEnd gelmeden) s3 interrupted olur ve dikkatten düşer
    reg.terminal_exited("t3", ts=350)
    assert _get(reg, "s3").state == "interrupted" and _get(reg, "s3").attention is False
    assert [x.session_id for x in reg.attention()] == ["s2", "s1"]

    # clear_attention ile s2 temizlenir
    assert reg.clear_attention(session_id="s2") is True
    assert [x.session_id for x in reg.attention()] == ["s1"]


def test_registry_daemon_yeniden_baslatma_ve_claude_agents_uzlastirma(caplog):
    hub = _make_hub()
    reg = AgentRegistry(hub)
    terms = {"t1": _FakeTerm(id="t1", launch_id="l1", project_id="masa")}
    reg.get_terminal = terms.get
    import os
    my_pid = os.getpid()
    reg.terminal_pids = lambda: {"t1": my_pid}

    # Daemon yeniden başladığında oturum unknown olarak açılır
    reg.register_unknown("s_unk", project_id="masa", ts=500)
    assert _get(reg, "s_unk").state == "unknown" and _get(reg, "s_unk").terminal_id is None

    # claude agents --json çıktısıyla unknown durum tamamlanır ve pid ağacından terminal bulunur
    reg.reconcile_processes([{"sessionId": "s_unk", "pid": my_pid, "status": "waiting", "waitingFor": "permission"}], ts=510)
    ag = _get(reg, "s_unk")
    assert ag.state == "permission" and ag.attention is True and ag.terminal_id == "t1" and ag.confidence == "certain"

    # Hook durumu "running" iken süreç "idle" dönerse hook kazanır ve çelişki loglanır
    _send(reg, {"session_id": "s_unk", "hook_event_name": "UserPromptSubmit"}, ts=520)
    assert _get(reg, "s_unk").state == "running"
    with caplog.at_level(logging.INFO, logger="masa.agents"):
        reg.reconcile_processes([{"sessionId": "s_unk", "pid": my_pid, "status": "idle"}], ts=530)
    assert _get(reg, "s_unk").state == "running"
    assert any("çelişkisi" in r.message for r in caplog.records)


@pytest.mark.parametrize("olay", ["UserPromptSubmit", "PreToolUse", "PermissionRequest"])
def test_esc_ile_kesilen_tur_calisiyorda_takilmaz(olay):
    """Esc hook göndermez: süreç kesintisiz boşta görünürse 'çalışıyor/izin bekliyor' iner, bildirim çıkmaz."""
    reg = AgentRegistry(_make_hub())
    bos = [{"sessionId": "s1", "status": "idle"}]
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=1000)
    if olay != "UserPromptSubmit":
        _send(reg, {"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "Bash"}, ts=1100)
    if olay == "PermissionRequest":
        _send(reg, {"session_id": "s1", "hook_event_name": "PermissionRequest", "tool_name": "Bash"}, ts=1200)
    once = _get(reg, "s1").state
    reg.reconcile_processes(bos, ts=2000)
    reg.reconcile_processes([{"sessionId": "s1", "status": "busy"}], ts=9000)  # araya giren "busy" sayacı sıfırlar
    reg.reconcile_processes(bos, ts=11_000)
    assert _get(reg, "s1").state == once
    reg.reconcile_processes(bos, ts=20_000)
    ag = _get(reg, "s1")
    assert ag.state == "your_turn" and ag.attention is False and reg.attention() == []
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=21_000)
    assert _get(reg, "s1").state == "running"


def test_hooksuz_oturumun_durumu_sureci_izler():
    """Hook kurulu değilse tek kaynak süreçtir: ilk turdan sonra durum "sıra sende"de, onaylanan izin de listede kalıyordu."""
    reg = AgentRegistry(_make_hub())

    def tur(ts: int, status: str, **ek) -> tuple[str, bool, int]:
        reg.reconcile_processes([{"sessionId": "s1", "status": status, **ek}], ts=ts)
        ag = _get(reg, "s1")
        return ag.state, ag.attention, len(reg.attention())

    assert tur(1000, "busy") == ("running", False, 0)
    assert tur(6000, "waiting", waitingFor="permission prompt") == ("permission", True, 1)
    assert tur(11_000, "busy") == ("running", False, 0)  # izin verildi, ajan sürüyor
    tur(16_000, "idle")
    assert tur(25_000, "idle") == ("your_turn", False, 0)
    assert tur(30_000, "busy") == ("running", False, 0)  # ikinci tur
    assert tur(35_000, "waiting") == ("your_turn", True, 1)
    # hook gelmeye başlayınca yine hook kazanır
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=36_000)
    _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=37_000)
    assert tur(40_000, "busy") == ("your_turn", True, 1)


def test_tur_ortasindaki_soru_yanitlaninca_calisiyor_olur_ve_bitince_haber_verir():
    """MCP aracı kullanıcıya soru sorar (elicitation): yanıttan sonra durum "sıra sende"de kalıyor, Stop yok sayılıyordu."""
    def baslat() -> AgentRegistry:
        reg = AgentRegistry(_make_hub())
        _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, ts=1000)
        _send(reg, {"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "mcp__x__y", "tool_use_id": "t1"}, ts=1100)
        _send(reg, {"session_id": "s1", "hook_event_name": "Notification", "notification_type": "elicitation_dialog"}, ts=1200)
        ag = _get(reg, "s1")
        assert (ag.state, ag.attention, ag.turns_done) == ("your_turn", True, 0)
        reg.clear_attention(session_id="s1")  # kullanıcı terminale bakıp yanıtladı
        return reg

    reg = baslat()
    # yan yana süren başka aracın bitişi soruyu yanıtlamış saydırmaz
    assert _send(reg, {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "Read", "tool_use_id": "t0"}, ts=8000) is None
    _send(reg, {"session_id": "s1", "hook_event_name": "PostToolUse", "tool_name": "mcp__x__y", "tool_use_id": "t1"}, ts=9000)
    assert _get(reg, "s1").state == "running"
    _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=60_000)
    ag = _get(reg, "s1")
    assert (ag.state, ag.attention, ag.turns_done) == ("your_turn", True, 1)

    # araç bitişi hiç görülmese de turun bitişi sayılır; ikinci Stop yine yok sayılır
    reg = baslat()
    _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=60_000)
    ag = _get(reg, "s1")
    assert (ag.state, ag.attention, ag.turns_done) == ("your_turn", True, 1)
    assert _send(reg, {"session_id": "s1", "hook_event_name": "Stop"}, ts=60_010) is None


def test_istem_bekleyen_yeni_oturum_basliyorda_kalmaz():
    reg = AgentRegistry(_make_hub())
    durumlar: list[str] = []
    reg.on_state = lambda _tid, st, _kind: durumlar.append(st)
    reg.get_terminal = {"t1": _FakeTerm(id="t1", launch_id="l1", project_id="masa")}.get
    reg.terminal_pids = lambda: {"t1": __import__("os").getpid()}
    _send(reg, {"session_id": "s1", "hook_event_name": "SessionStart", "source": "resume"}, ts=1000)
    bos = [{"sessionId": "s1", "status": "idle", "pid": __import__("os").getpid()}]
    reg.reconcile_processes(bos, ts=2000)
    assert _get(reg, "s1").state == "starting"
    reg.reconcile_processes(bos, ts=11_000)
    ag = _get(reg, "s1")
    assert (ag.state, ag.attention, durumlar[-1]) == ("your_turn", False, "your_turn")


# --- 4. hook_api.py: 401, 400, 413, token sızmaması, gecikme ve tam entegrasyon ---


def test_hook_api_tokensiz_ve_yanlis_token_401_ve_token_gunluge_yazilmaz(client: TestClient, caplog):
    bad_tok = "yanlis-gizli-token-xyz987"
    with caplog.at_level(logging.DEBUG):
        r1 = _post_hook(client, {"session_id": "s1", "hook_event_name": "Stop"}, token=None)
        r2 = _post_hook(client, {"session_id": "s1", "hook_event_name": "Stop"}, token=bad_tok)
        r3 = _post_hook(client, {"session_id": "s1", "hook_event_name": "Stop", "prompt": "gizli-prompt-metni"}, token=TOKEN)
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 200 and r3.json() == {}
    log_text = " ".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in log_text
    assert bad_tok not in log_text
    assert "gizli-prompt-metni" not in log_text


def test_hook_api_bozuk_json_400_ve_cok_buyuk_govde_413(client: TestClient):
    assert _post_hook(client, b"{bozuk json").status_code == 400
    assert _post_hook(client, b"\xff\xfe").status_code == 400
    assert _post_hook(client, ["liste"]).status_code == 400
    assert _post_hook(client, {"session_id": "s1"}).status_code == 400

    big_payload = b'{"session_id":"s1","hook_event_name":"Stop","pad":"' + (b"a" * (65 * 1024)) + b'"}'
    assert _post_hook(client, big_payload).status_code == 413


def test_rutin_oturumu_kullaniciyi_beklemez_terminalde_surdurulunce_bekler(app, client: TestClient):
    """Rutinin bitişini rutin haber verir; ayrıca "sıra sende" bildirimi gelirse aynı iş iki kez duyurulurdu."""
    reg = app.state.agents
    reg.get_terminal = lambda tid: _FakeTerm(id="term_1", launch_id="launch_1", project_id="masa") if tid == "term_1" else None

    def yolla(sid: str, ad: str, **hdr: str):
        assert _post_hook(client, {"session_id": sid, "hook_event_name": ad, "source": "startup"}, headers=hdr).status_code == 200
        return next((a for a in reg.list() if a.session_id == sid), None)
    rutin, elle = {"x-masa-routine": "1"}, {}
    for sid, hdr, bekler in (("s_rutin", rutin, False), ("s_elle", elle, True)):
        yolla(sid, "SessionStart", **hdr)
        yolla(sid, "UserPromptSubmit", **hdr)
        a = yolla(sid, "Stop", **hdr)
        assert (a.state, a.attention) == ("your_turn", bekler)
        assert (sid in [x.session_id for x in reg.attention()]) is bekler
    yolla("s_rutin", "SessionEnd", **rutin)
    term = {"x-masa-terminal-id": "term_1", "x-masa-launch-id": "launch_1"}
    yolla("s_rutin", "SessionStart", **term)
    yolla("s_rutin", "UserPromptSubmit", **term)
    assert yolla("s_rutin", "Stop", **term).attention is True


def test_hook_api_uc_uca_ws_olay_veritabani_ve_gecikme(app, client: TestClient):
    # Terminal çalışması oluştur
    app.state.db.open_run("launch_1", "claude", "C:\\code\\masa", project_id="masa", started_at=100)
    app.state.agents.get_terminal = lambda tid: _FakeTerm(id="term_1", launch_id="launch_1", project_id="masa") if tid == "term_1" else None

    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True

    hdrs = {"x-masa-terminal-id": "term_1", "x-masa-launch-id": "launch_1", "x-masa-project-id": "masa"}
    resp = _post_hook(client, {"session_id": "sess_e2e", "hook_event_name": "SessionStart", "source": "startup"}, headers=hdrs)
    assert resp.status_code == 200 and resp.json() == {}

    # Isınma sonrası olay başına ortalama gecikme < 15 ms (yük altında 30 ms'ye kadar hoşgörü). Yük altındaki tek anlık yavaşlama (GC, paralel test)
    # testi düşürmesin diye 5 turun en hızlısı alınır: gerçek bir yavaşlama (her turda) yine yakalanır.
    rounds = []
    for r_i in range(5):
        t0 = time.perf_counter()
        for i in range(10):
            ev_name = "PreToolUse" if i % 2 == 0 else "PostToolUse"
            r = _post_hook(client, {"session_id": "sess_e2e", "hook_event_name": ev_name,
                                    "tool_name": "Bash", "tool_use_id": f"tu_{r_i}_{i // 2}"}, headers=hdrs)
            assert r.status_code == 200
        rounds.append((time.perf_counter() - t0) * 1000 / 10)
    assert min(rounds) < 30.0, rounds  # 15 ms boşta; paralel test yükünde 18-22 ms görüldü

    ev_msg = ws.receive_json()
    assert ev_msg["event"] == "agent.updated"
    assert ev_msg["data"]["session_id"] == "sess_e2e"
    assert ev_msg["data"]["confidence"] == "certain"
    assert ev_msg["data"]["terminal_id"] == "term_1"

    # terminal_runs.last_session_id güncellenmiş olmalı
    run_rows = app.state.db._exec("SELECT last_session_id FROM terminal_runs WHERE launch_id = ?", ("launch_1",))
    assert run_rows and run_rows[0][0] == "sess_e2e"

    # activity_events kaydı oluşmuş olmalı
    acts = app.state.db.list_activity("masa", None, 200)
    assert any(a.session_id == "sess_e2e" and a.kind == "session.start" for a in acts)
    ws.__exit__(None, None, None)


# --- 5. tools/masa_hook.py: daemon kapalıyken akışı durdurmama ve kurulum/kaldırma ---


def test_masa_hook_daemon_kapaliyken_akisi_durdurmaz(tmp_path: Path, capsys):
    masa_hook = _load_masa_hook()
    # Kapalı bir port bul
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    djson = tmp_path / "daemon.json"
    djson.write_text(json.dumps({"port": closed_port, "token": TOKEN}), encoding="utf-8")
    payload = json.dumps({"session_id": "s1", "hook_event_name": "PreToolUse", "tool_name": "Bash"})

    t0 = time.perf_counter()
    rc = masa_hook.main([], stdin=io.StringIO(payload), daemon_json=djson, timeout=0.05)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == "{}"
    assert elapsed_ms < 500.0


def test_masa_hook_acik_sunucuya_token_ve_ortam_basliklarini_iletir(tmp_path: Path, capsys, daemon_lock):
    masa_hook = _load_masa_hook()
    received: dict[str, object] = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            ln = int(self.headers.get("Content-Length", "0"))
            received["path"] = self.path
            received["headers"] = {k.lower(): v for k, v in self.headers.items()}
            received["body"] = json.loads(self.rfile.read(ln).decode("utf-8"))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_port
    th = threading.Thread(target=srv.handle_request, daemon=True)
    th.start()

    djson = tmp_path / "daemon.json"
    djson.write_text(json.dumps({"port": port, "token": TOKEN}), encoding="utf-8")
    daemon_lock(djson)  # canlı daemon: kilit tutuluyor
    masa_hook.send_hook(
        io.StringIO(json.dumps({"session_id": "s_live", "hook_event_name": "Stop"})),
        daemon_json=djson,
        env={"MASA_TERMINAL_ID": "t9", "MASA_LAUNCH_ID": "l9", "MASA_PROJECT_ID": "masa", "MASA_ROUTINE": "1"},
    )
    th.join(timeout=2)
    srv.server_close()

    assert capsys.readouterr().out == "{}"
    hdrs = received["headers"]
    assert hdrs["x-masa-token"] == TOKEN
    assert hdrs["x-masa-terminal-id"] == "t9"
    assert hdrs["x-masa-launch-id"] == "l9" and hdrs["x-masa-routine"] == "1"
    assert hdrs["x-masa-project-id"] == "masa"
    assert received["body"] == {"session_id": "s_live", "hook_event_name": "Stop"}


def test_masa_hook_kurulum_ve_kaldirma_mevcut_kayitlari_korur(tmp_path: Path):
    masa_hook = _load_masa_hook()
    settings = tmp_path / "settings.json"
    existing = {
        "env": {"FOO": "1"},
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": "node omc-hook.mjs"}]}],
        },
    }
    settings.write_text(json.dumps(existing), encoding="utf-8")

    bak = masa_hook.install_hooks(settings)
    assert bak is not None and bak.exists()
    installed = json.loads(settings.read_text(encoding="utf-8"))
    assert installed["env"] == {"FOO": "1"}
    assert len(installed["hooks"]["SessionStart"]) == 2
    for ev in masa_hook.HOOK_EVENTS:
        assert ev in installed["hooks"]

    # İkinci kurulum çift kayıt oluşturmaz
    masa_hook.install_hooks(settings)
    installed2 = json.loads(settings.read_text(encoding="utf-8"))
    assert len(installed2["hooks"]["SessionStart"]) == 2

    # Kaldırma yalnız Masa kayıtlarını siler, omc-hook.mjs kalır
    assert masa_hook.uninstall_hooks(settings) is True
    after = json.loads(settings.read_text(encoding="utf-8"))
    assert after == existing
    assert masa_hook.uninstall_hooks(settings) is False


def test_oteki_terminale_gecen_oturumu_eski_terminalin_kapanisi_bitirmez():
    reg = AgentRegistry(_make_hub())
    terms = {"t1": _FakeTerm(id="t1", launch_id="l1", project_id="p1"), "t2": _FakeTerm(id="t2", launch_id="l2", project_id="p1")}
    reg.get_terminal = terms.get
    eski, yeni = {"terminal_id": "t1", "launch_id": "l1"}, {"terminal_id": "t2", "launch_id": "l2"}
    _send(reg, {"session_id": "s1", "hook_event_name": "StopFailure", "reason": "rate_limit"}, **eski, ts=100)
    _send(reg, {"session_id": "s1", "hook_event_name": "SessionStart", "source": "resume"}, **yeni, ts=200)
    assert _send(reg, {"session_id": "s1", "hook_event_name": "SessionEnd", "reason": "exit"}, **eski, ts=300) is None
    assert _get(reg, "s1").terminal_id == "t2" and _get(reg, "s1").state == "starting"
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, **yeni, ts=400)
    assert _get(reg, "s1").state == "running"
    assert _send(reg, {"session_id": "s1", "hook_event_name": "SessionEnd", "reason": "exit"}, **yeni, ts=500).state == "ended"
    # Yeni terminal yoksa kapanış olduğu gibi işlenir
    _send(reg, {"session_id": "s2", "hook_event_name": "SessionStart", "source": "startup"}, **yeni, ts=600)
    del terms["t2"]
    assert _send(reg, {"session_id": "s2", "hook_event_name": "SessionEnd", "reason": "exit"}, **eski, ts=700).state == "ended"


def test_oteki_terminale_gecen_oturum_eski_surecin_durumunu_almaz(monkeypatch):
    from masa_daemon.agents import registry as r

    reg = AgentRegistry(_make_hub())
    terms = {"t1": _FakeTerm(id="t1", launch_id="l1", project_id="p1"), "t2": _FakeTerm(id="t2", launch_id="l2", project_id="p1")}
    reg.get_terminal, reg.terminal_pids = terms.get, lambda: {"t1": 10, "t2": 20}
    monkeypatch.setattr(r, "_pid_in_tree", lambda pid, root: (pid, root) in ((11, 10), (21, 20)))
    monkeypatch.setattr(r.psutil, "pid_exists", lambda pid: False)
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, terminal_id="t1", launch_id="l1", ts=100)
    eski = [{"sessionId": "s1", "pid": 11, "status": "idle"}]
    reg.reconcile_processes(eski, ts=150)
    _send(reg, {"session_id": "s1", "hook_event_name": "SessionStart", "source": "resume"}, terminal_id="t2", launch_id="l2", ts=200)
    _send(reg, {"session_id": "s1", "hook_event_name": "UserPromptSubmit"}, terminal_id="t2", launch_id="l2", ts=300)
    reg.reconcile_processes(eski, ts=400)
    reg.reconcile_processes(eski, ts=400 + 10 * r.IDLE_CONFIRM_MS)  # eski süreç boşta: yeni terminaldeki tur sürüyor
    assert _get(reg, "s1").state == "running"
    reg.reconcile_processes([], ts=500 + 10 * r.IDLE_CONFIRM_MS)  # eski süreç kapandı
    assert _get(reg, "s1").state == "running"
    reg.reconcile_processes([{"sessionId": "s1", "pid": 21, "status": "busy"}], ts=600 + 10 * r.IDLE_CONFIRM_MS)
    reg.reconcile_processes([], ts=700 + 10 * r.IDLE_CONFIRM_MS)  # kendi süreci ölünce kesilmiş sayılır
    assert _get(reg, "s1").state == "interrupted"
