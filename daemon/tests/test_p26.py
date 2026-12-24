"""P26: hesap e-postası/kullanımı (token sızmaz), otomatik geçiş seçimi ve döngü, geçiş ayarı yazımı,
yeniden adlandırma yayılımı, oturum kopyası, dar limit algılama, ajan eşleşme düzeltmeleri, pano ayrıştırıcı."""

import base64
import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from conftest import write_term_toml
from masa_daemon import account_info, accounts, config, protocol as p
from masa_daemon.agents import claude
from masa_daemon.agents.registry import AgentRegistry
from masa_daemon.app import create_app
from masa_daemon.config import AccountConfig, AccountSwitchConfig
from masa_daemon.terminal import profiles
from masa_daemon.vault.pano import parse_pano, split_row
from masa_daemon.ws_control import ControlHub

TOKEN_TEXT = "sk-" "ant-oat01-GIZLI-TOKEN-0123456789"
NOW = 1_794_850_000_000


def _acc(acc_id: str, tool: str = "claude", env: dict | None = None) -> AccountConfig:
    return AccountConfig(id=acc_id, label=acc_id.title(), tool=tool, env=env or {})


def _claude_json(path: Path, email: str = "ben@example.com", five: float = 7, week: float = 24,
                 fetched: int = NOW - 60_000, resets: str = "2026-11-16T22:00:00+00:00") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "oauthAccount": {"emailAddress": email, "accountUuid": "u-1", "accessToken": TOKEN_TEXT},
        "primaryApiKey": TOKEN_TEXT,
        "cachedUsageUtilization": {
            "fetchedAtMs": fetched, "accountUuid": "u-1",
            "utilization": {"five_hour": {"utilization": five, "resets_at": resets},
                            "seven_day": {"utilization": week, "resets_at": "2026-11-19T22:00:00+00:00"}},
        },
    }), encoding="utf-8")


# --- e-posta ve kullanım: yalnız izinli alanlar ---

def test_claude_eposta_ve_kullanim_token_sizmaz(tmp_path: Path):
    d = tmp_path / ".claude-h2"
    _claude_json(d / ".claude.json")
    email, usage = account_info.read_account_info(_acc("h2", env={"CLAUDE_CONFIG_DIR": str(d)}), NOW, tmp_path)
    assert email == "ben@example.com"
    assert usage is not None and usage.five_hour_pct == 7 and usage.weekly_pct == 24 and usage.stale is False
    assert TOKEN_TEXT not in json.dumps([email, usage.model_dump()])


def test_ev_dizinli_hesap_ev_claude_json_okur(tmp_path: Path):
    _claude_json(tmp_path / ".claude.json", email="ana@example.com")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".claude.json").write_text("{}", encoding="utf-8")  # boş olan değil
    assert account_info.read_account_info(_acc("ana"), NOW, tmp_path)[0] == "ana@example.com"


def test_kullanim_bayat_ve_sifirlanmis_pencere(tmp_path: Path):
    _claude_json(tmp_path / ".claude.json", five=90, fetched=NOW - 31 * 60_000, resets="2026-01-01T00:00:00+00:00")
    _, usage = account_info.read_account_info(_acc("ana"), NOW, tmp_path)
    assert usage is not None and usage.stale is True and usage.five_hour_pct == 0.0 and usage.weekly_pct == 24


def test_sifirlanmis_pencere_tahmini_ve_gecmis_saat_atilir(tmp_path: Path):
    """limit-duzelt (04.12): sıfırlanma geçince 0 bir varsayım; "ölçülen %0" + geçmiş sıfırlanma saati gösterilmez."""
    from masa_daemon.wiring import merge_usage
    _claude_json(tmp_path / ".claude.json", five=90, fetched=NOW - 10 * 3600_000, resets="2026-01-01T00:00:00+00:00")
    _, usage = account_info.read_account_info(_acc("ana"), NOW, tmp_path)
    assert usage is not None and usage.five_hour_pct == 0.0 and usage.five_hour_resets_at is None
    assert usage.weekly_resets_at is not None  # gelecekteki saat korunur
    merged = merge_usage(None, usage)
    assert merged.five_hour_certainty == "estimated" and merged.weekly_certainty == "measured"


