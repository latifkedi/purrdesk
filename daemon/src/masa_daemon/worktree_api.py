"""P34: `worktree.list`, `worktree.remove`, `worktree.branches`, `worktree.create`, `worktree.prune`, `worktree.merge`,
`worktree.commit`, `worktree.check`.
Okuma/silme mantığı `git/worktrees.py`'de, oluşturma `git/worktree_create.py`'de, eksik kayıt temizliği
`git/worktree_prune.py`'de, ana dala birleştirme `git/worktree_merge.py`'de,
commit `git/worktree_commit.py`'de, birleştirme öncesi kontrol komutu `git/worktree_check.py`'de.

Kurallar: yalnız görünür projenin (vault.folders) ve kod kökü içindeki klasörün worktree'leri; istemci yol yollamaz,
kimlik git listesinden bulunur; hiçbiri okuma token'ına açık değildir (auth.READ_COMMANDS'ta yok).
Oluşturma, birleştirme ve commit uzun sürebilir ama kontrol soketi komutları sırayla işler: iş arka planda koşar, komut kısa bekleyip
"running" döner, aynı istek yinelenince sonuç alınır (bağlantı kopup geri gelse de).
"""

import asyncio
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths, protocol as p
from .git import worktree_commit as wco
from .git import worktree_create as wc
from .git import worktree_link as wl
from .git import worktree_check as wk
from .git import worktree_merge as wm
from .git import worktree_prune as wp
from .git import worktrees as wt
from .git.status import GitError
from .ws_control import ControlError

LOG = logging.getLogger("masa.worktree")
CREATE_WAIT_S = 2.0  # ilk istekte sonuç için beklenen süre
POLL_WAIT_S = 0.2  # yinelenen istekte (soket başka komutları bekletmesin)
JOB_KEEP_S = 120.0  # alınmamış sonuç bu kadar saklanır


@dataclass
class _Check:
    """Worktree başına son kontrol koşusu; sonuç daemon kapanana dek durur (pencere kapanıp açılınca görünsün)."""
    run: wk.CheckRun
    task: "asyncio.Task[wk.CheckOut]"
    finished_at: int | None = None


