"""0.5.0 rol/izin şablonları: plan profilleri, role sözleşmesi, rol–profil uyumu, prompt güvenliği,
requires, sürdürme/geri yükleme ve şablon ezme kuralı."""

import asyncio
import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from masa_daemon import account_info, config, protocol as p, wiring
from masa_daemon.terminal import manager, profiles
from masa_daemon.templates import TemplateService, _prompt_mode, parse_builtin, supports_prompt
from masa_daemon.ws_control import ControlError

REPO = Path(__file__).resolve().parents[2]
RAW = tomllib.loads((REPO / "masa.toml").read_text(encoding="utf-8"))["profiles"]


def _run(coro):
    return asyncio.run(coro)


def test_masa_toml_rol_ve_ilk_profilleri_dogrulanmis_guvenli_bayraklarla():
    for name, call in (("claude-ilk", "& $cl.Source $s $env:MASA_FIRST_PROMPT"),
                       ("claude-plan-ilk", "& $cl.Source --permission-mode plan $s $env:MASA_FIRST_PROMPT"),
                       ("claude-duzenle-ilk", "& $cl.Source --permission-mode acceptEdits $s $env:MASA_FIRST_PROMPT"),
                       ("claude-plan-surdur", "& $cl.Source --permission-mode plan $s $env:MASA_FIRST_PROMPT")):
        spec = RAW[name]
        text = " ".join(spec["args"])
        assert spec["requires"] == "claude"
        assert "Get-Command claude.exe" in text and "Get-Command claude.ps1" in text
        assert "claude.cmd" not in text and "claude.bat" not in text
        assert call in text and "$s = '--'" in text and "MASA_FIRST_PROMPT" in text
    ag = RAW["agy-plan-ilk"]
    ag_text = " ".join(ag["args"])
    assert ag["requires"] == "agy" and "--mode plan --prompt-interactive $env:MASA_FIRST_PROMPT" in ag_text
    assert "Get-Command agy.exe" in ag_text and "Get-Command agy.ps1" in ag_text
    assert "agy.cmd" not in ag_text and "agy.bat" not in ag_text
    assert "--permission-mode plan --resume $env:MASA_RESUME_ID" in " ".join(RAW["claude-plan-surdur"]["args"])
    # uydurulmuş rol profili yok: OpenCode üst seviyede --agent yok, Codex kurulu değil
    assert "opencode-plan" not in RAW and not any("codex-plan" in k for k in RAW)


def test_rol_profilleri_arac_plan_modu_argv_ve_ozet():
    for name, tool, label, expected in (
        ("claude-plan-ilk", "claude", "Claude (plan)", "--permission-mode plan"),
        ("claude-plan-surdur", "claude", "Claude (plan, sürdür)", "--permission-mode plan"),
        ("agy-plan-ilk", "agy", "Antigravity (plan)", "--mode plan"),
    ):
        spec = RAW[name]
        assert profiles.profile_tool(name, spec) == tool
        assert profiles.env_tool(name, spec) == tool
        assert profiles.home_tool_for(name, spec, None) == tool
        assert profiles.plan_mode(spec) and supports_prompt(spec)
        assert manager.format_tool_label(name, spec) == {"claude": "Claude", "agy": "Antigravity"}[tool]
        argv = profiles.build_argv(spec)
        assert argv[0].lower().endswith("pwsh") or argv[0].lower().endswith("powershell.exe")
        assert expected in argv[-1] and "MASA_FIRST_PROMPT" in argv[-1]
        assert _prompt_mode(name, spec) == "quote"
        env = profiles.build_env("t", "l", "proje", "http://h", tool=tool, extra_env={"MASA_FIRST_PROMPT": "merhaba"})
        assert env["MASA_FIRST_PROMPT"] == "merhaba" and "merhaba" not in " ".join(argv)
    assert not profiles.plan_mode(RAW["claude-ilk"])
    assert not profiles.plan_mode(RAW["claude-surdur"])
    assert not profiles.plan_mode(RAW["pwsh"])


