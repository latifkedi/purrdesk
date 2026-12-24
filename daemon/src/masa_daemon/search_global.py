"""0.6.0 #14: küresel arama servisi (tur / oturum / şablon / dosya / çalışma alanı).

Tek sorgu tüm yerel kaynakları birleştirir: geçmiş turları (turns_fts) + sohbet arşivi mesajları
(archive_messages_fts) + oturum başlıkları + rol/başlatma şablonları + görünür çalışma alanları +
turlarda okunan/yazılan dosyalar. Gizlilik FAIL-CLOSED'dır: HistoryStore'un olgun gizli kart/klasör
süzgeci (özel/.depolar, NFKC + Cf/Mn + ö→o ve kodlu `--zel` varyantları, kısıtlı mod) her satır için
uygulanır; şüpheli hata durumunda hiçbir DB sonucu dönmez.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import protocol as p
from .history.ingest import fold, is_private_file_path, strip_marks
from .history.service import HistoryStore, _matches_targets, _norm_dir, fts_query, snippet, terms_of

LOG = logging.getLogger("masa.arama")
KINDS = ("turn", "session", "template", "file", "project")
# Kaynak başına birleştirmeye giren en çok sonuç; sayfalama bu pencere içinde tutarlıdır.
BIRLESIK_PENCERE = 1000
_KIND_PRIO = {"turn": 0, "session": 1, "file": 2, "template": 3, "project": 4}


def _norm(text: str | None) -> str:
    return strip_marks(fold(text or ""))


def _matches(text: str, terms: list[str]) -> bool:
    return all(t in text for t in terms)


class GlobalSearchService:
    """Birleşik arama: kendi HistoryStore bağlantısını salt-okuma süzgeç olarak kullanır."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        projects: Callable[[], list[p.Project]] | None = None,
        templates: Callable[[], list[p.LaunchTemplate]] | None = None,
        filter_snapshot: Callable[[], Any] | None = None,
        hidden_folders: Callable[[], Iterable[Path]] | None = None,
        hidden_projects: Callable[[], Iterable[str]] | None = None,
        visible_folders: Callable[[], dict[str, Path]] | None = None,
        restricted: Callable[[], bool] | bool = False,
        vault_name: str = "",
    ) -> None:
        self._projects_fn = projects or (lambda: [])
        self._templates_fn = templates or (lambda: [])
        self._vault_name = vault_name
        self.filter = HistoryStore(
            db_path,
            filter_snapshot=filter_snapshot,
            hidden_folders=hidden_folders,
            hidden_projects=hidden_projects,
            visible_folders=visible_folders,
            restricted=restricted,
            vault_name=vault_name,
        )

    def close(self) -> None:
        self.filter.close()

    # --- ortak ---

    def _dialect(self, params: p.SearchGlobalParams, snap: Any, base: list[str], args: list[Any], alias: str = "s"
                 ) -> None:
        """provider / tarih / kısıtlı mod ortak süzgeci. tarih kolonu alias'a göre çağıranda eklenir."""
        if snap.restricted:
            base.append(f"{alias}.project IS NOT NULL")
        if params.provider:
            base.append(f"{alias}.provider = ?")
            args.append(params.provider)

    # --- geçmiş turları ---

    def _turns(self, terms: list[str], params: p.SearchGlobalParams, snap: Any, need: int,
               prompts: set[tuple[str, int]]) -> tuple[list[p.SearchGlobalResult], int]:
        """`prompts`: istemi eşleşen turların (oturum, zaman) anahtarı; aynı mesaj arşivden ikinci kez gelmesin."""
        where = ["turns_fts MATCH ?", "s.hidden = 0"]
        args: list[Any] = [fts_query(terms)]
        self._dialect(params, snap, where, args)
        if params.since is not None:
            where.append("COALESCE(t.ts, s.started, 0) >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("COALESCE(t.ts, s.started, 0) <= ?")
            args.append(params.until)
        sql = ("SELECT t.session_id, t.seq, t.ts, t.prompt, t.reply_head, s.title, s.project, s.account, s.provider,"
               " s.cwd, s.transcript_path FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid"
               " JOIN sessions s ON s.id = t.session_id WHERE " + " AND ".join(where)
               + " ORDER BY bm25(turns_fts), t.ts DESC")
        out: list[p.SearchGlobalResult] = []
        total = 0
        with self.filter.lock:
            try:
                cur = self.filter.conn.execute(sql, args)
                try:
                    for row in cur:
                        sid, seq, ts, prompt, reply, title, project, account, provider, cwd, tp = row
                        if self.filter._is_hidden_row(project, cwd, tp, snap):
                            continue
                        total += 1
                        in_prompt = _matches(_norm(prompt), terms)
                        if in_prompt and ts:
                            prompts.add((sid.lower(), ts))
                        if len(out) >= need:
                            continue
                        text = prompt if in_prompt else (
                            reply if _matches(_norm(reply), terms) else (prompt or reply))
                        out.append(p.SearchGlobalResult(
                            kind="turn", id=f"turn:{sid}:{seq}", title=title or "",
                            subtitle=account, snippet=snippet(text, terms),
                            provider=provider, project=project, account=account,
                            ts=ts if ts and ts > 0 else None, session_id=sid, seq=max(0, int(seq or 0)),
                            origin="history"))
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("küresel arama: tur sorgusu başarısız (%s)", e)
                return [], 0
        return out, total

    def _archive(self, terms: list[str], params: p.SearchGlobalParams, snap: Any, need: int,
                 prompts: set[tuple[str, int]]) -> tuple[list[p.SearchGlobalResult], int]:
        where = ["archive_messages_fts MATCH ?", "s.hidden = 0", "s.deleted = 0"]
        args: list[Any] = [fts_query(terms)]
        self._dialect(params, snap, where, args)
        if params.since is not None:
            where.append("COALESCE(m.ts, s.started_at, 0) >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("COALESCE(m.ts, s.started_at, 0) <= ?")
            args.append(params.until)
        sql = ("SELECT s.id, m.idx, m.ts, m.role, m.kind, m.text, m.tool_name, m.tool_output_text, m.tool_input_json,"
               " s.title, s.project, s.provider, s.account_id, s.source_path, json_extract(s.meta_json, '$.cwd')"
               " FROM archive_messages_fts JOIN archive_messages m ON m.id = archive_messages_fts.rowid"
               " JOIN archive_sessions s ON s.id = m.session_id WHERE " + " AND ".join(where)
               + " ORDER BY bm25(archive_messages_fts), m.ts DESC")
        out: list[p.SearchGlobalResult] = []
        total = 0
        with self.filter.lock:
            try:
                cur = self.filter.conn.execute(sql, args)
                try:
                    for row in cur:
                        sid, idx, ts, role, kind, text, tname, tout, tinp, title, project, prov, acc, src, cwd = row
                        if self.filter._is_hidden_row(project, cwd, src, snap):
                            continue
                        if role == "user" and kind == "text" and ts and (sid.partition(":")[2], ts) in prompts:
                            continue  # geçmiş turunda zaten var
                        total += 1
                        if len(out) >= need:
                            continue
                        body = text or tout or (f"{tname} {tinp or ''}".strip() if tname else "")
                        out.append(p.SearchGlobalResult(
                            kind="turn", id=f"archive:{sid}:{idx}", title=title or "",
                            subtitle=role or kind, snippet=snippet(body, terms),
                            provider=prov, project=project, account=acc,
                            ts=ts if ts and ts > 0 else None, session_id=sid,
                            seq=max(0, int(idx or 0)), origin="archive"))
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("küresel arama: arşiv sorgusu başarısız (%s)", e)
                return [], 0
        return out, total

    # --- oturum başlıkları ---

    def _sessions(self, terms: list[str], params: p.SearchGlobalParams, snap: Any, need: int
                  ) -> tuple[list[p.SearchGlobalResult], int]:
        where = ["hidden = 0", "turns > 0"]
        args: list[Any] = []
        if snap.restricted:
            where.append("project IS NOT NULL")
        if params.provider:
            where.append("provider = ?")
            args.append(params.provider)
        if params.since is not None:
            where.append("COALESCE(ended, started, 0) >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("COALESCE(ended, started, 0) <= ?")
            args.append(params.until)
        sql = ("SELECT id, provider, account, project, title, started, ended, cwd, transcript_path FROM sessions"
               " WHERE " + " AND ".join(where) + " ORDER BY COALESCE(ended, started, 0) DESC")
        out: list[p.SearchGlobalResult] = []
        total = 0
        with self.filter.lock:
            try:
                cur = self.filter.conn.execute(sql, args)
                try:
                    for sid, prov, acc, project, title, started, ended, cwd, tp in cur:
                        if not title or not _matches(_norm(title), terms):
                            continue
                        if self.filter._is_hidden_row(project, cwd, tp, snap):
                            continue
                        total += 1
                        if len(out) >= need:
                            continue
                        ts = ended or started
                        out.append(p.SearchGlobalResult(
                            kind="session", id=f"session:{sid}", title=title, subtitle=acc,
                            snippet=snippet(title, terms), provider=prov, project=project, account=acc,
                            ts=ts if ts and ts > 0 else None, session_id=sid, origin="history"))
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("küresel arama: oturum sorgusu başarısız (%s)", e)
                return [], 0
        return out, total

    # --- dosyalar (turlarda geçen yollar; FTS ön süzgeci + gizli dosya yolu dışlama) ---

    def _files(self, terms: list[str], params: p.SearchGlobalParams, snap: Any, need: int
               ) -> tuple[list[p.SearchGlobalResult], int]:
        where = ["turns_fts MATCH ?", "s.hidden = 0", "t.files_json <> '[]'"]
        args: list[Any] = [fts_query(terms)]
        self._dialect(params, snap, where, args)
        if params.since is not None:
            where.append("COALESCE(t.ts, s.started, 0) >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("COALESCE(t.ts, s.started, 0) <= ?")
            args.append(params.until)
        sql = ("SELECT t.session_id, t.seq, t.ts, t.files_json, s.title, s.project, s.account, s.provider,"
               " s.cwd, s.transcript_path FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid"
               " JOIN sessions s ON s.id = t.session_id WHERE " + " AND ".join(where)
               + " ORDER BY bm25(turns_fts), t.ts DESC")
        out: list[p.SearchGlobalResult] = []
        total = 0
        seen: set[tuple[str, str]] = set()
        with self.filter.lock:
            try:
                cur = self.filter.conn.execute(sql, args)
                try:
                    for row in cur:
                        sid, seq, ts, files_json, title, project, account, provider, cwd, tp = row
                        if self.filter._is_hidden_row(project, cwd, tp, snap):
                            continue
                        try:
                            files = json.loads(files_json) if isinstance(files_json, str) else []
                        except (ValueError, TypeError):
                            continue
                        if not isinstance(files, list):
                            continue
                        for fpath in files:
                            if not isinstance(fpath, str) or not fpath or (sid, fpath) in seen:
                                continue
                            if not _matches(_norm(fpath), terms):
                                continue
                            if is_private_file_path(fpath, self._vault_name):
                                continue  # FAIL-CLOSED: göreli ozel/ ya da .depolar/ yolu sızmasın
                            if self._gizli_hedefte(fpath, cwd, snap):
                                continue  # görünür oturum gizli kart klasöründeki dosyaya dokunduysa yol sızmasın
                            seen.add((sid, fpath))
                            total += 1
                            if len(out) >= need:
                                continue
                            out.append(p.SearchGlobalResult(
                                kind="file", id=f"file:{sid}:{seq}:{fpath}", title=fpath, subtitle=title or "",
                                snippet=snippet(fpath, terms), provider=provider, project=project, account=account,
                                ts=ts if ts and ts > 0 else None, session_id=sid, seq=max(0, int(seq or 0)),
                                origin="history"))
                finally:
                    cur.close()
            except sqlite3.OperationalError as e:
                LOG.warning("küresel arama: dosya sorgusu başarısız (%s)", e)
                return [], 0
        return out, total

    @staticmethod
    def _gizli_hedefte(fpath: str, cwd: str | None, snap: Any) -> bool:
        """Dosya yolu (göreliyse oturumun cwd'sine göre) gizli kart klasörlerinden birinin içinde mi?"""
        if not snap.hidden_targets:
            return False
        yol = fpath
        if not os.path.isabs(yol) and cwd:
            yol = os.path.join(cwd, yol)
        try:
            nc = _norm_dir(yol)
        except (TypeError, ValueError):
            return True  # FAIL-CLOSED: çözülemeyen yol gösterilmez
        if _matches_targets(nc, snap.hidden_targets, snap.hidden_with_sep):
            return True
        try:
            nr = _norm_dir(os.path.realpath(yol))
        except (OSError, ValueError):
            return False
        return nr != nc and _matches_targets(nr, snap.hidden_targets, snap.hidden_with_sep)

    # --- şablonlar ve çalışma alanları (bellek içi görünür listeler) ---

    @staticmethod
    def _zamanli_filtre_var(params: p.SearchGlobalParams) -> bool:
        return bool(params.provider) or params.since is not None or params.until is not None

    def _templates(self, terms: list[str], params: p.SearchGlobalParams, need: int
                   ) -> tuple[list[p.SearchGlobalResult], int]:
        # Şablonların sağlayıcı/tarih alanı yok: bu süzgeçlerle eşleşemez, yanlış kategoride dönmez
        if self._zamanli_filtre_var(params):
            return [], 0
        try:
            items = list(self._templates_fn())
        except Exception:  # noqa: BLE001 - bozuk şablon listesi aramayı düşürmez
            LOG.warning("küresel arama: şablonlar okunamadı")
            return [], 0
        out: list[p.SearchGlobalResult] = []
        total = 0
        for tpl in items:
            hay = " ".join([tpl.label, tpl.prompt, tpl.id, tpl.profile, tpl.where, tpl.role or ""])
            if not _matches(_norm(hay), terms):
                continue
            total += 1
            if len(out) >= need:
                continue
            text = tpl.label if _matches(_norm(tpl.label), terms) else tpl.prompt
            out.append(p.SearchGlobalResult(
                kind="template", id=f"tpl:{tpl.id}", title=tpl.label,
                subtitle=" · ".join(x for x in (tpl.profile, tpl.where, tpl.role or "") if x),
                snippet=snippet(text, terms), origin=None))
        return out, total

    def _projects(self, terms: list[str], params: p.SearchGlobalParams, snap: Any, need: int
                  ) -> tuple[list[p.SearchGlobalResult], int]:
        # Projelerin sağlayıcı/tarih alanı yok: bu süzgeçlerle eşleşemez, yanlış kategoride dönmez
        if self._zamanli_filtre_var(params):
            return [], 0
        try:
            items = list(self._projects_fn())
        except Exception:  # noqa: BLE001
            LOG.warning("küresel arama: çalışma alanları okunamadı")
            return [], 0
        out: list[p.SearchGlobalResult] = []
        total = 0
        for proj in items:
            pf = self.filter._fold_proj(proj.id)
            if pf in snap.hidden_projs or self.filter._fold_proj(proj.name) in snap.hidden_projs:
                continue
            if snap.restricted and pf not in snap.visible_by_proj:
                continue
            desc = proj.description or ""
            hay = " ".join([proj.name, desc, proj.phase or "", proj.status or ""])
            if not _matches(_norm(hay), terms):
                continue
            total += 1
            if len(out) >= need:
                continue
            text = proj.name if _matches(_norm(proj.name), terms) else (desc or proj.name)
            out.append(p.SearchGlobalResult(
                kind="project", id=f"project:{proj.id}", title=proj.name,
                subtitle=desc or proj.phase, snippet=snippet(text, terms), project=proj.id, origin=None))
        return out, total

    # --- giriş ---

    def search(self, params: p.SearchGlobalParams, indexing: bool = False) -> p.SearchGlobalResponse:
        terms = terms_of(params.query)
        counts = {k: 0 for k in KINDS}
        if not terms:
            return p.SearchGlobalResponse(results=[], more=False, indexing=indexing, counts=counts)
        try:
            snap = self.filter._hidden_snapshot()
        except Exception:  # noqa: BLE001 - süzgeç bozulursa fail-closed: hiçbir sonuç dönmez
            LOG.warning("küresel arama: gizli süzgeç alınamadı (fail-closed)")
            return p.SearchGlobalResponse(results=[], more=False, indexing=indexing, counts=counts)
        # Her kaynak kendi (bm25) sırasıyla kesip birleşik liste başka anahtarla sıralanırsa offset büyüdükçe
        # kesimde kalan satırlar değişir: aynı sonuç iki sayfada görünür, bazıları hiç görünmez. Kaynaklar bu
        # yüzden sayfadan bağımsız sabit bir pencere toplar; sıralama ve sayfalama yalnız birleşik listede yapılır.
        need = max(params.offset + params.limit + 1, BIRLESIK_PENCERE)
        results: list[p.SearchGlobalResult] = []
        prompts: set[tuple[str, int]] = set()
        turns, turn_n = self._turns(terms, params, snap, need, prompts)
        archive, archive_n = self._archive(terms, params, snap, need, prompts)
        sessions, session_n = self._sessions(terms, params, snap, need)
        files, file_n = self._files(terms, params, snap, need)
        templates, template_n = self._templates(terms, params, need)
        projects, project_n = self._projects(terms, params, snap, need)
        counts = {
            "turn": turn_n + archive_n, "session": session_n, "file": file_n,
            "template": template_n, "project": project_n,
        }
        results.extend(turns)
        results.extend(archive)
        results.extend(sessions)
        results.extend(files)
        results.extend(templates)
        results.extend(projects)
        qnorm = _norm(params.query)
        results.sort(key=lambda r: (self._quality(r, qnorm, terms), -(r.ts or 0), _KIND_PRIO.get(r.kind, 9), r.id))
        filtered = [r for r in results if params.kind is None or r.kind == params.kind]
        page = filtered[params.offset: params.offset + params.limit]
        return p.SearchGlobalResponse(
            results=page, more=len(filtered) > params.offset + params.limit, indexing=indexing, counts=counts)

    @staticmethod
    def _quality(r: p.SearchGlobalResult, qnorm: str, terms: list[str]) -> int:
        tn = _norm(r.title)
        if tn == qnorm:
            return 0
        if tn.startswith(qnorm):
            return 1
        if all(t in tn for t in terms):
            return 2
        return 3


def setup_search_global(app: Any) -> GlobalSearchService | None:
    st = app.state
    if getattr(st.db, "safe_mode", None):
        LOG.warning("küresel arama kapalı: veritabanı güvenli kipte")
        return None
    filter_snapshot = getattr(st.vault, "history_filter_snapshot", None)
    hidden_folders = getattr(st.vault, "hidden_folders", None)
    hidden_projects = getattr(st.vault, "hidden_project_ids", None)
    restricted_fn: Callable[[], bool] | bool = getattr(st.vault, "history_restricted", False)
    if filter_snapshot is None and hidden_folders is None:
        LOG.warning("küresel arama: vault gizli kart sağlayıcısı yok; kısıtlı modda (fail-closed) çalışıyor")
        restricted_fn = True

    def tpl_items() -> list[p.LaunchTemplate]:
        tpl = getattr(st, "templates", None)
        return list(tpl.items()) if tpl is not None else []

    vault_root = getattr(st.config, "vault_root", None)
    svc = GlobalSearchService(
        st.db.path,
        projects=st.vault.projects,
        templates=tpl_items,
        filter_snapshot=filter_snapshot,
        hidden_folders=hidden_folders,
        hidden_projects=hidden_projects,
        visible_folders=st.vault.folders,
        restricted=restricted_fn,
        vault_name=vault_root.name if isinstance(vault_root, Path) else "",
    )
    st.search_global = svc

    async def search(params: p.SearchGlobalParams) -> p.SearchGlobalResponse:
        indexing = bool(getattr(getattr(st, "history", None), "indexing", False)
                        or getattr(getattr(st, "sohbet", None), "indexing", False))
        return await asyncio.to_thread(svc.search, params, indexing)

    async def stop() -> None:
        await asyncio.to_thread(svc.close)

    st.hub.register("search.global", search)
    app.router.add_event_handler("shutdown", stop)
    return svc