class WorktreeService:
    def __init__(self, cfg: Any, terminals: Any, roots: Any) -> None:
        self.cfg, self.terminals, self.roots = cfg, terminals, roots
        self._sem = asyncio.Semaphore(2)  # aynı anda en çok iki proje taranır
        self._inflight: dict[str, asyncio.Task] = {}
        self._remove_lock = asyncio.Lock()
        # (proje, dal, taban, bağla) -> (iş, bitiş anı); yalnız sonucu henüz alınmamış oluşturmalar
        self._creates: dict[tuple[str, str, str | None, bool], tuple[asyncio.Task[p.WorktreeCreateResult], list[float]]] = {}
        # (komut, istek) -> (iş, bitiş anı); birleştirme ve commit için aynı kural
        self._merges: dict[tuple[str, str], tuple[asyncio.Task[Any], list[float]]] = {}
        self._checks: dict[tuple[str, str], _Check] = {}  # (proje, worktree) -> son kontrol

    def _root(self, project_id: str) -> Path:
        root = self.roots().get(project_id)
        if root is None:
            raise ControlError("not_found", "proje yok", message_code="project_missing")
        if not paths.under(root, self.cfg.code_root):
            raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında",
                               message_code="project_outside_code_root")
        return Path(root)

    async def _collect(self, root: Path) -> wt.Collected | None:
        async with self._sem:
            try:
                return await asyncio.to_thread(wt.collect, root)
            except GitError as e:
                LOG.warning("worktree listesi okunamadı (%s)", e)
                raise ControlError("internal", "git okunamadı", message_code="git_unreadable") from None

    def _attach(self, col: wt.Collected, root: Path) -> None:
        live = [t for t in self.terminals.terminals.values() if not t.session.exited]
        for t in live:
            owners = [i for i in col.items if wt.is_inside(str(t.cwd), i.path)]
            if owners:  # en içteki worktree (ana klasör bağlı olanları da kapsar)
                max(owners, key=lambda i: len(wt.norm(i.path))).terminals.append(t.id)
        for i in col.items:
            reason = wt.blocked_reason(i, col.items, col.main_ref, self.cfg.code_root, root)
            i.removable, i.blocked_reason = reason is None, reason

    async def list(self, params: p.WorktreeListParams) -> p.WorktreeList:
        root = self._root(params.project_id)
        task = self._inflight.get(params.project_id)
        if task is None:  # eşzamanlı istekler tek taramayı paylaşır
            task = asyncio.ensure_future(self._collect(root))
            self._inflight[params.project_id] = task
            task.add_done_callback(lambda _t, k=params.project_id: self._inflight.pop(k, None))
        shared = await asyncio.shield(task)
        if shared is None:
            return p.WorktreeList(project_id=params.project_id, available=False, items=[])
        # paylaşılan tarama sonucu kopyalanır: terminaller her istekte kendi anındaki duruma göre eklenir
        col = wt.Collected([i.model_copy(deep=True) for i in shared.items], shared.truncated, shared.main_ref)
        self._attach(col, root)
        return p.WorktreeList(project_id=params.project_id, available=True, items=col.items, truncated=col.truncated)

    def _not_creating(self) -> None:
        """Oluşturma, birleştirme ve commit kilidi 60 sn tutabilir; soketi o kadar bekletmek yerine hemen söyle."""
        if any(not t.done() for t, _ in self._merges.values()):
            raise ControlError("busy", "Başka bir worktree işlemi sürüyor, bitince tekrar dene",
                               message_code="worktree_busy")
        if any(not t.done() for t, _ in self._creates.values()):
            raise ControlError("busy", "Yeni worktree hazırlanıyor, bitince tekrar dene", message_code="worktree_creating")

    async def branches(self, params: p.WorktreeBranchesParams) -> p.WorktreeBranches:
        root = str(self._root(params.project_id))
        try:
            names = await asyncio.to_thread(wc.local_branches, root)
            raws = await asyncio.to_thread(wc.raw_list, root)
        except GitError as e:
            LOG.warning("dal listesi okunamadı (%s)", type(e).__name__)
            raise ControlError("internal", "git okunamadı", message_code="git_unreadable") from None
        return p.WorktreeBranches(project_id=params.project_id, branches=names[:wc.MAX_BRANCHES],
                                  default=raws[0].branch if raws else None, truncated=len(names) > wc.MAX_BRANCHES)

    async def create(self, params: p.WorktreeCreateParams) -> p.WorktreeCreateResult:
        root = self._root(params.project_id)
        now = time.monotonic()
        for k in [k for k, (t, end) in self._creates.items() if t.done() and end and now - end[0] > JOB_KEEP_S]:
            del self._creates[k]
        key = (params.project_id, params.branch, params.base, params.link_deps, params.copy_env)
        job = self._creates.get(key)
        wait = POLL_WAIT_S
        if job is None:
            self._not_creating()
            if self._remove_lock.locked():
                raise ControlError("busy", "Başka bir worktree işlemi sürüyor, bitince tekrar dene",
                                   message_code="worktree_busy")
            wait = CREATE_WAIT_S
            job = (asyncio.create_task(self._create(root, params)), [])
            job[0].add_done_callback(lambda _t, end=job[1]: end.append(time.monotonic()))
            self._creates[key] = job
        done, _ = await asyncio.wait({job[0]}, timeout=wait)
        if not done:
            return p.WorktreeCreateResult(state="running")
        self._creates.pop(key, None)
        return job[0].result()

    async def _create(self, root: Path, params: p.WorktreeCreateParams) -> p.WorktreeCreateResult:
        loop, locks = asyncio.get_running_loop(), self.terminals.locked_paths
        held: list[str] = []

        def hold(dest: Path) -> None:  # hazırlanırken içinde terminal açılamaz (git yarım işi geri alabilir)
            held.append(paths.real_path(dest))
            loop.call_soon_threadsafe(locks.add, held[0])

        async with self._remove_lock:
            try:
                wid, path = await asyncio.to_thread(wc.create_worktree, str(root), self.cfg.code_root,
                                                    params.project_id, params.branch, params.base, hold)
                links, copies = wl.LinkOutcome(), wl.LinkOutcome()
                if params.copy_env:
                    try:
                        copies = await asyncio.to_thread(wl.copy_local_files, str(root), path)
                    except Exception as e:  # noqa: BLE001 - worktree hazır; kopyalama yan iş
                        LOG.warning("yerel dosyalar kopyalanamadı (%s)", type(e).__name__)
                if params.link_deps:
                    try:
                        links = await asyncio.to_thread(wl.link_dependencies, str(root), path)
                    except Exception as e:  # noqa: BLE001 - worktree hazır; bağlama yan iş, sonucu düşürmesin
                        LOG.warning("bağımlılık klasörleri bağlanamadı (%s)", type(e).__name__)
            except wc.Refused as e:
                LOG.info("worktree oluşturulmadı (%s)", e.reason)
                return p.WorktreeCreateResult(state="refused", reason=e.reason, detail=e.detail)
            finally:
                for lock in held:
                    locks.discard(lock)
        LOG.info("worktree oluşturuldu (bağlanan klasör: %d, kopyalanan dosya: %d)", len(links.linked), len(copies.linked))
        return p.WorktreeCreateResult(state="done", worktree_id=wid, path=path, linked=links.linked,
                                      link_skipped=links.skipped,
                                      copied=copies.linked, copy_skipped=copies.skipped)

    async def remove(self, params: p.WorktreeRemoveParams) -> p.WorktreeRemoveResult:
        root = self._root(params.project_id)
        return await self._shared("remove", params, lambda: self._remove(root, params)) or p.WorktreeRemoveResult(
            state="running", removed=False, branch_deleted=False, message="")

    async def _remove(self, root: Path, params: p.WorktreeRemoveParams) -> p.WorktreeRemoveResult:
        async with self._remove_lock:  # tek silme; denetim ile silme arasında başka silme araya girmez
            col = await self._collect(root)
            target = next((i for i in col.items if i.id == params.worktree_id), None) if col else None
            if col is None or target is None:
                raise ControlError("not_found", "worktree yok", message_code="worktree_missing")
            self._attach(col, root)
            target = next(i for i in col.items if i.id == params.worktree_id)
            check = self._checks.get((params.project_id, params.worktree_id))
            if check is not None and not check.task.done():  # koşan komut klasörü kilitler, silme yarıda kalırdı
                raise ControlError("busy", "Bu worktree'de kontrol komutu çalışıyor; önce durdur ya da bitmesini bekle",
                                   message_code="worktree_check_running")
            if (why := target.blocked_reason) is not None:
                raise ControlError("forbidden_cwd", f"Silinemez: {why}", message_code="worktree_remove_blocked",
                                   message_params={"why": why})
            lock = wt.norm(target.path)
            self.terminals.locked_paths.add(lock)  # bu andan sonra içinde yeni terminal açılamaz
            try:
                # kilitten sonra yeniden doğrula (denetim-silme yarışı): terminal arada açılmış/dosya değişmiş olabilir
                col2 = await self._collect(root)
                again = next((i for i in col2.items if i.id == params.worktree_id), None) if col2 else None
                if col2 is None or again is None:
                    raise ControlError("not_found", "worktree yok", message_code="worktree_missing")
                self._attach(col2, root)
                if (why := again.blocked_reason) is not None:
                    raise ControlError("forbidden_cwd", f"Silinemez: {why}", message_code="worktree_remove_blocked",
                                   message_params={"why": why})
                main = col2.items[0].path
                try:
                    out = await asyncio.to_thread(wt.remove_worktree, main, again.path, again.branch or "")
                except (GitError, OSError) as e:
                    LOG.warning("worktree silinemedi: %s", type(e).__name__)
                    raise ControlError("busy", f"Silinemedi: {e}"[:300], message_code="worktree_remove_failed",
                                       message_params={"why": str(e)[:280]}) from None
                LOG.info("worktree silindi (%s)", "dal da" if out.branch_deleted else "dal kaldı")
                return p.WorktreeRemoveResult(removed=out.removed, branch_deleted=out.branch_deleted, message=out.message)
            finally:
                self.terminals.locked_paths.discard(lock)

    async def prune(self, params: p.WorktreePruneParams) -> p.WorktreePruneResult:
        """Yalnız klasörü diskte olmayan ve onaylanan kayıtlar; hiçbir klasör ya da dal silinmez."""
        root = self._root(params.project_id)
        self._not_creating()
        async with self._remove_lock:
            live = [(t.worktree_id, str(t.cwd)) for t in self.terminals.terminals.values() if not t.session.exited]

            def in_use(wid: str, path: str) -> bool:
                return any(w == wid or wt.is_inside(cwd, path) for w, cwd in live)

            try:
                out = await asyncio.to_thread(wp.prune_missing, str(root), set(params.worktree_ids), in_use)
            except (GitError, OSError, subprocess.TimeoutExpired) as e:
                LOG.warning("worktree kayıtları temizlenemedi: %s", type(e).__name__)
                why = str(e)[:280] if isinstance(e, GitError) else "git okunamadı"
                raise ControlError("busy", f"Temizlenemedi: {why}", message_code="worktree_prune_failed",
                                   message_params={"why": why}) from None
        LOG.info("eksik worktree kaydı temizlendi: %d, korunan %d", out.removed, len(out.kept))
        return p.WorktreePruneResult(
            removed=out.removed, still_locked=out.still_locked,
            kept=[p.WorktreePruneKept(worktree_id=k.id, branch=k.branch, reason=k.reason) for k in out.kept])

    async def _shared(self, cmd: str, params: Any, start: Any) -> Any:
        """İşi arka planda başlatır ya da süren aynı isteğin işine bağlanır. None: hâlâ sürüyor."""
        now = time.monotonic()
        for k in [k for k, (t, end) in self._merges.items() if t.done() and end and now - end[0] > JOB_KEEP_S]:
            del self._merges[k]
        key = (cmd, params.model_dump_json())
        job = self._merges.get(key)
        wait = POLL_WAIT_S
        if job is None:
            self._not_creating()
            if self._remove_lock.locked():
                raise ControlError("busy", "Başka bir worktree işlemi sürüyor, bitince tekrar dene",
                                   message_code="worktree_busy")
            wait = CREATE_WAIT_S
            job = (asyncio.create_task(start()), [])
            job[0].add_done_callback(lambda _t, end=job[1]: end.append(time.monotonic()))
            self._merges[key] = job
        done, _ = await asyncio.wait({job[0]}, timeout=wait)
        if not done:
            return None
        self._merges.pop(key, None)
        return job[0].result()

    async def merge(self, params: p.WorktreeMergeParams) -> p.WorktreeMergeResult:
        root = self._root(params.project_id)
        return await self._shared("merge", params, lambda: self._merge(root, params)) or p.WorktreeMergeResult(state="running")

    async def commit(self, params: p.WorktreeCommitParams) -> p.WorktreeCommitResult:
        root = self._root(params.project_id)
        return await self._shared("commit", params, lambda: self._commit(root, params)) or p.WorktreeCommitResult(state="running")

    async def _commit(self, root: Path, params: p.WorktreeCommitParams) -> p.WorktreeCommitResult:
        async with self._remove_lock:
            col = await self._collect(root)
            item = next((i for i in col.items if i.id == params.worktree_id), None) if col else None
            if item is None or item.missing or item.prunable:
                raise ControlError("not_found", "worktree yok", message_code="worktree_missing")
            if not paths.under(item.path, self.cfg.code_root):
                raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında",
                                   message_code="project_outside_code_root")
            if item.branch is None:  # ayrık HEAD'deki commit hiçbir dalda kalmaz
                return p.WorktreeCommitResult(state="refused", reason="detached")
            try:
                n = await asyncio.to_thread(wco.commit_all, item.path, params.files, params.message.strip())
            except wc.Refused as e:
                LOG.info("worktree commit'lenmedi (%s)", e.reason)
                return p.WorktreeCommitResult(state="refused", reason=e.reason, detail=e.detail)
        LOG.info("worktree commit'lendi (%d dosya)", n)
        return p.WorktreeCommitResult(state="done", files=n)

    async def _merge(self, root: Path, params: p.WorktreeMergeParams) -> p.WorktreeMergeResult:
        def refused(reason: p.WorktreeMergeReason, detail: str | None = None, files: list[str] | None = None) -> p.WorktreeMergeResult:
            LOG.info("worktree birleştirilmedi (%s)", reason)
            return p.WorktreeMergeResult(state="refused", reason=reason, detail=detail, files=files or [])

        async with self._remove_lock:
            col = await self._collect(root)
            item = next((i for i in col.items if i.id == params.worktree_id), None) if col else None
            if col is None or item is None or item.is_main or item.missing or item.prunable:
                raise ControlError("not_found", "worktree yok", message_code="worktree_missing")
            # Proje klasörünün kendisi bir worktree olabilir: yazılacak klasör de kod kökünün içinde olmalı.
            target = item.path if params.direction == "from_base" else col.items[0].path
            if not paths.under(target, self.cfg.code_root):
                raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında",
                                   message_code="project_outside_code_root")
            if item.branch is None:
                return refused("detached")
            if col.main_ref != f"refs/heads/{params.base}":
                return refused("changed")
            try:
                if params.direction == "from_base":
                    out = await asyncio.to_thread(wm.merge_branch, item.path, item.branch, None, params.base)
                else:
                    out = await asyncio.to_thread(wm.merge_branch, col.items[0].path, params.base, item.path, item.branch)
            except wm.Conflict as e:
                return refused(e.reason, files=e.files)
            except wc.Refused as e:
                return refused(e.reason, e.detail)
        LOG.info("worktree birleştirildi (%s, %d commit)", params.direction, out.commits)
        return p.WorktreeMergeResult(state="done", commits=out.commits)


    async def check(self, params: p.WorktreeCheckParams) -> p.WorktreeCheckResult:
        key = (params.project_id, params.worktree_id)
        root = self._root(params.project_id)
        cur = self._checks.get(key)
        if params.action == "stop":
            if cur is not None and not cur.task.done():
                await asyncio.to_thread(cur.run.stop)
        elif params.action == "run":
            if params.command is None:
                raise ControlError("bad_request", "kontrol komutu boş", message_code="worktree_check_empty")
            if cur is not None and not cur.task.done():
                raise ControlError("busy", "Bu worktree'de kontrol komutu çalışıyor; önce durdur ya da bitmesini bekle",
                                   message_code="worktree_check_running")
            col = await self._collect(root)
            item = next((i for i in col.items if i.id == params.worktree_id), None) if col else None
            if item is None or item.missing or item.prunable:
                raise ControlError("not_found", "worktree yok", message_code="worktree_missing")
            if not paths.under(item.path, self.cfg.code_root):
                raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında",
                                   message_code="project_outside_code_root")
            if self._remove_lock.locked():
                raise ControlError("busy", "Başka bir worktree işlemi sürüyor, bitince tekrar dene",
                                   message_code="worktree_busy")
            if (again := self._checks.get(key)) is not cur and again is not None and not again.task.done():
                raise ControlError("busy", "Bu worktree'de kontrol komutu çalışıyor; önce durdur ya da bitmesini bekle",
                                   message_code="worktree_check_running")
            run = wk.CheckRun(item.path, params.command.strip(), self.cfg)
            cur = _Check(run, asyncio.create_task(asyncio.to_thread(run.run)))
            cur.task.add_done_callback(lambda _t, c=cur: setattr(c, "finished_at", int(time.time() * 1000)))
            self._checks[key] = cur
            LOG.info("worktree kontrolü başladı")
        if cur is None:
            return p.WorktreeCheckResult(state="idle")
        done, _ = await asyncio.wait({cur.task}, timeout=POLL_WAIT_S if params.action == "status" else CREATE_WAIT_S)
        if not done:
            return p.WorktreeCheckResult(state="running", command=cur.run.command)
        try:
            out = cur.task.result()
        except (OSError, ValueError) as e:  # kabuk bulunamadı, klasör gitti
            out = wk.CheckOut(False, None, False, False, f"{type(e).__name__}: komut başlatılamadı", 0)
        return p.WorktreeCheckResult(
            state="done", command=cur.run.command, ok=out.ok, exit_code=out.exit_code, timed_out=out.timed_out,
            stopped=out.stopped, output=out.output, duration_ms=out.duration_ms, finished_at=cur.finished_at)

    async def stop_checks(self) -> None:
        """Daemon kapanırken: süren kontroller arkada kalmasın."""
        live = [c for c in self._checks.values() if not c.task.done()]
        for c in live:
            await asyncio.to_thread(c.run.stop)
        if live:
            await asyncio.wait({c.task for c in live}, timeout=5)


def setup_worktrees(app: Any) -> WorktreeService:
    st = app.state
    svc = WorktreeService(st.config, st.terminals, st.vault.folders)
    st.worktrees = svc
    st.hub.register("worktree.list", svc.list)
    st.hub.register("worktree.remove", svc.remove)
    st.hub.register("worktree.branches", svc.branches)
    st.hub.register("worktree.create", svc.create)
    st.hub.register("worktree.prune", svc.prune)
    st.hub.register("worktree.merge", svc.merge)
    st.hub.register("worktree.commit", svc.commit)
    st.hub.register("worktree.check", svc.check)
    app.router.add_event_handler("shutdown", svc.stop_checks)
    return svc
