"""W2-W: worktree görünümü için salt-okunur git işlevleri (ahead/behind, değişen dosyalar, diff).

Güvenlik: yalnız argüman listesi (shell yok), her komutta zaman aşımı + süreç ağacı öldürme, çıktı üst sınırı,
`--no-ext-diff --no-textconv` (depodaki yapılandırma bir program çalıştıramaz). Dosya yolu istemciden gelir ama
yalnız daemon'un o anda kendi hesapladığı dosya listesinde varsa kullanılır (keyfi yol / `..` yok).
Yazma işlemi yok: commit/push/silme bu modülde bulunmaz. Dosya adı ve içerik loglanmaz.
"""

import contextlib
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import status as gs
from .status import GitError

FILE_TIMEOUT_S = 8
DIFF_TIMEOUT_S = 10
MAX_FILES = 500
MAX_DIFF_BYTES = 200_000
MAX_DIFF_LINES = 3_000
DEADLINE_S = 8.0  # tüm proje için ahead/behind hesabının toplam süre sınırı; aşılan satırlar None kalır
CONCURRENCY = 4
_BASE = ["--no-optional-locks", "-c", "core.quotepath=false", "-c", "i18n.logOutputEncoding=UTF-8",
         "-c", "core.fsmonitor=false"]
_HEX = frozenset("0123456789abcdef")


def _git_cmd(folder: str, *args: str) -> list[str]:
    return [*gs.GIT_CMD, *_BASE, "-C", folder, *args]


