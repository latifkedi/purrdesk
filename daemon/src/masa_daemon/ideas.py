"""Fikirler (W1-C + v0.3 madde 14): yerel SQLite fikirleri + canlı, salt-okunur vault fikirleri tek listede.

Mimari karar (neden yalnız yerel SQLite'a yazılır, vault salt okunur kalır):
- Masa'nın yerel fikirleri (kullanıcı "+ Fikir" ile ekledikleri ve MCP `masa_fikir_ekle`) SQLite `ideas` tablosunda
  (migration 0011) durur; durum güncelleme (`demleniyor` / `plana_alindi` / `birakildi`), düzenleme, silme ve daemon
  kapalıyken MCP ekleme yalnız yerel veritabanında tutarlı çalışır.
- Vault kaynakları (`inbox.md`, `02-notlar/Proje fikirleri.md` + `type: fikir` / `tags: fikir` notları) salt okunur
  taranır ve Poller dosya değişince canlı tazeler (`ideas.changed`). `idea.add` doğrudan `inbox.md`'ye yazsaydı, Masa'da
  silinen ya da durumu değişen fikir `inbox.md`'den geri gelip çelişki yaratırdı; ayrıca tanınan/yeni vault'ta `inbox.md`
  olmayabilir. Kullanıcı isterse panoya Markdown dışa aktarır veya Gelen kutusu panelinden `inbox.append` kullanır.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .vault.ideas_source import (
    DEFAULT_IDEA_SOURCES,
    VaultIdeasIndex,
    dedup_key,
    fold_ascii,
    parse_inbox_ideas,
    parse_note_ideas,
    scan_vault_ideas,
)

STATUSES = ("demleniyor", "plana_alindi", "birakildi")
SOURCES = ("masa", "ajan", "ice_aktarim")
ALL_SOURCES = ("masa", "ajan", "ice_aktarim", "vault_inbox", "vault_not")
TITLE_MAX = 120
NOTE_MAX = 2000
MAX_IDEAS = 2000
MAX_CANDIDATES = 200
MAX_IMPORT = 50
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_COLS = "id, title, note, status, source, origin, created_at, updated_at"


class IdeaError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _now() -> int:
    return int(time.time() * 1000)


def _line(raw: object, cap: int, what: str, *, required: bool) -> str:
    if not isinstance(raw, str):
        raise IdeaError("bad_request", f"{what} metin olmalı")
    text = " ".join(_CTRL.sub(" ", raw).split())
    if required and not text:
        raise IdeaError("bad_request", f"{what} boş olamaz")
    if len(text) > cap:
        raise IdeaError("bad_request", f"{what} en çok {cap} karakter")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise IdeaError("bad_request", f"{what} geçersiz karakter içeriyor") from None
    return text


def _note(raw: object) -> str:
    if not isinstance(raw, str):
        raise IdeaError("bad_request", "not metin olmalı")
    text = _CTRL.sub("", raw.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(text) > NOTE_MAX:
        raise IdeaError("bad_request", f"not en çok {NOTE_MAX} karakter")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise IdeaError("bad_request", "not geçersiz karakter içeriyor") from None
    return text


def _status(raw: object) -> str:
    if raw not in STATUSES:
        raise IdeaError("bad_request", f"durum şunlardan biri olmalı: {', '.join(STATUSES)}")
    return str(raw)


def _row(r: tuple) -> dict:
    return {"id": r[0], "title": r[1], "note": r[2], "status": r[3], "source": r[4], "origin": r[5],
            "created_at": r[6], "updated_at": r[7]}


def list_ideas(conn: sqlite3.Connection, status: str | None = None) -> list[dict]:
    if status is None:
        rows = conn.execute(f"SELECT {_COLS} FROM ideas ORDER BY created_at DESC, id DESC LIMIT ?", (MAX_IDEAS,)).fetchall()
    else:
        rows = conn.execute(f"SELECT {_COLS} FROM ideas WHERE status = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                            (_status(status), MAX_IDEAS)).fetchall()
    return [_row(r) for r in rows]


def get_idea(conn: sqlite3.Connection, idea_id: int) -> dict:
    r = conn.execute(f"SELECT {_COLS} FROM ideas WHERE id = ?", (idea_id,)).fetchone()
    if r is None:
        raise IdeaError("not_found", f"fikir bulunamadı: {idea_id}")
    return _row(r)


def add_idea(conn: sqlite3.Connection, title: object, note: object = "", *, status: object = "demleniyor",
             source: str = "masa", origin: str | None = None) -> dict:
    """Yeni fikir. `origin` doluysa ve zaten varsa mevcut kayıt döner (içe aktarma tekrar eklemez)."""
    t = _line(title, TITLE_MAX, "başlık", required=True)
    n, st = _note(note), _status(status)
    if source not in SOURCES:
        raise IdeaError("bad_request", "kaynak geçersiz")
    if origin is not None:
        hit = conn.execute(f"SELECT {_COLS} FROM ideas WHERE origin = ?", (origin,)).fetchone()
        if hit:
            return _row(hit)
    if conn.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] >= MAX_IDEAS:
        raise IdeaError("bad_request", f"en çok {MAX_IDEAS} fikir tutulur; eskileri sil")
    ts = _now()
    cur = conn.execute("INSERT INTO ideas (title, note, status, source, origin, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (t, n, st, source, origin, ts, ts))
    return get_idea(conn, int(cur.lastrowid))


def update_idea(conn: sqlite3.Connection, idea_id: int, *, title: object = None, note: object = None, status: object = None) -> dict:
    cur = get_idea(conn, idea_id)
    t = cur["title"] if title is None else _line(title, TITLE_MAX, "başlık", required=True)
    n = cur["note"] if note is None else _note(note)
    st = cur["status"] if status is None else _status(status)
    conn.execute("UPDATE ideas SET title = ?, note = ?, status = ?, updated_at = ? WHERE id = ?", (t, n, st, _now(), idea_id))
    return get_idea(conn, idea_id)


def delete_idea(conn: sqlite3.Connection, idea_id: int) -> None:
    if conn.execute("DELETE FROM ideas WHERE id = ?", (idea_id,)).rowcount == 0:
        raise IdeaError("not_found", f"fikir bulunamadı: {idea_id}")


# --- birleştirme, yinelenen eleme ve geriye uyumlu aday işlevleri ---

def _append_source(sources: list[str], src: str) -> None:
    if src and src not in sources:
        sources.append(src)


def merge_ideas(
    local_rows: list[dict[str, Any]],
    vault_rows: list[dict[str, Any]],
    *,
    status: str | None = None,
    source: str | None = None,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """Yerel SQLite fikirleri ile canlı vault fikirlerini tek listede birleştirir, yinelenenleri tekilleştirir.

    Eşleştirme sırası: önce tam `origin`, sonra Türkçe katlanmış başlık (`dedup_key`).
    Aynı fikir hem yerelde hem vault'ta varsa yerel kayıt korunur (düzenlenebilir), vault üst verisi (dosya, kategori,
    kaynak listesi) ona eklenir. İki vault kaynağında yinelenirse yapılandırılmış not (`vault_not`) önceliklidir.
    """
    merged: list[dict[str, Any]] = []
    by_origin: dict[str, int] = {}
    by_title: dict[str, int] = {}

    for r in local_rows:
        origin = r.get("origin") or ""
        item: dict[str, Any] = {
            "id": int(r["id"]),
            "key": origin or f"local:{r['id']}",
            "title": r["title"],
            "note": r["note"],
            "status": r["status"],
            "source": r["source"],
            "file": "",
            "category": "",
            "readonly": False,
            "sources": [r["source"]],
            "created_at": int(r["created_at"]),
            "updated_at": int(r["updated_at"]),
        }
        idx = len(merged)
        merged.append(item)
        if origin:
            by_origin.setdefault(origin, idx)
        tk = dedup_key(item["title"])
        if tk:
            by_title.setdefault(tk, idx)

    for v in vault_rows:
        origin = str(v.get("origin") or "")
        tk = dedup_key(str(v.get("title") or ""))
        hit_idx = by_origin.get(origin) if origin else None
        if hit_idx is None and tk:
            hit_idx = by_title.get(tk)

        if hit_idx is not None:
            existing = merged[hit_idx]
            _append_source(existing["sources"], str(v["source"]))
            if not existing["readonly"]:
                if not existing["file"] and v.get("file"):
                    existing["file"] = str(v["file"])
                if not existing["category"] and v.get("category"):
                    existing["category"] = str(v["category"])
                if not existing["note"] and v.get("note"):
                    existing["note"] = str(v["note"])
            else:
                # İki vault kaynağında çakışma: yapılandırılmış not (`vault_not`) gelen kutusundan daha zengindir
                prefer_new = (v["source"] == "vault_not" and existing["source"] != "vault_not") or (
                    v["source"] == existing["source"] and len(str(v.get("note", ""))) > len(existing["note"])
                )
                if prefer_new:
                    existing["source"] = str(v["source"])
                    existing["file"] = str(v.get("file", ""))
                    existing["category"] = str(v.get("category", ""))
                    if v.get("note"):
                        existing["note"] = str(v["note"])
                    if v.get("status") != "demleniyor":
                        existing["status"] = str(v["status"])
                existing["updated_at"] = max(existing["updated_at"], int(v.get("updated_at", 0)))
            if origin:
                by_origin.setdefault(origin, hit_idx)
            if tk:
                by_title.setdefault(tk, hit_idx)
            continue

        item = {
            "id": 0,
            "key": origin or f"vault:{len(merged)}",
            "title": str(v["title"]),
            "note": str(v.get("note", "")),
            "status": str(v.get("status", "demleniyor")),
            "source": str(v["source"]),
            "file": str(v.get("file", "")),
            "category": str(v.get("category", "")),
            "readonly": True,
            "sources": [str(v["source"])],
            "created_at": int(v.get("created_at", 0)),
            "updated_at": int(v.get("updated_at", 0)),
        }
        idx = len(merged)
        merged.append(item)
        if origin:
            by_origin.setdefault(origin, idx)
        if tk:
            by_title.setdefault(tk, idx)

    merged.sort(key=lambda x: (-x["created_at"], 1 if x["readonly"] else 0, -x["id"], x["key"]))

    if status is not None:
        st = _status(status)
        merged = [x for x in merged if x["status"] == st]
    if source is not None:
        if source not in ALL_SOURCES:
            raise IdeaError("bad_request", "kaynak geçersiz")
        merged = [x for x in merged if x["source"] == source or source in x["sources"]]
    if query is not None and query.strip():
        q = fold_ascii(query.strip())
        merged = [
            x for x in merged
            if q in fold_ascii(x["title"])
            or q in fold_ascii(x["note"])
            or q in fold_ascii(x["category"])
            or q in fold_ascii(x["file"])
        ]
    return merged[:MAX_IDEAS]


def inbox_candidates(text: str) -> list[dict]:
    """inbox.md madde satırlarının tamamını (fikir kelimesi şartı olmadan) aday biçiminde döner."""
    from .vault import gate

    _, _, body, err = gate._split_frontmatter(text)
    work = body if err is None else text.lstrip("\ufeff")
    parsed = parse_inbox_ideas(work, rel_path="inbox.md")
    return [
        {"origin": c["origin"], "title": c["title"], "note": c["note"][:400], "file": c["file"], "category": c["category"]}
        for c in parsed
    ]


def note_candidate(name: str, content: str) -> dict | None:
    """Frontmatter'ında `type: fikir` ya da etiketlerinde `fikir` olan not; E4 not asla."""
    from .vault import gate
    from .vault.ideas_source import _frontmatter_matches_idea

    res = gate.evaluate_text(content)
    if not res.visible:
        return None
    _, fm_block, body, err = gate._split_frontmatter(content)
    if err is not None or not _frontmatter_matches_idea(fm_block, res.fields):
        return None
    items = parse_note_ideas(body, name=name, rel_path=f"{name}.md")
    if not items:
        return None
    first = items[0]
    return {"origin": first["origin"], "title": first["title"], "note": first["note"][:400],
            "file": first["file"][:120], "category": first["category"]}


