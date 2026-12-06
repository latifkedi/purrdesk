"""P17 çoklu AI hesabı testleri: env genişletme/birleştirme, account_id ile spawn, limit algılama, tools/hesap.py."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from conftest import Live, ready, write_term_toml
from masa_daemon import config
from masa_daemon.app import create_app
from masa_daemon.terminal import profiles

ROOT = Path(__file__).resolve().parents[2]


def _load_hesap():
    spec = importlib.util.spec_from_file_location("hesap", ROOT / "tools" / "hesap.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hesap"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_env_genisletme_ve_birlestirme(tmp_path: Path, monkeypatch):
    fake_home = tmp_path / "ev"
    fake_home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))

    (tmp_path / "masa.toml").write_text(
        '[paths]\ndata_dir = "data"\n'
        '[profiles.claude]\ncommand = "pwsh"\nargs = ["-NoLogo"]\n'
        '[profiles.claude.env]\nBASE_VAR = "profil"\nSHARED = "from_profile"\nCFG = "~/.claude"\n',
        encoding="utf-8",
    )
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "hesap2"\nlabel = "Hesap 2"\ntool = "claude"\norder = 2\n'
        '[accounts.env]\nSHARED = "from_account"\nCLAUDE_CONFIG_DIR = "%USERPROFILE%\\\\.claude-hesap2"\n'
        '[[accounts]]\nid = "ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n',
        encoding="utf-8",
    )

    cfg = config.load_config(tmp_path, 8770)
    assert [a.id for a in cfg.accounts] == ["ana", "hesap2"]
    assert cfg.profiles["claude"]["env"]["CFG"] == str(fake_home / ".claude")
    assert cfg.accounts[1].env["CLAUDE_CONFIG_DIR"] == str(fake_home / ".claude-hesap2")

    merged = profiles.build_env(
        "t1", "l1", "proj1", "http://127.0.0.1:8770/hook/claude",
        profile_env=cfg.profiles["claude"]["env"],
        account_env=cfg.accounts[1].env,
        account_id=cfg.accounts[1].id,
    )
    assert merged["BASE_VAR"] == "profil"
    assert merged["SHARED"] == "from_account"
    assert merged["CLAUDE_CONFIG_DIR"] == str(fake_home / ".claude-hesap2")
    assert merged["MASA_ACCOUNT_ID"] == "hesap2"
    assert merged["MASA_PROJECT_ID"] == "proj1"


def test_config_gecersiz_hesap_reddedilir(tmp_path: Path):
    (tmp_path / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "a1"\ntool = "bilinmeyen"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        config.load_config(tmp_path, 8770)

    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "a1"\ntool = "claude"\n'
        '[[accounts]]\nid = "a1"\ntool = "claude"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        config.load_config(tmp_path, 8770)


def test_snapshot_hesap_ozeti_env_sizdirmaz(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # P26: ev dizinli hesap gerçek ~/.claude.json okumasın
    (tmp_path / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n'
        '[[accounts]]\nid = "h2"\nlabel = "İkinci"\ntool = "claude"\norder = 2\n'
        '[accounts.env]\nCLAUDE_CONFIG_DIR = "C:\\\\gizli\\\\yol"\n',
        encoding="utf-8",
    )
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, "tok")
    client = TestClient(app, base_url="http://127.0.0.1:8770")
    with client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}) as ws:
        ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}}))
        assert ws.receive_json()["ok"] is True
        ws.send_text(json.dumps({"v": 1, "id": "s", "cmd": "snapshot", "data": {}}))
        snap = ws.receive_json()["data"]

    # P23: giriş durumu makineye göre değişir (yalnız dosya varlığı); burada yalnız sızıntı ve özet alanları sınanır
    assert [{k: v for k, v in a.items() if k != "logged_in"} for a in snap["accounts"]] == [
        {"id": "ana", "label": "Ana", "tool": "claude", "order": 1, "uses_home_config": True, "launch_default": True,
         "email": None, "usage": None, "api": None},
        {"id": "h2", "label": "İkinci", "tool": "claude", "order": 2, "uses_home_config": False, "launch_default": False,
         "email": None, "usage": None, "api": None},
    ]
    assert "gizli" not in json.dumps(snap["accounts"])
    assert all("env" not in a for a in snap["accounts"])


def test_account_id_ile_spawn_envi_ve_uyumsuzluk(tmp_path: Path, monkeypatch):
    fake_home = tmp_path / "ev"
    fake_home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(fake_home))

    write_term_toml(tmp_path)
    with open(tmp_path / "masa.toml", "a", encoding="utf-8") as fh:
        fh.write('[profiles.agy]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoExit", "-Command", "agy"]\n')
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "hesap2"\nlabel = "Hesap 2"\ntool = "claude"\norder = 2\n'
        '[accounts.env]\nCLAUDE_CONFIG_DIR = "%USERPROFILE%\\\\.claude-hesap2"\n',
        encoding="utf-8",
    )

    srv = Live(tmp_path)
    try:
        bad_missing = srv.call("terminal.open", {"profile": "pwsh", "account_id": "yok"})
        assert not bad_missing["ok"] and bad_missing["error"]["code"] == "not_found"

        bad_tool = srv.call("terminal.open", {"profile": "agy", "account_id": "hesap2"})
        assert not bad_tool["ok"] and bad_tool["error"]["code"] == "bad_request"

        opened = srv.call("terminal.open", {"profile": "pwsh", "account_id": "hesap2"})
        assert opened["ok"], opened
        term = opened["data"]
        assert term["account_id"] == "hesap2"
        assert term["account_label"] == "Hesap 2"
        assert term["limit_reached"] is False

        s = srv.attach(term["id"])
        ready(s)
        s.type("Write-Output ('DIR=' + $env:CLAUDE_CONFIG_DIR + ';ACC=' + $env:MASA_ACCOUNT_ID + ';')\r")
        expected_dir = str(fake_home / ".claude-hesap2")
        s.until_text(f"DIR={expected_dir};ACC=hesap2;")
    finally:
        srv.stop()


def test_rate_limit_algilayici_ve_terminal_olayi(tmp_path: Path, caplog):
    det = profiles.RateLimitDetector()
    assert not det.feed(b"Normal terminal ciktisi\r\n")
    assert det.feed(b"\x1b[31mYou've hit your limit \xc2\xb7 resets 4am\x1b[0m\r\n")
    assert det.triggered is True
    assert not det.feed(b"You've hit your limit again\r\n")  # yalnız ilkinde tetiklenir

    write_term_toml(tmp_path)
    srv = Live(tmp_path)
    try:
        tid = srv.open()
        s = srv.attach(tid)
        ready(s)
        with caplog.at_level("INFO"):
            s.type("Write-Output (\"You've hit \" + \"your limit\")\r")
            deadline_msg = None
            import time
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                msg = json.loads(srv.ctl.recv(timeout=5))
                if msg.get("event") == "terminal.updated" and msg["data"]["id"] == tid and msg["data"]["limit_reached"]:
                    deadline_msg = msg
                    break
            assert deadline_msg is not None
        assert "You've hit your limit" not in caplog.text
    finally:
        srv.stop()


def test_hesap_py_dry_run_ve_izolasyon(tmp_path: Path, capsys):
    hesap = _load_hesap()
    home = tmp_path / "home"
    src = home / ".claude"
    src.mkdir(parents=True)

    # Paylaşılacaklar
    (src / "settings.json").write_text('{"hooks": {}}', encoding="utf-8")
    (src / "CLAUDE.md").write_text("# Talimat", encoding="utf-8")
    for d in ("skills", "agents", "commands", "plugins"):
        (src / d).mkdir()
        (src / d / "ornek.txt").write_text("ok", encoding="utf-8")

    # ASLA bağlanmaması/kopyalanmaması gereken gizli/oturum öğeleri
    (src / ".credentials.json").write_text('{"token": "COK_GIZLI"}', encoding="utf-8")
    (src / "history.jsonl").write_text("{}\n", encoding="utf-8")
    (src / "projects").mkdir()
    (src / "projects" / "oturum.jsonl").write_text("secret", encoding="utf-8")
    (src / "session-env").mkdir()

    # 1) --dry-run diske hiçbir şey yazmaz, credentials dışlanır
    rc = hesap.main(["ekle", "--tool", "claude", "--id", "hesap2", "--home", str(home), "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert not (home / ".claude-hesap2").exists()
    assert "CLAUDE_CONFIG_DIR" in out
    assert ".claude-hesap2" in out
    assert "/login" in out
    assert ".credentials.json" in out  # dışlananlar listesinde bildirilir
    assert "COK_GIZLI" not in out

    res_dry = hesap.add_account("claude", "hesap2", home=home, dry_run=True)
    planned_names = {a.name for a in res_dry.actions}
    assert planned_names == {"settings.json", "CLAUDE.md", "skills", "agents", "commands", "plugins"}
    assert planned_names.isdisjoint(hesap.FORBIDDEN_ITEMS)

    # 2) Gerçek ekleme: yalnız paylaşılan öğeler oluşur, hassas veriler dışlanır
    res_real = hesap.add_account("claude", "hesap2", home=home, dry_run=False)
    dst = res_real.target_dir
    assert dst is not None and dst.is_dir()
    assert (dst / "settings.json").exists()
    assert (dst / "CLAUDE.md").exists()
    for d in ("skills", "agents", "commands", "plugins"):
        assert (dst / d / "ornek.txt").exists()
    for forbidden in (".credentials.json", "projects", "history.jsonl", "session-env"):
        assert not (dst / forbidden).exists()

    # 3) liste alt komutu
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "masa.local.toml").write_text(res_real.toml_block + "\n", encoding="utf-8")
    rc_list = hesap.main(["liste", "--root", str(repo), "--dry-run"])
    assert rc_list == 0
    list_out = capsys.readouterr().out
    assert "hesap2 (claude)" in list_out
    assert "CLAUDE_CONFIG_DIR" in list_out
