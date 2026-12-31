"""Açık terminaldeki ajanın dökümü, doğrudan kendi oturum dosyasından (salt okunur; diske hiçbir şey yazılmaz).

Sohbet görünümü eskiden arşivi okuyordu: arşiv kapalıyken, ilk tarama sürerken, projesi olmayan klasörde ya da kısıtlı
kipte konuşma hiç görünmüyordu. Kullanıcı bu konuşmayı zaten terminalinde görüyor; arşive ihtiyaç yoktur. Metinler
arşivdekiyle aynı çözümleyiciden, sırlar maskelenmiş olarak geçer ve yalnız bellekte, son birkaç oturum için tutulur."""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import account_info, protocol as p
from ..history.ingest import MAX_LINE
from ..ws_control import ControlError
from .adapters import ClaudeParser, CodexParser, codex_uses_event_messages
from .service import MAX_GET_BYTES, ArchiveStore

KEEP = 6
HEAD = 256
_TOOLS = ("claude", "codex")


class _Open:
    """Bir dosyanın okunmuş hâli: her sorguda yalnız eklenen satırlar çözülür."""

    def __init__(self, path: Path, provider: str, vault_name: str) -> None:
        self.path, self.provider, self.vault_name = path, provider, vault_name
        self.lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.at, self.head = 0, b""
        self.parser: ClaudeParser | CodexParser | None = None

    def read(self) -> ClaudeParser | CodexParser:
        with self.path.open("rb") as f:
            head = f.read(HEAD)
            size = f.seek(0, 2)
            if self.parser is None or size < self.at or not head.startswith(self.head):
                self._reset()
                self.parser = ClaudeParser(self.vault_name) if self.provider == "claude" else \
                    CodexParser(self.vault_name, event_messages=codex_uses_event_messages(self.path))
                if isinstance(self.parser, ClaudeParser):
                    self.parser.komutlar = True
            self.head = head
            f.seek(self.at)
            while line := f.readline(MAX_LINE + 1):
                if not line.endswith(b"\n"):
                    if len(line) <= MAX_LINE:
                        break  # satır yazılıyor: sonraki sorguda
                    n = len(line)
                    while (more := f.readline(1 << 20)) and not more.endswith(b"\n"):
                        n += len(more)
                    if not more:
                        break
                    self.at += n + len(more)
                    continue
                self.at += len(line)
                if line.strip():
                    self.parser.feed(line)
        return self.parser


class LiveTranscripts:
    def __init__(self, find: Callable[[str, str, str], Path | None], vault_name: str) -> None:
        self.find, self.vault_name = find, vault_name
        self._open: OrderedDict[tuple[str, str], _Open] = OrderedDict()
        self._lock = threading.Lock()

    def _entry(self, tid: str, provider: str, sid: str) -> _Open | None:
        """Dosya her sorguda yeniden bulunur (Claude'da tek yol denetimi): oturum başka hesaba taşınınca eski kopya okunmasın."""
        key = (provider, sid)
        with self._lock:
            got = self._open.get(key)
        # Codex'te aramak klasör gezmektir ve oturum hesap değiştirmez: dosya durdukça aynısı okunur.
        path = got.path if got is not None and provider == "codex" and got.path.is_file() else self.find(tid, provider, sid)
        if path is None:
            return None
        with self._lock:
            got = self._open.get(key)
            if got is None or got.path != path:
                got = self._open[key] = _Open(path, provider, self.vault_name)
            self._open.move_to_end(key)
            while len(self._open) > KEEP:
                self._open.popitem(last=False)
        return got

    def get(self, params: p.TerminalTranscriptParams) -> p.TerminalTranscript:
        entry = self._entry(params.id, params.provider, params.session_id)
        if entry is None:
            return p.TerminalTranscript(found=False, messages=[], total=0, more=False)
        with entry.lock:
            try:
                parser = entry.read()
            except OSError:
                return p.TerminalTranscript(found=False, messages=[], total=0, more=False)
            if parser.private:  # özel klasördeki oturum sohbet görünümünde açılmaz
                return p.TerminalTranscript(found=False, private=True, messages=[], total=0, more=False)
            total = len(parser.messages)
            rows = parser.messages[params.offset:params.offset + params.limit]
        out: list[p.SohbetMessage] = []
        used = 0
        for m in rows:
            msg = p.SohbetMessage(idx=m.idx, role=m.role, ts=m.ts, kind=m.kind, text=m.text, tool_name=m.tool_name,  # type: ignore[arg-type]
                                  tool_input_json=m.tool_input_json, tool_output_text=m.tool_output_text, tokens=m.tokens)
            size = ArchiveStore._msg_bytes(msg)
            if used + size > MAX_GET_BYTES:
                if out:
                    break
                msg = ArchiveStore._fit_message(msg, MAX_GET_BYTES)
            out.append(msg)
            used += size
        return p.TerminalTranscript(found=True, messages=out, total=total, more=params.offset + len(out) < total)


def setup_canli(app: Any, home: Path | None = None) -> LiveTranscripts:
    st = app.state
    cfg, terminals = st.config, st.terminals

    def find(tid: str, provider: str, sid: str) -> Path | None:
        """Önce terminalin kendi hesabı; kullanıcı kabukta başka ayar dizini seçtiyse bilinen öbür dizinler."""
        from ..history.service import claude_roots, codex_roots

        term = terminals.get(tid)
        if term is None:
            return None
        if provider == "claude":
            path = terminals.session_file(term, sid)
            roots = (r.config_dir for r in claude_roots(cfg, home))
            return path or next((f for r in roots if (f := account_info.find_session(r, term.cwd, sid)) is not None), None)
        return next((f for r in codex_roots(cfg, home) if (f := account_info.find_codex_session(r.config_dir, sid)) is not None), None)

    live = LiveTranscripts(find, cfg.vault_root.name)

    async def transcript(params: p.TerminalTranscriptParams) -> p.TerminalTranscript:
        term = terminals.get(params.id)
        # Yalnız bu terminalde görülen oturum okunur: başka bir oturumun (gizli olabilir) kimliğiyle sorulamaz.
        if term is None or params.session_id not in term.session_ids:
            raise ControlError("not_found", "oturum bu terminalde değil")
        if term.hidden:
            raise ControlError("bad_request", "gizli oturum")
        return await asyncio.to_thread(live.get, params)

    st.hub.register("sohbet.canli", transcript)
    st.canli = live
    return live
