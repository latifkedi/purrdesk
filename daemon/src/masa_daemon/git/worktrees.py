"""P34: worktree listesi (dal, değişen, son commit, birleşme, kilit) ve güvenli silme.

Yalnız okuma işlevleri `status.py`'nin kurallarını izler (D8): zaman aşımı, süreç ağacı öldürme, pencere yok,
eşzamanlılık sınırı (CONCURRENCY). Kimlik git'in kendi listesinden türer; istemci yol veremez.
Silme asla `--force` / `-D` kullanmaz; hedef klasördeki junction/symlink'ler önce ayrılır, çünkü Windows'ta
bir bağlantının içinden silme hedefin içeriğine uzanabilir (ör. ui\\node_modules -> ana deponun node_modules'ü).
"""

import contextlib
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .. import protocol as p
from . import status as gs
from .status import GitError, _worktree_id, parse_status

MAX_ITEMS = 100  # üstü kesilir (truncated); 50+ worktree sorunsuz
CONCURRENCY = 4  # aynı anda en çok bu kadar `git status`
REMOVE_TIMEOUT_S = 600  # büyük node_modules dakikalar sürer; yarıda kesilen silme eksik dosyalı klasör bırakır
DEEP_WALK = 400_000  # bağımlılık/derleme klasörlerindeki ek tarama; aşılırsa bulunanla yetinilir (git bağlantının içine inmez)
MAX_WALK = 200_000  # bağlantı taraması üst sınırı; aşılırsa silme reddedilir (güvenli taraf)
_SKIP_DESCEND = frozenset({".git", "node_modules", ".venv", "target"})
_HEX = frozenset("0123456789abcdef")


@dataclass
class Raw:
    path: str
    head: str | None = None
    branch: str | None = None
    detached: bool = False
    bare: bool = False
    locked: bool = False
    lock_reason: str | None = None
    prunable: bool = False


@dataclass
class Collected:
    items: list[p.WorktreeInfo] = field(default_factory=list)
    truncated: bool = False
    main_ref: str | None = None  # ana klasörün dalı (refs/heads/...); ayrık HEAD'de None


def parse_z(text: str) -> list[Raw]:
    """`worktree list --porcelain -z`: alanlar NUL ile biter, kayıtlar boş alanla ayrılır. Çıplak kayıt atlanır."""
    out: list[Raw] = []
    cur: Raw | None = None
    for fld in [*text.split("\0"), ""]:
        if fld == "":
            if cur is not None and not cur.bare:
                out.append(cur)
            cur = None
            continue
        key, _, val = fld.partition(" ")
        if key == "worktree":
            cur = Raw(path=val)
        elif cur is None:
            continue
        elif key == "HEAD":
            cur.head = val
        elif key == "branch":
            cur.branch = val.removeprefix("refs/heads/")
        elif key == "detached":
            cur.detached = True
        elif key == "bare":
            cur.bare = True
        elif key == "locked":
            cur.locked, cur.lock_reason = True, (val or None)
        elif key == "prunable":
            cur.prunable = True
    return out


def _g(folder: str, *args: str, timeout: float | None = None) -> str:
    """git çıktısı; hata/zaman aşımı GitError (hata metni içerik sızdırmaz)."""
    try:
        r = gs._run([*gs.GIT_CMD, "--no-optional-locks", "-c", "core.quotepath=false",
                     "-c", "i18n.logOutputEncoding=UTF-8", "-C", folder, *args], timeout)
    except subprocess.TimeoutExpired as e:
        raise GitError("git zaman aşımı") from e
    except OSError as e:
        raise GitError(f"git çalıştırılamadı: {type(e).__name__}") from e
    if r.returncode != 0:
        raise GitError(r.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1][:300]
                       if r.stderr.strip() else f"git çıkış kodu {r.returncode}")
    return r.stdout.decode("utf-8", errors="replace")


def norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def is_inside(path: str, parent: str) -> bool:
    a, b = norm(path), norm(parent)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _commits(main: str, raws: list[Raw]) -> dict[str, p.WorktreeCommit]:
    shas = sorted({r.head for r in raws if r.head and set(r.head) <= _HEX and set(r.head) != {"0"}})
    if not shas:
        return {}
    try:
        text = _g(main, "log", "--no-walk=unsorted", "--format=%H%x1f%h%x1f%ct%x1f%s", *shas)
    except GitError:
        return {}
    out: dict[str, p.WorktreeCommit] = {}
    for line in text.splitlines():
        parts = line.split("\x1f", 3)
        if len(parts) == 4 and parts[2].isdigit():
            out[parts[0]] = p.WorktreeCommit(hash=parts[1], subject=parts[3][:160], ts=int(parts[2]) * 1000)
    return out


def _merged(main: str, main_ref: str | None) -> set[str] | None:
    if main_ref is None:
        return None
    try:
        text = _g(main, "for-each-ref", f"--merged={main_ref}", "--format=%(refname)", "refs/heads")
    except GitError:
        return None
    return {line.removeprefix("refs/heads/") for line in text.splitlines() if line}


def _changed(path: str) -> int | None:
    try:
        # Depoda `status.showUntrackedFiles=no` varsa git yeni dosyaları söylemez, silerken de saymazdı: açıkça istenir.
        return parse_status(_g(path, "status", "--porcelain=v2", "--branch", "--untracked-files=normal"))["changed"]
    except GitError:
        return None


def collect(root: Path | str) -> Collected | None:
    """Deponun worktree'leri; git deposu değilse None; git çalışmazsa GitError. Engelleyici: iş parçacığında çağır."""
    text = gs._git(root, "worktree", "list", "--porcelain", "-z")
    if text is None:
        return None
    raws = parse_z(text)
    if not raws:
        return Collected()
    main = raws[0].path
    main_ref = f"refs/heads/{raws[0].branch}" if raws[0].branch and not raws[0].detached else None
    truncated = len(raws) > MAX_ITEMS
    shown = raws[:MAX_ITEMS]
    merged = _merged(main, main_ref)
    commits = _commits(main, shown)
    present = [r for r in shown if os.path.isdir(r.path) and not r.prunable]
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        changes = dict(zip((r.path for r in present), ex.map(lambda r: _changed(r.path), present)))
    items: list[p.WorktreeInfo] = []
    for i, r in enumerate(shown):
        missing = not os.path.isdir(r.path)
        branch = None if r.detached else r.branch
        items.append(p.WorktreeInfo(
            id=_worktree_id(r.path), path=r.path, branch=branch, detached=r.detached or branch is None,
            is_main=i == 0, missing=missing, prunable=r.prunable, locked=r.locked,
            lock_reason=(r.lock_reason or None) and r.lock_reason[:200],
            changed=changes.get(r.path), commit=commits.get(r.head or ""),
            merged=None if merged is None or branch is None else branch in merged,
            terminals=[], removable=False, blocked_reason=None))
    return Collected(items, truncated, main_ref)


def blocked_reason(item: p.WorktreeInfo, all_items: list[p.WorktreeInfo], main_ref: str | None,
                   code_root: Path | str | None = None, project_root: Path | str | None = None) -> str | None:
    """Silme engeli (Türkçe, gösterim için); None = silinebilir. Sunucu silerken de aynı işlevi kullanır."""
    if item.is_main:
        return "Ana klasör silinemez"
    if project_root is not None and is_inside(str(project_root), item.path):
        return "Proje klasörünü içeriyor"
    if code_root is not None and not is_inside(item.path, str(code_root)):
        return "Kod kökünün dışında"
    if item.locked:
        return "Kilitli" + (f": {item.lock_reason}" if item.lock_reason else "")
    if item.missing or item.prunable:
        return "Klasör diskte yok"
    if item.terminals:
        return "İçinde terminal çalışıyor"
    if any(o.id != item.id and is_inside(o.path, item.path) for o in all_items):
        return "İçinde başka worktree var"
    if item.branch is None:
        return "Dal yok (ayrık HEAD)"
    if main_ref is None:
        return "Ana klasör ayrık HEAD: birleşme belirlenemez"
    if item.changed is None:
        return "Durum okunamadı"
    if item.changed > 0:
        return f"Değişiklik var ({item.changed})"
    if item.merged is not True:
        return "Ana dala birleşmemiş"
    return None


