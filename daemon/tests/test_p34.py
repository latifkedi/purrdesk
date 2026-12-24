"""P34: worktree görünümü + güvenli silme + başlatma şablonları. Yalnız geçici git depolarıyla çalışır; gerçek
masa deposunun worktree'lerine hiç dokunmaz."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import Screen
from masa_daemon import protocol as p
from masa_daemon.git import status as gs
from masa_daemon.git import worktrees as wt
from masa_daemon.templates import TemplateService, clean_text, parse_builtin
from masa_daemon.worktree_api import WorktreeService
from masa_daemon.ws_control import ControlError


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8")


def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def commit(repo: Path, name: str = "f.txt", text: str = "x", msg: str = "ilk") -> None:
    (repo / name).write_text(text, "utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path) -> Path:
    code = tmp_path / "code"
    r = code / "alfa"
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "master")
    (r / ".gitignore").write_text("node_modules\n.claude/\n", "utf-8")
    git(r, "add", ".gitignore")
    commit(r)
    return r


def add_wt(repo: Path, name: str, branch: str | None = None, detach: bool = False) -> Path:
    path = repo / ".claude" / "worktrees" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if detach:
        git(repo, "worktree", "add", "-q", "--detach", str(path))
    else:
        git(repo, "worktree", "add", "-q", "-b", branch or f"paket/{name}", str(path))
    return path


def by_branch(col, branch):
    return next(i for i in col.items if i.branch == branch)


# --- ayrıştırma ve liste ---

def test_parse_z_alanlar_kilit_ve_cıplak():
    text = ("worktree C:/a b/ş\0HEAD " + "a" * 40 + "\0branch refs/heads/paket/şef\0\0"
            "worktree C:/x\0HEAD " + "b" * 40 + "\0detached\0locked neden var\0prunable gitdir yok\0\0"
            "worktree C:/bare\0bare\0\0")
    a, b = wt.parse_z(text)
    assert (a.path, a.branch, a.detached, a.locked) == ("C:/a b/ş", "paket/şef", False, False)
    assert (b.branch, b.detached, b.locked, b.lock_reason, b.prunable) == (None, True, True, "neden var", True)


def test_liste_dal_degisen_son_commit_birlesme(repo):
    w = add_wt(repo, "p1")
    (w / "yeni.txt").write_text("k", "utf-8")  # izlenmeyen dosya = değişiklik
    col = wt.collect(repo)
    main, p1 = col.items
    assert main.is_main and main.branch == "master" and main.changed == 0
    assert p1.branch == "paket/p1" and p1.changed == 1 and p1.merged is True
    assert p1.commit.subject == "ilk" and len(p1.commit.hash) >= 7 and p1.commit.ts > 1_700_000_000_000
    assert col.main_ref == "refs/heads/master" and not col.truncated


def test_dal_turkce_ve_yolda_bosluk(repo):
    path = repo / "çalışma ağacı" / "şef yolu"
    git(repo, "worktree", "add", "-q", "-b", "paket/şef-ğüş", str(path))
    col = wt.collect(repo)
    it = by_branch(col, "paket/şef-ğüş")
    assert Path(it.path).resolve() == path.resolve() and it.changed == 0
    assert it.commit.subject == "ilk"


def test_ayrik_head_ve_kilitli_ve_eksik_klasor(repo):
    d = add_wt(repo, "ayrik", detach=True)
    k = add_wt(repo, "kilit")
    git(repo, "worktree", "lock", "--reason", "taşınabilir disk", str(k))
    e = add_wt(repo, "eksik")
    shutil.rmtree(e)
    col = wt.collect(repo)
    items = {Path(i.path).name: i for i in col.items}
    assert items["ayrik"].detached and items["ayrik"].branch is None and items["ayrik"].merged is None
    assert items["kilit"].locked and items["kilit"].lock_reason == "taşınabilir disk"
    assert items["eksik"].missing and items["eksik"].prunable and items["eksik"].changed is None
    reasons = {n: wt.blocked_reason(i, col.items, col.main_ref) for n, i in items.items()}
    assert reasons["ayrik"] == "Dal yok (ayrık HEAD)"
    assert reasons["kilit"].startswith("Kilitli")
    assert reasons["eksik"] == "Klasör diskte yok"
    assert d.exists()


def test_birlesmemis_ve_kirli_silinemez(repo):
    a = add_wt(repo, "a")
    commit(a, "g.txt", "1", "iş")  # master'da yok
    b = add_wt(repo, "b")
    (b / "kirli.txt").write_text("x", "utf-8")
    c = add_wt(repo, "c")
    col = wt.collect(repo)
    reason = {i.branch: wt.blocked_reason(i, col.items, col.main_ref) for i in col.items[1:]}
    assert reason["paket/a"] == "Ana dala birleşmemiş"
    assert reason["paket/b"] == "Değişiklik var (1)"
    assert reason["paket/c"] is None and c.exists()


def test_ana_klasor_asla_silinebilir_degil(repo):
    col = wt.collect(repo)
    assert wt.blocked_reason(col.items[0], col.items, col.main_ref) == "Ana klasör silinemez"
    # proje klasörü bir bağlı worktree olsa bile (listeyi onun içinden okuyoruz) ona dokunulmaz
    w = add_wt(repo, "w")
    col = wt.collect(w)
    assert col.items[0].is_main and Path(col.items[0].path).resolve() == repo.resolve()
    assert wt.blocked_reason(col.items[1], col.items, col.main_ref, project_root=w) == "Proje klasörünü içeriyor"


def test_ana_klasor_ayrik_head_ise_birlesme_belirlenemez(repo):
    w = add_wt(repo, "w")
    git(repo, "checkout", "-q", "--detach")
    col = wt.collect(repo)
    assert col.main_ref is None
    assert wt.blocked_reason(by_branch(col, "paket/w"), col.items, None) == "Ana klasör ayrık HEAD: birleşme belirlenemez"
    assert w.exists()


def test_kod_koku_disi_reddedilir(repo, tmp_path):
    w = add_wt(repo, "w")
    col = wt.collect(repo)
    it = by_branch(col, "paket/w")
    assert wt.blocked_reason(it, col.items, col.main_ref, code_root=tmp_path / "baska") == "Kod kökünün dışında"
    assert wt.blocked_reason(it, col.items, col.main_ref, code_root=tmp_path / "code") is None
    assert w.exists()


def test_50_arti_worktree_hizli_ve_sinirli(repo, monkeypatch):
    for i in range(52):
        add_wt(repo, f"d{i:02d}", detach=True)
    t0 = time.monotonic()
    col = wt.collect(repo)
    assert len(col.items) == 53 and not col.truncated
    assert time.monotonic() - t0 < 30
    monkeypatch.setattr(wt, "MAX_ITEMS", 5)
    col = wt.collect(repo)
    assert len(col.items) == 5 and col.truncated and col.items[0].is_main


def test_git_deposu_degil_none_git_yoksa_hata(tmp_path, monkeypatch):
    bos = tmp_path / "bos"
    bos.mkdir()
    assert wt.collect(bos) is None
    monkeypatch.setattr(gs, "GIT_CMD", ["git-yok-boyle-bir-komut"])
    with pytest.raises(gs.GitError):
        wt.collect(bos)


def test_git_zaman_asimi_bilinmiyor_der_ve_surec_agaci_oldurulur(repo, monkeypatch):
    uyku = "import time; time.sleep(30)"
    monkeypatch.setattr(gs, "GIT_CMD", [sys.executable, "-c", uyku, "--"])
    monkeypatch.setattr(gs, "TIMEOUT_S", 1)
    t0 = time.monotonic()
    assert wt._changed(str(repo)) is None
    assert time.monotonic() - t0 < 10


# --- silme ---

def make_service(repo: Path, terminals=None, code_root=None):
    terms = terminals or SimpleNamespace(terminals={}, locked_paths=set())
    cfg = SimpleNamespace(code_root=code_root or repo.parent)
    return WorktreeService(cfg, terms, lambda: {"alfa": repo}), terms


def run(coro):
    return asyncio.run(coro)


def wid(repo, branch):
    return by_branch(wt.collect(repo), branch).id


def test_silme_basarili_dal_da_gider(repo):
    w = add_wt(repo, "bitti")
    svc, terms = make_service(repo)
    out = run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid(repo, "paket/bitti"))))
    assert out.removed and out.branch_deleted
    assert not w.exists()
    assert git(repo, "branch", "--list", "paket/bitti").stdout.strip() == ""
    assert terms.locked_paths == set()  # kilit bırakılır


def test_uzun_silme_arayuzu_bekletmez_sonucu_yinelenen_istek_alir(repo, monkeypatch):
    """Büyük klasörde silme 10 saniyeyi geçince arayüz "Yanıt gelmedi" diyordu, oysa silme sürüyordu."""
    w = add_wt(repo, "uzun")
    svc, _ = make_service(repo)
    monkeypatch.setattr("masa_daemon.worktree_api.CREATE_WAIT_S", 0.01)
    gercek = wt.remove_worktree
    cagri = []

    def yavas(*a):
        cagri.append(a)
        time.sleep(0.4)
        return gercek(*a)

    monkeypatch.setattr(wt, "remove_worktree", yavas)

    async def go():
        prm = p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid(repo, "paket/uzun"))
        assert (await svc.remove(prm)).state == "running"
        while (r := await svc.remove(prm)).state == "running":
            await asyncio.sleep(0.05)
        return r

    out = run(go())
    assert out.state == "done" and out.removed and out.branch_deleted
    assert len(cagri) == 1 and not w.exists()


def test_silme_junction_hedefine_dokunmaz(repo, tmp_path):
    """ÇOK ÖNEMLİ: worktree içindeki ui\\node_modules junction'ı ana deponun içeriğini silmemeli."""
    w = add_wt(repo, "j")
    gercek = tmp_path / "ortak_node_modules"
    (gercek / "paket" / "alt").mkdir(parents=True)
    (gercek / "paket" / "alt" / "index.js").write_text("kalmali", "utf-8")
    (gercek / "kok.txt").write_text("kalmali", "utf-8")
    (w / "ui").mkdir()
    (w / "docs").mkdir()
    junction(w / "ui" / "node_modules", gercek)  # .gitignore'da: temiz sayılır
    junction(w / "docs" / "node_modules", gercek)
    svc, _ = make_service(repo)
    out = run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid(repo, "paket/j"))))
    assert out.removed and out.branch_deleted
    assert not w.exists()
    assert (gercek / "paket" / "alt" / "index.js").read_text("utf-8") == "kalmali"
    assert (gercek / "kok.txt").read_text("utf-8") == "kalmali"


