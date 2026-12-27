"""P23: hesap silme, yeniden adlandırma, kalıcı varsayılan, giriş durumu, etiket tekrarı, kilit, uç noktalar."""

import json
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from conftest import write_term_toml
from masa_daemon import accounts, config
from masa_daemon.app import create_app

ROOT = Path(__file__).resolve().parents[2]
HDR = {"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}

LOCAL = """# yerel ayar başlığı (korunmalı)
[daemon]
port = 8770

[[accounts]]
id = "claude-ana"
label = "Ana"
tool = "claude"
order = 1

[[accounts]]
id = "hesap2"
label = "İş"
tool = "claude"
order = 2
[accounts.env]
CLAUDE_CONFIG_DIR = "{c2}"

# codex bölümü yorumu
[[accounts]]
id = "codex-ana"
label = "Ana"
tool = "codex"
order = 1

[[accounts]]
id = "codex2"
label = "Codex Okul"
tool = "codex"
order = 2
[accounts.env]
CODEX_HOME = "{x2}"

[[accounts]]
id = "agy1"
label = "Agy"
tool = "agy"
order = 1
[accounts.env]
AGY_ACCOUNT = "hesap-1"

[profiles.ek]
command = "pwsh"
"""


def _toml_path(p: Path) -> str:
    return str(p).replace("\\", "\\\\")


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    """Türkçe ve boşluklu kullanıcı profili yolu; gerçek ~/.claude* dizinlerine dokunulmaz."""
    home = tmp_path / "Kullanıcı Çağrı Ş"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    root = tmp_path / "kök dizin"
    root.mkdir()
    write_term_toml(root)
    c2, x2 = home / ".claude-hesap2", home / ".codex-codex2"
    c2.mkdir()
    x2.mkdir()
    (root / "masa.local.toml").write_text(LOCAL.format(c2=_toml_path(c2), x2=_toml_path(x2)), encoding="utf-8")
    return root, home


def _call(ws, rid: str, cmd: str, data: dict) -> dict:
    ws.send_json({"v": 1, "id": rid, "cmd": cmd, "data": data})
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def _session(root: Path):
    cfg = config.load_config(root, 8770)
    client = TestClient(create_app(cfg, "tok"), base_url="http://127.0.0.1:8770")
    return cfg, client


def _hello(ws) -> None:
    ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}})
    assert ws.receive_json()["ok"]


def _ids(accs: list[dict]) -> list[str]:
    return [a["id"] for a in accs]


def test_yeniden_adlandir_ana_dahil_ve_kalici(env):
    root, _ = env
    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        res = _call(ws, "2", "account.rename", {"id": "claude-ana", "label": "Kişisel"})
        assert res["ok"], res
        assert next(a for a in res["data"]["accounts"] if a["id"] == "claude-ana")["label"] == "Kişisel"
        snap = _call(ws, "3", "snapshot", {})["data"]
        assert next(a for a in snap["accounts"] if a["id"] == "claude-ana")["label"] == "Kişisel"
        # tırnak ve ters bölü TOML'u bozmaz
        res = _call(ws, "4", "account.rename", {"id": "hesap2", "label": 'İş "2" \\ yedek'})
        assert res["ok"], res
    text = (root / "masa.local.toml").read_text(encoding="utf-8")
    assert text.startswith("# yerel ayar başlığı (korunmalı)")
    assert "# codex bölümü yorumu" in text and "[profiles.ek]" in text
    labels = {a.id: a.label for a in config.load_config(root).accounts}  # daemon yeniden başlasa da
    assert labels["claude-ana"] == "Kişisel" and labels["hesap2"] == 'İş "2" \\ yedek'


@pytest.mark.parametrize("label", ["iş", "İŞ", "IŞ", "ış", "  iş  ", "İş"])
def test_etiket_tekrari_turkce_buyuk_kucuk_duyarsiz(env, label):
    root, _ = env
    before = (root / "masa.local.toml").read_bytes()
    with pytest.raises(ValueError, match="zaten var"):
        accounts.rename_account(root, "claude-ana", label)
    assert (root / "masa.local.toml").read_bytes() == before


