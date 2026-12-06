"""Vault okuyucu (P7): komutları, snapshot bölümlerini ve yoklayıcıyı hub'a bağlar."""

from fastapi import FastAPI

from ..config import Config
from ..ws_control import ControlHub
from .daily_brief import DailyBriefReader
from .poller import Poller
from .proposals import setup_writes


def setup(app: FastAPI, hub: ControlHub, cfg: Config) -> Poller:
    poller = Poller(cfg.vault_root, hub, board_rel=cfg.vault_board, code_root=cfg.code_root,
                    idea_sources=cfg.idea_sources)
    brief = DailyBriefReader(cfg.data_dir / "daily-brief.json", cfg.data_dir / "panels" / "gunluk-bakis.json")
    hub.register("project.get", poller.project_get)
    hub.register("inbox.append", poller.inbox_append)
    hub.register_snapshot("projects", poller.projects)
    hub.register_snapshot("tasks", poller.tasks)
    hub.register_snapshot("limit", poller.limit)
    hub.register_snapshot("daily_brief", brief.read)
    app.router.add_event_handler("startup", poller.start)
    app.router.add_event_handler("shutdown", poller.stop)
    app.state.vault = poller
    app.state.vault_edits = setup_writes(hub, poller, cfg, getattr(app.state, "db", None))  # P30
    return poller
