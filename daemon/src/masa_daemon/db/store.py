"""Veritabanı: tek bağlantı (tek yazıcı), WAL, güvenli kip. Plan §4.7.

Migration ya da açma hatasında dosyaya dokunulmaz; bellek içi veritabanıyla açılır (`safe_mode` dolu olur).
"""

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from .. import protocol as p
from .migrate import MigrationError, migrate

LOG = logging.getLogger("masa.db")
T = TypeVar("T")
RETENTION_MS = 30 * 24 * 3600 * 1000
PRUNE_EVERY_MS = 24 * 3600 * 1000
# Ana bağlantı olay döngüsünden (kilit altında, eşzamanlı) çağrılır: uzun beklemek UI'yi dondurur. Geçmiş worker'ı ayrı
# süreç olduğundan 10 sn bekleyebilir (history/ingest.py); burada kilitli yazma en çok 1 sn bekler (UI donması kısa kalır),
# vazgeçilen quiet yazımlar düşer, sayılır ve loglanır. (sqlite3.connect varsayılanı 5 sn idi.)
BUSY_TIMEOUT_MS = 1000
HIDDEN_MARK_RETRY_S = 0.5
LAYOUT_MAX = 64


class SafeModeError(Exception):
    """Güvenli kipte kalıcı yazma istendi."""


def _now() -> int:
    return int(time.time() * 1000)


