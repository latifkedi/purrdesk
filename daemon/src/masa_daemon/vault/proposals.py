"""P30: `vault.propose` / `vault.apply` komutları. Arayüz yol yollamaz: proje kimliği ya da görev kimliği gelir,
dosya yolu daemon'da görünür karttan bulunur, sonra writer.check_path kapalı listeyi yeniden denetler.

Bu komutlar MCP'nin salt-okuma token'ına AÇIK DEĞİLDİR (auth.READ_COMMANDS'ta yoklar).
"""

import asyncio
import logging
from pathlib import Path
from typing import Any

from .. import protocol as p
from ..ws_control import ControlError
from . import edits
from .writer import Applied, Proposal, VaultWriter, WriteRefused

LOG = logging.getLogger("masa.vault.write")
ACTOR = "masa-ui"
_CODES = {"forbidden": "forbidden_path", "not_found": "not_found", "busy": "busy"}


def _err(e: WriteRefused) -> ControlError:
    return ControlError(_CODES.get(e.code, "bad_request"), e.message)  # type: ignore[arg-type]


class VaultEdits:
    def __init__(self, poller: Any, writer: VaultWriter, db: Any = None) -> None:
        self.poller, self.writer, self.db = poller, writer, db

    def _rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.poller.root))
        except ValueError:
            raise ControlError("forbidden_path", "vault dışında") from None

    def _card(self, project_id: str | None) -> Path:
        path = self.poller.card_path(project_id) if project_id else None
        if path is None:
            raise ControlError("not_found", "proje yok (gizli ya da silinmiş)")
        return path

    def target(self, params: Any) -> tuple[str, Any, str]:
        """(göreli yol, dönüşüm, denetim özeti). Özet içeriksizdir (satır/değer metni girmez)."""
        try:
            if params.kind == "worker.remove":
                path = self._card(params.project_id)
                return self._rel(path), edits.remove_worker(params.target), f"worker.remove {params.project_id}"
            if params.kind == "task.status":
                visible = {t.id for t in self.poller.tasks()}
                if not params.target or params.target not in visible:
                    raise ControlError("not_found", "görev panoda yok (kapanmış ya da gizli)")
                return (self._rel(self.poller.pano_path), edits.set_task_status(params.target, params.value),
                        f"task.status {params.target}")
            if params.kind == "handoff.next_step":
                card = self._card(params.project_id)
                path = card.with_name(f"{card.stem} - devir.md")
                return (self._rel(path), edits.set_next_step(params.value),
                        f"handoff.next_step {params.project_id}")
        except WriteRefused as e:
            raise _err(e) from None
        raise ControlError("bad_request", "bilinmeyen yazma türü")

    @staticmethod
    def _model(kind: str, prop: Proposal) -> p.VaultProposal:
        return p.VaultProposal(kind=kind, path=prop.path, sha256=prop.sha, truncated=prop.truncated,
                               diff=[p.VaultDiffLine(op=op, text=text) for op, text in prop.diff])

    def propose_sync(self, params: p.VaultEditParams) -> p.VaultProposal:
        rel, fn, _ = self.target(params)
        try:
            prop = self.writer.propose(rel, fn)
        except WriteRefused as e:
            raise _err(e) from None
        if not prop.diff:
            raise ControlError("bad_request", "değişiklik yok")
        return self._model(params.kind, prop)

    def apply_sync(self, params: p.VaultApplyParams) -> p.VaultApplyResult:
        if self.db is not None and getattr(self.db, "safe_mode", None):
            raise ControlError("bad_request", "veritabanı güvenli kipte: denetim izi yazılamaz, vault'a yazılmadı")
        rel, fn, action = self.target(params)
        try:
            out: Applied = self.writer.apply(rel, fn, params.base_sha256, ACTOR, action)
        except WriteRefused as e:
            raise _err(e) from None
        LOG.info("vault yazma: %s (%s)", params.kind, out.status)  # yol/içerik loglanmaz
        return p.VaultApplyResult(status=out.status, sha256=out.sha, message=out.message,  # type: ignore[arg-type]
                                  proposal=self._model(params.kind, out.proposal) if out.proposal else None)

    async def propose(self, params: p.VaultEditParams) -> p.VaultProposal:
        return await asyncio.to_thread(self.propose_sync, params)

    async def apply(self, params: p.VaultApplyParams) -> p.VaultApplyResult:
        return await asyncio.to_thread(self.apply_sync, params)


def setup_writes(hub: Any, poller: Any, cfg: Any, db: Any = None) -> VaultEdits:
    def audit(path: str, prev: str, new: str, actor: str, action: str) -> None:
        if db is None:
            return
        try:
            db.add_vault_write(path, prev, new, actor, action)
        except Exception as e:  # noqa: BLE001 - dosya yazıldı; iz yazılamadıysa loglanır
            LOG.error("vault yazma denetim izi yazılamadı (%s)", type(e).__name__)

    lock_dir = Path(cfg.data_dir) / "runtime" / "vault-locks"
    svc = VaultEdits(poller, VaultWriter(cfg.vault_root, lock_dir, audit), db)
    hub.register("vault.propose", svc.propose)
    hub.register("vault.apply", svc.apply)
    return svc
