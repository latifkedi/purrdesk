"""Notlar kuyruğu (P21 + Paket C medya): link, metin ve resim/video ekleri; ajanlar işleyip durumunu günceller.

İşlevler yalnız bir `sqlite3.Connection` alır: daemon (tek yazıcı kilidi altında) ve `tools/notlar.py`
(daemon kapalıyken doğrudan SQLite) aynı kodu kullanır. Ekleme yolu tektir: `add_note` (kaynak masa/cli/telegram).
Metin hiçbir yerde HTML olarak işlenmez; burada yalnız normalize edilir (CRLF, denetim karakterleri).
"""

from collections.abc import Callable, Sequence
import re
import sqlite3
import time
from typing import get_args

from . import protocol as p
from .note_media import kind_for_mime, sanitize_original_name, validate_sha256, MediaError

MAX_TEXT_BYTES = 16 * 1024
MAX_PROJECT_CHARS = 80
MAX_AGENT_NOTE_CHARS = 2000
MAX_NOTES = 1000
MAX_MEDIA_PER_NOTE = 20
STATUSES: tuple[str, ...] = get_args(p.NoteStatus)
SOURCES: tuple[str, ...] = get_args(p.NoteSource)
# \n ve \t dışındaki C0/C1 denetim karakterleri (ESC dahil): CLI çıktısında terminali yönlendiremesin.
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_COLS = "id, text, kind, status, source, project, agent_note, created_at, updated_at"
_MEDIA_COLS = "id, note_id, sha256, mime, size_bytes, original_name, created_at, position"

SignFn = Callable[[str], tuple[str, int]]