def test_junction_ayirma_basarisiz_git_hatasinda_geri_konur(repo, tmp_path):
    w = add_wt(repo, "g")
    gercek = tmp_path / "hedef"
    gercek.mkdir()
    (gercek / "x.txt").write_text("k", "utf-8")
    (w / "ui").mkdir()
    junction(w / "ui" / "node_modules", gercek)
    (w / "kirli.txt").write_text("x", "utf-8")  # git --force olmadan reddeder
    with pytest.raises(gs.GitError):
        wt.remove_worktree(str(repo), str(w), "paket/g")
    assert os.path.isjunction(w / "ui" / "node_modules")  # geri kondu
    assert (gercek / "x.txt").read_text("utf-8") == "k"
    assert w.exists()


def test_find_links_baglantiya_inmez_ve_sinir_asiminda_reddeder(tmp_path, monkeypatch):
    hedef = tmp_path / "h"
    (hedef / "derin").mkdir(parents=True)
    kok = tmp_path / "k"
    (kok / "a" / "b").mkdir(parents=True)
    junction(kok / "a" / "b" / "ln", hedef)
    assert wt.find_links(str(kok)) == [str(kok / "a" / "b" / "ln")]
    # Derleme/bağımlılık klasöründeki bağlantı da bulunur; oradaki sınır silmeyi engellemez.
    (kok / "target" / "x" / ".git").mkdir(parents=True)
    junction(kok / "target" / "x" / ".git" / "ln2", hedef)
    assert set(wt.find_links(str(kok))) == {str(kok / "a" / "b" / "ln"), str(kok / "target" / "x" / ".git" / "ln2")}
    monkeypatch.setattr(wt, "MAX_WALK", 4)
    monkeypatch.setattr(wt, "DEEP_WALK", 0)
    assert wt.find_links(str(kok)) == [str(kok / "a" / "b" / "ln")]
    monkeypatch.setattr(wt, "MAX_WALK", 1)
    with pytest.raises(OSError):
        wt.find_links(str(kok))
    with pytest.raises(OSError):  # tarama bitmediyse silme başlamaz
        wt.remove_worktree(str(tmp_path), str(kok), "x")
    assert (hedef / "derin").exists()


