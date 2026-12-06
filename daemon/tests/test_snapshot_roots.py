"""Snapshot kök yollar ve profil özeti testi (P12 / Şef kararı)."""

import json

from starlette.testclient import TestClient

from masa_daemon import config
from masa_daemon.app import create_app


def test_snapshot_includes_roots_and_safe_profiles(tmp_path):
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, "tok")
    client = TestClient(app, base_url="http://127.0.0.1:8770")
    with client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}}))
        assert ws.receive_json()["ok"] is True
        ws.send_text(json.dumps({"v": 1, "id": "s", "cmd": "snapshot", "data": {}}))
        snap = ws.receive_json()["data"]

    assert snap["vault_root"] == str(cfg.vault_root)
    assert snap["code_root"] == str(cfg.code_root)
    assert isinstance(snap["profiles"], list)
    for prof in snap["profiles"]:
        assert set(prof.keys()) == {"name", "label"}
        assert "command" not in prof
        assert "args" not in prof
        assert "env" not in prof


def test_profil_ozeti_komut_arguman_ve_ortam_sizdirmaz():
    """P12 denetim: gerçek profil verisiyle yalnız ad + etiket döner; sır içeren alanlar sızmaz."""
    from masa_daemon.wiring import profile_summaries

    raw = {
        "claude-devam": {"command": "claude", "args": ["--resume", "--token=SIR"], "env": {"API_KEY": "SIR"}},
        "ozel": {"label": "Özel", "command": "x.exe", "env": {"PASSWORD": "SIR"}},
    }
    out = [s.model_dump() for s in profile_summaries(raw)]
    assert out == [
        {"name": "claude-devam", "label": "Claude (devam)", "available": True, "first_prompt": False},
        {"name": "ozel", "label": "Özel", "available": True, "first_prompt": False},  # P24: yalnız PATH durumu eklendi
    ]
    assert "SIR" not in json.dumps(out)
