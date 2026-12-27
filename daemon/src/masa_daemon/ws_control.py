"""Kontrol soketi: hello, komut dağıtıcı, olay yayını, snapshot toplayıcı. Plan §4.3-§4.4.

Diğer paketler `hub.register(cmd, handler)` ile komut, `hub.register_snapshot(bölüm, sağlayıcı)` ile
snapshot bölümü ekler, `hub.publish(olay, veri)` ile olay yayar. Yeniden bağlanınca geri oynatma yok.
"""

import asyncio
import inspect
import json
import logging
import time
import traceback
import unicodedata
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from . import auth
from . import loglama
from . import protocol as p

LOG = logging.getLogger("masa.control")
REQ = TypeAdapter(p.ControlRequest)
QUEUE_MAX = 256
HANDSHAKE_TIMEOUT_S = 5.0  # hello bu sürede gelmezse bağlantı 1008 ile kapanır (yarı açık soket yığılmasın)
EMPTY_SNAPSHOT: dict[str, Any] = {
    "projects": [], "terminals": [], "agents": [], "tasks": [],
    "limit": None, "attention": [], "settings": {},
    "vault_root": "", "code_root": "", "profiles": [], "accounts": [], "account_switch": None, "safe_mode": False, "restore": None, "quota": None, "components": [],
}
EMPTY_SNAPSHOT["panels"] = []  # F3-1
EMPTY_SNAPSHOT["skipped_cards"] = None

Handler = Callable[[Any], Awaitable[Any] | Any]


