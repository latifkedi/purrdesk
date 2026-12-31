"""P27: oturum geri yükleme (Ö8). Açık terminallerin düzeni periyodik ve her değişimde SQLite'a yazılır ('current');
daemon açılışında önceki çalışmanın son görüntüsü 'pending' olur ve arayüze "Son düzeni geri yükle" önerisi gider.

Kayıtta yalnız üst veri var (profil, proje/worktree kimliği, hesap kimliği, klasör, sekme adı, Claude oturum kimliği);
terminal içeriği, prompt, token yok. Sekme/bölme düzeni arayüzün `terminal_layout` ayarından kopyalanır.
"""

import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from . import account_info, protocol as p
from .ws_control import ControlError

LOG = logging.getLogger("masa.restore")
SAVE_INTERVAL_S = 15.0
DEBOUNCE_S = 1.0
MAX_ITEMS = 64
LAYOUT_KEY = "terminal_layout"


def _now() -> int:
    return int(time.time() * 1000)


def _leaves(shape: Any) -> int:
    return _leaves(shape.get("a")) + _leaves(shape.get("b")) if isinstance(shape, dict) else 1


def _drop_leaf(shape: Any, i: int) -> Any:
    """Bölme diziliminden i. yaprağı kaldırır, komşusu yerini doldurur (arayüzde tiles.ts removeLeaf)."""
    if not isinstance(shape, dict):
        return shape
    a, b = shape.get("a"), shape.get("b")
    n = _leaves(a)
    if i < n:
        return {**shape, "a": _drop_leaf(a, i)} if isinstance(a, dict) else b
    return {**shape, "b": _drop_leaf(b, i - n)} if isinstance(b, dict) else a


def remap_layout(layout: Any, ids: dict[str, str]) -> Any:
    """Sekme düzenindeki eski terminal kimliklerini yenileriyle değiştirir; açılamayanlar düşer, boş sekme kalkar."""
    tabs = layout.get("tabs") if isinstance(layout, dict) else None
    out = []
    for tab in tabs if isinstance(tabs, list) else []:
        if not isinstance(tab, dict) or not isinstance(tab.get("panes"), list):
            continue
        if not any(isinstance(x, str) and x in ids for x in tab["panes"]):
            continue
        # Tarayıcı bölmesinin kimliği yeniden açılışta değişmez; arayüz onu açmadıysa düzenden kendisi düşürür.
        kept = {x: ids.get(x, x) for x in tab["panes"] if isinstance(x, str) and (x in ids or x.startswith("page:"))}
        panes = list(kept.values())
        # Açılamayan terminalin bölmesi dizilimden de çıkar; yoksa sayı tutmaz, bütün yerleşim eşit dizilime dönerdi.
        shape = tab.get("shape")
        if isinstance(shape, dict) and _leaves(shape) == len(tab["panes"]):
            for i in reversed([i for i, x in enumerate(tab["panes"]) if not (isinstance(x, str) and x in kept)]):
                shape = _drop_leaf(shape, i)
            tab = {**tab, "shape": shape}
        focus = kept.get(tab.get("focus")) if isinstance(tab.get("focus"), str) else None
        # old_id: arayüz bölme oranlarını eski sekme kimliğiyle saklar, yenisine taşır
        out.append({**tab, "id": f"tab-r-{next(v for k, v in kept.items() if k in ids)}", "old_id": tab.get("id"), "panes": panes, "focus": focus if focus in panes else panes[0]})
    return {"tabs": out}