class Database:
    def __init__(self, path: Path, migrations_dir: Path, backup_dir: Path | None = None) -> None:
        self.path = path
        self.safe_mode: str | None = None
        self.on_activity: Callable[[p.ActivityItem], None] | None = None
        self._lock = threading.RLock()
        self._last_prune = 0
        self.dropped_quiet = 0  # sessiz (quiet) yazımlardan hata yüzünden düşenlerin sayısı
        # Henüz DB'ye yazılamamış gizlilik kayıtları (işaretler okumada da görünür); arka plan ve close() yeniden dener
        self._hidden_pending: dict[str, set[str]] = {"terminal": set(), "session": set()}
        self._window_pending: dict[str, tuple[str, float, float | None]] = {}
        self._hidden_retry_stop = threading.Event()
        self._hidden_retry_thread: threading.Thread | None = None
        self._conn = self._open(path, migrations_dir, backup_dir)
        self.prune()
        self._close_orphans()
        self._close_hidden_windows()

    def _open(self, path: Path, migrations_dir: Path, backup_dir: Path | None) -> sqlite3.Connection:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = self._connect(str(path))
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                migrate(conn, migrations_dir, backup_dir)
                return conn
            except BaseException:
                conn.close()
                raise
        except (sqlite3.Error, OSError, MigrationError) as e:
            self.safe_mode = f"veritabanı açılamadı, bellek içi kip: {e}"
            LOG.error(self.safe_mode)
        mem = self._connect(":memory:")
        try:
            migrate(mem, migrations_dir, None)  # bozuk migration atlanır; tablo yoksa işlemler atlanır
        except MigrationError:
            pass
        return mem

    @staticmethod
    def _connect(target: str) -> sqlite3.Connection:
        conn = sqlite3.connect(target, isolation_level=None, check_same_thread=False)
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def close(self) -> None:
        """WAL denetim noktası alıp kapatır (temiz kapanış). İkinci çağrı zararsız."""
        self._hidden_retry_stop.set()
        with self._lock:
            for _attempt in range(3):
                if self._flush_hidden():
                    break
            else:
                LOG.error("kapanışta gizlilik kaydı yazılamadı (%d)",
                          sum(map(len, self._hidden_pending.values())) + len(self._window_pending))
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass  # bellek içi kip ya da zaten kapalı
            self._conn.close()

    def _exec(self, sql: str, args: tuple = (), *, quiet: bool = False) -> list[tuple]:
        """Tek yazıcı: tüm erişim kilit altında (kilit tutulurken await ve geri çağrı yok).

        Güvenli kipte ya da `quiet` (iç kayıtlar) ise veritabanı hatası loglanıp yutulur; daemon düşmez.
        """
        with self._lock:
            try:
                return self._conn.execute(sql, args).fetchall()
            except sqlite3.Error as e:
                if self.safe_mode is None and not quiet:
                    raise
                if quiet:
                    self.dropped_quiet += 1
                # içerik loglanmaz; sqlite iletisi ("database is locked" vb.) içerik taşımaz
                LOG.warning("veritabanı işlemi atlandı (toplam %d): %s: %s", self.dropped_quiet, type(e).__name__, e)
                return []

    def with_conn(self, fn: Callable[[sqlite3.Connection], T], *, write: bool = False) -> T:
        """Bağlantıyla iş (notlar): tek yazıcı kilidi altında; güvenli kipte kalıcı yazma reddedilir."""
        with self._lock:
            if write and self.safe_mode:
                raise SafeModeError(self.safe_mode)
            return fn(self._conn)

    # --- ayarlar ---

    def settings(self) -> dict[str, Any]:
        return {k: json.loads(v) for k, v in self._exec("SELECT key, value_json FROM settings")}

    def set_setting(self, key: str, value: Any) -> None:
        if self.safe_mode:
            raise SafeModeError(self.safe_mode)
        self._exec("INSERT INTO settings (key, value_json) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json", (key, json.dumps(value, allow_nan=False)))

    # --- 0.5.0: kalıcı tanılama olayları ---

    def add_diag_event(self, *, ts: int, level: str, category: str, name: str, duration_ms: int | None = None,
                       ok: bool = True, error_class: str | None = None, message: str = "",
                       detail: dict[str, Any] | None = None, retention: int = 14) -> int | None:
        """Tanılama olayı ekler. Hata (güvenli kip/kilit) sessizce düşer, sayılır; günlüğe tekrar yazıp döngü açmaz."""
        payload = json.dumps(detail or {}, ensure_ascii=False, separators=(",", ":"))
        ts_val, ret_val = int(ts), int(retention)
        expires_at = ts_val + ret_val * 86400000
        with self._lock:
            try:
                cur = self._conn.execute(
                    "INSERT INTO diagnostic_events(ts, level, category, name, duration_ms, ok, error_class, message, "
                    "detail_json, retention, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (ts_val, level, category[:64], name[:120], duration_ms, int(bool(ok)), error_class,
                     message, payload, ret_val, expires_at))
                return int(cur.lastrowid) if cur.lastrowid is not None else None
            except sqlite3.Error:
                self.dropped_quiet += 1
                return None

    def prune_diag(self, now_ms: int | None = None, limit: int = 1000) -> int:
        """Saklama süresi dolmuş tanılama satırlarını en çok `limit` kadar siler (toplu silme sınırlı).
        expires_at indeksi kullanılır (ts + retention aritmetiği taranmaz)."""
        now = now_ms if now_ms is not None else _now()
        with self._lock:
            try:
                cur = self._conn.execute(
                    "DELETE FROM diagnostic_events WHERE id IN ("
                    "SELECT id FROM diagnostic_events WHERE expires_at < ? ORDER BY expires_at LIMIT ?)",
                    (now, max(1, int(limit))))
                return cur.rowcount if cur.rowcount is not None and cur.rowcount > 0 else 0
            except sqlite3.Error:
                return 0

    def trim_diag_oldest(self, limit: int) -> int:
        """Satır kotası için en eski `limit` tanılama satırını siler (id birincil anahtar indeksi)."""
        if limit <= 0:
            return 0
        with self._lock:
            try:
                cur = self._conn.execute(
                    "DELETE FROM diagnostic_events WHERE id IN ("
                    "SELECT id FROM diagnostic_events ORDER BY id ASC LIMIT ?)", (int(limit),))
                return cur.rowcount if cur.rowcount is not None and cur.rowcount > 0 else 0
            except sqlite3.Error:
                return 0

    def clear_diag(self) -> int:
        """Tüm tanılama olaylarını siler; silinen satır sayısını döner."""
        with self._lock:
            try:
                cur = self._conn.execute("DELETE FROM diagnostic_events")
                return cur.rowcount if cur.rowcount is not None and cur.rowcount > 0 else 0
            except sqlite3.Error:
                return 0

    # --- P30: vault yazma denetim izi ---

    def add_vault_write(self, path: str, prev_sha: str, new_sha: str, actor: str, action: str,
                        ts: int | None = None) -> None:
        """İçerik yok: yalnız yol, önceki/yeni sha256, kim, ne."""
        self._exec("INSERT INTO vault_writes(ts, path, prev_sha256, new_sha256, actor, action) VALUES (?,?,?,?,?,?)",
                   (ts if ts is not None else _now(), path, prev_sha, new_sha, actor[:64], action[:200]))

    def list_vault_writes(self, limit: int = 50) -> list[tuple]:
        return self._exec("SELECT ts, path, prev_sha256, new_sha256, actor, action FROM vault_writes "
                          "ORDER BY id DESC LIMIT ?", (limit,))

    # --- P30 denetim: gizli oturum işaretleri ---

    def add_hidden_mark(self, kind: str, ident: str) -> None:
        ident = ident[:128]
        with self._lock:
            self._hidden_pending.setdefault(kind, set()).add(ident)  # yazılana dek bellekte: hiç görünmez kalmasın
        self._write_hidden(lambda: self._store_mark(kind, ident))

    def hidden_marks(self, kind: str) -> set[str]:
        with self._lock:  # tek kilit: yeniden deneme iki okuma arasında işareti DB'ye taşıyıp gözden kaçıramaz
            rows = self._exec("SELECT id FROM hidden_marks WHERE kind = ?", (kind,))
            return {r[0] for r in rows} | self._hidden_pending.get(kind, set())

    def set_hidden_window(self, tid: str, dirname: str, since: float, until: float | None) -> None:
        tid = tid[:128]
        with self._lock:
            self._window_pending[tid] = (dirname, since, until)  # son değer geçerli; eskisi yeniyi ezemez
        self._write_hidden(lambda: self._store_window(tid))

    def _store_mark(self, kind: str, ident: str) -> None:
        with self._lock:
            self._exec("INSERT OR IGNORE INTO hidden_marks(kind, id, ts) VALUES (?,?,?)", (kind, ident, _now()))
            self._hidden_pending[kind].discard(ident)

    def _store_window(self, tid: str) -> None:
        with self._lock:
            win = self._window_pending.get(tid)
            if win is None:
                return
            self._exec("INSERT INTO hidden_windows(terminal_id, dir, since, until) VALUES (?,?,?,?) ON CONFLICT"
                       "(terminal_id) DO UPDATE SET until = excluded.until", (tid, *win))
            del self._window_pending[tid]

    def _write_hidden(self, store: Callable[[], None]) -> None:
        for attempt in range(3):  # gizlilik kaydı kilit yüzünden düşmesin
            try:
                return store()
            except sqlite3.OperationalError:
                if attempt == 2:
                    self._start_hidden_retry()
                    raise

    def _flush_hidden(self) -> bool:
        """Bekleyen gizlilik kayıtlarını yazar; ilk hatada bırakır. True: bekleyen kalmadı."""
        with self._lock:
            marks = [(k, i) for k, ids in self._hidden_pending.items() for i in ids]
            windows = list(self._window_pending)
        try:
            for kind, ident in marks:
                self._store_mark(kind, ident)
            for tid in windows:
                self._store_window(tid)
        except sqlite3.Error:
            return False
        return True

    def _start_hidden_retry(self) -> None:
        with self._lock:
            if self._hidden_retry_thread is not None or self._hidden_retry_stop.is_set():
                return
            self._hidden_retry_thread = threading.Thread(
                target=self._retry_hidden, name="hidden-mark-retry", daemon=True)
            self._hidden_retry_thread.start()

    def _retry_hidden(self) -> None:
        while not self._hidden_retry_stop.wait(HIDDEN_MARK_RETRY_S):
            self._flush_hidden()
            with self._lock:
                if not any(self._hidden_pending.values()) and not self._window_pending:
                    self._hidden_retry_thread = None  # kilit altında: yeni kayıt yeni iş parçacığı başlatır
                    return

    # --- P32: terminal kaydı üst verisi (ham çıktı dosyalarda) ---

    def upsert_terminal_log(self, tid: str, project_id: str | None, profile: str, cwd: str, title: str,
                            started_ms: int) -> None:
        self._exec("INSERT INTO terminal_logs(terminal_id, project_id, profile, cwd, title, started_ms) "
                   "VALUES (?,?,?,?,?,?) ON CONFLICT(terminal_id) DO UPDATE SET title = excluded.title",
                   (tid[:64], project_id, profile, cwd, title[:200], started_ms))

    def delete_terminal_log(self, tid: str) -> None:
        self._exec("DELETE FROM terminal_logs WHERE terminal_id = ?", (tid[:64],))

    def terminal_logs(self) -> list[tuple]:
        return self._exec("SELECT terminal_id, project_id, profile, cwd, title, started_ms FROM terminal_logs "
                          "ORDER BY started_ms DESC")

    # --- etkinlik ---

    def add_activity(self, kind: str, *, project_id: str | None = None, terminal_id: str | None = None,
                     session_id: str | None = None, state_after: str | None = None,
                     detail: dict[str, Any] | None = None, ts: int | None = None) -> p.ActivityItem:
        """Etkinlik ekler ve `on_activity` ile yayınlar. `detail` yalnız üst veri (prompt metni değil)."""
        item = p.ActivityItem.model_validate({
            "id": uuid.uuid4().hex, "ts": ts if ts is not None else _now(), "project_id": project_id,
            "terminal_id": terminal_id, "session_id": session_id, "kind": kind,
            "state_after": state_after, "detail": detail or {}})
        self._exec("INSERT INTO activity_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            item.id, item.ts, item.project_id, item.terminal_id, item.session_id, item.kind,
            item.state_after, json.dumps(item.detail)), quiet=True)
        if item.ts - self._last_prune > PRUNE_EVERY_MS:
            self.prune()
        if self.on_activity is not None:
            self.on_activity(item)
        return item

    def list_activity(self, project_id: str | None, before: int | None, limit: int) -> list[p.ActivityItem]:
        rows = self._exec(
            "SELECT id, ts, project_id, terminal_id, session_id, kind, state_after, detail_json "
            "FROM activity_events WHERE (?1 IS NULL OR project_id = ?1) AND (?2 IS NULL OR ts < ?2) "
            "ORDER BY ts DESC, rowid DESC LIMIT ?3", (project_id, before, limit))
        return [p.ActivityItem.model_validate({
            "id": r[0], "ts": r[1], "project_id": r[2], "terminal_id": r[3], "session_id": r[4],
            "kind": r[5], "state_after": r[6], "detail": json.loads(r[7])}) for r in rows]

    def prune(self, now: int | None = None) -> int:
        """30 günden eski etkinlikleri siler; silinen sayıyı döner."""
        now = now if now is not None else _now()
        self._last_prune = now
        with self._lock:
            before = self._conn.total_changes
            self._exec("DELETE FROM activity_events WHERE ts < ?", (now - RETENTION_MS,), quiet=True)
            return self._conn.total_changes - before

    # --- terminal geçmişi (P5 bu işlevleri çağırır) ---

    def open_run(self, launch_id: str, profile: str, cwd: str, *, project_id: str | None = None,
                 started_at: int | None = None) -> None:
        """Terminal çalışması açıldı. Aynı launch_id ikinci kez eklenmez."""
        self._exec("INSERT OR IGNORE INTO terminal_runs (id, launch_id, project_id, profile, cwd, started_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)",
                   (uuid.uuid4().hex, launch_id, project_id, profile, cwd,
                    started_at if started_at is not None else _now()), quiet=True)

    def close_run(self, launch_id: str, exit_code: int | None, ended_at: int | None = None) -> None:
        self._exec("UPDATE terminal_runs SET ended_at = ?, exit_code = ? WHERE launch_id = ? AND ended_at IS NULL",
                   (ended_at if ended_at is not None else _now(), exit_code, launch_id), quiet=True)

    def set_run_session(self, launch_id: str, session_id: str) -> None:
        with self._lock:
            if session_id in self._hidden_pending.get("session", set()):
                return  # gizlilik işareti daha yazılamadı: oturum görünür terminalinki sanılmasın
        self._exec("UPDATE terminal_runs SET last_session_id = ? WHERE launch_id = ?", (session_id, launch_id), quiet=True)

    def _close_orphans(self) -> None:
        """Daemon çökmüşse açık kalan çalışmaları kapatır (çıkış kodu bilinmiyor)."""
        self._exec("UPDATE terminal_runs SET ended_at = ? WHERE ended_at IS NULL", (_now(),), quiet=True)

    def _close_hidden_windows(self) -> None:
        """Çökme/ani kapanışta açık kalan gizli pencereleri kapatır; aksi hâlde o klasörde sonradan doğan tüm
        oturumlar kalıcı karantinada kalırdı."""
        self._exec("UPDATE hidden_windows SET until = ? WHERE until IS NULL", (time.time(),), quiet=True)

    # --- P27: oturum düzeni anlık görüntüsü ---

    def save_layout(self, slot: str, saved_at: int, clean: bool, terminals_json: str, layout_json: str | None) -> None:
        self._exec("INSERT INTO session_layouts (slot, saved_at, clean, terminals_json, layout_json) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT(slot) DO UPDATE SET saved_at = excluded.saved_at, clean = excluded.clean, "
                   "terminals_json = excluded.terminals_json, layout_json = excluded.layout_json",
                   (slot, saved_at, int(clean), terminals_json, layout_json), quiet=True)

    def get_layout(self, slot: str) -> tuple[int, bool, str, str | None] | None:
        rows = self._exec("SELECT saved_at, clean, terminals_json, layout_json FROM session_layouts WHERE slot = ?",
                          (slot,), quiet=True)
        return (rows[0][0], bool(rows[0][1]), rows[0][2], rows[0][3]) if rows else None

    def delete_layout(self, slot: str) -> None:
        self._exec("DELETE FROM session_layouts WHERE slot = ?", (slot,), quiet=True)

    def promote_layout(self) -> None:
        """Açılış: önceki çalışmanın son anlık görüntüsü (varsa) geri yükleme önerisi olur. Yanıtlanmamış eski önerinin
        sekmeleri bir açılış daha taşınır (`carried`); yoksa tek terminal açıp yeniden başlatan kullanıcı ötekileri yitirirdi."""
        with self._lock:
            current = self.get_layout("current")
            if current is None:
                return
            pending = self.get_layout("pending")
            if pending is not None:
                saved_at, clean, tjson, ljson = current
                items = _layout_items(tjson)
                seen = {x.get("session_id") for x in items} - {None} | {x.get("key") for x in items}
                old = [{**x, "carried": True} for x in _layout_items(pending[2])
                       if not x.get("carried") and x.get("key") not in seen and x.get("session_id") not in seen]
                if items and old:
                    self.save_layout("current", saved_at, clean, json.dumps((items + old)[:LAYOUT_MAX]), ljson)
            self.delete_layout("pending")
            self._exec("UPDATE session_layouts SET slot = 'pending' WHERE slot = 'current'", quiet=True)


def _layout_items(raw: str) -> list[dict[str, Any]]:
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    return [x for x in items if isinstance(x, dict) and isinstance(x.get("key"), str) and isinstance(x.get("profile"), str)] \
        if isinstance(items, list) else []
