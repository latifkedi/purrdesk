"""P8: git durumu ayrıştırma, geçici depolarla. Gerçek proje depolarına dokunmaz."""

import asyncio
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.git import GitError, GitPoller, list_worktrees, read_git_status
from masa_daemon.git import status as gs

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *IDENT, "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return r.stdout


@pytest.fixture
def repo(tmp_path) -> Path:
    d = tmp_path / "depo"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    return d


def commit(d: Path, name: str = "a.txt") -> None:
    (d / name).write_text("x", encoding="utf-8")
    git(d, "add", name)
    git(d, "commit", "-q", "-m", "c")


def test_git_olmayan_klasor(tmp_path):
    d = tmp_path / "duz"
    d.mkdir()
    assert read_git_status(d) is None
    assert list_worktrees(d) == []


def test_olmayan_klasor(tmp_path):
    assert read_git_status(tmp_path / "yok") is None


def test_commitsiz_depo(repo):
    (repo / "u.txt").write_text("x", encoding="utf-8")
    st = read_git_status(repo)
    assert st.branch == "main" and not st.detached
    assert (st.ahead, st.behind, st.changed) == (0, 0, 1)
    assert len(st.worktrees) == 1 and st.worktrees[0].branch == "main"


def test_degisen_dosya_sayisi(repo):
    commit(repo)
    assert read_git_status(repo).changed == 0
    (repo / "a.txt").write_text("y", encoding="utf-8")   # değişmiş
    (repo / "yeni.txt").write_text("z", encoding="utf-8")  # izlenmeyen
    assert read_git_status(repo).changed == 2


def test_ayrik_head(repo):
    commit(repo)
    git(repo, "checkout", "-q", "--detach")
    st = read_git_status(repo)
    assert st.detached and st.branch is None


def test_ahead_behind(repo, tmp_path):
    commit(repo)
    klon = tmp_path / "klon"
    subprocess.run(["git", "clone", "-q", str(repo), str(klon)], check=True, capture_output=True)
    commit(klon, "b.txt")
    st = read_git_status(klon)
    assert (st.ahead, st.behind) == (1, 0)


def test_worktreeli_depo(repo, tmp_path):
    commit(repo)
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "paket/x", str(wt))
    for folder in (repo, wt):
        st = read_git_status(folder)
        assert {w.branch for w in st.worktrees} == {"main", "paket/x"}
        assert len({w.id for w in st.worktrees}) == 2
    assert read_git_status(wt).branch == "paket/x"


def test_parse_worktrees_cikarilan_kayitlar():
    text = ("worktree C:/a\nHEAD abc\nbranch refs/heads/main\n\n"
            "worktree C:/b\nHEAD def\ndetached\n\nworktree C:/bare\nbare\n")
    ws = gs.parse_worktrees(text)
    assert [(w.path, w.branch) for w in ws] == [("C:/a", "main"), ("C:/b", None)]


def test_tek_cagri_100ms_alti(repo):
    commit(repo)
    read_git_status(repo)  # ısınma (dosya önbelleği)
    times = [_olc(repo) for _ in range(5)]
    med = statistics.median(times)
    assert med < 0.1, f"medyan={med * 1000:.0f} ms (ölçümler={[round(t * 1000) for t in times]})"


def _olc(d: Path) -> float:
    t = time.perf_counter()
    read_git_status(d)
    return time.perf_counter() - t