def test_etiket_tekrari_yalniz_ayni_aracta(env):
    root, _ = env
    # codex'te "Ana" var ama claude'un Ana'sı kendi adını koruyabilir; codex2 "İş" olabilir
    accs = accounts.rename_account(root, "codex2", "iş")
    assert next(a for a in accs if a.id == "codex2").label == "iş"
    accs = accounts.rename_account(root, "claude-ana", "ANA")  # kendi adının büyük harfi: tekrar sayılmaz
    assert next(a for a in accs if a.id == "claude-ana").label == "ANA"


@pytest.mark.parametrize("label", ["", "   ", "x" * 41, "a\nb", "a\tb"])
def test_bos_uzun_kontrol_karakterli_etiket_reddi(env, label):
    root, _ = env
    before = (root / "masa.local.toml").read_bytes()
    with pytest.raises(ValueError):
        accounts.rename_account(root, "hesap2", label)
    assert (root / "masa.local.toml").read_bytes() == before


def test_ws_hatalari_kod_ile_doner(env):
    root, _ = env
    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        nf = _call(ws, "2", "account.rename", {"id": "yok", "label": "X"})
        assert not nf["ok"] and nf["error"]["code"] == "not_found"
        nf = _call(ws, "3", "account.remove", {"id": "yok"})
        assert nf["error"]["code"] == "not_found"
        nf = _call(ws, "4", "account.set_default", {"id": "yok"})
        assert nf["error"]["code"] == "not_found"
        long = _call(ws, "5", "account.rename", {"id": "hesap2", "label": "x" * 200})
        assert long["id"] == "5" and long["error"]["code"] == "bad_request"
        empty = _call(ws, "6", "account.rename", {"id": "hesap2", "label": ""})
        assert empty["error"]["code"] == "bad_request"
        ana = _call(ws, "7", "account.remove", {"id": "claude-ana"})
        assert ana["error"]["code"] == "bad_request" and "Ana" in ana["error"]["message"]


def test_sil_blogu_kaldirir_dizine_dokunmaz_ve_bicim_korunur(env):
    root, home = env
    accs = accounts.remove_account(root, "hesap2")
    assert [a.id for a in accs if a.tool == "claude"] == ["claude-ana"]  # Ana kalır
    assert (home / ".claude-hesap2").is_dir()  # dizin silinmez
    text = (root / "masa.local.toml").read_text(encoding="utf-8")
    assert "hesap2" not in text and "\n\n\n" not in text
    assert "# codex bölümü yorumu" in text and "[profiles.ek]" in text and "port = 8770" in text
    raw = tomllib.loads(text)
    assert raw["profiles"]["ek"]["command"] == "pwsh"
    # son ek hesap da silinince Ana bloğu kalır, daemon sorunsuz açılır
    accounts.remove_account(root, "codex2")
    cfg = config.load_config(root)
    assert [a.id for a in cfg.accounts] == ["claude-ana", "codex-ana", "agy1"]
    with pytest.raises(ValueError, match="Ana"):
        accounts.remove_account(root, "codex-ana")


def test_silinen_hesabin_tavani_ayni_kimlikli_yeni_hesaba_kalmaz(env):
    root, _ = env
    accounts.set_switch(root, True, 90, {"hesap2": 50, "codex2": 70})
    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        res = _call(ws, "2", "account.remove", {"id": "hesap2"})
        assert res["ok"], res
        assert res["data"]["switch"] == {"auto": True, "threshold_pct": 90, "caps": {"codex2": 70}}
    assert dict(config.load_config(root).account_switch.caps) == {"codex2": 70}


def test_sil_son_blok_dosya_sonu(env):
    root, _ = env
    path = root / "masa.local.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("\n[profiles.ek]\ncommand = \"pwsh\"\n", ""),
                    encoding="utf-8")
    accounts.remove_account(root, "agy1")
    text = path.read_text(encoding="utf-8")
    assert "agy1" not in text and text.endswith("\n") and not text.endswith("\n\n")
    assert [a.id for a in config.load_config(root).accounts][-1] == "codex2"