class ControlError(Exception):
    def __init__(
        self, code: p.ErrorCode, message: str, *,
        message_code: str | None = None, message_params: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.message_code = message_code
        self.message_params = message_params


def _err(rid: str, code: str, message: str, *,
         message_code: str | None = None, message_params: dict[str, str] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if message_code is not None:
        error["message_code"] = message_code
    if message_params is not None:
        error["message_params"] = message_params
    return {"v": 1, "id": rid, "ok": False, "error": error}


def _invalid_request(raw: str, exc: ValidationError) -> dict[str, Any]:
    """Doğrulamadan geçmeyen isteğin yanıtı kendi `id`siyle döner: "0" ile dönünce arayüz yanıtı eşleyemiyor, düğme
    10 sn bekleyip "Yanıt gelmedi" diyordu. Girilen değer yanıta yazılmaz."""
    rid: Any = None
    try:
        rid = json.loads(raw).get("id")
    except (ValueError, AttributeError, RecursionError):
        pass
    message = "geçersiz istek"
    for err in exc.errors(include_url=False, include_context=True, include_input=False):
        if err["type"] == "string_too_long":
            message = f"metin çok uzun (en çok {err['ctx']['max_length']} karakter)"
            break
    return _err(rid if isinstance(rid, str) and 0 < len(rid) <= 128 else "0", "bad_request", message)


# Salt-okuma (MCP) token'ına yayınlanmayan olaylar: restore düzeni, hesaplar (e-posta), terminal kaydı durumu;
# kasa doldurma istemi (kasadaki kullanıcı adı) ve ajan tarayıcı isteği (ajanın yazdığı metin, adres) yalnız
# kabuğa gider: salt-okuma istemcisi kasa.fill.request sonucunda kullanıcı adını almıyordu ama olayda alıyordu.
READ_ONLY_BLOCKED_EVENTS = frozenset({
    "restore.changed", "accounts.changed", "termlog.state", "kasa.fill.requested", "browser.agent.request",
    "routine.finished",
})
INLINE_S = 0.2  # komut bu sürede bitmezse arkada sürer, soket sonraki komutu okur
MAX_SLOW = 16  # bağlantı başına arkada süren komut; dolunca biri bitene dek okunmaz
SEARCH_GLOBAL_KINDS = ("turn", "session", "template", "file", "project")


def _fold_ident(text: str) -> str:
    """vault.gate.fold_part ile aynı katlama: NFKC, Cf silme, Türkçe harf, işaret atma."""
    t = unicodedata.normalize("NFKC", text)
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    t = t.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
    return t.strip().rstrip(". ")


class Client:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(QUEUE_MAX)
        self.overflowed = False
        self.read_only = False  # P31: 'oku' token'ıyla bağlandı
        self._holding_snapshot = False
        self._held_events: list[dict[str, Any]] = []

    def push(self, msg: dict[str, Any]) -> None:
        if self.overflowed:
            return
        if self._holding_snapshot:
            # Snapshot yanıtı kuyruğa girmeden yayınlanan olayları tamponla: yanıt önce gitsin.
            if len(self._held_events) >= QUEUE_MAX:
                self._overflow_locked()
                return
            self._held_events.append(msg)
            return
        self._enqueue(msg)

    def _enqueue(self, msg: dict[str, Any]) -> None:
        try:
            self.queue.put_nowait(msg)
        except asyncio.QueueFull:
            self._overflow_locked()

    def _overflow_locked(self) -> None:
        # Yavaş istemci: kuyruğu boşaltıp kapat; yeniden bağlanıp yeni snapshot alır.
        self.overflowed = True
        self._held_events.clear()
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(None)

    def begin_snapshot(self) -> None:
        self._holding_snapshot = True
        self._held_events.clear()

    def finish_snapshot(self, resp: dict[str, Any]) -> None:
        """Snapshot yanıtını önce kuyruğa koyar, ardından tamponlanan olayları sırayla boşaltır."""
        self._holding_snapshot = False
        held, self._held_events = self._held_events, []
        if self.overflowed:
            return
        self._enqueue(resp)
        for msg in held:
            if self.overflowed:
                break
            self._enqueue(msg)

    def abort_snapshot(self) -> None:
        self._holding_snapshot = False
        held, self._held_events = self._held_events, []
        for msg in held:
            if self.overflowed:
                break
            self._enqueue(msg)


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
        self.blocking_commands: set[str] = set()  # yalnız disk/SQLite işi yapan senkron komutlar: iş parçacığında koşar
        self.blocking_sections: set[str] = set()  # diske/SQLite'a dokunan sağlayıcılar: iş parçacığında koşar
        self.handshake_timeout = HANDSHAKE_TIMEOUT_S
        self.shutdown_hooks: list[Callable[[bool], Any]] = []
        self._shutdown_task: asyncio.Task[None] | None = None
        self._running: set[asyncio.Task[None]] = set()
        self.request_exit: Callable[[], None] = lambda: None
        self.managed = False  # kabuk başlattıysa True (`--managed`): kapanınca kabuk yeniden başlatır
        self.diag: Any = None  # 0.5.0: tanilama.Diagnostics (create_app bağlar; yoksa yalnız günlük)
        self.slow_ms = 500  # yavaş komut eşiği (ms); config [log] slow_ms
        # P30 (K21): gizli terminal/oturum kimlikleri; salt-okuma (MCP) istemcisine hiç gösterilmez
        self.hidden_terminals: Callable[[], set[str]] = set
        self.hidden_sessions: Callable[[], set[str]] = set
        self.hidden_projects: Callable[[], set[str]] = set
        self.register("snapshot", self._snapshot)
        self.register("daemon.shutdown", self._shutdown)

    def register(self, cmd: str, handler: Handler, *, blocking: bool = False) -> None:
        """Senkron işleyici olay döngüsünde koşar: döngü durumuna (görev, future, `publish`) güvenle dokunabilir.
        `blocking=True`: yalnız kilitli disk/SQLite işi yapar, döngüyü tutmasın diye `to_thread` ile koşar."""
        if cmd not in p.COMMANDS or cmd == "hello":
            raise ValueError(f"bilinmeyen komut: {cmd}")
        self.handlers[cmd] = handler
        if blocking:
            self.blocking_commands.add(cmd)
        else:
            self.blocking_commands.discard(cmd)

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
            # hesap e-postaları, ayarlar ve hesap geçişi salt-okuma istemcisine gitmez
            out["accounts"], out["settings"], out["account_switch"] = [], {}, None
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
        if cmd == "search.global":
            # Salt-okuma istemcisi: gizli oturum/terminal, şablon (prompt snippet'i kapsam dışı) ve gizli proje çıkar;
            # süzgeç hatası fail-closed. Sayaçlar ve `more` süzgeçten sonra yeniden hesaplanır (varlık/sayı sızmaz).
            zero_counts = {k: 0 for k in SEARCH_GLOBAL_KINDS}
            if "*" in terms or "*" in sids:
                return {**result, "results": [], "counts": zero_counts, "more": False}
            folded = {s.casefold() for s in sids if isinstance(s, str)}
            try:
                hidden_proj = {_fold_ident(str(x)) for x in self.hidden_projects()}
                proj_fail = False
            except Exception:  # süzgeç hatası: proje sonuçları fail-closed düşer
                LOG.exception("gizli proje süzgeci başarısız")
                hidden_proj, proj_fail = set(), True

            def keep_global(item: Any) -> bool:
                if not isinstance(item, dict) or self._is_secret(item, terms, sids):
                    return False
                kind = item.get("kind")
                if kind == "template":
                    return False  # template.list salt-okuma kapsamında değil; snippet prompt sızdırmasın
                sid = item.get("session_id")
                if isinstance(sid, str) and sid.casefold() in folded:
                    return False
                if kind == "project":
                    if proj_fail or "*" in hidden_proj:
                        return False
                    pid = item.get("project")
                    rid = item.get("id")
                    if isinstance(rid, str) and rid.startswith("project:"):
                        rid = rid[len("project:"):]
                    for val in (pid, item.get("title"), rid):
                        if isinstance(val, str) and val and _fold_ident(val) in hidden_proj:
                            return False
                return True

            original = result.get("results") or []
            kept = [r for r in original if keep_global(r)]
            counts = {k: 0 for k in SEARCH_GLOBAL_KINDS}
            for r in kept:
                kind = r.get("kind")
                if isinstance(kind, str):
                    counts[kind] = counts.get(kind, 0) + 1
            more = bool(result.get("more")) and len(kept) == len(original)
            return {**result, "results": kept, "counts": counts, "more": more}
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

    async def run_shutdown_hooks(self, kill_terminals: bool) -> None:
        """Kapanış kancalarını tek kez çalıştırır (daemon.shutdown ve uvicorn kapanışı ortak yol). Sonraki çağrılar
        aynı görevi bekler; bekleyenin iptali (soket koptu) kancaları yarıda kesmez."""
        if self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(self._run_shutdown_hooks(kill_terminals))
        await asyncio.shield(self._shutdown_task)

    async def _run_shutdown_hooks(self, kill_terminals: bool) -> None:
        for hook in self.shutdown_hooks:
            try:
                value = hook(kill_terminals)
                if inspect.isawaitable(value):
                    await value
            except Exception:
                LOG.exception("kapanış kancası başarısız")

    async def graceful_shutdown(self, kill_terminals: bool) -> None:
        """Tüm kapanış yolları için ortak temizlik: kancalar → çıkış isteği."""
        await self.run_shutdown_hooks(kill_terminals)
        self.request_exit()

    async def _shutdown(self, params: p.DaemonShutdownParams) -> dict[str, Any]:
        await self.run_shutdown_hooks(params.kill_terminals)
        LOG.info("daemon.shutdown istendi")
        asyncio.get_running_loop().call_later(0.2, self.request_exit)  # yanıt önce gitsin
        return {}

    def _diag(self, level: str, cmd: str, *, duration_ms: int, ok: bool, error_class: str | None = None,
              message: str = "", detail: dict[str, Any] | None = None, rate_limit: int = 100) -> None:
        """Komut sonucunu tanılama tablosuna yazar (argüman/gövde yazılmaz). Hata tanılamayı düşürmez."""
        if self.diag is None:
            return
        try:
            self.diag.record(level, "command", cmd, message=message, duration_ms=duration_ms, ok=ok,
                             error_class=error_class, detail=detail, rate_limit=rate_limit)
        except Exception:  # noqa: BLE001
            LOG.debug("tanılama kaydı yazılamadı", exc_info=True)

    async def _answer(self, client: Client, req: Any, lane: asyncio.Lock) -> None:
        """Komutu çalıştırıp yanıtı kuyruğa koyar. Aynı alanın (`worktree.*`, `settings.*`) komutları gönderildikleri
        sırayla koşar; uzun süren bir alan (ör. araç sürümlerini soran `setup.status`) ötekileri bekletmez."""
        async with lane:
            is_snapshot = req.cmd == "snapshot"
            if is_snapshot:
                client.begin_snapshot()
            try:
                resp = await self._dispatch(req)
                if client.read_only and resp.get("ok"):
                    data = self.redact_result(req.cmd, resp.get("data"))
                    if req.cmd == "history.session" and isinstance(data, dict) and data.get("session") is None:
                        resp = _err(req.id, "not_found", "oturum yok")
                    else:
                        resp = {**resp, "data": data}
            except BaseException:
                if is_snapshot:
                    client.abort_snapshot()
                raise
            if is_snapshot:
                client.finish_snapshot(resp)
            else:
                client.push(resp)

    async def _dispatch(self, req: Any) -> dict[str, Any]:
        handler = self.handlers.get(req.cmd)
        t0 = time.monotonic()
        if handler is None:
            dur = int((time.monotonic() - t0) * 1000)
            await asyncio.to_thread(self._diag, "WARNING", req.cmd, duration_ms=dur, ok=False,
                                    error_class="not_found", message="komut yok")
            return _err(req.id, "not_found", f"komut henüz yok: {req.cmd}")
        rid_token = loglama.request_id_var.set(f"{req.cmd}:{str(req.id)[:64]}")
        try:
            if req.cmd in self.blocking_commands:
                result = await asyncio.to_thread(handler, req.data)
            else:
                result = handler(req.data)
            if inspect.isawaitable(result):
                result = await result
            if hasattr(result, "model_dump"):
                result = result.model_dump(mode="json")
            dur = int((time.monotonic() - t0) * 1000)
            slow = dur >= self.slow_ms
            if slow:
                LOG.warning("yavaş komut: %s %d ms", req.cmd, dur, extra=loglama.log_ek(
                    category="command", diag_name=req.cmd, duration_ms=dur, ok=True,
                    error_class="slow", detail={"slow": True}, diag_recorded=True))
            # diag.clear sonrası tablo boş kalsın; diag.query/stats ise hata/yavaş değilse kendini kaydetmesin
            # (canlı UI yoklaması günde on binlerce gürültü satırı üretmesin).
            skip_self = req.cmd == "diag.clear" or (req.cmd in ("diag.query", "diag.stats") and not slow)
            if not skip_self:
                await asyncio.to_thread(
                    self._diag, "WARNING" if slow else "INFO", req.cmd, duration_ms=dur, ok=True,
                    error_class="slow" if slow else None, message=(
                        f"yavaş komut ({dur} ms)" if slow else ""),
                    detail={"slow": True} if slow else None)
            return {"v": 1, "id": req.id, "ok": True, "data": result if result is not None else {}}
        except ControlError as e:
            dur = int((time.monotonic() - t0) * 1000)
            expected_info = e.code in ("bad_request", "not_found", "confirm_required", "forbidden_profile")
            lvl = "INFO" if expected_info else "WARNING"
            LOG.log(logging.INFO if expected_info else logging.WARNING, "komut reddedildi: %s (%s)", req.cmd,
                    e.code, extra=loglama.log_ek(
                        category="command", diag_name=req.cmd, duration_ms=dur, ok=False, error_class=e.code,
                        diag_recorded=True))
            safe_msg = (self.diag.clean(e.message, 300) if self.diag is not None
                        else loglama.maskele(e.message)[:300])
            await asyncio.to_thread(self._diag, lvl, req.cmd, duration_ms=dur, ok=False,
                                    error_class=e.code, message=safe_msg)
            return _err(req.id, e.code, e.message, message_code=e.message_code, message_params=e.message_params)
        except Exception as e:  # noqa: BLE001 - beklenmeyen hata: traceback süzgeçten geçerek diag'a gider
            dur = int((time.monotonic() - t0) * 1000)
            tb = traceback.format_exc()
            # Önce maskele, sonra kırp: ws_control kırpmaz; diag.record/_safe_detail maskeler ve tail keser.
            LOG.error("komut başarısız: %s", req.cmd, exc_info=True, extra=loglama.log_ek(
                category="command", diag_name=req.cmd, duration_ms=dur, ok=False,
                error_class=type(e).__name__, detail={"traceback": tb}, diag_recorded=True))
            safe_err = (self.diag.clean(str(e), 300) if self.diag is not None
                        else loglama.maskele(str(e))[:300])
            await asyncio.to_thread(self._diag, "ERROR", req.cmd, duration_ms=dur, ok=False,
                                    error_class=type(e).__name__, message=safe_err,
                                    detail={"traceback": tb})
            return _err(req.id, "internal", "iç hata")
        finally:
            loglama.request_id_var.reset(rid_token)

    async def _handshake(self, ws: WebSocket) -> bool | str:
        """Başarıda "write" ya da "read" (kapsam), başarısızlıkta False."""
        try:
            msg = await asyncio.wait_for(ws.receive(), timeout=self.handshake_timeout)
        except TimeoutError:
            auth.record_login(False, "timeout")
            LOG.warning("hello zaman aşımı: bağlantı kapatılıyor", extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=False, error_class="timeout"))
            await ws.close(code=1008)
            return False
        if msg.get("type") == "websocket.disconnect":
            return False
        raw = msg.get("text")
        if not isinstance(raw, str):
            auth.record_login(False, "bad_request")
            LOG.warning("hello reddedildi: metin çerçevesi bekleniyordu", extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=False, error_class="bad_request"))
            await ws.send_json(_err("0", "bad_request", "ilk mesaj hello olmalı"))
            await ws.close(code=1008)
            return False
        try:
            req = REQ.validate_json(raw)
        except ValidationError:
            req = None
        if req is None or req.cmd != "hello":
            auth.record_login(False, "bad_request")
            LOG.warning("hello reddedildi: ilk mesaj hello olmalı", extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=False, error_class="bad_request"))
            rid = "0"
            try:
                rid = str(json.loads(raw).get("id", "0"))
            except (ValueError, AttributeError):
                pass
            await ws.send_json(_err(rid, "bad_request", "ilk mesaj hello olmalı"))
        elif not (auth.token_ok(req.data.token, self.token)
                  or (self.read_token and auth.token_ok(req.data.token, self.read_token))):
            auth.record_login(False, "invalid_token")
            LOG.warning("hello reddedildi: token geçersiz", extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=False, error_class="unauthorized"))
            await ws.send_json(_err(req.id, "unauthorized", "token geçersiz"))
        elif req.data.protocol_version != p.PROTOCOL_VERSION or req.v != p.PROTOCOL_VERSION:
            auth.record_login(False, "version_mismatch")
            LOG.warning("hello reddedildi: protokol sürümü uyuşmuyor", extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=False, error_class="version_mismatch"))
            await ws.send_json(_err(req.id, "version_mismatch", f"daemon protokol {p.PROTOCOL_VERSION}"))
        else:
            await ws.send_json({"v": 1, "id": req.id, "ok": True, "data": {
                "protocol_version": p.PROTOCOL_VERSION, "daemon_version": self.daemon_version}})
            scope = "write" if auth.token_ok(req.data.token, self.token) else "read"
            auth.record_login(True, scope)
            LOG.info("hello kabul edildi: kapsam=%s", scope, extra=loglama.log_ek(
                category="auth", diag_name="hello", ok=True))
            return scope
        await ws.close(code=1008)
        return False

    async def serve(self, ws: WebSocket) -> None:
        if not auth.host_ok(ws.headers, self.hosts):
            auth.record_login(False, "host_rejected")
            LOG.warning("kontrol soketi reddedildi: Host", extra=loglama.log_ek(
                category="auth", diag_name="host_guard", ok=False, error_class="host_rejected"))
            await ws.close(code=1008)
            return
        if not auth.origin_ok(ws.headers):
            auth.record_login(False, "origin_rejected")
            LOG.warning("kontrol soketi reddedildi: Origin", extra=loglama.log_ek(
                category="auth", diag_name="host_guard", ok=False, error_class="origin_rejected"))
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
        lanes: dict[str, asyncio.Lock] = {}
        slow: set[asyncio.Task[None]] = set()
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                text = msg.get("text")
                if not isinstance(text, str):
                    LOG.warning("kontrol soketi: metin çerçevesi bekleniyordu", extra=loglama.log_ek(
                        category="protocol", diag_name="control_frame", ok=False, error_class="bad_request"))
                    client.push(_err("0", "bad_request", "geçersiz istek"))
                    await asyncio.sleep(0.05)
                    await ws.close(code=1008)
                    break
                try:
                    req = REQ.validate_json(text)
                except ValidationError as e:
                    client.push(_invalid_request(text, e))
                    continue
                if req.cmd == "hello":
                    client.push(_err(req.id, "bad_request", "zaten hello yapıldı"))
                    continue
                if client.read_only and req.cmd not in auth.READ_COMMANDS:
                    LOG.warning("salt-okuma token'ı yazma komutu denedi: %s", req.cmd, extra=loglama.log_ek(
                        category="auth", diag_name="read_only", ok=False, error_class="unauthorized"))
                    client.push(_err(req.id, "unauthorized", "salt-okuma token'ı: bu komut yasak"))
                    continue
                task = asyncio.create_task(self._answer(client, req, lanes.setdefault(req.cmd.partition(".")[0], asyncio.Lock())))
                self._running.add(task)  # bağlantı kopsa da yarıda kesilmez (ör. worktree silme)
                task.add_done_callback(self._running.discard)
                await asyncio.wait({task}, timeout=None if req.cmd == "snapshot" else INLINE_S)
                if task.done():
                    task.result()
                    continue
                slow = {t for t in slow if not t.done()} | {task}
                if len(slow) >= MAX_SLOW:
                    await asyncio.wait(slow, return_when=asyncio.FIRST_COMPLETED)
        except (WebSocketDisconnect, RuntimeError):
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
