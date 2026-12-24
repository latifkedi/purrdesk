"""`worktree.commit`: gerçek geçici git depolarıyla. Yalnız kullanıcının gördüğü liste commit'lenir; ret içeriği değiştirmez."""

import asyncio
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from masa_daemon import auth
from masa_daemon import protocol as p
from masa_daemon.git import worktree_view as wv
from masa_daemon.ws_control import ControlError
from test_worktree_merge import commit, dal, git, head, merge, repo, svc_for  # noqa: F401 - fixture'lar

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git yok")


def kaydet(repo: Path, files=None, message="Kısayol ekranı", branch="is/bir", svc=None) -> p.WorktreeCommitResult:
    svc = svc or svc_for(repo)

    async def go():
        items = (await svc.list(p.WorktreeListParams(project_id="alfa"))).items
        item = next(i for i in items if i.branch == branch or (branch is None and i.detached))
        seen = [f.path for f in wv.work_files(item.path).files] if files is None else files
        prm = p.WorktreeCommitParams(project_id="alfa", worktree_id=item.id, message=message, files=seen or ["yok"])
        while (r := await svc.commit(prm)).state == "running":
            await asyncio.sleep(0.05)
        return r
    return asyncio.run(go())


def durum(path: Path) -> str:
    return git(path, "status", "--porcelain").stdout


def test_degisen_silinen_yeni_ve_hazirlanmis_dosyalar_tek_committe(repo, dal):  # noqa: F811
    for ad in ("sil.txt", "hazir-sil.txt", "tut.txt"):
        commit(dal, ad)
    once = head(repo)
    (dal / "tut.txt").write_text("yeni\n", "utf-8")
    (dal / "sil.txt").unlink()
    git(dal, "rm", "-q", "hazir-sil.txt")
    (dal / "klasör").mkdir()
    (dal / "klasör" / "çok [özel] ad.txt").write_text("a", "utf-8")
    (dal / "*.txt").write_text("b", "utf-8") if shutil.os.name != "nt" else None
    n = len(wv.work_files(str(dal)).files)
    r = kaydet(repo, message="  Kısayol ekranı\n\nAyrıntı: # sayı\n")
    assert (r.state, r.files) == ("done", n) and durum(dal) == ""
    assert git(dal, "log", "-1", "--format=%B").stdout.strip() == "Kısayol ekranı\n\nAyrıntı: # sayı"
    assert head(repo) == once  # ana dal değişmedi
    assert kaydet(repo).reason == "nothing"


def test_liste_degistiyse_hicbir_sey_hazirlanmaz(repo, dal):  # noqa: F811
    (dal / "a.txt").write_text("a", "utf-8")
    (dal / "gizli.env").write_text("sonradan geldi", "utf-8")
    once = head(dal)
    r = kaydet(repo, files=["a.txt"])
    assert (r.state, r.reason) == ("refused", "changed")
    assert head(dal) == once and durum(dal).splitlines() == ["?? a.txt", "?? gizli.env"]


def test_sinir_asilirsa_reddeder(repo, dal, monkeypatch):  # noqa: F811
    monkeypatch.setattr(wv, "MAX_FILES", 1)
    for ad in ("a", "b"):
        (dal / ad).write_text(ad, "utf-8")
    assert kaydet(repo, files=["a"]).reason == "too_many"


def test_cakisma_ve_yarim_islem(repo, dal):  # noqa: F811
    commit(repo, "f.txt", "ana\n", "ana")
    commit(dal, "f.txt", "dal\n", "dal")
    git(dal, "merge", "master", check=False)
    assert kaydet(repo).reason == "unmerged"
    (dal / "f.txt").write_text("çözüldü\n", "utf-8")
    git(dal, "add", "f.txt")
    assert kaydet(repo).reason == "busy"
    assert (repo / ".git" / "worktrees" / "is" / "MERGE_HEAD").exists()


def test_kanca_reddi_satiriyla_doner_icerik_kalir(repo, dal):  # noqa: F811
    kanca = repo / ".git" / "hooks" / "commit-msg"
    kanca.parent.mkdir(exist_ok=True)
    kanca.write_text("#!/bin/sh\necho kural disi >&2\nexit 1\n", "utf-8", newline="\n")
    kanca.chmod(0o755)
    (dal / "a.txt").write_text("a", "utf-8")
    once = head(dal)
    r = kaydet(repo)
    assert (r.reason, r.detail) == ("failed", "kural disi")
    assert head(dal) == once and (dal / "a.txt").read_text("utf-8") == "a"
    kanca.unlink()
    assert kaydet(repo).state == "done"  # hazırlanmış kalan dosya sonraki denemede commit'lenir