def test_prompt_kipi_tum_ilk_mesaj_profillerinde_en_az_quote():
    for name in ("claude-ilk", "claude-surdur", "claude-plan-ilk", "claude-plan-surdur", "agy-plan-ilk",
                 "opencode-ilk"):
        assert _prompt_mode(name, RAW[name]) == "quote"
    assert _prompt_mode("pwsh", RAW["pwsh"]) is None
    # .cmd shim hâlâ cmd kipi (tam tehlikeli küme)
    assert _prompt_mode("x", {"command": "pwsh", "args": ["-Command", "claude.cmd $env:MASA_FIRST_PROMPT"]}) == "cmd"
    assert _prompt_mode("opencode-plan", {"command": "cmd", "args": ["/c", "opencode $env:MASA_FIRST_PROMPT"]}) == "cmd"


def test_requires_gercek_masa_tomlde_claude_ve_agy_arar(monkeypatch):
    cfg = config.load_config(REPO, 8770)
    seen: list[str] = []

    def yok(cmd: str):
        seen.append(cmd)
        return None

    monkeypatch.setattr(wiring.shutil, "which", yok)
    out = {s.name: s for s in wiring.profile_summaries(cfg.profiles)}
    assert "claude" in seen and "agy" in seen
    for name in ("claude-ilk", "claude-plan-ilk", "claude-plan-surdur", "agy-plan-ilk", "opencode-ilk", "codex"):
        assert out[name].available is False, name
    assert out["claude-plan-ilk"].plan_mode and out["agy-plan-ilk"].plan_mode
    assert out["claude-plan-surdur"].plan_mode and not out["claude-ilk"].plan_mode
    assert out["claude-plan-ilk"].label == "Claude (plan)" and out["agy-plan-ilk"].label == "Antigravity (plan)"
    # yalnız claude PATH'te (claude.exe/.cmd) → claude profilleri açık, agy pasif
    monkeypatch.setattr(wiring.shutil, "which", lambda cmd: "C:/bin/claude.exe" if cmd == "claude" else None)
    out2 = {s.name: s for s in wiring.profile_summaries(cfg.profiles)}
    assert out2["claude-ilk"].available and out2["claude-plan-ilk"].available and out2["claude-plan-surdur"].available
    assert not out2["agy-plan-ilk"].available
    monkeypatch.setattr(wiring.shutil, "which", lambda cmd: "C:/bin/agy.cmd" if cmd == "agy" else None)
    out3 = {s.name: s for s in wiring.profile_summaries(cfg.profiles)}
    assert out3["agy-plan-ilk"].available and not out3["claude-plan-ilk"].available


class FakeDb:
    def __init__(self):
        self.s = {}

    def settings(self):
        return json.loads(json.dumps(self.s))

    def set_setting(self, k, v):
        self.s[k] = json.loads(json.dumps(v))


def make_svc(tmp_path, profiles_map=None, raw=(), opened=None):
    async def fake_open(params, extra_env=None):
        (opened if opened is not None else []).append((params, extra_env))
        return "TERMINAL"

    cfg = SimpleNamespace(profiles=profiles_map or RAW, templates=tuple(raw), chef_cwd=tmp_path / "yonetim")
    return TemplateService(cfg, FakeDb(), SimpleNamespace(open=fake_open), lambda: {"alfa": tmp_path / "alfa"})


def _err(coro):
    with pytest.raises(ControlError) as ei:
        _run(coro)
    return ei.value


def test_role_sozlesmesi_istege_bagli_ve_eski_kayitlari_kirmaz():
    t = p.LaunchTemplate(id="planla", label="Plan", profile="claude-plan-ilk", where="project", role="plan")
    assert t.role == "plan" and t.builtin is False
    old = p.LaunchTemplate.model_validate({"id": "eski", "label": "Eski", "profile": "claude", "where": "chief"})
    assert old.role is None
    for bad in ("yaz", "PLAN", "", 1, True):
        with pytest.raises(ValidationError):
            p.LaunchTemplate(id="x", label="X", profile="claude", where="project", role=bad)
        with pytest.raises(ValidationError):
            p.TemplateSaveParams(label="X", profile="claude", where="project", role=bad)
    assert p.TemplateSaveParams(label="X", profile="claude", where="project").role is None


def test_hazir_sablonlarda_gecersiz_rol_atlanir():
    good = {"id": "planla", "label": "Planla", "profile": "claude-plan-ilk", "where": "project", "role": "plan"}
    bad = {"id": "bozuk", "label": "Bozuk", "profile": "claude-plan-ilk", "where": "project", "role": "yaz"}
    out = parse_builtin([good, bad])
    assert [t.id for t in out] == ["planla"] and out[0].role == "plan"


