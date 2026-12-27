"""Zamanlanmış rutin servisi: CRUD, cron/interval/tek seferlik zamanlayıcı, tekil çalışma kilidi, zaman aşımı,
durdurma/kill-switch, hata sayacı ve geçmiş kaydı.

Tekil çalışma kilidi iki katmanlıdır: süreç içi `_active` sözlüğü (R-Lock) ve SQLite `routine_runs` üzerindeki
`WHERE status='running'` benzersiz kısmi indeksi. İkinci bir çağrı `busy` döner; zamanlanmış tur çalışan rutini atlar.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from .. import protocol as p
from ..db.store import SafeModeError
from ..loglama import maskele
from ..ws_control import ControlError
from . import repo
from .cron import CronError, next_cron_time, validate_cron
from .security import (
    HEADLESS,
    MAX_OUTPUT_SUMMARY,
    clean_env,
    mask_output,
    spawn_flags,
    validate_agent,
    validate_command,
    validate_cwd,
)

LOG = logging.getLogger("masa.routines")
KILL_SWITCH_KEY = "routines_kill_switch"
DEFAULT_TIMEOUT_S = 300
MAX_FAILURES = 3
TICK_S = 0.5
CLOCK_CHECK_S = 60.0
DAY_MS = 24 * 3600 * 1000
OUTPUT_MAX_BYTES = 64 * 1024
AGENT_OUTPUT_CHARS = 12_000  # ajanın yanıtı rutinin asıl sonucudur; komut çıktısı gibi 1200 karaktere kesilmez
ACCOUNTS_KEY = "routine_accounts"
NO_ACCOUNT = "rutinin hesabı artık yok; rutini düzenleyip hesap seç"
LIMIT_TAIL_CHARS = 600
CUT_MARK = "[…]\n\n"


@dataclass
class ActiveRun:
    run_id: str
    routine_id: str
    started_wall: int
    started_mono: float
    proc: subprocess.Popen | None = None
    cancel: bool = False
    cancel_reason: str = ""


def _clean_text(raw: Any, what: str, *, max_len: int, required: bool = False) -> str:
    if not isinstance(raw, str):
        raise ControlError("bad_request", f"{what} metin olmalı")
    text = " ".join(raw.replace("\x00", " ").split())
    if required and not text:
        raise ControlError("bad_request", f"{what} boş olamaz")
    if len(text) > max_len:
        raise ControlError("bad_request", f"{what} en çok {max_len} karakter")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ControlError("bad_request", f"{what} geçersiz karakter içeriyor") from None
    return text


def _clean_cron(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ControlError("bad_request", "cron ifadesi boş olamaz")
    try:
        cleaned = validate_cron(raw)
    except CronError as e:
        raise ControlError("bad_request", str(e)) from None
    if len(cleaned) > 128:
        raise ControlError("bad_request", "cron ifadesi en çok 128 karakter")
    return cleaned


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        parent = psutil.Process(proc.pid)
        victims = [*parent.children(recursive=True), parent]
    except psutil.Error:
        victims = []
    for victim in victims:
        with contextlib.suppress(psutil.Error):
            victim.kill()
    with contextlib.suppress(OSError, ValueError):
        proc.kill()


class RoutineService:
    def __init__(self, cfg: Any, db: Any, hub: Any = None, *, now_fn: Any = None, mono_fn: Any = None,
                 poll_s: float = TICK_S, spawn: Any = None,
                 account_for: Callable[[str, str | None], Any] | None = None,
                 on_session_end: Callable[[str], Any] | None = None) -> None:
        self.cfg, self.db, self.hub = cfg, db, hub
        self._now = now_fn or (lambda: int(time.time() * 1000))
        self._mono = mono_fn or time.monotonic
        self.poll_s = poll_s
        self._spawn = spawn or subprocess.Popen
        self._account_for = account_for  # (araç, seçilen hesap) → rutinin açılacağı hesap
        self._on_session_end = on_session_end  # durdurulan Claude kapanışını kendisi bildiremez
        self._active: dict[str, ActiveRun] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._clock_checked: float | None = None
        self._limited: set[str] = set()  # son çalışması dolu limite takılan rutinler
        self._unsaved: list[tuple[str, str, Any, list[p.RoutineFinished]]] = []  # yazılamayan bitişler; tick yeniden dener
        self._stale = False  # önceki açılıştan kalan "çalışıyor" kayıtları kapatılamadı; yeniden denenir
        self._task: asyncio.Task | None = None
        self._loop_ref: asyncio.AbstractEventLoop | None = None

    # --- depo yardımcıları ---

    def _with(self, fn: Any, *, write: bool = False) -> Any:
        try:
            return self.db.with_conn(fn, write=write)
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte, rutin işlemi yapılamadı") from None
        except sqlite3.Error as e:
            raise ControlError("internal", f"rutin işlemi başarısız: {type(e).__name__}") from None

    def _picked(self) -> dict[str, str]:
        """Rutin → kullanıcının seçtiği hesap. Ayarda durur: yeni sütun, eski sürüme dönünce veritabanını açtırmazdı."""
        try:
            raw = self.db.settings().get(ACCOUNTS_KEY)
        except Exception:  # noqa: BLE001 - ayar okunamazsa varsayılan hesap
            return {}
        return {str(k): v for k, v in raw.items() if isinstance(v, str) and v} if isinstance(raw, dict) else {}

    def _pick(self, routine_id: str, account_id: str | None) -> None:
        with self._lock:
            cur = self._picked()
            new = {k: v for k, v in cur.items() if k != routine_id}
            if account_id:
                new[routine_id] = account_id
            if new != cur:
                self.db.set_setting(ACCOUNTS_KEY, new)

    def _check_account(self, account_id: str | None, action: str | None, profile: str | None) -> str | None:
        if not account_id or action != "agent":
            return None
        from ..terminal.profiles import profile_tool  # noqa: PLC0415

        tool = profile_tool(str(profile), self.cfg.profiles.get(profile) or {})
        if not any(a.id == account_id and a.tool == tool for a in getattr(self.cfg, "accounts", ())):
            raise ControlError("bad_request", NO_ACCOUNT)
        return account_id

    def _with_account(self, routine: p.Routine, picked: dict[str, str] | None = None) -> p.Routine:
        return routine.model_copy(update={"account_id": (self._picked() if picked is None else picked).get(routine.id)})

    def _model(self, rec: dict[str, Any]) -> p.Routine:
        with self._lock:
            running = rec["id"] in self._active
        return self._with_account(repo.row_to_routine(rec, running=running))

    def _now_ms(self) -> int:
        return int(self._now())

    # --- zamanlama ---

    def _next_time(self, rec: dict[str, Any], now: int) -> int | None:
        schedule = rec.get("schedule")
        if schedule == "interval":
            interval = rec.get("interval_s")
            if not isinstance(interval, int) or isinstance(interval, bool) or interval < 1:
                raise ControlError("bad_request", "interval zamanlaması için interval_s gerekli")
            return now + interval * 1000
        if schedule == "cron":
            try:
                nxt = next_cron_time(str(rec.get("cron") or ""), now)
            except CronError as e:
                raise ControlError("bad_request", str(e)) from None
            if nxt is None or nxt <= now:
                raise ControlError("bad_request", "cron ifadesi gelecekte bir zaman üretmiyor")
            return nxt
        if schedule == "once":
            run_at = rec.get("run_at")
            if isinstance(run_at, int) and not isinstance(run_at, bool) and run_at > now:
                return run_at
            return now
        raise ControlError("bad_request", "zamanlama türü geçersiz")

    def _validate_and_normalize(self, rec: dict[str, Any], now_ms: int, *, enabled_changed_to: bool | None = None) -> dict[str, Any]:
        """Kayıt alanlarını doğrular, aksiyona göre normalize eder ve next_run_at hesaplar."""
        out = dict(rec)
        out["name"] = _clean_text(out.get("name"), "rutin adı", max_len=120, required=True)
        out["description"] = _clean_text(out.get("description") or "", "açıklama", max_len=500)
        try:
            out["args"] = [str(a) for a in (out.get("args") or [])]
        except TypeError:
            raise ControlError("bad_request", "argümanlar liste olmalı") from None
        if len(out["args"]) > 64:
            raise ControlError("bad_request", "argümanlar en çok 64 öğeli liste olmalı")
        timeout = out.get("timeout_s", DEFAULT_TIMEOUT_S)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 86_400:
            raise ControlError("bad_request", "zaman aşımı 1-86400 sn olmalı")
        out["timeout_s"] = timeout
        max_failures = out.get("max_failures", MAX_FAILURES)
        if not isinstance(max_failures, int) or isinstance(max_failures, bool) or not 1 <= max_failures <= 20:
            raise ControlError("bad_request", "en fazla hata sayısı 1-20 olmalı")
        out["max_failures"] = max_failures
        out["enabled"] = bool(out.get("enabled", True))
        out["schedule"] = out.get("schedule", "interval")
        out["action"] = out.get("action", "command")

        # Çalışma dizini: kayıtta olduğu gibi saklanır ama şimdi fail-closed doğrulanır.
        cwd_raw = out.get("cwd")
        if cwd_raw is not None:
            if not isinstance(cwd_raw, str):
                raise ControlError("bad_request", "çalışma dizini metin olmalı")
            cwd_clean = cwd_raw.strip()
            out["cwd"] = cwd_clean or None
            if out["cwd"]:
                validate_cwd(out["cwd"], self.cfg)

        if out["action"] == "command":
            if not out.get("command"):
                raise ControlError("bad_request", "komut rutini için komut gerekli")
            validate_command(out.get("command"), out["args"])
            out["profile"] = None
            out["prompt"] = None
        elif out["action"] == "agent":
            validate_agent(out.get("profile"), out.get("prompt"), self.cfg)
            out["command"] = None
            out["args"] = []
        else:
            raise ControlError("bad_request", "rutin türü komut ya da ajan olmalı")

        if out["schedule"] == "interval":
            interval = out.get("interval_s")
            if interval is None or not isinstance(interval, int) or isinstance(interval, bool) or interval < 1 or interval > 31_536_000:
                raise ControlError("bad_request", "aralık zamanlaması için interval_s 1-31536000 olmalı")
            out["cron"] = None
            out["run_at"] = None
        elif out["schedule"] == "cron":
            out["cron"] = _clean_cron(out.get("cron"))
            out["interval_s"] = None
            out["run_at"] = None
        elif out["schedule"] == "once":
            run_at = out.get("run_at")
            if run_at is not None and (not isinstance(run_at, int) or isinstance(run_at, bool) or run_at < 0):
                raise ControlError("bad_request", "run_at negatif olmayan Unix ms olmalı")
            out["interval_s"] = None
            out["cron"] = None
        else:
            raise ControlError("bad_request", "zamanlama türü interval, cron ya da once olmalı")

        if out["enabled"]:
            # Zamanlama değişmediyse ve mevcut ileri bir sonraki çalışma varsa koru.
            nxt = out.get("next_run_at")
            if enabled_changed_to is not None or nxt is None or out.get("_schedule_changed", False):
                out["next_run_at"] = self._next_time(out, now_ms)
            else:
                out["next_run_at"] = int(nxt)
        else:
            out["next_run_at"] = None
        out.pop("_schedule_changed", None)
        return out

    # --- komutlar ---

    def list(self, _params: p.Empty | None = None) -> p.RoutineList:
        rows = self._with(lambda c: repo.list_routines(c), write=False)
        with self._lock:
            active = set(self._active)
        picked = self._picked()
        return p.RoutineList(
            routines=[self._with_account(repo.row_to_routine(r, running=r["id"] in active), picked) for r in rows],
            kill_switch=self.is_kill_switch(),
        )

    def create(self, params: p.RoutineCreateParams) -> p.Routine:
        now = self._now_ms()
        baseline: dict[str, Any] = {
            "id": f"r-{secrets.token_hex(6)}", "name": params.name, "description": params.description,
            "schedule": params.schedule, "interval_s": params.interval_s, "cron": params.cron, "run_at": params.run_at,
            "action": params.action, "command": params.command, "args": list(params.args), "profile": params.profile,
            "prompt": params.prompt, "cwd": params.cwd, "timeout_s": params.timeout_s, "enabled": params.enabled,
            "failure_count": 0, "max_failures": params.max_failures, "next_run_at": None, "last_run_at": None,
            "last_status": None, "last_error": None, "created_at": now, "updated_at": now,
        }
        baseline["_schedule_changed"] = True
        account = self._check_account(params.account_id, params.action, params.profile)
        rec = self._validate_and_normalize(baseline, now, enabled_changed_to=True if params.enabled else None)
        rec["args_json"] = json.dumps(rec.pop("args") or [], ensure_ascii=False, separators=(",", ":"))
        rec.pop("running", None)

        def op(c: sqlite3.Connection) -> p.Routine:
            repo.insert_routine(c, rec)
            return repo.row_to_routine(repo.get_routine_row(c, rec["id"]), running=False)
        out = self._with(op, write=True)
        self._pick(out.id, account)
        return self._with_account(out)

    def update(self, params: p.RoutineUpdateParams) -> p.Routine:
        now = self._now_ms()
        provided = set(getattr(params, "model_fields_set", set())) - {"id"}
        picked = params.account_id if "account_id" in provided else self._picked().get(params.id)

        def op(c: sqlite3.Connection) -> p.Routine:
            cur = repo.get_routine_row(c, params.id)
            if cur is None:
                raise ControlError("not_found", f"rutin bulunamadı: {params.id}")
            old = dict(cur)
            if provided == {"enabled"} and not params.enabled:
                # Kapatmak doğrulamaya takılmaz: klasörü silinen ya da profili artık geçmeyen rutin kapatılamazdı.
                repo.update_routine_fields(c, params.id, {"enabled": False, "next_run_at": None, "updated_at": now})
                row = repo.get_routine_row(c, params.id)
                assert row is not None
                return repo.row_to_routine(row, running=False)
            try:
                old_args = json.loads(old.get("args_json") or "[]")
            except (TypeError, ValueError):
                old_args = []
            merged = dict(old)
            merged["args"] = old_args if isinstance(old_args, list) else []
            merged["enabled"] = bool(old.get("enabled"))
            for key in ("name", "description", "schedule", "interval_s", "cron", "run_at", "action", "command", "profile",
                        "prompt", "cwd", "timeout_s", "enabled", "max_failures"):
                if key in provided:
                    merged[key] = getattr(params, key)
            if "args" in provided and params.args is not None:
                merged["args"] = list(params.args)
            schedule_keys = {"schedule", "interval_s", "cron", "run_at"}
            schedule_changed = any(k in provided and merged.get(k) != old.get(k) for k in schedule_keys)
            merged["_schedule_changed"] = schedule_changed and merged.get("schedule") != old.get("schedule") or (
                schedule_changed and any(k in provided for k in ("interval_s", "cron", "run_at"))
            )
            was_enabled = bool(old.get("enabled"))
            now_enabled = bool(merged.get("enabled"))
            merged["next_run_at"] = old.get("next_run_at")
            if not schedule_changed and was_enabled == now_enabled:
                merged.pop("_schedule_changed", None)
            normalized = self._validate_and_normalize(
                merged, now,
                enabled_changed_to=True if (now_enabled and not was_enabled) else None,
            )
            normalized["id"] = params.id
            normalized.pop("running", None)
            self._check_account(picked, normalized["action"], normalized["profile"])
            patch = {
                "name": normalized["name"], "description": normalized["description"], "schedule": normalized["schedule"],
                "interval_s": normalized["interval_s"], "cron": normalized["cron"], "run_at": normalized["run_at"],
                "action": normalized["action"], "command": normalized["command"], "args": normalized["args"],
                "profile": normalized["profile"], "prompt": normalized["prompt"], "cwd": normalized["cwd"],
                "timeout_s": normalized["timeout_s"], "enabled": normalized["enabled"],
                "failure_count": 0 if (now_enabled and not was_enabled) else int(old.get("failure_count") or 0),
                "max_failures": normalized["max_failures"], "next_run_at": normalized["next_run_at"],
                "last_error": None if (now_enabled and not was_enabled) else old.get("last_error"),
                "updated_at": now,
            }
            repo.update_routine_fields(c, params.id, patch)
            row = repo.get_routine_row(c, params.id)
            assert row is not None
            return repo.row_to_routine(row, running=False)
        out = self._with(op, write=True)
        self._pick(params.id, picked if out.action == "agent" else None)
        if not out.enabled:
            with self._lock:
                running = params.id in self._active
            if running:
                self.stop_routine(params.id, reason="rutin kapatıldı")
        return self._model_from_row(params.id, fallback=out)

    def _model_from_row(self, routine_id: str, *, fallback: p.Routine | None = None) -> p.Routine:
        row = self._with(lambda c: repo.get_routine_row(c, routine_id), write=False)
        if row is None:
            if fallback is not None:
                return fallback
            raise ControlError("not_found", f"rutin bulunamadı: {routine_id}")
        return self._model(row)

    def delete(self, params: p.RoutineIdParams) -> p.RoutineDeleteResult:
        with self._lock:
            if params.id in self._active:
                raise ControlError("busy", "çalışan rutin silinemez; önce durdurun")

        def op(c: sqlite3.Connection) -> bool:
            return repo.delete_routine(c, params.id)
        deleted = self._with(op, write=True)
        if not deleted:
            raise ControlError("not_found", f"rutin bulunamadı: {params.id}")
        self._pick(params.id, None)
        return p.RoutineDeleteResult(id=params.id, deleted=True)

    def runs(self, params: p.RoutineRunsParams) -> p.RoutineRunsResult:
        def op(c: sqlite3.Connection) -> list[p.RoutineRun]:
            if repo.get_routine_row(c, params.id) is None:
                raise ControlError("not_found", f"rutin bulunamadı: {params.id}")
            return repo.list_runs(c, params.id, params.limit)
        return p.RoutineRunsResult(runs=self._with(op, write=False))

    def run_now(self, params: p.RoutineIdParams) -> p.RoutineRun:
        if self.is_kill_switch():
            raise ControlError("busy", "acil durdurma açık; rutin çalıştırılamaz")
        row = self._with(lambda c: repo.get_routine_row(c, params.id), write=False)
        if row is None:
            raise ControlError("not_found", f"rutin bulunamadı: {params.id}")
        return self._launch(row, trigger="manual", now=self._now_ms())

    def stop_one(self, params: p.RoutineIdParams) -> p.Routine:
        """Süren çalışmayı keser, rutini kapatmaz. Çalışma o arada bittiyse sessizce güncel hâl döner."""
        with self._lock:
            entry = self._active.get(params.id)
            run_id = entry.run_id if entry is not None else None
        if run_id is not None and self.stop_routine(params.id):
            self.wait_for_run(run_id, timeout=5.0)
        return self._model_from_row(params.id)

    # --- kill-switch / durdurma ---

    @property
    def running(self) -> bool:
        """Şu an çalışan rutin var mı (daemon'un kendini yeniden başlatması bunu bekler)?"""
        with self._lock:
            return bool(self._active)

    def is_kill_switch(self) -> bool:
        try:
            return self.db.settings().get(KILL_SWITCH_KEY) is True
        except Exception:  # ayar okunamazsa güvenli taraf: durdur
            return True

    def set_kill_switch(self, enabled: bool) -> bool:
        try:
            self.db.set_setting(KILL_SWITCH_KEY, bool(enabled))
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte, kill-switch yazılamadı") from None
        if enabled:
            self.stop_all(reason="acil durdurma (kill-switch)")
        return bool(enabled)

    # alias: dışarıdan okunabilir ad
    kill_switch = set_kill_switch

    def stop_routine(self, routine_id: str, reason: str = "kullanıcı durdurdu") -> bool:
        with self._lock:
            entry = self._active.get(routine_id)
            if entry is None:
                return False
            entry.cancel = True
            entry.cancel_reason = reason
            proc = entry.proc
        if proc is not None and proc.poll() is None:
            _kill_tree(proc)
        return True

    def stop_all(self, reason: str = "durduruldu") -> int:
        with self._lock:
            ids = list(self._active)
        return sum(1 for rid in ids if self.stop_routine(rid, reason=reason))

    # --- zamanlayıcı ---

    def recover_stale(self) -> int:
        """Veritabanı o an kilitliyse kayıt "çalışıyor" kalır ve rutin uygulama yeniden başlayana dek çalışmazdı: sonraki
        tur ve `_launch` yeniden dener. Kilit altında: bu sürecin başlattığı çalışma kapatılmaz."""
        with self._lock:
            self._stale = True
            n = int(self._with(lambda c: repo.recover_stale_runs(c, self._now_ms()), write=True))
            self._stale = False
        return n

    def tick(self, now_ms: int | None = None) -> list[str]:
        """Vadesi gelen etkin rutinleri başlatır; başlatılan rutin kimliklerini döner."""
        now = self._now_ms() if now_ms is None else int(now_ms)
        self._save_unsaved()
        if self._stale:
            with contextlib.suppress(ControlError):
                self.recover_stale()
        if self.is_kill_switch():
            self.stop_all(reason="acil durdurma (kill-switch)")
            return []
        self._check_clock(now)
        rows = self._with(lambda c: repo.due_routines(c, now), write=False)
        started: list[str] = []
        for row in rows:
            rid = row["id"]
            with self._lock:
                if rid in self._active:
                    continue
            try:
                self._launch(row, trigger="schedule", now=now)
                started.append(rid)
            except ControlError as e:
                # Günlük yalnız maskelenmiş kısa mesaj; istem/çıktı asla yazılmaz.
                LOG.warning("rutin başlatılamadı %s: %s", rid, maskele(e.message)[:200])
            except Exception as e:  # noqa: BLE001
                LOG.warning("rutin başlatılamadı %s: %s", rid, type(e).__name__)
        return started

    def _check_clock(self, now: int) -> None:
        """Bilgisayarın saati ileri kaçıp düzeltildiyse sonraki çalışma zamanlamanın verebileceğinden ileride kalır; rutin
        o ana dek sessizce beklerdi. Dakikada bir bakılır, yalnız öne çekilir."""
        mono = self._mono()
        if self._clock_checked is not None and mono - self._clock_checked < CLOCK_CHECK_S:
            return
        self._clock_checked = mono

        def op(c: sqlite3.Connection) -> None:
            for row in repo.waiting_routines(c, now):
                last = row["last_run_at"] or 0
                # Saat az geri alındıysa az önce çalışan cron anı yeniden gelmesin.
                base = last if row["schedule"] == "cron" and 0 < last - now <= DAY_MS else now
                try:
                    want = self._next_time(row, base)
                except ControlError:
                    continue
                if want is not None and want < row["next_run_at"]:
                    repo.update_routine_fields(c, row["id"], {"next_run_at": want})
        try:
            self._with(op, write=True)
        except ControlError as e:
            LOG.warning("rutin saatleri denetlenemedi: %s", e.message)

    def _launch(self, row: dict[str, Any], *, trigger: str, now: int) -> p.RoutineRun:
        rid = row["id"]
        with self._lock:
            if rid in self._active:
                raise ControlError("busy", "rutin zaten çalışıyor")
            if self._stale:
                self.recover_stale()
        run_id = f"{repo.SESSION_RUN if self._has_session(row) else 'run-'}{secrets.token_hex(8)}"
        run_rec = {
            "id": run_id, "routine_id": rid, "trigger_kind": trigger, "status": "running", "started_at": now,
            "finished_at": None, "exit_code": None, "duration_ms": None, "output_summary": "", "error": None,
        }
        patch: dict[str, Any] = {"last_run_at": now, "last_status": "running", "updated_at": now}
        if trigger == "schedule":
            try:
                next_at = self._next_time(row, now)
            except ControlError:
                next_at = None
            if next_at is not None and next_at <= now:
                next_at = None
            patch["next_run_at"] = next_at
        try:
            run_model = self._with(lambda c: self._insert_start(c, run_id, run_rec, rid, patch), write=True)
        except ControlError as e:
            if "UNIQUE" in e.message or "işlemi başarısız" in e.message:
                raise
            raise
        except sqlite3.IntegrityError:
            raise ControlError("busy", "rutin zaten çalışıyor (tekil çalışma kilidi)") from None
        entry = ActiveRun(run_id=run_id, routine_id=rid, started_wall=now, started_mono=self._mono())
        with self._lock:
            if rid in self._active:
                # Teorik yarış: DB kilidi kazanıldıysa önceki kaydı bırak; satırı kapat.
                self._finish(rid, run_id, "overlap", None, 0, "", "eşzamanlı çalışma engellendi", "schedule")
                raise ControlError("busy", "rutin zaten çalışıyor")
            self._active[rid] = entry
        t = threading.Thread(target=self._execute, args=(row, entry, trigger), daemon=True, name=f"rutin-{rid[:12]}")
        t.start()
        return run_model

    def _has_session(self, row: dict[str, Any]) -> bool:
        if row.get("action") != "agent":
            return False
        try:
            _cmd, args, _env = validate_agent(row.get("profile"), row.get("prompt"), self.cfg)
        except ControlError:
            return False  # çalışma aynı hatayla biter
        return any(HEADLESS in a for a in args)

    def _insert_start(self, c: sqlite3.Connection, run_id: str, run_rec: dict[str, Any], rid: str,
                      patch: dict[str, Any]) -> p.RoutineRun:
        try:
            c.execute("BEGIN IMMEDIATE")
            repo.insert_run(c, run_rec)
            repo.update_routine_fields(c, rid, patch)
            c.execute("COMMIT")
        except sqlite3.IntegrityError:
            with contextlib.suppress(sqlite3.Error):
                c.execute("ROLLBACK")
            raise ControlError("busy", "rutin zaten çalışıyor (tekil çalışma kilidi)") from None
        except sqlite3.Error as e:
            with contextlib.suppress(sqlite3.Error):
                c.execute("ROLLBACK")
            raise ControlError("internal", f"rutin kaydı başlatılamadı: {type(e).__name__}") from None
        run = repo.get_run(c, run_id)
        assert run is not None
        return run

    def _execute(self, row: dict[str, Any], entry: ActiveRun, trigger: str) -> None:
        rid, run_id = entry.routine_id, entry.run_id
        status = "error"
        exit_code: int | None = None
        error: str | None = None
        output = ""
        limited = False
        proc: subprocess.Popen | None = None
        tmp = None
        try:
            cwd = validate_cwd(row.get("cwd"), self.cfg)
            action = row.get("action") or "command"
            if action == "agent":
                cmd, args, extra = validate_agent(row.get("profile"), row.get("prompt"), self.cfg)
                from ..terminal.profiles import build_argv, expand_env, profile_tool  # noqa: PLC0415
                with contextlib.suppress(Exception):  # Purrdesk açıkken kurulan claude da bulunsun (terminaldeki gibi)
                    from ..setup.pathenv import refresh_process_path  # noqa: PLC0415
                    refresh_process_path()
                # build_argv: UTF-8 başlangıç satırı; yoksa Türkçe harfler geçmişte bozuk görünürdü
                exe, *args = [a for a in build_argv({"command": cmd, "args": args}) if a.lower() != "-noexit"]
                tool = profile_tool(str(row.get("profile")), self.cfg.profiles.get(row.get("profile")) or {})
                account = self._account_for(tool, self._picked().get(rid)) if tool and self._account_for is not None else None
                env = clean_env(expand_env({**extra, **((account.env or {}) if account is not None else {})}))
                env["MASA_FIRST_PROMPT"] = str(row.get("prompt") or "")
                env["MASA_SESSION_ID"] = repo.run_session_id(run_id) or ""
                env["MASA_ROUTINE"] = "1"  # oturum "sıra sende" bildirimi üretmesin; bitişi rutin bildirir
            else:
                exe, args = validate_command(row.get("command"), _args_of(row))
                env = clean_env()
            tmp = tempfile.TemporaryFile()
            proc = self._spawn(
                [exe, *args], stdin=subprocess.DEVNULL, stdout=tmp, stderr=subprocess.STDOUT, cwd=str(cwd),
                env=env, shell=False, creationflags=spawn_flags(),
            )
            with self._lock:
                entry.proc = proc
                cancelled_before = entry.cancel
                if cancelled_before or self.is_kill_switch():
                    if not entry.cancel:
                        entry.cancel, entry.cancel_reason = True, "acil durdurma (kill-switch)"
            if cancelled_before:
                _kill_tree(proc)
            timed_out = False
            timeout = row.get("timeout_s") or DEFAULT_TIMEOUT_S
            try:
                exit_code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_tree(proc)
                with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                    proc.wait(timeout=3)
                exit_code = proc.poll()
            output = self._read_answer(tmp) if action == "agent" else self._read_output(tmp, MAX_OUTPUT_SUMMARY)
            with self._lock:
                cancelled = entry.cancel
                reason = entry.cancel_reason
            if timed_out:
                status, error = "timeout", f"zaman aşımı ({timeout} sn)"
            elif cancelled or self.is_kill_switch():
                status, error = "cancelled", mask_output(reason or "durduruldu", self.cfg, 300)
            elif exit_code == 0:
                status, error = "ok", None
            else:
                status, error = "error", f"çıkış kodu {exit_code}"
                limited = action == "agent" and limit_message(output)
        except ControlError as e:
            status, error = "error", mask_output(e.message, self.cfg, 400)
        except Exception as e:  # noqa: BLE001 - beklenmeyen hata; ham çıktı/istek loglanmaz
            status, error = "error", f"{type(e).__name__}: {mask_output(str(e), self.cfg, 300)}"
        finally:
            if proc is not None and proc.poll() is None:
                _kill_tree(proc)
            if tmp is not None:
                with contextlib.suppress(OSError):
                    tmp.close()
            duration_ms = max(0, int((self._mono() - entry.started_mono) * 1000))
            try:
                self._finish(rid, run_id, status, exit_code, duration_ms, output, error, trigger, limited=limited)
            except Exception:  # noqa: BLE001
                LOG.error("rutin tamamlanma kaydı yazılamadı")

    def _read_answer(self, tmp: Any) -> str:
        """Ajanın yanıtı; sığmayan uzun yanıtın yalnız sonu kalır ve başındaki "[…]" kesildiğini söyler."""
        text = self._read_output(tmp, OUTPUT_MAX_BYTES)
        room = AGENT_OUTPUT_CHARS - len(CUT_MARK)
        return text if len(text) <= AGENT_OUTPUT_CHARS else CUT_MARK + text[-room:]

    def _read_output(self, tmp: Any, limit: int) -> str:
        try:
            tmp.flush()
            tmp.seek(0, os.SEEK_END)
            size = tmp.tell()
            tmp.seek(max(0, size - OUTPUT_MAX_BYTES))
            raw = tmp.read(OUTPUT_MAX_BYTES)
        except OSError:
            return ""
        return mask_output(raw.decode("utf-8", errors="replace"), self.cfg, limit)

    def _finish(self, rid: str, run_id: str, status: str, exit_code: int | None, duration_ms: int, output: str,
                error: str | None, trigger: str, *, limited: bool = False) -> None:
        finished = self._now_ms()
        safe_output = mask_output(output, self.cfg, AGENT_OUTPUT_CHARS)  # uzunluk okunurken sınırlandı
        safe_error = mask_output(error, self.cfg, 400) if error else None
        with self._lock:
            entry = self._active.get(rid)
            if entry is not None and entry.run_id == run_id:
                self._active.pop(rid, None)
            # Arayüz yalnız dizinin ilk hatasını bildirir; limit dolu kaldıkça her çalışma yeniden bildirim olmasın.
            again = limited and rid in self._limited
            (self._limited.add if limited else self._limited.discard)(rid)

        news: list[p.RoutineFinished] = []

        def op(c: sqlite3.Connection) -> None:
            news.clear()
            try:
                c.execute("BEGIN IMMEDIATE")
                repo.finish_run(c, run_id, status=status, finished_at=finished, exit_code=exit_code,
                                duration_ms=duration_ms, output_summary=safe_output, error=safe_error)
                cur = repo.get_routine_row(c, rid)
                if cur is not None:
                    old_failures = int(cur.get("failure_count") or 0)
                    # Dolu limit rutinin kusuru değildir: sayılsaydı saatlik rutin birkaç saatte kapanır, limit
                    # sıfırlanınca da geri açılmazdı.
                    failed = status in ("error", "timeout") and not limited
                    new_failures = old_failures + 1 if failed else (0 if status == "ok" else old_failures)
                    patch: dict[str, Any] = {
                        "last_status": status,
                        "last_error": safe_error if status in ("error", "timeout", "cancelled") else None,
                        "failure_count": new_failures,
                        "updated_at": finished,
                    }
                    is_once = cur.get("schedule") == "once" and trigger == "schedule"
                    if status == "overlap":
                        # eşzamanlılık denemesi rutinin durumunu bozmasın
                        repo.finish_run(c, run_id, status="overlap", finished_at=finished, exit_code=None,
                                        duration_ms=duration_ms, output_summary="", error=safe_error)
                    elif is_once:
                        if cur.get("next_run_at") is None:  # çalışırken yeni saat verildiyse o saat geçerli kalır
                            patch["enabled"] = False
                    elif failed:
                        max_failures = int(cur.get("max_failures") or MAX_FAILURES)
                        if new_failures >= max_failures and bool(cur.get("enabled")):
                            patch["enabled"] = False
                            patch["next_run_at"] = None
                            patch["last_error"] = mask_output(
                                f"art arda {new_failures} hata: otomatik kapatıldı ({safe_error or ''})",
                                self.cfg, 400,
                            )
                    repo.update_routine_fields(c, rid, patch)
                    repo.prune_runs(c, rid)
                    if status != "overlap":
                        news.append(p.RoutineFinished(
                            routine_id=rid, name=cur["name"], action=cur["action"], trigger=trigger, status=status,
                            failures=max(new_failures, 2) if again else new_failures,
                            disabled=failed and not is_once and patch.get("enabled") is False))
                c.execute("COMMIT")
            except sqlite3.Error:
                with contextlib.suppress(sqlite3.Error):
                    c.execute("ROLLBACK")
                raise
        if not self._record(rid, run_id, op, news):
            with self._lock:
                self._unsaved.append((rid, run_id, op, news))

    def _save_unsaved(self) -> None:
        """Veritabanı bir an yazılamadıysa bitiş kaydı burada yeniden denenir; yoksa çalışma "sürüyor" kalır, rutin de
        uygulama yeniden başlayana dek çalışmazdı."""
        with self._lock:
            waiting, self._unsaved = self._unsaved, []
        for i, item in enumerate(waiting):
            if not self._record(*item):
                with self._lock:
                    self._unsaved = waiting[i:] + self._unsaved
                return

    def _record(self, rid: str, run_id: str, op: Any, news: list[p.RoutineFinished]) -> bool:
        try:
            self._with(op, write=True)
        except (ControlError, sqlite3.Error) as e:
            LOG.warning("rutin geçmişi yazılamadı: %s (%s)", rid, type(e).__name__)
            return False
        loop = self._loop_ref
        if self._on_session_end is not None and loop is not None and (sid := repo.run_session_id(run_id)) is not None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._on_session_end, sid)
        if self.hub is not None and loop is not None and news:
            with contextlib.suppress(RuntimeError):  # döngü kapandı: uygulama kapanıyor
                loop.call_soon_threadsafe(self.hub.publish, "routine.finished", news[0])
        return True

    def wait_for_run(self, run_id: str, timeout: float = 10.0) -> p.RoutineRun | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self._with(lambda c: repo.get_run(c, run_id), write=False)
            if run is None or run.status != "running":
                return run
            time.sleep(0.05)
        return self._with(lambda c: repo.get_run(c, run_id), write=False)

    # --- async yaşam döngüsü ---

    async def start(self) -> None:
        self._loop_ref = asyncio.get_running_loop()
        if self._task is None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self.recover_stale)
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await asyncio.to_thread(self.stop_all, "daemon kapanıyor")
        await asyncio.to_thread(self._save_unsaved)

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # noqa: BLE001
                LOG.exception("rutin zamanlayıcı turu başarısız")
            await asyncio.sleep(self.poll_s)


