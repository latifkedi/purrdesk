"""Arayüzün TR/EN metin üretebilmesi için worktree hatalarında makine okunur kod."""

import asyncio
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import config, protocol as p
from masa_daemon.git import worktrees as wt
from masa_daemon.terminal.manager import TerminalManager
from masa_daemon.worktree_api import WorktreeService
from masa_daemon.ws_control import ControlError, ControlHub


def _code(coro) -> tuple[str | None, dict | None]:
    with pytest.raises(ControlError) as e:
        asyncio.run(coro)
    return e.value.message_code, e.value.message_params


def _api(tmp_path: Path) -> WorktreeService:
    api = WorktreeService.__new__(WorktreeService)
    api._creates, api._merges, api._checks, api._remove_lock = {}, {}, {}, asyncio.Lock()
    api._root = lambda _pid: tmp_path
    return api


def _create(api: WorktreeService):
    return api.create(p.WorktreeCreateParams(project_id="pr", branch="dal", base="main"))


def test_hazirlanan_worktree_ve_suren_islem_kodlu_reddedilir(tmp_path: Path):
    async def creating():
        api = _api(tmp_path)
        api._creates["x"] = (asyncio.get_running_loop().create_future(), [])
        await _create(api)

    async def locked():
        api = _api(tmp_path)
        await api._remove_lock.acquire()
        await _create(api)

    assert _code(creating()) == ("worktree_creating", None)
    assert _code(locked()) == ("worktree_busy", None)


def test_silinemeyen_worktree_nedeniyle_birlikte_kodlanir(tmp_path: Path):
    api = _api(tmp_path)
    item = SimpleNamespace(id="w1", blocked_reason="kilitli")

    async def collect(_root):
        return wt.Collected([item], False, "main")

    api._collect, api._attach = collect, lambda _col, _root: None
    assert _code(api.remove(p.WorktreeRemoveParams(project_id="pr", worktree_id="w1"))) == (
        "worktree_remove_blocked", {"why": "kilitli"})


def test_kilitli_worktree_icinde_terminal_kodlu_reddedilir(tmp_path: Path):
    mgr = TerminalManager(config.load_config(tmp_path, 8770), ControlHub("t", {"127.0.0.1:8770"}, "0.1.0"))
    mgr.cfg = replace(mgr.cfg, chef_dir=tmp_path)
    mgr.locked_paths.add(os.path.normcase(str(tmp_path.resolve())))
    assert _code(mgr._cwd(None, None)) == ("worktree_locked", None)
