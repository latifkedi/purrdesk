"""W2-W: worktree dal görünümü (ahead/behind, değişen dosyalar, diff). Yalnız geçici git depolarıyla çalışır;
gerçek masa deposunun worktree'lerine dokunmaz. Yazma işlemi yok: testler salt-okunurluğu da doğrular."""

import asyncio
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.git import status as gs
from masa_daemon.git import worktree_view as wv
from masa_daemon.git import worktrees as wt
from masa_daemon.worktree_api import WorktreeService
from masa_daemon.worktree_view_api import WorktreeViewService
from masa_daemon.ws_control import ControlError

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git yok")


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8")


def commit(repo: Path, name="f.txt", text="x\n", msg="ilk") -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, "utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path) -> Path:
    r = tmp_path / "code" / "alfa proje çö"  # boşluklu + Türkçe yol
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "master")
    (r / ".gitignore").write_text(".claude/\n", "utf-8")
    git(r, "add", ".gitignore")
    commit(r)
    return r


def add_wt(repo: Path, name: str, branch: str | None = None, detach=False) -> Path:
    path = repo / ".claude" / "worktrees" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if detach:
        git(repo, "worktree", "add", "-q", "--detach", str(path))
    else:
        git(repo, "worktree", "add", "-q", "-b", branch or f"paket/{name}", str(path))
    return path


def svc_for(repo: Path, terminals=None, code_root=None) -> WorktreeViewService:
    terms = SimpleNamespace(terminals=terminals or {}, locked_paths=set())
    base = WorktreeService(SimpleNamespace(code_root=code_root or repo.parent), terms, lambda: {"alfa": repo})
    return WorktreeViewService(base)


def run(coro):
    return asyncio.run(coro)


def overview(svc, refresh=True):
    return run(svc.overview(p.WorktreeOverviewParams(project_id="alfa", refresh=refresh)))


def item(ov, branch):
    return next(i for i in ov.items if i.info.branch == branch)


def snapshot_state(repo: Path) -> str:
    return git(repo, "status", "--porcelain=v1", "-uall").stdout + git(repo, "worktree", "list", "--porcelain").stdout


# --- ahead / behind ---

def test_ahead_behind_ve_ana_dal_cizgisi(repo):
    a = add_wt(repo, "a")
    commit(a, "a.txt", "1\n", "a1")
    commit(a, "a2.txt", "2\n", "a2")
    commit(repo, "m.txt", "m\n", "master ilerledi")  # a artık 1 geride
    ov = overview(svc_for(repo))
    assert ov.available and ov.base_branch == "master"
    main = ov.items[0]
    assert main.info.is_main and (main.ahead, main.behind) == (0, 0)
    it = item(ov, "paket/a")
    assert (it.ahead, it.behind) == (2, 1)
    assert it.fork_ts is not None and it.fork_ts <= int(time.time() * 1000)
    assert it.info.commit is not None and it.info.commit.subject == "a2"


def test_birlesmis_dal_sifir_ahead(repo):
    a = add_wt(repo, "a")
    commit(a, "a.txt", "1\n", "a1")
    git(repo, "merge", "-q", "--no-ff", "paket/a", "-m", "birlesti")
    it = item(overview(svc_for(repo)), "paket/a")
    assert it.ahead == 0 and it.behind == 1 and it.info.merged is True


def test_ayrik_head_worktree(repo):
    d = add_wt(repo, "d", detach=True)
    commit(d, "d.txt", "1\n", "d1")
    ov = overview(svc_for(repo))
    it = next(i for i in ov.items if not i.info.is_main)
    assert it.info.detached and it.info.branch is None and (it.ahead, it.behind) == (1, 0)


def test_ana_klasor_ayrik_head_tabani_head_olur(repo):
    a = add_wt(repo, "a")
    commit(a, "a.txt", "1\n", "a1")
    git(repo, "checkout", "-q", "--detach")
    ov = overview(svc_for(repo))
    assert ov.base_branch is None
    assert (item(ov, "paket/a").ahead, item(ov, "paket/a").behind) == (1, 0)