def test_silme_reddi_kuralları(repo):
    a = add_wt(repo, "a")
    commit(a, "g.txt", "1", "iş")
    svc, terms = make_service(repo)
    main_id = wt.collect(repo).items[0].id

    def deneme(worktree_id):
        with pytest.raises(ControlError) as ei:
            run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=worktree_id)))
        return ei.value

    assert "Ana klasör" in deneme(main_id).message
    assert "birleşmemiş" in deneme(wid(repo, "paket/a")).message
    for ham in ("..\\..", "C:\\Windows", str(a), "yok", "a" * 12):  # yol enjeksiyonu: yalnız git kimliği
        e = deneme(ham)
        assert e.code == "not_found"
    with pytest.raises(ControlError) as ei:
        run(svc.remove(p.WorktreeRemoveParams(project_id="yok", worktree_id=main_id)))
    assert ei.value.code == "not_found"
    assert a.exists() and repo.exists()


def test_silme_terminal_varken_reddedilir_ve_en_icteki_sahiplenir(repo):
    a = add_wt(repo, "a")
    sub = a / "ui"
    sub.mkdir()
    canli = SimpleNamespace(id="t1", cwd=sub, session=SimpleNamespace(exited=False))
    kapali = SimpleNamespace(id="t2", cwd=a, session=SimpleNamespace(exited=True))
    anakl = SimpleNamespace(id="t3", cwd=repo, session=SimpleNamespace(exited=False))
    terms = SimpleNamespace(terminals={"t1": canli, "t2": kapali, "t3": anakl}, locked_paths=set())
    svc, _ = make_service(repo, terms)
    listed = run(svc.list(p.WorktreeListParams(project_id="alfa")))
    d = {Path(i.path).name: i for i in listed.items}
    assert d["a"].terminals == ["t1"] and d["alfa"].terminals == ["t3"]  # iç içe: ana klasör t1'i sahiplenmez
    assert d["a"].removable is False and d["a"].blocked_reason == "İçinde terminal çalışıyor"
    with pytest.raises(ControlError):
        run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=d["a"].id)))
    assert a.exists()
    canli.session.exited = True  # terminal çıkınca silinebilir
    assert run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=d["a"].id))).removed