def test_kullanici_sablonu_rol_kaydet_guncelle_sil(tmp_path):
    svc = make_svc(tmp_path)
    out = _run(svc.save(p.TemplateSaveParams(label="Planla", profile="claude-plan-ilk", where="project",
                                             prompt="salt-okunur plan", role="plan")))
    user = next(t for t in out.items if t.id.startswith("u-"))
    assert user.role == "plan" and user.prompt == "salt-okunur plan"
    assert svc.db.s["launch_templates"][0]["role"] == "plan"
    upd = _run(svc.save(p.TemplateSaveParams(id=user.id, label="İncele", profile="agy-plan-ilk", where="chief",
                                             prompt="incele", role="incele")))
    changed = next(t for t in upd.items if t.id == user.id)
    assert changed.role == "incele" and changed.where == "chief"
    svc.db.s["launch_templates"] = [{"id": "u-eski", "label": "Eski", "profile": "claude-ilk", "where": "project"}]
    assert svc.items()[-1].role is None
    svc.db.s["launch_templates"] = [{"id": user.id, "label": "İncele", "profile": "agy-plan-ilk", "where": "chief"}]
    rest = _run(svc.delete(p.TemplateDeleteParams(id=user.id)))
    assert all(t.id != user.id for t in rest.items)


@pytest.mark.parametrize("role", ["plan", "incele"])
def test_rol_profil_uyumu_plan_rolu_tam_yetkili_profille_reddedilir(tmp_path, role):
    svc = make_svc(tmp_path)
    for prof in ("claude-ilk", "pwsh", "claude-surdur", "claude", "codex"):
        e = _err(svc.save(p.TemplateSaveParams(label="Sahte Plan", profile=prof, where="project", prompt="test", role=role)))
        assert e.code == "bad_request", prof
    for prof in ("claude-plan-ilk", "claude-plan-surdur", "agy-plan-ilk"):
        _run(svc.save(p.TemplateSaveParams(label=f"ok-{prof}", profile=prof, where="project", prompt="oku", role=role)))
    # uygula ve rolsüz şablonlar tam yetkili profille serbest
    _run(svc.save(p.TemplateSaveParams(label="Uygula", profile="claude-ilk", where="project", prompt="yap", role="uygula")))
    _run(svc.save(p.TemplateSaveParams(label="Rolsüz", profile="pwsh", where="chief")))
    # elle/sahte masa.toml kaydı launch'ta da reddedilir
    raw = [{"id": "sahte", "label": "Sahte", "profile": "claude-ilk", "where": "project", "role": "plan", "prompt": ""}]
    opened = []
    svc2 = make_svc(tmp_path, raw=raw, opened=opened)
    assert _err(svc2.launch(p.TemplateLaunchParams(template_id="sahte", project_id="alfa"))).code == "bad_request"
    assert opened == []
    # mevcut hazır şablonların profilleri rolüyle uyumlu
    cfg = config.load_config(REPO, 8770)
    for t in parse_builtin(cfg.templates):
        if t.role in ("plan", "incele"):
            assert profiles.plan_mode(cfg.profiles[t.profile]), t.id


def test_rol_sablonu_render_ve_baslatma_degismez(tmp_path):
    opened = []
    tpl = {"id": "planla", "label": "Planla", "profile": "claude-plan-ilk", "where": "project", "role": "plan",
           "prompt": "{proje} planla, {klasor} ve {yonetim} oku"}
    svc = make_svc(tmp_path, raw=[tpl], opened=opened)
    _run(svc.launch(p.TemplateLaunchParams(template_id="planla", project_id="alfa")))
    params, env = opened[0]
    assert params.profile == "claude-plan-ilk" and params.project_id == "alfa"
    text = env["MASA_FIRST_PROMPT"]
    assert text.startswith("alfa planla,") and str(tmp_path / "alfa") in text and str(tmp_path / "yonetim") in text
    assert "\n" not in text and "{" not in text