def test_klasoru_silinmis_worktree_prunable_hesaplanmaz(repo):
    a = add_wt(repo, "a")
    shutil.rmtree(a)
    ov = overview(svc_for(repo))
    it = item(ov, "paket/a")
    assert it.info.missing and it.ahead is None and it.behind is None
    # dosya/diff komutları bozuk worktree'de çökmez: not_found
    with pytest.raises(ControlError) as ei:
        run(svc_for(repo).files(p.WorktreeFilesParams(project_id="alfa", worktree_id=it.info.id)))
    assert ei.value.code == "not_found"


def test_git_deposu_degil_available_false(tmp_path):
    bos = tmp_path / "code" / "bos"
    bos.mkdir(parents=True)
    base = WorktreeService(SimpleNamespace(code_root=tmp_path / "code"),
                           SimpleNamespace(terminals={}, locked_paths=set()), lambda: {"bos": bos})
    out = run(WorktreeViewService(base).overview(p.WorktreeOverviewParams(project_id="bos")))
    assert out.available is False and out.items == []


def test_git_kurulu_degil(repo, monkeypatch):
    monkeypatch.setattr(gs, "GIT_CMD", ["bu-komut-yok-xyz"])
    with pytest.raises(ControlError) as ei:
        overview(svc_for(repo))
    assert ei.value.code == "internal"


def test_kod_koku_disi_ve_bilinmeyen_proje(repo, tmp_path):
    with pytest.raises(ControlError) as ei:
        overview(svc_for(repo, code_root=tmp_path / "baska"))
    assert ei.value.code == "forbidden_cwd"
    with pytest.raises(ControlError) as ei:
        run(svc_for(repo).overview(p.WorktreeOverviewParams(project_id="../x")))
    assert ei.value.code == "not_found"


def test_terminal_rozeti_ve_kilitli(repo):
    a = add_wt(repo, "a")
    git(repo, "worktree", "lock", "--reason", "deneme", str(a))
    canli = SimpleNamespace(id="t1", cwd=a, session=SimpleNamespace(exited=False))
    it = item(overview(svc_for(repo, {"t1": canli})), "paket/a")
    assert it.info.terminals == ["t1"] and it.info.locked and it.info.lock_reason == "deneme"


def test_cok_worktree_donmaz_ve_onbellek(repo, monkeypatch):
    for i in range(22):
        add_wt(repo, f"w{i:02d}")
    svc = svc_for(repo)
    t0 = time.monotonic()
    ov = overview(svc)
    assert len(ov.items) == 23 and all(i.ahead == 0 for i in ov.items)
    assert time.monotonic() - t0 < 60
    # ikinci istek önbellekten: git hiç çalışmaz
    monkeypatch.setattr(gs, "GIT_CMD", ["bu-komut-yok-xyz"])
    again = run(svc.overview(p.WorktreeOverviewParams(project_id="alfa")))
    assert len(again.items) == 23


def test_cok_uzun_dal_adi(repo):
    uzun = "paket/" + "x" * 60
    add_wt(repo, "uzun", branch=uzun)
    assert item(overview(svc_for(repo)), uzun).info.branch == uzun


def test_sure_siniri_kismi_sonuc(repo, monkeypatch):
    for i in range(3):
        add_wt(repo, f"w{i}")
    monkeypatch.setattr(wv, "DEADLINE_S", -1.0)
    ov = overview(svc_for(repo))
    assert ov.partial is True
    assert all(i.ahead is None for i in ov.items if not i.info.is_main)


# --- dosyalar ve diff ---

def test_calisma_dosyalari_ve_diff(repo):
    a = add_wt(repo, "a")
    (a / "f.txt").write_text("x\ny\n", "utf-8")  # izlenen, değişti
    (a / "yeni dosya.txt").write_text("merhaba\n", "utf-8")  # izlenmeyen, boşluklu ad
    (a / "çay").mkdir()
    (a / "çay" / "ğ.txt").write_text("türkçe\n", "utf-8")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    got = {f.path: f for f in fl.files}
    assert got["f.txt"].status == "M" and (got["f.txt"].additions, got["f.txt"].deletions) == (1, 0)
    assert got["yeni dosya.txt"].status == "?" and got["çay/ğ.txt"].status == "?"
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="f.txt")))
    assert "+y" in d.diff and not d.truncated
    d2 = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="çay/ğ.txt")))
    assert "+türkçe" in d2.diff
    d3 = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="yeni dosya.txt")))
    assert "+merhaba" in d3.diff


