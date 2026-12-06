"""Kontrol soketi: hello, komut dağıtıcı, olay yayını, snapshot toplayıcı. Plan §4.3-§4.4.

Diğer paketler `hub.register(cmd, handler)` ile komut, `hub.register_snapshot(bölüm, sağlayıcı)` ile
snapshot bölümü ekler, `hub.publish(olay, veri)` ile olay yayar. Yeniden bağlanınca geri oynatma yok.
"""

import asyncio
import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from . import auth
from . import protocol as p

LOG = logging.getLogger("masa.control")
REQ = TypeAdapter(p.ControlRequest)
QUEUE_MAX = 256
HANDSHAKE_TIMEOUT_S = 5.0  # hello bu sürede gelmezse bağlantı 1008 ile kapanır (yarı açık soket yığılmasın)
EMPTY_SNAPSHOT: dict[str, Any] = {
    "projects": [], "terminals": [], "agents": [], "tasks": [],
    "limit": None, "attention": [], "settings": {}, "daily_brief": None,
    "vault_root": "", "code_root": "", "profiles": [], "accounts": [], "account_switch": None, "safe_mode": False, "notes": [], "restore": None, "quota": None, "components": [],
}
EMPTY_SNAPSHOT["panels"] = []  # F3-1

Handler = Callable[[Any], Awaitable[Any] | Any]