def test_silerken_yol_kilitlenir_ve_hatada_da_birakilir(repo, monkeypatch):
    w = add_wt(repo, "k")
    svc, terms = make_service(repo)
    seen = []

    def sahte(main, path, branch):
        seen.append(set(terms.locked_paths))
        raise gs.GitError("kasıtlı")

    monkeypatch.setattr(wt, "remove_worktree", sahte)
    with pytest.raises(ControlError) as ei:
        run(svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid(repo, "paket/k"))))
    assert ei.value.code == "busy" and seen == [{wt.norm(Path(wt.collect(repo).items[1].path))}]
    assert terms.locked_paths == set() and w.exists()


def test_kilitli_yolda_terminal_acilmaz(tmp_path):
    from masa_daemon.config import load_config
    from masa_daemon.terminal.manager import TerminalManager
    from masa_daemon.ws_control import ControlHub

    (tmp_path / "vault").mkdir()
    (tmp_path / "code" / "alfa").mkdir(parents=True)
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n'
                                        '[profiles.pwsh]\ncommand = "pwsh"\n', "utf-8")
    cfg = load_config(tmp_path, 8770)
    m = TerminalManager(cfg, ControlHub("t", frozenset(), "x"))
    m.project_roots = lambda: {"alfa": tmp_path / "code" / "alfa"}
    assert run(m._cwd("alfa", None)) == (tmp_path / "code" / "alfa").resolve()
    m.locked_paths.add(wt.norm((tmp_path / "code" / "alfa").resolve()))
    with pytest.raises(ControlError) as ei:
        run(m._cwd("alfa", None))
    assert ei.value.code == "busy"


def test_kod_koku_disindaki_proje_listelenmez(repo, tmp_path):
    svc, _ = make_service(repo, code_root=tmp_path / "baska")
    with pytest.raises(ControlError) as ei:
        run(svc.list(p.WorktreeListParams(project_id="alfa")))
    assert ei.value.code == "forbidden_cwd"