def test_acik_terminali_olan_hesap_silinince_terminal_surer(env):
    root, _ = env
    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        opened = _call(ws, "2", "terminal.open", {"profile": "pwsh", "account_id": "hesap2"})
        assert opened["ok"], opened
        tid = opened["data"]["id"]
        res = _call(ws, "3", "account.remove", {"id": "hesap2"})
        assert res["ok"], res
        assert "hesap2" not in _ids(res["data"]["accounts"])
        snap = _call(ws, "4", "snapshot", {})["data"]
        term = next(t for t in snap["terminals"] if t["id"] == tid)
        assert term["status"] != "exited" and term["account_id"] == "hesap2"
        again = _call(ws, "5", "terminal.open", {"profile": "pwsh", "account_id": "hesap2"})
        assert again["error"]["code"] == "not_found"
        _call(ws, "6", "terminal.close", {"id": tid, "force": True})


def test_varsayilan_kalici_tek_ve_geri_dusus(env):
    root, _ = env
    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        first = _call(ws, "2", "account.list", {})["data"]["accounts"]
        # işaret yokken araç başına sıradaki ilk hesap
        assert {a["id"] for a in first if a["launch_default"]} == {"claude-ana", "codex-ana", "agy1"}
        res = _call(ws, "3", "account.set_default", {"id": "hesap2"})
        assert res["ok"], res
        flags = {a["id"]: a["launch_default"] for a in res["data"]["accounts"]}
        assert flags["hesap2"] and not flags["claude-ana"] and flags["codex-ana"]
        res = _call(ws, "4", "account.set_default", {"id": "claude-ana"})
        flags = {a["id"]: a["launch_default"] for a in res["data"]["accounts"]}
        assert flags["claude-ana"] and not flags["hesap2"]
        _call(ws, "5", "account.set_default", {"id": "hesap2"})
    text = (root / "masa.local.toml").read_text(encoding="utf-8")
    assert text.count("default = true") == 1
    assert [a.id for a in config.load_config(root).accounts if a.default] == ["hesap2"]  # yeniden açılışta
    # varsayılan silinince sıradaki ilk hesaba düşer
    accounts.remove_account(root, "hesap2")
    from masa_daemon.wiring import account_summaries

    summ = account_summaries(config.load_config(root).accounts)
    assert [s.id for s in summ if s.tool == "claude" and s.launch_default] == ["claude-ana"]


def test_default_alani_gecersiz_tur_reddedilir(tmp_path: Path):
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "a"\ntool = "claude"\ndefault = "evet"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="default"):
        config.load_config(tmp_path)


def test_eski_dosya_default_olmadan_yuklenir(tmp_path: Path):
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "a"\ntool = "claude"\n[[accounts]]\nid = "b"\ntool = "claude"\ndefault = true\n'
        '[[accounts]]\nid = "c"\ntool = "claude"\ndefault = true\n', encoding="utf-8")
    from masa_daemon.wiring import account_summaries

    summ = account_summaries(config.load_config(tmp_path).accounts)
    assert [s.id for s in summ if s.launch_default] == ["b"]  # birden çok işarette ilk geçerli


def test_giris_durumu_yalniz_varlik_icerik_sizmaz(env, monkeypatch):
    root, home = env
    secret = "GIZLI-ICERIK-123"
    (home / ".claude" / ".credentials.json").write_text(secret, encoding="utf-8")
    (home / ".codex-codex2" / "auth.json").write_text(secret, encoding="utf-8")
    real_open = open
    opened: list[str] = []

    def spy_open(file, *a, **k):
        opened.append(str(file))
        return real_open(file, *a, **k)

    cfg, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        monkeypatch.setattr("builtins.open", spy_open)
        msg = _call(ws, "2", "account.list", {})
        monkeypatch.setattr("builtins.open", real_open)
    state = {a["id"]: a["logged_in"] for a in msg["data"]["accounts"]}
    assert state == {"claude-ana": True, "hesap2": None, "codex-ana": False, "codex2": True, "agy1": None}
    assert secret not in json.dumps(msg)
    assert not any("credentials" in f for f in opened)
    # P26: auth.json yalnız e-posta için açılır; JSON değilse e-posta boş, içerik hiçbir alana sızmaz
    assert all(a["email"] is None for a in msg["data"]["accounts"])