@pytest.mark.parametrize("name", ["claude-ilk", "claude-plan-ilk", "agy-plan-ilk", "claude-surdur", "claude-plan-surdur"])
def test_rol_profillerinde_tireyle_baslayan_istem_ve_cift_tirnak_reddedilir(tmp_path, name):
    svc = make_svc(tmp_path, profiles_map=RAW)
    for bad in ("-p", "--dangerously-skip-permissions foo", "-"):
        assert _err(svc.save(p.TemplateSaveParams(label="x", profile=name, where="project", prompt=bad))).code == "bad_request"
    # B1 PoC'ları: gömülü çift tırnakla bayrak/alt-komut aşımı (PowerShell 5.1, .cmd shim, .exe hepsi)
    for poc in ('merhaba " --version " son', 'merhaba " --permission-mode invalid_mode_test " son',
                'agy " --invalid-audit-flag " son', 'x "mcp"'):
        assert _err(svc.save(p.TemplateSaveParams(label="x", profile=name, where="project", prompt=poc))).code == "bad_request"
    opened = []
    raw = [{"id": "planla", "label": "P", "profile": name, "where": "project", "role": "plan" if "plan" in name else None,
            "prompt": "{proje} planla"}]
    svc2 = make_svc(tmp_path, profiles_map=RAW, raw=raw, opened=opened)
    svc2.roots = lambda: {"alfa": tmp_path / "--dangerously-skip-permissions"}
    assert _err(svc2.launch(p.TemplateLaunchParams(template_id="planla", project_id="alfa"))).code == "bad_request"
    assert opened == []


def test_mesru_turkce_istemler_kabul_edilir_ve_alt_komut_olmaz(tmp_path):
    svc = make_svc(tmp_path)
    legit = "Türkçe: %20 indirim <x> ve >y, `kod`, a -> b, 5 & 6 | 7, bütçe $500, kullanıcı %USERNAME%"
    for name in ("claude-ilk", "claude-plan-ilk", "agy-plan-ilk"):
        out = _run(svc.save(p.TemplateSaveParams(label="Test", profile=name, where="project", prompt=legit)))
        user = next(t for t in out.items if t.id.startswith("u-"))
        assert user.prompt == legit and '"' not in user.prompt
    for sub in ("mcp", "doctor", "update", "auth"):
        _run(svc.save(p.TemplateSaveParams(label="Alt", profile="claude-plan-ilk", where="project", prompt=sub)))
    # tek satır: yeni satır boşluğa döner, kontrol/bidi atılır
    out = _run(svc.save(p.TemplateSaveParams(label="Plan\n\x00", profile="claude-plan-ilk", where="project",
                                             prompt="satır1\r\nsatır2\x00\u202eevi\u2066")))
    t = next(x for x in out.items if x.label == "Plan")
    assert t.prompt == "satır1 satır2evi" and "\n" not in t.prompt


def test_cmd_shim_tehlikeli_kume_ve_quote_kipi(tmp_path):
    spec_cmd = {"command": "pwsh", "args": ["-Command", "claude.cmd $env:MASA_FIRST_PROMPT"]}
    svc = make_svc(tmp_path, profiles_map={**RAW, "cmd-ilk": spec_cmd})
    for bad in ('"', "%", "&", "|", "<", ">", "`", "$(", "%USERNAME%", 'x " --version " son'):
        assert _err(svc.save(p.TemplateSaveParams(label="x", profile="cmd-ilk", where="project", prompt=f"a{bad}b"))).code == "bad_request"
    # opencode quote kipi: yalnız çift tırnak reddedilir
    for bad in ('a"b', '"'):
        assert _err(svc.save(p.TemplateSaveParams(label="x", profile="opencode-ilk", where="project", prompt=bad))).code == "bad_request"
    _run(svc.save(p.TemplateSaveParams(label="ok", profile="opencode-ilk", where="project", prompt="a & b $(x) % y")))


