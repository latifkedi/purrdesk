"""Sahte daemon (P1b): arayüz paketleri gerçek daemon olmadan bununla çalışır.

Gerçek uçları açar (plan §4.3), yanıtları protocol/fixtures/valid'den verir, hello'dan sonra
zamanlanmış olay senaryosu yayar, terminal soketinde kayıtlı çıktıyı oynatıp girdiyi yankılar.
Güvenlik kuralları gerçek daemon'daki gibi: yalnız 127.0.0.1, Host/Origin ve token denetimi.

Kullanım: python tools/mock_daemon.py [--port 8780] [--interval 2] [--token T]
Token verilmezse üretilir ve yalnız data/runtime/mock-daemon.json'a yazılır (ekrana basılmaz).
"""

import argparse
import asyncio
import datetime
import itertools
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "daemon" / "src"))

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import TypeAdapter, ValidationError  # noqa: E402

from masa_daemon import auth, config, note_media, note_media_api, notes, protocol as p  # noqa: E402
from masa_daemon.db.migrate import migrate  # noqa: E402
from masa_daemon.db.store import Database  # noqa: E402

# Paralel e2e: UI 5173 dışı bir portta koşarsa (ui/playwright.config.ts) o Origin de kabul edilir; yalnız bu test aracında.
if os.environ.get("MASA_UI_PORT"):
    auth.ALLOWED_ORIGINS = auth.ALLOWED_ORIGINS | {f"http://127.0.0.1:{os.environ['MASA_UI_PORT']}"}

HOST = "127.0.0.1"
DEFAULT_PORT = 8780  # gerçek daemon kullanıcı başına otomatik port (38400-39399), legacy/v1 8771
VALID = ROOT / "protocol" / "fixtures" / "valid"
TERM_OUTPUT = ROOT / "protocol" / "fixtures" / "term_output.txt"
RESET = b"\x1bc"
REQ = TypeAdapter(p.ControlRequest)
TERM_IN = TypeAdapter(p.TermClientFrame)


def _fixture(name: str) -> dict:
    return json.loads((VALID / name).read_text(encoding="utf-8"))


def _err(rid: str, code: str, message: str) -> dict:
    return {"v": 1, "id": rid, "ok": False, "error": {"code": code, "message": message}}


def _notes_db(seed: list[dict]) -> sqlite3.Connection:
    """Bağlantı başına bellek içi not deposu (gerçek notes.py mantığı); fixture notlarıyla başlar."""
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    migrate(conn, ROOT / "migrations", None)
    for n in seed:
        conn.execute("INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            n["id"], n["text"], n["kind"], n["status"], n["source"], n.get("project"), n.get("agent_note"),
            n["created_at"], n["updated_at"]))
    return conn


def _sync_blobs(conn: sqlite3.Connection, store: note_media.NoteMediaStore) -> None:
    """Uygulama düzeyi medya deposundaki blob kayıtlarını bağlantı bellek içi SQLite'ına yansıtır."""
    rows = store.db.with_conn(
        lambda c: c.execute("SELECT sha256, mime, ext, size_bytes, created_at, last_uploaded_at FROM media_blobs").fetchall(),
        write=False,
    )
    for r in rows:
        conn.execute("INSERT OR IGNORE INTO media_blobs VALUES (?, ?, ?, ?, ?, ?)", r)


def _note_cmd(conn: sqlite3.Connection, cmd: str, d, store: note_media.NoteMediaStore) -> object:
    sign = store.signer.sign
    if cmd == "note.list":
        return {"notes": [n.model_dump(mode="json") for n in notes.list_notes(conn, d.status, sign=sign)]}
    if cmd == "note.add":
        if d.media:
            _sync_blobs(conn, store)
        return notes.add_note(conn, d.text, source=d.source, project=d.project, media=d.media, sign=sign).model_dump(mode="json")
    if cmd == "note.update":
        return notes.update_note(conn, d.id, status=d.status, agent_note=d.agent_note,
                                 project=d.project, sign=sign).model_dump(mode="json")
    if cmd == "note.media_attach":
        _sync_blobs(conn, store)
        return notes.attach_media(conn, d.note_id, d.sha256, d.original_name, sign=sign).model_dump(mode="json")
    if cmd == "note.media_detach":
        note, _ = notes.detach_media(conn, d.note_id, d.sha256, sign=sign)
        return note.model_dump(mode="json")
    if cmd == "note.media_sign":
        if store.lookup_blob(d.sha256) is None:
            raise notes.NoteError("not_found", f"medya bulunamadı: {d.sha256[:12]}")
        url, exp_ms = sign(d.sha256)
        return {"sha256": d.sha256, "url": url, "expires_at": exp_ms}
    notes.delete_note(conn, d.id)
    return {}