def vault_candidates(
    vault_root: Path,
    known_origins: set[str],
    allowlist: tuple[str, ...] = DEFAULT_IDEA_SOURCES,
) -> list[dict]:
    """Vault fikir kaynaklarından henüz yerelde olmayan adayları döner (salt okunur)."""
    found = scan_vault_ideas(vault_root, allowlist=allowlist)
    seen, res = set(known_origins), []
    for c in found:
        if c["origin"] not in seen:
            seen.add(c["origin"])
            res.append({
                "origin": c["origin"],
                "title": c["title"],
                "note": c["note"][:400],
                "file": c["file"][:160],
                "category": c["category"][:160],
            })
    return res[:MAX_CANDIDATES]


# --- daemon bağlantısı ---

def setup_ideas(app) -> None:  # noqa: ANN001 - FastAPI uygulaması
    """idea.* komutlarını ControlHub'a bağlar ve vault Poller değişikliklerinde `ideas.changed` yayar."""
    from . import protocol as p
    from .db.store import SafeModeError
    from .ws_control import ControlError

    st = app.state
    db, hub, cfg = st.db, st.hub, st.config
    vault_poller = getattr(st, "vault", None)
    fallback_index = VaultIdeasIndex(cfg.vault_root, allowlist=cfg.idea_sources) if vault_poller is None else None

    def call(fn, *, write: bool):
        try:
            return db.with_conn(fn, write=write)
        except IdeaError as e:
            raise ControlError(e.code, e.message) from None  # type: ignore[arg-type]
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte, fikir kaydedilmedi") from None
        except sqlite3.Error as e:
            if not write and db.safe_mode:
                return None  # tablosuz bellek içi kip: okuma boş döner
            raise ControlError("internal", f"fikir işlemi başarısız: {type(e).__name__}") from None

    def as_local_idea(d: dict) -> p.Idea:
        origin = d.get("origin") or ""
        return p.Idea.model_validate({
            "id": d["id"],
            "key": origin or f"local:{d['id']}",
            "title": d["title"],
            "note": d["note"],
            "status": d["status"],
            "source": d["source"],
            "file": "",
            "category": "",
            "readonly": False,
            "sources": [d["source"]],
            "created_at": d["created_at"],
            "updated_at": d["updated_at"],
        })

    def _vault_items(*, refresh: bool) -> list[dict[str, Any]]:
        if vault_poller is not None:
            return vault_poller.vault_ideas(refresh=refresh)
        assert fallback_index is not None
        if refresh:
            fallback_index.refresh()
        return fallback_index.items()

    def build_list(*, status: str | None = None, source: str | None = None,
                   query: str | None = None, refresh_vault: bool = False) -> p.IdeaList:
        local_rows = call(list_ideas, write=False) or []
        vault_rows = _vault_items(refresh=refresh_vault)
        merged = merge_ideas(local_rows, vault_rows, status=status, source=source, query=query)
        return p.IdeaList(ideas=[p.Idea.model_validate(x) for x in merged])

    def publish_ideas() -> None:
        hub.publish("ideas.changed", build_list(refresh_vault=False))

    if vault_poller is not None:
        vault_poller.on_ideas_changed = publish_ideas

    async def idea_list(params: p.IdeaListParams | None = None) -> p.IdeaList:
        return await asyncio.to_thread(
            build_list,
            status=params.status if params else None,
            source=params.source if params else None,
            query=params.query if params else None,
            refresh_vault=True,
        )

    def idea_add(params: p.IdeaAddParams) -> p.Idea:
        created = as_local_idea(call(lambda c: add_idea(c, params.title, params.note, status=params.status), write=True))
        publish_ideas()
        return created

    def idea_update(params: p.IdeaUpdateParams) -> p.Idea:
        updated = as_local_idea(call(lambda c: update_idea(c, params.id, title=params.title, note=params.note, status=params.status), write=True))
        publish_ideas()
        return updated

    def idea_delete(params: p.IdeaDeleteParams) -> None:
        call(lambda c: delete_idea(c, params.id), write=True)
        publish_ideas()

    def known_origins(c: sqlite3.Connection) -> set[str]:
        return {r[0] for r in c.execute("SELECT origin FROM ideas WHERE origin IS NOT NULL")}

    async def idea_candidates(_params: object = None) -> p.IdeaCandidateList:
        known = call(known_origins, write=False) or set()
        found = await asyncio.to_thread(vault_candidates, cfg.vault_root, known, cfg.idea_sources)
        return p.IdeaCandidateList(candidates=[p.IdeaCandidate.model_validate(c) for c in found])

    def idea_import(params: p.IdeaImportParams) -> p.IdeaList:
        def run(c: sqlite3.Connection) -> None:
            for it in params.items:
                add_idea(c, it.title, it.note, source="ice_aktarim", origin=it.origin)

        call(run, write=True)
        full = build_list(refresh_vault=False)
        hub.publish("ideas.changed", full)
        return full

    hub.register("idea.list", idea_list)
    hub.register("idea.add", idea_add)
    hub.register("idea.update", idea_update)
    hub.register("idea.delete", idea_delete)
    hub.register("idea.candidates", idea_candidates)
    hub.register("idea.import", idea_import)