def test_bozuk_buyuk_ya_da_eksik_dosya_sessiz_bos(tmp_path: Path):
    acc = _acc("ana")
    assert account_info.read_account_info(acc, NOW, tmp_path) == (None, None)
    (tmp_path / ".claude.json").write_text("{bozuk", encoding="utf-8")
    assert account_info.read_account_info(acc, NOW, tmp_path) == (None, None)
    (tmp_path / ".claude.json").write_bytes(b" " * (account_info.MAX_JSON_BYTES + 10))
    assert account_info.read_account_info(acc, NOW, tmp_path) == (None, None)
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "x\n@y"}}), encoding="utf-8")
    assert account_info.read_account_info(acc, NOW, tmp_path) == (None, None)


def _jwt(payload: dict) -> str:
    def b64(o: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
    return f"{b64({'alg': 'RS256'})}.{b64(payload)}.imza-dogrulanmaz"


def test_codex_id_token_yalniz_email_cikar(tmp_path: Path):
    d = tmp_path / ".codex-c2"
    d.mkdir()
    (d / "auth.json").write_text(json.dumps({
        "OPENAI_API_KEY": TOKEN_TEXT,
        "tokens": {"id_token": _jwt({"email": "kod@example.com", "sub": "gizli-sub"}),
                   "access_token": TOKEN_TEXT, "refresh_token": TOKEN_TEXT},
    }), encoding="utf-8")
    email, usage = account_info.read_account_info(_acc("c2", "codex", {"CODEX_HOME": str(d)}), NOW, tmp_path)
    assert (email, usage) == ("kod@example.com", None)
    (d / "auth.json").write_text(json.dumps({"tokens": {"id_token": "bozuk.token"}}), encoding="utf-8")
    assert account_info.read_account_info(_acc("c2", "codex", {"CODEX_HOME": str(d)}), NOW, tmp_path)[0] is None


def test_account_list_token_ve_dosya_icerigi_sizmaz(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    # account.list gerçek saati kullanır: sıfırlanma saati geçmişte kalırsa yüzde 0 sayılır (P27: tarih bombası)
    far = "2099-01-01T00:00:00+00:00"
    _claude_json(home / ".claude.json", email="ana@example.com", resets=far)
    _claude_json(home / ".claude-h2" / ".claude.json", email="iki@example.com", five=99, resets=far)
    monkeypatch.setenv("USERPROFILE", str(home))
    root = tmp_path / "root"
    root.mkdir()
    write_term_toml(root)
    (root / "masa.local.toml").write_text(
        '[[accounts]]\nid = "ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n'
        '[[accounts]]\nid = "h2"\nlabel = "İki"\ntool = "claude"\norder = 2\n'
        f'[accounts.env]\nCLAUDE_CONFIG_DIR = "{(home / ".claude-h2").as_posix()}"\n', encoding="utf-8")
    cfg = config.load_config(root, 8770)
    client = TestClient(create_app(cfg, "tok"), base_url="http://127.0.0.1:8770")
    with client, client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost",
                                                                  "host": "127.0.0.1:8770"}) as ws:
        ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}})
        assert ws.receive_json()["ok"]
        ws.send_json({"v": 1, "id": "2", "cmd": "account.list", "data": {}})
        while (msg := ws.receive_json()).get("id") != "2":
            pass
    raw = json.dumps(msg)
    assert TOKEN_TEXT not in raw and "accountUuid" not in raw and "u-1" not in raw
    got = {a["id"]: (a["email"], a["usage"]["five_hour_pct"]) for a in msg["data"]["accounts"]}
    assert got == {"ana": ("ana@example.com", 7.0), "h2": ("iki@example.com", 99.0)}
    assert msg["data"]["switch"] == {"auto": False, "threshold_pct": 95, "caps": {}}


# --- otomatik geçiş seçimi: eşik, tavan, giriş, tümü dolu, döngü ---

def _u(pct: float | None) -> p.AccountUsage | None:
    return None if pct is None else p.AccountUsage(five_hour_pct=pct, weekly_pct=0, stale=False)


ACCS = (_acc("a"), _acc("b"), _acc("c"), _acc("x", "codex"))


def test_pick_sirali_uygun_hesap_ve_tavan():
    sw = AccountSwitchConfig(auto=True, threshold_pct=95, caps=(("b", 50),))
    usage = {"a": _u(96), "b": _u(60), "c": _u(10)}
    assert account_info.pick_account(ACCS, "claude", "a", usage=usage, logged_in={}, switch=sw, skip_start=True) == "c"
    assert account_info.pick_account(ACCS, "claude", "c", usage=usage, logged_in={}, switch=sw) == "c"


