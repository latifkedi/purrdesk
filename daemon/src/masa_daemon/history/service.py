"""P29: geçmiş arama/okuma komutları ve arka plan dizinleyici.

Sorgu güvenliği: kullanıcı metni FTS5 sözdizimine hiç girmez; yalnız fold()'dan geçmiş harf/rakam dizileri
çift tırnaklı önek terimi olarak (AND) kullanılır. Tırnak, NEAR, *, AND/OR, sütun adı düz metin sayılır.
"""

import asyncio
import contextlib
import functools
import hashlib
import json
import logging
import re
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from .. import protocol as p
from ..git.worktree_create import slug
from ..project_dirs import container_parts, project_matcher, worktree_main
from ..vault.gate import fold_part
from .ingest import Indexer, Root, _claude_encode, fold, in_visible_terminal, is_private, is_private_cwd, strip_marks
from .ozet import SummaryTurn, ozet_cikar

LOG = logging.getLogger("masa.history")
_UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
SCAN_INTERVAL_S = 60.0
FIRST_DELAY_S = 3.0
CONTINUE_SCAN_S = 15.0  # az önce biten oturum sürdürülürken dizinin yetişmesi için en uzun bekleme
DETAIL_TURNS = 2000  # oturum penceresinde gösterilen son tur sayısı
MAX_TERMS = 12
MAX_TERM_LEN = 64
SNIP_RADIUS = 70
_TERM = re.compile(r"[^\W_]+", re.UNICODE)


def terms_of(query: str) -> list[str]:
    """Sorgudan güvenli terimler (katlanmış, işaretsiz, tekrarsız)."""
    out: list[str] = []
    for t in _TERM.findall(strip_marks(fold(query))):
        t = t[:MAX_TERM_LEN]
        if t and t not in out:
            out.append(t)
    return out[:MAX_TERMS]


def fts_query(terms: list[str]) -> str:
    return " ".join(f'"{t}"*' for t in terms)


def _keyed(text: str) -> tuple[str, list[int]]:
    """Metnin katlanmış+işaretsiz biçimi ve her karakterinin özgün metindeki konumu."""
    chars: list[str] = []
    index: list[int] = []
    for i, c in enumerate(text):
        k = strip_marks(fold(c))
        chars.append(k)
        index.extend([i] * len(k))
    return "".join(chars), index


def snippet(text: str, terms: list[str], radius: int = SNIP_RADIUS) -> list[p.HistorySnip]:
    """Özgün metinden terimlerin ilk geçtiği yer çevresinde vurgulu parçalar."""
    text = " ".join(text.split())
    if not text:
        return []
    keyed, index = _keyed(text)
    spans: list[tuple[int, int]] = []
    for t in terms:
        for m in re.finditer(r"(?<!\w)" + re.escape(t) + r"\w*", keyed):
            a, b = index[m.start()], index[m.end() - 1] + 1
            spans.append((a, b))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    if not merged:
        return [p.HistorySnip(text=text[: radius * 2] + ("…" if len(text) > radius * 2 else ""), hit=False)]
    lo = max(0, merged[0][0] - radius)
    hi = min(len(text), merged[0][1] + radius * 2)
    parts: list[p.HistorySnip] = []
    pos = lo
    if lo > 0:
        parts.append(p.HistorySnip(text="…", hit=False))
    for a, b in merged:
        if a >= hi:
            break
        if a > pos:
            parts.append(p.HistorySnip(text=text[pos:a], hit=False))
        parts.append(p.HistorySnip(text=text[max(a, pos):min(b, hi)], hit=True))
        pos = min(b, hi)
    if pos < hi:
        parts.append(p.HistorySnip(text=text[pos:hi], hit=False))
    if hi < len(text):
        parts.append(p.HistorySnip(text="…", hit=False))
    return parts


def _summary(row: tuple, summary: p.SessionSummary | None = None) -> p.HistorySessionSummary:
    sid, provider, account, project, title, turns, ctx, started, ended = row
    return p.HistorySessionSummary(id=sid, provider=provider, account=account, project=project, title=title,
                                   turns=max(0, turns or 0), last_ctx_tokens=ctx if ctx and ctx > 0 else None,
                                   started=started if started and started > 0 else None,
                                   ended=ended if ended and ended > 0 else None, summary=summary)


_SUMMARY_COLS = "id, provider, account, project, title, turns, last_ctx_tokens, started, ended"
_SUMMARY_ROW_COLS = ("session_id, goal, done_json, files_json, open_decision, next_step, "
                     "source_turns, source_sig, generated_at")