class ControlError(Exception):
    def __init__(self, code: p.ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _err(rid: str, code: str, message: str) -> dict[str, Any]:
    return {"v": 1, "id": rid, "ok": False, "error": {"code": code, "message": message}}


# Salt-okuma (MCP) token'ına yayınlanmayan olaylar: restore düzeni, kullanıcı notları, hesaplar (e-posta), terminal kaydı durumu
READ_ONLY_BLOCKED_EVENTS = frozenset({"restore.changed", "note.changed", "note.deleted", "accounts.changed", "termlog.state"})


class Client:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(QUEUE_MAX)
        self.overflowed = False
        self.read_only = False  # P31: 'oku' token'ıyla bağlandı

    def push(self, msg: dict[str, Any]) -> None:
        if self.overflowed:
            return
        try:
            self.queue.put_nowait(msg)
        except asyncio.QueueFull:
            # Yavaş istemci: kuyruğu boşaltıp kapat; yeniden bağlanıp yeni snapshot alır.
            self.overflowed = True
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(None)


class ControlHub:
    def __init__(self, token: str, hosts: frozenset[str], daemon_version: str) -> None:
        self.token = token
        self.read_token: str | None = None  # P31: salt-okuma token'ı (__main__ atar)
        self.hosts = hosts
        self.daemon_version = daemon_version
        self.seq = 0
        self.clients: set[Client] = set()
        self.handlers: dict[str, Handler] = {}
        self.providers: dict[str, Callable[[], Any]] = {}
        self.blocking_sections: set[str] = set()  # diske/SQLite'a dokunan sağlayıcılar: iş parçacığında koşar
        self.handshake_timeout = HANDSHAKE_TIMEOUT_S
        self.shutdown_hooks: list[Callable[[bool], Any]] = []
        self.request_exit: Callable[[], None] = lambda: None
        self.managed = False  # kabuk başlattıysa True (`--managed`): kapanınca kabuk yeniden başlatır
        # P30 (K21): gizli terminal/oturum kimlikleri; salt-okuma (MCP) istemcisine hiç gösterilmez
        self.hidden_terminals: Callable[[], set[str]] = set
        self.hidden_sessions: Callable[[], set[str]] = set
        self.register("snapshot", self._snapshot)
        self.register("daemon.shutdown", self._shutdown)

    def register(self, cmd: str, handler: Handler) -> None:
        if cmd not in p.COMMANDS or cmd == "hello":
            raise ValueError(f"bilinmeyen komut: {cmd}")
        self.handlers[cmd] = handler

    def register_snapshot(self, section: str, provider: Callable[[], Any], *, blocking: bool = False) -> None:
        """`blocking=True`: sağlayıcı senkron disk/SQLite işi yapar; olay döngüsünü tutmasın diye `to_thread` ile koşar."""
        if section not in EMPTY_SNAPSHOT:
            raise ValueError(f"bilinmeyen snapshot bölümü: {section}")
        self.providers[section] = provider
        if blocking:
            self.blocking_sections.add(section)
        else:
            self.blocking_sections.discard(section)

    def publish(self, event: str, data: Any) -> None:
        """Bağlı tüm istemcilere sıradaki seq ile olay yollar."""
        if event not in p.EVENTS:
            raise ValueError(f"bilinmeyen olay: {event}")
        self.seq += 1
        payload = data.model_dump(mode="json") if hasattr(data, "model_dump") else data
        msg = {"v": 1, "seq": self.seq, "event": event, "data": payload}
        private: Any = None
        for client in list(self.clients):
            if client.read_only:
                if private is None:
                    private = self._redact_event(event, payload)
                if private is False:
                    continue
                client.push({**msg, "data": private} if private is not True else msg)
                continue
            client.push(msg)

    # --- P30: salt-okuma süzgeci ---

    def _secret(self) -> tuple[set[str], set[str]]:
        try:
            return set(self.hidden_terminals()), set(self.hidden_sessions())
        except Exception:  # süzgeç hatası sızıntıya dönmesin: her şey gizli sayılır
            LOG.exception("gizli oturum süzgeci başarısız")
            return {"*"}, {"*"}

    @staticmethod
    def _is_secret(item: Any, terms: set[str], sids: set[str]) -> bool:
        if not isinstance(item, dict):
            return False
        if "*" in terms:
            return True
        sid = item.get("session_id")
        return item.get("terminal_id") in terms or (isinstance(sid, str) and sid.casefold() in {s.casefold() for s in sids if isinstance(s, str)}) or (
            item.get("id") in terms and "launch_id" in item) or item.get("hidden") is True

    def _redact_event(self, event: str, payload: Any) -> Any:
        """True: olduğu gibi · False: gönderme · başka: süzülmüş yük."""
        terms, sids = self._secret()
        if event in ("terminal.opened", "terminal.updated", "agent.updated", "activity.appended"):
            return False if self._is_secret(payload, terms, sids) else True
        if event == "terminal.exited":
            return False if isinstance(payload, dict) and (payload.get("id") in terms or "*" in terms) else True
        if event == "attention.changed" and isinstance(payload, dict):
            return {**payload, "items": [x for x in payload.get("items", []) if not self._is_secret(x, terms, sids)]}
        if event in READ_ONLY_BLOCKED_EVENTS:
            return False
        return True

    def redact_result(self, cmd: str, result: Any) -> Any:
        if not isinstance(result, dict):
            return result
        terms, sids = self._secret()
        keep = lambda xs: [x for x in xs if not self._is_secret(x, terms, sids)]  # noqa: E731
        if cmd == "snapshot":
            out = dict(result)
            for key in ("terminals", "agents", "attention"):
                if isinstance(out.get(key), list):
                    out[key] = keep(out[key])
            out["restore"] = None  # düzen kaydı (başlıklar, klasörler) MCP'ye gitmez
            # kullanıcı notları (serbest metin/link), hesap e-postaları, ayarlar ve hesap geçişi salt-okuma istemcisine gitmez
            out["notes"], out["accounts"], out["settings"], out["account_switch"] = [], [], {}, None
            return out
        if cmd.startswith("history."):
            # gizli oturumlar geçmiş yanıtlarından da çıkar; süzgeç hatası (_secret "*" döner) = tümü gizli (fail-closed)
            folded = {s.casefold() for s in sids if isinstance(s, str)}  # history/service sid'yi küçültür
            hide = lambda sid: "*" in terms or "*" in sids or (  # noqa: E731
                not isinstance(sid, str) or sid.casefold() in folded)
            if cmd == "history.search":
                return {**result, "hits": [h for h in result.get("hits") or []
                                           if isinstance(h, dict) and not hide(h.get("session_id"))]}
            if cmd == "history.sessions":
                return {**result, "sessions": [s for s in result.get("sessions") or []
                                               if isinstance(s, dict) and not hide(s.get("id"))]}
            if cmd == "history.session":
                sess = result.get("session")
                if not isinstance(sess, dict) or hide(sess.get("id")):
                    return {"session": None, "turns": []}  # üst veri de (id, hesap, tur sayısı) gitmez
            return result
        if cmd == "activity.list" and isinstance(result.get("items"), list):
            return {**result, "items": keep(result["items"])}
        return result

    async def _snapshot(self, _params: Any) -> dict[str, Any]:
        out = dict(EMPTY_SNAPSHOT)
        out["settings"] = {}
        for section, provider in self.providers.items():
            try:
                if section in self.blocking_sections and not inspect.iscoroutinefunction(provider):
                    value = await asyncio.to_thread(provider)
                else:
                    value = provider()
                out[section] = await value if inspect.isawaitable(value) else value
            except Exception:  # sağlayıcı hatası tüm snapshot'ı düşürmesin; içerik loglanmaz
                LOG.exception("snapshot sağlayıcısı başarısız: %s", section)
        return p.Snapshot.model_validate(
            {k: (v.model_dump(mode="json") if hasattr(v, "model_dump") else v) for k, v in out.items()},
            strict=False).model_dump(mode="json")

    async def _shutdown(self, params: p.DaemonShutdownParams) -> dict[str, Any]:
        for hook in self.shutdown_hooks:
            try:
                value = hook(params.kill_terminals)
                if inspect.isawaitable(value):
                    await value
            except Exception:
                LOG.exception("kapanış kancası başarısız")
        LOG.info("daemon.shutdown istendi")
        asyncio.get_running_loop().call_later(0.2, self.request_exit)  # yanıt önce gitsin
        return {}

    async def _dispatch(self, req: Any) -> dict[str, Any]:
        handler = self.handlers.get(req.cmd)
        if handler is None:
            return _err(req.id, "not_found", f"komut henüz yok: {req.cmd}")
        try:
            result = handler(req.data)
            if inspect.isawaitable(result):
                result = await result
            if hasattr(result, "model_dump"):
                result = result.model_dump(mode="json")
            return {"v": 1, "id": req.id, "ok": True, "data": result if result is not None else {}}
        except ControlError as e:
            return _err(req.id, e.code, e.message)
        except Exception:
            LOG.exception("komut başarısız: %s", req.cmd)
            return _err(req.id, "internal", "iç hata")

    async def _handshake(self, ws: WebSocket) -> bool | str:
        """Başarıda "write" ya da "read" (kapsam), başarısızlıkta False."""
        try:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=self.handshake_timeout)
        except TimeoutError:
            LOG.warning("hello zaman aşımı: bağlantı kapatılıyor")
            await ws.close(code=1008)
            return False
        try:
            req = REQ.validate_json(raw)
        except ValidationError:
            req = None
        if req is None or req.cmd != "hello":
            rid = "0"
            try:
                rid = str(json.loads(raw).get("id", "0"))
            except (ValueError, AttributeError):
                pass
            await ws.send_json(_err(rid, "bad_request", "ilk mesaj hello olmalı"))
        elif not (auth.token_ok(req.data.token, self.token)
                  or (self.read_token and auth.token_ok(req.data.token, self.read_token))):
            LOG.warning("hello reddedildi: token geçersiz")
            await ws.send_json(_err(req.id, "unauthorized", "token geçersiz"))
        elif req.data.protocol_version != p.PROTOCOL_VERSION or req.v != p.PROTOCOL_VERSION:
            await ws.send_json(_err(req.id, "version_mismatch", f"daemon protokol {p.PROTOCOL_VERSION}"))
        else:
            await ws.send_json({"v": 1, "id": req.id, "ok": True, "data": {
                "protocol_version": p.PROTOCOL_VERSION, "daemon_version": self.daemon_version}})
            return "write" if auth.token_ok(req.data.token, self.token) else "read"
        await ws.close(code=1008)
        return False

    async def serve(self, ws: WebSocket) -> None:
        if not (auth.host_ok(ws.headers, self.hosts) and auth.origin_ok(ws.headers)):
            LOG.warning("kontrol soketi reddedildi: Host/Origin")
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            scope = await self._handshake(ws)
            if not scope:
                return
        except WebSocketDisconnect:
            return
        client = Client()
        client.read_only = scope == "read"
        self.clients.add(client)  # hello yanıtından sonra; olaylar ondan önce gitmez
        writer = asyncio.create_task(self._writer(ws, client))
        try:
            while True:
                try:
                    req = REQ.validate_json(await ws.receive_text())
                except ValidationError:
                    client.push(_err("0", "bad_request", "geçersiz istek"))
                    continue
                if req.cmd == "hello":
                    client.push(_err(req.id, "bad_request", "zaten hello yapıldı"))
                    continue
                if client.read_only and req.cmd not in auth.READ_COMMANDS:
                    LOG.warning("salt-okuma token'ı yazma komutu denedi: %s", req.cmd)
                    client.push(_err(req.id, "unauthorized", "salt-okuma token'ı: bu komut yasak"))
                    continue
                resp = await self._dispatch(req)
                if client.read_only and resp.get("ok"):
                    data = self.redact_result(req.cmd, resp.get("data"))
                    if req.cmd == "history.session" and isinstance(data, dict) and data.get("session") is None:
                        resp = _err(req.id, "not_found", "oturum yok")
                    else:
                        resp = {**resp, "data": data}
                client.push(resp)
        except WebSocketDisconnect:
            pass
        finally:
            self.clients.discard(client)
            writer.cancel()

    async def _writer(self, ws: WebSocket, client: Client) -> None:
        try:
            while (msg := await client.queue.get()) is not None:
                await ws.send_json(msg)
            LOG.warning("istemci kuyruğu doldu, bağlantı kapatılıyor")
            await ws.close(code=1013)
        except (WebSocketDisconnect, RuntimeError):
            pass