def limit_message(text: str) -> bool:
    """Ajan, limiti dolduğu için mi durdu? (terminaldeki geçişle aynı ileti deseni; yalnız yanıtın sonu)"""
    from ..terminal.profiles import _LIMIT_RE  # noqa: PLC0415

    return _LIMIT_RE.search(text[-LIMIT_TAIL_CHARS:]) is not None


def _args_of(row: dict[str, Any]) -> list[str]:
    raw = row.get("args")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(row.get("args_json"), str):
        try:
            val = json.loads(row["args_json"])
            return [str(x) for x in val] if isinstance(val, list) else []
        except ValueError:
            return []
    return []


def routine_account(st: Any, tool: str, chosen: str | None = None) -> Any:
    """Rutinde seçilen hesap; seçilmemişse terminaldeki gibi aracın varsayılanı (otomatik geçiş açıksa ve doluysa sıradaki)."""
    from .. import account_info  # noqa: PLC0415

    accounts = [a for a in getattr(st.config, "accounts", ()) if a.tool == tool]
    if chosen:
        account = next((a for a in accounts if a.id == chosen), None)
        if account is None:  # silinmiş: iş sessizce başka hesapta çalışmasın
            raise ControlError("bad_request", NO_ACCOUNT)
        return account
    if not accounts:
        return None
    first = next((a for a in accounts if getattr(a, "default", False)), accounts[0])
    switch = getattr(st.config, "account_switch", None)
    terminals = getattr(st, "terminals", None)
    if switch is None or not switch.auto or terminals is None or len(accounts) < 2:
        return first
    usage, logged = terminals._account_state()
    picked = account_info.pick_account(accounts, tool, first.id, usage=usage, logged_in=logged, switch=switch)
    return next((a for a in accounts if a.id == picked), first)