def test_dal_kapsami_commitlenmis_farklar(repo):
    a = add_wt(repo, "a")
    commit(a, "a.txt", "1\n2\n", "a1")
    commit(a, "f.txt", "x\nz\n", "f degisti")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid, scope="branch")))
    assert {(f.path, f.status) for f in fl.files} == {("a.txt", "A"), ("f.txt", "M")}
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, scope="branch", path="a.txt")))
    assert "+2" in d.diff
    # çalışma kapsamı temiz
    assert run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid))).files == []
    # ana klasörde dal kapsamı boş
    mid = overview(svc).items[0].info.id
    assert run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=mid, scope="branch"))).files == []


def test_silinen_dosya_ve_ikili_dosya(repo):
    a = add_wt(repo, "a")
    (a / "f.txt").unlink()
    (a / "ikili.bin").write_bytes(bytes(range(256)) * 4)
    git(a, "add", "ikili.bin")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    got = {f.path: f for f in fl.files}
    assert got["f.txt"].status == "D"
    assert got["ikili.bin"].status == "A" and got["ikili.bin"].binary
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="ikili.bin")))
    assert d.binary


def test_buyuk_diff_kirpilir(repo, monkeypatch):
    a = add_wt(repo, "a")
    (a / "buyuk.txt").write_text("".join(f"satir {i}\n" for i in range(20_000)), "utf-8")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="buyuk.txt")))
    assert d.truncated and len(d.diff.encode("utf-8")) <= wv.MAX_DIFF_BYTES + 10
    monkeypatch.setattr(wv, "MAX_DIFF_LINES", 5)
    d2 = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="buyuk.txt")))
    assert d2.truncated and d2.diff.count("\n") <= 5


def test_cok_dosya_listesi_kirpilir(repo, monkeypatch):
    a = add_wt(repo, "a")
    for i in range(12):
        (a / f"d{i}.txt").write_text("x\n", "utf-8")
    monkeypatch.setattr(wv, "MAX_FILES", 5)
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    assert len(fl.files) == 5 and fl.truncated


@pytest.mark.parametrize("bad", ["../f.txt", "..\\f.txt", "C:\\Windows\\win.ini", "/etc/passwd", "yok.txt",
                                 "f.txt\0", "*.txt", ":(top)f.txt", "-p", "a/../f.txt"])
def test_listede_olmayan_yol_reddedilir(repo, bad):
    a = add_wt(repo, "a")
    (a / "f.txt").write_text("degisti\n", "utf-8")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    with pytest.raises(ControlError) as ei:
        run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path=bad)))
    assert ei.value.code == "not_found"


def test_bilinmeyen_worktree_kimligi(repo):
    with pytest.raises(ControlError) as ei:
        run(svc_for(repo).files(p.WorktreeFilesParams(project_id="alfa", worktree_id="yok")))
    assert ei.value.code == "not_found"
    with pytest.raises(ControlError):
        run(svc_for(repo).diff(p.WorktreeDiffParams(project_id="alfa", worktree_id="yok", path="f.txt")))


def test_izlenmeyen_baglanti_worktree_disina_okumaz(repo, tmp_path):
    a = add_wt(repo, "a")
    disarida = tmp_path / "sir.txt"
    disarida.write_text("GIZLI-ICERIK\n", "utf-8")
    try:
        (a / "kisayol.txt").symlink_to(disarida)
    except OSError:
        pytest.skip("symlink izni yok")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    if any(f.path == "kisayol.txt" for f in fl.files):
        d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="kisayol.txt")))
        assert "GIZLI-ICERIK" not in d.diff