def test_husky_kapanis_satiri_nedenin_yerine_gosterilmez(repo, dal):  # noqa: F811
    kanca = repo / ".git" / "hooks" / "pre-commit"
    kanca.parent.mkdir(exist_ok=True)
    kanca.write_text("#!/bin/sh\necho '2 problems (2 errors)'\necho 'husky - pre-commit script failed (code 1)' >&2\nexit 1\n", "utf-8", newline="\n")
    kanca.chmod(0o755)
    (dal / "a.txt").write_text("a", "utf-8")
    assert kaydet(repo).detail == "2 problems (2 errors)"


def test_commit_bitip_sonraki_kanca_asilirsa_bitti_sayilir(repo, dal, monkeypatch):  # noqa: F811
    kanca = repo / ".git" / "hooks" / "post-commit"
    kanca.parent.mkdir(exist_ok=True)
    kanca.write_text("#!/bin/sh\nsleep 20\n", "utf-8", newline="\n")
    kanca.chmod(0o755)
    monkeypatch.setattr("masa_daemon.git.worktree_commit.COMMIT_TIMEOUT_S", 3)
    (dal / "a.txt").write_text("a\n", "utf-8")
    r = kaydet(repo, ["a.txt"])
    assert (r.state, r.files) == ("done", 1) and durum(dal) == ""


def test_kilitliyken_kilidi_silmeyi_onermez(repo, dal):  # noqa: F811
    commit(repo, "ana.txt", msg="ana")
    kilit = repo / ".git" / "worktrees" / "is" / "index.lock"
    kilit.write_text("", "utf-8")
    r = merge(repo, direction="from_base")
    assert r.reason == "failed" and "remove" not in r.detail
    (dal / "a.txt").write_text("a", "utf-8")
    r = kaydet(repo)
    assert (r.reason, r.detail) == ("locked", None) and kilit.exists()


def test_kimlik_yoksa_ayri_neden(repo, dal, monkeypatch, tmp_path):  # noqa: F811
    git(repo, "config", "--unset", "user.email")
    git(repo, "config", "user.useConfigOnly", "true")
    monkeypatch.setitem(wv.gs._ENV, "GIT_CONFIG_GLOBAL", str(tmp_path / "yok"))
    for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delitem(wv.gs._ENV, k, raising=False)
    (dal / "a.txt").write_text("a", "utf-8")
    assert kaydet(repo).reason == "identity"


def test_ayrik_head_reddi_ana_klasor_kabul(repo, dal):  # noqa: F811
    (repo / "f.txt").write_text("ana klasör\n", "utf-8")
    assert kaydet(repo, branch="master").state == "done"
    git(dal, "checkout", "-q", "--detach")
    (dal / "a.txt").write_text("a", "utf-8")
    assert kaydet(repo, branch=None).reason == "detached"


def test_kod_koku_disi_ve_okuma_tokeni(repo, dal, tmp_path):  # noqa: F811
    (dal / "a.txt").write_text("a", "utf-8")
    baska = tmp_path / "baska"
    baska.mkdir()
    svc = svc_for(repo, baska)
    prm = p.WorktreeCommitParams(project_id="alfa", worktree_id="x" * 12, message="m", files=["a.txt"])
    with pytest.raises(ControlError) as e:
        asyncio.run(svc.commit(prm))
    assert e.value.code == "forbidden_cwd"
    assert "worktree.commit" not in auth.READ_COMMANDS


@pytest.mark.parametrize("message", ["", " \n\t", "a\x00b"])
def test_bos_ya_da_bozuk_mesaj(message):
    with pytest.raises(ValidationError):
        p.WorktreeCommitParams(project_id="alfa", worktree_id="a1b2c3d4e5f6", message=message, files=["a"])


def test_hic_commit_olmayan_depoda_ilk_commit_ve_hazirlanmis_dosyanin_farki(tmp_path):
    r = tmp_path / "code" / "alfa"
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "master")
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        git(r, "config", k, v)
    (r / "hazır.txt").write_text("ilk satır\n", "utf-8")
    git(r, "add", "hazır.txt")
    (r / "yeni.txt").write_text("b\n", "utf-8")
    hazir = next(f for f in wv.work_files(str(r)).files if f.status == "A")
    assert "+ilk satır" in wv.file_diff(str(r), hazir, None, "work").text
    k = kaydet(r, branch="master")
    assert (k.state, k.files) == ("done", 2) and durum(r) == ""
    assert git(r, "rev-list", "--count", "HEAD").stdout.strip() == "1"


def test_bozuk_dal_ilk_commit_sayilmaz(repo):  # noqa: F811
    (repo / ".git" / "refs" / "heads" / "master").unlink()
    (repo / "a.txt").write_text("a", "utf-8")
    r = kaydet(repo, branch="master")
    assert (r.state, r.reason) == ("refused", "failed")
    assert git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode != 0
