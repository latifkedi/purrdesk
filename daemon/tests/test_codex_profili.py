"""P24: Codex başlatma ve giriş profilleri; `requires` komutu PATH'te yoksa profil `available = false`."""

import tomllib
from pathlib import Path

from starlette.testclient import TestClient

from conftest import write_term_toml
from masa_daemon import config, wiring
from masa_daemon.app import create_app
from masa_daemon.terminal import profiles

REPO = Path(__file__).resolve().parents[2]


def test_masa_toml_codex_profilleri():
    raw = tomllib.loads((REPO / "masa.toml").read_text(encoding="utf-8"))["profiles"]
    assert raw["codex"]["requires"] == "codex" and raw["codex-giris"]["requires"] == "codex"
    assert profiles.profile_tool("codex", raw["codex"]) == "codex"
    assert profiles.profile_tool("codex-giris", raw["codex-giris"]) == "codex"
    assert profiles.build_argv(raw["codex-giris"])[-1].endswith("; codex login")
    assert profiles.build_argv(raw["codex"])[-1].endswith("; codex")


def test_available_path_denetimi(monkeypatch):
    seen: list[str] = []

    def fake_which(cmd: str):
        seen.append(cmd)
        return "C:/bin/codex.cmd" if cmd == "codex" else None

    monkeypatch.setattr(wiring.shutil, "which", fake_which)
    out = {s.name: s for s in wiring.profile_summaries({
        "pwsh": {"command": "pwsh"},
        "codex": {"command": "pwsh", "requires": "codex"},
        "yok": {"command": "pwsh", "requires": " olmayan-arac "},
        "bos": {"command": "pwsh", "requires": ""},
        "bozuk": {"command": "pwsh", "requires": 5},
    })}
    assert out["pwsh"].available and out["codex"].available and out["bos"].available and out["bozuk"].available
    assert not out["yok"].available
    assert seen == ["codex", "olmayan-arac"]
    assert out["codex"].label == "Codex"
    dumped = out["codex"].model_dump()
    assert set(dumped) == {"name", "label", "available", "first_prompt"}  # komut ve ortam sızmaz


def _call(ws, rid: str, cmd: str, data: dict) -> dict:
    ws.send_json({"v": 1, "id": rid, "cmd": cmd, "data": data})
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def _codex_add(root: Path) -> str:
    cfg = config.load_config(root, 8770)
    client = TestClient(create_app(cfg, "tok"), base_url="http://127.0.0.1:8770")
    headers = {"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}
    with client, client.websocket_connect("/ws/control", headers=headers) as ws:
        ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}})
        assert ws.receive_json()["ok"]
        res = _call(ws, "2", "account.add", {"tool": "codex", "label": "Okul"})
        assert res["ok"], res
        return res["data"]["login_profile"]


def test_codex_girisi_codex_login_profili(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    root = tmp_path / "kök Çiğdem"
    root.mkdir()
    write_term_toml(root)
    with (root / "masa.toml").open("a", encoding="utf-8") as f:
        f.write('[profiles.codex-giris]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoExit", "-Command", "codex login"]\n')
    assert _codex_add(root) == "codex-giris"


def test_codex_giris_profili_yoksa_pwsh(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    assert _codex_add(root) == "pwsh"