@pytest.mark.skipif(sys.platform != "win32", reason="junction yalnız Windows")
def test_izlenen_dosya_junction_uzerinden_worktree_disina_okumaz(repo, tmp_path):
    """Denetim (ORTA): git junction'ı klasör sayar; `junc/sir.txt` izlenen dosya olarak eklenip dışarıdaki dosya
    değişince 'M' diff'i worktree dışını okuyordu. İzlenmeyen hali de aynı yoldan kapalı."""
    a = add_wt(repo, "a")
    dis = tmp_path / "dis klasor"
    dis.mkdir()
    (dis / "sir.txt").write_text("ESKI\n", "utf-8")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(a / "junc"), str(dis)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("junction kurulamadı")
    git(a, "add", "junc/sir.txt")
    git(a, "commit", "-q", "-m", "junc")
    (dis / "sir.txt").write_text("ESKI\nYENI-GIZLI\n", "utf-8")
    (dis / "acik.txt").write_text("IZLENMEYEN-GIZLI\n", "utf-8")
    (a / "f.txt").write_text("degisti\n", "utf-8")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    fl = run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    names = {f.path for f in fl.files}
    assert "junc/sir.txt" in names
    for path in names & {"junc/sir.txt", "junc/acik.txt"}:
        d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path=path)))
        assert "GIZLI" not in d.diff and "bağlantı" in d.diff
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="f.txt")))
    assert "+degisti" in d.diff  # içerideki normal dosya etkilenmez


def test_depodaki_dis_diff_programi_calistirilmaz(repo, tmp_path):
    a = add_wt(repo, "a")
    iz = tmp_path / "calisti.txt"
    git(repo, "config", "diff.external", f'{sys.executable} -c "open(r\'{iz}\',\'w\').write(\'1\')"')
    git(repo, "config", "core.fsmonitor", f'{sys.executable} -c "open(r\'{iz}\',\'w\').write(\'1\')"')
    (a / "f.txt").write_text("degisti\n", "utf-8")
    svc = svc_for(repo)
    wid = item(overview(svc), "paket/a").info.id
    d = run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="f.txt")))
    assert "+degisti" in d.diff
    assert not iz.exists()


def test_salt_okunur_depo_durumu_degismez(repo):
    a = add_wt(repo, "a")
    commit(a, "a.txt", "1\n", "a1")
    (a / "kirli.txt").write_text("x\n", "utf-8")
    svc = svc_for(repo)
    once, once_a = snapshot_state(repo), snapshot_state(a)
    ov = overview(svc)
    wid = item(ov, "paket/a").info.id
    run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid)))
    run(svc.files(p.WorktreeFilesParams(project_id="alfa", worktree_id=wid, scope="branch")))
    run(svc.diff(p.WorktreeDiffParams(project_id="alfa", worktree_id=wid, path="kirli.txt")))
    assert snapshot_state(repo) == once and snapshot_state(a) == once_a


def test_run_capped_zaman_asimi_ve_sinir():
    uyku = [sys.executable, "-c", "import time; time.sleep(30)"]
    t0 = time.monotonic()
    with pytest.raises(gs.GitError):
        wv.run_capped(uyku, 1.0, 1000)
    assert time.monotonic() - t0 < 15
    cok = [sys.executable, "-c", "import sys; sys.stdout.write('a' * 5_000_000)"]
    code, data, clipped = wv.run_capped(cok, 20, 1000)
    assert clipped and len(data) == 1000


def test_safe_rel():
    assert wv.safe_rel("a/b.txt") and wv.safe_rel("çay/ğ.txt")
    for bad in ("", "..", "../x", "a/../b", "C:\\x", "/x", "\\x", "a\0b"):
        assert not wv.safe_rel(bad)


def test_komutlar_okuma_tokenina_kapali():
    from masa_daemon import auth
    for c in ("worktree.overview", "worktree.files", "worktree.diff"):
        assert c in p.COMMANDS and c not in auth.READ_COMMANDS


def test_mevcut_worktree_list_hala_calisir(repo):
    add_wt(repo, "a")
    base = WorktreeService(SimpleNamespace(code_root=repo.parent), SimpleNamespace(terminals={}, locked_paths=set()),
                           lambda: {"alfa": repo})
    out = run(base.list(p.WorktreeListParams(project_id="alfa")))
    assert len(out.items) == 2 and wt.collect(repo) is not None