FIXTURE_DAY = datetime.date(2026, 11, 12)  # fixture'daki proje devir tarihleri bu güne göre yazıldı


def _age_shift(project: dict) -> dict:
    """Fixture devir tarihlerini bugüne kaydırır: aktif/pasif ayrımı (14 gün) e2e'yi zamanla kırmasın."""
    days = (datetime.date.today() - FIXTURE_DAY).days
    upd = project.get("updated")
    if days <= 0 or not isinstance(upd, str):
        return project
    try:
        new = datetime.date.fromisoformat(upd) + datetime.timedelta(days=days)
    except ValueError:
        return project
    return {**project, "updated": new.isoformat()}


def create_app(token: str, port: int, interval: float) -> FastAPI:
    app = FastAPI()
    hosts = auth.allowed_hosts(HOST, port)
    media_root = Path(tempfile.mkdtemp(prefix="masa-mock-media-"))
    media_db = Database(media_root / "mock.db", ROOT / "migrations", None)
    media_store = note_media.NoteMediaStore(
        media_root / "notes-media", media_db, config.NoteMediaConfig(), note_media.MediaSigner(token)
    )
    note_media_api.setup(app, media_store, token)

    def _cleanup_media() -> None:
        media_db.close()
        shutil.rmtree(media_root, ignore_errors=True)

    app.router.add_event_handler("shutdown", _cleanup_media)
    results = {cmd: _fixture(f"response.{cmd}.json")["data"] for cmd in p.COMMANDS}
    results["hello"] = {"protocol_version": p.PROTOCOL_VERSION, "daemon_version": "mock"}
    events = [_fixture(f"event.{e}.json") for e in p.EVENTS]
    terminals = {t["id"] for t in results["snapshot"]["terminals"]}
    # e2e: ilk kurulum penceresi daha önce kapatılmış sayılır, yoksa her ekranı örter (fixture'daki araç durumu ve
    # üretim davranışı değişmez). k4-kurulum.spec bu ayarı kendi WebSocket yönlendirmesiyle siler.
    snap = results["snapshot"]
    results["snapshot"] = {**snap, "settings": {**(snap.get("settings") or {}), "setup_dismissed": True,
                                                  "ilk_acilis_goruldu": True, "tur_goruldu": True,
                                                  "tanisma_davet_goruldu": True},
                           "projects": [_age_shift(x) for x in snap["projects"]]}

    def allowed(headers) -> bool:
        return auth.host_ok(headers, hosts) and auth.origin_ok(headers)

    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        if not auth.host_ok(request.headers, hosts) or not auth.origin_ok(request.headers):
            return JSONResponse({"detail": "host ya da origin reddedildi"}, status_code=403)
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict:
        return p.Health(ok=True, protocol_version=p.PROTOCOL_VERSION,
                        daemon_version="mock", pid=os.getpid()).model_dump()

    async def handshake(ws: WebSocket) -> bool:
        try:
            req = REQ.validate_json(await ws.receive_text())
        except ValidationError:
            req = None
        if req is None or req.cmd != "hello":
            await ws.send_json(_err(getattr(req, "id", "0"), "bad_request", "ilk mesaj hello olmalı"))
        elif not secrets.compare_digest(req.data.token, token):
            await ws.send_json(_err(req.id, "unauthorized", "token geçersiz"))
        elif req.data.protocol_version != p.PROTOCOL_VERSION or req.v != p.PROTOCOL_VERSION:
            await ws.send_json(_err(req.id, "version_mismatch", f"daemon protokol {p.PROTOCOL_VERSION}"))
        else:
            await ws.send_json({"v": 1, "id": req.id, "ok": True, "data": results["hello"]})
            return True
        await ws.close(code=1008)
        return False

    async def scenario(ws: WebSocket) -> None:
        for seq, ev in enumerate(itertools.cycle(events), 1):
            await asyncio.sleep(interval)
            await ws.send_json({**ev, "seq": seq})

    @app.websocket("/ws/control")
    async def control(ws: WebSocket) -> None:
        if not allowed(ws.headers):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            if not await handshake(ws):
                return
        except WebSocketDisconnect:
            return  # istemci hello göndermeden kapandı
        task = asyncio.create_task(scenario(ws))
        note_conn = _notes_db(results["snapshot"].get("notes", []))
        try:
            while True:
                try:
                    req = REQ.validate_json(await ws.receive_text())
                except ValidationError:
                    await ws.send_json(_err("0", "bad_request", "geçersiz istek"))
                    continue
                if req.cmd == "project.get" and req.data.project_id not in {
                        x["id"] for x in results["snapshot"]["projects"]}:
                    await ws.send_json(_err(req.id, "not_found", "proje yok"))
                    continue
                if req.cmd.startswith("note."):
                    try:
                        data = _note_cmd(note_conn, req.cmd, req.data, media_store)
                    except notes.NoteError as e:
                        await ws.send_json(_err(req.id, e.code, e.message))
                        continue
                    await ws.send_json({"v": 1, "id": req.id, "ok": True, "data": data})
                    continue
                data = results[req.cmd]
                if req.cmd == "snapshot":
                    data = {**data, "notes": _note_cmd(note_conn, "note.list", p.NoteListParams(), media_store)["notes"]}
                await ws.send_json({"v": 1, "id": req.id, "ok": True, "data": data})
                if req.cmd == "setup.install":
                    # gerçek daemon gibi kurulumun sonunu olayla bildirir (yoksa arayüz "kuruluyor"da kalır);
                    # sahte daemon ağ denemez: sonuç her zaman "atlandi-ag"
                    await ws.send_json({"v": 1, "seq": 0, "event": "setup.progress", "data": {
                        "target": req.data.target, "phase": "atlandi-ag",
                        "message": "Ağa ulaşılamadı. Bağlantıyı denetleyip tekrar dene."}})
        except WebSocketDisconnect:
            pass
        finally:
            task.cancel()
            note_conn.close()

    @app.websocket("/ws/term/{tid}")
    async def term(ws: WebSocket, tid: str) -> None:
        if not allowed(ws.headers):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            frame = TERM_IN.validate_json(await ws.receive_text())
        except ValidationError:
            frame = None
        except WebSocketDisconnect:
            return  # istemci attach göndermeden kapandı
        if not isinstance(frame, p.AttachFrame) or not secrets.compare_digest(frame.token, token):
            await ws.send_json({"type": "error", "code": "unauthorized", "message": "attach geçersiz"})
            await ws.close(code=1008)
            return
        if tid not in terminals:
            await ws.send_json({"type": "error", "code": "not_found", "message": "terminal yok"})
            await ws.close(code=1008)
            return
        # git satır sonunu değiştirebilir; terminal CRLF bekler
        recorded = TERM_OUTPUT.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        await ws.send_bytes(RESET + recorded)
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    await ws.send_bytes(msg["bytes"])
                    continue
                try:
                    TERM_IN.validate_json(msg.get("text") or "")
                except ValidationError:
                    await ws.send_json({"type": "error", "code": "bad_request", "message": "geçersiz çerçeve"})
        except WebSocketDisconnect:
            pass

    return app


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Masa sahte daemon")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--token")
    args = ap.parse_args(argv)
    token = args.token or secrets.token_urlsafe(32)
    info = ROOT / "data" / "runtime" / "mock-daemon.json"
    if not args.token:
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text(json.dumps({"port": args.port, "pid": os.getpid(), "token": token}), encoding="utf-8")
    try:
        uvicorn.run(create_app(token, args.port, args.interval), host=HOST, port=args.port,
                    log_level="warning", access_log=False)
    finally:
        if not args.token:
            info.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
