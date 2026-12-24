"""Bir worktree'deki (ya da ana klasördeki) değişiklikleri commit'ler; yalnız kullanıcının listede gördüğü dosyaları.

Liste o arada değiştiyse, çakışma ya da yarım bir git işlemi varsa başlamaz. Dosyalar `git add`, sonra `git commit` ile
kaydedilir: kullanıcının terminalde yazacağıyla aynıdır, deponun kendi kancaları ve imza ayarı çalışır. `--amend`,
`--no-verify`, `reset` ve push yoktur; commit olmazsa dosyalar hazırlanmış (staged) kalır, içerik değişmez.
Yol istemciden yalnız karşılaştırma için gelir, git'e daemon'un kendi listesi verilir. Mesaj ve dosya adı loglanmaz.
"""

import os
import subprocess
import tempfile

from . import status as gs
from . import worktree_merge as wm
from . import worktree_view as wv
from . import worktrees as wt
from .status import GitError
from .worktree_create import Refused

COMMIT_TIMEOUT_S = 60


def _changes(path: str) -> dict[str, str]:
    """Yol -> porcelain XY. Sınır aşılırsa Refused: kullanıcının görmediği dosya commit'lenmez."""
    out, clipped = wv._out(path, "status", "--porcelain=v1", "-z", "-uall", "--no-renames")
    found = {r[3:]: r[:2] for r in out.split("\0") if len(r) >= 4 and r[2] == " "}
    if clipped or len(found) > wv.MAX_FILES:
        raise Refused("too_many")
    return found


def _run(path: str, *args: str) -> tuple[int, str]:
    try:
        r = gs._run([*gs.GIT_CMD, "-c", "core.quotepath=false", "-C", path, *args], COMMIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise Refused("timeout") from e
    except OSError as e:
        raise Refused("failed", f"git çalıştırılamadı: {type(e).__name__}") from e
    return r.returncode, (r.stderr.strip() or r.stdout.strip()).decode("utf-8", errors="replace")


def _failed(text: str) -> Refused:
    if "index.lock" in text:  # git'in son satırı kilidi elle silmeyi önerir: ajan o an commit yapıyor olabilir
        return Refused("locked")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Husky'nin kapanış satırı ("husky - pre-commit script failed (code 1)") nedeni söylemez; asıl ileti ondan öncedir.
    told = [ln for ln in lines if not ln.startswith("husky - ")] or lines
    return Refused("failed", told[-1][:300] if told else None)


def _committed(path: str, before: str) -> bool:
    try:
        return wt._g(path, "rev-parse", "--verify", "HEAD^").strip() == before and not wt._g(path, "diff", "--cached", "--name-only").strip()
    except GitError:
        return False


def _unborn(path: str) -> bool:
    """Yeni depoda hiç commit yok mu? HEAD günlüğü varsa dal bozulmuş olabilir: ilk commit sayılmaz."""
    try:
        wt._g(path, "rev-parse", "--verify", "--quiet", "HEAD")
        return False
    except GitError:
        log = wt._g(path, "rev-parse", "--git-path", "logs/HEAD").strip()
        return not os.path.lexists(os.path.join(path, log)) and not wt._g(path, "for-each-ref", "--count=1").strip()


def commit_all(path: str, seen: list[str], message: str) -> int:
    """Engelleyici: iş parçacığında ve servis kilidi altında çağır. Commit'lenen dosya sayısını döner; ret: Refused."""
    try:
        found = _changes(path)
        if not found:
            raise Refused("nothing")
        if any(wv._status_letter(xy) == "U" for xy in found.values()):
            raise Refused("unmerged")
        before = wm._State("") if _unborn(path) else wm._state(path)
        if before.busy:
            raise Refused("busy")
    except GitError as e:
        raise Refused("failed", str(e)) from e
    if set(seen) != set(found):
        raise Refused("changed")
    todo = [name for name, xy in found.items() if xy == "??" or xy[1] != " "]  # kalanı kullanıcı zaten hazırlamış
    if todo:
        fd, spec = tempfile.mkstemp(prefix="masa-commit-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write("\0".join(todo).encode("utf-8", "surrogateescape"))
            code, text = _run(path, "--literal-pathspecs", "add", "-A", f"--pathspec-from-file={spec}", "--pathspec-file-nul")
        finally:
            os.unlink(spec)
        if code != 0:
            raise _failed(text)
    try:
        code, text = _run(path, "commit", "-q", "-m", message)
    except Refused as e:
        if e.reason == "timeout" and _committed(path, before.head):  # commit bitti, ardından koşan kanca asılı kaldı
            return len(found)
        raise
    if code != 0:
        raise Refused("identity") if "tell me who you are" in text else _failed(text)
    return len(found)
