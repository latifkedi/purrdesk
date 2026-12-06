"""Veritabanını ControlHub'a bağlar: settings.get/set, activity.list, note.*, snapshot.settings/notes, olaylar."""

import json
import sqlite3

from .. import notes
from .. import protocol as p
from ..config import DEFAULT_ROOT, Config
from ..note_media import MediaSigner, NoteMediaStore
from ..ws_control import ControlError, ControlHub
from .store import Database, SafeModeError

MAX_VALUE_BYTES = 64 * 1024
MAX_KEY_LEN = 128
MIGRATIONS_DIR = DEFAULT_ROOT / "migrations"  # kodla birlikte gelir; --root'tan bağımsız


def register_db(hub: ControlHub, cfg: Config, *, media_token: str | None = None) -> Database:
    db = Database(cfg.data_dir / "masa.db", MIGRATIONS_DIR, cfg.data_dir / "backups")
    db.on_activity = lambda item: hub.publish("activity.appended", item)
    media_store: NoteMediaStore | None = None
    if media_token is not None:
        media_store = NoteMediaStore(cfg.notes_media_dir, db, cfg.note_media, MediaSigner(media_token))
    sign_fn = media_store.signer.sign if media_store is not None else None
    db.note_media_store = media_store  # app.py HTTP uçlarına bağlar

    def settings_set(params: p.SettingsSetParams) -> None:
        if params.key.startswith("_"):
            raise ControlError("bad_request", "ayar anahtarı '_' ile başlayamaz")
        if len(params.key) > MAX_KEY_LEN:
            raise ControlError("bad_request", "ayar anahtarı çok uzun")
        try:
            size = len(json.dumps(params.value, allow_nan=False))
        except ValueError:
            raise ControlError("bad_request", "ayar değeri NaN/Infinity içeremez") from None
        if size > MAX_VALUE_BYTES:
            raise ControlError("bad_request", "ayar değeri çok büyük")
        try:
            db.set_setting(params.key, params.value)
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte, ayar kaydedilmedi") from None

    def note_call(fn, *, write: bool):
        try:
            return db.with_conn(fn, write=write)
        except notes.NoteError as e:
            raise ControlError(e.code, e.message) from None
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte, not kaydedilmedi") from None
        except sqlite3.Error as e:
            if not write and db.safe_mode:
                return None  # tablosuz bellek içi kip: okuma boş döner
            raise ControlError("internal", f"not işlemi başarısız: {type(e).__name__}") from None

    def note_list(params: p.NoteListParams | None = None) -> p.NoteList:
        status = params.status if params is not None else None
        return p.NoteList(notes=note_call(lambda c: notes.list_notes(c, status, sign=sign_fn), write=False) or [])

    def note_add(params: p.NoteAddParams) -> p.Note:
        note = note_call(
            lambda c: notes.add_note(
                c, params.text, source=params.source, project=params.project, media=params.media, sign=sign_fn
            ),
            write=True,
        )
        hub.publish("note.changed", note)
        return note

    def note_update(params: p.NoteUpdateParams) -> p.Note:
        note = note_call(
            lambda c: notes.update_note(
                c, params.id, status=params.status, agent_note=params.agent_note, project=params.project, sign=sign_fn
            ),
            write=True,
        )
        hub.publish("note.changed", note)
        return note

    def note_delete(params: p.NoteDeleteParams) -> None:
        orphan_shas = note_call(lambda c: notes.delete_note(c, params.id), write=True) or []
        if media_store is not None and orphan_shas:
            media_store.gc_candidates(orphan_shas)
        hub.publish("note.deleted", p.NoteDeleted(id=params.id))

    def note_media_attach(params: p.NoteMediaAttachParams) -> p.Note:
        note = note_call(
            lambda c: notes.attach_media(c, params.note_id, params.sha256, params.original_name, sign=sign_fn),
            write=True,
        )
        hub.publish("note.changed", note)
        return note

    def note_media_detach(params: p.NoteMediaDetachParams) -> p.Note:
        note, removed = note_call(
            lambda c: notes.detach_media(c, params.note_id, params.sha256, sign=sign_fn),
            write=True,
        )
        if removed and media_store is not None:
            media_store.gc_candidates([params.sha256])
        hub.publish("note.changed", note)
        return note

    def note_media_sign(params: p.NoteMediaSignParams) -> p.NoteMediaSigned:
        if media_store is None:
            raise ControlError("internal", "medya servisi etkin değil")
        if media_store.lookup_blob(params.sha256) is None:
            raise ControlError("not_found", f"medya bulunamadı: {params.sha256[:12]}")
        url, exp_ms = media_store.signer.sign(params.sha256)
        return p.NoteMediaSigned(sha256=params.sha256, url=url, expires_at=exp_ms)

    hub.register("note.list", note_list)
    hub.register("note.add", note_add)
    hub.register("note.update", note_update)
    hub.register("note.delete", note_delete)
    hub.register("note.media_attach", note_media_attach)
    hub.register("note.media_detach", note_media_detach)
    hub.register("note.media_sign", note_media_sign)
    hub.register_snapshot("notes", lambda: note_list().notes)
    hub.register("settings.get", lambda _params: p.SettingsValues(values=db.settings()))
    hub.register("settings.set", settings_set)
    hub.register("activity.list", lambda q: p.ActivityList(items=db.list_activity(q.project_id, q.before, q.limit)))
    hub.register_snapshot("settings", db.settings)
    hub.register_snapshot("safe_mode", lambda: bool(db.safe_mode))
    hub.shutdown_hooks.append(lambda _kill: db.close())
    return db
