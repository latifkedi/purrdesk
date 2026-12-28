"""Sohbet arşivi artımlı içe alma: ham kopya + SQLite normalizasyonu.

- Dosya kaynakları (Claude Code, Codex): (boyut, mtime, offset, head) imleci; yarım son satır atlanır,
  bozuk/geçersiz JSONL satırı sayılır ve işi durdurmaz; dosya büyürse kaldığı yerden devam eder.
- OpenCode: SQLite oturum deposu salt-okunur okunur, oturum başına `time_updated` değişince yeniden yazılır.
- Masa içi `sessions`/`turns`: dosyaya bağlı olmayan (ya da dosyası olmayan) oturumlar kopyalanmadan arşive eklenir.
- `ozel/` / `.depolar/` ve gizli oturumlar arşive alınmaz; kullanıcının `sohbet.sil` ile sildiği oturumlar
  tombstone ile bir daha geri gelmez.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..history.ingest import (MAX_LINE, _claude_encode, clean, clean_title, fold, head_matches, head_of,
                              in_visible_terminal, is_private, is_private_cwd)
from ..paths import under
from ..vault.fs_safety import fold_part, is_hardlink, is_reparse_or_link, long_path
from .adapters import (ArcMsg, ClaudeParser, CodexParser, ParsedSession, PROVIDERS, _clamp, codex_uses_event_messages,
                       ms_of, opencode_db_paths, opencode_raw, parse_opencode_session, read_opencode_headers,
                       read_opencode_session_data)
from .redact import mask_secrets

LOG = logging.getLogger("masa.sohbet")
MAX_NORM = 30_000
MAX_SAFE_NAME = 64
QUARANTINE_SLACK_S = 2.0
# Dosya çözümleme kuralı değişince artar: imlecinde eski sürüm yazan dosyalar (kaynağı duruyorsa) bir kez baştan okunur.
# 2: mesajsız ek satırda silinen oturumlar geri gelir, Claude token sayımı tekilleşir, Codex ortam blokları mesaj sayılmaz.
PARSER_SURUM = 2
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED_WIN = frozenset({"CON", "PRN", "AUX", "NUL", "CLOCK$"} | {f"COM{i}" for i in range(1, 10)}
                          | {f"LPT{i}" for i in range(1, 10)})


def safe_component(text: str, maxlen: int = 64) -> str:
    """Dosya adı bileşeni: güvenli karakterler + kısa sha1 eki (a/b != a:b), ≤64, Windows aygıt adları kaçırılır."""
    raw = str(text)
    limit = max(12, min(int(maxlen), MAX_SAFE_NAME))
    base = _SAFE.sub("_", raw).strip(" ._-") or "x"
    suffix = "_" + _sha1(raw)
    body = base[: max(1, limit - len(suffix))].rstrip(" ._-") or "x"
    out = body + suffix
    first = out.split(".", 1)[0].upper().rstrip(" .")
    if first in _RESERVED_WIN or out.upper().rstrip(" .") in _RESERVED_WIN:
        out = "_" + out[: limit - 1]
    if out in (".", ".."):
        out = "x" + suffix
    return out[:limit]


def _sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:10]


def _sha256_prefix(path: Path, length: int) -> str:
    h = hashlib.sha256()
    remaining = max(0, length)
    with open(path, "rb") as f:
        while remaining > 0:
            chunk = f.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def _path_has_private_component(text: str) -> bool:
    for part in re.split(r"[\\/]+", text):
        f = fold_part(part)
        if f in ("ozel", ".depolar") or f.rstrip(" .") in ("ozel", ".depolar"):
            return True
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class IngestStats:
    files: int = 0
    sessions: int = 0
    messages: int = 0
    bad: int = 0
    unknown: int = 0
    skipped_private: int = 0
    removed: int = 0
    opencode: int = 0
    masa: int = 0
    duration_ms: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


def archive_id(provider: str, raw_sid: str) -> str:
    return f"{provider}:{raw_sid.strip().lower()}"


def _msg_norm(m: ArcMsg) -> str:
    joined = " ".join(x for x in (m.text, m.tool_name or "", m.tool_output_text or "") if x)
    return fold(joined)[:MAX_NORM]


def estimate_cost(provider: str, tok_in: float, tok_out: int) -> float | None:
    """Kaba maliyet tahmini (USD): Claude ~$3/$15, Codex ~$2.5/$10 milyon token. Kesin fatura değildir.

    `tok_in` önbellek ağırlıklı giriştir: ajan oturumunda girişin çoğu önbellekten okunur ve onda birine
    fiyatlanır; hepsini tam fiyattan saymak tahmini birkaç kat şişiriyordu."""
    if tok_in <= 0 and tok_out <= 0:
        return None
    if provider == "claude":
        return round(tok_in * 3.0 / 1_000_000 + tok_out * 15.0 / 1_000_000, 6)
    if provider == "codex":
        return round(tok_in * 2.5 / 1_000_000 + tok_out * 10.0 / 1_000_000, 6)
    return None


def delete_session_rows(conn: sqlite3.Connection, sid: str) -> tuple[str | None, str | None]:
    """Oturumu DB'den (mesaj+FTS+oturum) siler; (raw_path, source_path) döner. Çağıran işlemi yönetir."""
    row = conn.execute("SELECT raw_path, source_path FROM archive_sessions WHERE id=?", (sid,)).fetchone()
    conn.execute("DELETE FROM archive_messages WHERE session_id=?", (sid,))
    conn.execute("DELETE FROM archive_sessions WHERE id=?", (sid,))
    return (row[0], row[1]) if row else (None, None)


def remove_raw_file(raw_path: str | None, archive_dir: Path | None = None) -> bool:
    if not raw_path:
        return False
    try:
        p = Path(raw_path)
        if archive_dir is not None:
            try:
                p.resolve().relative_to(archive_dir.resolve())
            except (ValueError, OSError):
                return False
        if p.is_file():
            p.unlink()
            # boş kalan kaynak klasörünü temizle (yalnız arşiv kökü altında)
            parent = p.parent
            if archive_dir is not None:
                root = archive_dir.resolve()
                while parent.resolve() != root and parent.is_dir():
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
            return True
    except OSError:
        pass
    return False


def tombstone(conn: sqlite3.Connection, sid: str) -> None:
    conn.execute(
        "INSERT INTO archive_cursors(source_key, provider, path, size, offset, mtime, head, session_id, skip, state_json, updated_at)"
        " VALUES (?, ?, '', 0, 0, 0, NULL, ?, 1, '{}', ?) ON CONFLICT(source_key) DO UPDATE SET skip=1, updated_at=excluded.updated_at",
        (f"tombstone:{sid}", sid.split(":", 1)[0], sid, int(time.time() * 1000)))


def is_tombstoned(conn: sqlite3.Connection, sid: str) -> bool:
    r = conn.execute("SELECT skip FROM archive_cursors WHERE source_key=?", (f"tombstone:{sid}",)).fetchone()
    return bool(r and r[0])