def _source_sig(rows: list[tuple]) -> str:
    """Kaynak turların değişim imzası (yalnız içerikten; gizli/özel veri dışarı çıkmaz)."""
    blob = json.dumps(rows, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()


MAX_FILTER_CACHE = 4096
FILTER_CACHE_TTL_S = 5.0  # junction yeniden hedeflenince klasör kararı en çok 5 sn içinde yenilenir


@functools.lru_cache(maxsize=1024)
def _fold_proj_cached(project: str) -> str:
    return fold_part(project)


def _norm_dir(pth: str | Path) -> str:
    s = os.path.normcase(os.path.normpath(str(pth)))
    return s if (len(s) <= 3 and s.endswith((os.sep, "/"))) else s.rstrip("\\/")


def _parent_dir_and_name(path: str) -> tuple[str, str]:
    p_str = path.rstrip("\\/")
    i = max(p_str.rfind("\\"), p_str.rfind("/"))
    if i <= 0:
        return "", ""
    parent = p_str[:i]
    j = max(parent.rfind("\\"), parent.rfind("/"))
    name = parent[j + 1:] if j >= 0 else parent
    return parent, name.casefold()


def _expand_dir_targets(folders: Iterable[Path]) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    targets: list[str] = []
    seen_t: set[str] = set()
    encs: list[str] = []
    seen_e: set[str] = set()
    for hf in folders:
        nf = _norm_dir(hf)
        if nf not in seen_t:
            seen_t.add(nf)
            targets.append(nf)
        try:
            nr = _norm_dir(os.path.realpath(hf))
            if nr not in seen_t:
                seen_t.add(nr)
                targets.append(nr)
        except (OSError, ValueError):
            pass
        enc = _claude_encode(str(hf))
        if enc and enc not in seen_e:
            seen_e.add(enc)
            encs.append(enc)
    with_sep = tuple(f if f.endswith((os.sep, "/")) else f + os.sep for f in targets)
    return tuple(targets), with_sep, tuple(encs)


def _matches_targets(norm_c: str, targets: tuple[str, ...], with_sep: tuple[str, ...]) -> bool:
    for f, f_sep in zip(targets, with_sep):
        if norm_c == f or norm_c.startswith(f_sep):
            return True
    return False


def _visible_exact_targets(folder: Path) -> tuple[str, ...]:
    """Kısıtlı modda görünür kart klasörünün normalleştirilmiş gerçek yolu (yalnız tam eşitlik, alt klasör yok)."""
    try:
        real_f = os.path.realpath(folder)
    except (OSError, ValueError):
        return ()
    return (_norm_dir(real_f),)


@dataclass(frozen=True)
class _FilterSnap:
    epoch: tuple
    hidden_targets: tuple[str, ...]
    hidden_with_sep: tuple[str, ...]
    hidden_encs: tuple[str, ...]
    hidden_projs: frozenset[str]
    visible_by_proj: dict[str, tuple[str, ...]]
    restricted: bool


_FAIL_CLOSED_SNAP = _FilterSnap(
    epoch=("fail_closed",),
    hidden_targets=(),
    hidden_with_sep=(),
    hidden_encs=(),
    hidden_projs=frozenset(),
    visible_by_proj={},
    restricted=True,
)


class HistoryStore:
    """Okuma tarafı: kendi bağlantısı (WAL, eşzamanlı okuma). Gizli/E4 kart klasörleri ve kısıtlı mod sorgu anında
    tek süzgeçten geçer; karar benzersiz klasör başına sınırlı ve süreli önbellekte tutulur."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        filter_snapshot: Callable[[], Any] | None = None,
        hidden_folders: Callable[[], Iterable[Path]] | None = None,
        hidden_projects: Callable[[], Iterable[str]] | None = None,
        visible_folders: Callable[[], dict[str, Path]] | None = None,
        restricted: Callable[[], bool] | bool = False,
        vault_name: str = "",
        clock: Callable[[], float] = time.monotonic,
        cache_ttl_s: float = FILTER_CACHE_TTL_S,
        vault_root: Path | str | None = None,
    ) -> None:
        self.conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA busy_timeout=10000")
        self.lock = threading.Lock()
        self._filter_lock = threading.Lock()
        self._filter_snapshot_fn = filter_snapshot
        self._hidden_folders = hidden_folders
        self._hidden_projects = hidden_projects
        self._visible_folders = visible_folders
        self._restricted = restricted
        self._vault_name = vault_name
        self._vault_root = vault_root
        self._clock = clock
        self._cache_ttl_s = max(0.0, min(float(cache_ttl_s), FILTER_CACHE_TTL_S))
        self._cache_epoch: tuple | None = None
        self._hidden_dir_cache: dict[tuple[str | None, str], tuple[bool, float]] = {}
        self._visible_dir_cache: dict[tuple[str, str], tuple[bool, float]] = {}

    def _fold_proj(self, project: str) -> str:
        return _fold_proj_cached(project)

    def _hidden_snapshot(self) -> _FilterSnap:
        """Fail-closed: süzgeç sağlayıcısı hata verirse boş izin listeli kısıtlı mod döner."""
        try:
            if self._filter_snapshot_fn is not None:
                raw_snap = self._filter_snapshot_fn()
                folders = tuple(raw_snap.hidden_folders)
                projs = frozenset(fold_part(x) for x in raw_snap.hidden_projects)
                vis_map = dict(raw_snap.visible_folders)
                restricted = bool(raw_snap.restricted)
            else:
                folders = tuple(self._hidden_folders()) if self._hidden_folders is not None else ()
                projs = (
                    frozenset(fold_part(x) for x in self._hidden_projects())
                    if self._hidden_projects is not None
                    else frozenset()
                )
                vis_map = dict(self._visible_folders()) if self._visible_folders is not None else {}
                restricted = bool(self._restricted() if callable(self._restricted) else self._restricted)

            h_targets, h_sep, h_encs = _expand_dir_targets(folders)
            vis_by_proj: dict[str, tuple[str, ...]] = {}
            vis_epoch_items: list[tuple[str, tuple[str, ...]]] = []
            if restricted and vis_map:
                for pid, vf in sorted(vis_map.items()):
                    vt = _visible_exact_targets(vf)
                    if not vt:
                        continue
                    k = fold_part(pid)
                    vis_by_proj[k] = vt
                    vis_epoch_items.append((k, vt))
            epoch = (h_targets, h_encs, projs, tuple(vis_epoch_items), restricted)
            snap = _FilterSnap(
                epoch=epoch,
                hidden_targets=h_targets,
                hidden_with_sep=h_sep,
                hidden_encs=h_encs,
                hidden_projs=projs,
                visible_by_proj=vis_by_proj,
                restricted=restricted,
            )
            with self._filter_lock:
                if self._cache_epoch != epoch:
                    self._hidden_dir_cache.clear()
                    self._visible_dir_cache.clear()
                    self._cache_epoch = epoch
            return snap
        except Exception:  # noqa: BLE001
            LOG.warning("geçmiş: gizli kart süzgeci alınamadı (kısıtlı mod / fail-closed)")
            with self._filter_lock:
                if self._cache_epoch != _FAIL_CLOSED_SNAP.epoch:
                    self._hidden_dir_cache.clear()
                    self._visible_dir_cache.clear()
                    self._cache_epoch = _FAIL_CLOSED_SNAP.epoch
            return _FAIL_CLOSED_SNAP

    def _dir_is_hidden(self, cwd: str | None, transcript_path: str | None, snap: _FilterSnap) -> bool:
        tp_parent, tp_name = _parent_dir_and_name(transcript_path) if transcript_path else ("", "")
        key = (cwd, tp_parent)
        now = self._clock()
        with self._filter_lock:
            if self._cache_epoch == snap.epoch:
                entry = self._hidden_dir_cache.get(key)
                if entry is not None:
                    val, exp = entry
                    if now < exp:
                        return val
                    self._hidden_dir_cache.pop(key, None)

        hidden = False
        nc = _norm_dir(cwd) if cwd else ""
        if nc:
            if snap.hidden_targets and _matches_targets(nc, snap.hidden_targets, snap.hidden_with_sep):
                hidden = True
            elif is_private(cwd, self._vault_name):
                hidden = True
        if not hidden and tp_parent:
            if is_private(tp_name, self._vault_name) or is_private(tp_parent, self._vault_name):
                hidden = True
            elif not cwd and snap.hidden_encs:
                for enc in snap.hidden_encs:
                    if tp_name == enc or tp_name.startswith(enc + "-"):
                        hidden = True
                        break
        if not hidden and cwd and (snap.hidden_targets or snap.hidden_projs):
            # Gizli projenin klasör dışındaki worktree'si de gizlidir.
            main = worktree_main(cwd)
            own = container_parts(cwd)
            if main and snap.hidden_targets and _matches_targets(_norm_dir(main), snap.hidden_targets, snap.hidden_with_sep):
                hidden = True
            elif not main and own and own[1] in snap.hidden_projs and own[1] == slug(own[1]):
                # Klasör silinmiş: yalnız adı proje kimliğiyle birebir aynı kapsayıcı (benzer adlı görünür proje gizlenmesin)
                hidden = True
        if not hidden and cwd:
            try:
                real_cwd = os.path.realpath(cwd)
                nrc = _norm_dir(real_cwd)
                if nrc != nc:
                    if is_private(real_cwd, self._vault_name):
                        hidden = True
                    elif snap.hidden_targets and _matches_targets(nrc, snap.hidden_targets, snap.hidden_with_sep):
                        hidden = True
            except (OSError, ValueError):
                pass

        with self._filter_lock:
            if self._cache_epoch == snap.epoch:
                if len(self._hidden_dir_cache) >= MAX_FILTER_CACHE:
                    self._hidden_dir_cache.clear()
                self._hidden_dir_cache[key] = (hidden, now + self._cache_ttl_s)
        return hidden

    def _dir_in_visible_project(self, pf: str, cwd: str, snap: _FilterSnap) -> bool:
        key = (pf, cwd)
        now = self._clock()
        with self._filter_lock:
            if self._cache_epoch == snap.epoch:
                entry = self._visible_dir_cache.get(key)
                if entry is not None:
                    val, exp = entry
                    if now < exp:
                        return val
                    self._visible_dir_cache.pop(key, None)

        vt = snap.visible_by_proj.get(pf)
        if not vt:
            ok = False
        else:
            try:
                nrc = _norm_dir(os.path.realpath(cwd))
            except (OSError, ValueError):
                ok = False
            else:
                ok = nrc in vt

        with self._filter_lock:
            if self._cache_epoch == snap.epoch:
                if len(self._visible_dir_cache) >= MAX_FILTER_CACHE:
                    self._visible_dir_cache.clear()
                self._visible_dir_cache[key] = (ok, now + self._cache_ttl_s)
        return ok

    def _is_hidden_row(
        self,
        project: str | None,
        cwd: str | None,
        transcript_path: str | None,
        snap: _FilterSnap,
    ) -> bool:
        pf = self._fold_proj(project) if project else ""
        if pf and pf in snap.hidden_projs:
            return True
        if self._dir_is_hidden(cwd, transcript_path, snap):
            return True
        if snap.restricted:
            # Kısıtlı mod (fail-closed): yalnız GÖRÜNÜR kartın klasörüne ait oturumlar; project=None/sahipsiz/eşleşmeyen dönmez
            if not pf or not cwd:
                return True
            return not self._dir_in_visible_project(pf, cwd, snap)
        return False

    def close(self) -> None:
        self.conn.close()

    @staticmethod
    def _stored_summary(row: tuple) -> p.SessionSummary | None:
        try:
            done, files = json.loads(row[2]), json.loads(row[3])
            if not isinstance(done, list) or not isinstance(files, list):
                return None
            return p.SessionSummary(
                session_id=row[0], goal=row[1] or "", done=[str(x) for x in done], files=[str(x) for x in files],
                open_decision=row[4] or "", next_step=row[5] or "",
                turn_count=max(0, int(row[6] or 0)), generated_at=max(0, int(row[8] or 0)))
        except Exception:  # noqa: BLE001 - bozuk özet satırı yok sayılır, kaynaktan yeniden üretilir
            return None

    def _summary_source(self, sid: str, snap: _FilterSnap) -> tuple[Any, list[tuple], str, Any] | None:
        """Özet kaynağını yazma kilidi almadan okur. (satır, turlar, imza, saklı özet)."""
        with self.lock:
            try:
                r = self.conn.execute(
                    f"SELECT {_SUMMARY_COLS}, transcript_path, cwd FROM sessions WHERE id=? AND hidden=0",
                    (sid,)).fetchone()
                if r is None or self._is_hidden_row(r[3], r[10], r[9], snap):
                    return None
                cwd = r[10]
                if cwd and (is_private(cwd, self._vault_name) or is_private_cwd(cwd, self._vault_name)):
                    return None
                rows = self.conn.execute(
                    "SELECT seq, prompt, tools_json, files_json, reply_head FROM turns"
                    " WHERE session_id=? ORDER BY seq LIMIT 2000", (sid,)).fetchall()
                sig = _source_sig(rows)
                try:
                    stored = self.conn.execute(
                        f"SELECT {_SUMMARY_ROW_COLS} FROM session_summaries WHERE session_id=?", (sid,)).fetchone()
                except sqlite3.OperationalError:
                    stored = None
                return r, rows, sig, stored
            except sqlite3.OperationalError:
                return None

    def _summary_write(self, sid: str, snap: _FilterSnap, ozet: Any, turn_count: int, sig: str,
                       now: int) -> bool:
        """Kısa yazma işlemi: gizlilik kararını kilit altında yeniden denetler ve özeti saklar."""
        with self.lock:
            try:
                self.conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error:
                return False
            try:
                r = self.conn.execute(
                    f"SELECT {_SUMMARY_COLS}, transcript_path, cwd FROM sessions WHERE id=? AND hidden=0",
                    (sid,)).fetchone()
                if r is None or self._is_hidden_row(r[3], r[10], r[9], snap):
                    self.conn.execute("ROLLBACK")
                    return False
                cwd = r[10]
                if cwd and (is_private(cwd, self._vault_name) or is_private_cwd(cwd, self._vault_name)):
                    self.conn.execute("ROLLBACK")
                    return False
                self.conn.execute(
                    "INSERT INTO session_summaries(session_id, goal, done_json, files_json, open_decision,"
                    " next_step, source_turns, source_sig, generated_at) VALUES (?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(session_id) DO UPDATE SET goal=excluded.goal, done_json=excluded.done_json,"
                    " files_json=excluded.files_json, open_decision=excluded.open_decision,"
                    " next_step=excluded.next_step, source_turns=excluded.source_turns,"
                    " source_sig=excluded.source_sig, generated_at=excluded.generated_at",
                    (sid, ozet.goal, json.dumps(list(ozet.done), ensure_ascii=False),
                     json.dumps(list(ozet.files), ensure_ascii=False), ozet.open_decision, ozet.next_step,
                     turn_count, sig, now))
                self.conn.execute("COMMIT")
                return True
            except sqlite3.OperationalError:
                with contextlib.suppress(sqlite3.Error):
                    self.conn.execute("ROLLBACK")
                return False
            except BaseException:
                with contextlib.suppress(sqlite3.Error):
                    self.conn.execute("ROLLBACK")
                raise

    def _summarize_sid(self, sid: str, *, force: bool) -> p.SessionSummary | None:
        """Görünür oturumun deterministik özetini üretir/saklar. Gizli, özel ya da filtresiz erişilemeyen oturumda
        None döner (fail-closed); üretim hatasında istisna yükselir ve özet SAKLANMAZ."""
        snap = self._hidden_snapshot()
        if snap.restricted and not snap.visible_by_proj:
            return None
        got = self._summary_source(sid, snap)
        if got is None:
            return None
        r, rows, sig, stored = got
        if not force and stored is not None and stored[7] == sig:
            parsed = self._stored_summary(stored)
            if parsed is not None:
                return parsed
        turns: list[SummaryTurn] = []
        for _seq, prompt, tools_raw, files_raw, reply in rows:
            try:
                tools_list = json.loads(tools_raw)
                files_list = json.loads(files_raw)
            except (TypeError, ValueError):
                raise ValueError("bozuk tur JSON") from None
            if not isinstance(tools_list, list) or not isinstance(files_list, list):
                raise ValueError("bozuk tur listesi")
            turns.append(SummaryTurn(
                prompt=prompt if isinstance(prompt, str) else "",
                tools=tuple(x for x in tools_list if isinstance(x, str)),
                files=tuple(x for x in files_list if isinstance(x, str)),
                reply_head=reply if isinstance(reply, str) else ""))
        # CPU ağırlıklı özet hesabı yazma kilidi dışında
        ozet = ozet_cikar(turns, title=r[4] or "", vault_name=self._vault_name,
                          vault_root=self._vault_root)
        now = int(time.time() * 1000)
        if not self._summary_write(sid, snap, ozet, len(turns), sig, now):
            return None
        return p.SessionSummary(
            session_id=sid, goal=ozet.goal, done=list(ozet.done), files=list(ozet.files),
            open_decision=ozet.open_decision, next_step=ozet.next_step,
            turn_count=len(turns), generated_at=now)

    def summarize(self, sid: str) -> p.SessionSummary | None:
        """`session.summarize`: özeti her zaman yeniden üretir ve saklar."""
        return self._summarize_sid(sid, force=True)

    def summary_get(self, sid: str) -> p.SessionSummary | None:
        """`session.summary.get`: saklı özet güncelse döner; yoksa/eskiyse üretir ve saklar."""
        return self._summarize_sid(sid, force=False)

    def _summary_or_none(self, sid: str) -> p.SessionSummary | None:
        try:
            return self._summarize_sid(sid, force=False)
        except Exception as e:  # noqa: BLE001 - yardımcı alan; listeyi/oturumu bozmaz
            LOG.warning("özet: alınamadı (%s)", type(e).__name__)
            return None

    def hide(self, sid: str) -> None:
        """P30 (K21): oturum gizli olur: turları (ve tetikleyiciyle FTS kayıtları) silinir, başlık/klasör boşalır;
        dizinleyici bayraklı oturumu bir daha yazmaz. Kayıt yoksa yer tutucu bayrak satırı eklenir."""
        sid = sid.lower()
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT INTO sessions(id, transcript_path, hidden) VALUES (?, '', 1) ON CONFLICT(id) DO UPDATE"
                    " SET hidden=1, title=NULL, turns=0", (sid,))
                self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
                with contextlib.suppress(sqlite3.OperationalError):
                    self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def hide_window(self, cwd: str, since_ms: int) -> int:
        """P30 denetim: hook gelmeyen gizli terminal. Bu klasörde `since_ms`'den (2 sn payla) sonra başlayan, dizine
        girmiş oturumların hepsi gizlenir (turlar silinir). Gizlenen sayıyı döner."""
        want = os.path.normcase(os.path.normpath(cwd))
        with self.lock:
            rows = self.conn.execute("SELECT id, cwd FROM sessions WHERE hidden=0 AND cwd IS NOT NULL AND started>=?",
                                     (since_ms - 2000,)).fetchall()
            ids = [sid for sid, c in rows if os.path.normcase(os.path.normpath(c)) == want
                   and not in_visible_terminal(self.conn, sid)]  # görünür terminalin konuşması kalır
        for sid in ids:
            self.hide(sid)
        return len(ids)

    def search(self, params: p.HistorySearchParams, indexing: bool = False) -> p.HistorySearchResult:
        terms = terms_of(params.query)
        if not terms:
            return p.HistorySearchResult(hits=[], more=False, indexing=indexing)
        snap = self._hidden_snapshot()
        if params.project:
            pf_req = self._fold_proj(params.project)
            if pf_req in snap.hidden_projs or (snap.restricted and pf_req not in snap.visible_by_proj):
                return p.HistorySearchResult(hits=[], more=False, indexing=indexing)
        if snap.restricted and not snap.visible_by_proj:
            return p.HistorySearchResult(hits=[], more=False, indexing=indexing)
        where = ["turns_fts MATCH ?", "s.hidden = 0"]
        args: list[Any] = [fts_query(terms)]
        if snap.restricted:
            where.append("s.project IS NOT NULL")
        if params.project:
            where.append("s.project = ?")
            args.append(params.project)
        if params.provider:
            where.append("s.provider = ?")
            args.append(params.provider)
        if params.since is not None:
            where.append("COALESCE(t.ts, s.started, 0) >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("COALESCE(t.ts, s.started, 0) <= ?")
            args.append(params.until)
        sql = ("SELECT t.session_id, t.seq, t.ts, t.prompt, t.reply_head, t.files_json, s.title, s.project,"
               " s.account, s.provider, s.cwd, s.transcript_path FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid"
               " JOIN sessions s ON s.id = t.session_id WHERE " + " AND ".join(where)
               + " ORDER BY bm25(turns_fts), t.ts DESC")
        visible_rows: list[tuple] = []
        need = params.limit + 1
        skipped = 0
        with self.lock:
            try:
                cur = self.conn.execute(sql, args)
                try:
                    for row in cur:
                        if self._is_hidden_row(row[7], row[10], row[11], snap):
                            continue
                        if skipped < params.offset:
                            skipped += 1
                            continue
                        visible_rows.append(row[:10])
                        if len(visible_rows) >= need:
                            break
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:  # tablo yok (güvenli kip) ya da beklenmeyen sorgu hatası
                LOG.warning("geçmiş araması başarısız (%s)", e)
                visible_rows = []
        hits = []
        for sid, seq, ts, prompt, reply, files, title, project, account, provider in visible_rows[: params.limit]:
            text = prompt if any(t in strip_marks(fold(prompt)) for t in terms) else (
                reply if any(t in strip_marks(fold(reply)) for t in terms) else prompt or reply or files)
            hits.append(p.HistoryHit(session_id=sid, seq=seq, ts=ts if ts and ts > 0 else None, title=title,
                                     project=project, account=account, provider=provider,
                                     snippet=snippet(text, terms)))
        return p.HistorySearchResult(hits=hits, more=len(visible_rows) > params.limit, indexing=indexing)

    def sessions(self, params: p.HistorySessionsParams, indexing: bool = False) -> p.HistorySessionList:
        snap = self._hidden_snapshot()
        if params.project:
            pf_req = self._fold_proj(params.project)
            if pf_req in snap.hidden_projs or (snap.restricted and pf_req not in snap.visible_by_proj):
                return p.HistorySessionList(sessions=[], more=False, indexing=indexing)
        if snap.restricted and not snap.visible_by_proj:
            return p.HistorySessionList(sessions=[], more=False, indexing=indexing)
        where, args = ["hidden = 0", "turns > 0"], []
        if snap.restricted:
            where.append("project IS NOT NULL")
        if params.project:
            where.append("project = ?")
            args.append(params.project)
        if params.provider:
            where.append("provider = ?")
            args.append(params.provider)
        sql = (f"SELECT {_SUMMARY_COLS}, cwd, transcript_path FROM sessions WHERE " + " AND ".join(where)
               + " ORDER BY COALESCE(ended, started, 0) DESC")
        visible_rows: list[tuple] = []
        need = params.limit + 1
        skipped = 0
        with self.lock:
            try:
                cur = self.conn.execute(sql, args)
                try:
                    for row in cur:
                        if self._is_hidden_row(row[3], row[9], row[10], snap):
                            continue
                        if skipped < params.offset:
                            skipped += 1
                            continue
                        visible_rows.append(row[:9])
                        if len(visible_rows) >= need:
                            break
                finally:
                    cur.close()
            except sqlite3.OperationalError:
                visible_rows = []
        out = [_summary(r, self._summary_or_none(r[0])) for r in visible_rows[: params.limit]]
        return p.HistorySessionList(sessions=out, more=len(visible_rows) > params.limit, indexing=indexing)

    def row(self, sid: str) -> tuple | None:
        snap = self._hidden_snapshot()
        if snap.restricted and not snap.visible_by_proj:
            return None
        with self.lock:
            try:
                r = self.conn.execute(
                    f"SELECT {_SUMMARY_COLS}, transcript_path, cwd FROM sessions WHERE id=? AND hidden=0",
                    (sid,)).fetchone()
            except sqlite3.OperationalError:
                return None
        if r is None or self._is_hidden_row(r[3], r[10], r[9], snap):
            return None
        return r

    def session(self, sid: str) -> p.HistorySessionDetail | None:
        r = self.row(sid)
        if r is None:
            return None
        with self.lock:
            rows = self.conn.execute("SELECT seq, ts, prompt, tools_json, files_json, reply_head FROM turns"
                                     " WHERE session_id=? ORDER BY seq DESC LIMIT ?", (sid, DETAIL_TURNS)).fetchall()
        turns = []
        for seq, ts, prompt, tools, files, reply in reversed(rows):  # çok uzun oturumda aranan son turlardır, ilkleri değil
            try:
                tl, fl = json.loads(tools), json.loads(files)
            except ValueError:
                tl, fl = [], []
            turns.append(p.HistoryTurn(seq=seq, ts=ts if ts and ts > 0 else None, prompt=prompt,
                                       tools=[x for x in tl if isinstance(x, str)],
                                       files=[x for x in fl if isinstance(x, str)], reply_head=reply))
        return p.HistorySessionDetail(session=_summary(r[:9], self._summary_or_none(sid)), turns=turns)


def claude_roots(cfg: Any, home: Path | None = None) -> list[Root]:
    """Tüm Claude hesaplarının ayar dizinleri + ev dizinindeki ~/.claude (hesapsız terminaller)."""
    from ..account_info import claude_config_dir

    roots: list[Root] = []
    home_acc = None
    for acc in getattr(cfg, "accounts", ()):
        if acc.tool != "claude":
            continue
        if not acc.env.get("CLAUDE_CONFIG_DIR"):
            home_acc = home_acc or acc.id
            continue
        roots.append(Root(claude_config_dir(acc, home), acc.id))
    roots.append(Root(claude_config_dir(None, home), home_acc))
    return roots


def codex_roots(cfg: Any, home: Path | None = None) -> list[Root]:
    """Tüm Codex ayar dizinleri: hesapların CODEX_HOME'u, ~/.codex ve ~/.codex* klasörleri."""
    from ..account_info import codex_home

    home_dir = home if home is not None else Path(os.environ.get("USERPROFILE") or Path.home())
    roots: list[Root] = []
    seen: dict[str, str] = {}
    home_acc: str | None = None

    def add(directory: Path, account: str | None) -> None:
        try:
            key = str(directory.resolve()).lower()
        except OSError:
            key = str(directory).lower()
        if key in seen:
            if account is not None and seen[key] is None:
                for i, r in enumerate(roots):
                    try:
                        if str(r.config_dir.resolve()).lower() == key:
                            roots[i] = Root(r.config_dir, account, "codex")
                            break
                    except OSError:
                        continue
                seen[key] = account
            return
        seen[key] = account
        roots.append(Root(directory, account, "codex"))

    for acc in getattr(cfg, "accounts", ()) or ():
        if getattr(acc, "tool", "") != "codex":
            continue
        if not (getattr(acc, "env", None) or {}).get("CODEX_HOME"):
            home_acc = home_acc or acc.id
            continue
        add(codex_home(acc, home_dir), acc.id)
    add(home_dir / ".codex", home_acc)
    try:
        candidates = sorted(home_dir.glob(".codex*"))
    except OSError:
        candidates = []
    for d in candidates:
        try:
            if d.is_dir():
                add(d, None)
        except OSError:
            continue
    return roots


def opencode_roots(cfg: Any, home: Path | None = None) -> list[Root]:
    """OpenCode veri dizinleri: ~/.local/share/opencode ve hesapların XDG_DATA_HOME/opencode dizini."""
    home_dir = home if home is not None else Path(os.environ.get("USERPROFILE") or Path.home())
    roots: list[Root] = []
    seen: set[str] = set()

    def add(data: Path, account: str | None) -> None:
        try:
            key = str(data.resolve()).lower()
        except OSError:
            key = str(data).lower()
        if key in seen:
            return
        seen.add(key)
        roots.append(Root(data, account, "opencode"))

    add(home_dir / ".local" / "share" / "opencode", None)
    for acc in getattr(cfg, "accounts", ()) or ():
        if getattr(acc, "tool", "") != "opencode":
            continue
        env = getattr(acc, "env", None) or {}
        if env.get("OPENCODE_DATA_HOME"):
            add(Path(env["OPENCODE_DATA_HOME"]) / "opencode.db", acc.id)
        elif env.get("OPENCODE_DATA_DIR"):
            add(Path(env["OPENCODE_DATA_DIR"]) / "opencode.db", acc.id)
        elif env.get("XDG_DATA_HOME"):
            add(Path(env["XDG_DATA_HOME"]) / "opencode", acc.id)
    return roots


def history_roots(cfg: Any, home: Path | None = None) -> list[Root]:
    """Geçmiş dizini kaynakları: Claude + Codex + OpenCode."""
    return [*claude_roots(cfg, home), *codex_roots(cfg, home), *opencode_roots(cfg, home)]


def kill_tree(proc: subprocess.Popen) -> None:
    """Süreci ve alt süreçlerini öldürür (Windows'ta venv python.exe gerçek yorumlayıcıyı alt süreç olarak başlatır;
    yalnız Popen.kill() yetim bırakırdı)."""
    try:
        parent = psutil.Process(proc.pid)
        victims = [*parent.children(recursive=True), parent]
    except psutil.Error:
        victims = []
    for v in victims:
        with contextlib.suppress(psutil.Error):
            v.kill()
    with contextlib.suppress(OSError):
        proc.kill()


WORKER_TIMEOUT_S = 1800.0
_BELOW_NORMAL = 0x00004000  # Windows BELOW_NORMAL_PRIORITY_CLASS
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


class HistoryService:
    def __init__(self, db_path: Path, roots: Callable[[], list[Root]], folders: Callable[[], dict[str, Path]],
                 interval: float = SCAN_INTERVAL_S, first_delay: float = FIRST_DELAY_S,
                 use_process: bool = True, vault_name: str = "",
                 filter_snapshot: Callable[[], Any] | None = None,
                 hidden_folders: Callable[[], Iterable[Path]] | None = None,
                 hidden_projects: Callable[[], Iterable[str]] | None = None,
                 restricted: Callable[[], bool] | bool = False,
                 vault_root: Path | str | None = None) -> None:
        self.vault_name = vault_name
        self.db_path, self.roots, self.folders = db_path, roots, folders
        self.project_of = project_matcher(folders)
        self.use_process = use_process
        self._proc: subprocess.Popen | None = None
        self.interval, self.first_delay = interval, first_delay
        self.store = HistoryStore(
            db_path,
            filter_snapshot=filter_snapshot,
            hidden_folders=hidden_folders,
            hidden_projects=hidden_projects,
            visible_folders=folders,
            restricted=restricted,
            vault_name=vault_name,
            vault_root=vault_root,
        )
        self.indexing = True  # ilk tarama bitene kadar
        self.on_scan: Callable[[], None] | None = None
        self._stop = threading.Event()
        self._task: asyncio.Task | None = None
        self._summary_tasks: set[asyncio.Task[None]] = set()

    def scan_once(self) -> None:
        idx = Indexer(self.db_path, self.project_of, vault_name=self.vault_name)
        try:
            stats = idx.run(self.roots(), should_stop=self._stop.is_set, pause=0.002)
            if stats.bad or stats.unknown:
                LOG.info("geçmiş: %d dosya, %d bozuk, %d bilinmeyen satır", stats.files, stats.bad, stats.unknown)
        finally:
            idx.close()

    def scan_process(self) -> None:
        """Dizinleyiciyi düşük öncelikli ayrı süreçte koşturur (GIL ve CPU daemon'dan ayrı)."""
        me = psutil.Process()
        job = json.dumps({"parent_pid": me.pid, "parent_ctime": me.create_time(), "db": str(self.db_path), "vault_name": self.vault_name, "roots": [[str(r.config_dir), r.account, r.provider] for r in self.roots()],
                          "folders": {k: str(v) for k, v in self.folders().items()}})
        flags = (_BELOW_NORMAL | _NO_WINDOW) if os.name == "nt" else 0
        src = str(Path(__file__).resolve().parents[2])
        # Daemon -I ile koşar, kullanıcının PYTHON*/PIP_* ortamı burada da işçiyi etkilemesin (allowlist); -P: cwd gölge modülü yok.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "PIP_"))}
        env.update(PYTHONPATH=src, PYTHONNOUSERSITE="1", PYTHONUTF8="1")
        t0 = time.monotonic()
        self._proc = subprocess.Popen([sys.executable, "-P", "-B", "-m", "masa_daemon.history.worker"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags, env=env)
        try:
            out, err = self._proc.communicate(job.encode("utf-8"), timeout=WORKER_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            kill_tree(self._proc)
            self._proc.communicate()
            LOG.warning("geçmiş: dizinleyici zaman aşımı", extra={"category": "history", "diag_name": "worker",
                                                                  "duration_ms": int((time.monotonic() - t0) * 1000),
                                                                  "ok": False, "error_class": "timeout"})
            return
        finally:
            code = self._proc.returncode
            self._proc = None
        dur = int((time.monotonic() - t0) * 1000)
        if code != 0:
            # Önce maskele, sonra son 300 karakteri al (sınırda bölünen sır sızmasın).
            from ..loglama import maskele  # noqa: PLC0415
            err_text = maskele(err.decode("utf-8", "replace"))
            LOG.warning("geçmiş: dizinleyici çıkış kodu %s (%d ms, %s)", code, dur,
                        err_text[-300:],
                        extra={"category": "history", "diag_name": "worker", "duration_ms": dur,
                               "ok": False, "error_class": f"rc_{code}"})
        elif out.strip():
            LOG.info("geçmiş: %s (%d ms)", out.decode("utf-8", "replace").strip()[:300], dur,
                     extra={"category": "history", "diag_name": "worker", "duration_ms": dur, "ok": True})

    async def _loop(self) -> None:
        await asyncio.sleep(self.first_delay)  # açılış UI'yı kilitlemesin
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self.scan_process if self.use_process else self.scan_once)
                if self.on_scan is not None:
                    self.on_scan()
                self.indexing = False
            except Exception as e:  # noqa: BLE001 - döngü ölmesin ama sessizce yutulmasın
                LOG.warning("geçmiş: tarama başarısız (%s)", type(e).__name__)
            await asyncio.sleep(self.interval)

    def schedule_summaries(self, sids: Iterable[str]) -> None:
        """Oturum kapandığında (terminal on_close) son turları dizinleyip özeti arka planda tazeler."""
        pending = {s.lower() for s in sids if isinstance(s, str) and s}
        if not pending or self._stop.is_set():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._summarize_closed(pending))
        self._summary_tasks.add(task)
        task.add_done_callback(self._summary_tasks.discard)

    async def _summarize_closed(self, sids: set[str]) -> None:
        if self._stop.is_set():
            return
        try:
            await asyncio.to_thread(self.scan_once)
        except Exception as e:  # noqa: BLE001
            LOG.warning("geçmiş: kapanış taraması başarısız (%s)", type(e).__name__)
        for sid in sorted(sids):
            if self._stop.is_set():
                return
            try:
                await asyncio.to_thread(self.store.summarize, sid)
            except Exception as e:  # noqa: BLE001
                LOG.warning("geçmiş: oturum özeti üretilemedi (%s)", type(e).__name__)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            kill_tree(proc)  # yarım dosya işlemi yalnız o dosyanın işlemini geri alır (imleç ilerlemez)
        for task in list(self._summary_tasks):
            task.cancel()
        if self._summary_tasks:
            await asyncio.gather(*list(self._summary_tasks), return_exceptions=True)
            self._summary_tasks.clear()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self.store.close()


def resume_target(config_dir: Path, transcript: Path, cwd: Path, sid: str) -> bool:
    """`claude --resume` oturumu açılacak klasörün projects/<cwd> dizininde arar; yoksa döküm oraya kopyalanır
    (aynı hesap içinde; var olan dosya ezilmez)."""
    from ..account_info import project_dir_name

    dst = config_dir / "projects" / project_dir_name(cwd) / f"{sid}.jsonl"
    try:
        if dst.is_file():
            return True
        if not transcript.is_file():
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(transcript, dst)
        return True
    except OSError:
        return False


def _session_worktree(terminals: Any, root: Path | None, cwd: str | None) -> str | None:
    """Oturumun çalıştığı worktree'nin kimliği: sürdürülen ajan ana klasörde değil, kendi klasöründe açılsın.
    Worktree artık yoksa ya da oturum ana klasördeyse None."""
    if root is None or not cwd:
        return None
    here, project = _norm_dir(os.path.realpath(cwd)), _norm_dir(os.path.realpath(root))
    owners = [(base, w.id) for w in terminals.list_worktrees(root) if os.path.isdir(w.path)
              and _matches_targets(here, (base := _norm_dir(os.path.realpath(w.path)),), (base + os.sep,))]
    if not owners:
        return None
    base, wid = max(owners, key=lambda o: len(o[0]))  # iç içe worktree'de en içteki
    return None if _matches_targets(project, (base,), (base + os.sep,)) else wid


def codex_resumable(codex_dir: Path, transcript: Path, sid: str) -> bool:
    """`codex resume <kimlik>` oturumu hesabın sessions klasöründe arar; arşivlenen ya da başka hesaptaki oturum açılmaz.
    Kimlik komut satırına gider (.cmd shim'i olabilir): yalnız UUID kabul edilir."""
    if not _UUID_RE.fullmatch(sid):
        return False
    try:
        return transcript.is_file() and transcript.resolve().is_relative_to((codex_dir / "sessions").resolve())
    except OSError:
        return False


def setup_history(app: Any, home: Path | None = None) -> HistoryService | None:
    from ..account_info import claude_config_dir, codex_home
    from ..ws_control import ControlError

    st = app.state
    cfg = st.config
    if getattr(st.db, "safe_mode", None):
        LOG.warning("geçmiş kapalı: veritabanı güvenli kipte")
        return None
    filter_snapshot = getattr(st.vault, "history_filter_snapshot", None)
    hidden_folders = getattr(st.vault, "hidden_folders", None)
    hidden_projects = getattr(st.vault, "hidden_project_ids", None)
    restricted_fn: Callable[[], bool] | bool = getattr(st.vault, "history_restricted", False)
    if filter_snapshot is None and hidden_folders is None:
        LOG.warning("geçmiş: vault gizli kart sağlayıcısı yok; kısıtlı modda (fail-closed) çalışıyor")
        restricted_fn = True
    svc = HistoryService(
        st.db.path,
        lambda: history_roots(cfg, home),
        st.vault.folders,
        vault_name=cfg.vault_root.name,
        filter_snapshot=filter_snapshot,
        hidden_folders=hidden_folders,
        hidden_projects=hidden_projects,
        restricted=restricted_fn,
        vault_root=cfg.vault_root,
    )
    st.history = svc
    svc.on_scan = getattr(st.terminals, "sync_session_titles", None)

    terminals = st.terminals
    prev_close = getattr(terminals, "on_close", None)

    def on_close(term: Any) -> None:  # 0.6.0 #13: oturum kapandığında özeti arka planda üret/tazele
        if callable(prev_close):
            try:
                prev_close(term)
            except Exception as e:  # noqa: BLE001 - önceki kanca hatası özeti engellemesin
                LOG.warning("terminal kapanış kancası başarısız (%s)", type(e).__name__)
        try:
            if getattr(term, "hidden", False):
                return
            sids = set(getattr(term, "session_ids", ()) or ())
            last = getattr(term, "last_session_id", None)
            if isinstance(last, str) and last:
                sids.add(last)
            if sids:
                svc.schedule_summaries(sids)
        except Exception as e:  # noqa: BLE001 - kapanışı asla engellemez
            LOG.warning("oturum özeti kuyruklanamadı (%s)", type(e).__name__)

    terminals.on_close = on_close

    def _log_bg_future(fut: Any) -> None:
        if fut.cancelled():
            return
        exc = fut.exception()
        if exc is not None:
            LOG.warning("gizli oturum gizleme başarısız (%s)", type(exc).__name__)

    def hide(sid: str) -> None:  # P30: gizli terminale bağlanan oturum (olay döngüsünü tutmasın diye iş parçacığında)
        try:
            fut = asyncio.get_running_loop().run_in_executor(None, svc.store.hide, sid)
            fut.add_done_callback(_log_bg_future)
        except RuntimeError:
            svc.store.hide(sid)

    st.terminals.on_hidden_session = hide

    def hide_window(cwd: str, since_ms: int) -> None:  # P30 denetim: sonradan gizlenen terminalin penceresi
        try:
            fut = asyncio.get_running_loop().run_in_executor(None, svc.store.hide_window, cwd, since_ms)
            fut.add_done_callback(_log_bg_future)
        except RuntimeError:
            svc.store.hide_window(cwd, since_ms)

    st.terminals.on_hidden_window = hide_window

    async def search(params: p.HistorySearchParams) -> p.HistorySearchResult:
        return await asyncio.to_thread(svc.store.search, params, svc.indexing)

    async def sessions(params: p.HistorySessionsParams) -> p.HistorySessionList:
        return await asyncio.to_thread(svc.store.sessions, params, svc.indexing)

    async def session(params: p.HistorySessionParams) -> p.HistorySessionDetail:
        got = await asyncio.to_thread(svc.store.session, params.id)
        if got is None:
            raise ControlError("not_found", "oturum yok")
        return got

    async def cont(params: p.HistoryContinueParams) -> p.Terminal:
        r = await asyncio.to_thread(svc.store.row, params.id)
        if r is None and any(t.last_session_id == params.id for t in list(st.terminals.terminals.values())):
            # Az önce biten oturum: dizin en çok SCAN_INTERVAL_S geriden gelir; düğmeye hemen basan "oturum yok" görmesin.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(asyncio.to_thread(svc.scan_once)), CONTINUE_SCAN_S)
            r = await asyncio.to_thread(svc.store.row, params.id)
        if r is None:
            raise ControlError("not_found", "oturum yok")
        provider = r[1]
        if provider not in ("claude", "codex"):
            raise ControlError("bad_request", "yalnız Claude ve Codex oturumları buradan sürdürülebilir")
        sid, project, account, transcript = r[0], r[3], r[2], Path(r[9])
        accounts = {a.id: a for a in getattr(cfg, "accounts", ())}
        acc = accounts.get(account) if account else None
        if account and acc is None:
            raise ControlError("not_found", "oturumun hesabı artık yok")
        terminals = st.terminals
        if any(t.last_session_id == sid and not t.session.exited for t in terminals.terminals.values()):
            raise ControlError("bad_request", "bu oturum açık bir terminalde sürüyor")
        # Oturumun bitmiş terminali hâlâ listedeyse projesi kesindir (döküm henüz bir projeye bağlanmamış olabilir).
        src = next((t for t in reversed(list(terminals.terminals.values())) if t.last_session_id == sid), None)
        if src is not None and src.project_id is not None:
            project = src.project_id
        if project is not None and project not in st.vault.folders():
            raise ControlError("not_found", "proje bulunamadı (gizli ya da silinmiş)")
        root = st.vault.folders().get(project)
        worktree = await asyncio.to_thread(_session_worktree, terminals, root, r[10])
        if worktree is None and src is not None:
            worktree = await asyncio.to_thread(_session_worktree, terminals, root, str(src.cwd))
        cwd = await terminals._cwd(project, worktree)
        if provider == "codex":
            ok = await asyncio.to_thread(codex_resumable, codex_home(acc, home), transcript, sid)
        else:
            ok = await asyncio.to_thread(resume_target, claude_config_dir(acc, home), transcript, cwd, sid)
        if not ok:
            raise ControlError("not_found", "oturum dosyası bulunamadı")
        title = (r[4] or "geçmiş")[:60]
        # Plan modunda açılmış terminalin oturumu sürdürülünce tam yetkiye yükselmez.
        plan = provider == "claude" and src is not None and src.profile.startswith("claude-plan")
        item = p.RestoreItem(key=sid, profile=src.profile if plan else provider, project_id=project, worktree_id=worktree,
                             account_id=acc.id if acc else None, account_label=acc.label if acc else None,
                             title=f"↺ {title}", cwd=str(cwd), resume=True)
        return await terminals.open_restored(item, sid)

    async def summarize(params: p.SessionSummarizeParams) -> p.SessionSummaryResult:
        try:
            got = await asyncio.to_thread(svc.store.summarize, params.id)
        except Exception:  # noqa: BLE001 - fail-closed: yarım/bozuk özet saklanmaz
            LOG.warning("özet: oturum özeti üretilemedi")
            raise ControlError("internal", "özet üretilemedi") from None
        if got is None:
            raise ControlError("not_found", "oturum yok")
        return p.SessionSummaryResult(summary=got)

    async def summary_get(params: p.SessionSummaryGetParams) -> p.SessionSummaryResult:
        try:
            got = await asyncio.to_thread(svc.store.summary_get, params.id)
        except Exception:  # noqa: BLE001
            LOG.warning("özet: oturum özeti okunamadı")
            raise ControlError("internal", "özet üretilemedi") from None
        if got is None:
            raise ControlError("not_found", "oturum yok")
        return p.SessionSummaryResult(summary=got)

    st.hub.register("history.search", search)
    st.hub.register("history.sessions", sessions)
    st.hub.register("history.session", session)
    st.hub.register("history.continue", cont)
    st.hub.register("session.summarize", summarize)
    st.hub.register("session.summary.get", summary_get)
    app.router.add_event_handler("startup", svc.start)
    app.router.add_event_handler("shutdown", svc.stop)
    return svc
