"""P34: `worktree.list` ve `worktree.remove` komutları. Okuma/silme mantığı `git/worktrees.py`'de.

Kurallar: yalnız görünür projenin (vault.folders) ve kod kökü içindeki klasörün worktree'leri; istemci yol yollamaz,
kimlik git listesinden bulunur; silme komutu okuma token'ına açık değildir (auth.READ_COMMANDS'ta yok).
"""

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from . import paths, protocol as p
from .git import worktrees as wt
from .git.status import GitError
from .ws_control import ControlError

LOG = logging.getLogger("masa.worktree")


class WorktreeService:
    def __init__(self, cfg: Any, terminals: Any, roots: Any) -> None:
        self.cfg, self.terminals, self.roots = cfg, terminals, roots
        self._sem = asyncio.Semaphore(2)  # aynı anda en çok iki proje taranır
        self._inflight: dict[str, asyncio.Task] = {}
        self._remove_lock = asyncio.Lock()

    def _root(self, project_id: str) -> Path:
        root = self.roots().get(project_id)
        if root is None:
            raise ControlError("not_found", "proje yok")
        if not paths.under(root, self.cfg.code_root):
            raise ControlError("forbidden_cwd", "proje klasörü kod kökünün dışında")
        return Path(root)

    async def _collect(self, root: Path) -> wt.Collected | None:
        async with self._sem:
            try:
                return await asyncio.to_thread(wt.collect, root)
            except GitError as e:
                LOG.warning("worktree listesi okunamadı (%s)", e)
                raise ControlError("internal", "git okunamadı") from None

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

    async def remove(self, params: p.WorktreeRemoveParams) -> p.WorktreeRemoveResult:
        root = self._root(params.project_id)
        async with self._remove_lock:  # tek silme; denetim ile silme arasında başka silme araya girmez
            col = await self._collect(root)
            target = next((i for i in col.items if i.id == params.worktree_id), None) if col else None
            if col is None or target is None:
                raise ControlError("not_found", "worktree yok")
            self._attach(col, root)
            target = next(i for i in col.items if i.id == params.worktree_id)
            if (why := target.blocked_reason) is not None:
                raise ControlError("forbidden_cwd", f"Silinemez: {why}")
            lock = wt.norm(target.path)
            self.terminals.locked_paths.add(lock)  # bu andan sonra içinde yeni terminal açılamaz
            try:
                # kilitten sonra yeniden doğrula (denetim-silme yarışı): terminal arada açılmış/dosya değişmiş olabilir
                col2 = await self._collect(root)
                again = next((i for i in col2.items if i.id == params.worktree_id), None) if col2 else None
                if col2 is None or again is None:
                    raise ControlError("not_found", "worktree yok")
                self._attach(col2, root)
                if (why := again.blocked_reason) is not None:
                    raise ControlError("forbidden_cwd", f"Silinemez: {why}")
                main = col2.items[0].path
                try:
                    out = await asyncio.to_thread(wt.remove_worktree, main, again.path, again.branch or "")
                except (GitError, OSError) as e:
                    LOG.warning("worktree silinemedi: %s", type(e).__name__)
                    raise ControlError("busy", f"Silinemedi: {e}"[:300]) from None
                LOG.info("worktree silindi (%s)", "dal da" if out.branch_deleted else "dal kaldı")
                return p.WorktreeRemoveResult(removed=out.removed, branch_deleted=out.branch_deleted, message=out.message)
            finally:
                self.terminals.locked_paths.discard(lock)


def setup_worktrees(app: Any) -> WorktreeService:
    st = app.state
    svc = WorktreeService(st.config, st.terminals, st.vault.folders)
    st.worktrees = svc
    st.hub.register("worktree.list", svc.list)
    st.hub.register("worktree.remove", svc.remove)
    return svc
