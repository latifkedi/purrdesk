"""P20: arayüzden hesap ekleme (account.add) — dizin, masa.local.toml, canlı yeniden yükleme, giriş terminali."""

import tomllib
from pathlib import Path

from starlette.testclient import TestClient

from conftest import write_term_toml
from masa_daemon import config
from masa_daemon.app import create_app


def _call(ws, rid: str, cmd: str, data: dict) -> dict:
    ws.send_json({"v": 1, "id": rid, "cmd": cmd, "data": data})
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def _client(root: Path):
    cfg = config.load_config(root, 8770)
    app = create_app(cfg, "tok")
    return cfg, TestClient(app, base_url="http://127.0.0.1:8770")


def _hello(ws) -> None:
    ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}})
    assert ws.receive_json()["ok"]


def test_ilk_hesap_ana_ve_hesap2_ekler(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (home / ".claude" / ".credentials.json").write_text("gizli", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(home))
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    cfg, client = _client(root)
    with client, client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        _hello(ws)
        res = _call(ws, "2", "account.add", {"tool": "claude", "label": "İş"})
        assert res["ok"], res
        data = res["data"]
        assert data["account_id"] == "hesap2"
        assert data["login_profile"] in ("claude", "pwsh")
        assert [(a["id"], a["uses_home_config"]) for a in data["accounts"]] == [("claude-ana", True), ("hesap2", False)]
        # canlı yüklendi: snapshot ve terminal.open yeni hesabı görür
        snap = _call(ws, "3", "snapshot", {})["data"]
        assert [a["id"] for a in snap["accounts"]] == ["claude-ana", "hesap2"]
        opened = _call(ws, "4", "terminal.open", {"profile": "pwsh", "account_id": "hesap2"})
        assert opened["ok"], opened
        _call(ws, "5", "terminal.close", {"id": opened["data"]["id"], "force": True})
        # ikinci ekleme hesap3 olur, Ana tekrar eklenmez
        res3 = _call(ws, "6", "account.add", {"tool": "claude"})
        assert res3["data"]["account_id"] == "hesap3"
        bad = _call(ws, "7", "account.add", {"tool": "claude", "label": "a\nb"})
        assert not bad["ok"]
    raw = tomllib.loads((root / "masa.local.toml").read_text(encoding="utf-8"))
    assert [a["id"] for a in raw["accounts"]] == ["claude-ana", "hesap2", "hesap3"]
    assert raw["accounts"][1]["label"] == "İş"
    assert (home / ".claude-hesap2").is_dir()
    assert not (home / ".claude-hesap2" / ".credentials.json").exists()
    # yeniden açılışta da aynı hesaplar yüklenir
    assert [a.id for a in config.load_config(root).accounts] == ["claude-ana", "hesap2", "hesap3"]


def test_mevcut_local_toml_korunur(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    (root / "masa.local.toml").write_text('[daemon]\nport = 8770\n', encoding="utf-8")
    cfg, client = _client(root)
    with client, client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        _hello(ws)
        res = _call(ws, "2", "account.add", {"tool": "codex"})
        assert res["ok"], res
        assert res["data"]["account_id"] == "codex2"
    raw = tomllib.loads((root / "masa.local.toml").read_text(encoding="utf-8"))
    assert raw["daemon"]["port"] == 8770
    assert [a["id"] for a in raw["accounts"]] == ["codex-ana", "codex2"]


def test_sef_klasoru_yonetim_yoksa_vault(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    cfg = config.load_config(root, 8770)
    assert cfg.chef_cwd == cfg.vault_root  # code/yonetim yok
    (root / "code" / "yonetim").mkdir()
    cfg = config.load_config(root, 8770)
    assert cfg.chef_cwd == (root / "code" / "yonetim").resolve()
    (root / "ozel").mkdir()
    (root / "masa.local.toml").write_text('[paths]\nchef_dir = "ozel"\n', encoding="utf-8")
    assert config.load_config(root, 8770).chef_cwd == (root / "ozel").resolve()
