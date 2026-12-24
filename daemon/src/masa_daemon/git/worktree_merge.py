"""Worktree dalını ana klasörün dalına birleştirir (`git merge`) ya da ana dalı worktree'ye alır; yalnız kullanıcı onayıyla.

İki taraf da temiz değilse, ana klasörde yarım bir git işlemi varsa, birleştirme çakışacaksa ya da izlenmeyen
(yok sayılan dahil) bir dosyanın üstüne yazacaksa başlamaz. Yarıda kalan birleştirme yalnız hazırlık alanında bizim
birleştirmemizden başka hiçbir şey yoksa geri alınır (`git merge --abort`; git MERGE_HEAD'i yazamadan kesildiyse aynı
işi yapan `git reset --merge`): o arada bir ajanın `git add`lediği iş ya da kullanıcının kendi birleştirmesi silinmez.
`reset --hard`, `--force`, `stash` ve push yoktur. Kullanıcının terminalde yazacağı `git merge` ile aynıdır: deponun kendi kancaları da çalışır.
Yol istemciden gelmez; dosya adı ve dal adı loglanmaz.
"""

import contextlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field

from . import status as gs
from . import worktree_view as wv
from . import worktrees as wt
from .status import GitError
from .worktree_create import GitTimeout, Refused

MERGE_TIMEOUT_S = 60
# Bunlardan biri varsa ana klasörde kullanıcının yarım bıraktığı bir işlem vardır.
_IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "BISECT_LOG")


@dataclass
class MergeOut:
    commits: int  # ana dala gelen commit sayısı
    base: str


class Conflict(Refused):
    def __init__(self, files: list[str], reason: str = "conflict") -> None:
        super().__init__(reason)
        self.files = files


@dataclass
class _State:
    head: str
    busy: list[str] = field(default_factory=list)
    dirty: bool = False


def _git(folder: str, *args: str, timeout: float) -> str:
    """Kancaları kapatmayan yazma çağrısı (yalnız birleştirme ve geri alma için)."""
    try:
        r = gs._run([*gs.GIT_CMD, "-c", "core.quotepath=false", "-C", folder, *args], timeout)
    except subprocess.TimeoutExpired as e:
        raise GitTimeout("git zaman aşımı") from e
    except OSError as e:
        raise GitError(f"git çalıştırılamadı: {type(e).__name__}") from e
    if r.returncode != 0:
        text = (r.stderr.strip() or r.stdout.strip()).decode("utf-8", errors="replace")
        if "index.lock" in text:  # son satır kilidi elle silmeyi önerir; o an başka bir git (ör. ajan) çalışıyor olabilir
            raise GitError("index.lock: another git process is running, try again")
        raise GitError(text.splitlines()[-1][:300] if text else f"git çıkış kodu {r.returncode}")
    return r.stdout.decode("utf-8", errors="replace")


def _state(main: str) -> _State:
    head = wt._g(main, "rev-parse", "--verify", "HEAD").strip()
    busy = []
    for name in _IN_PROGRESS:
        path = wt._g(main, "rev-parse", "--git-path", name).strip()
        if os.path.lexists(os.path.join(main, path)):
            busy.append(name)
    # İzlenmeyen dosyalar engel değil: git, üstüne yazacaksa birleştirmeye zaten başlamaz.
    dirty = bool(wt._g(main, "status", "--porcelain=v1", "-uno", "--ignore-submodules=dirty").strip())
    return _State(head, busy, dirty)


def _conflicts(main: str, base_sha: str, tip: str) -> list[str] | None:
    with _scratch(main) as env:
        return None if env is None else wv._merge_conflicts(main, base_sha, env, tip)


@contextlib.contextmanager
def _scratch(main: str) -> Iterator[dict[str, str] | None]:
    """git'in hesapladığı nesneleri depo yerine geçici klasöre yazdıran ortam. None: önizleme yapılamaz."""
    with tempfile.TemporaryDirectory(prefix="masa-birlestirme-", ignore_cleanup_errors=True) as scratch:
        yield wv._merge_env(main, scratch)


def _plumb(main: str, env: dict[str, str], *args: str) -> str | None:
    """Geçici nesne deposuyla git çıktısı; hata, zaman aşımı ya da kırpılma None."""
    try:
        code, data, clipped = wv.run_capped(wv._git_cmd(main, *args), wv.FILE_TIMEOUT_S, 16_000_000, env)
    except (GitError, OSError):
        return None
    return None if clipped or code != 0 else data.decode("utf-8", errors="surrogateescape")


