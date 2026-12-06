"""P32: kalıcı terminal kaydı servisi: yazıcı (terminal/recorder.py) + üst veri (terminal_logs) + termlog.* komutları.

Kapsam: bu komutlar yalnız yazma kapsamlı token'ındır (auth.READ_COMMANDS'a EKLENMEZ): MCP/salt-okuma istemcisi
terminal içeriğini göremez. Gizli (P30) terminalin kaydı yazılmaz; sonradan gizlenirse silinir.
"""

import asyncio
import base64
import logging
from typing import Any

from . import protocol as p
from .config import Config, TermLogConfig
from .db.store import Database
from .terminal.manager import Terminal, TerminalManager
from .terminal.recorder import BadId, NoSuchSegment, TermLog
from .ws_control import ControlError, ControlHub

LOG = logging.getLogger("masa.termlog")
SEARCH_TERMINALS = 60  # terminal kimliği verilmeyen aramada taranan en yeni kayıt sayısı


class TermLogService:
    def __init__(self, cfg: Config, hub: ControlHub, db: Database, terminals: TerminalManager) -> None:
        tl = getattr(cfg, "terminal_log", None) or TermLogConfig()
        self.hub, self.db, self.terminals = hub, db, terminals
        self.message: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.log = TermLog(
            cfg.data_dir / "terminal-log", enabled=tl.enabled, max_file_bytes=tl.file_mib * 1024 * 1024,
            max_file_s=tl.file_s, retention_days=tl.days, quota_bytes=tl.quota_mib * 1024 * 1024,
            on_state=self._on_state, on_gone=self._on_gone)

    def connect(self) -> None:
        t = self.terminals
        t.recorder = self.log
        t.on_record_start, t.on_record_drop = self._start, self.db.delete_terminal_log
        hub = self.hub
        hub.register("termlog.list", self.list)
        hub.register("termlog.segments", self.segments)
        hub.register("termlog.read", self.read)
        hub.register("termlog.search", self.search)
        hub.shutdown_hooks.append(lambda _kill: self.log.close())
        self.purge_orphans()

    def purge_orphans(self) -> None:
        """Denetim (K21): gizlenince üst veri satırı hemen silinir, dosyalar yazıcı iş parçacığında silinir. Arada
        daemon çökerse dosyalar diskte kalırdı. Açılışta gizlilik işareti olan ve satırı olmayan kayıt klasörleri silinir
        (gizlilik kalkınca satır yeniden yazıldığı için o terminalin sonraki kaydı korunur)."""
        try:
            marked = self.db.hidden_marks("terminal")
        except Exception:  # noqa: BLE001 - eski veritabanı: işaret yoksa silinecek de yok
            LOG.exception("gizlilik işaretleri okunamadı")
            return
        rows = {r[0] for r in self.db.terminal_logs()}
        root = self.log.root
        for tid in marked - rows:
            if (root / tid).is_dir():
                self.log.purge(tid)

    # --- yazıcı iş parçacığından gelen bildirimler (iş parçacığı güvenli) ---
    def _on_state(self, state: str, message: str) -> None:
        self.message = None if state == "ok" else message
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self.hub.publish, "termlog.state", self._state_model())
            except RuntimeError:  # döngü kapanmış
                pass

    def _on_gone(self, tid: str) -> None:
        self.db.delete_terminal_log(tid)

    def _state_model(self) -> p.TermlogState:
        st = self.log.status()
        return p.TermlogState(state=st["state"], message=self.message, dropped=st["dropped"])

    def _start(self, term: Terminal) -> None:
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
        self.db.upsert_terminal_log(term.id, term.project_id, term.profile, str(term.cwd), term.title,
                                    term.started_at)

    # --- komutlar ---
    def _rows(self, tid: str | None, project_id: str | None, profile: str | None) -> list[tuple]:
        hidden = self.terminals.hidden_terminal_ids()
        return [r for r in self.db.terminal_logs()
                if r[0] not in hidden and (tid is None or r[0] == tid)
                and (project_id is None or r[1] == project_id) and (profile is None or r[2] == profile)]

    def _live(self, tid: str) -> bool:
        term = self.terminals.get(tid)
        return term is not None and not term.session.exited

    def _check(self, tid: str) -> None:
        # Denetim: yalnız üst veri satırı olan (listelenebilen) kayıt okunur. Satırı silinmiş gizli kayıt klasörü
        # diskte kalmışsa (çökme, kilitli dosya) kimliği bilen istemci onu okuyamaz.
        if not self._rows(tid, None, None):
            raise ControlError("not_found", "kayıt yok")

    def _list_sync(self, params: p.TermlogListParams) -> list[p.TermlogRecording]:
        out = []
        for tid, project_id, profile, cwd, title, started in self._rows(
                params.terminal_id, params.project_id, params.profile):
            segs = self.log.segments(tid)
            if not segs:
                continue
            term = self.terminals.get(tid)
            out.append(p.TermlogRecording(
                terminal_id=tid, project_id=project_id, profile=profile, cwd=cwd,
                title=term.title if term is not None else title, started_ms=started,
                last_ms=max(s.end_ms for s in segs), segments=len(segs),
                disk_bytes=sum(s.disk_bytes for s in segs), live=self._live(tid)))
        return sorted(out, key=lambda r: r.last_ms, reverse=True)

    async def list(self, params: p.TermlogListParams) -> p.TermlogList:
        recs = await asyncio.to_thread(self._list_sync, params)
        st = self._state_model()
        return p.TermlogList(state=st.state, message=st.message, dropped=st.dropped, recordings=recs)

    async def segments(self, params: p.TermlogSegmentsParams) -> p.TermlogSegments:
        self._check(params.terminal_id)
        segs = await asyncio.to_thread(self.log.segments, params.terminal_id)
        return p.TermlogSegments(segments=[
            p.TermlogSegment(seq=s.seq, start_ms=s.start_ms, end_ms=s.end_ms, disk_bytes=s.disk_bytes)
            for s in segs])

    async def read(self, params: p.TermlogReadParams) -> p.TermlogChunk:
        self._check(params.terminal_id)
        try:
            data, nxt, total = await asyncio.to_thread(
                self.log.read_page, params.terminal_id, params.seq, params.offset, params.limit)
        except BadId:
            raise ControlError("bad_request", "geçersiz terminal kimliği") from None
        except NoSuchSegment:
            raise ControlError("not_found", "kayıt parçası yok") from None
        return p.TermlogChunk(data_b64=base64.b64encode(data).decode("ascii"), offset=params.offset,
                              next_offset=nxt, total=total)

    async def search(self, params: p.TermlogSearchParams) -> p.TermlogSearchResult:
        if params.terminal_id is not None:
            self._check(params.terminal_id)
        rows = self._rows(params.terminal_id, params.project_id, params.profile)[:SEARCH_TERMINALS]
        hits = await asyncio.to_thread(self.log.search, [r[0] for r in rows], params.query, params.limit)
        return p.TermlogSearchResult(hits=[p.TermlogHit(
            terminal_id=h.terminal_id, seq=h.seq, start_ms=h.start_ms, line=h.line) for h in hits])


def setup(app: Any) -> TermLogService:
    svc = TermLogService(app.state.config, app.state.hub, app.state.db, app.state.terminals)
    svc.connect()
    app.state.termlog = svc
    app.router.add_event_handler("shutdown", svc.log.close)
    return svc
