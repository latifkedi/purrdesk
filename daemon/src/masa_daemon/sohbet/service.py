"""Sohbet arşivi okuma/silme/dışa aktarma servisi ve arka plan içe alma döngüsü."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import protocol as p
from ..paths import under
from ..project_dirs import project_matcher
from ..vault.fs_safety import fold_part, is_hardlink, is_reparse_or_link, long_path
from ..ws_control import ControlError
from ..history.ingest import fold, in_visible_terminal, strip_marks
from ..history.service import HistoryStore, fts_query, snippet, terms_of
from .ingest import ArchiveIndexer, delete_session_rows, remove_raw_file, safe_component, tombstone
from .redact import mask_secrets

LOG = logging.getLogger("masa.sohbet")
SCAN_INTERVAL_S = 120.0
FIRST_DELAY_S = 3.0
MAX_GET_BYTES = 4 * 1024 * 1024  # tek sohbet.get yanıtı üst sınırı (WS 16 MB sınırının güvenli altı)
_RESERVED_WIN = frozenset({"con", "prn", "aux", "nul", "clock$"} | {f"com{i}" for i in range(1, 10)}
                          | {f"lpt{i}" for i in range(1, 10)})
_PROVIDERS: tuple[tuple[str, bool, str | None], ...] = (
    ("claude", True, None),
    ("codex", True, None),
    ("opencode", True, None),
    ("masa", True, "Masa içi sessions/turns tablosundan kopyalanmadan alınır"),
    ("agy", False, "Antigravity konuşmaları protobuf blob (.db); history.jsonl yalnız istem geçmişi — desteklenmiyor"),
)

_S_COLS = ("id, provider, account_id, project, title, started_at, ended_at, message_count, tool_count,"
           " tokens_input, tokens_output, cost_estimate, source_kind, hidden, deleted")
_M_COLS = "idx, role, ts, kind, text, tool_name, tool_input_json, tool_output_text, tokens"


def _nonneg(v: Any) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0


def _summary(row: tuple) -> p.SohbetSessionSummary:
    return p.SohbetSessionSummary(
        id=row[0], provider=row[1], account_id=row[2], project=row[3], title=row[4],
        started_at=row[5] if row[5] and row[5] > 0 else None,
        ended_at=row[6] if row[6] and row[6] > 0 else None,
        message_count=_nonneg(row[7]), tool_count=_nonneg(row[8]),
        tokens_input=_nonneg(row[9]), tokens_output=_nonneg(row[10]),
        cost_estimate=float(row[11]) if isinstance(row[11], (int, float)) and row[11] >= 0 else None,
        source_kind=row[12] or "file", hidden=bool(row[13]), deleted=bool(row[14]),
    )


def _message(row: tuple) -> p.SohbetMessage:
    return p.SohbetMessage(
        idx=int(row[0]), role=row[1], ts=row[2] if row[2] and row[2] > 0 else None, kind=row[3],
        text=row[4] or "", tool_name=row[5], tool_input_json=row[6], tool_output_text=row[7],
        tokens=_nonneg(row[8]) if row[8] is not None else None,
    )


class ArchiveStore:
    def __init__(self, db_path: Path | str, archive_dir: Path | str, export_dir: Path | str,
                 vault_root: Path | str | None = None, *, filter_snapshot: Callable[[], Any] | None = None,
                 hidden_folders: Callable[[], Any] | None = None,
                 hidden_projects: Callable[[], Any] | None = None,
                 visible_folders: Callable[[], dict[str, Path]] | None = None,
                 restricted: Callable[[], bool] | bool = False,
                 vault_name: str = "") -> None:
        self.db_path = Path(db_path)
        self.archive_dir = Path(archive_dir)
        self.export_dir = Path(export_dir)
        self.vault_root = Path(vault_root) if vault_root is not None else None
        self.conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA busy_timeout=10000")
        self.lock = threading.Lock()
        # E4/gizli proje kartı süzgeci: HistoryStore'un olgun süzgeç mantığıyla aynı (fail-closed dahil)
        self._filter = HistoryStore(
            db_path, filter_snapshot=filter_snapshot, hidden_folders=hidden_folders,
            hidden_projects=hidden_projects, visible_folders=visible_folders,
            restricted=restricted, vault_name=vault_name)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._filter.close()
        self.conn.close()

    def is_hidden(self, project: str | None, cwd: str | None, source_path: str | None) -> bool:
        """Satır E4/gizli proje kartı ya da özel klasör süzgecine takılıyor mu (fail-closed)."""
        try:
            snap = self._filter._hidden_snapshot()
            return bool(self._filter._is_hidden_row(project, cwd, source_path, snap))
        except Exception:  # noqa: BLE001 - süzgeç bozulursa güvenli taraf: gizli say
            return True

    def is_hidden_precheck(self, source_path: str | None) -> bool:
        """Y1: project/cwd çözülmeden yalnız gizli klasör hedefi/enc eşleşmesine bakar; restricted dalını çalıştırmaz."""
        if not source_path:
            return False
        try:
            snap = self._filter._hidden_snapshot()
            return bool(self._filter._dir_is_hidden(None, source_path, snap))
        except Exception:  # noqa: BLE001
            return True

    def _row_hidden(self, row: tuple, project_idx: int = 3, cwd_idx: int = 16, source_idx: int = 15) -> bool:
        if len(row) <= max(project_idx, cwd_idx, source_idx):
            return False
        return self.is_hidden(row[project_idx], row[cwd_idx], row[source_idx])

    def meta_get(self) -> dict[str, Any]:
        with self.lock:
            try:
                r = self.conn.execute(
                    "SELECT state_json FROM archive_cursors WHERE source_key='__meta__'").fetchone()
            except sqlite3.OperationalError:
                return {}
        try:
            v = json.loads(r[0]) if r and r[0] else {}
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}

    def meta_set(self, meta: dict[str, Any] | None = None, **kw: Any) -> None:
        data = dict(meta or {})
        data.update(kw)
        with self.lock:
            self.conn.execute(
                "INSERT INTO archive_cursors(source_key, provider, path, size, offset, mtime, head, session_id,"
                " skip, state_json, updated_at) VALUES ('__meta__','meta','',0,0,0,NULL,NULL,0,?,?)"
                " ON CONFLICT(source_key) DO UPDATE SET state_json=excluded.state_json, updated_at=excluded.updated_at",
                (json.dumps(data, ensure_ascii=False), int(time.time() * 1000)))

    def _raw_bytes(self, provider: str | None = None) -> int:
        base = self.archive_dir / "sessions" / provider if provider else self.archive_dir / "sessions"
        if not base.is_dir():
            return 0
        total = 0
        try:
            for pth in base.rglob("*"):
                try:
                    if pth.is_file():
                        total += pth.stat().st_size
                except OSError:
                    pass
        except OSError:
            pass
        return total

    def durum(self, *, indexing: bool, paused: bool, settings: dict[str, Any]) -> p.SohbetDurum:
        enabled = settings.get("sohbet_arsiv_acik", True) is not False
        rd = settings.get("sohbet_saklama_gun", 0)
        retention = int(rd) if isinstance(rd, (int, float)) and not isinstance(rd, bool) and rd > 0 else 0
        mg = settings.get("sohbet_max_gb", 0)
        max_gb = float(mg) if isinstance(mg, (int, float)) and not isinstance(mg, bool) and mg > 0 else 0.0
        counts: dict[str, tuple[int, int]] = {}
        with self.lock:
            try:
                drows = self.conn.execute(
                    f"SELECT {_S_COLS}, source_path, json_extract(meta_json, '$.cwd') FROM archive_sessions s"
                    " WHERE hidden=0").fetchall()
            except sqlite3.OperationalError:
                drows = []
        for r in drows:
            if self._row_hidden(r):
                continue
            prov = str(r[1])
            sc, mc = counts.get(prov, (0, 0))
            counts[prov] = (sc + 1, mc + _nonneg(r[7]))
        meta = self.meta_get()
        last_stats = meta.get("last_ingest")
        providers = []
        for prov, supported, note in _PROVIDERS:
            sc, mc = counts.get(prov, (0, 0))
            providers.append(p.SohbetProviderInfo(provider=prov, supported=supported, sessions=sc, messages=mc,
                                                  raw_bytes=self._raw_bytes(prov), note=note))
        for prov, (sc, mc) in counts.items():
            if prov not in {x[0] for x in _PROVIDERS}:
                providers.append(p.SohbetProviderInfo(provider=prov, supported=True, sessions=sc, messages=mc,
                                                      raw_bytes=self._raw_bytes(prov)))
        try:
            db_bytes = self.db_path.stat().st_size
        except OSError:
            db_bytes = 0
        total_sessions = sum(sc for sc, _ in counts.values())
        total_messages = sum(mc for _, mc in counts.values())
        liat = meta.get("last_ingest_at")
        return p.SohbetDurum(
            enabled=enabled, indexing=indexing, paused=paused,
            sessions=total_sessions, messages=total_messages,
            raw_bytes=self._raw_bytes(), db_bytes=db_bytes, export_dir=str(self.export_dir),
            last_ingest_at=liat if isinstance(liat, int) and liat > 0 else None,
            last_ingest=p.SohbetIngestStats.model_validate(last_stats) if isinstance(last_stats, dict) else None,
            retention_days=retention, max_gb=max_gb, providers=providers,
        )

    def _where_filters(self, provider: str | None, project: str | None, since: int | None, until: int | None,
                       alias: str = "s") -> tuple[list[str], list[Any]]:
        where = [f"{alias}.hidden=0"]
        args: list[Any] = []
        if provider:
            where.append(f"{alias}.provider=?")
            args.append(provider)
        if project:
            where.append(f"{alias}.project=?")
            args.append(project)
        if since is not None:
            where.append(f"COALESCE({alias}.ended_at, {alias}.started_at, 0) >= ?")
            args.append(since)
        if until is not None:
            where.append(f"COALESCE({alias}.started_at, {alias}.ended_at, 0) <= ?")
            args.append(until)
        return where, args

    def list_sessions(self, params: p.SohbetListParams, indexing: bool = False) -> p.SohbetList:
        where, args = self._where_filters(params.provider, params.project, params.since, params.until)
        if params.query and params.query.strip():
            terms = terms_of(params.query)
            if not terms:
                return p.SohbetList(sessions=[], more=False, indexing=indexing)
            where.append("s.id IN (SELECT m.session_id FROM archive_messages_fts JOIN archive_messages m"
                         " ON m.id = archive_messages_fts.rowid WHERE archive_messages_fts MATCH ?)")
            args.append(fts_query(terms))
        order = "ASC" if params.order == "oldest" else "DESC"
        sql = (f"SELECT {_S_COLS}, s.source_path, json_extract(s.meta_json, '$.cwd') FROM archive_sessions s WHERE "
               + " AND ".join(where) + f" ORDER BY COALESCE(s.ended_at, s.started_at, 0) {order}, s.id {order}")
        rows: list[tuple] = []
        skipped = 0
        with self.lock:
            try:
                cur = self.conn.execute(sql, args)
                try:
                    for r in cur:
                        if self._row_hidden(r):
                            continue
                        if skipped < params.offset:
                            skipped += 1
                            continue
                        rows.append(r)
                        if len(rows) >= params.limit + 1:
                            break
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("sohbet listesi başarısız (%s)", e)
                rows = []
        more = len(rows) > params.limit
        return p.SohbetList(sessions=[_summary(r) for r in rows[: params.limit]], more=more, indexing=indexing)

    def search(self, params: p.SohbetAraParams, indexing: bool = False) -> p.SohbetAraResult:
        terms = terms_of(params.query)
        if not terms:
            return p.SohbetAraResult(hits=[], more=False, indexing=indexing)
        where, args = self._where_filters(params.provider, params.project, params.since, params.until)
        if params.session_id:
            where.append("s.id=?")
            args.append(params.session_id)
        # Başlığı eşleşip hiçbir mesajı eşleşmeyen oturumlar (elle verilen ad, özet başlığı) önce gelir
        baslik_sql = ("SELECT s.id, 0, COALESCE(s.ended_at, s.started_at), 'user', 'text', s.title, NULL, NULL, NULL,"
                      " s.title, s.project, s.provider, s.account_id, s.source_path, json_extract(s.meta_json, '$.cwd')"
                      " FROM archive_sessions s WHERE s.title IS NOT NULL AND " + " AND ".join(where)
                      + " AND s.id NOT IN (SELECT m.session_id FROM archive_messages_fts JOIN archive_messages m"
                      " ON m.id = archive_messages_fts.rowid WHERE archive_messages_fts MATCH ?)"
                      " ORDER BY COALESCE(s.ended_at, s.started_at, 0) DESC, s.id DESC")
        sql = ("SELECT s.id, m.idx, m.ts, m.role, m.kind, m.text, m.tool_name, m.tool_output_text, m.tool_input_json,"
               " s.title, s.project, s.provider, s.account_id, s.source_path, json_extract(s.meta_json, '$.cwd')"
               " FROM archive_messages_fts"
               " JOIN archive_messages m ON m.id = archive_messages_fts.rowid"
               " JOIN archive_sessions s ON s.id = m.session_id WHERE archive_messages_fts MATCH ? AND "
               + " AND ".join(where) + " ORDER BY bm25(archive_messages_fts), m.ts DESC")
        rows: list[tuple] = []
        skipped = 0
        with self.lock:
            try:
                basliklar = [] if params.session_id else [
                    r for r in self.conn.execute(baslik_sql, [*args, fts_query(terms)])
                    if all(x in strip_marks(fold(r[9])) for x in terms)]
                cur = self.conn.execute(sql, [fts_query(terms), *args])
                try:
                    for r in itertools.chain(basliklar, cur):
                        if self._row_hidden(r, 10, 14, 13):
                            continue
                        if skipped < params.offset:
                            skipped += 1
                            continue
                        rows.append(r)
                        if len(rows) >= params.limit + 1:
                            break
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("sohbet araması başarısız (%s)", e)
                rows = []
        hits: list[p.SohbetHit] = []
        for sid, idx, ts, role, kind, text, tname, tout, tinp, title, project, prov, acc, _sp, _cwd in rows[: params.limit]:
            body = text or tout or (f"{tname} {tinp or ''}".strip()) or ""
            hits.append(p.SohbetHit(
                session_id=sid, idx=_nonneg(idx), ts=ts if ts and ts > 0 else None, role=role, kind=kind,
                title=title, project=project, provider=prov, account_id=acc, snippet=snippet(body, terms)))
        return p.SohbetAraResult(hits=hits, more=len(rows) > params.limit, indexing=indexing)

    def _session_row(self, sid: str) -> tuple[tuple, int] | None:
        with self.lock:
            try:
                row = self.conn.execute(
                    f"SELECT {_S_COLS}, s.source_path, json_extract(s.meta_json, '$.cwd') FROM archive_sessions s"
                    " WHERE s.id=? AND s.hidden=0", (sid,)).fetchone()
                if row is None:
                    return None
                total = self.conn.execute("SELECT COUNT(*) FROM archive_messages WHERE session_id=?", (sid,)).fetchone()[0]
            except sqlite3.OperationalError:
                return None
        if self._row_hidden(row):
            return None
        return row, _nonneg(total)

    @staticmethod
    def _msg_bytes(msg: p.SohbetMessage) -> int:
        return len(json.dumps(msg.model_dump(), ensure_ascii=False).encode("utf-8")) + 2

    @classmethod
    def _fit_message(cls, msg: p.SohbetMessage, budget: int) -> p.SohbetMessage:
        """Y7: tek mesaj bütçeyi aşıyorsa metin alanlarını bütçeye sığana dek kısalt + [kısaltıldı] notu."""
        if cls._msg_bytes(msg) <= budget:
            return msg
        d = msg.model_dump()
        suffix = " … [kısaltıldı]"
        fields = ("text", "tool_input_json", "tool_output_text")
        # önce çok büyük tool_name'i de sınırla
        if isinstance(d.get("tool_name"), str) and len(d["tool_name"]) > 200:
            d["tool_name"] = d["tool_name"][:200] + suffix
        for _ in range(200):
            size = len(json.dumps(d, ensure_ascii=False).encode("utf-8")) + 2
            if size <= budget:
                break
            longest = max(fields, key=lambda k: len(d.get(k) or ""))
            cur = d.get(longest) or ""
            if not cur:
                break
            over = max(1, size - budget)
            cut = max(over + len(suffix) + 8, max(1, len(cur) // 4))
            keep = max(0, len(cur) - cut)
            d[longest] = (cur[:keep] + suffix) if keep > 0 else ""
        # son çare: hâlâ sığmıyorsa alanları boşalt (çok büyük UTF-8 genişlemesi)
        if len(json.dumps(d, ensure_ascii=False).encode("utf-8")) + 2 > budget:
            for k in fields:
                d[k] = "" if d.get(k) is None else suffix.lstrip()
        return p.SohbetMessage.model_validate(d)

    def get(self, sid: str, offset: int = 0, limit: int = 200) -> p.SohbetSessionDetail | None:
        got = self._session_row(sid)
        if got is None:
            return None
        row, total = got
        msgs: list[p.SohbetMessage] = []
        used = 0
        truncated = False
        with self.lock:
            try:
                cur = self.conn.execute(
                    f"SELECT {_M_COLS} FROM archive_messages WHERE session_id=? ORDER BY idx LIMIT ? OFFSET ?",
                    (sid, limit, offset))
                try:
                    for r in cur:
                        msg = _message(r)
                        size = self._msg_bytes(msg)
                        if not msgs:
                            if size > MAX_GET_BYTES:
                                msg = self._fit_message(msg, MAX_GET_BYTES)
                                truncated = True
                                msgs.append(msg)
                                used = self._msg_bytes(msg)
                                break  # bütçe doldu; kalanı sonraki sayfada
                            msgs.append(msg)
                            used += size
                            continue
                        if used + size > MAX_GET_BYTES:
                            break
                        msgs.append(msg)
                        used += size
                finally:
                    cur.close()
            except sqlite3.OperationalError:
                return None
        return p.SohbetSessionDetail(session=_summary(row), messages=msgs, total=total,
                                     more=offset + len(msgs) < total, truncated=truncated)

    def delete(self, sid: str) -> bool:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                found = self.conn.execute("SELECT 1 FROM archive_sessions WHERE id=?", (sid,)).fetchone()
                raw, _src = delete_session_rows(self.conn, sid)
                # varlık yoksa da tombstone: kaynak sonradan değişse bile geri gelmesin
                tombstone(self.conn, sid)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        remove_raw_file(raw, self.archive_dir)
        return bool(found) or raw is not None

    # --- gizlilik kancaları ---

    def hide_session(self, sid: str) -> None:
        """Gizli terminale bağlanan oturum: arşiv DB + ham dosya anında silinir, tombstone yazılır."""
        sid = sid.strip().lower()
        if not sid:
            return
        ids = [sid] if ":" in sid else [f"{prov}:{sid}" for prov in ("claude", "codex", "opencode", "masa")]
        raws: list[str | None] = []
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                ph = ",".join("?" for _ in ids)
                rows = self.conn.execute(
                    f"SELECT id FROM archive_sessions WHERE id IN ({ph})", ids).fetchall()
                found_ids = {r[0] for r in rows}
                for aid in found_ids | set(ids):
                    raw, _src = delete_session_rows(self.conn, aid)
                    raws.append(raw)
                    tombstone(self.conn, aid)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        for raw in raws:
            remove_raw_file(raw, self.archive_dir)

    def hide_window(self, cwd: str, since_ms: int) -> int:
        """Gizli terminal penceresi: bu klasörde since_ms sonrası başlayan arşiv oturumlarını siler + tombstone."""
        try:
            want = os.path.normcase(os.path.normpath(cwd))
        except (TypeError, ValueError):
            return 0
        raws: list[str | None] = []
        count = 0
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self.conn.execute(
                    "SELECT id, json_extract(meta_json, '$.cwd') FROM archive_sessions"
                    " WHERE hidden=0 AND started_at IS NOT NULL AND started_at >= ?", (since_ms - 2000,)).fetchall()
                for aid, rcwd in rows:
                    if not isinstance(rcwd, str) or not rcwd:
                        continue
                    try:
                        if os.path.normcase(os.path.normpath(rcwd)) != want:
                            continue
                    except ValueError:
                        continue
                    if in_visible_terminal(self.conn, str(aid).split(":", 1)[-1]):
                        continue  # görünür terminalin konuşması kalır
                    raw, _src = delete_session_rows(self.conn, str(aid))
                    raws.append(raw)
                    tombstone(self.conn, str(aid))
                    count += 1
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
        for raw in raws:
            remove_raw_file(raw, self.archive_dir)
        return count

    # --- dışa aktarma ---

    def _forbidden_path_text(self, text: str) -> bool:
        """Ham ve long_path çözümlü yolda ozel/.depolar (fold_part: Özel, o\u200bzel) ve Windows aygıt adları."""
        cands: list[str] = [text]
        try:
            lp = str(long_path(Path(text)))
            if lp != text:
                cands.append(lp)
        except (OSError, ValueError):
            pass
        for cand in cands:
            normalized = cand.replace("\\", "/").replace("/", "/")
            for comp in [x for x in re.split(r"/+", normalized) if x]:
                f = fold_part(comp)
                if f in ("ozel", ".depolar") or f.rstrip(" .") in ("ozel", ".depolar"):
                    return True
                base = f.split(".", 1)[0].strip()
                if base in _RESERVED_WIN:
                    return True
        return False

    @staticmethod
    def _is_unc_or_extended(text: str) -> bool:
        r"""Karışık eğik çizgili UNC/uzatılmış yollar dahil: \\127..., \\/127..., //127..., \\?\C:..."""
        t = text.replace("/", "\\")
        return bool(re.match(r"^[\\/]{2}", text)) or t.startswith("\\\\")

    def _safe_export_dir(self, raw_out: str | None) -> Path:
        text = (raw_out or "").strip() or str(self.export_dir)
        if "\0" in text or not text:
            raise ControlError("forbidden_path", "geçersiz dışa aktarma klasörü")
        if self._is_unc_or_extended(text):
            raise ControlError("forbidden_path", "UNC/uzatılmış ağ yolu reddedildi")
        p_ = Path(text)
        if not p_.is_absolute():
            raise ControlError("forbidden_path", "dışa aktarma klasörü tam yol olmalı")
        # sürücü harfi dışındaki iki nokta (ADS), aygıt adları, ozel/.depolar varyantları (resolve ÖNCESİ)
        raw_parts = [x for x in re.split(r"[\\/]+", text) if x]
        for i, comp in enumerate(raw_parts):
            if i == 0 and re.fullmatch(r"[A-Za-z]:", comp):
                continue
            if ":" in comp:
                raise ControlError("forbidden_path", "geçersiz yol bileşeni (iki nokta/ADS)")
        if self._forbidden_path_text(text):
            raise ControlError("forbidden_path", "özel/aygıt yoluna dışa aktarılamaz")
        # resolve etmeden ÖNCE her mevcut ata bileşende symlink/junction/reparse reddi (dead check değil)
        seen: list[Path] = []
        for base in (p_, *( [Path(str(long_path(p_)))] if str(long_path(p_)) != str(p_) else [] )):
            cur = base
            while True:
                if os.path.lexists(cur):
                    if is_reparse_or_link(cur):
                        raise ControlError("forbidden_path", "bağlantı/symlink klasöre dışa aktarılamaz")
                    if cur not in seen:
                        seen.append(cur)
                parent = cur.parent
                if parent == cur:
                    break
                cur = parent
        try:
            root = p_.resolve()
        except OSError:
            raise ControlError("forbidden_path", "dışa aktarma klasörü çözülemedi") from None
        if self._is_unc_or_extended(str(root)):
            raise ControlError("forbidden_path", "UNC/uzatılmış ağ yolu reddedildi")
        if self._forbidden_path_text(str(root)):
            raise ControlError("forbidden_path", "özel/aygıt yoluna dışa aktarılamaz")
        if self.vault_root is not None and under(root, self.vault_root.resolve()):
            raise ControlError("forbidden_path", "vault içine dışa aktarılamaz")
        if under(root, self.archive_dir.resolve()):
            raise ControlError("forbidden_path", "arşiv klasörü içine dışa aktarılamaz")
        cur = root
        while True:
            if os.path.lexists(cur) and is_reparse_or_link(cur):
                raise ControlError("forbidden_path", "bağlantı/symlink klasöre dışa aktarılamaz")
            if cur.parent == cur:
                break
            cur = cur.parent
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise ControlError("bad_request", "dışa aktarma klasörü oluşturulamadı") from None
        if is_reparse_or_link(root):
            raise ControlError("forbidden_path", "bağlantı/symlink klasöre dışa aktarılamaz")
        if self.vault_root is not None and under(root, self.vault_root.resolve()):
            raise ControlError("forbidden_path", "vault içine dışa aktarılamaz")
        if under(root, self.archive_dir.resolve()):
            raise ControlError("forbidden_path", "arşiv klasörü içine dışa aktarılamaz")
        return root

    def _iter_message_rows(self, sid: str, page: int = 300):
        offset = 0
        while True:
            with self.lock:
                try:
                    rows = self.conn.execute(
                        f"SELECT {_M_COLS} FROM archive_messages WHERE session_id=? ORDER BY idx LIMIT ? OFFSET ?",
                        (sid, page, offset)).fetchall()
                except sqlite3.OperationalError:
                    # Sessizce durulursa yarım dosya "aktarıldı" diye bildirilirdi.
                    raise ControlError("internal", "dışa aktarma yazılamadı") from None
            if not rows:
                return
            for r in rows:
                yield _message(r)
            if len(rows) < page:
                return
            offset += len(rows)

    def export(self, params: p.SohbetExportParams) -> p.SohbetExportResult:
        got = self._session_row(params.id)
        if got is None:
            raise ControlError("not_found", "oturum yok")
        out_dir = self._safe_export_dir(params.out_dir)
        s = _summary(got[0])
        now = datetime.now().astimezone()
        base = f"sohbet-{safe_component(s.provider, 20)}-{safe_component(s.id.split(':', 1)[-1], 40)}-{now:%Y%m%d-%H%M%S}"
        ext = ".json" if params.format == "json" else ".md"
        target = out_dir / (base + ext)
        n = 2
        while os.path.lexists(target):
            target = out_dir / f"{base}-{n}{ext}"
            n += 1
        fd, tmp_name = tempfile.mkstemp(prefix=".~sohbet-", suffix=".tmp", dir=str(out_dir))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                if params.format == "json":
                    sd = s.model_dump()
                    if isinstance(sd.get("title"), str):
                        sd["title"] = mask_secrets(sd["title"])
                    fh.write('{\n  "exported_at": ')
                    fh.write(json.dumps(now.isoformat(timespec="seconds"), ensure_ascii=False))
                    fh.write(',\n  "session": ')
                    fh.write(mask_secrets(json.dumps(sd, ensure_ascii=False)))
                    fh.write(',\n  "messages": [')
                    first = True
                    for m in self._iter_message_rows(s.id):
                        md = m.model_dump()
                        for key in ("text", "tool_input_json", "tool_output_text", "tool_name"):
                            if isinstance(md.get(key), str):
                                md[key] = mask_secrets(md[key])
                        fh.write(("\n    " if first else ",\n    ") + json.dumps(md, ensure_ascii=False))
                        first = False
                    fh.write("]\n}\n" if first else "\n  ]\n}\n")
                else:
                    fh.write(f"# {mask_secrets(s.title or 'Adsız oturum')}\n\n")
                    fh.write(f"- Sağlayıcı: {s.provider}\n- Proje: {s.project or '—'}\n- Hesap: {s.account_id or '—'}\n")
                    if s.started_at:
                        fh.write(f"- Başlangıç: {datetime.fromtimestamp(s.started_at / 1000, timezone.utc).isoformat()}\n")
                    fh.write(f"- Mesaj: {s.message_count} · Araç çağrısı: {s.tool_count}\n")
                    fh.write(f"- Token girdi/çıktı: {s.tokens_input}/{s.tokens_output}\n")
                    fh.write(f"- Tahmini maliyet: ${(s.cost_estimate or 0):.4f}\n\n")
                    for m in self._iter_message_rows(s.id):
                        when = (datetime.fromtimestamp(m.ts / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                                if m.ts else "")
                        fh.write(f"## {m.idx} · {m.role} · {m.kind}" + (f" · {when}" if when else "") + "\n")
                        if m.kind == "tool_call":
                            fh.write(f"**{mask_secrets(m.tool_name or 'araç')}**\n```json\n")
                            fh.write(mask_secrets(m.tool_input_json or "{}") + "\n```\n")
                        elif m.kind == "tool_result":
                            fh.write("```text\n" + mask_secrets(m.tool_output_text or "") + "\n```\n")
                        else:
                            fh.write(mask_secrets(m.text) + "\n")
                        fh.write("\n")
            size = tmp.stat().st_size
            os.replace(tmp, target)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise ControlError("internal", "dışa aktarma yazılamadı") from None
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
        return p.SohbetExportResult(path=str(target), size=size, format=params.format)


class SohbetService:
    def __init__(self, db_path: Path, cfg: Any, folders: Callable[[], dict[str, Path]],
                 get_settings: Callable[[], dict[str, Any]], *, home: Path | None = None,
                 interval: float = SCAN_INTERVAL_S, first_delay: float = FIRST_DELAY_S,
                 vault_name: str = "", filter_snapshot: Callable[[], Any] | None = None,
                 hidden_folders: Callable[[], Any] | None = None,
                 hidden_projects: Callable[[], Any] | None = None,
                 restricted: Callable[[], bool] | bool = False) -> None:
        self.db_path = db_path
        self.cfg = cfg
        self.folders = folders
        self.get_settings = get_settings
        self.home = home
        self.vault_name = vault_name
        self.archive_dir = db_path.parent / "archive"
        self.export_dir = (getattr(cfg, "data_dir", db_path.parent) or db_path.parent) / "sohbet-disa"
        vault_root = getattr(cfg, "vault_root", None)
        self.store = ArchiveStore(db_path, self.archive_dir, self.export_dir, vault_root=vault_root,
                                  filter_snapshot=filter_snapshot, hidden_folders=hidden_folders,
                                  hidden_projects=hidden_projects, visible_folders=folders,
                                  restricted=restricted, vault_name=vault_name)
        self.interval = interval
        self.first_delay = first_delay
        self.indexing = False
        self.paused = False
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._run_lock = threading.Lock()
        self._task: asyncio.Task | None = None
        self._worker: threading.Thread | None = None
        self.project_of = project_matcher(self.folders)

    def _settings(self) -> dict[str, Any]:
        try:
            return dict(self.get_settings() or {})
        except Exception:  # noqa: BLE001
            return {}

    def _enabled(self) -> bool:
        return self._settings().get("sohbet_arsiv_acik", True) is not False

    def _limits(self) -> tuple[int, int]:
        st = self._settings()
        rd = st.get("sohbet_saklama_gun", 0)
        retention = int(rd) if isinstance(rd, (int, float)) and not isinstance(rd, bool) and rd > 0 else 0
        mg = st.get("sohbet_max_gb", 0)
        max_gb = float(mg) if isinstance(mg, (int, float)) and not isinstance(mg, bool) and mg > 0 else 0.0
        return retention, int(max_gb * 1024 ** 3) if max_gb else 0

    def _indexer(self) -> ArchiveIndexer:
        return ArchiveIndexer(self.db_path, self.archive_dir, self.project_of, self.vault_name,
                              vault_root=getattr(self.cfg, "vault_root", None), is_hidden=self.store.is_hidden,
                              is_hidden_precheck=self.store.is_hidden_precheck)

    def scan_session(self, sid: str) -> p.SohbetIngestResult:
        """Açık sohbet görünümünün oturumu: yalnız onun dosyası okunur. Tam tarama sürüyorsa beklenmez."""
        if not self._run_lock.acquire(blocking=False):
            return p.SohbetIngestResult(started=False, already_running=True)
        try:
            idx = self._indexer()
            try:
                read = idx.run_session(sid, should_stop=self._stop.is_set, retention_days=self._limits()[0])
            finally:
                idx.close()
            return p.SohbetIngestResult(started=False, already_running=False, read=read)
        except Exception as e:  # noqa: BLE001 - arayüz tam taramaya düşer
            LOG.warning("sohbet: oturum okunamadı (%s)", type(e).__name__)
            return p.SohbetIngestResult(started=False, already_running=False)
        finally:
            self._run_lock.release()

    def _scan_locked(self, full: bool = False) -> None:
        if not self._enabled():
            return
        retention, max_bytes = self._limits()
        idx = self._indexer()
        try:
            st = idx.run(self.cfg, self.home, full=full, should_stop=self._stop.is_set, pause=0.001,
                         pause_event=self._pause, retention_days=retention, max_bytes=max_bytes)
        finally:
            idx.close()
        self.store.meta_set(last_ingest_at=int(time.time() * 1000), last_ingest=st.as_dict())

    def scan_now(self, full: bool = False) -> bool:
        """Dilimli senkron tarama; başka tarama sürüyorsa False."""
        if not self._run_lock.acquire(blocking=False):
            return False
        self.indexing = True
        try:
            try:
                self._scan_locked(full)
            except Exception as e:  # noqa: BLE001 - sessizce yutma
                LOG.warning("sohbet: tarama başarısız (%s)", type(e).__name__)
            return True
        finally:
            self.indexing = False
            self._run_lock.release()

    def start_background(self, full: bool = False) -> p.SohbetIngestResult:
        if not self._run_lock.acquire(blocking=False):
            return p.SohbetIngestResult(started=False, already_running=True)
        self.indexing = True

        def work() -> None:
            try:
                try:
                    self._scan_locked(full)
                except Exception as e:  # noqa: BLE001 - sessizce yutma
                    LOG.warning("sohbet: tarama başarısız (%s)", type(e).__name__)
            finally:
                self.indexing = False
                self._run_lock.release()

        self._worker = threading.Thread(target=work, name="sohbet-ingest", daemon=True)
        try:
            self._worker.start()
        except BaseException:
            self.indexing = False
            self._worker = None
            self._run_lock.release()
            raise
        return p.SohbetIngestResult(started=True, already_running=False)

    def pause(self) -> None:
        self.paused = True
        self._pause.set()

    def resume(self) -> None:
        self.paused = False
        self._pause.clear()

    def stop_sync(self) -> None:
        self._stop.set()
        self._pause.clear()
        w = self._worker
        if w is not None and w.is_alive():
            w.join(timeout=5.0)
        # to_thread(scan_now) gibi başka bir tarama sürüyorsa bitmesini bekle
        acquired = self._run_lock.acquire(timeout=15.0)
        if acquired:
            self._run_lock.release()

    async def _loop(self) -> None:
        await asyncio.sleep(self.first_delay)
        while not self._stop.is_set():
            if not self.paused:
                try:
                    await asyncio.to_thread(self.scan_now, False)
                except Exception as e:  # noqa: BLE001 - sessizce yutma
                    LOG.warning("sohbet: tarama başarısız (%s)", type(e).__name__)
            await asyncio.sleep(self.interval)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        self._pause.clear()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        w = self._worker
        if w is not None and w.is_alive():
            await asyncio.to_thread(w.join, 5.0)
        # çalışan tarama (worker ya da to_thread scan_now) bitmeden bağlantıyı kapatma
        acquired = await asyncio.to_thread(self._run_lock.acquire, True, 15.0)
        if acquired:
            self._run_lock.release()
        self.store.close()

    def durum(self) -> p.SohbetDurum:
        return self.store.durum(indexing=self.indexing, paused=self.paused, settings=self._settings())


def setup_sohbet(app: Any, home: Path | None = None) -> SohbetService | None:
    st = app.state
    cfg = st.config
    if getattr(st.db, "safe_mode", None):
        LOG.warning("sohbet arşivi kapalı: veritabanı güvenli kipte")
        return None
    filter_snapshot = getattr(st.vault, "history_filter_snapshot", None)
    hidden_folders = getattr(st.vault, "hidden_folders", None)
    hidden_projects = getattr(st.vault, "hidden_project_ids", None)
    restricted_fn: Callable[[], bool] | bool = getattr(st.vault, "history_restricted", False)
    if filter_snapshot is None and hidden_folders is None:
        LOG.warning("sohbet: vault gizli kart sağlayıcısı yok; kısıtlı modda (fail-closed) çalışıyor")
        restricted_fn = True
    svc = SohbetService(st.db.path, cfg, st.vault.folders, st.db.settings, home=home,
                        vault_name=cfg.vault_root.name, filter_snapshot=filter_snapshot,
                        hidden_folders=hidden_folders, hidden_projects=hidden_projects,
                        restricted=restricted_fn)
    st.sohbet = svc

    terminals = getattr(st, "terminals", None)
    if terminals is not None:
        prev_session = getattr(terminals, "on_hidden_session", None)
        prev_window = getattr(terminals, "on_hidden_window", None)

        def _log_bg_future(fut: Any) -> None:
            if fut.cancelled():
                return
            exc = fut.exception()
            if exc is not None:
                LOG.warning("sohbet: gizli oturum gizleme başarısız (%s)", type(exc).__name__)

        def hide(sid: str) -> None:
            if callable(prev_session):
                with contextlib.suppress(Exception):
                    prev_session(sid)
            try:
                fut = asyncio.get_running_loop().run_in_executor(None, svc.store.hide_session, sid)
                fut.add_done_callback(_log_bg_future)
            except RuntimeError:
                svc.store.hide_session(sid)

        def hide_window(cwd: str, since_ms: int) -> None:
            if callable(prev_window):
                with contextlib.suppress(Exception):
                    prev_window(cwd, since_ms)
            try:
                fut = asyncio.get_running_loop().run_in_executor(None, svc.store.hide_window, cwd, since_ms)
                fut.add_done_callback(_log_bg_future)
            except RuntimeError:
                svc.store.hide_window(cwd, since_ms)

        terminals.on_hidden_session = hide
        terminals.on_hidden_window = hide_window

    async def durum(_params: p.Empty) -> p.SohbetDurum:
        return await asyncio.to_thread(svc.durum)

    async def lst(params: p.SohbetListParams) -> p.SohbetList:
        return await asyncio.to_thread(svc.store.list_sessions, params, svc.indexing)

    async def ara(params: p.SohbetAraParams) -> p.SohbetAraResult:
        return await asyncio.to_thread(svc.store.search, params, svc.indexing)

    async def get(params: p.SohbetGetParams) -> p.SohbetSessionDetail:
        got = await asyncio.to_thread(svc.store.get, params.id, params.offset, params.limit)
        if got is None:
            raise ControlError("not_found", "oturum yok")
        return got

    async def sil(params: p.SohbetSilParams) -> p.SohbetSilResult:
        deleted = await asyncio.to_thread(svc.store.delete, params.id)
        return p.SohbetSilResult(id=params.id, deleted=deleted)

    async def export(params: p.SohbetExportParams) -> p.SohbetExportResult:
        return await asyncio.to_thread(svc.store.export, params)

    async def ingest(params: p.SohbetIngestParams) -> p.SohbetIngestResult:
        if not svc._enabled():
            raise ControlError("bad_request", "sohbet arşivi kapalı")
        if params.id is not None:
            return await asyncio.to_thread(svc.scan_session, params.id)
        return svc.start_background(params.full)

    st.hub.register("sohbet.durum", durum)
    st.hub.register("sohbet.list", lst)
    st.hub.register("sohbet.ara", ara)
    st.hub.register("sohbet.get", get)
    st.hub.register("sohbet.sil", sil)
    st.hub.register("sohbet.export", export)
    st.hub.register("sohbet.ingest", ingest)
    app.router.add_event_handler("startup", svc.start)
    app.router.add_event_handler("shutdown", svc.stop)
    return svc