def test_git_deposu_olmayan_proje_bolumu_gizlenir(tmp_path):
    bos = tmp_path / "code" / "bos"
    bos.mkdir(parents=True)
    svc = WorktreeService(SimpleNamespace(code_root=tmp_path / "code"),
                          SimpleNamespace(terminals={}, locked_paths=set()), lambda: {"bos": bos})
    out = run(svc.list(p.WorktreeListParams(project_id="bos")))
    assert out.available is False and out.items == []


def test_eszamanli_listeler_tek_tarama_paylasir_terminal_cifte_saymaz(repo, monkeypatch):
    add_wt(repo, "a")
    canli = SimpleNamespace(id="t1", cwd=repo, session=SimpleNamespace(exited=False))
    svc, _ = make_service(repo, SimpleNamespace(terminals={"t1": canli}, locked_paths=set()))
    n = []
    orig = wt.collect
    monkeypatch.setattr(wt, "collect", lambda r: (n.append(1), orig(r))[1])

    async def ikili():
        return await asyncio.gather(*(svc.list(p.WorktreeListParams(project_id="alfa")) for _ in range(5)))

    sonuc = run(ikili())
    assert len(n) == 1
    assert all(r.items[0].terminals == ["t1"] for r in sonuc)


# --- daemon ucu: okuma token'ı silemez, komutlar kayıtlı ---

def test_komutlar_kayitli_ve_okuma_tokeni_yetkisiz():
    from masa_daemon import auth

    for cmd in ("worktree.list", "worktree.remove", "template.list", "template.save", "template.delete",
                "template.launch"):
        assert cmd in p.COMMANDS and cmd not in auth.READ_COMMANDS


# --- şablonlar ---

PROFILES = {"claude-ilk": {"command": "pwsh", "args": ["-Command", "claude $env:MASA_FIRST_PROMPT"]},
            "pwsh": {"command": "pwsh", "args": ["-NoLogo"]}}


class FakeDb:
    def __init__(self):
        self.s = {}

    def settings(self):
        return json.loads(json.dumps(self.s))

    def set_setting(self, k, v):
        self.s[k] = json.loads(json.dumps(v))


def make_templates(tmp_path, raw=(), opened=None, projects=None):
    async def fake_open(params, extra_env=None):
        (opened if opened is not None else []).append((params, extra_env))
        return "TERMINAL"

    cfg = SimpleNamespace(profiles=PROFILES, templates=tuple(raw), chef_cwd=tmp_path / "yonetim")
    terms = SimpleNamespace(open=fake_open)
    return TemplateService(cfg, FakeDb(), terms, lambda: projects if projects is not None else {"alfa": tmp_path / "alfa"})


SEF = {"id": "sef-ac", "label": "Bu projede şef aç", "profile": "claude-ilk", "where": "project",
       "prompt": "{proje} şefi ol. {yonetim}/CLAUDE.md oku. {klasor}"}


def test_hazir_sablonlar_bozuklar_atlanir():
    out = parse_builtin([SEF, {"id": "BÜYÜK", "label": "x", "profile": "p", "where": "project"},
                         {"id": "x", "label": "", "profile": "p", "where": "project"},
                         {"id": "y", "label": "y", "profile": "p", "where": "baska"}, dict(SEF)])
    assert [t.id for t in out] == ["sef-ac"] and out[0].builtin


def test_masa_toml_hazir_sablonlari_gecerli():
    from masa_daemon.config import load_config

    cfg = load_config(Path(__file__).resolve().parents[2], 8770)
    items = parse_builtin(cfg.templates)
    assert {t.id for t in items} == {"sef-ac", "temiz-oturum", "projeyi-planla", "projeyi-incele", "plani-uygula"}
    roles = {t.id: t.role for t in items}
    assert roles["projeyi-planla"] == "plan" and roles["projeyi-incele"] == "incele" and roles["plani-uygula"] == "uygula"
    assert roles["sef-ac"] is None and roles["temiz-oturum"] is None
    for t in items:
        assert t.profile in cfg.profiles and t.where == "project"
        assert "MASA_FIRST_PROMPT" in " ".join(cfg.profiles[t.profile]["args"])


def test_clean_text_tek_satir_kontrol_ve_bidi_atilir():
    assert clean_text("a\r\nb\tc\x00d\u202ee\u2066f\x1b[31mg") == "a b cdef[31mg"
    assert "\n" not in clean_text("x\ny") and "\x00" not in clean_text("\x00")


