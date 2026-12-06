"""W2 madde 19: ajan yalıtımı. Claude settings.json deny bloğu (tools/ajan_yalitim.py) yalnız sahte ev dizininde;
terminal ortamından sır ayıklama (masa_daemon.terminal.yalitim + build_env)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "daemon" / "src"))
import ajan_yalitim as ay  # noqa: E402
from masa_daemon.terminal import profiles, yalitim  # noqa: E402

SAHTE_ANAHTAR = "sk-" + "z" * 28


@pytest.fixture()
def ev(tmp_path, monkeypatch):
    ev = tmp_path / "ev ş"
    (ev / ".claude").mkdir(parents=True)
    (ev / ".claude" / "CLAUDE.md").write_text("x\n", encoding="utf-8")
    (ev / ".claude-is").mkdir()
    (ev / ".claude-is" / "settings.json").write_text("{}", encoding="utf-8")
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    return ev


def _k(ev):
    return ay.kurallar(ev / "Documents" / "not kasasi", ev / "Masa", ev)


def test_kural_yollari(ev, tmp_path):
    k = _k(ev)
    assert "Read(~/Documents/not kasasi/ozel/**)" in k and "Edit(~/Documents/not kasasi/.depolar/**)" in k
    assert "Read(**/.env)" in k and "Read(~/Masa/data/daemon.json)" in k
    assert ay.kural_yolu(Path("D:/kasa/v"), ev) == "//d/kasa/v"


def test_dosya_yokken_olustur_ve_sil(ev):
    s = ev / ".claude" / "settings.json"
    assert ay.uygula(s, _k(ev)) == "eklendi"
    assert "Read(**/.env)" in json.loads(s.read_text(encoding="utf-8"))["permissions"]["deny"]
    assert ay.uygula(s, _k(ev)) == "zaten"
    assert ay.kaldir(s) == "geri_alindi"
    assert not s.exists() and not list((ev / ".claude").glob("*masa-yalitim*"))


def test_bayt_bayt_geri_donus(ev):
    s = ev / ".claude-is" / "settings.json"
    ozgun = '\ufeff{\r\n    "model": "opus",\r\n    "permissions": {\r\n        "allow": ["Bash(ls)"]\r\n    }\r\n}\r\n'
    s.write_bytes(ozgun.encode("utf-8"))
    assert ay.uygula(s, _k(ev)) == "eklendi"
    yeni = s.read_bytes()
    assert yeni.startswith(b"\xef\xbb\xbf") and b"\r\n" in yeni and b'\r\n    "model"' in yeni
    assert ay.kaldir(s) == "geri_alindi"
    assert s.read_bytes() == ozgun.encode("utf-8")


def test_kullanici_sonradan_degistirirse_cerrahi(ev):
    s = ev / ".claude-is" / "settings.json"
    s.write_text('{"permissions": {"deny": ["Read(**/.env)", "Bash(rm:*)"]}}', encoding="utf-8")
    ay.uygula(s, _k(ev))
    veri = json.loads(s.read_text(encoding="utf-8"))
    veri["permissions"]["deny"].append("Bash(curl:*)")
    veri["model"] = "sonnet"
    s.write_text(json.dumps(veri), encoding="utf-8")
    assert ay.kaldir(s) == "cerrahi"
    son = json.loads(s.read_text(encoding="utf-8"))
    # kullanıcının önceden yazdığı aynı kural bizim sayılmaz: kalır
    assert son["permissions"]["deny"] == ["Read(**/.env)", "Bash(rm:*)", "Bash(curl:*)"] and son["model"] == "sonnet"


def test_yeniden_uygulama_vault_tasindi(ev):
    s = ev / ".claude" / "settings.json"
    s.write_text('{"a": 1}\n', encoding="utf-8")
    ay.uygula(s, _k(ev))
    k2 = ay.kurallar(ev / "yeni vault", None, ev)
    assert ay.uygula(s, k2) == "eklendi"
    deny = json.loads(s.read_text(encoding="utf-8"))["permissions"]["deny"]
    assert "Read(~/yeni vault/ozel/**)" in deny and not any("not kasasi" in d for d in deny)
    assert ay.kaldir(s) == "geri_alindi" and s.read_text(encoding="utf-8") == '{"a": 1}\n'


def test_yeniden_uygulamadan_once_kullanici_degistirdiyse_bayt_donusu_yok(ev):
    s = ev / ".claude" / "settings.json"
    s.write_text('{"a": 1}\n', encoding="utf-8")
    ay.uygula(s, _k(ev))
    veri = json.loads(s.read_text(encoding="utf-8"))
    veri["b"] = 2
    s.write_text(json.dumps(veri, indent=2) + "\n", encoding="utf-8")
    ay.uygula(s, ay.kurallar(ev / "baska", None, ev))
    assert ay.kaldir(s) == "cerrahi"
    assert json.loads(s.read_text(encoding="utf-8")) == {"a": 1, "b": 2}


@pytest.mark.parametrize("icerik", ['{"a": 1,}', "[1, 2]", '{"permissions": []}', "// yorum\n{}"])
def test_gecersiz_json_dokunulmaz(ev, icerik):
    s = ev / ".claude" / "settings.json"
    s.write_text(icerik, encoding="utf-8")
    with pytest.raises(ay.talimat.TalimatHata):
        ay.uygula(s, _k(ev))
    assert s.read_text(encoding="utf-8") == icerik and not list((ev / ".claude").glob("*masa-yalitim*"))


def test_kuru_yazmaz(ev):
    s = ev / ".claude" / "settings.json"
    assert ay.uygula(s, _k(ev), kuru=True).startswith("kuru")
    assert not s.exists()


def test_cli_hesaplar_ve_durum(ev, capsys):
    assert ay.main(["uygula", "--vault", str(ev / "v"), "--ev", str(ev)]) == 0
    assert (ev / ".claude-is" / "settings.json.masa-yalitim").is_file()
    assert ay.main(["durum", "--ev", str(ev)]) == 0
    assert ay.main(["kaldir", "--ev", str(ev)]) == 0
    assert (ev / ".claude-is" / "settings.json").read_text(encoding="utf-8") == "{}"


# ------------------------------------------------------------------ ortam ayıklama
def test_sir_ayiklama_ad_ve_deger(monkeypatch):
    env = {"PATH": "C:\\x", "GITHUB_TOKEN": "a", "MASA_TOKEN": "b", "AWS_SECRET_ACCESS_KEY": "c", "DB_PASSWORD": "d",
           "DATABASE_URL": "postgres://u:sahte@localhost/db", "ZARARSIZ": SAHTE_ANAHTAR, "LANG": "tr",
           "CLAUDE_CODE_OAUTH_TOKEN": "ajan", "MASA_HOOK_URL": "http://127.0.0.1", "AWS_REGION": "eu",
           "NUMBER_OF_PROCESSORS": "8", "PSModulePath": "x", "KEYBOARD": "tr"}
    silinen = yalitim.sirlari_ayikla(env, "claude")
    assert set(silinen) == {"GITHUB_TOKEN", "MASA_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "DATABASE_URL",
                            "ZARARSIZ"}
    assert {"PATH", "LANG", "CLAUDE_CODE_OAUTH_TOKEN", "MASA_HOOK_URL", "AWS_REGION", "KEYBOARD"} <= set(env)


def test_build_env_ayiklar_profil_env_gecer(monkeypatch):
    monkeypatch.setenv("SAHTE_SERVIS_TOKEN", "gizli-deger")
    monkeypatch.setenv("SAHTE_IZINLI_TOKEN", "bilerek")
    env = profiles.build_env("t1", "l1", None, "http://127.0.0.1:8770/hook",
                             profile_env={"SAHTE_IZINLI_TOKEN": "%SAHTE_IZINLI_TOKEN%"})
    assert "SAHTE_SERVIS_TOKEN" not in env
    assert env["SAHTE_IZINLI_TOKEN"] == "bilerek" and env["MASA_TERMINAL_ID"] == "t1" and "PATH" in env


def test_build_env_kapatilabilir(monkeypatch):
    monkeypatch.setenv("SAHTE_SERVIS_TOKEN", "gizli-deger")
    monkeypatch.setenv("MASA_YALITIM_ENV", "0")
    env = profiles.build_env("t1", "l1", None, "http://127.0.0.1:8770/hook")
    assert env["SAHTE_SERVIS_TOKEN"] == "gizli-deger"


def test_kaldir_adimi_bloklari_geri_alir(ev, tmp_path):
    import kaldir

    s = ev / ".claude-is" / "settings.json"
    ay.uygula(s, _k(ev))
    hedef = tmp_path / "Masa kurulum"
    hedef.mkdir()
    c = kaldir.Baglam(hedef, kuru=True, sessiz=True, veri_sil=False)
    kaldir.adim_yalitim(c)
    assert (ev / ".claude-is" / "settings.json.masa-yalitim").is_file()  # kuru: dokunmaz
    c = kaldir.Baglam(hedef, kuru=False, sessiz=True, veri_sil=False)
    kaldir.adim_yalitim(c)
    assert s.read_text(encoding="utf-8") == "{}" and any("yalıtım" in x for x in c.satirlar)


# ------------------------------------------------------------------ araç başına ajan anahtarı (karar 26.11 23:00)
AJAN_ENV = {"ANTHROPIC_API_KEY": SAHTE_ANAHTAR, "ANTHROPIC_BASE_URL": "http://x", "CLAUDE_CODE_OAUTH_TOKEN": "o",
            "OPENAI_API_KEY": SAHTE_ANAHTAR, "CODEX_API_KEY": "c", "GEMINI_API_KEY": "g", "GOOGLE_API_KEY": "AIza" + "q" * 35,
            "GOOGLE_CLOUD_PROJECT": "p", "CLAUDE_CONFIG_DIR": "C:/ev/.claude-is", "CODEX_HOME": "C:/ev/.codex-is",
            "PATH": "C:/x"}
CLAUDE_AD = {"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"}
CODEX_AD = {"OPENAI_API_KEY", "CODEX_API_KEY"}
GOOGLE_AD = {"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CLOUD_PROJECT"}
HER_ZAMAN = {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "PATH"}


@pytest.mark.parametrize("arac,kalan", [
    ("claude", CLAUDE_AD), ("codex", CODEX_AD), ("agy", GOOGLE_AD), ("gemini", GOOGLE_AD),
    (None, set()), ("api", set()), ("bilinmeyen", set()),
])
def test_ajan_anahtari_yalniz_kendi_aracina(arac, kalan):
    env = dict(AJAN_ENV)
    yalitim.sirlari_ayikla(env, arac)
    assert set(env) == kalan | HER_ZAMAN


def test_ajan_anahtari_kucuk_harf_ad_da_ayiklanir():
    env = {"anthropic_api_key": "x", "Openai_Api_Key": "y"}
    yalitim.sirlari_ayikla(env, None)
    assert env == {}


@pytest.mark.parametrize("ad,profil,hesap,beklenen", [
    ("pwsh", {"command": "pwsh", "args": ["-NoLogo"]}, None, None),
    ("claude", {"command": "pwsh", "args": ["-NoExit", "-Command", "claude"]}, None, "claude"),
    ("claude-surdur", {"command": "pwsh", "args": ["-Command", "if ($x) { claude --resume $x }"]}, "claude", "claude"),
    ("agy", {"command": "pwsh", "args": ["-Command", "agy"]}, None, "agy"),
    ("codex-giris", {"command": "pwsh", "args": ["-Command", "codex login"]}, None, "codex"),
    ("gem", {"command": "gemini", "args": []}, None, "gemini"),
    ("ozel", {"command": "pwsh", "tool": "codex", "args": []}, None, "codex"),
    ("pwsh", {"command": "pwsh", "args": []}, "claude", "claude"),
    ("pwsh", {"command": "pwsh", "args": []}, "api", None),
])
def test_env_tool(ad, profil, hesap, beklenen):
    assert profiles.env_tool(ad, profil, hesap) == beklenen


def test_build_env_duz_kabuga_ajan_anahtari_gecmez_hesap_env_gecer(monkeypatch):
    for k, v in AJAN_ENV.items():
        if k != "PATH":
            monkeypatch.setenv(k, v)
    duz = profiles.build_env("t1", "l1", None, "http://127.0.0.1:8770/hook")
    assert not (CLAUDE_AD | CODEX_AD | GOOGLE_AD) & set(duz)
    cl = profiles.build_env("t2", "l2", None, "http://127.0.0.1:8770/hook", tool="claude",
                            account_env={"CLAUDE_CONFIG_DIR": "C:/ev/.claude-hesap3"}, account_id="h3")
    assert CLAUDE_AD <= set(cl) and not (CODEX_AD | GOOGLE_AD) & set(cl)
    assert cl["CLAUDE_CONFIG_DIR"] == "C:/ev/.claude-hesap3" and cl["MASA_ACCOUNT_ID"] == "h3"
    # ortamsız hesap: ev dizini değişkeni silinir (P26 akışı bozulmaz)
    ev = profiles.build_env("t3", "l3", None, "http://127.0.0.1:8770/hook", tool="claude", home_tool="claude")
    assert "CLAUDE_CONFIG_DIR" not in ev and "ANTHROPIC_API_KEY" in ev
    # kullanıcının profil env'inde bilerek verdiği anahtar düz kabukta da geçer (bilinçli kaçış yolu)
    bil = profiles.build_env("t4", "l4", None, "http://127.0.0.1:8770/hook",
                             profile_env={"OPENAI_API_KEY": "%OPENAI_API_KEY%"})
    assert bil["OPENAI_API_KEY"] == SAHTE_ANAHTAR


def test_masa_runtime_daemon_json_ve_kasa_yasak(ev):
    """Yazma token'ının asıl yeri data/runtime/daemon.json; kasa/ klasörü Read ve Edit'te yasak (kasa yazıcısı notu)."""
    k = _k(ev)
    for a in ("Read", "Edit"):
        assert f"{a}(~/Masa/data/runtime/daemon.json)" in k
        assert f"{a}(~/Masa/data/kasa/**)" in k