def end_session(st: Any, sid: str) -> None:
    """Durdurulan ya da süresi dolan rutinin oturumu ana ekranda "çalışıyor" kalmasın."""
    agents = st.agents
    if any(a.session_id == sid and a.terminal_id is None for a in agents.list()):
        agents.apply(p.AgentEvent(kind="session.end", session_id=sid, provider="claude", ts=agents.now_fn(), source="hook",
                                  confidence="external", detail={}))


def setup_routines(app: Any) -> RoutineService:
    st = app.state
    svc = RoutineService(st.config, st.db, st.hub, account_for=lambda tool, chosen: routine_account(st, tool, chosen),
                         on_session_end=lambda sid: end_session(st, sid))
    st.routines = svc
    st.hub.register("routines.list", svc.list, blocking=True)
    st.hub.register("routines.create", svc.create, blocking=True)
    st.hub.register("routines.update", svc.update, blocking=True)
    st.hub.register("routines.delete", svc.delete, blocking=True)
    st.hub.register("routines.run_now", svc.run_now, blocking=True)
    st.hub.register("routines.runs", svc.runs, blocking=True)
    st.hub.register("routines.stop", svc.stop_one, blocking=True)
    prev_settings_set = st.hub.handlers.get("settings.set")

    def settings_set(params: Any) -> Any:
        result = prev_settings_set(params) if prev_settings_set is not None else None
        value = getattr(params, "value", None)
        if getattr(params, "key", None) == KILL_SWITCH_KEY and isinstance(value, bool):
            svc.set_kill_switch(value)
        return result

    # UI ve diğer istemciler kill-switch'i settings.set ile yazar; servis yöntemi hemen çağrılmalı.
    st.hub.register("settings.set", settings_set, blocking=True)
    app.router.add_event_handler("startup", svc.start)
    app.router.add_event_handler("shutdown", svc.stop)
    return svc