def run_capped(cmd: list[str], timeout: float, max_bytes: int) -> tuple[int, bytes, bool]:
    """(çıkış kodu, stdout, kırpıldı). max_bytes aşılınca süreç ağacı öldürülür. Zaman aşımı GitError."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=gs._ENV,
                            stdin=subprocess.DEVNULL, creationflags=gs.CREATE_NO_WINDOW)
    timed_out = threading.Event()

    def kill() -> None:
        with contextlib.suppress(Exception):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=gs.CREATE_NO_WINDOW, timeout=gs.TIMEOUT_S)
        with contextlib.suppress(Exception):
            proc.kill()

    def on_timeout() -> None:
        timed_out.set()
        kill()

    timer = threading.Timer(timeout, on_timeout)
    timer.start()
    chunks: list[bytes] = []
    size = 0
    clipped = False
    try:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(65536)
            if not buf:
                break
            size += len(buf)
            chunks.append(buf)
            if size > max_bytes:
                clipped = True
                kill()
                break
    finally:
        timer.cancel()
        with contextlib.suppress(Exception):
            proc.stdout.close()
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)
    if timed_out.is_set() and not clipped:
        raise GitError("git zaman aşımı")
    data = b"".join(chunks)
    if clipped:
        data = data[:max_bytes]
    return (proc.returncode if proc.returncode is not None else -1), data, clipped


def _out(folder: str, *args: str, timeout: float = FILE_TIMEOUT_S, ok: tuple[int, ...] = (0,),
         max_bytes: int = 4_000_000) -> tuple[str, bool]:
    try:
        code, data, clipped = run_capped(_git_cmd(folder, *args), timeout, max_bytes)
    except OSError as e:
        raise GitError(f"git çalıştırılamadı: {type(e).__name__}") from e
    if code not in ok and not clipped:
        raise GitError(f"git çıkış kodu {code}")
    return data.decode("utf-8", errors="replace"), clipped


# --- ahead / behind ---

@dataclass
class Divergence:
    ahead: int | None = None  # worktree HEAD'inde olup tabanda olmayan commit
    behind: int | None = None  # tabanda olup worktree HEAD'inde olmayan commit
    fork_ts: int | None = None  # ortak atanın commit zamanı (Unix ms)


def resolve_base(main: str, base_ref: str | None) -> str | None:
    """Taban dalın (ana klasörün dalı; ayrık HEAD'de HEAD) tam sha'sı; çözülemezse None."""
    try:
        out, _ = _out(main, "rev-parse", "--verify", "--quiet", f"{base_ref or 'HEAD'}^{{commit}}",
                      timeout=gs.TIMEOUT_S)
    except GitError:
        return None
    sha = out.strip()
    return sha if len(sha) >= 40 and set(sha) <= _HEX else None


def _diverge_one(path: str, base: str) -> tuple[int | None, int | None, str | None]:
    try:
        out, _ = _out(path, "rev-list", "--left-right", "--count", f"{base}...HEAD", timeout=gs.TIMEOUT_S)
        left, _, right = out.strip().partition("\t")
        behind, ahead = int(left), int(right)
    except (GitError, ValueError):
        return None, None, None
    try:
        mb, _ = _out(path, "merge-base", base, "HEAD", timeout=gs.TIMEOUT_S)
        mb = mb.strip()
    except GitError:
        mb = ""
    return ahead, behind, (mb if mb and set(mb) <= _HEX else None)


def divergences(main: str, base_ref: str | None, items: list[tuple[str, str]]) -> tuple[dict[str, Divergence], bool]:
    """items: (kimlik, yol). Döner: kimlik -> Divergence, kısmi mi (süre sınırı aşıldı).
    Taban çözülemezse hepsi boş Divergence."""
    result = {k: Divergence() for k, _ in items}
    base = resolve_base(main, base_ref)
    if base is None or not items:
        return result, False
    deadline = time.monotonic() + DEADLINE_S

    def work(it: tuple[str, str]) -> tuple[str, int | None, int | None, str | None] | None:
        if time.monotonic() > deadline:
            return None
        a, b, mb = _diverge_one(it[1], base)
        return it[0], a, b, mb

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        rows = list(ex.map(work, items))
    partial = False
    forks: dict[str, list[str]] = {}
    for row in rows:
        if row is None:
            partial = True
            continue
        k, a, b, mb = row
        result[k].ahead, result[k].behind = a, b
        if mb:
            forks.setdefault(mb, []).append(k)
    if forks:
        with contextlib.suppress(GitError):
            text, _ = _out(main, "log", "--no-walk=unsorted", "--format=%H%x1f%ct", *sorted(forks))
            for line in text.splitlines():
                h, _, ct = line.partition("\x1f")
                if ct.isdigit():
                    for k in forks.get(h, []):
                        result[k].fork_ts = int(ct) * 1000
    return result, partial


# --- değişen dosyalar ---

@dataclass
class FileChange:
    path: str
    status: str  # M, A, D, ? (izlenmeyen), U (çakışma), T
    additions: int | None = None
    deletions: int | None = None
    binary: bool = False


@dataclass
class FileList:
    files: list[FileChange] = field(default_factory=list)
    truncated: bool = False


def _status_letter(xy: str) -> str:
    if xy == "??":
        return "?"
    if "U" in xy or xy in ("AA", "DD"):
        return "U"
    x, y = xy[0], xy[1]
    return x if x not in " ." else y


def _numstat(path: str, *args: str) -> dict[str, tuple[int | None, int | None]]:
    try:
        out, _ = _out(path, "diff", "--numstat", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", *args)
    except GitError:
        return {}
    res: dict[str, tuple[int | None, int | None]] = {}
    for rec in out.split("\0"):
        parts = rec.split("\t", 2)
        if len(parts) == 3:
            a, d, name = parts
            res[name.lstrip("\n")] = (int(a), int(d)) if a.isdigit() and d.isdigit() else (None, None)
    return res


def work_files(path: str) -> FileList:
    """Çalışma klasörü: HEAD'e göre değişen + izlenmeyen dosyalar (üst sınır MAX_FILES)."""
    out, clipped = _out(path, "status", "--porcelain=v1", "-z", "-uall", "--no-renames")
    stat = _numstat(path, "HEAD", "--")
    files: list[FileChange] = []
    truncated = clipped
    for rec in out.split("\0"):
        if len(rec) < 4 or rec[2] != " ":
            continue
        if len(files) >= MAX_FILES:
            truncated = True
            break
        name = rec[3:]
        letter = _status_letter(rec[:2])
        add, dele = stat.get(name, (None, None))
        files.append(FileChange(name, letter, add, dele, binary=(letter != "?" and name in stat and add is None)))
    files.sort(key=lambda f: f.path.lower())
    return FileList(files, truncated)


def branch_files(path: str, base: str) -> FileList:
    """Taban dalla ortak atadan bu yana HEAD'de değişen dosyalar (commit'lenmiş farklar)."""
    out, clipped = _out(path, "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                        f"{base}...HEAD", "--")
    stat = _numstat(path, f"{base}...HEAD", "--")
    toks = out.split("\0")
    files: list[FileChange] = []
    truncated = clipped
    i = 0
    while i + 1 < len(toks):
        st, name = toks[i], toks[i + 1]
        i += 2
        if not st or not name:
            continue
        if len(files) >= MAX_FILES:
            truncated = True
            break
        add, dele = stat.get(name, (None, None))
        files.append(FileChange(name, st[0], add, dele, binary=name in stat and add is None))
    files.sort(key=lambda f: f.path.lower())
    return FileList(files, truncated)


# --- diff ---

@dataclass
class DiffOut:
    text: str
    truncated: bool
    binary: bool


def safe_rel(path: str) -> bool:
    """Göreli; `..`, mutlak yol, sürücü harfi ve NUL içermeyen yol."""
    if not path or "\0" in path or len(path) > 4096:
        return False
    if os.path.isabs(path) or (len(path) > 1 and path[1] == ":") or path.startswith(("/", "\\")):
        return False
    return ".." not in path.replace("\\", "/").split("/")


def _outside(worktree: str, rel: str) -> bool:
    """Yol (silinmişse var olan en yakın üst klasörü) bağlantı üzerinden worktree dışına çıkıyor mu."""
    full = Path(worktree, rel)
    if os.path.islink(full):
        return True
    root = os.path.normcase(os.path.realpath(worktree))
    probe = full
    while not os.path.lexists(probe) and probe != probe.parent:
        probe = probe.parent
    real = os.path.normcase(os.path.realpath(probe))
    return not (real == root or real.startswith(root.rstrip("\\/") + os.sep))


def file_diff(worktree: str, f: FileChange, base: str | None, scope: str) -> DiffOut:
    """Tek dosyanın diff'i (kırpılır). `f` daemon'un kendi listesinden gelmelidir."""
    if not safe_rel(f.path):
        raise GitError("geçersiz yol")
    common = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "-U3"]
    if scope == "branch":
        if base is None:
            raise GitError("taban dal yok")
        args = [*common, f"{base}...HEAD", "--", f":(literal){f.path}"]
        ok: tuple[int, ...] = (0,)
    else:
        # çalışma klasöründen okunan her dosya (izlenmeyen VE izlenen): symlink ya da junction üzerinden worktree
        # dışına taşıyorsa okunmaz. Git junction'ı klasör sayar; `junc/x` izlenen dosya olarak da eklenebilir.
        if _outside(worktree, f.path):
            return DiffOut("(bağlantı: gösterilmiyor)", False, False)
        if f.status == "?":
            args = [*common, "--no-index", "--", "/dev/null", f.path]
            ok = (0, 1)
        else:
            args = [*common, "HEAD", "--", f":(literal){f.path}"]
            ok = (0,)
    text, clipped = _out(worktree, *args, timeout=DIFF_TIMEOUT_S, ok=ok, max_bytes=MAX_DIFF_BYTES)
    binary = text.startswith("Binary files ") or "\nBinary files " in text or "GIT binary patch" in text
    lines = text.split("\n")
    if len(lines) > MAX_DIFF_LINES:
        text, clipped = "\n".join(lines[:MAX_DIFF_LINES]), True
    return DiffOut(text, clipped, binary)
