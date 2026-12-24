"""`worktree.merge`: gerçek geçici git depolarıyla. Ret durumlarında ana klasör, dal ve worktree olduğu gibi kalmalı."""

import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import auth
from masa_daemon import protocol as p
from masa_daemon.git import worktree_merge as wm
from masa_daemon.worktree_api import WorktreeService
from masa_daemon.ws_control import ControlError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git yok")


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8")


def commit(repo: Path, name="f.txt", text="x\n", msg="ilk") -> None:
    (repo / name).write_text(text, "utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path) -> Path:
    r = tmp_path / "code" / "alfa proje çö"
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "master")
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        git(r, "config", k, v)
    commit(r)
    return r


@pytest.fixture
def dal(repo) -> Path:
    path = repo.parent / ".worktrees" / "is"
    git(repo, "worktree", "add", "-q", "-b", "is/bir", str(path))
    return path


def svc_for(repo: Path, code_root=None) -> WorktreeService:
    terms = SimpleNamespace(terminals={}, locked_paths=set())
    return WorktreeService(SimpleNamespace(code_root=code_root or repo.parent), terms, lambda: {"alfa": repo})


def merge(repo: Path, base="master", branch="is/bir", svc=None, direction="into_base") -> p.WorktreeMergeResult:
    svc = svc or svc_for(repo)

    async def go():
        items = (await svc.list(p.WorktreeListParams(project_id="alfa"))).items
        wid = next(i.id for i in items if i.branch == branch or (branch is None and i.detached))
        prm = p.WorktreeMergeParams(project_id="alfa", worktree_id=wid, base=base, direction=direction)
        while (r := await svc.merge(prm)).state == "running":
            await asyncio.sleep(0.05)
        return r
    return asyncio.run(go())


def head(repo: Path, ref="HEAD") -> str:
    return git(repo, "rev-parse", ref).stdout.strip()


def temiz(repo: Path) -> bool:
    return not git(repo, "status", "--porcelain").stdout.strip() and not (repo / ".git" / "MERGE_HEAD").exists()


def test_ileri_sarma_ve_birlesme_commiti_sonra_worktree_silinebilir(repo, dal):
    commit(dal, "a.txt", msg="a")
    commit(dal, "b.txt", msg="b")
    r = merge(repo)
    assert (r.state, r.commits) == ("done", 2)
    assert (repo / "b.txt").exists() and temiz(repo)
    commit(repo, "ana.txt", msg="ana ilerledi")
    commit(dal, "c.txt", msg="c")
    assert merge(repo).commits == 1
    assert git(repo, "log", "-1", "--format=%s").stdout.strip() == "Merge branch 'is/bir'"
    assert git(repo, "merge-base", "--is-ancestor", "is/bir", "master", check=False).returncode == 0
    assert merge(repo).reason == "nothing"
    items = asyncio.run(svc_for(repo).list(p.WorktreeListParams(project_id="alfa"))).items
    assert next(i for i in items if i.branch == "is/bir").removable


@pytest.mark.parametrize("onizleme", [True, False])
def test_cakisma_dosyalari_soyler_ve_ana_klasor_degismez(repo, dal, monkeypatch, onizleme):
    commit(repo, "f.txt", "ana\n", "ana")
    commit(dal, "f.txt", "dal\n", "dal")
    if not onizleme:  # git 2.38 öncesi: çakışma ancak birleştirirken görülür, geri alınır
        monkeypatch.setattr(wm, "_conflicts", lambda *_a: None)
    once = head(repo)
    r = merge(repo)
    assert (r.state, r.reason, r.files) == ("refused", "conflict", ["f.txt"])
    assert head(repo) == once and temiz(repo)
    assert (repo / "f.txt").read_text("utf-8") == "ana\n"