def test_claude_ve_agy_profil_komutu_pwsh_ile_bayrak_ve_alt_komut_tasimaz(tmp_path):
    pwsh = shutil.which("pwsh")
    assert pwsh, "pwsh gerekli"
    fake = tmp_path / "fakebin"
    fake.mkdir()
    body = "$args | ForEach-Object { 'ARG:[' + $_ + ']' }"
    for exe in ("claude.ps1", "agy.ps1"):
        (fake / exe).write_text(body, encoding="utf-8-sig")
    env = dict(os.environ)
    env["PATH"] = f"{fake};{os.environ.get('SystemRoot', 'C:/Windows')}\\System32"
    env["MASA_RESUME_ID"] = ""
    prompt = "mcp & %20 %USERNAME% <x> `y` $500 a -> b"
    env["MASA_FIRST_PROMPT"] = prompt
    for name, expected in (
        ("claude-ilk", ["ARG:[--]", f"ARG:[{prompt}]"]),
        ("claude-plan-ilk", ["ARG:[--permission-mode]", "ARG:[plan]", "ARG:[--]", f"ARG:[{prompt}]"]),
        ("claude-duzenle-ilk", ["ARG:[--permission-mode]", "ARG:[acceptEdits]", "ARG:[--]", f"ARG:[{prompt}]"]),
        ("agy-plan-ilk", ["ARG:[--mode]", "ARG:[plan]", "ARG:[--prompt-interactive]", f"ARG:[{prompt}]"]),
    ):
        cmd = RAW[name]["args"][-1]
        r = subprocess.run([pwsh, "-NoLogo", "-NoProfile", "-Command", cmd], env=env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=30)
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        assert lines == expected, (name, r.returncode, r.stdout, r.stderr)


def test_rol_profili_olmayan_sablon_kaydedilemez(tmp_path):
    svc = make_svc(tmp_path, profiles_map=RAW)
    assert _err(svc.save(p.TemplateSaveParams(label="x", profile="yok-plan", where="project"))).code == "forbidden_profile"
    assert _err(svc.launch(p.TemplateLaunchParams(template_id="yok"))).code == "not_found"