def _merged_tree(main: str, before: str, tip: str, env: dict[str, str]) -> str | None:
    """Çakışmasız birleşmenin ağacı. Çakışma, eski git ya da hata: None."""
    out = _plumb(main, env, "merge-tree", "--write-tree", "--no-messages", "-z", before, tip)
    return out.split("\0")[0].strip() or None if out else None


def _added(main: str, before: str, tip: str) -> list[str]:
    """Birleştirmenin `main`e yeni getireceği dosyalar."""
    diff = ("diff-tree", "-r", "--no-renames", "--diff-filter=A", "--name-only", "-z")
    out = None
    with _scratch(main) as env:
        if env is not None and (tree := _merged_tree(main, before, tip, env)):
            out = _plumb(main, env, *diff, before, tree)
    if out is None:  # önizleme yok: dalın ayrıldığı yerden beri eklediği her dosya (dar değil, geniş küme)
        base = wt._g(main, "merge-base", before, tip).split()[0]
        out = wt._g(main, *diff, base, tip)
    return [n for n in out.split("\0") if n]


def _would_overwrite(main: str, names: list[str]) -> list[str]:
    """Diskte duran ama git'in izlemediği, birleştirmenin üstüne yazacağı yollar. git, yok sayılan dosyayı (`.env` gibi)
    sormadan ezer; izlenen dosyanın adı ya da türü değişiyorsa (README/readme, klasör yerine dosya) engel değildir."""
    probe: list[str] = []
    blocked: set[str] = set()
    checked: dict[str, bool] = {"": True}  # üst klasör -> diskte klasör ya da yok
    for name in names:
        head = os.path.dirname(name)
        chain = []
        while head not in checked:
            chain.append(head)
            head = os.path.dirname(head)
        for d in reversed(chain):
            full = os.path.join(main, d)
            checked[d] = not os.path.lexists(full) or (os.path.isdir(full) and not os.path.islink(full) and not os.path.isjunction(full))
            if not checked[d]:
                blocked.add(d)
        if os.path.lexists(os.path.join(main, name)):
            probe.append(name)
    probe += sorted(blocked)
    found: list[str] = []
    for i in range(0, len(probe), 50):  # `-o`: izlenmeyenler, yok sayılanlar dahil
        out = wt._g(main, "--literal-pathspecs", "ls-files", "-o", "-z", "--", *probe[i:i + 50])
        found += [n for n in out.split("\0") if n]
    return found[:wv.MAX_CONFLICTS]


def _only_ours(main: str, before: str, tip: str, timed_out: bool) -> bool:
    """Hazırlık alanı, bizim birleştirmemizin bırakacağıyla aynı mı? Değilse geri alma başkasının işini silerdi."""
    with _scratch(main) as env:
        if env is not None and (tree := _merged_tree(main, before, tip, env)):
            index = os.path.join(main, wt._g(main, "rev-parse", "--git-path", "index").strip())
            copy = os.path.join(env["GIT_OBJECT_DIRECTORY"], "masa-index")
            shutil.copyfile(index, copy)  # kopyadan okunur: asıl dizin kilitlenmez
            return (_plumb(main, {**env, "GIT_INDEX_FILE": copy}, "write-tree") or "").strip() == tree
    if timed_out:  # beklenen ağaç bilinmiyor ve arada dakikalar geçti: dokunma
        return False
    # Çakışma ancak birleştirirken görüldü: git hemen döner. Hazırlananlar dalın değiştirdiği dosyalardan mı ibaret?
    names = ("diff-index", "--cached", "--no-renames", "--name-only", "-z", before)
    base = wt._g(main, "merge-base", before, tip).split()[0]
    ours = set(wt._g(main, "diff-tree", "-r", "--no-renames", "--name-only", "-z", base, tip).split("\0"))
    return set(wt._g(main, *names).split("\0")) <= ours | {""}


def _merge_head(main: str) -> str:
    path = os.path.join(main, wt._g(main, "rev-parse", "--git-path", "MERGE_HEAD").strip())
    with open(path, encoding="ascii", errors="replace") as f:
        return f.read().strip()


