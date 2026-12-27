"""Worktree silme: git klasörün tamamını silemediğinde sonuç doğru bildirilir."""

import contextlib
import os
import subprocess

import pytest

from masa_daemon.git import worktrees as wt
from masa_daemon.git.status import GitError
from test_worktree_prune import add, git, repo  # noqa: F401 - `repo` fixture


@contextlib.contextmanager
def _tutuluyor(klasor):
    """Klasördeki dosyayı başka bir program tutuyor (Windows'ta açık tanıtıcı; Linux'ta silinemeyen klasör)."""
    if os.name == "nt":
        with open(klasor / "g.txt", "rb"):
            yield
    elif os.geteuid() == 0:
        subprocess.run(["chattr", "+i", str(klasor)], check=True)
        try:
            yield
        finally:
            subprocess.run(["chattr", "-i", str(klasor)], check=True)
    else:
        klasor.chmod(0o555)
        try:
            yield
        finally:
            klasor.chmod(0o755)


def _hazirla(repo):  # noqa: F811
    (repo / "alt").mkdir()
    (repo / "alt" / "g.txt").write_text("y\n", "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "alt klasör")
    return add(repo, "is")


def test_dosya_tutulurken_silinen_worktree_silindi_diye_bildirilir(repo):  # noqa: F811
    path = _hazirla(repo)
    with _tutuluyor(path / "alt"):
        out = wt.remove_worktree(str(repo), str(path), "is")
    assert [i.branch for i in wt.collect(repo).items] == ["master"]  # git kaydı zaten sildi
    assert out.removed and out.branch_deleted
    assert git(repo, "branch", "--list", "is").stdout == ""
    assert (path / "alt").is_dir() and str(path) in out.message  # kalan klasörün yolu söylenir


def test_git_silmeyi_reddederse_hata_ve_baglantilar_kalir(repo):  # noqa: F811
    path = _hazirla(repo)
    (path / "yeni.txt").write_text("kaydedilmemiş", "utf-8")
    with pytest.raises(GitError):
        wt.remove_worktree(str(repo), str(path), "is")
    assert (path / "yeni.txt").is_file() and len(wt.collect(repo).items) == 2