def test_masa_local_sablonlari_hazir_listeyi_ezmeye_devam_eder(tmp_path):
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        '[profiles.claude-plan-ilk]\ncommand = "pwsh"\nargs = ["-Command", "x --permission-mode plan $env:MASA_FIRST_PROMPT"]\n'
        '[[templates]]\nid = "hazir"\nlabel = "Hazır"\nprofile = "claude-plan-ilk"\nwhere = "project"\nrole = "plan"\nprompt = "a"\n',
        encoding="utf-8")
    (tmp_path / "vault").mkdir()
    (tmp_path / "code").mkdir()
    (tmp_path / "masa.local.toml").write_text(
        '[[templates]]\nid = "yerel"\nlabel = "Yerel"\nprofile = "claude-plan-ilk"\nwhere = "chief"\nrole = "incele"\nprompt = "b"\n',
        encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    items = parse_builtin(cfg.templates)
    assert [(t.id, t.where, t.role) for t in items] == [("yerel", "chief", "incele")]


def test_masa_toml_rol_sablonlari_tutarlı():
    cfg = config.load_config(REPO, 8770)
    items = {t.id: t for t in parse_builtin(cfg.templates)}
    assert items["projeyi-planla"].profile == "claude-plan-ilk" and items["projeyi-planla"].role == "plan"
    assert items["projeyi-incele"].profile == "agy-plan-ilk" and items["projeyi-incele"].role == "incele"
    assert items["plani-uygula"].profile == "claude-ilk" and items["plani-uygula"].role == "uygula"
    for t in items.values():
        assert supports_prompt(cfg.profiles[t.profile]) and t.prompt


class _Hub:
    def __init__(self):
        self.events: list = []
        self.shutdown_hooks: list = []

    def publish(self, event, data):
        self.events.append((event, data))

    def register(self, *_a):
        pass

    def register_snapshot(self, *_a):
        pass


class _Session:
    def __init__(self):
        self.exited, self.exit_code, self.last_activity_at, self.written = False, None, 0, []

    async def write(self, text):
        self.written.append(text)


def _mgr(tmp_path, profiles_map, accounts=(), monkeypatch=None):
    cfg = SimpleNamespace(
        profiles=profiles_map, templates=(), accounts=accounts, max_terminals=8, max_exited=8, host="127.0.0.1",
        port=1, vault_root=tmp_path, chef_cwd=tmp_path, code_root=tmp_path, chef_dir=tmp_path,
    )
    m = manager.TerminalManager(cfg, _Hub())
    m.home = tmp_path / "home"
    started: list = []

    async def fake_start(params, _profile, cwd, _acc, extra_env=None):
        started.append((params.profile, dict(extra_env or {})))
        term = manager.Terminal("t-new", "l-new", params.project_id, params.profile, cwd, _Session())  # type: ignore[arg-type]
        m.terminals[term.id] = term
        return term.model()

    m._start = fake_start  # type: ignore[method-assign]
    return m, started


def test_baska_hesapta_surdurulen_terminal_kullanicinin_verdigi_adi_tasir(tmp_path, monkeypatch):
    async def go():
        accs = (SimpleNamespace(id="a", tool="claude", env={}), SimpleNamespace(id="b", tool="claude", env={}))
        m, _started = _mgr(tmp_path, dict(RAW), accounts=accs)
        src = manager.Terminal("t1", "l1", None, "claude", tmp_path, _Session(), account_id="a")  # type: ignore[arg-type]
        src.last_session_id = "3f2b8a1c-0000-0000-0000-000000000000"
        m.terminals["t1"] = src
        monkeypatch.setattr(account_info, "copy_session", lambda *a, **k: True)
        await m.rename(p.TerminalRenameParams(id="t1", title="Ödeme servisi"))
        yeni = await m.continue_(p.TerminalContinueParams(id="t1", account_id="b"))
        assert (yeni.title, yeni.user_title) == ("Ödeme servisi", "Ödeme servisi")
        term = m.terminals[yeni.id]
        assert term.user_renamed and not m._can_auto_title(term)  # oturum başlığı kullanıcının adını ezmez

    asyncio.run(go())


def test_plan_oturumu_geri_yuklemede_ve_surdurmede_plan_modunda_kalir(tmp_path, monkeypatch):
    async def go():
        m, started = _mgr(tmp_path, dict(RAW))
        sid = "3f2b8a1c-0000-0000-0000-000000000000"
        # resume_sid ile geri yükleme → claude-plan-surdur, claude-surdur'a yükselmez
        item = p.RestoreItem(key="k1", profile="claude-plan-ilk", title="Plan", cwd=str(tmp_path), resume=True)
        await m.open_restored(item, sid)
        assert started[-1] == ("claude-plan-surdur", {"MASA_RESUME_ID": sid})
        # sid yoksa plan profili plan modunda kalır (claude'a dönmez)
        item2 = p.RestoreItem(key="k2", profile="claude-plan-surdur", title="Plan", cwd=str(tmp_path), resume=False)
        await m.open_restored(item2, None)
        assert started[-1][0] in ("claude-plan-surdur", "claude-plan-ilk")
        # claude-plan-surdur yoksa bile claude-surdur'a yükselmez
        m2, started2 = _mgr(tmp_path, {k: v for k, v in RAW.items() if k != "claude-plan-surdur"})
        await m2.open_restored(item, sid)
        assert started2[-1][0] == "claude-plan-ilk" and "MASA_RESUME_ID" not in started2[-1][1]

        # terminal.continue: plan profili claude-plan-surdur'a gider, tam yetkili claude-surdur'a değil
        accs = (SimpleNamespace(id="a", tool="claude", env={}), SimpleNamespace(id="b", tool="claude", env={}))
        m3, started3 = _mgr(tmp_path, dict(RAW), accounts=accs)
        src = manager.Terminal("t1", "l1", None, "claude-plan-ilk", tmp_path, _Session(), account_id="a")  # type: ignore[arg-type]
        src.last_session_id = sid
        m3.terminals["t1"] = src
        monkeypatch.setattr(account_info, "copy_session", lambda *a, **k: True)
        yeni = await m3.continue_(p.TerminalContinueParams(id="t1", account_id="b"))
        assert started3[-1] == ("claude-plan-surdur", {"MASA_RESUME_ID": sid})
        assert m3.terminals[yeni.id].last_session_id == sid  # hook beklenmez: güven sorusu sırasında kapanınca da geri gelir
        # oturum kopyalanamazsa devir mesajı plan modunda açılır
        src.last_session_id = None
        await m3.continue_(p.TerminalContinueParams(id="t1", account_id="b"))
        assert started3[-1][0] == "claude-plan-surdur" and "MASA_FIRST_PROMPT" in started3[-1][1]

    asyncio.run(go())