def test_ana_dali_worktreeye_alma(repo, dal):
    commit(dal, "a.txt", msg="a")
    commit(repo, "ana.txt", msg="ana")
    (repo / "f.txt").write_text("ana klasörde yarım iş\n", "utf-8")  # kaynak dal: klasörünün kirli olması engel değil
    once = head(repo)
    r = merge(repo, direction="from_base")
    assert (r.state, r.commits) == ("done", 1)
    assert (dal / "ana.txt").exists() and temiz(dal) and head(repo) == once
    assert (repo / "f.txt").read_text("utf-8") == "ana klasörde yarım iş\n"
    assert git(dal, "log", "-1", "--format=%s").stdout.strip() == "Merge branch 'master' into is/bir"
    assert merge(repo, direction="from_base").reason == "nothing"
    git(repo, "commit", "-qam", "f")
    (dal / "f.txt").write_text("ajanın yarım işi\n", "utf-8")
    assert merge(repo, direction="from_base").reason == "main_dirty"
    git(dal, "commit", "-qam", "dal f")
    tip = head(dal)
    r = merge(repo, direction="from_base")
    assert (r.reason, r.files) == ("conflict", ["f.txt"])
    assert head(dal) == tip and temiz(dal)


def test_kirli_taraf_baslatmaz_izlenmeyen_dosya_engel_degil(repo, dal):
    commit(dal, "a.txt", msg="a")
    (repo / "f.txt").write_text("yarım iş\n", "utf-8")
    assert merge(repo).reason == "main_dirty"
    assert (repo / "f.txt").read_text("utf-8") == "yarım iş\n"
    git(repo, "checkout", "--", "f.txt")
    (dal / "yeni.txt").write_text("n", "utf-8")
    assert merge(repo).reason == "dirty"
    (dal / "yeni.txt").unlink()
    (repo / "a.txt").write_text("benim notum", "utf-8")  # izlenmeyen; birleştirme üstüne yazacaktı
    r = merge(repo)
    assert (r.reason, r.files) == ("overwrite", ["a.txt"]) and (repo / "a.txt").read_text("utf-8") == "benim notum"
    (repo / "a.txt").rename(repo / "baska.txt")
    assert merge(repo).state == "done"


def test_kullanicinin_yarim_birlestirmesine_dokunmaz(repo, dal):
    commit(dal, "a.txt", msg="a")
    git(repo, "checkout", "-q", "-b", "diger")
    commit(repo, "f.txt", "diger\n", "diger")
    git(repo, "checkout", "-q", "master")
    commit(repo, "f.txt", "ana\n", "ana")
    git(repo, "merge", "diger", check=False)
    assert (repo / ".git" / "MERGE_HEAD").exists()
    assert merge(repo).reason == "main_busy"
    assert (repo / ".git" / "MERGE_HEAD").exists()


def test_kanca_reddederse_geri_alinir(repo, dal):
    commit(repo, "ana.txt", msg="ana")
    commit(dal, "a.txt", msg="a")
    kanca = repo / ".git" / "hooks" / "commit-msg"
    kanca.parent.mkdir(exist_ok=True)
    kanca.write_text("#!/bin/sh\necho kural disi >&2\nexit 1\n", "utf-8", newline="\n")
    kanca.chmod(0o755)
    once = head(repo)
    r = merge(repo)
    assert r.reason == "failed" and head(repo) == once and temiz(repo)


@pytest.mark.parametrize("ana_ilerledi", [True, False])
@pytest.mark.parametrize("onizleme", [True, False])
def test_yok_sayilan_dosyanin_ustune_yazmaz(repo, dal, monkeypatch, ana_ilerledi, onizleme):
    commit(repo, ".gitignore", ".env\nyerel/\n", "yok say")
    git(dal, "merge", "-q", "master")
    (dal / ".env").write_text("dalın\n", "utf-8")
    (dal / "yerel").write_text("dosya\n", "utf-8")
    git(dal, "add", "-f", ".env", "yerel")
    git(dal, "commit", "-q", "-m", "env")
    if ana_ilerledi:
        commit(repo, "ana.txt", msg="ana")
    if not onizleme:
        monkeypatch.setattr(wm.wv, "_merge_env", lambda *_a: None)
    (repo / ".env").write_text("gizli\n", "utf-8")
    (repo / "yerel").mkdir()
    (repo / "yerel" / "not.txt").write_text("benim\n", "utf-8")
    once = head(repo)
    r = merge(repo)
    assert (r.state, r.reason, sorted(r.files)) == ("refused", "overwrite", [".env", "yerel/not.txt"])
    assert head(repo) == once and (repo / ".env").read_text("utf-8") == "gizli\n"
    (repo / ".env").unlink()
    shutil.rmtree(repo / "yerel")
    assert merge(repo).state == "done"


