"""Git yoklaması: etkin proje + açık terminali olan projeler, 10 sn'de bir. Plan D8.

Bağlama (birleştirmede): `targets` P7/P5'ten gelen {proje_id: klasör} kümesini, `on_change` ise
`ProjectDetail.git`'i güncelleyip `hub.publish("project.updated", ...)` yapan işlevi verir.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from .. import protocol as p
from .status import GitError, open_executor, read_git_status, shutdown_executor

LOG = logging.getLogger("masa.git")
INTERVAL_S = 10

Targets = Callable[[], Mapping[str, Path | str]]
OnChange = Callable[[str, p.GitStatus | None], None]


class GitPoller:
    def __init__(self, targets: Targets, on_change: OnChange, interval: float = INTERVAL_S) -> None:
        self.targets = targets
        self.on_change = on_change
        self.interval = interval
        self.cache: dict[str, p.GitStatus | None] = {}
        self._folders: dict[str, str] = {}
        self._task: asyncio.Task | None = None

    def get(self, project_id: str) -> p.GitStatus | None:
        return self.cache.get(project_id)

    async def poll_once(self) -> None:
        wanted = dict(self.targets())
        for gone in set(self.cache) - set(wanted):
            del self.cache[gone]
        folders = {pid: str(f) for pid, f in wanted.items()}
        for pid in [k for k, v in self._folders.items() if folders.get(k) != v]:
            self.cache.pop(pid, None)  # klasör değişti ya da hedef kalktı: eski durum başka klasöre aittir
        self._folders = folders
        results = await asyncio.gather(
            *(asyncio.to_thread(read_git_status, folder) for folder in wanted.values()),
            return_exceptions=True)
        for pid, res in zip(wanted, results):
            if isinstance(res, GitError):
                LOG.warning("git okunamadı: %s (%s)", pid, res)
                continue  # durum bilinmiyor: önceki değeri koru, olay yayma
            if isinstance(res, BaseException):
                LOG.error("git yoklaması beklenmedik hata: %s (%s)", pid, type(res).__name__)
                continue
            if pid in self.cache and self.cache[pid] == res:
                continue
            self.cache[pid] = res
            try:
                self.on_change(pid, res)
            except Exception:
                LOG.exception("git on_change başarısız: %s", pid)

    async def _run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:
                LOG.exception("git yoklama turu başarısız")
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self._task is None:
            open_executor()
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        shutdown_executor()