def test_sablon_kaydet_sil_kalici(tmp_path):
    svc = make_templates(tmp_path, [SEF])
    out = run(svc.save(p.TemplateSaveParams(label=" Temiz\n", profile="claude-ilk", where="chief", prompt="/x\ny")))
    user = [t for t in out.items if not t.builtin]
    assert len(user) == 1 and user[0].label == "Temiz" and user[0].prompt == "/x y" and user[0].id.startswith("u-")
    assert svc.db.s["launch_templates"][0]["label"] == "Temiz"
    upd = run(svc.save(p.TemplateSaveParams(id=user[0].id, label="Yeni", profile="pwsh", where="project")))
    assert [t.label for t in upd.items if not t.builtin] == ["Yeni"]
    assert [t.id for t in run(svc.delete(p.TemplateDeleteParams(id=user[0].id))).items] == ["sef-ac"]


def test_sablon_kurallari(tmp_path):
    svc = make_templates(tmp_path, [SEF])

    def hata(coro):
        with pytest.raises(ControlError) as ei:
            run(coro)
        return ei.value.code

    assert hata(svc.save(p.TemplateSaveParams(id="sef-ac", label="x", profile="pwsh", where="project"))) == "bad_request"
    assert hata(svc.delete(p.TemplateDeleteParams(id="sef-ac"))) == "bad_request"
    assert hata(svc.delete(p.TemplateDeleteParams(id="yok"))) == "not_found"
    assert hata(svc.save(p.TemplateSaveParams(id="u-yok", label="x", profile="pwsh", where="project"))) == "not_found"
    assert hata(svc.save(p.TemplateSaveParams(label="x", profile="olmayan", where="project"))) == "forbidden_profile"
    assert hata(svc.save(p.TemplateSaveParams(label="x", profile="pwsh", where="project", prompt="merhaba"))) == "bad_request"
    assert hata(svc.save(p.TemplateSaveParams(label="\x00 \n", profile="pwsh", where="project"))) == "bad_request"
    for i in range(20):
        run(svc.save(p.TemplateSaveParams(label=f"s{i}", profile="pwsh", where="project")))
    assert hata(svc.save(p.TemplateSaveParams(label="21", profile="pwsh", where="project"))) == "limit_reached"


def test_bozuk_kayitli_sablon_atlanir_hazirla_cakisan_gizlenir(tmp_path):
    svc = make_templates(tmp_path, [SEF])
    svc.db.s["launch_templates"] = [{"id": "sef-ac", "label": "çakışan", "profile": "pwsh", "where": "project"},
                                    {"id": "ok-1", "label": "iyi", "profile": "pwsh", "where": "chief"},
                                    {"id": "Kötü Id", "label": "x"}, "metin", None]
    assert [t.id for t in svc.items()] == ["sef-ac", "ok-1"]
    assert svc.items()[0].label == "Bu projede şef aç"


def test_baslatma_proje_klasoru_ve_yer_tutucular(tmp_path):
    opened = []
    svc = make_templates(tmp_path, [SEF], opened)
    out = run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa", account_id="a1")))
    assert out == "TERMINAL"
    params, env = opened[0]
    assert (params.project_id, params.profile, params.account_id, params.worktree_id) == ("alfa", "claude-ilk", "a1", None)
    text = env["MASA_FIRST_PROMPT"]
    assert text.startswith("alfa şefi ol.") and str(tmp_path / "yonetim") in text and str(tmp_path / "alfa") in text
    assert "\n" not in text and "{" not in text


def test_baslatma_gizli_ve_worktree_secimini_tasir(tmp_path):
    opened = []
    svc = make_templates(tmp_path, [SEF], opened)
    agac = tmp_path / ".worktrees" / "alfa-dal"

    async def cwd(project_id, worktree_id):
        assert (project_id, worktree_id) == ("alfa", "w1")
        return agac

    svc.terminals._cwd = cwd
    run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa", worktree_id="w1", hidden=True)))
    params, env = opened[0]
    assert (params.worktree_id, params.hidden) == ("w1", True)
    text = env["MASA_FIRST_PROMPT"]
    assert text.startswith("alfa şefi ol.") and str(agac) in text  # ad projenin, klasör worktree'nin
    chief = run(svc.save(p.TemplateSaveParams(label="Şef", profile="pwsh", where="chief"))).items[-1]
    with pytest.raises(ControlError):
        run(svc.launch(p.TemplateLaunchParams(template_id=chief.id, worktree_id="w1")))