class ArchiveIndexer:
    def __init__(self, db_path: Path | str, archive_dir: Path | str,
                 project_of: Callable[[str], str | None] = lambda _c: None, vault_name: str = "",
                 vault_root: Path | str | None = None,
                 is_hidden: Callable[[str | None, str | None, str | None], bool] | None = None,
                 is_hidden_precheck: Callable[[str | None], bool] | None = None) -> None:
        self.db_path = Path(db_path)
        self.archive_dir = Path(archive_dir)
        self.raw_root = self.archive_dir / "sessions"
        self.project_of = project_of
        self.vault_name = vault_name
        self.vault_root = Path(vault_root) if vault_root is not None else None
        self.is_hidden = is_hidden or (lambda _p, _c, _s: False)
        self.is_hidden_precheck = is_hidden_precheck or (lambda _s: False)
        self.conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False, timeout=15)
        self.conn.execute("PRAGMA busy_timeout=15000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.stats = IngestStats()
        self._should_stop: Callable[[], bool] = lambda: False
        self._pause_event: Any = None

    def close(self) -> None:
        self.conn.close()

    # --- güvenlik / gizlilik yardımcıları ---

    def _source_path_safe(self, path: Path) -> bool:
        """Kaynak dosya ve üst dizinlerde symlink/junction/reparse/hardlink yok; özel yol değil (realpath dahil)."""
        try:
            if is_reparse_or_link(path) or is_hardlink(path):
                return False
        except OSError:
            return False
        try:
            cur = path.parent
            while cur != cur.parent:
                if os.path.lexists(cur) and is_reparse_or_link(cur):
                    return False
                cur = cur.parent
        except OSError:
            return False
        try:
            real = os.path.realpath(path)
        except (OSError, ValueError):
            return False
        if is_private(str(path), self.vault_name) or is_private(real, self.vault_name):
            return False
        if _path_has_private_component(real) or _path_has_private_component(str(path)):
            return False
        try:
            longp = str(long_path(path))
            if longp != str(path) and (is_private(longp, self.vault_name) or _path_has_private_component(longp)):
                return False
        except (OSError, ValueError):
            pass
        if self.vault_root is not None:
            try:
                vr = self.vault_root.resolve()
                if under(real, vr) and (is_private(real, self.vault_name) or _path_has_private_component(real)):
                    return False
            except (OSError, ValueError):
                pass
        return True

    def _db_hidden(self, provider: str, raw_id: str) -> bool:
        """Masa `sessions.hidden=1` ya da `hidden_marks(kind=session)` bu oturumu gizliyor mu?"""
        rid = raw_id.strip().lower()
        if not rid:
            return False
        try:
            r = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (rid,)).fetchone()
            if r is not None and r[0]:
                return True
        except sqlite3.Error:
            pass
        try:
            r = self.conn.execute("SELECT 1 FROM hidden_marks WHERE kind='session' AND id=?", (rid,)).fetchone()
            if r is not None:
                return True
        except sqlite3.Error:
            pass
        return False

    def _quarantine_windows(self) -> list[tuple[str, float, float | None]]:
        try:
            return [tuple(r) for r in self.conn.execute("SELECT dir, since, until FROM hidden_windows")]
        except sqlite3.Error:
            return []

    def _quarantine_state(self, path: Path, st: os.stat_result) -> str | None:
        """Eşleşen pencere kapalıysa 'closed', yalnız açıksa 'open'; eşleşme yoksa None."""
        try:
            windows = self._quarantine_windows()
        except Exception:  # noqa: BLE001
            return "closed"  # hata: fail-closed
        if not windows:
            return None
        born = getattr(st, "st_birthtime", st.st_ctime)
        name = path.parent.name.casefold()
        matched_open = False
        for d, since, until in windows:
            if d.casefold() == name and born >= since - QUARANTINE_SLACK_S \
                    and (until is None or born <= until + QUARANTINE_SLACK_S):
                if until is not None:
                    return "closed"
                matched_open = True
        return "open" if matched_open else None

    def _quarantined(self, path: Path, st: os.stat_result) -> bool:
        return self._quarantine_state(path, st) is not None

    def _quarantined_dir(self, dirname: str, born: float) -> bool:
        if not dirname:
            return False
        windows = self._quarantine_windows()
        want = dirname.casefold()
        return any(d.casefold() == want and born >= since - QUARANTINE_SLACK_S
                   and (until is None or born <= until + QUARANTINE_SLACK_S) for d, since, until in windows)

    def _cwd_forbidden(self, cwd: str | None) -> bool:
        """Y6: cwd ham + realpath + long_path üzerinde ozel/.depolar bileşeni (dış junction cwd dahil)."""
        if not cwd:
            return False
        if is_private_cwd(cwd, self.vault_name) or _path_has_private_component(cwd):
            return True
        try:
            real = os.path.realpath(cwd)
        except (OSError, ValueError):
            real = cwd
        if real != cwd and (is_private_cwd(real, self.vault_name) or is_private(real, self.vault_name)
                            or _path_has_private_component(real)):
            return True
        try:
            longp = str(long_path(Path(cwd)))
            if longp != cwd and _path_has_private_component(longp):
                return True
        except (OSError, ValueError):
            pass
        return False

    def _purge_rows(self, where_sql: str, args: tuple[Any, ...], *, tombstone_it: bool = False) -> int:
        raws: list[str | None] = []
        count = 0
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            rows = self.conn.execute("SELECT id, raw_path FROM archive_sessions WHERE " + where_sql, args).fetchall()
            for aid, raw in rows:
                delete_session_rows(self.conn, str(aid))
                if tombstone_it:
                    tombstone(self.conn, str(aid))
                raws.append(raw)
                count += 1
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        for raw in raws:
            remove_raw_file(raw, self.archive_dir)
        return count

    def _stop(self, pause: float = 0.0) -> bool:
        if self._pause_event is not None:
            while self._pause_event.is_set() and not self._should_stop():
                time.sleep(0.05)
        if self._should_stop():
            return True
        if pause:
            time.sleep(pause)
        return False

    # --- ham kopya ---

    def _raw_target(self, provider: str, source_key: str, account: str | None, raw_sid: str, ext: str) -> Path:
        if provider == "claude":
            folder = Path(source_key).parent.name
            sub = safe_component(account or "varsayilan") + "/" + safe_component(folder, 100)
        else:
            sub = safe_component(account or "varsayilan") + "-" + _sha1(source_key.lower())
        return self.raw_root / provider / sub / (safe_component(raw_sid, 120) + ext)

    def _preserve_file(self, source: Path, target: Path, restart: bool) -> tuple[Path, str, int]:
        """Kaynak dosyayı arşive kopyalar; büyümede yalnız yeni baytları ekler. (yol, sha256, boyut)."""
        target.parent.mkdir(parents=True, exist_ok=True)
        size = source.stat().st_size
        append = False
        if not restart and target.is_file():
            try:
                rsize = target.stat().st_size
                if rsize <= size:
                    probe = min(4096, rsize)
                    with open(source, "rb") as sf, open(target, "rb") as rf:
                        append = sf.read(probe) == rf.read(probe)
                    if append and rsize == size:
                        return target, _sha256_file(target), size
                elif rsize > size:
                    append = False
            except OSError:
                append = False
        if append:
            with open(source, "rb") as sf, open(target, "ab") as tf:
                sf.seek(target.stat().st_size)
                while True:
                    chunk = sf.read(1024 * 1024)
                    if not chunk:
                        break
                    tf.write(chunk)
        else:
            tmp = target.with_suffix(target.suffix + f".~{os.getpid()}.tmp")
            with open(source, "rb") as sf, open(tmp, "wb") as tf:
                for chunk in iter(lambda: sf.read(1024 * 1024), b""):
                    tf.write(chunk)
            os.replace(tmp, target)
        return target, _sha256_file(target), size

    def _write_raw_json(self, target: Path, text: str) -> tuple[Path, str]:
        target.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode("utf-8")
        tmp = target.with_suffix(target.suffix + f".~{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return target, hashlib.sha256(data).hexdigest()

    # --- ortak DB yazımı ---

    def _write_session(self, sid: str, parsed: ParsedSession, *, provider: str, account: str | None, project: str | None,
                       source_path: str | None, source_kind: str, raw_path: str | None, raw_sha: str | None,
                       restart: bool, meta_extra: dict[str, Any] | None = None) -> bool:
        now = int(time.time() * 1000)
        prev = self.conn.execute(
            "SELECT title, started_at, ended_at, tokens_input, tokens_output, cost_estimate, meta_json"
            " FROM archive_sessions WHERE id=?", (sid,)).fetchone() if not restart else None
        try:
            prev_meta = json.loads(prev[6]) if prev and prev[6] else {}
        except ValueError:
            prev_meta = {}
        meta = {**prev_meta, **parsed.meta, **(meta_extra or {})}
        cwd = parsed.cwd or prev_meta.get("cwd")
        if cwd:
            meta["cwd"] = cwd
        old_title = prev[0] if prev else None
        title = (old_title or parsed.title) if parsed.title_guess else (parsed.title or old_title)
        if title:
            title = mask_secrets(title)
        started = min(x for x in (parsed.started, prev[1] if prev else None) if x is not None) \
            if (parsed.started is not None or (prev and prev[1] is not None)) else None
        ended = max(x for x in (parsed.ended, prev[2] if prev else None) if x is not None) \
            if (parsed.ended is not None or (prev and prev[2] is not None)) else None
        base_in = prev[3] if (prev and not restart) else 0
        base_out = prev[4] if (prev and not restart) else 0
        tok_in = max(base_in + parsed.tokens_in_add, parsed.tokens_in_max)
        tok_out = max(base_out + parsed.tokens_out_add, parsed.tokens_out_max)
        base_billed = prev_meta.get("billed_in") if prev else None
        if isinstance(base_billed, bool) or not isinstance(base_billed, (int, float)):
            base_billed = base_in
        billed = max(base_billed + parsed.billed_in_add, parsed.billed_in_max)
        if billed > 0:
            meta["billed_in"] = round(billed, 1)
        cost = parsed.cost if parsed.cost is not None else estimate_cost(provider, billed or tok_in, tok_out)
        if cost is None and prev and not restart:
            cost = prev[5]
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            # B7: silme (tombstone) ile yazma yarışı — kilit altında yeniden kontrol; zombi oturum yazma
            if is_tombstoned(self.conn, sid):
                self.conn.execute("ROLLBACK")
                if raw_path:
                    remove_raw_file(raw_path, self.archive_dir)
                return False
            if restart:
                self.conn.execute("DELETE FROM archive_messages WHERE session_id=?", (sid,))
            self.conn.execute(
                "INSERT INTO archive_sessions(id, provider, account_id, project, title, started_at, ended_at,"
                " message_count, tool_count, tokens_input, tokens_output, cost_estimate, source_path, source_kind,"
                " raw_path, raw_sha256, ingested_at, hidden, deleted, meta_json)"
                " VALUES (?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,?,0,0,?)"
                " ON CONFLICT(id) DO UPDATE SET provider=excluded.provider, account_id=excluded.account_id,"
                " project=excluded.project, title=excluded.title, started_at=excluded.started_at, ended_at=excluded.ended_at,"
                " tokens_input=excluded.tokens_input, tokens_output=excluded.tokens_output, cost_estimate=excluded.cost_estimate,"
                " source_path=excluded.source_path, source_kind=excluded.source_kind, raw_path=excluded.raw_path,"
                " raw_sha256=excluded.raw_sha256, ingested_at=excluded.ingested_at, deleted=0, meta_json=excluded.meta_json",
                (sid, provider, account, project, title, started, ended, tok_in, tok_out, cost, source_path, source_kind,
                 raw_path, raw_sha, now, json.dumps(meta, ensure_ascii=False)))
            rows = [(sid, m.idx, m.role, m.ts, m.kind, m.text, m.tool_name, m.tool_input_json, m.tool_output_text,
                     m.tokens, _msg_norm(m)) for m in parsed.messages]
            if rows:
                self.conn.executemany(
                    "INSERT INTO archive_messages(session_id, idx, role, ts, kind, text, tool_name, tool_input_json,"
                    " tool_output_text, tokens, norm) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(session_id, idx) DO UPDATE SET role=excluded.role, ts=excluded.ts, kind=excluded.kind,"
                    " text=excluded.text, tool_name=excluded.tool_name, tool_input_json=excluded.tool_input_json,"
                    " tool_output_text=excluded.tool_output_text, tokens=excluded.tokens, norm=excluded.norm", rows)
            mc, tc = self.conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN kind='tool_call' THEN 1 ELSE 0 END) FROM archive_messages WHERE session_id=?",
                (sid,)).fetchone()
            self.conn.execute("UPDATE archive_sessions SET message_count=?, tool_count=? WHERE id=?",
                              (mc or 0, tc or 0, sid))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.stats.sessions += 1
        self.stats.messages += len(rows)
        return True

    # --- dosya kaynakları ---

    def _cursor(self, key: str) -> tuple | None:
        return self.conn.execute(
            "SELECT size, offset, mtime, session_id, skip, head, state_json FROM archive_cursors WHERE source_key=?",
            (key,)).fetchone()

    def _set_cursor(self, key: str, provider: str, path: str, size: int, offset: int, mtime: int, sid: str | None,
                    skip: int = 0, head: str | None = None, state: dict[str, Any] | None = None) -> None:
        self.conn.execute(
            "INSERT INTO archive_cursors(source_key, provider, path, size, offset, mtime, head, session_id, skip,"
            " state_json, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_key) DO UPDATE SET"
            " provider=excluded.provider, path=excluded.path, size=excluded.size, offset=excluded.offset,"
            " mtime=excluded.mtime, head=excluded.head, session_id=excluded.session_id, skip=excluded.skip,"
            " state_json=excluded.state_json, updated_at=excluded.updated_at",
            (key, provider, path, size, offset, mtime, head, sid, skip,
             json.dumps({**(state or {}), "surum": PARSER_SURUM}, ensure_ascii=False), int(time.time() * 1000)))

    def _skip_private_file(self, key: str, provider: str, size: int, mtime: int, sid: str | None, *,
                           permanent: bool = True, skip: int = 1) -> None:
        self.stats.skipped_private += 1
        raws: list[str | None] = []
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            rows = self.conn.execute("SELECT id, raw_path FROM archive_sessions WHERE source_path=?", (key,)).fetchall()
            ids = {str(r[0]) for r in rows}
            if sid:
                ids.add(str(sid))
            for aid in ids:
                raw, _ = delete_session_rows(self.conn, aid)
                raws.append(raw)
                if permanent:
                    tombstone(self.conn, aid)
            if sid and permanent:
                tombstone(self.conn, sid)
            self._set_cursor(key, provider, key, size, size, mtime, sid, skip=skip)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        for raw in raws:
            remove_raw_file(raw, self.archive_dir)

    def ingest_file(self, path: Path, provider: str, account: str | None, full: bool = False,
                    retention_cutoff_ms: int | None = None) -> None:
        self.stats.files += 1
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            return
        size, mtime = st.st_size, int(st.st_mtime * 1000)
        cur = self._cursor(key)
        if cur is not None and cur[4] == 1:
            return  # daha önce özel/gizli sayıldı
        raw_sid = path.stem.lower()
        sid_guess = archive_id(provider, raw_sid)
        if cur is not None and cur[3]:
            sid_guess = cur[3]
        # B2: kaynak/üst dizin link-hardlink reddi + gizlilik (realpath/long_path)
        if not self._source_path_safe(path):
            self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=True)
            return
        # B1: gizli terminal penceresi (hidden_windows) karantinası
        qstate = self._quarantine_state(path, st)
        if qstate is not None and not in_visible_terminal(self.conn, raw_sid):
            # Yalnız kapanmış pencere kalıcı tombstone'dur; açık pencereden miras kalan karantina geçicidir.
            if qstate == "closed":
                self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=True)
            else:
                self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=False, skip=2)
            return
        # B1: sessions.hidden / hidden_marks (dosya değişmese bile her taramada denetlenir)
        db_ids = [raw_sid]
        if cur is not None and cur[3] and ":" in cur[3]:
            db_ids.append(cur[3].split(":", 1)[1])
        if any(self._db_hidden(provider, rid) for rid in db_ids):
            self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=True)
            return
        # B1/Y1: yalnız gizli klasör hedefi/enc ön kontrolü (restricted dalı project/cwd çözülmeden çalışmaz)
        if self.is_hidden_precheck(key):
            self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=False, skip=2)
            return
        if cur is not None and cur[4] == 2:
            cur = None  # daha önce kart süzgeciyle gizliydi, artık değil: baştan işle
        # B1/B7: kullanıcı silmesi/gizlemesi tombstone'u — dosya değişse bile geri gelmez
        tomb_sid = sid_guess if provider == "claude" else (cur[3] if cur and cur[3] else None)
        if tomb_sid and is_tombstoned(self.conn, tomb_sid):
            self._skip_private_file(key, provider, size, mtime, tomb_sid, permanent=False, skip=1)
            return
        # Y5: dosya değişmese bile DB'deki (project, cwd) E4/gizli kart süzgecine takıldıysa satır+ham dosyayı sil
        if cur is not None and cur[3]:
            dbro = self.conn.execute(
                "SELECT project, json_extract(meta_json, '$.cwd') FROM archive_sessions WHERE id=?",
                (cur[3],)).fetchone()
            if dbro is not None and self.is_hidden(dbro[0], dbro[1], key):
                self._skip_private_file(key, provider, size, mtime, cur[3], permanent=False, skip=2)
                return
        try:
            state = json.loads(cur[6]) if cur and cur[6] else {}
        except ValueError:
            state = {}
        if not isinstance(state, dict):
            state = {}
        eski_surum = cur is not None and state.get("surum") != PARSER_SURUM
        # Kaynağı kayıp diye işaretlenen oturumun dosyası geri geldi (taşınan klasör, arşivden çıkarılan Codex oturumu):
        # dosya değişmemiş olsa da yeniden okunur. Arşivdeki kopya daha uzunsa dokunulmaz.
        geri_geldi = False
        if cur is not None and cur[3]:
            kayip = self.conn.execute("SELECT raw_path FROM archive_sessions WHERE id=? AND deleted=1", (cur[3],)).fetchone()
            geri_geldi = kayip is not None and (not kayip[0] or _safe_size(Path(kayip[0])) <= size)
        if not full and cur is not None and cur[0] == size and cur[2] == mtime and not eski_surum and not geri_geldi:
            return
        takeover_raw: str | None = None
        force_restart = False
        if provider == "claude":
            # aynı oturumun başka hesaptaki kopyası: daha uzun dosya sahip olur; devralmada baştan yaz
            ex = self.conn.execute("SELECT source_path, raw_path FROM archive_sessions WHERE id=?",
                                   (sid_guess,)).fetchone()
            if ex is not None and ex[0] and ex[0] != key:
                try:
                    ex_size = Path(ex[0]).stat().st_size if Path(ex[0]).is_file() else -1
                except OSError:
                    ex_size = -1
                # Sahip dosya silinmiş ve arşivdeki kopya daha uzunsa kısa kopya devralmaz: tek tam nüsha arşivdekidir.
                tek_nusha = ex_size < 0 and bool(ex[1]) and _safe_size(Path(ex[1])) > size
                if tek_nusha or (ex_size >= size and not full):
                    self.conn.execute("BEGIN IMMEDIATE")
                    try:
                        self._set_cursor(key, provider, key, size, size, mtime, sid_guess, skip=0,
                                         head=head_of(path, size) if size else None, state={})
                        self.conn.execute("COMMIT")
                    except BaseException:
                        self.conn.execute("ROLLBACK")
                        raise
                    return
                force_restart = True
                takeover_raw = ex[1]
        # B10: dosya başı + önceki kesim noktasına kadar tam sha256 (orta dosya değişikliği desync'i)
        prefix_ok = True
        if cur is not None and not full and not force_restart and cur[1] > 0:
            expected = state.get("prefix_sha")
            if not expected or size < cur[1]:
                prefix_ok = False
            else:
                try:
                    prefix_ok = _sha256_prefix(path, cur[1]) == expected
                except OSError:
                    prefix_ok = False
        # Kesim noktası ilerlemiş ama oturum arşivde yok (temizlik silmiş): yalnız kuyruğu yazmak yarım oturum bırakır
        satir_var = self.conn.execute("SELECT 1 FROM archive_sessions WHERE id=?", (sid_guess,)).fetchone() is not None
        restart = (full or cur is None or eski_surum or geri_geldi or not satir_var or size < cur[0] or cur[1] > size
                   or not head_matches(path, cur[5] if cur else None) or not prefix_ok or force_restart)
        offset = 0 if restart else cur[1]
        event_messages = False
        if provider == "codex":
            if restart:
                event_messages = codex_uses_event_messages(path)
                state["event_messages"] = event_messages
            else:
                event_messages = bool(state.get("event_messages"))
        next_idx = 0
        if not restart:
            r = self.conn.execute("SELECT COALESCE(MAX(idx), -1) + 1 FROM archive_messages WHERE session_id=?",
                                  (sid_guess,)).fetchone()
            next_idx = int(r[0] or 0) if r else 0
        parser = ClaudeParser(self.vault_name, next_idx, account) if provider == "claude" else \
            CodexParser(self.vault_name, next_idx, account, event_messages=event_messages)
        if provider == "claude" and not restart:
            parser.kullanim_yukle(state.get("kullanim"))
        if not restart:
            parser.acik_yukle(state.get("acik"))
        end = offset
        read_any = False
        with open(path, "rb") as f:
            f.seek(offset)
            while True:
                if self._should_stop() and read_any:
                    break
                # B10: sınırlı okuma — aşırı uzun satır RAM'i tüketmez
                line = f.readline(MAX_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_LINE:
                    consumed = len(line)
                    ended = line.endswith(b"\n")
                    while not ended:
                        more = f.readline(1024 * 1024)
                        if not more:
                            break
                        consumed += len(more)
                        ended = more.endswith(b"\n")
                    if not ended:
                        break  # yarım dev satır: sonraki tarafta
                    read_any = True
                    end += consumed
                    parser.bad += 1
                    continue
                if not line.endswith(b"\n"):
                    break  # yarım son satır: yazım sürüyor, sonraki tarafta
                read_any = True
                end += len(line)
                if line.strip():
                    parser.feed(line)
                if parser.private:
                    break
        self.stats.bad += parser.bad
        self.stats.unknown += parser.unknown
        if parser.private:
            self._skip_private_file(key, provider, size, mtime, sid_guess, permanent=True)
            return
        if provider == "claude":
            sid = archive_id("claude", path.stem.lower())
        else:
            raw_id = parser.sid or (cur[3].split(":", 1)[1] if cur and cur[3] and ":" in cur[3] else path.stem)
            # İlk taramada session_meta satırı henüz yazılmamışsa imleçte dosya adından geçici kimlik kalır; baştan
            # okunurken gerçek kimlik gelince ona geçilir (sohbet görünümü oturumu gerçek kimliğiyle arar).
            sid = archive_id("codex", raw_id) if restart or not cur or not cur[3] else cur[3]
            if provider == "codex" and self._db_hidden("codex", str(raw_id)):
                self._skip_private_file(key, provider, size, mtime, sid, permanent=True)
                return
        if is_tombstoned(self.conn, sid):
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._set_cursor(key, provider, key, size, size, mtime, sid, skip=1, state=state)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            return
        parsed = parser.result(sid, provider, {"source_name": path.name})
        # proje eşleme
        cwd = parsed.cwd
        if not cwd and cur and cur[3]:
            r = self.conn.execute("SELECT json_extract(meta_json, '$.cwd') FROM archive_sessions WHERE id=?", (sid,)).fetchone()
            cwd = r[0] if r else None
        project = self.project_of(cwd) if cwd else None
        if project is None and not restart:
            r = self.conn.execute("SELECT project FROM archive_sessions WHERE id=?", (sid,)).fetchone()
            project = r[0] if r else None
        if self.is_hidden(project, cwd, key):
            self._skip_private_file(key, provider, size, mtime, sid, permanent=False, skip=2)
            return
        if self._cwd_forbidden(cwd):
            self._skip_private_file(key, provider, size, mtime, sid, permanent=True)
            return
        if cwd and provider == "codex":
            born = getattr(st, "st_birthtime", st.st_ctime)
            if self._quarantined_dir(_claude_encode(cwd), born) \
                    and not in_visible_terminal(self.conn, sid.split(":", 1)[-1]):
                self._skip_private_file(key, provider, size, mtime, sid, permanent=True)
                return
        # Y8: saklama eşiğinden eski dosya oturumunu normal taramada geri yazma (full=True hariç)
        if not full and retention_cutoff_ms is not None:
            last_ts = parsed.ended if parsed.ended is not None else parsed.started
            if last_ts is not None and last_ts < retention_cutoff_ms:
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    self._set_cursor(key, provider, key, size, end, mtime, sid, skip=0,
                                     head=head_of(path, end) if end else None, state=state)
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
                return
        if provider == "claude":
            state["kullanim"] = parser.kullanim_durumu()
        state["acik"] = parser.acik_durumu()
        # Artımlı okumada yeni satırların hiçbiri mesaj değilse (Claude file-history-snapshot, Codex token_count…)
        # oturum olduğu gibi kalır; silme yalnız dosyanın tamamı mesajsızsa yapılır.
        if not parsed.messages and restart:
            # B2: yalnız geçerli satırı olan oturumlar kopyalanır; boş/bozuk dosya ham arşive alınmaz
            raws: list[str | None] = []
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self.conn.execute("SELECT id, raw_path FROM archive_sessions WHERE id=? OR source_path=?",
                                         (sid, key)).fetchall()
                for aid, raw in rows:
                    if raw and _icerik_kayip(Path(raw), path):
                        continue  # kaynak boşalmış ya da bozulmuş: sohbetin tek nüshası arşivde, silinmez
                    delete_session_rows(self.conn, str(aid))
                    raws.append(raw)
                self._set_cursor(key, provider, key, size, end if end else 0, mtime, sid, skip=0,
                                 head=head_of(path, end) if end else None, state=state)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            for raw in raws:
                remove_raw_file(raw, self.archive_dir)
            return
        if provider == "codex":
            # Codex arşivlediği oturumun dosyasını taşır: yeni yerden okununca eski ham kopya diskte sahipsiz kalmasın
            # (sohbet silinince yalnız kayıttaki kopya siliniyordu).
            ex = self.conn.execute("SELECT source_path, raw_path FROM archive_sessions WHERE id=?", (sid,)).fetchone()
            if ex is not None and ex[0] and ex[0] != key and not Path(ex[0]).exists():
                takeover_raw = ex[1]
        raw_target = self._raw_target(provider, key, account, sid.split(":", 1)[1], ".jsonl")
        try:
            raw_path, raw_sha, _ = self._preserve_file(path, raw_target, restart)
        except OSError as e:
            LOG.warning("sohbet: ham kopya yazılamadı (%s)", type(e).__name__)
            raise
        state["prefix_sha"] = _sha256_prefix(path, end) if end else None
        written = self._write_session(sid, parsed, provider=provider, account=account, project=project, source_path=key,
                                      source_kind="file", raw_path=str(raw_path), raw_sha=raw_sha, restart=restart,
                                      meta_extra={"source_mtime": mtime})
        if not written:
            # B7: tombstone yarışı — _write_session yeni raw'ı sildi, imleci kapat
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self._set_cursor(key, provider, key, size, size, mtime, sid, skip=1, state=state)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            return
        if takeover_raw and takeover_raw != str(raw_path):
            remove_raw_file(takeover_raw, self.archive_dir)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._set_cursor(key, provider, key, size, end, mtime, sid, skip=0,
                             head=head_of(path, end) if end else None, state=state)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    # --- OpenCode ---

    def ingest_opencode(self, db_path: Path, account: str | None, full: bool = False,
                        retention_cutoff_ms: int | None = None, pause: float = 0.0) -> None:
        key = f"opencode:{db_path}"
        if db_path.is_file() and not self._source_path_safe(db_path):
            return
        if not db_path.is_file():
            rows = self.conn.execute("SELECT id FROM archive_sessions WHERE provider='opencode' AND source_path=? AND deleted=0",
                                     (str(db_path),)).fetchall()
            if rows:
                now = int(time.time() * 1000)
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    for (sid,) in rows:
                        self.conn.execute("UPDATE archive_sessions SET deleted=1, ingested_at=? WHERE id=?", (now, sid))
                        self.stats.removed += 1
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
            return
        try:
            rows, ok, has_parts = read_opencode_headers(db_path)
        except sqlite3.Error as e:
            LOG.warning("sohbet: OpenCode deposu okunamadı (%s)", type(e).__name__)
            return
        if not ok:
            return
        live: set[str] = set()
        for row in rows:
            if self._stop(pause):
                return
            raw_id = str(row.get("id") or "")
            sid = archive_id("opencode", raw_id)
            live.add(sid)
            raw_cwd = row.get("directory") if isinstance(row.get("directory"), str) else ""
            cwd = clean(raw_cwd) if raw_cwd else None
            project = self.project_of(cwd) if cwd else None
            private = bool(not raw_id or is_private_cwd(raw_cwd, self.vault_name)
                           or is_private(raw_cwd, self.vault_name) or self._cwd_forbidden(raw_cwd))
            db_hidden = self._db_hidden("opencode", raw_id)
            vault_hidden = bool(cwd and (self.is_hidden(project, cwd, None) or self.is_hidden(project, cwd, str(db_path))))
            if private or db_hidden or vault_hidden:
                self.stats.skipped_private += 1
                raws: list[str | None] = []
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    raw, _ = delete_session_rows(self.conn, sid)
                    raws.append(raw)
                    if private or db_hidden:
                        tombstone(self.conn, sid)
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
                for raw in raws:
                    remove_raw_file(raw, self.archive_dir)
                continue
            if is_tombstoned(self.conn, sid):
                continue
            # Y8: saklama eşiğinden eski oturumu normal taramada geri yazma (full=True hariç)
            if not full and retention_cutoff_ms is not None:
                ts_end = row.get("time_updated") or row.get("time_created")
                if isinstance(ts_end, (int, float)) and ts_end < retention_cutoff_ms:
                    continue
            # Y5 benzeri: cwd için hidden_windows karantinası
            if cwd:
                created_s = (row.get("time_created") or 0) / 1000.0
                if created_s and self._quarantined_dir(_claude_encode(cwd), created_s) \
                        and not in_visible_terminal(self.conn, sid.split(":", 1)[-1]):
                    continue
            src_updated = row.get("time_updated")
            if not full and src_updated is not None:
                prev = self.conn.execute("SELECT meta_json, deleted FROM archive_sessions WHERE id=?", (sid,)).fetchone()
                if prev and not prev[1]:
                    try:
                        pm = json.loads(prev[0] or "{}")
                    except ValueError:
                        pm = {}
                    if pm.get("src_updated") == src_updated:
                        continue
            try:
                messages, parts = read_opencode_session_data(db_path, row.get("id"), has_parts)
            except sqlite3.Error as e:
                LOG.warning("sohbet: OpenCode oturumu okunamadı (%s)", type(e).__name__)
                return
            parsed = parse_opencode_session(row, messages, parts, self.vault_name)
            parsed.account = account
            if not parsed.messages:
                continue  # geçerli mesajı olmayan oturum arşive kopyalanmaz
            raw_text = opencode_raw(row, messages, parts)
            raw_target = self._raw_target("opencode", str(db_path), account, raw_id or "oturum", ".json")
            raw_path, raw_sha = self._write_raw_json(raw_target, raw_text)
            written = self._write_session(sid, parsed, provider="opencode", account=account, project=project,
                                          source_path=str(db_path), source_kind="sqlite", raw_path=str(raw_path),
                                          raw_sha=raw_sha, restart=True,
                                          meta_extra={"src_updated": src_updated, "opencode_version": row.get("version")})
            if written:
                self.stats.opencode += 1
        # DB'den silinen oturumlar
        now = int(time.time() * 1000)
        rows = self.conn.execute("SELECT id FROM archive_sessions WHERE provider='opencode' AND source_path=? AND deleted=0",
                                 (str(db_path),)).fetchall()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for (sid,) in rows:
                if sid not in live:
                    self.conn.execute("UPDATE archive_sessions SET deleted=1, ingested_at=? WHERE id=?", (now, sid))
                    self.stats.removed += 1
            self._set_cursor(key, "opencode", str(db_path), db_path.stat().st_size if db_path.is_file() else 0, 0,
                             int(db_path.stat().st_mtime * 1000) if db_path.is_file() else 0,
                             None, state={"cursor": "db", "live": len(live)})
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    # --- Masa içi sessions/turns ---

    def sync_masa(self, full: bool = False, retention_cutoff_ms: int | None = None) -> None:
        # Y2: sonradan gizlenen (sessions.hidden=1 / hidden_marks) oturumları DB+mesaj+FTS+ham dosyadan sil + tombstone
        hidden_ids: set[str] = set()
        try:
            hidden_ids |= {str(r[0]).lower() for r in self.conn.execute("SELECT id FROM sessions WHERE hidden=1")}
        except sqlite3.Error:
            pass
        try:
            hidden_ids |= {str(r[0]).lower() for r in self.conn.execute(
                "SELECT id FROM hidden_marks WHERE kind='session'")}
        except sqlite3.Error:
            pass
        if hidden_ids:
            purge_ids: set[str] = set()
            for hid in hidden_ids:
                for prov in ("claude", "codex", "opencode", "masa"):
                    purge_ids.add(f"{prov}:{hid}")
            ph = ",".join("?" for _ in purge_ids)
            raws: list[str | None] = []
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                found = self.conn.execute(f"SELECT id, raw_path FROM archive_sessions WHERE id IN ({ph})",
                                          list(purge_ids)).fetchall()
                for aid, raw in found:
                    delete_session_rows(self.conn, str(aid))
                    raws.append(raw)
                for aid in purge_ids:
                    tombstone(self.conn, aid)
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            for raw in raws:
                remove_raw_file(raw, self.archive_dir)
        try:
            rows = self.conn.execute(
                "SELECT id, provider, account, project, cwd, transcript_path, title, turns, last_ctx_tokens, hidden,"
                " started, ended FROM sessions WHERE hidden=0").fetchall()
        except sqlite3.Error:
            return
        live: set[str] = set()
        mevcut = {str(x[0]) for x in self.conn.execute("SELECT id FROM archive_sessions WHERE source_kind='masa_db'")}
        # Boyut sınırıyla temizlenen dosya sohbetleri; "full" tarama onları zaten kaynağından geri doldurur
        temizlenen = set() if full else {str(x[0]) for x in self.conn.execute(
            "SELECT session_id FROM archive_cursors WHERE json_extract(state_json, '$.temizlendi')=1")}
        for r in rows:
            old_id, prov, account, project, cwd, transcript, title, _turns, ctx, _hidden, started, ended = r
            sid_m = archive_id("masa", old_id)
            # Kullanıcı dosya kaydını sildi: aynı sohbet Masa kopyası olarak geri gelmesin
            if any(is_tombstoned(self.conn, archive_id(x, old_id)) for x in ("claude", "codex", "opencode")):
                if sid_m in mevcut:
                    self._purge_rows("id=?", (sid_m,), tombstone_it=False)
                continue
            # T3-4: E4/gizli ya da özel cwd'li masa_db oturumunu DB+FTS'ten tamamen sil (deleted=1 artığı yok)
            if self._cwd_forbidden(cwd):
                self._purge_rows("id=?", (sid_m,), tombstone_it=True)
                continue
            if self.is_hidden(project, cwd, None):
                self._purge_rows("id=?", (sid_m,), tombstone_it=False)
                continue
            # Y8: saklama eşiğinden eski Masa oturumunu normal taramada geri yazma
            if not full and retention_cutoff_ms is not None:
                when = ended if isinstance(ended, (int, float)) else started
                if isinstance(when, (int, float)) and when < retention_cutoff_ms:
                    continue
            # Claude/Codex/OpenCode dosya arşivinde zaten varsa kopyalanmaz
            covered = bool(self.conn.execute("SELECT 1 FROM archive_sessions WHERE id IN (?,?,?)",
                                             (archive_id("claude", old_id), archive_id("codex", old_id),
                                              archive_id("opencode", old_id))).fetchone())
            if covered:
                # Dosya arşive sonradan girdi: eski Masa kopyası listede aynı sohbeti ikinci kez göstermesin
                if sid_m in mevcut:
                    self._purge_rows("id=?", (sid_m,), tombstone_it=False)
                continue
            if temizlenen and any(archive_id(x, old_id) in temizlenen for x in ("claude", "codex", "opencode")):
                if sid_m in mevcut:
                    self._purge_rows("id=?", (sid_m,), tombstone_it=False)
                continue
            # yalnız dosya arşivinde karşılığı olmayan Masa kayıtları kopyalanır
            sid = archive_id("masa", old_id)
            if is_tombstoned(self.conn, sid):
                continue
            live.add(sid)
            ts = self.conn.execute("SELECT seq, ts, prompt, tools_json, files_json, reply_head FROM turns WHERE session_id=? ORDER BY seq",
                                   (old_id,)).fetchall()
            if not ts:
                live.discard(sid)
                if sid in mevcut:
                    self._purge_rows("id=?", (sid,), tombstone_it=False)
                continue  # turu olmayan oturum boş sohbet olarak listelenmez
            # Değişmeyen oturum yeniden yazılmaz (sohbet görünümü açıkken tarama 3 sn'de bir koşar)
            imza = _sha1(repr((PARSER_SURUM, r, ts)))
            if not full and self.conn.execute(
                    "SELECT 1 FROM archive_sessions WHERE id=? AND deleted=0 AND json_extract(meta_json, '$.imza')=?",
                    (sid, imza)).fetchone():
                continue
            msgs: list[ArcMsg] = []
            idx = 0
            for _seq, tts, prompt, tools_json, _files_json, reply in ts:
                if prompt:
                    msgs.append(ArcMsg(idx, "user", tts, "text", text=prompt))
                    idx += 1
                try:
                    tools = json.loads(tools_json or "[]")
                except ValueError:
                    tools = []
                for name in tools if isinstance(tools, list) else []:
                    if isinstance(name, str) and name:
                        msgs.append(ArcMsg(idx, "assistant", tts, "tool_call", tool_name=name, tool_input_json="{}"))
                        idx += 1
                if reply:
                    msgs.append(ArcMsg(idx, "assistant", tts, "text", text=reply))
                    idx += 1
            p = ParsedSession(sid=sid, provider="masa", account=account, title=clean_title(title, vault_name=self.vault_name),
                              cwd=cwd, started=started, ended=ended, tokens_in_max=ctx if isinstance(ctx, int) else 0,
                              meta={"masa_session_id": old_id, "cwd": cwd, "transcript_path": transcript, "source_provider": prov, "imza": imza})
            # B15: önce maskele, sonra kırp (clean + mask + clamp); başlık _write_session'ta maskelenir
            for m in msgs:
                if m.text:
                    m.text = _clamp(mask_secrets(clean(m.text)))
                if m.tool_name:
                    m.tool_name = clean(m.tool_name[:80])
            p.messages = msgs
            self._write_session(sid, p, provider="masa", account=account, project=project, source_path=None,
                                source_kind="masa_db", raw_path=None, raw_sha=None, restart=True)
            self.stats.masa += 1
        now = int(time.time() * 1000)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for (sid,) in self.conn.execute(
                    "SELECT id FROM archive_sessions WHERE source_kind='masa_db' AND deleted=0").fetchall():
                if sid not in live:
                    self.conn.execute("UPDATE archive_sessions SET deleted=1, ingested_at=? WHERE id=?", (now, sid))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    # --- silinen kaynakları işaretle + saklama ---

    def _mark_missing_files(self) -> None:
        rows = self.conn.execute(
            "SELECT id, source_path FROM archive_sessions WHERE source_kind='file' AND deleted=0 AND source_path IS NOT NULL"
        ).fetchall()
        if not rows:
            return
        now = int(time.time() * 1000)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for sid, sp in rows:
                try:
                    exists = Path(sp).is_file()
                except OSError:
                    exists = False
                if not exists:
                    self.conn.execute("UPDATE archive_sessions SET deleted=1, ingested_at=? WHERE id=?", (now, sid))
                    self.stats.removed += 1
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def cleanup(self, retention_days: int = 0, max_bytes: int = 0) -> int:
        """Saklama / boyut temizliği. Kullanıcı silmesinden farklı olarak tombstone YAZMAZ; full=True geri doldurur."""
        removed = 0
        now = int(time.time() * 1000)
        if retention_days and retention_days > 0:
            cutoff = now - retention_days * 86_400_000
            rows = self.conn.execute(
                "SELECT id, raw_path FROM archive_sessions WHERE COALESCE(ended_at, started_at, ingested_at) < ?",
                (cutoff,)).fetchall()
            if rows:
                raws: list[str | None] = []
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    for sid, raw in rows:
                        delete_session_rows(self.conn, str(sid))
                        raws.append(raw)
                        removed += 1
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
                for raw in raws:
                    remove_raw_file(raw, self.archive_dir)
        if max_bytes and max_bytes > 0:
            # yalnız ham dosyası olan oturumlar; toplam bayt bellekte bir kez hesaplanır (O(N), rglob yok)
            rows = self.conn.execute(
                "SELECT id, raw_path FROM archive_sessions WHERE raw_path IS NOT NULL"
                " ORDER BY COALESCE(ended_at, started_at, ingested_at) ASC").fetchall()
            sizes: list[tuple[str, str, int]] = []
            total = 0
            for sid, raw in rows:
                try:
                    sz = Path(raw).stat().st_size if raw and Path(raw).is_file() else 0
                except OSError:
                    sz = 0
                sizes.append((str(sid), str(raw), sz))
                total += sz
            for sid, raw, sz in sizes:
                if total <= max_bytes:
                    break
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    delete_session_rows(self.conn, sid)
                    # sync_masa aynı sohbeti Masa'nın kısa kopyası olarak geri getirmesin
                    self.conn.execute("UPDATE archive_cursors SET state_json=json_set(COALESCE(state_json, '{}'), '$.temizlendi', 1)"
                                      " WHERE session_id=?", (sid,))
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
                remove_raw_file(raw, self.archive_dir)
                total -= sz
                removed += 1
        self.stats.removed += removed
        return removed

    # --- keşif ve ana koşu ---

    def discover_all(self, cfg: Any, home: Path | None = None) -> tuple[list[tuple[Path, str | None]], list[tuple[Path, str | None]]]:
        """(claude dosyaları, codex dosyaları); hepsi (yol, hesap) çifti."""
        from ..history.service import claude_roots
        home = home or Path(os.environ.get("USERPROFILE") or Path.home())
        claude_seen: set[str] = set()
        claude_files: list[tuple[Path, str | None]] = []
        c_roots = list(claude_roots(cfg, home))
        # kayıtsız ~/.claude-* dizinleri (projects klasörü varsa)
        known = {str(r.config_dir).lower() for r in c_roots}
        try:
            for d in home.glob(".claude*"):
                if d.is_dir() and (d / "projects").is_dir() and str(d).lower() not in known:
                    from ..history.ingest import Root
                    c_roots.append(Root(d, d.name))
        except OSError:
            pass
        for root in c_roots:
            base = root.config_dir / "projects"
            try:
                rkey = str(base.resolve()).lower()
            except OSError:
                continue
            if rkey in claude_seen or not base.is_dir():
                continue
            claude_seen.add(rkey)
            try:
                for f in base.glob("*/*.jsonl"):
                    if f.is_file() and self._source_path_safe(f):
                        claude_files.append((f, root.account))
            except OSError:
                pass
        # Codex
        from ..account_info import codex_home
        from ..history.ingest import Root
        codex_roots: list[tuple[Path, str | None]] = []
        seen_cx: set[str] = set()
        home_acc = None
        for acc in getattr(cfg, "accounts", ()) or ():
            if getattr(acc, "tool", "") != "codex":
                continue
            if acc.env.get("CODEX_HOME"):
                codex_roots.append((codex_home(acc, home), acc.id))
            else:
                home_acc = home_acc or acc.id
        codex_roots.append((home / ".codex", home_acc))
        try:
            for d in home.glob(".codex*"):
                if d.is_dir() and (d / "sessions").is_dir():
                    codex_roots.append((d, d.name))
        except OSError:
            pass
        codex_files: list[tuple[Path, str | None]] = []
        for base, acc in codex_roots:
            try:
                key = str(base.resolve()).lower()
            except OSError:
                continue
            if key in seen_cx:
                continue
            seen_cx.add(key)
            for sub in ("sessions", "archived_sessions"):
                d = base / sub
                if not d.is_dir():
                    continue
                try:
                    for f in d.rglob("*.jsonl"):
                        if f.is_file() and self._source_path_safe(f):
                            codex_files.append((f, acc))
                except OSError:
                    pass
        return claude_files, codex_files

    def _adopt_orphans(self) -> None:
        """Projesiz kalmış oturumlar: klasörü sonradan bir projeye (ya da projenin worktree'sine) denk gelenler bağlanır."""
        try:
            rows = self.conn.execute("SELECT DISTINCT json_extract(meta_json, '$.cwd') FROM archive_sessions WHERE project IS NULL"
                                     " AND meta_json IS NOT NULL LIMIT 1000").fetchall()
            found = [(pid, cwd) for (cwd,) in rows if isinstance(cwd, str) and (pid := self.project_of(cwd)) is not None]
            if found:
                self.conn.executemany("UPDATE archive_sessions SET project=? WHERE project IS NULL"
                                      " AND json_extract(meta_json, '$.cwd')=?", found)
        except sqlite3.Error as e:
            LOG.warning("sohbet: projesiz oturumlar eşlenemedi (%s)", type(e).__name__)

    def run(self, cfg: Any, home: Path | None = None, *, full: bool = False, should_stop: Callable[[], bool] = lambda: False,
            pause: float = 0.0, pause_event: Any = None, retention_days: int = 0, max_bytes: int = 0) -> IngestStats:
        t0 = time.time()
        self.stats = IngestStats()
        self._should_stop = should_stop
        self._pause_event = pause_event
        try:
            self._adopt_orphans()
            claude_files, codex_files = self.discover_all(cfg, home)
            # önce en küçük dosyalar hızlı geri dönüş; büyükler sonda (parça parça, iptal edilebilir)
            cutoff_ms = (int(time.time() * 1000) - int(retention_days * 86_400_000)) if retention_days and retention_days > 0 else None
            for files, provider in ((claude_files, "claude"), (codex_files, "codex")):
                for path, account in sorted(files, key=lambda x: _safe_size(x[0])):
                    if self._stop(pause):
                        return self.stats
                    try:
                        self.ingest_file(path, provider, account, full=full, retention_cutoff_ms=cutoff_ms)
                    except (OSError, sqlite3.Error) as e:
                        LOG.warning("sohbet: dosya işlenemedi (%s)", type(e).__name__)
                    except Exception as e:  # noqa: BLE001 - zehirli dosya taramayı durdurmasın
                        LOG.warning("sohbet: dosya atlandı (%s)", type(e).__name__)
            if not self._stop(pause):
                for db_path, account in opencode_db_paths(cfg, home):
                    if self._stop(pause):
                        break
                    try:
                        self.ingest_opencode(db_path, account, full=full, retention_cutoff_ms=cutoff_ms, pause=pause)
                    except (OSError, sqlite3.Error) as e:
                        LOG.warning("sohbet: OpenCode işlenemedi (%s)", type(e).__name__)
            if not self._stop(pause):
                self.sync_masa(full=full, retention_cutoff_ms=cutoff_ms)
            if not self._stop(pause):
                self._mark_missing_files()
            if not self._stop(pause) and (retention_days or max_bytes):
                self.cleanup(retention_days, max_bytes)
        finally:
            self.stats.duration_ms = int((time.time() - t0) * 1000)
        return self.stats


    def run_session(self, sid: str, *, should_stop: Callable[[], bool] = lambda: False, retention_days: int = 0) -> bool:
        """Yalnız bir oturumun bilinen dosyasını okur (açık sohbet görünümü): bütün dökümler gezilmez, gizlilik ve silme
        denetimleri `ingest_file` içindekiyle aynıdır. Dosyası bilinmeyen oturumda False."""
        self.stats = IngestStats()
        self._should_stop = should_stop
        rows = self.conn.execute(
            "SELECT c.source_key, c.provider, s.account_id FROM archive_cursors c JOIN archive_sessions s ON s.id=c.session_id"
            " WHERE c.session_id=? AND c.skip=0 AND c.source_key=s.source_path AND c.provider IN ('claude','codex')", (sid,)).fetchall()
        cutoff_ms = int(time.time() * 1000) - retention_days * 86_400_000 if retention_days > 0 else None
        for key, provider, account in rows:
            self.ingest_file(Path(key), provider, account, retention_cutoff_ms=cutoff_ms)
        return bool(rows)


def _icerik_kayip(raw: Path, source: Path) -> bool:
    """Arşivdeki ham kopyanın baytları kaynağın başında artık yok mu (kısalmış, sıfırlanmış, üzerine yazılmış dosya)."""
    n = _safe_size(raw)
    if n <= 0:
        return False
    try:
        return _safe_size(source) < n or _sha256_prefix(source, n) != _sha256_file(raw)
    except OSError:
        return True


def _safe_size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0