def test_pick_giris_yok_ve_veri_yok():
    sw = AccountSwitchConfig(auto=True)
    usage = {"a": _u(99), "b": None, "c": _u(1)}
    # b'de veri yok: dolu sayılmaz (uydurma yok) ama girişi kesin yoksa atlanır
    assert account_info.pick_account(ACCS, "claude", "a", usage=usage, logged_in={}, switch=sw, skip_start=True) == "b"
    assert account_info.pick_account(ACCS, "claude", "a", usage=usage, logged_in={"b": False}, switch=sw,
                                     skip_start=True) == "c"


def test_pick_tumu_dolu_tek_hesap_ve_dongu_yok():
    sw = AccountSwitchConfig(auto=True, threshold_pct=80)
    full = {"a": _u(90), "b": _u(85), "c": _u(81)}
    assert account_info.pick_account(ACCS, "claude", "a", usage=full, logged_in={}, switch=sw, skip_start=True) is None
    assert account_info.pick_account(ACCS, "codex", "x", usage={}, logged_in={}, switch=sw, skip_start=True) is None
    # zincirde denenmiş hesaplar dışlanır: a -> b -> c -> a döngüsü kurulmaz
    free = {"a": _u(1), "b": _u(1), "c": _u(1)}
    assert account_info.pick_account(ACCS, "claude", "c", usage=free, logged_in={}, switch=sw, skip_start=True,
                                     exclude={"a", "b"}) is None
    assert account_info.pick_account(ACCS, "claude", "yok", usage=free, logged_in={}, switch=sw) == "a"


def test_limit_for_esik_ve_tavanin_kucugu():
    sw = AccountSwitchConfig(threshold_pct=90, caps=(("a", 70), ("b", 99)))
    assert (sw.limit_for("a"), sw.limit_for("b"), sw.limit_for("c")) == (70, 90, 90)


# --- geçiş ayarı: masa.local.toml'da kalıcı, hesap blokları bozulmaz ---

LOCAL = ('# başlık\n\n[[accounts]]\nid = "a"\nlabel = "A"\ntool = "claude"\norder = 1\n\n'
         '[[accounts]]\nid = "b"\nlabel = "B"\ntool = "claude"\norder = 2\n[accounts.env]\nCLAUDE_CONFIG_DIR = "C:\\\\b"\n')


def test_set_switch_yazar_okur_ve_bloklari_korur(tmp_path: Path):
    write_term_toml(tmp_path)
    (tmp_path / "masa.local.toml").write_text(LOCAL, encoding="utf-8")
    accs, sw = accounts.set_switch(tmp_path, True, 90, {"b": 60, "bilinmeyen": 10})
    assert [a.id for a in accs] == ["a", "b"] and sw.auto and sw.threshold_pct == 90 and dict(sw.caps) == {"b": 60}
    accounts.set_switch(tmp_path, False, 80, {})  # ikinci yazım bölümü yineler, çoğaltmaz
    text = (tmp_path / "masa.local.toml").read_text(encoding="utf-8")
    assert text.count("[account_switch]") == 1 and "[account_switch.caps]" not in text
    cfg = config.load_config(tmp_path)
    assert cfg.account_switch == AccountSwitchConfig(auto=False, threshold_pct=80)
    assert [a.id for a in cfg.accounts] == ["a", "b"] and cfg.accounts[1].env["CLAUDE_CONFIG_DIR"] == "C:\\b"
    # sonra eklenen hesap da bölümle uyumlu
    accounts.rename_account(tmp_path, "b", "Bee")
    assert [a.label for a in config.load_config(tmp_path).accounts] == ["A", "Bee"]


def test_set_switch_sonraki_bolumun_yorumlarini_silmez(tmp_path: Path):
    write_term_toml(tmp_path)
    path = tmp_path / "masa.local.toml"
    path.write_text("[account_switch]\nauto = false\n[account_switch.caps]\n\"b\" = 60\n\n# iş hesabı: Deniz\n"
                    + LOCAL.removeprefix("# başlık\n\n") + "\n# en sondaki notum\n", encoding="utf-8")
    for auto in (True, False, True):
        accounts.set_switch(tmp_path, auto, 90, {"b": 60})
    text = path.read_text(encoding="utf-8")
    assert "# iş hesabı: Deniz\n[[accounts]]" in text and text.count("# en sondaki notum") == 1
    assert text.count("[account_switch]") == 1 and "\n\n\n" not in text
    # bölüm dosyanın sonundayken altına yazılan not da kalır
    path.write_text(text + "\n# sonradan eklenen not\n", encoding="utf-8")
    accounts.set_switch(tmp_path, False, 80, {})
    assert "# sonradan eklenen not" in path.read_text(encoding="utf-8")
    assert [a.id for a in config.load_config(tmp_path).accounts] == ["a", "b"]