def _landed(main: str, tip: str) -> bool:
    """Birleştirme bitmiş, yalnız ardından koşan kanca (`post-merge`) mi asılı kalmış?"""
    with contextlib.suppress(GitError, OSError):
        wt._g(main, "merge-base", "--is-ancestor", tip, "HEAD")
        if _state(main).busy == ["MERGE_HEAD"] and _merge_head(main) == tip:
            _git(main, "merge", "--quit", timeout=MERGE_TIMEOUT_S)  # git bu izi kancadan sonra silerdi; dosyalara dokunmaz
        return not _state(main).busy
    return False


def _roll_back(main: str, before: str, tip: str, timed_out: bool) -> bool:
    """Bizim başlattığımız birleştirmeyi geri alır. True: ana klasör başladığı commit'te ve temiz.
    Refused("main_busy"): o arada kullanıcı kendi birleştirmesini başlatmış, ona dokunulmadı."""
    with contextlib.suppress(GitError, OSError):
        now = _state(main)
        if now.head != before:
            return False
        if "MERGE_HEAD" in now.busy:
            if _merge_head(main) != tip:
                raise Refused("main_busy")
            if not _only_ours(main, before, tip, timed_out):
                return False
            _git(main, "merge", "--abort", timeout=MERGE_TIMEOUT_S)
            now = _state(main)
        elif now.dirty and not now.busy and _only_ours(main, before, tip, True):
            _git(main, "reset", "--merge", before, timeout=MERGE_TIMEOUT_S)
            now = _state(main)
        return now.head == before and not now.busy and not now.dirty
    return False


def merge_branch(main: str, main_branch: str, path: str | None, branch: str) -> MergeOut:
    """`branch`i `main` klasöründeki `main_branch`e birleştirir. `path`: temiz olması gereken kaynak klasör (None: bakılmaz).
    Engelleyici: iş parçacığında ve servis kilidi altında çağır. Ret: Refused (çakışmada Conflict)."""
    try:
        if wt._g(main, "symbolic-ref", "--quiet", "HEAD").strip() != f"refs/heads/{main_branch}":
            raise Refused("changed")
        before = _state(main)
        if before.busy:
            raise Refused("main_busy")
        if before.dirty:
            raise Refused("main_dirty")
        if path is not None and wt._g(path, "status", "--porcelain=v1", "--untracked-files=normal").strip():
            raise Refused("dirty")
        tip = wt._g(main, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").strip()
        commits = int(wt._g(main, "rev-list", "--count", f"{before.head}..{tip}").strip())
        if commits == 0:
            raise Refused("nothing")
        files = _conflicts(main, before.head, tip)
        lost = [] if files else _would_overwrite(main, _added(main, before.head, tip))
    except (GitError, ValueError, OSError, IndexError) as e:
        raise Refused("failed", str(e) if isinstance(e, GitError) else None) from e
    if files:
        raise Conflict(files)
    if lost:
        raise Conflict(lost, "overwrite")
    try:
        # Bakılan commit verilir: dal o arada ilerlediyse denetlenmeyen iş gelmesin. İleti bu yüzden elle yazılır.
        _git(main, "merge", "--no-edit", "--no-autostash", "--commit", "--no-squash",
             "-m", f"Merge branch '{branch}'" + ("" if path is not None else f" into {main_branch}"), tip, timeout=MERGE_TIMEOUT_S)
    except GitError as e:
        names: list[str] = []
        with contextlib.suppress(GitError):  # önizleme yapılamadıysa (eski git) çakışma ancak burada görülür
            out = wt._g(main, "diff", "--name-only", "--diff-filter=U", "-z")
            names = [n for n in out.split("\0") if n][:wv.MAX_CONFLICTS]
        if isinstance(e, GitTimeout) and _landed(main, tip):
            return MergeOut(commits, main_branch)
        clean = _roll_back(main, before.head, tip, isinstance(e, GitTimeout))
        if names and clean:
            raise Conflict(names) from e
        if isinstance(e, GitTimeout):
            raise Refused("timeout" if clean else "timeout_partial") from e
        raise Refused("failed" if clean else "failed_partial", str(e)) from e
    try:
        wt._g(main, "merge-base", "--is-ancestor", tip, "HEAD")
    except GitError as e:
        raise Refused("failed_partial") from e
    return MergeOut(commits, main_branch)