def test_giris_durumu_ana_ortamdaki_dizini_izler(env, monkeypatch, tmp_path):
    root, _ = env
    other = tmp_path / "başka dizin"
    other.mkdir()
    (other / ".credentials.json").write_text("x", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(other))
    ana = next(a for a in config.load_config(root).accounts if a.id == "claude-ana")
    # P26: ortamsız hesap daima ev dizinine bakar; daemon'un kendi CLAUDE_CONFIG_DIR'i etkilemez
    # (terminal de bu değişken temizlenerek açılır)
    home_has = (accounts._home_dir() / ".claude" / ".credentials.json").exists()
    assert accounts.login_state(ana) is (True if home_has else None)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert accounts.login_state(ana) is (True if home_has else None)


def test_bozuk_local_toml_yazma_reddi_dosya_bozulmaz(env):
    root, _ = env
    path = root / "masa.local.toml"
    broken = path.read_text(encoding="utf-8") + "\n[[accounts]\nid = \n"
    path.write_text(broken, encoding="utf-8")
    before = path.read_bytes()
    for fn, args in ((accounts.rename_account, ("hesap2", "Yeni")), (accounts.remove_account, ("hesap2",)),
                     (accounts.set_default_account, ("hesap2",))):
        with pytest.raises(ValueError, match="bozuk"):
            fn(root, *args)
    with pytest.raises(ValueError, match="bozuk"):
        accounts.add_ui_account(root, "claude", "Yeni")
    assert path.read_bytes() == before
    assert not list(root.glob("*.tmp"))


def test_elle_yazilmis_satir_ici_hesaplar_dokunulmaz(tmp_path: Path):
    path = tmp_path / "masa.local.toml"
    path.write_text('accounts = [{ id = "a", tool = "claude", env = { CLAUDE_CONFIG_DIR = "x" } }]\n',
                    encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="tanınamadı"):
        accounts.remove_account(tmp_path, "a")
    assert path.read_bytes() == before


def test_cok_satirli_etiket_yazilmaz(tmp_path: Path):
    path = tmp_path / "masa.local.toml"
    path.write_text('[[accounts]]\nid = "a"\ntool = "claude"\nlabel = """\nuzun\n"""\n', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        accounts.rename_account(tmp_path, "a", "Yeni")
    assert path.read_bytes() == before


def test_masa_toml_hesabi_degistirilemez(tmp_path: Path):
    (tmp_path / "masa.toml").write_text(
        '[[accounts]]\nid = "depo"\ntool = "claude"\n[accounts.env]\nCLAUDE_CONFIG_DIR = "x"\n', encoding="utf-8")
    before = (tmp_path / "masa.toml").read_bytes()
    for fn, args in ((accounts.rename_account, ("depo", "Yeni")), (accounts.remove_account, ("depo",)),
                     (accounts.set_default_account, ("depo",))):
        with pytest.raises(ValueError, match="masa.toml"):
            fn(tmp_path, *args)
    assert (tmp_path / "masa.toml").read_bytes() == before
    assert not (tmp_path / "masa.local.toml").exists()


def test_agy_ekleme_alti_degisken_eski_blok_yuklenir(env):
    root, home = env
    out = accounts.add_ui_account(root, "agy", "Yeni", home=home)
    new = next(a for a in out.accounts if a.id == out.plan.account_id)
    d = f"%USERPROFILE%\\.agy-{new.id}"
    assert new.id == "agy2" and (home / ".agy-agy2").is_dir() and list((home / ".agy-agy2").iterdir()) == []
    assert "AGY_ACCOUNT" not in new.env
    assert set(new.env) == set(accounts.agy_env("x"))
    assert new.env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1"
    assert new.env["USERPROFILE"].endswith(".agy-agy2") and new.env["USERPROFILE"] != str(home)  # token yolunu belirler
    assert new.env["GEMINI_HOME"].endswith(".agy-agy2\\.gemini")
    assert new.env["ANTIGRAVITY_APP_DATA_DIR"].endswith(".agy-agy2\\.gemini\\antigravity")
    assert d.replace("\\", "\\\\") in (root / "masa.local.toml").read_text(encoding="utf-8")
    assert any(a.id == "agy1" and a.env == {"AGY_ACCOUNT": "hesap-1"} for a in config.load_config(root).accounts)


@pytest.mark.parametrize("sub", ["Türkçe Klasör ğüş", 'tırnak"ve\\ters'])
def test_agy_ozel_yol_toml_kacisi_ve_bos_yok(tmp_path, sub):
    target = tmp_path / sub
    try:
        res = accounts.add_account("agy", "agy9", target=target)
    except OSError:
        pytest.skip("dosya sisteminde bu ad olmaz")
    parsed = tomllib.loads(res.toml_block)["accounts"][0]["env"]
    assert parsed == accounts.agy_env(str(target)) and target.is_dir()


def test_agy_ayni_dizin_iki_hesaba_verilmez(env):
    root, home = env
    path = root / "masa.local.toml"
    before = path.read_text(encoding="utf-8")
    gem = _toml_path(home / ".agy-agy2" / ".gemini")
    path.write_text(before + f'''
[[accounts]]
id = "elle"
tool = "agy"
order = 5
[accounts.env]
GEMINI_HOME = "{gem}"
''', encoding="utf-8")
    snapshot = path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="başka bir hesapta"):
        accounts.add_ui_account(root, "agy", "Yeni", home=home)
    assert path.read_text(encoding="utf-8") == snapshot