def test_yerlesik_sablonlar_iki_dilli_kullanici_sablonu_degismez(tmp_path):
    from masa_daemon.config import load_config

    cfg = load_config(Path(__file__).resolve().parents[2], 8770)
    items = {t.id: t for t in parse_builtin(cfg.templates)}
    assert items["sef-ac"].label_en == "Open chief in this project"
    assert items["projeyi-planla"].prompt_en and "{proje}" in items["projeyi-planla"].prompt_en

    opened = []
    tr_tpl = {**SEF, "label_en": "Open chief", "prompt_en": "{proje} chief. Read {yonetim}/CLAUDE.md."}
    svc = make_templates(tmp_path, [tr_tpl], opened)
    user = run(svc.save(p.TemplateSaveParams(label="Benim şablonum", profile="claude-ilk", where="project",
                                              prompt="kendi istemim"))).items[-1]
    assert user.label_en is None and user.prompt_en is None
    run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa", lang="en")))
    assert opened[-1][1]["MASA_FIRST_PROMPT"].startswith("alfa chief.")
    run(svc.launch(p.TemplateLaunchParams(template_id=user.id, project_id="alfa", lang="en")))
    assert opened[-1][1]["MASA_FIRST_PROMPT"] == "kendi istemim"
    run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa", lang="tr")))
    assert opened[-1][1]["MASA_FIRST_PROMPT"].startswith("alfa şefi ol.")


def test_baslatma_yanlis_klasorde_acmaz(tmp_path):
    opened = []
    svc = make_templates(tmp_path, [SEF], opened)
    chief = run(svc.save(p.TemplateSaveParams(label="Şef", profile="pwsh", where="chief"))).items[-1]

    def hata(params):
        with pytest.raises(ControlError) as ei:
            run(svc.launch(params))
        return ei.value.code

    assert hata(p.TemplateLaunchParams(template_id="sef-ac")) == "bad_request"  # proje şart
    assert hata(p.TemplateLaunchParams(template_id="sef-ac", project_id="bilinmeyen")) == "not_found"
    assert hata(p.TemplateLaunchParams(template_id=chief.id, project_id="alfa")) == "bad_request"  # şef projeyle açılmaz
    assert hata(p.TemplateLaunchParams(template_id="yok")) == "not_found"
    assert opened == []
    run(svc.launch(p.TemplateLaunchParams(template_id=chief.id)))
    assert opened[0][0].project_id is None and opened[0][1] is None


def test_gorunmeyen_proje_sablonla_acilmaz(tmp_path):
    svc = make_templates(tmp_path, [SEF], projects={})
    with pytest.raises(ControlError) as ei:
        run(svc.launch(p.TemplateLaunchParams(template_id="sef-ac", project_id="alfa")))
    assert ei.value.code == "not_found"


def test_profil_ozetinde_ilk_mesaj_destegi():
    from masa_daemon.wiring import profile_summaries

    ozet = {s.name: s.first_prompt for s in profile_summaries(PROFILES)}
    assert ozet == {"claude-ilk": True, "pwsh": False}


# --- uçtan uca: gerçek daemon, gerçek terminal ---