# --- silme ---

def find_links(root: str) -> list[str]:
    """Klasörün altındaki junction/symlink yolları. Bağlantıların içine inmez. Üst sınır aşılırsa OSError (silme
    reddedilir). Büyük klasörler (.git, node_modules, .venv, target) en son, kendi sınırıyla taranır: içlerinde kalan
    bağlantı yüzünden git klasörü geride bırakır, ama sınıra takılırsa silme yine de denenir."""
    found: list[str] = []
    stack = [root]
    deep: list[str] = []
    seen = 0
    while stack or deep:
        late = not stack
        cur = (stack or deep).pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except FileNotFoundError:
            continue
        for e in entries:
            seen += 1
            if late and seen > MAX_WALK + DEEP_WALK:
                return found
            if not late and seen > MAX_WALK:
                raise OSError("klasör çok büyük: bağlantı taraması bitmedi")
            if e.is_junction() or e.is_symlink():
                found.append(e.path)
            elif e.is_dir(follow_symlinks=False):
                (deep if late or e.name.lower() in _SKIP_DESCEND else stack).append(e.path)
    return found


def _drop_link(path: str) -> tuple[str | None, bool]:
    """Bağlantıyı (hedefe dokunmadan) kaldırır; geri koymak için (ham hedef, dizin bağlantısı mı) döndürür."""
    is_junction = os.path.isjunction(path)
    target = os.readlink(path) if os.path.islink(path) or is_junction else None
    dir_link = is_junction or os.path.isdir(path)
    try:
        os.rmdir(path)  # Windows: dizin bağlantısı/junction yalnız bağlantıyı siler, hedefin içeriğine dokunmaz
    except OSError:
        os.unlink(path)
    return target, dir_link


def _restore_link(path: str, target: str | None, junction: bool = True, dir_link: bool = True) -> None:
    """Ayrılan bağlantıyı aynı türde ve aynı ham hedefle geri koyar (göreli hedef göreli kalır)."""
    if target is None or os.path.lexists(path):
        return
    with contextlib.suppress(Exception):
        if junction:
            import _winapi  # type: ignore[import-not-found]

            _winapi.CreateJunction(target.removeprefix("\\\\?\\"), path)
            return
        os.symlink(target, path, target_is_directory=dir_link)


def _tracked(path: str) -> set[str]:
    """Worktree'de git'in izlediği yollar (normcase, mutlak). İzlenen symlink'i git kendisi siler; ayrılmaz."""
    text = _g(path, "ls-files", "-z")
    return {norm(os.path.join(path, rel)) for rel in text.split("\0") if rel}


# Silinince yeniden üretilebilen, git'in yok saydığı klasör/dosyalar; bunların dışındaki yok sayılan dosyalar
# (.env, yerel veritabanı, not) `git worktree remove` ile uyarısız silinir, bu yüzden silme reddedilir.
_YENIDEN_URETILEBILIR = frozenset({
    "node_modules", ".venv", "venv", "target", "__pycache__", "dist", "build", ".pytest_cache",
    ".ruff_cache", ".mypy_cache", ".next", ".turbo", ".cache", "coverage", ".parcel-cache",
})


def _same_file(a: str, b: str) -> bool:
    """İki sıradan dosya bayt bayt aynı mı? Okunamayan, bağlantı ya da büyük dosya: değil."""
    try:
        if os.path.islink(a) or os.path.islink(b) or not os.path.isfile(a) or not os.path.isfile(b):
            return False
        if os.path.getsize(a) != os.path.getsize(b) or os.path.getsize(a) > 5 * 1024 * 1024:
            return False
        with open(a, "rb") as x, open(b, "rb") as y:
            return x.read() == y.read()
    except OSError:
        return False