def test_agy_env_yalniz_agy_terminaline_ana_hesapta_miras_silinir(monkeypatch):
    from masa_daemon.terminal.profiles import build_env

    for k, v in accounts.agy_env("C:/miras").items():
        if k != "USERPROFILE":  # gerçek kullanıcı dizini ana hesapta da kalır
            monkeypatch.setenv(k, v)
    ana = build_env("t", "l", None, "http://h", tool="agy", home_tool="agy")
    assert not any(k in ana for k in accounts.agy_env("x") if k != "USERPROFILE")
    kabuk = build_env("t", "l", None, "http://h", tool=None)
    assert not any(k in kabuk for k in accounts.agy_env("x") if k != "USERPROFILE")
    hesap = build_env("t", "l", None, "http://h", tool="agy", account_env=accounts.agy_env("C:/h"))
    assert hesap["GEMINI_HOME"] == "C:/h\\.gemini" and hesap["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1" and hesap["USERPROFILE"] == "C:/h"


def test_ekleme_etiket_tekrari_ve_ana_ayrilmis(env):
    root, home = env
    with pytest.raises(ValueError, match="zaten var"):
        accounts.add_ui_account(root, "claude", "İŞ", home=home)
    assert not (home / ".claude-hesap3").exists()  # reddedilen eklemede dizin açılmaz
    fresh = root.parent / "boş kök"
    fresh.mkdir()
    with pytest.raises(ValueError, match="Ana"):
        accounts.add_ui_account(fresh, "claude", "ana", home=home)


def test_esz_zamanli_eklemeler_kilitle_sirali(env):
    root, home = env
    results: list[object] = []
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        try:
            results.append(accounts.add_ui_account(root, "codex", f"Paralel {i}", home=home))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    ids = [a.id for a in config.load_config(root).accounts if a.tool == "codex"]
    assert len(ids) == len(set(ids)) == 8  # codex-ana, codex2 + 6 yeni


def test_esz_zamanli_adlandir_ve_sil(env):
    root, _ = env
    errors: list[BaseException] = []

    def run(fn, *args):
        try:
            fn(root, *args)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(accounts.rename_account, "hesap2", f"Ad {i}")) for i in range(5)]
    threads.append(threading.Thread(target=run, args=(accounts.remove_account, "codex2")))
    threads.append(threading.Thread(target=run, args=(accounts.set_default_account, "codex-ana")))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    cfg = config.load_config(root)
    assert "codex2" not in [a.id for a in cfg.accounts]
    assert next(a for a in cfg.accounts if a.id == "hesap2").label.startswith("Ad ")
    assert [a.id for a in cfg.accounts if a.default] == ["codex-ana"]