class NoteError(ValueError):
    def __init__(self, code: p.ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> int:
    return int(time.time() * 1000)


def clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    return _CTRL.sub("", text).strip()


def _utf8_len(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError:  # eşsiz vekil (lone surrogate): SQLite'a yazılamaz
        raise NoteError("bad_request", "metin geçersiz karakter içeriyor") from None


def note_text(raw: object, *, allow_empty: bool = False) -> str:
    if not isinstance(raw, str):
        raise NoteError("bad_request", "not metni metin olmalı")
    text = clean_text(raw)
    if not text and not allow_empty:
        raise NoteError("bad_request", "not metni boş olamaz")
    if _utf8_len(text) > MAX_TEXT_BYTES:
        raise NoteError("bad_request", f"not metni çok uzun (en çok {MAX_TEXT_BYTES // 1024} KiB)")
    return text


def kind_of(text: str) -> str:
    return "link" if _URL.search(text) else "metin"


def links_in(text: str) -> list[str]:
    return _URL.findall(text)


def _project(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = " ".join(clean_text(raw).split())
    if len(text) > MAX_PROJECT_CHARS:
        raise NoteError("bad_request", f"proje etiketi en çok {MAX_PROJECT_CHARS} karakter")
    _utf8_len(text)
    return text or None


def _agent_note(raw: str) -> str | None:
    text = clean_text(raw)
    if len(text) > MAX_AGENT_NOTE_CHARS:
        raise NoteError("bad_request", f"ajan notu en çok {MAX_AGENT_NOTE_CHARS} karakter")
    _utf8_len(text)
    return text or None


def _media_item(r: tuple, sign: SignFn | None = None) -> p.NoteMedia:
    url: str | None = None
    exp_ms: int | None = None
    if sign is not None:
        url, exp_ms = sign(r[2])
    return p.NoteMedia.model_validate({
        "id": r[0], "sha256": r[2], "mime": r[3], "kind": kind_for_mime(r[3]),
        "size_bytes": r[4], "original_name": r[5], "created_at": r[6], "position": r[7],
        "url": url, "url_expires_at": exp_ms,
    })


def _load_media_map(conn: sqlite3.Connection, note_ids: Sequence[int], sign: SignFn | None = None) -> dict[int, list[p.NoteMedia]]:
    if not note_ids:
        return {}
    marks = ",".join("?" for _ in note_ids)
    rows = conn.execute(
        f"SELECT {_MEDIA_COLS} FROM note_media WHERE note_id IN ({marks}) ORDER BY position ASC, id ASC",
        tuple(note_ids),
    ).fetchall()
    grouped: dict[int, list[p.NoteMedia]] = {}
    for r in rows:
        grouped.setdefault(int(r[1]), []).append(_media_item(r, sign))
    return grouped


def _row(r: tuple, media: list[p.NoteMedia] | None = None) -> p.Note:
    return p.Note.model_validate({
        "id": r[0], "text": r[1], "kind": r[2], "status": r[3], "source": r[4],
        "project": r[5], "agent_note": r[6], "created_at": r[7], "updated_at": r[8],
        "media": media or [],
    })


def _note_id(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise NoteError("bad_request", "not kimliği pozitif tam sayı olmalı")
    return raw


def _check_sha(raw: object) -> str:
    try:
        return validate_sha256(raw)
    except MediaError as e:
        raise NoteError("bad_request", e.message) from None


def _normalize_media_refs(raw_refs: Sequence[p.NoteMediaRef | tuple[str, str]]) -> list[tuple[str, str]]:
    if len(raw_refs) > MAX_MEDIA_PER_NOTE:
        raise NoteError("bad_request", f"bir notta en çok {MAX_MEDIA_PER_NOTE} medya olabilir")
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in raw_refs:
        if isinstance(item, p.NoteMediaRef):
            sha, name = item.sha256, item.original_name
        else:
            sha, name = item
        sha = _check_sha(sha)
        if sha in seen:
            continue
        seen.add(sha)
        _utf8_len(name)
        out.append((sha, name))
    return out


def add_note(conn: sqlite3.Connection, text: object = "", *, source: str = "masa", project: str | None = None,
             media: Sequence[p.NoteMediaRef | tuple[str, str]] = (), now: int | None = None,
             sign: SignFn | None = None) -> p.Note:
    """Tek ekleme yolu. Sayı sınırı denetimi, not ve medya bağlama aynı yazma işleminde."""
    refs = _normalize_media_refs(media)
    body = note_text(text, allow_empty=bool(refs))
    if source not in SOURCES:
        raise NoteError("bad_request", f"bilinmeyen kaynak: {source}")
    tag = _project(project)
    ts = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        (count,) = conn.execute("SELECT COUNT(*) FROM notes").fetchone()
        if count >= MAX_NOTES:
            raise NoteError("limit_reached", f"en çok {MAX_NOTES} not tutulur; bitmiş notları sil")
        row = conn.execute(
            f"INSERT INTO notes (text, kind, status, source, project, created_at, updated_at) "
            f"VALUES (?, ?, 'acik', ?, ?, ?, ?) RETURNING {_COLS}",
            (body, kind_of(body), source, tag, ts, ts)).fetchone()
        nid = int(row[0])
        for pos, (sha, raw_name) in enumerate(refs):
            blob = conn.execute("SELECT mime, ext, size_bytes FROM media_blobs WHERE sha256 = ?", (sha,)).fetchone()
            if blob is None:
                raise NoteError("not_found", f"medya bulunamadı: {sha[:12]}")
            mime, ext, size_bytes = blob
            clean_name = sanitize_original_name(raw_name, ext)
            conn.execute(
                "INSERT OR IGNORE INTO note_media (note_id, sha256, mime, size_bytes, original_name, created_at, position) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nid, sha, mime, size_bytes, clean_name, ts, pos),
            )
        attached = _load_media_map(conn, [nid], sign).get(nid, [])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return _row(row, attached)


def update_note(conn: sqlite3.Connection, note_id: object, *, status: str | None = None,
                agent_note: str | None = None, project: str | None = None, now: int | None = None,
                sign: SignFn | None = None) -> p.Note:
    """Verilen alanları günceller (None: değişmez; "" ajan notunu/projeyi temizler). Yoksa not_found."""
    nid = _note_id(note_id)
    sets: list[str] = []
    args: list[object] = []
    if status is not None:
        if status not in STATUSES:
            raise NoteError("bad_request", f"geçersiz durum: {status} ({', '.join(STATUSES)})")
        sets.append("status = ?")
        args.append(status)
    if agent_note is not None:
        sets.append("agent_note = ?")
        args.append(_agent_note(agent_note))
    if project is not None:
        sets.append("project = ?")
        args.append(_project(project))
    if not sets:
        found = get_note(conn, nid, sign=sign)
        if found is None:
            raise NoteError("not_found", f"not yok: {nid}")
        return found
    sets.append("updated_at = ?")
    args.append(now if now is not None else _now())
    row = conn.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id = ? RETURNING {_COLS}", (*args, nid)).fetchone()
    if row is None:
        raise NoteError("not_found", f"not yok: {nid}")
    attached = _load_media_map(conn, [nid], sign).get(nid, [])
    return _row(row, attached)


def attach_media(conn: sqlite3.Connection, note_id: object, sha256: object, original_name: str, *,
                 now: int | None = None, sign: SignFn | None = None) -> p.Note:
    """Mevcut nota medya bağlar. Aynı (note_id, sha256) zaten bağlıysa tek kopya kalır (idempotent)."""
    nid = _note_id(note_id)
    sha = _check_sha(sha256)
    _utf8_len(original_name)
    ts = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        exists = conn.execute("SELECT id FROM notes WHERE id = ?", (nid,)).fetchone()
        if exists is None:
            raise NoteError("not_found", f"not yok: {nid}")
        blob = conn.execute("SELECT mime, ext, size_bytes FROM media_blobs WHERE sha256 = ?", (sha,)).fetchone()
        if blob is None:
            raise NoteError("not_found", f"medya bulunamadı: {sha[:12]}")
        mime, ext, size_bytes = blob
        already = conn.execute(
            "SELECT id FROM note_media WHERE note_id = ? AND sha256 = ?", (nid, sha)
        ).fetchone()
        if already is None:
            (cnt,) = conn.execute("SELECT COUNT(*) FROM note_media WHERE note_id = ?", (nid,)).fetchone()
            if cnt >= MAX_MEDIA_PER_NOTE:
                raise NoteError("limit_reached", f"bir notta en çok {MAX_MEDIA_PER_NOTE} medya olabilir")
            (next_pos,) = conn.execute(
                "SELECT COALESCE(MAX(position) + 1, 0) FROM note_media WHERE note_id = ?", (nid,)
            ).fetchone()
            clean_name = sanitize_original_name(original_name, ext)
            conn.execute(
                "INSERT INTO note_media (note_id, sha256, mime, size_bytes, original_name, created_at, position) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nid, sha, mime, size_bytes, clean_name, ts, int(next_pos)),
            )
            row = conn.execute(f"UPDATE notes SET updated_at = ? WHERE id = ? RETURNING {_COLS}", (ts, nid)).fetchone()
        else:
            row = conn.execute(f"SELECT {_COLS} FROM notes WHERE id = ?", (nid,)).fetchone()
        attached = _load_media_map(conn, [nid], sign).get(nid, [])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return _row(row, attached)


def detach_media(conn: sqlite3.Connection, note_id: object, sha256: object, *,
                 now: int | None = None, sign: SignFn | None = None) -> tuple[p.Note, bool]:
    """Nottan medya ilişkisini kaldırır; (güncel_not, kaldırıldı_mı) döner."""
    nid = _note_id(note_id)
    sha = _check_sha(sha256)
    ts = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        exists = conn.execute("SELECT id FROM notes WHERE id = ?", (nid,)).fetchone()
        if exists is None:
            raise NoteError("not_found", f"not yok: {nid}")
        deleted = conn.execute(
            "DELETE FROM note_media WHERE note_id = ? AND sha256 = ? RETURNING id", (nid, sha)
        ).fetchone()
        if deleted is not None:
            row = conn.execute(f"UPDATE notes SET updated_at = ? WHERE id = ? RETURNING {_COLS}", (ts, nid)).fetchone()
        else:
            row = conn.execute(f"SELECT {_COLS} FROM notes WHERE id = ?", (nid,)).fetchone()
        attached = _load_media_map(conn, [nid], sign).get(nid, [])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return _row(row, attached), deleted is not None


def delete_note(conn: sqlite3.Connection, note_id: object) -> list[str]:
    """Notu ve medya ilişkilerini siler; çöp toplayıcı için nota bağlı sha256 listesini döner."""
    nid = _note_id(note_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        shas = [str(r[0]) for r in conn.execute("SELECT sha256 FROM note_media WHERE note_id = ?", (nid,)).fetchall()]
        if conn.execute("DELETE FROM notes WHERE id = ? RETURNING id", (nid,)).fetchone() is None:
            raise NoteError("not_found", f"not yok: {nid}")
        # PRAGMA foreign_keys kapalıysa bile ilişki satırları temizlensin
        conn.execute("DELETE FROM note_media WHERE note_id = ?", (nid,))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return shas


def get_note(conn: sqlite3.Connection, note_id: int, *, sign: SignFn | None = None) -> p.Note | None:
    row = conn.execute(f"SELECT {_COLS} FROM notes WHERE id = ?", (note_id,)).fetchone()
    if not row:
        return None
    attached = _load_media_map(conn, [int(row[0])], sign).get(int(row[0]), [])
    return _row(row, attached)


def list_notes(conn: sqlite3.Connection, status: str | None = None, *, sign: SignFn | None = None) -> list[p.Note]:
    """En yeni üstte. `status` verilirse yalnız o durum."""
    if status is not None and status not in STATUSES:
        raise NoteError("bad_request", f"geçersiz durum: {status}")
    rows = conn.execute(
        f"SELECT {_COLS} FROM notes WHERE (?1 IS NULL OR status = ?1) ORDER BY created_at DESC, id DESC LIMIT ?2",
        (status, MAX_NOTES)).fetchall()
    ids = [int(r[0]) for r in rows]
    media_map = _load_media_map(conn, ids, sign)
    return [_row(r, media_map.get(int(r[0]), [])) for r in rows]