def test_index_lock_olusturmaz(repo):
    commit(repo)
    dosya = repo / "a.txt"
    st = dosya.stat()
    os.utime(dosya, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # stat bayat: düz git index'i yeniler
    index = repo / ".git" / "index"
    lock = repo / ".git" / "index.lock"
    once = index.stat().st_mtime_ns
    seen = False

    async def run() -> None:
        nonlocal seen
        async def izle():
            nonlocal seen
            while True:
                seen = seen or lock.exists()
                await asyncio.sleep(0)
        t = asyncio.create_task(izle())
        for _ in range(10):
            await asyncio.to_thread(read_git_status, repo)
        t.cancel()

    asyncio.run(run())
    assert not seen and not lock.exists()
    assert index.stat().st_mtime_ns == once  # index'e yazılmadı
    time.sleep(0.05)
    git(repo, "status", "--porcelain")  # kontrol: düz git aynı durumda index'i yeniler
    assert index.stat().st_mtime_ns != once


def test_zaman_asimi_giterror(repo, monkeypatch):
    def patla(*a, **k):
        raise subprocess.TimeoutExpired("git", 3)
    monkeypatch.setattr(gs, "_run", patla)
    with pytest.raises(GitError):
        read_git_status(repo)


def test_git_yoksa_giterror(repo, monkeypatch):
    def patla(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(gs, "_run", patla)
    with pytest.raises(GitError):
        read_git_status(repo)


def test_poller_degisince_olay(repo):
    commit(repo)
    events: list[tuple[str, p.GitStatus | None]] = []
    hedefler = {"a": repo}
    poller = GitPoller(lambda: hedefler, lambda pid, st: events.append((pid, st)))

    async def run() -> None:
        await poller.poll_once()
        await poller.poll_once()  # değişmedi: olay yok
        (repo / "n.txt").write_text("x", encoding="utf-8")
        await poller.poll_once()
        hedefler.clear()
        await poller.poll_once()

    asyncio.run(run())
    assert [e[1].changed for e in events] == [0, 1]
    assert poller.get("a") is None


def test_poller_giterror_onceki_degeri_korur(repo, monkeypatch):
    commit(repo)
    events: list = []
    poller = GitPoller(lambda: {"a": repo}, lambda pid, st: events.append(st))

    async def run() -> None:
        await poller.poll_once()
        monkeypatch.setattr(gs, "_run", lambda *a, **k: (_ for _ in ()).throw(
            subprocess.TimeoutExpired("git", 3)))
        await poller.poll_once()

    asyncio.run(run())
    assert len(events) == 1 and poller.get("a").branch == "main"
    assert len(poller.get("a").worktrees) == 1


def test_poller_depo_degilse_none_olayi(tmp_path):
    events: list = []
    poller = GitPoller(lambda: {"a": tmp_path}, lambda pid, st: events.append(st))
    asyncio.run(poller.poll_once())
    assert events == [None]


def test_bozuk_depo_giterror(repo):
    commit(repo)
    (repo / ".git" / "HEAD").write_text("bozuk\n", encoding="utf-8")
    with pytest.raises(GitError):
        read_git_status(repo)


def test_parse_worktrees_yol_sonu_bosluk_korunur():
    ws = gs.parse_worktrees("worktree C:/a b \nHEAD abc\nbranch refs/heads/main\n")
    assert ws[0].path == "C:/a b "


def _pid_canli(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def test_gercek_zaman_asimi_cocugu_oldurur(repo, tmp_path, monkeypatch):
    pidfile = tmp_path / "pid.txt"
    uyku = f"import os,time;open(r'{pidfile}','w').write(str(os.getpid()));time.sleep(30)"
    monkeypatch.setattr(gs, "GIT_CMD", [sys.executable, "-c", uyku, "--"])
    monkeypatch.setattr(gs, "TIMEOUT_S", 1)
    t = time.perf_counter()
    with pytest.raises(GitError):
        read_git_status(repo)
    assert time.perf_counter() - t < 5
    pid = int(pidfile.read_text())
    for _ in range(20):
        if not _pid_canli(pid):
            break
        time.sleep(0.1)
    assert not _pid_canli(pid), "zaman aşımından sonra çocuk süreç yaşıyor"


def test_taskkill_zaman_asimi_parametresi_ve_hatasiz_kapanis(monkeypatch):
    seen_timeouts: list[int | None] = []

    class FakeProc:
        pid = 99999
        returncode = 1

        def communicate(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(["git"], timeout)
            return b"", b""

        def kill(self):
            pass

    def fake_run(cmd, **kwargs):
        seen_timeouts.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 0))

    monkeypatch.setattr(gs.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(gs.subprocess, "run", fake_run)
    with pytest.raises(subprocess.TimeoutExpired):
        gs._run(["git", "status"])
    assert seen_timeouts == [gs.TIMEOUT_S] and gs.TIMEOUT_S == 3