def test_izlenen_dosyanin_adi_ya_da_turu_degisirse_birlesir(repo, dal):
    (repo / ".gitignore").write_text("*.log\n", "utf-8")
    (repo / "k").mkdir()
    (repo / "k" / "ic.txt").write_text("i\n", "utf-8")
    (repo / "gizli.log").write_text("izleniyordu\n", "utf-8")
    git(repo, "add", "-f", ".")
    git(repo, "commit", "-q", "-m", "k")
    git(dal, "merge", "-q", "master")
    git(repo, "rm", "-q", "--cached", "gizli.log")  # izlemeyi bıraktı, dosya diskte kaldı; dalda hâlâ izleniyor
    git(repo, "commit", "-q", "-m", "izleme")
    git(dal, "mv", "f.txt", "F.txt")
    git(dal, "rm", "-q", "-r", "k")
    commit(dal, "k", "artık dosya\n", "ad ve tür")
    r = merge(repo)
    assert (r.state, r.reason, r.files) == ("done", None, [])
    assert (repo / "k").is_file() and (repo / "gizli.log").exists()


def _kanca(repo: Path, ad: str, govde: str) -> None:
    f = repo / ".git" / "hooks" / ad
    f.parent.mkdir(exist_ok=True)
    f.write_text("#!/bin/sh\n" + govde, "utf-8", newline="\n")
    f.chmod(0o755)


@pytest.mark.parametrize("kanca", ["prepare-commit-msg", "pre-merge-commit"])
@pytest.mark.parametrize("ajan", [True, False])
def test_kanca_asili_kalirsa_ajanin_hazirladigi_is_silinmez(repo, dal, monkeypatch, kanca, ajan):
    """Kanca sürerken aynı klasörde çalışan ajan dosya `git add`ler; zaman aşımında geri alma onu silmemeli."""
    commit(repo, "ana.txt", msg="ana")
    commit(dal, "a.txt", msg="a")
    _kanca(repo, kanca, ("echo ajan > ajan.txt\nenv -u GIT_INDEX_FILE git add ajan.txt\n" if ajan else "") + "sleep 30\n")
    monkeypatch.setattr(wm, "MERGE_TIMEOUT_S", 3)
    once = head(repo)
    r = merge(repo)
    assert head(repo) == once
    if ajan:
        assert r.reason == "timeout_partial" and (repo / "ajan.txt").read_text("utf-8") == "ajan\n"
        assert "ajan.txt" in git(repo, "diff", "--cached", "--name-only").stdout
    else:
        assert r.reason == "timeout" and temiz(repo) and not (repo / "a.txt").exists()


def test_birlesme_bitip_sonraki_kanca_asilirsa_bitti_sayilir(repo, dal, monkeypatch):
    commit(repo, "ana.txt", msg="ana")
    commit(dal, "a.txt", msg="a")
    _kanca(repo, "post-merge", "sleep 30\n")
    monkeypatch.setattr(wm, "MERGE_TIMEOUT_S", 3)
    r = merge(repo)
    assert (r.state, r.commits) == ("done", 1) and temiz(repo) and (repo / "a.txt").exists()