def valuable_ignored(path: str, main: str | None = None) -> list[str]:
    """Git'in yok saydığı ama yeniden üretilemeyecek dosya/klasörler (göreli yol); en çok 20. `main` verilirse ana
    klasörde birebir aynısı duran dosya sayılmaz (worktree açılırken kopyalanan `.env`): silinince bir şey kaybolmaz."""
    text = _g(path, "status", "--porcelain=v1", "-z", "--ignored=matching", "--untracked-files=normal")
    out: list[str] = []
    for rec in text.split("\0"):
        if not rec.startswith("!! "):
            continue
        rel = rec[3:]
        parts = [x for x in rel.replace("\\", "/").split("/") if x]
        if not parts or any(x.lower() in _YENIDEN_URETILEBILIR for x in parts):
            continue
        if parts[-1].lower().endswith((".pyc", ".pyo")):
            continue
        if main is not None and _same_file(os.path.join(path, *parts), os.path.join(main, *parts)):
            continue
        out.append(rel)
        if len(out) >= 20:
            break
    return out


LEFTOVER = "; klasörün tamamı silinemedi (bir program kullanıyor), kalanı elle silinebilir: "  # arayüz bu metni tanır


@dataclass
class RemoveOutcome:
    removed: bool
    branch_deleted: bool
    message: str


def _registered(main: str, path: str) -> bool:
    try:
        return any(norm(r.path) == norm(path) for r in parse_z(_g(main, "worktree", "list", "--porcelain", "-z")))
    except GitError:
        return True


def remove_worktree(main: str, path: str, branch: str) -> RemoveOutcome:
    """Önkoşullar (birleşmiş, temiz, kilitsiz, terminalsiz) çağıranda doğrulanmıştır. Sıra: bağlantıları ayır ->
    `git worktree remove` (--force yok) -> `git branch -d` (-D yok). Hata olursa bağlantılar geri konur."""
    links = find_links(path)  # tarama bitmezse OSError: hiçbir şey silinmedi
    korunacak = valuable_ignored(path, main)  # git hatasında GitError: hiçbir şey silinmedi
    if korunacak:
        ornek = ", ".join(korunacak[:3]) + (" …" if len(korunacak) > 3 else "")
        raise GitError(f"Git'in yok saydığı dosyalar silinirdi ({len(korunacak)}): {ornek}. Önce taşı ya da sil.")
    tracked = _tracked(path)
    links = [ln for ln in links if norm(ln) not in tracked]  # izlenen symlink'i git kendisi kaldırır
    dropped: list[tuple[str, str | None, bool, bool]] = []
    try:
        for ln in links:
            junc = os.path.isjunction(ln)
            target, dir_link = _drop_link(ln)
            dropped.append((ln, target, junc, dir_link))
    except OSError as e:
        for ln, tg, junc, dl in dropped:
            _restore_link(ln, tg, junc, dl)
        raise GitError(f"bağlantı ayrılamadı: {type(e).__name__}") from e
    left = ""
    try:
        # git son denetimini kendi `status`uyla yapar: depo ayarı izlenmeyen dosyayı gizlerse onu da silerdi
        _g(main, "-c", "status.showUntrackedFiles=normal", "worktree", "remove", "--", path, timeout=REMOVE_TIMEOUT_S)
    except GitError:
        if _registered(main, path):
            for ln, tg, junc, dl in dropped:
                _restore_link(ln, tg, junc, dl)
            raise
        # Bir program klasörü ya da içindeki bir dosyayı tutuyorsa git kalanını ve kaydı yine de siler: worktree artık yok.
        # "Silinemedi" demek yanlış olurdu, dal da listede görünmeden kalırdı.
        left = f"{LEFTOVER}{path}"
    try:
        _g(main, "branch", "-d", "--", branch, timeout=REMOVE_TIMEOUT_S)
    except GitError as e:
        return RemoveOutcome(True, False, f"Worktree silindi; dal silinemedi ({e}){left}")
    return RemoveOutcome(True, True, f"Worktree ve dal silindi{left}")