class LayoutKeeper:
    def __init__(self, hub: Any, db: Any, terminals: Any, cfg: Any, project_roots: Any, home: Path | None = None,
                 interval: float = SAVE_INTERVAL_S) -> None:
        self.hub, self.db, self.terminals, self.cfg = hub, db, terminals, cfg
        self.project_roots, self.home, self.interval = project_roots, home, interval
        self.frozen = False  # kapanışta: terminaller kapanırken boş görüntü yazılmasın
        self.running = False  # aynı anda tek geri yükleme
        self._task: asyncio.Task | None = None
        self._debounce: asyncio.TimerHandle | None = None

    # --- kayıt ---

    def capture(self) -> list[dict[str, Any]]:
        items = []
        profiles = getattr(self.cfg, "profiles", {})
        for t in list(self.terminals.terminals.values())[:MAX_ITEMS]:
            if t.session.exited or t.seal == "done":
                continue
            hidden = bool(getattr(t, "hidden", False))  # P30: gizli oturumun başlığı (prompt olabilir) yazılmaz
            profile = "claude" if t.profile in ("claude-surdur", "claude-ilk") and "claude" in profiles else t.profile
            if profile == "codex-surdur" and "codex" in profiles:
                profile = "codex"
            started_at = getattr(t, "started_at", None)
            items.append({"key": t.id, "profile": profile, "project_id": t.project_id, "worktree_id": t.worktree_id,
                          "account_id": t.account_id, "account_label": t.account_label,
                          "title": profile if hidden else t.title, "hidden": hidden,
                          "user_title": None if hidden else getattr(t, "user_title", None),
                          "cwd": str(t.cwd), "session_id": t.last_session_id,
                          "started_at": started_at if isinstance(started_at, int) else None})
        return items

    def save(self, clean: bool = False) -> None:
        if self.frozen:
            return
        items = self.capture()
        if not items:
            self.db.delete_layout("current")  # kullanıcı hepsini kapattı: önerilecek düzen yok
            return
        layout = self.db.settings().get(LAYOUT_KEY)
        self.db.save_layout("current", _now(), clean, json.dumps(items), json.dumps(layout) if layout else None)

    def changed(self) -> None:
        """Terminal açıldı/kapandı/adlandı/oturum bağlandı: kısa gecikmeyle kaydet (art arda olaylar tek yazım)."""
        if self.frozen:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.save()
            return
        if self._debounce is not None:
            self._debounce.cancel()
        self._debounce = loop.call_later(DEBOUNCE_S, self._safe_save)

    def _safe_save(self) -> None:
        try:
            self.save()
        except Exception as e:  # noqa: BLE001 - kayıt hatası terminali etkilemez
            LOG.warning("düzen kaydedilemedi (%s)", type(e).__name__)

    def _running_terminals(self) -> bool:
        return any(not getattr(t.session, "exited", False) for t in self.terminals.terminals.values())

    def shutdown(self, _kill: bool = False, *, clean: bool | None = None) -> None:
        """Temiz kapanış: son görüntü yazılır. `clean` verilmezse daemon.shutdown nazik kapanışı sayılır."""
        self._safe_save_clean(clean=True if clean is None else clean)
        self.frozen = True
        if self._debounce is not None:
            self._debounce.cancel()

    def _safe_save_clean(self, *, clean: bool = True) -> None:
        try:
            self.save(clean=clean)
        except Exception as e:  # noqa: BLE001
            LOG.warning("düzen kaydedilemedi (%s)", type(e).__name__)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if not self.frozen:  # uvicorn'un kendi kapanışı (daemon.shutdown kancası çalışmadan)
            # Açık terminaller varsa (SIGBREAK / ani çıkış) Job onları öldürecek: temiz işareti yazma.
            self.shutdown(clean=not self._running_terminals())
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            self._safe_save()

    # --- öneri ---

    def _pending(self) -> tuple[int, bool, list[dict[str, Any]], Any] | None:
        row = self.db.get_layout("pending")
        if row is None:
            return None
        saved_at, clean, tjson, ljson = row
        try:
            items = json.loads(tjson)
            layout = json.loads(ljson) if ljson else None
            if not isinstance(items, list) or not all(isinstance(x, dict) and isinstance(x.get("key"), str)
                                                       and isinstance(x.get("profile"), str) for x in items):
                raise ValueError("biçim")
        except (ValueError, TypeError):
            LOG.warning("bozuk geri yükleme kaydı silindi")
            self.db.delete_layout("pending")
            return None
        if not items:
            self.db.delete_layout("pending")
            return None
        return saved_at, clean, items, layout

    def _check(self, raw: dict[str, Any], seen: set[str]) -> tuple[p.RestoreItem, str | None]:
        """Kaydı denetler: açılamayacaksa `problem`, farkla açılacaksa `note`; Claude oturumu sürdürülecekse kimlik."""
        from .accounts import login_state

        s = lambda k: raw.get(k) if isinstance(raw.get(k), str) and raw.get(k) else None  # noqa: E731
        profile, pid, acc_id, sid = raw["profile"], s("project_id"), s("account_id"), s("session_id")
        if profile in ("claude-surdur", "claude-ilk") and "claude" in self.cfg.profiles:
            profile = "claude"
        problem = None
        notes: list[str] = []
        cwd = s("cwd") or ""
        if profile not in self.cfg.profiles:
            problem = "profil artık yok"
        elif pid is not None and (roots := self.project_roots()) and pid not in roots:
            problem = "proje bulunamadı (klasör silinmiş ya da gizli)"
        elif cwd and not Path(cwd).is_dir():
            chef = getattr(self.cfg, "chef_cwd", None) if pid is None else None
            if chef is not None and Path(chef).is_dir():
                cwd = str(chef)
                notes.append("eski çalışma klasörü bulunamadı; güncel şef klasöründe açılacak")
            else:
                problem = "klasör silinmiş"
        elif not cwd and pid is None:
            chef = getattr(self.cfg, "chef_cwd", None)
            if chef is not None and Path(chef).is_dir():
                cwd = str(chef)
        accounts = {a.id: a for a in getattr(self.cfg, "accounts", ())}
        acc = accounts.get(acc_id) if acc_id else None
        if problem is None and acc_id and acc is None:
            notes.append("hesap silinmiş; varsayılan ortamla açılacak")
            acc_id = None
        elif problem is None and acc is not None and login_state(acc, home=self.home) is False:
            notes.append("hesapta giriş yok; terminalde giriş yapın")
        tool = acc.tool if acc else ("claude" if profile.startswith("claude") else "codex" if profile == "codex" else None)
        resume_sid = None
        if problem is None and tool == "claude":
            cfg_dir = account_info.claude_config_dir(acc, self.home)
            if not sid and raw.get("hidden") is not True and isinstance(raw.get("started_at"), int):
                sid = account_info.find_latest_session(cfg_dir, cwd, since_ms=raw["started_at"], exclude=seen)
            if sid:
                if sid in seen:
                    notes.append("aynı oturum başka sekmede sürdürülüyor; yeni oturum açılacak")
                    if profile == "claude-devam" and "claude" in self.cfg.profiles:
                        profile = "claude"  # `claude -c` aynı konuşmayı ikinci kez açardı
                elif account_info.find_session(cfg_dir, cwd, sid) is None:
                    notes.append("önceki oturum dosyası bulunamadı; Claude yeni oturumla açılacak")
                else:
                    resume_sid = sid
                    seen.add(sid)
            else:
                notes.append("önceki konuşma kaydı bulunamadı; Claude yeni oturumla açılacak")
        elif problem is None and tool == "codex" and profile == "codex" and sid and "codex-surdur" in self.cfg.profiles:
            if sid in seen:
                notes.append("aynı oturum başka sekmede sürdürülüyor; yeni oturum açılacak")
            elif account_info.find_codex_session(account_info.codex_home(acc, self.home), sid) is None:
                notes.append("önceki oturum dosyası bulunamadı; Codex yeni oturumla açılacak")
            else:
                resume_sid = sid
                seen.add(sid)
        item = p.RestoreItem(key=raw["key"][:128] or "?", profile=profile, project_id=pid, worktree_id=s("worktree_id"),
                             account_id=acc_id, account_label=s("account_label"), title=(s("title") or profile)[:80],
                             user_title=None if raw.get("hidden") is True else s("user_title"),
                             cwd=cwd, resume=resume_sid is not None, problem=problem,
                             hidden=raw.get("hidden") is True,
                             note="; ".join(notes) or None)
        return item, resume_sid

    def _busy_sessions(self) -> set[str]:
        return {t.last_session_id for t in self.terminals.terminals.values()
                if t.last_session_id and not t.session.exited}

    def _evaluate(self) -> tuple[p.RestoreOffer, list[str | None], Any] | None:
        got = self._pending()
        if got is None:
            return None
        saved_at, clean, raws, layout = got
        seen = self._busy_sessions()  # şu an açık bir terminalde süren oturum ikinci kez sürdürülmez
        # Aynı oturum iki terminalde kayıtlıysa (limit dolunca öteki hesapta sürdürülen iş) sonradan açılan sürdürür: eski
        # terminalin hesabındaki döküm geçiş anında kalmıştır. Kimliği bilinmeyenler en sonda oturum arar; başkasınınkini almaz.
        def order(i: int) -> tuple[bool, int]:
            started = raws[i].get("started_at")
            return not raws[i].get("session_id"), -started if isinstance(started, int) else 0

        done = {i: self._check(raws[i], seen) for i in sorted(range(len(raws)), key=order)}
        checked = [done[i] for i in range(len(raws))]
        offer = p.RestoreOffer(saved_at=saved_at, clean=clean, items=[c[0] for c in checked])
        return offer, [c[1] for c in checked], layout

    def offer(self) -> p.RestoreOffer | None:
        got = self._evaluate()
        return got[0] if got is not None else None

    async def offer_async(self) -> p.RestoreOffer | None:
        return await asyncio.to_thread(self.offer)

    # --- komutlar ---

    async def run(self, _params: Any = None) -> p.RestoreResult:
        if self.running:
            raise ControlError("bad_request", "geri yükleme zaten sürüyor")
        self.running = True
        try:
            got = await asyncio.to_thread(self._evaluate)
            if got is None:
                raise ControlError("not_found", "geri yüklenecek düzen yok")
            offer, sids, layout = got
            self.db.delete_layout("pending")  # iki kez geri yüklenmesin (kısmi hatada da)
            opened: list[p.RestoreOpened] = []
            failed: list[p.RestoreFailure] = []
            ids: dict[str, str] = {}
            for item, sid in zip(offer.items, sids, strict=True):
                if item.problem:
                    failed.append(p.RestoreFailure(key=item.key, reason=item.problem))
                    continue
                try:
                    term = await self.terminals.open_restored(item, sid)
                except ControlError as e:
                    failed.append(p.RestoreFailure(key=item.key, reason=e.message))
                    continue
                except Exception as e:  # noqa: BLE001 - kalanlar yine açılsın
                    LOG.warning("geri yükleme: terminal açılamadı (%s)", type(e).__name__)
                    failed.append(p.RestoreFailure(key=item.key, reason="terminal açılamadı"))
                    continue
                ids[item.key] = term.id
                opened.append(p.RestoreOpened(key=item.key, terminal=term, note=item.note))
            LOG.info("geri yükleme: %d açıldı, %d hata", len(opened), len(failed))
            self.hub.publish("restore.changed", p.RestoreChanged(offer=None))
            return p.RestoreResult(opened=opened, failed=failed, layout=remap_layout(layout, ids))
        finally:
            self.running = False

    async def dismiss(self, _params: Any = None) -> p.Empty:
        self.db.delete_layout("pending")
        self.hub.publish("restore.changed", p.RestoreChanged(offer=None))
        return p.Empty()


def setup_restore(app: FastAPI) -> LayoutKeeper:
    st = app.state
    keeper = LayoutKeeper(st.hub, st.db, st.terminals, st.config, st.vault.folders)
    st.restore = keeper
    st.db.promote_layout()  # önceki çalışmanın son görüntüsü öneri olur (temiz kapanış ya da çökme)
    prev_change = st.terminals.on_change

    def on_change() -> None:
        prev_change()
        keeper.changed()

    st.terminals.on_change = on_change
    st.hub.register("restore.run", keeper.run)
    st.hub.register("restore.dismiss", keeper.dismiss)
    st.hub.register_snapshot("restore", keeper.offer_async)
    # terminal kapanış kancasından ÖNCE: kill_terminals ile kapanan terminaller görüntüyü boşaltmasın
    st.hub.shutdown_hooks.insert(0, keeper.shutdown)
    app.router.add_event_handler("startup", keeper.start)
    app.router.add_event_handler("shutdown", keeper.stop)
    return keeper
