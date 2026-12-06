"""`git status --porcelain=v2 --branch` ve `worktree list --porcelain` ayrıştırma. Plan D8.

Yalnız okur: `--no-optional-locks` + GIT_OPTIONAL_LOCKS=0, böylece ajanın git işlemiyle `index.lock`
çakışmaz. Pencere açmaz (CREATE_NO_WINDOW), 3 sn zaman aşımı. Dosya adı ve içerik loglanmaz.
"""

import concurrent.futures
import contextlib
import hashlib
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import protocol as p

TIMEOUT_S = 3
GIT_CMD = ["git"]  # test dikişi: zaman aşımı testi uyuyan bir çocuk süreç enjekte eder
CREATE_NO_WINDOW = 0x08000000
_ENV = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


_EXECUTOR: ThreadPoolExecutor | None = None
_EXECUTOR_LOCK = threading.Lock()
_CLOSED = False  # shutdown_executor() sonrası yeni yürütücü yaratılmaz; open_executor() yeniden açar (poller.start)


def _executor() -> ThreadPoolExecutor:
    """Süreç boyunca tek kalıcı yürütücü (her yoklamada yeniden yaratılıp yıkılmaz); kapanışta shutdown_executor()."""
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _CLOSED:
            raise GitError("git yürütücüsü kapatıldı")
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="git-wt")
        return _EXECUTOR


def _submit(fn, *args):
    """Kilit altında gönderir: kapanışla yarışta RuntimeError yerine GitError."""
    with _EXECUTOR_LOCK:
        if _CLOSED:
            raise GitError("git yürütücüsü kapatıldı")
        global _EXECUTOR
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="git-wt")
        try:
            return _EXECUTOR.submit(fn, *args)
        except RuntimeError as e:
            raise GitError("git yürütücüsü kapatıldı") from e


def open_executor() -> None:
    global _CLOSED
    with _EXECUTOR_LOCK:
        _CLOSED = False


def shutdown_executor() -> None:
    global _EXECUTOR, _CLOSED
    with _EXECUTOR_LOCK:
        _CLOSED = True
        ex, _EXECUTOR = _EXECUTOR, None
    if ex is not None:
        ex.shutdown(wait=False, cancel_futures=True)


class GitError(Exception):
    """git çalıştırılamadı ya da zaman aşımı: durum bilinmiyor (git deposu olmamasından farklı)."""


def _has_git_marker(folder: Path | str) -> bool:
    d = Path(folder).resolve()
    return any((x / ".git").exists() for x in (d, *d.parents))


def _run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    """Zaman aşımında yalnız git'i değil süreç ağacını öldürür (sarmalayıcı/kanca çocukları yaşamasın)."""
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_ENV, stdin=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW)
    try:
        out, err = proc.communicate(timeout=timeout if timeout is not None else TIMEOUT_S)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=CREATE_NO_WINDOW, timeout=TIMEOUT_S)
        proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _git(folder: Path | str, *args: str) -> str | None:
    """Çıktıyı döndürür; klasör git deposu değilse ("not a git repository") None; çalışmazsa GitError."""
    try:
        r = _run([*GIT_CMD, "--no-optional-locks", "-C", str(folder), *args])
    except subprocess.TimeoutExpired as e:
        raise GitError("git zaman aşımı") from e
    except OSError as e:
        raise GitError(f"git çalıştırılamadı: {type(e).__name__}") from e
    if r.returncode != 0:
        # 128 hem "depo değil" hem bozuk depo/dubious ownership/kilit için döner; yalnız ilkini
        # ayırt etmek için stderr'e bakılır (LC_ALL=C sabit olduğundan metin İngilizce).
        err = r.stderr.decode("utf-8", errors="replace")
        if r.returncode == 128 and "cannot change to" in err:
            return None
        # Bozuk HEAD gibi durumlar da "not a git repository" der: yukarıda `.git` varsa depo bozuktur.
        if r.returncode == 128 and "not a git repository" in err and not _has_git_marker(folder):
            return None
        raise GitError(f"git çıkış kodu {r.returncode}")
    return r.stdout.decode("utf-8", errors="replace")


def _worktree_id(path: str) -> str:
    return hashlib.sha1(os.path.normcase(os.path.normpath(path)).encode("utf-8")).hexdigest()[:12]


def parse_status(text: str) -> dict:
    """Porcelain v2 çıktısından dal, ayrık HEAD, ahead/behind ve değişen dosya sayısı."""
    head: str | None = None
    ahead = behind = changed = 0
    for line in text.splitlines():
        if line.startswith("# branch.head "):
            head = line[len("# branch.head "):]
        elif line.startswith("# branch.ab "):
            a, b = line[len("# branch.ab "):].split()
            ahead, behind = int(a.lstrip("+")), int(b.lstrip("-"))
        elif line[:2] in ("1 ", "2 ", "u ", "? "):
            changed += 1
    detached = head == "(detached)"
    return {"branch": None if detached or head is None else head, "detached": detached,
            "ahead": ahead, "behind": behind, "changed": changed}


def parse_worktrees(text: str) -> list[p.Worktree]:
    """`worktree list --porcelain` blokları (boş satırla ayrılır). Çıplak (bare) kayıt atlanır."""
    out: list[p.Worktree] = []
    for block in text.split("\n\n"):
        path: str | None = None
        branch: str | None = None
        bare = False
        for line in block.splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree "):]  # splitlines satır sonunu atar; sondaki boşluk korunur
            elif line.startswith("branch "):
                branch = line[len("branch "):].strip().removeprefix("refs/heads/")
            elif line == "bare":
                bare = True
        if path and not bare:
            out.append(p.Worktree(id=_worktree_id(path), path=path, branch=branch))
    return out


def list_worktrees(folder: Path | str) -> list[p.Worktree]:
    """Deponun worktree listesi (ana + bağlı); git deposu değilse boş. P5 cwd denetimi bunu kullanır."""
    text = _git(folder, "worktree", "list", "--porcelain")
    return parse_worktrees(text) if text is not None else []


def read_git_status(folder: Path | str) -> p.GitStatus | None:
    """Klasörün git durumu; git deposu değilse None; git çalışmazsa GitError."""
    wt = _submit(list_worktrees, folder)  # iki süreç başlatma gecikmesi üst üste binmesin
    try:
        text = _git(folder, "status", "--porcelain=v2", "--branch")
    except BaseException:
        wt.cancel()
        raise
    try:
        worktrees = wt.result()
    except concurrent.futures.CancelledError as e:
        raise GitError("git yürütücüsü kapatıldı") from e
    if text is None:
        return None
    return p.GitStatus(**parse_status(text), worktrees=worktrees)