def test_junction_kopyaya_duserse_uyari(env, monkeypatch):
    root, home = env
    (home / ".claude" / "skills").mkdir()
    (home / ".claude" / "skills" / "a.md").write_text("x", encoding="utf-8")

    def fail_run(*a, **k):
        return subprocess.CompletedProcess(a, 1, "", "")

    def fail_symlink(*a, **k):
        raise OSError("izin yok")

    import _winapi

    def fail_junction(*a, **k):
        raise OSError("junction yok")

    monkeypatch.setattr(_winapi, "CreateJunction", fail_junction)
    monkeypatch.setattr(accounts.subprocess, "run", fail_run)
    monkeypatch.setattr(accounts.os, "symlink", fail_symlink)
    out = accounts.add_ui_account(root, "claude", "Kopya", home=home)
    assert out.warnings and "skills" in out.warnings[0]
    assert (home / f".claude-{out.plan.account_id}" / "skills" / "a.md").is_file()


def test_turkce_bosluklu_yolda_junction_kurulur_uyari_yok(env):  # Masa yalnız Windows'ta çalışır
    root, home = env
    (home / ".claude" / "skills").mkdir()
    out = accounts.add_ui_account(root, "claude", "Junction", home=home)
    assert out.warnings == []
    link = home / f".claude-{out.plan.account_id}" / "skills"
    assert link.is_dir() and link.is_junction()


def test_cli_sil_ve_adlandir(env, capsys):
    root, _ = env
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import hesap
    finally:
        sys.path.pop(0)
    assert hesap.main(["adlandir", "--root", str(root), "--id", "hesap2", "--label", "Ofis"]) == 0
    assert hesap.main(["adlandir", "--root", str(root), "--id", "codex-ana", "--label", "codex okul"]) == 1
    assert "zaten var" in capsys.readouterr().err
    assert hesap.main(["sil", "--root", str(root), "--id", "claude-ana"]) == 1
    assert hesap.main(["sil", "--root", str(root), "--id", "yok"]) == 1
    assert hesap.main(["sil", "--root", str(root), "--id", "codex2"]) == 0
    labels = {a.id: a.label for a in config.load_config(root).accounts}
    assert labels["hesap2"] == "Ofis" and "codex2" not in labels


def test_agy_giris_rozeti_dosya_varligi(tmp_path):
    from types import SimpleNamespace as NS

    ana = NS(tool="agy", env={})
    ek = NS(tool="agy", env={"USERPROFILE": str(tmp_path / "Çağrı hesap")})
    assert accounts.login_state(ana) is None
    assert accounts.login_state(ek) is False
    tok = tmp_path / "Çağrı hesap" / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    tok.parent.mkdir(parents=True)
    tok.write_bytes(b"x")
    assert accounts.login_state(ek) is True


def test_agy_powershell_talimati_userprofile_en_son_atanir(tmp_path):
    """Sırayla atanan $env: değerleri: USERPROFILE önce değişirse sonrakiler iç içe dizine genişler."""
    res = accounts.add_account("agy", "agy3", home=tmp_path, dry_run=True)
    ps = res.login_instructions[0]
    assert ps.index("$env:USERPROFILE=") > max(ps.index(f"$env:{k}=") for k in accounts.agy_env("x") if k != "USERPROFILE")
    assert ".agy-agy3\\.agy-agy3" not in ps


def test_agy_ayni_userprofile_iki_hesaba_verilmez(env):
    root, home = env
    path = root / "masa.local.toml"
    up = _toml_path(home / ".agy-agy2")
    path.write_text(path.read_text(encoding="utf-8") + f'''
[[accounts]]
id = "elle2"
tool = "agy"
order = 6
[accounts.env]
USERPROFILE = "{up}"
''', encoding="utf-8")
    snapshot = path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="başka bir hesapta"):
        accounts.add_ui_account(root, "agy", "Yeni", home=home)
    assert path.read_text(encoding="utf-8") == snapshot