def test_set_switch_gecersiz_esik_reddi_ve_bozuk_ayar_kapali(tmp_path: Path):
    write_term_toml(tmp_path)
    (tmp_path / "masa.local.toml").write_text(LOCAL, encoding="utf-8")
    with pytest.raises(ValueError):
        accounts.set_switch(tmp_path, True, 0, {})
    assert (tmp_path / "masa.local.toml").read_text(encoding="utf-8") == LOCAL
    (tmp_path / "masa.local.toml").write_text(LOCAL + "\n[account_switch]\nauto = \"evet\"\n", encoding="utf-8")
    assert config.load_config(tmp_path).account_switch.auto is False  # bozuk ayar = güvenli taraf


# --- yeniden adlandırma açık terminale yayılır ---

def test_rename_acik_terminal_etiketini_gunceller(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    write_term_toml(tmp_path)
    (tmp_path / "masa.local.toml").write_text(LOCAL, encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    client = TestClient(create_app(cfg, "tok"), base_url="http://127.0.0.1:8770")

    def call(ws, rid: str, cmd: str, data: dict, seen: list) -> dict:
        ws.send_json({"v": 1, "id": rid, "cmd": cmd, "data": data})
        while True:
            msg = ws.receive_json()
            if msg.get("id") == rid:
                return msg
            seen.append(msg)

    with client, client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost",
                                                                  "host": "127.0.0.1:8770"}) as ws:
        ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "tok", "protocol_version": 1}})
        assert ws.receive_json()["ok"]
        events: list = []
        opened = call(ws, "2", "terminal.open", {"profile": "pwsh", "account_id": "b"}, events)["data"]
        assert opened["account_label"] == "B"
        assert call(ws, "3", "account.rename", {"id": "b", "label": "Deniz"}, events)["ok"]
        snap = call(ws, "4", "snapshot", {}, events)["data"]
        call(ws, "5", "terminal.close", {"id": opened["id"], "force": True}, events)
    assert next(t for t in snap["terminals"] if t["id"] == opened["id"])["account_label"] == "Deniz"
    upd = [e for e in events if e.get("event") == "terminal.updated" and e["data"]["id"] == opened["id"]]
    assert upd and upd[-1]["data"]["account_label"] == "Deniz"
    assert any(e.get("event") == "accounts.changed" for e in events)


# --- ortam: ev dizinli hesapta miras dizin değişkeni temizlenir ---

def test_build_env_ev_dizinli_hesap_ve_masa_disi_ek_ortam(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "C:\\baska")
    env = profiles.build_env("t", "l", None, "u", account_id="ana", home_tool="claude",
                             extra_env={"MASA_RESUME_ID": "abc", "PATH": "kotu"})
    assert "CLAUDE_CONFIG_DIR" not in env and env["MASA_RESUME_ID"] == "abc" and env.get("PATH") != "kotu"
    env2 = profiles.build_env("t", "l", None, "u", account_env={"CLAUDE_CONFIG_DIR": "C:\\h2"}, account_id="h2")
    assert env2["CLAUDE_CONFIG_DIR"] == "C:\\h2" and "MASA_RESUME_ID" not in env2


# --- dar limit algılama ---

@pytest.mark.parametrize("text,hit", [
    ("You've hit your limit · resets 3am (Europe/Istanbul)", True),
    ("Claude usage limit reached. Your limit will reset at 5pm", True),
    ("5-hour limit reached ∙ resets 9pm", True),
    ("grep rate limit reached in logs: rate_limit_error 429", False),
    ("API rate limit exceeded, retrying", False),
])
def test_limit_algilayici_dar(text: str, hit: bool):
    det = profiles.RateLimitDetector()
    assert det.feed(f"\x1b[31m{text}\x1b[0m".encode()) is hit


