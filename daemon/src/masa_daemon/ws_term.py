"""Terminal soketi /ws/term/{id}. Plan §4.3, §4.5, K15.

İlk metin çerçevesi `attach {token, cols, rows}`. Sonra: sıfırlama dizisi + tampon + boyut dürtmesi.
Sunucudan ikili = PTY çıktısı; istemciden ikili = klavye girdisi (UTF-8); metin = resize / exit / resync.
"""

import asyncio
import codecs
import logging
import re

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from . import auth
from . import protocol as p
from .terminal.manager import TerminalManager
from .terminal.session import RESYNC, Client, InputQueueFull, Session

LOG = logging.getLogger("masa.terminal")
CLIENT_FRAME = TypeAdapter(p.TermClientFrame)
# xterm.js'in kendiliğinden yanıtları (odak, cihaz/imleç/kip raporu, fare) kullanıcı girdisi değildir.
_AUTO_REPLY = re.compile(
    r"(?:\x1b\[[IO]|\x1b\[[?>=]?[0-9;]*(?:[cnRt]|\$y)|\x1b\[<[0-9;]*[Mm]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1bP[^\x1b]*\x1b\\)+"
)
# Program sorgusuna yanıt (DA, DSR/CPR, DECRPM, DECRQSS, OSC): birden çok istemcide yalnız biri yazar. Odak ve fare değil.
_QUERY_REPLY = re.compile(
    r"(?:\x1b\[[?>=]?[0-9;]*(?:[cnR]|\$y)|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\)+"
)
FIRST_FRAME_S = 5  # bağlanıp attach göndermeyen istemci bu süre sonra kapatılır
MAX_BAD_FRAMES = 5  # art arda geçersiz çerçeve selinde soket kapatılır


async def _error(ws: WebSocket, code: p.ErrorCode, message: str) -> None:
    await ws.send_text(p.ErrorFrame(type="error", code=code, message=message).model_dump_json())
    await ws.close(code=1008)


async def _send_replay(ws: WebSocket, session: Session, client: Client, replay: tuple[bytes, bytes]) -> None:
    """İlk ikili çerçeve daima eski kısımdır (arayüz buna güvenir); iletilmemiş kuyruk ayrı, canlı çerçeve."""
    old, new = replay
    await ws.send_bytes(old)
    if new:
        await ws.send_bytes(new)
    session.sent(client)


async def _writer(ws: WebSocket, session: Session, client: Client, replay: tuple[bytes, bytes]) -> None:
    """Sokete yazan tek görev: yeniden oynatma, çıktı ve metin çerçeveleri tek sırada gider."""
    try:
        await _send_replay(ws, session, client, replay)
        session.nudge()
        while True:
            item = await client.get()
            if isinstance(item, bytes):
                await ws.send_bytes(item)
                session.sent(client, len(item))
            elif item is RESYNC:
                # tampon anlık görüntüsü ve sayaç sıfırlama arada await olmadan: sıra bozulmaz
                data = session.replay()
                client.pos = session.total
                client.overflow = False
                session.resyncs += 1
                await ws.send_text(p.ResyncFrame(type="resync").model_dump_json())
                await _send_replay(ws, session, client, data)
                session.nudge()
            elif item[0] == "exit":
                await ws.send_text(p.ExitFrame(type="exit", exit_code=item[1]).model_dump_json())
            else:
                await ws.send_text(item[1])
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass


async def serve(ws: WebSocket, term_id: str, manager: TerminalManager) -> None:
    hub = manager.hub
    if not (auth.host_ok(ws.headers, hub.hosts) and auth.origin_ok(ws.headers)):
        LOG.warning("terminal soketi reddedildi: Host/Origin")
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        try:
            frame = CLIENT_FRAME.validate_json(await asyncio.wait_for(ws.receive_text(), FIRST_FRAME_S))
        except TimeoutError:
            LOG.warning("terminal soketi: ilk çerçeve zamanında gelmedi")
            return await ws.close(code=1008)
        except (ValidationError, KeyError):
            frame = None
        if not isinstance(frame, p.AttachFrame):
            return await _error(ws, "bad_request", "ilk çerçeve attach olmalı")
        if not auth.token_ok(frame.token, hub.token):
            LOG.warning("terminal attach reddedildi: token geçersiz")
            return await _error(ws, "unauthorized", "token geçersiz")
        term = manager.get(term_id)
        if term is None:
            return await _error(ws, "not_found", "terminal yok")
    except WebSocketDisconnect:
        return
    session = term.session
    session.resize(frame.cols, frame.rows)
    client, replay = session.attach()
    writer = asyncio.create_task(_writer(ws, session, client, replay))
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")  # bölünmüş karakter güvenli
    bad_frames = 0
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                text = decoder.decode(msg["bytes"])
                if text:
                    if _QUERY_REPLY.fullmatch(text) and not session.answers_queries(client):
                        continue
                    try:
                        await session.write(text)
                    except TimeoutError as e:
                        # limit_reached: girdi alınmadı · busy: sırada, bir kez yazılacak (istemci yeniden göndermez)
                        LOG.warning("%s: %s", e, term_id)
                        client.push(("text", p.ErrorFrame(
                            type="error", code="limit_reached" if isinstance(e, InputQueueFull) else "busy",
                            message=str(e)).model_dump_json()))
                        continue
                    if not _AUTO_REPLY.fullmatch(text):
                        manager.notify_input(term_id, enter="\r" in text)
            elif msg.get("text") is not None:
                try:
                    frame = CLIENT_FRAME.validate_json(msg["text"])
                except ValidationError:
                    frame = None
                if isinstance(frame, p.ResizeFrame):
                    bad_frames = 0
                    session.resize(frame.cols, frame.rows)
                else:
                    bad_frames += 1
                    if bad_frames > MAX_BAD_FRAMES:
                        LOG.warning("terminal soketi kapatıldı: çok fazla geçersiz çerçeve")
                        await _error(ws, "bad_request", "çok fazla geçersiz çerçeve")
                        break
                    client.push(("text", p.ErrorFrame(
                        type="error", code="bad_request", message="geçersiz çerçeve").model_dump_json()))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        session.detach(client)  # kopma oturumu öldürmez
        writer.cancel()