def test_kullanici_o_arada_baska_birlestirme_baslattiysa_ona_dokunulmaz(repo, dal, monkeypatch):
    git(repo, "branch", "diger")
    commit(dal, "a.txt", msg="a")
    commit(repo, "ana.txt", msg="ana")
    git(repo, "checkout", "-q", "diger")
    commit(repo, "d.txt", msg="d")
    git(repo, "checkout", "-q", "master")
    gercek = wm._git

    def araya_gir(folder, *args, **kw):
        if args[0] == "merge" and "--abort" not in args:
            git(repo, "merge", "--no-commit", "--no-ff", "diger")
        return gercek(folder, *args, **kw)
    monkeypatch.setattr(wm, "_git", araya_gir)
    assert merge(repo).reason == "main_busy"
    assert (repo / "d.txt").exists() and (repo / ".git" / "MERGE_HEAD").read_text("ascii").strip() == head(repo, "diger")


def test_dal_o_arada_ilerlerse_yalniz_bakilan_commit_gelir(repo, dal, monkeypatch):
    commit(dal, "a.txt", msg="a")
    gercek = wm._git

    def araya_gir(folder, *args, **kw):
        commit(dal, "sonradan.txt", msg="ajan sürdürüyor")
        return gercek(folder, *args, **kw)
    monkeypatch.setattr(wm, "_git", araya_gir)
    r = merge(repo)
    assert (r.state, r.commits) == ("done", 1) and (repo / "a.txt").exists() and not (repo / "sonradan.txt").exists()


def test_ana_dal_degistiyse_ayrik_ve_kod_koku_disi(repo, dal, tmp_path):
    commit(dal, "a.txt", msg="a")
    assert merge(repo, base="main").reason == "changed"
    git(dal, "checkout", "-q", "--detach")
    assert merge(repo, branch=None).reason == "detached"
    # Proje klasörü bir worktree; ana klasör kod kökünün dışında: oraya yazılmaz.
    ic = tmp_path / "ic"
    git(repo, "worktree", "add", "-q", "-b", "ic", str(ic / "p"))
    commit(ic / "p", "c.txt", msg="c")
    once = head(repo)
    with pytest.raises(ControlError) as e:
        merge(ic / "p", branch="ic", svc=svc_for(ic / "p", code_root=ic))
    assert e.value.message_code == "project_outside_code_root"
    assert head(repo) == once


def test_surerken_baska_worktree_islemi_beklemeden_reddedilir(repo, dal, monkeypatch):
    commit(dal, "a.txt", msg="a")
    svc = svc_for(repo)
    monkeypatch.setattr("masa_daemon.worktree_api.CREATE_WAIT_S", 0.01)

    async def go():
        wid = next(i.id for i in (await svc.list(p.WorktreeListParams(project_id="alfa"))).items if not i.is_main)
        prm = p.WorktreeMergeParams(project_id="alfa", worktree_id=wid, base="master")
        real = wm.merge_branch
        monkeypatch.setattr(wm, "merge_branch", lambda *a: (__import__("time").sleep(0.4), real(*a))[1])
        assert (await svc.merge(prm)).state == "running"
        with pytest.raises(ControlError) as e:
            await svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid))
        assert e.value.message_code == "worktree_busy"
        while (r := await svc.merge(prm)).state == "running":
            await asyncio.sleep(0.05)
        assert r.state == "done" and svc._merges == {}
    asyncio.run(go())


def test_okuma_tokenina_kapali():
    assert "worktree.merge" not in auth.READ_COMMANDS


def test_depo_ayari_yeni_dosyayi_gizlese_de_worktree_kirli_sayilir(repo, dal):
    commit(dal, "a.txt")
    git(repo, "config", "status.showUntrackedFiles", "no")
    (dal / "unutulan.txt").write_text("x", "utf-8")
    once = git(repo, "rev-parse", "HEAD").stdout
    r = merge(repo)
    assert (r.state, r.reason) == ("refused", "dirty") and git(repo, "rev-parse", "HEAD").stdout == once