def test_limit_algilayici_sifirlanir():
    det = profiles.RateLimitDetector()
    assert det.feed(b"You've hit your limit") is True
    assert det.feed(b"You've hit your limit") is False
    det.reset()
    assert det.feed(b"ok") is False and det.feed(b" You have reached your usage limit") is True


def test_surdurulen_oturumun_eski_limit_iletisi_sayilmaz():
    det = profiles.RateLimitDetector(muted=True)
    assert det.feed("You've hit your limit · resets 3pm".encode()) is False
    det.reset()  # kullanıcı ilk istemi yolladı
    assert det.feed(b"yeni yanit") is False
    assert det.feed("You've hit your limit · resets 5pm".encode()) is True


# --- oturum kopyası ---

def test_proje_klasor_adi():
    assert account_info.project_dir_name("C:\\Users\\kullanici\\code\\yonetim") == "C--Users-kullanici-code-yonetim"
    assert account_info.project_dir_name("C:\\Kod\\çğ masa") == "C--Kod----masa"


def test_oturum_kopyasi_ve_gecersiz_kimlik(tmp_path: Path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    sid = "3f2b8a1c-1111-2222-3333-444455556666"
    f = src / "projects" / "C--k-p" / f"{sid}.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text('{"x":1}\n', encoding="utf-8")
    assert account_info.copy_session(src, dst, "C:\\k\\p", sid) is True
    assert (dst / "projects" / "C--k-p" / f"{sid}.jsonl").read_text(encoding="utf-8") == '{"x":1}\n'
    assert account_info.copy_session(src, dst, "C:\\k\\p", sid) is True  # var olana dokunmaz
    assert account_info.copy_session(src, dst, "C:\\k\\p", "..\\..\\evil") is False
    assert account_info.copy_session(src, dst, "C:\\k\\p", "3f2b8a1c-0000-0000-0000-000000000000") is False


# --- ajan kaydı: idle dikkat değil, Desktop, Stop sonrası devam ---

def _send(reg: AgentRegistry, payload: dict, ts: int):
    ev = claude.to_event(payload, ts)
    assert ev is not None
    return reg.apply(ev)


def _hub() -> ControlHub:
    return ControlHub("t" * 32, {"127.0.0.1:8770"}, "0.1.0")


def test_surec_idle_dikkat_kaldirmaz_waiting_kaldirir():
    reg = AgentRegistry(_hub())
    reg.reconcile_processes([{"sessionId": "s-idle", "status": "idle", "pid": 1},
                             {"sessionId": "s-wait", "status": "waiting", "pid": 2}], ts=1000)
    att = {a.session_id for a in reg.attention()}
    assert att == {"s-wait"}


def test_desktop_oturumu_dikkat_istemez():
    reg = AgentRegistry(_hub())
    _send(reg, {"session_id": "d1", "hook_event_name": "UserPromptSubmit"}, 100)
    _send(reg, {"session_id": "d1", "hook_event_name": "PreToolUse", "tool_name": "mcp__ccd_turn__x",
                "tool_use_id": "u1"}, 110)
    _send(reg, {"session_id": "d1", "hook_event_name": "Stop"}, 120)
    a = next(x for x in reg.list() if x.session_id == "d1")
    assert a.desktop is True and a.attention is False and reg.attention() == []


def test_stop_sonrasi_gec_pretooluse_yok_sayilir_devam_eden_arac_tool_olur():
    reg = AgentRegistry(_hub())
    _send(reg, {"session_id": "s", "hook_event_name": "UserPromptSubmit"}, 100)
    _send(reg, {"session_id": "s", "hook_event_name": "Stop"}, 200)
    assert _send(reg, {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "Bash",
                       "tool_use_id": "geç"}, 300) is None
    got = _send(reg, {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "Bash",
                      "tool_use_id": "yeni"}, 200 + 5000)
    assert got is not None and got.state == "tool" and got.attention is False and reg.attention() == []


# --- pano ayrıştırıcı ---

PANO = """# Yönetim - devir
## Açık görevler
> **16.11 (şef):** alıntı satırı | tablo değil | x | y | z | çalışıyor |
| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |
|---|---|---|---|---|---|---|
| 2026-11-16 10:00 | [[Masa|masa]] | a \\| b ayrımı | yol | opus | çalışıyor | n |
| 2026-11-16 10:00 | Masa | biten | yol | opus | **bitti** + push | n |
| 2026-11-16 10:00 | Masa | iptal edilen | yol | opus | iptal | n |
| 2026-11-16 10:00 | Masa | birleşen | yol | opus | Birleşti (abc) | n |
| 2026-11-10 10:00 | Masa | eski çalışan | yol | opus | `çalışıyor` | n |
| 2026-11-16 10:00 | Masa | bekleyen | yol | opus | test bekliyor | n |
## Biten görevler
| 2026-11-01 | Eski | bitmiş | x | y | açık | z |
"""


def test_pano_yalniz_acik_gorevler_ve_hucre_ayirma():
    now = int(time.mktime((2026, 11, 16, 12, 0, 0, 0, 0, -1)) * 1000)
    tasks = parse_pano(PANO, now)
    assert [(t.project, t.title, t.status) for t in tasks] == [
        ("[[Masa|masa]]", "a | b ayrımı", "çalışıyor"),
        ("Masa", "eski çalışan", "bayat"),
        ("Masa", "bekleyen", "test bekliyor"),
    ]


def test_split_row_kacis_ve_wikilink():
    assert split_row("| a | [[x|y]] | c \\| d | e |") == ["a", "[[x|y]]", "c | d", "e"]


# --- denetim (P26 denetçi) ---

def test_derin_json_cokme_yaratmaz(tmp_path: Path):
    acc = _acc("a", env={"CLAUDE_CONFIG_DIR": str(tmp_path)})
    (tmp_path / ".claude.json").write_text("[" * 100_000, encoding="utf-8")
    assert account_info.read_account_info(acc, NOW) == (None, None)
    deep = "{\"a\":" * 50_000 + "1" + "}" * 50_000
    (tmp_path / ".claude.json").write_text(deep, encoding="utf-8")
    assert account_info.read_account_info(acc, NOW) == (None, None)


def test_oturum_kimligi_sonda_satir_sonu_kabul_edilmez(tmp_path: Path):
    assert account_info.copy_session(tmp_path / "s", tmp_path / "d", "C:\k", "3f2b8a1c-1111\n") is False


def test_oturum_kopyasi_geri_donuste_guncellenir_ayrisan_hedef_yedeklenir(tmp_path: Path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    sid = "3f2b8a1c-1111-2222-3333-444455556666"
    f = src / "projects" / "C--k-p" / f"{sid}.jsonl"
    g = dst / "projects" / "C--k-p" / f"{sid}.jsonl"
    f.parent.mkdir(parents=True)
    f.write_bytes(b'{"x":1}\n')
    assert account_info.copy_session(src, dst, "C:\k\p", sid)
    f.write_bytes(b'{"x":1}\n{"y":2}\n')  # kaynakta iş sürdü
    assert account_info.copy_session(src, dst, "C:\k\p", sid)
    assert g.read_bytes() == b'{"x":1}\n{"y":2}\n'  # eski kopya güncellendi
    # Eski terminal kapanırken yazılan üst veri satırı geçişi durdurmaz: iş güncel konuşmayla sürer, yedek gerekmez
    g.write_bytes(b'{"x":1}\n{"type":"last-prompt"}\n')
    assert account_info.copy_session(src, dst, "C:\k\p", sid)
    assert g.read_bytes() == f.read_bytes()
    assert not list(g.parent.glob("*yedek*"))
    # Hedefte gerçekten ayrı bir mesaj varsa güncellenir ama kaybolmaz
    ayri = b'{"x":1}\n{"type":"user","message":{"content":"eski pencerede"}}\n'
    g.write_bytes(ayri)
    assert account_info.copy_session(src, dst, "C:\k\p", sid)
    assert g.read_bytes() == f.read_bytes()
    assert [x.read_bytes() for x in g.parent.glob(f"{sid}.masa-yedek-*")] == [ayri]
    assert not list(g.parent.glob("*.tmp"))


def test_pano_durum_buyuk_harf_ve_tam_sozcuk():
    head = "## Açık görevler\n| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |\n|---|---|---|---|---|---|---|\n"
    rows = "".join(f"| 2026-11-16 | Masa | g{i} | y | m | {d} | |\n" for i, d in enumerate(
        ["BİTTİ", "İptal", "bitti (push)", "Tamamlanıyor", "ÇALIŞIYOR", "tamam değil", "TAMAM"]))
    got = {t.title: t.status for t in parse_pano(head + rows, now_ms=NOW)}
    assert set(got) == {"g3", "g4", "g5"}  # kapalılar atıldı; tamamlanıyor / çalışıyor / "tamam değil" açık
