"""W2-W: `worktree.overview`, `worktree.files`, `worktree.diff` (salt okunur).

Kural: istemci yol yollamaz; worktree kimliği git'in kendi listesinden bulunur, proje yalnız görünür projelerdendir
(WorktreeService._root: kod kökü içinde). Dosya yolu yalnız daemon'un o an hesapladığı listede varsa diff alınır.
Okuma token'ına açık değildir (diff sır içerebilir). Sonuçlar kısa süre önbelleğe alınır; eşzamanlı istekler
tek taramayı paylaşır; ağır işler iş parçacığında koşar (olay döngüsü donmaz).
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import protocol as p
from .git import worktree_view as wv
from .git import worktrees as wt
from .git.status import GitError
from .worktree_api import WorktreeService
from .ws_control import ControlError

LOG = logging.getLogger("masa.worktree")
CACHE_TTL_S = 8.0
CACHE_MAX = 32


@dataclass
class _Snap:
    at: float
    col: wt.Collected | None
    div: dict[str, wv.Divergence]
    partial: bool


class WorktreeViewService:
    def __init__(self, base: WorktreeService) -> None:
        self.base = base
        self._cache: dict[str, _Snap] = {}
        self._inflight: dict[str, asyncio.Task] = {}

    # --- ortak ---

    async def _compute(self, root: Path) -> _Snap:
        col = await self.base._collect(root)
        if col is None or not col.items:
            return _Snap(time.monotonic(), col, {}, False)
        main = col.items[0].path
        todo = [(i.id, i.path) for i in col.items if not i.is_main and not i.missing and not i.prunable]
        try:
            async with self.base._sem:
                div, partial = await asyncio.to_thread(wv.divergences, main, col.main_ref, todo)
        except GitError:
            div, partial = {}, False
        return _Snap(time.monotonic(), col, div, partial)

    async def _snapshot(self, project_id: str, root: Path, refresh: bool) -> _Snap:
        hit = self._cache.get(project_id)
        if hit is not None and not refresh and time.monotonic() - hit.at < CACHE_TTL_S:
            return hit
        task = self._inflight.get(project_id)
        if task is None:
            task = asyncio.ensure_future(self._compute(root))
            self._inflight[project_id] = task
            task.add_done_callback(lambda _t, k=project_id: self._inflight.pop(k, None))
        snap = await asyncio.shield(task)
        if len(self._cache) >= CACHE_MAX:
            self._cache.pop(min(self._cache, key=lambda k: self._cache[k].at), None)
        self._cache[project_id] = snap
        return snap

    # --- komutlar ---

    async def overview(self, params: p.WorktreeOverviewParams) -> p.WorktreeOverview:
        root = self.base._root(params.project_id)
        snap = await self._snapshot(params.project_id, root, params.refresh)
        if snap.col is None:
            return p.WorktreeOverview(project_id=params.project_id, available=False, items=[])
        # paylaşılan sonuç kopyalanır; terminaller her istekte kendi anındaki duruma göre eklenir
        col = wt.Collected([i.model_copy(deep=True) for i in snap.col.items], snap.col.truncated, snap.col.main_ref)
        self.base._attach(col, root)
        items = []
        for i in col.items:
            d = snap.div.get(i.id)
            if i.is_main:
                d = wv.Divergence(0, 0, None)
            items.append(p.WorktreeViewItem(info=i, ahead=d.ahead if d else None, behind=d.behind if d else None,
                                            fork_ts=d.fork_ts if d else None))
        base_branch = col.main_ref.removeprefix("refs/heads/") if col.main_ref else None
        return p.WorktreeOverview(project_id=params.project_id, available=True, base_branch=base_branch, items=items,
                                  truncated=col.truncated, partial=snap.partial,
                                  generated_at=int(time.time() * 1000))

    async def _target(self, project_id: str, worktree_id: str) -> tuple[Path, wt.Collected, p.WorktreeInfo]:
        root = self.base._root(project_id)
        col = await self.base._collect(root)
        item = next((i for i in col.items if i.id == worktree_id), None) if col else None
        if col is None or item is None:
            raise ControlError("not_found", "worktree yok")
        if item.missing or item.prunable or not os.path.isdir(item.path):
            raise ControlError("not_found", "worktree klasörü diskte yok")
        return root, col, item

    async def _files(self, col: wt.Collected, item: p.WorktreeInfo, scope: str) -> tuple[wv.FileList, str | None]:
        base_sha: str | None = None
        try:
            async with self.base._sem:
                if scope == "branch":
                    if item.is_main:
                        return wv.FileList(), None
                    base_sha = await asyncio.to_thread(wv.resolve_base, col.items[0].path, col.main_ref)
                    if base_sha is None:
                        raise ControlError("not_found", "taban dal çözülemedi")
                    return await asyncio.to_thread(wv.branch_files, item.path, base_sha), base_sha
                return await asyncio.to_thread(wv.work_files, item.path), None
        except GitError as e:
            LOG.warning("worktree dosya listesi okunamadı (%s)", e)
            raise ControlError("internal", "git okunamadı") from None

    async def files(self, params: p.WorktreeFilesParams) -> p.WorktreeFiles:
        _, col, item = await self._target(params.project_id, params.worktree_id)
        fl, _ = await self._files(col, item, params.scope)
        return p.WorktreeFiles(
            project_id=params.project_id, worktree_id=params.worktree_id, scope=params.scope, truncated=fl.truncated,
            files=[p.WorktreeFile(path=f.path, status=f.status, additions=f.additions, deletions=f.deletions,
                                  binary=f.binary) for f in fl.files])

    async def diff(self, params: p.WorktreeDiffParams) -> p.WorktreeDiff:
        _, col, item = await self._target(params.project_id, params.worktree_id)
        fl, base_sha = await self._files(col, item, params.scope)
        entry = next((f for f in fl.files if f.path == params.path), None)
        if entry is None:  # yalnız daemon'un kendi listesindeki yollar; keyfi yol yok
            raise ControlError("not_found", "dosya değişiklik listesinde yok")
        try:
            async with self.base._sem:
                out = await asyncio.to_thread(wv.file_diff, item.path, entry, base_sha, params.scope)
        except GitError as e:
            LOG.warning("worktree diff okunamadı (%s)", e)
            raise ControlError("internal", "diff okunamadı") from None
        return p.WorktreeDiff(path=entry.path, scope=params.scope, diff=out.text, truncated=out.truncated,
                              binary=out.binary)


def setup_worktree_view(app: Any) -> WorktreeViewService:
    st = app.state
    svc = WorktreeViewService(st.worktrees)
    st.worktree_view = svc
    st.hub.register("worktree.overview", svc.overview)
    st.hub.register("worktree.files", svc.files)
    st.hub.register("worktree.diff", svc.diff)
    return svc