def test_uctan_uca_sablon_gercek_terminalde_ilk_mesaj_ve_klasor(tmp_path):
    from conftest import Live

    (tmp_path / "vault").mkdir()
    (tmp_path / "code" / "alfa").mkdir(parents=True)
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n'
        '[profiles.ilk]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile", "-NoExit", "-Command", '
        '"Write-Output (\'IL\'+\'K:\'+$env:MASA_FIRST_PROMPT); (Get-Location).Path"]\n'
        '[[templates]]\nid = "dene"\nlabel = "Dene"\nprofile = "ilk"\nwhere = "project"\n'
        'prompt = "merhaba {proje} bitti"\n', "utf-8")
    live = Live(tmp_path)
    try:
        alfa = tmp_path / "code" / "alfa"
        live.manager.project_roots = lambda: {"alfa": alfa}
        live.app.state.templates.roots = lambda: {"alfa": alfa}
        live.app.state.worktrees.roots = lambda: {"alfa": alfa}
        listed = live.call("template.list", {})
        assert listed["ok"] and [t["id"] for t in listed["data"]["items"]] == ["dene"]
        live.ctl.send(json.dumps({"v": 1, "id": "x1", "cmd": "template.launch", "data": {
            "template_id": "dene", "project_id": "alfa", "cwd": "C:\\Windows"}}))
        bad = json.loads(live.ctl.recv(timeout=10))
        assert bad["error"]["code"] == "bad_request"  # protokolde yol alanı yok (geçersiz istek)
        reply = live.call("template.launch", {"template_id": "dene", "project_id": "alfa"})
        assert reply["ok"], reply
        assert Path(reply["data"]["cwd"]).resolve() == alfa.resolve()
        scr: Screen = live.attach(reply["data"]["id"], cols=200)
        scr.until_text("ILK:merhaba alfa bitti", 30)
        scr.until_text(str(alfa.resolve()), 30)
        # worktree komutu da aynı daemon'da çalışır (git deposu olmayan proje: bölüm yok)
        wl = live.call("worktree.list", {"project_id": "alfa"})
        assert wl["ok"] and wl["data"]["available"] is False
        assert live.call("worktree.list", {"project_id": "../x"})["error"]["code"] == "not_found"
    finally:
        live.stop()


def _symlink_or_skip(link: Path, target: str) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("bu ortamda symlink oluşturulamıyor")


def test_izlenen_symlink_ayrilmaz_silme_reddedilince_kaybolmaz(repo):
    w = add_wt(repo, "s")
    _symlink_or_skip(w / "link", "f.txt")
    git(w, "add", "link")
    git(w, "commit", "-q", "-m", "link")
    (w / "kirli.txt").write_text("x", "utf-8")  # git --force olmadan reddeder
    with pytest.raises(gs.GitError):
        wt.remove_worktree(str(repo), str(w), "paket/s")
    assert os.path.islink(w / "link") and os.readlink(w / "link") == "f.txt"
    assert git(w, "status", "--porcelain").stdout.strip() == "?? kirli.txt"  # ' D link' yok


def test_izlenen_symlink_olan_temiz_worktree_silinir(repo):
    w = add_wt(repo, "t")
    _symlink_or_skip(w / "link", "f.txt")
    git(w, "add", "link")
    git(w, "commit", "-q", "-m", "link")
    out = wt.remove_worktree(str(repo), str(w), "paket/t")
    assert out.removed and not w.exists()
    assert (repo / "f.txt").read_text("utf-8") == "x"


def test_yok_sayilan_degerli_dosya_silmeyi_engeller_yeniden_uretilebilir_engellemez(repo):
    (repo / ".gitignore").write_text("node_modules\n.claude/\n.env\n", "utf-8")
    git(repo, "commit", "-q", "-am", "env yok say")
    w = add_wt(repo, "e")
    (w / ".env").write_text("SIR=1", "utf-8")
    (w / "node_modules" / "paket").mkdir(parents=True)
    (w / "node_modules" / "paket" / "i.js").write_text("x", "utf-8")
    assert wt.valuable_ignored(str(w)) == [".env"]
    with pytest.raises(gs.GitError, match=r"\.env"):
        wt.remove_worktree(str(repo), str(w), "paket/e")
    assert (w / ".env").read_text("utf-8") == "SIR=1"
    (w / ".env").unlink()
    assert wt.valuable_ignored(str(w)) == []
    out = wt.remove_worktree(str(repo), str(w), "paket/e")
    assert out.removed and not w.exists()


def test_izlenmeyen_dosyayi_gizleyen_depo_ayariyla_yeni_dosya_silinmez(repo):
    w = add_wt(repo, "gizli")
    git(repo, "config", "status.showUntrackedFiles", "no")  # git'in kendi denetimi de bu ayara uyar
    (w / "yeni iş.txt").write_text("commit'lenmedi", "utf-8")
    col = wt.collect(repo)
    item = by_branch(col, "paket/gizli")
    assert item.changed == 1 and wt.blocked_reason(item, col.items, col.main_ref) == "Değişiklik var (1)"
    with pytest.raises(gs.GitError):  # denetimden sonra yazılmış olsa da
        wt.remove_worktree(str(repo), str(w), "paket/gizli")
    assert (w / "yeni iş.txt").read_text("utf-8") == "commit'lenmedi"
