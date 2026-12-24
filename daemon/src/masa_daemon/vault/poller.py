"""Vault yoklayıcısı (K16): izlenen küme saniyede bir `mtime + boyut` ile taranır, değişen dosya
yeniden okunur, türetilen veri değiştiyse olay yayılır. Plan §4.7.

Okuma hatası daemon'u düşürmez ama FAIL-CLOSED'dur: o notun önceki içeriği hemen yayından kalkar,
sonraki turda yeniden denenir. Günlüğe dosya içeriği, adı, yolu ya da proje adı girmez (§4.8);
yalnız hata türü ve sayı.
"""

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import protocol as p
from ..ws_control import ControlError, ControlHub
from . import gate
from .cards import (
    Card, card_rel_path, evaluate_text, is_card_path, is_closed, note_kind, parse_card, read_note, resolve_card_folder,
    skip_reason, to_project)
from .gate import fold_part
from .devir import parse_decisions, parse_handoff
from .inbox import append_inbox
from .limit import is_stale, read_limit
from .pano import parse_pano, project_key

LOG = logging.getLogger("masa.vault")
_DEFAULT_READ_NOTE = read_note
_DEFAULT_IS_CLOSED = is_closed
Sig = tuple[int | None, ...]
RECHECK_EVERY = 5  # tur: imzası değişmese de görünür notlar yeniden okunur (aynı imzayla E2->E4 kaçmasın)
HIDDEN_REMOVE_GRACE_TURNS = 3  # sil-yaz editörde gizli kart kaydı ardışık 3 tur yok görünmeden silinmez


def _name_key(name: str) -> str:
    """Pano proje adayı ile kart adının gevşek karşılaştırması: project_key (NFKC + casefold) üstüne Türkçe İ/ı
    farkı silinir ("ALFA GİZLİ" = "alfa gizli" = "Alfa Gızlı"); yalnız gizli ad süzgeci ve önek eşlemesi için."""
    return " ".join(project_key(name).replace("̇", "").replace("ı", "i").split())


def _sig_cacheable(vault_sig: Sig | None, s: Sig) -> bool:
    """ChangeTime/ctime okunamadıysa (None) önbellek kullanılmaz (fail-closed)."""
    return vault_sig is not None and None not in vault_sig and None not in s


@dataclass(frozen=True)
class HistoryFilterSnapshot:
    """Geçmiş sorgusu için tek kilit altında alınmış tutarlı anlık görüntü."""
    hidden_folders: tuple[Path, ...]
    hidden_projects: frozenset[str]
    visible_folders: dict[str, Path]
    restricted: bool


class Poller:
    def __init__(self, vault_root: Path, hub: ControlHub, clock: Callable[[], float] = time.time,
                 interval: float = 1.0, board_rel: str = "projeler/Yönetim/Yönetim - devir.md",
                 code_root: Path | None = None) -> None:
        self.root = vault_root
        self.code_root = code_root
        self.hub = hub
        self.clock = clock
        self.interval = interval
        self.pano_path = vault_root.joinpath(*board_rel.split("/"))
        self.limit_path = vault_root / ".runtime" / "limit.json"
        self._state_lock = threading.RLock()
        self._sig: dict[Path, Sig] = {}
        self._gate_cache: dict[Path, tuple[Any, Sig]] = {}
        self._vault_check_cache: dict[str, Any] = {}
        self._failed: set[Path] = set()
        self._cards: dict[Path, Card] = {}
        self._hidden_ids: dict[Path, frozenset[str]] = {}
        self._hidden_folders: dict[Path, tuple[Path, ...]] = {}
        self._hidden_stems: dict[Path, str] = {}
        self._uncertain_cards: set[Path] = set()
        self._skipped: dict[Path, str] = {}  # alanı eksik kart -> eksik (yalnız sayısı yayınlanır)
        self._closed_cards: set[Path] = set()
        self._missing_card_turns: dict[Path, int] = {}
        self._scan_restricted: bool = False
        self._restricted_logged: int = -1
        self._handoffs: dict[Path, p.Handoff] = {}
        self._decisions: dict[Path, list[str]] = {}
        self._tasks: list[p.Task] = []  # pano ham satırları; yalnız tasks() süzgecinden çıkar
        self._turn = 0
        self._hidden_logged = 0
        self._limit: p.Limit | None = None  # limit.json yoksa uydurma değer yok
        self._deduped: set[Path] = set()  # aynı klasör nedeniyle elenen kopya kartlar (gizli sayılmaz)
        self._dup_warned: set[Path] = set()
        self._pub_projects: list[p.Project] = []
        self._pub_skipped: p.SkippedCards | None = None
        self._pub_details: dict[str, p.ProjectDetail] = {}
        self._pub_tasks: list[p.Task] = []
        self._pub_limit: p.Limit | None = None
        self._runner: asyncio.Task | None = None
        self.last_project_id: str | None = None
        self.git_of: Callable[[str], p.GitStatus | None] = lambda _id: None  # wiring.py git yoklayıcısına bağlar
        self.refresh(publish=False)

    # --- okuma ---

    def _scan(self) -> tuple[dict[Path, Sig], set[Path], bool, Sig | None]:
        sig, closed_cards, scan_restricted, vault_sig = gate.scan_projeler(
            self.root,
            kind_fn=note_kind,
            vault_check_cache=self._vault_check_cache,
        )
        if os.path.lexists(self.limit_path):
            try:
                st = os.lstat(self.limit_path)
                sig[self.limit_path] = gate.stat_sig(st, self.limit_path)
            except OSError:
                pass
        return sig, closed_cards, scan_restricted, vault_sig

    def _has_hidden_card_state(self, path: Path) -> bool:
        return (
            path in self._hidden_folders
            or path in self._hidden_ids
            or path in self._hidden_stems
            or path in self._uncertain_cards
        )

    def _drop(self, path: Path, *, keep_hidden: bool = False) -> None:
        with self._state_lock:
            if keep_hidden:
                prev_card = self._cards.get(path)
                if prev_card is not None:
                    pf = resolve_card_folder(prev_card.folder, self.code_root)
                    if pf is not None:
                        prev_fs = self._hidden_folders.get(path, ())
                        if pf not in prev_fs:
                            self._hidden_folders[path] = (*prev_fs, pf)
                    prev_ids = self._hidden_ids.get(path, frozenset())
                    self._hidden_ids[path] = prev_ids | {fold_part(prev_card.id)}
                    self._hidden_stems[path] = fold_part(path.stem)
            self._cards.pop(path, None)
            self._skipped.pop(path, None)
            if not keep_hidden:
                self._hidden_ids.pop(path, None)
                self._hidden_folders.pop(path, None)
                self._hidden_stems.pop(path, None)
                self._uncertain_cards.discard(path)
            self._handoffs.pop(path, None)
            self._decisions.pop(path, None)
            if path == self.pano_path:
                self._tasks = []
            if path == self.limit_path:
                self._limit = None

    def _commit_hidden_card(
        self,
        path: Path,
        res: gate.GateResult,
        abs_folders: tuple[Path, ...],
        uncertain: bool,
    ) -> None:
        with self._state_lock:
            self._drop(path, keep_hidden=uncertain)
            if res.all_ids:
                prev_ids = self._hidden_ids.get(path, frozenset()) if uncertain else frozenset()
                self._hidden_ids[path] = prev_ids | frozenset(fold_part(i) for i in res.all_ids)
            if abs_folders:
                if uncertain and path in self._hidden_folders:
                    merged = list(self._hidden_folders[path])
                    for f in abs_folders:
                        if f not in merged:
                            merged.append(f)
                    self._hidden_folders[path] = tuple(merged)
                else:
                    self._hidden_folders[path] = abs_folders
            elif not uncertain:
                self._hidden_folders.pop(path, None)
            self._hidden_stems[path] = fold_part(path.stem)
            if uncertain:
                self._uncertain_cards.add(path)
            else:
                self._uncertain_cards.discard(path)

    def _note_skipped(self, path: Path, text: str | None, res: gate.GateResult) -> None:
        reason = skip_reason(path, text, res)
        if reason is not None:
            with self._state_lock:
                self._skipped[path] = reason

    def _load(self, path: Path, now_ms: int) -> None:
        if path == self.limit_path:
            lim = read_limit(path, now_ms)
            with self._state_lock:
                self._limit = lim
            return
        kind = note_kind(path)
        if not kind:
            self._drop(path)
            return
        if read_note is _DEFAULT_READ_NOTE:
            if is_closed is not _DEFAULT_IS_CLOSED and is_closed(self.root, path):
                with self._state_lock:
                    self._drop(path, keep_hidden=(kind == "card"))
                    if kind == "card":
                        self._uncertain_cards.add(path)
                return
            raw = gate.read_note_bytes(path, gate.MAX_NOTE_BYTES, vault_root=self.root)
            res = gate.evaluate_bytes(raw, limit=gate.MAX_NOTE_BYTES)
            if not res.visible:
                if kind == "card":
                    abs_strs, uncertain = gate.extract_hidden_folders_bytes(raw, res, limit=gate.MAX_NOTE_BYTES)
                    abs_folders = tuple(pf for f in abs_strs if (pf := resolve_card_folder(f, self.code_root)) is not None)
                    self._commit_hidden_card(path, res, abs_folders, uncertain)
                    self._note_skipped(path, gate.decode_note_bytes(raw, limit=gate.MAX_NOTE_BYTES), res)
                else:
                    self._drop(path)
                return
            text = gate.decode_note_bytes(raw, limit=gate.MAX_NOTE_BYTES) or ""
        else:
            if is_closed(self.root, path):
                with self._state_lock:
                    self._drop(path, keep_hidden=(kind == "card"))
                    if kind == "card":
                        self._uncertain_cards.add(path)
                return
            text = read_note(path)
            res = evaluate_text(text)
            if not res.visible:
                if kind == "card":
                    raw_enc = text.encode("utf-8", errors="replace")
                    abs_strs, uncertain = gate.extract_hidden_folders_bytes(raw_enc, res, limit=gate.MAX_NOTE_BYTES)
                    abs_folders = tuple(pf for f in abs_strs if (pf := resolve_card_folder(f, self.code_root)) is not None)
                    self._commit_hidden_card(path, res, abs_folders, uncertain)
                    self._note_skipped(path, text, res)
                else:
                    self._drop(path)
                return
        card = parse_card(path, text) if kind == "card" and is_card_path(path) else None
        handoff = parse_handoff(text) if kind == "devir" else None
        decisions = parse_decisions(text) if kind == "kararlar" else None
        tasks = parse_pano(text) if kind == "devir" and path == self.pano_path else None
        with self._state_lock:
            self._drop(path)  # okuma ve ayrıştırma başarılı oldu: eski kaydın yerine yenisi
            if card is not None:
                self._cards[path] = card
            elif kind == "card":
                self._note_skipped(path, text, res)
            if handoff is not None:
                self._handoffs[path] = handoff
            if decisions is not None:
                self._decisions[path] = decisions
            if tasks is not None:
                self._tasks = tasks

    def _card_path_of(self, path: Path) -> Path:
        if note_kind(path) == "card":
            return path
        return path.with_name(path.stem.rsplit(" - ", 1)[0] + ".md")

    def _scan_and_load(self) -> tuple[list[Path], float, int]:
        """Engelleyici dosya tarama ve okuma adımı (olay döngüsü dışında çalışabilir)."""
        now = self.clock()
        now_ms = int(now * 1000)
        sig, closed_cards, scan_restricted, vault_sig = self._scan()
        self._turn += 1
        with self._state_lock:
            for path in sig:
                self._missing_card_turns.pop(path, None)
            for path in closed_cards:
                self._missing_card_turns.pop(path, None)
            recheck = (
                set(self._cards) | set(self._handoffs) | set(self._decisions)
                if self._turn % RECHECK_EVERY == 0
                else set()
            )
            prev_paths = set(self._sig) | set(self._gate_cache)
            prev_closed = set(self._closed_cards)
            pending_missing = set(self._missing_card_turns)
        changed = [
            path for path, s in sig.items()
            if not _sig_cacheable(vault_sig, s)
            or self._gate_cache.get(path) != (vault_sig, s)
            or path in recheck
        ]
        removed = [path for path in prev_paths if path not in sig]
        cleared_closed = [path for path in prev_closed if path not in sig and path not in closed_cards]
        kept = dict(sig)
        loaded: list[Path] = []
        for path in changed:
            try:
                self._load(path, now_ms)
                self._failed.discard(path)
                if _sig_cacheable(vault_sig, sig[path]):
                    self._gate_cache[path] = (vault_sig, sig[path])
                else:
                    self._gate_cache.pop(path, None)
                loaded.append(path)
            except Exception as e:  # fail-closed: eski görünür içerik kalkar, gizli klasör korunur, kısıtlı mod açılır
                is_card = note_kind(path) == "card"
                with self._state_lock:
                    self._drop(path, keep_hidden=is_card)
                    if is_card:
                        self._uncertain_cards.add(path)
                self._gate_cache.pop(path, None)
                if path not in self._failed:  # kalıcı hatada günlük şişmesin; ad/yol yazılmaz
                    LOG.warning("vault notu okunamadı (%s)", type(e).__name__)
                self._failed.add(path)
                loaded.append(path)  # ilgili olaylar (project.updated) yayılsın
                kept[path] = (-1,)  # gerçek imzayla hiç eşleşmez
        for path in removed:
            if path in closed_cards:
                self._gate_cache.pop(path, None)
                # Kapalı/hardlink/reparse karta dönüştü: son bilinen gizli klasör bellekte korunur
                self._drop(path, keep_hidden=(note_kind(path) == "card"))
                loaded.append(path)
        missing_paths = sorted(
            (set(removed) - closed_cards)
            | set(cleared_closed)
            | (pending_missing - set(sig) - closed_cards)
        )
        for path in missing_paths:
            self._gate_cache.pop(path, None)
            self._failed.discard(path)
            with self._state_lock:
                if note_kind(path) == "card" and self._has_hidden_card_state(path):
                    turns = self._missing_card_turns.get(path, 0) + 1
                    if turns < HIDDEN_REMOVE_GRACE_TURNS:
                        self._missing_card_turns[path] = turns
                        self._drop(path, keep_hidden=True)
                    else:
                        self._missing_card_turns.pop(path, None)
                        self._drop(path, keep_hidden=False)
                else:
                    self._missing_card_turns.pop(path, None)
                    self._drop(path, keep_hidden=False)
            loaded.append(path)
        with self._state_lock:
            self._closed_cards = set(closed_cards)
            self._scan_restricted = scan_restricted
            self._sig = kept
            restricted_count = len(self._uncertain_cards | self._closed_cards) + (1 if self._scan_restricted else 0)
            if restricted_count != self._restricted_logged:
                if restricted_count > 0:
                    LOG.warning("geçmiş kısıtlı modda: %d kartın klasörü belirlenemedi (fail-closed)", restricted_count)
                elif self._restricted_logged > 0:
                    LOG.info("geçmiş kısıtlı moddan çıktı")
                self._restricted_logged = restricted_count
        return loaded, now, now_ms

    def refresh(self, publish: bool = True) -> None:
        """Bir yoklama turu: değişeni oku, türetileni karşılaştır, değiştiyse olay yay."""
        loaded, now, now_ms = self._scan_and_load()
        if publish:
            self._publish(loaded, now, now_ms)
        else:
            self._remember(now, now_ms)

    # --- türetme ve yayın ---

    def _visible_cards(self) -> list[tuple[Path, Card]]:
        """Aynı `id`yi taşıyan kartlardan biri gizliyse o kimlik hiç görünmez (fail-closed)."""
        with self._state_lock:
            tainted: set[str] = set()
            for ids in self._hidden_ids.values():
                tainted.update(ids)
            seen: set[str] = set()
            seen_folders: dict[str, Path] = {}
            deduped: set[Path] = set()
            out: list[tuple[Path, Card]] = []
            for path in sorted(self._cards):
                card = self._cards[path]
                key = fold_part(card.id)
                if key in tainted or key in seen:
                    continue
                fkey = self._folder_key(card)
                if fkey is not None and fkey in seen_folders:
                    deduped.add(path)
                    if path not in self._dup_warned:
                        self._dup_warned.add(path)
                        LOG.warning("kart elendi: %s aynı klasörü paylaşıyor (%s); ilk kart: %s",
                                    path.name, card.folder, seen_folders[fkey].name)
                    continue
                seen.add(key)
                if fkey is not None:
                    seen_folders[fkey] = path
                out.append((path, card))
            self._deduped = deduped
            return out

    def _folder_key(self, card: Card) -> str | None:
        folder = resolve_card_folder(card.folder, self.code_root)
        if folder is None:
            return None
        return os.path.normcase(os.path.normpath(str(folder)))

    def projects(self, now: datetime | None = None) -> list[p.Project]:
        now = now or datetime.fromtimestamp(self.clock())
        return [to_project(card, now, card_rel_path(self.root, path)) for path, card in self._visible_cards()]

    def skipped_cards(self) -> p.SkippedCards | None:
        """Alanı eksik olduğu için listeye giremeyen kartların sayıları; yoksa None. Ad ve yol verilmez."""
        with self._state_lock:
            counts = Counter(self._skipped.values())
        return p.SkippedCards(**counts) if counts else None

    def folders(self) -> dict[str, Path]:
        """Görünür (gizli olmayan) projelerin mutlak klasörleri: terminal kökleri ve git hedefleri buradan.

        Mutlak `klasör:` yollarını doğrudan, göreli yolları `code_root` üstünden çözer.
        Kapalı liste ile aynı kaynak (`_visible_cards`); gizli/okunamayan/çakışan kart zaten yok.
        """
        with self._state_lock:
            out: dict[str, Path] = {}
            for _path, card in self._visible_cards():
                folder = resolve_card_folder(card.folder, self.code_root)
                if folder is not None:
                    out[card.id] = folder
            return out

    def hidden_folders(self) -> tuple[Path, ...]:
        """Gizli/E4 ya da kimlik çakışmasıyla karartılan proje kartlarının mutlak klasörleri (kilitli anlık görüntü)."""
        with self._state_lock:
            out: list[Path] = []
            for fs in self._hidden_folders.values():
                out.extend(fs)
            vis_paths = {path for path, _card in self._visible_cards()}
            for path, card in self._cards.items():
                if path not in vis_paths and path not in self._deduped:
                    folder = resolve_card_folder(card.folder, self.code_root)
                    if folder is not None:
                        out.append(folder)
            return tuple(out)

    def hidden_project_ids(self) -> frozenset[str]:
        """Gizli/E4 ya da kimlik çakışmasıyla karartılan kartların katlanmış kimlik ve adları (kilitli)."""
        with self._state_lock:
            out: set[str] = set()
            for ids in self._hidden_ids.values():
                out.update(ids)
            out.update(self._hidden_stems.values())
            vis_paths = {path for path, _card in self._visible_cards()}
            for path, card in self._cards.items():
                if path not in vis_paths and path not in self._deduped:
                    out.add(fold_part(card.id))
                    out.add(fold_part(card.name))
            return frozenset(out)

    def history_restricted(self) -> bool:
        """Klasörü belirlenemeyen gizli/kapalı/okunamayan kart varsa True (geçmiş kısıtlı moda geçer)."""
        with self._state_lock:
            return bool(self._uncertain_cards or self._closed_cards or self._scan_restricted)

    def uncertain_cards(self) -> tuple[Path, ...]:
        """Kısıtlı modu tetikleyen kart/dizin yolları (yalnız tanılama ve denetim sayımı için)."""
        with self._state_lock:
            return tuple(sorted(self._uncertain_cards | self._closed_cards))

    def history_filter_snapshot(self) -> HistoryFilterSnapshot:
        """Geçmiş süzgeci için gizli klasörler, gizli kimlikler, görünür klasörler ve kısıtlı mod tek kilitte."""
        with self._state_lock:
            return HistoryFilterSnapshot(
                hidden_folders=self.hidden_folders(),
                hidden_projects=self.hidden_project_ids(),
                visible_folders=self.folders(),
                restricted=self.history_restricted(),
            )

    def card_path(self, project_id: str) -> Path | None:
        """P30: görünür projenin kart dosyası (çift kimlikte ilk kart, projects() ile aynı)."""
        return next((path for path, card in self._visible_cards() if card.id == project_id), None)

    def limit(self, now_ms: int | None = None) -> p.Limit | None:
        with self._state_lock:
            lim = self._limit
        if lim is None:
            return None
        now_ms = int(self.clock() * 1000) if now_ms is None else now_ms
        stale = is_stale(lim.measured_at, now_ms)
        return lim.model_copy(update={"stale": stale})

    def _visible_tasks(self) -> tuple[list[p.Task], int]:
        """Pano satırı yalnız "Proje" sütunu görünür bir kartla eşleşirse çıkar; yoksa sayılır."""
        with self._state_lock:
            names: dict[str, str] = {}
            visible = self._visible_cards()
            for _path, card in visible:
                names.setdefault(project_key(card.name), card.name)
            # Gizli adlar: gizli kart dosya adları + kimliği gizliyle çakıştığı için görünmeyen kartlar (fail-closed)
            shown_paths = {path for path, _ in visible}
            hidden = {_name_key(path.stem) for path in self._hidden_stems}
            hidden |= {_name_key(c.name) for path, c in self._cards.items() if path not in shown_paths}
            # Okunamayan / kapalı (sabit bağ, bağlantı) kartın E4 olup olmadığı bilinmez: adı gizli sayılır
            hidden |= {_name_key(path.stem) for path in self._uncertain_cards | self._closed_cards}
            hidden -= {_name_key(n) for n in names}  # aynı adlı görünür kart varsa o ad gizli sayılmaz
            hidden.discard("")  # boş anahtar her adayın öneki olur; tüm görevleri yutmasın
            tasks = list(self._tasks)
        loose = {_name_key(n): n for n in names}
        shown = []
        for t in tasks:
            k = project_key(t.project)
            if k not in names and not t.editable:
                # alıntı / kısa madde "(şef, Masa yeni tur)": aday gizli bir adla aynıysa ya da gizli adla başlıyorsa
                # (boşluk, noktalama ya da yapışık harf/rakam fark etmez) düşer (gizli "Alfa Gizli" görünür "Alfa"nın altında sızmasın); yoksa en uzun görünür önek
                lk = _name_key(t.project)
                if any(lk.startswith(h) for h in hidden):
                    continue
                best = max((n for n in loose if lk == n or lk.startswith(n + " ")), key=len, default=None)
                k = project_key(loose[best]) if best is not None else k
            if k in names:
                shown.append(t.model_copy(update={"project": names[k]}))  # ham hücre değil, kartın kanonik adı
        return shown, len(tasks) - len(shown)

    def tasks(self) -> list[p.Task]:
        return self._visible_tasks()[0]

    def detail(self, project_id: str) -> p.ProjectDetail | None:
        with self._state_lock:
            for card_path, card in self._visible_cards():
                if card.id != project_id:
                    continue
                folder = card_path.parent
                project = to_project(card, datetime.fromtimestamp(self.clock()), card_rel_path(self.root, card_path))
                handoff = self._handoffs.get(folder / f"{card.name} - devir.md")
                decisions = list(self._decisions.get(folder / f"{card.name} - kararlar.md", []))
                break
            else:
                return None
        return p.ProjectDetail(project=project, git=self.git_of(project_id), handoff=handoff, decisions=decisions)

    def git_changed(self, project_id: str, _status: p.GitStatus | None = None) -> None:
        """Git durumu değişti: görünür projenin ayrıntısı yeniden yayılır (gizli/bilinmeyen proje: sessiz)."""
        detail = self.detail(project_id)
        if detail is not None and detail != self._pub_details.get(project_id):
            self._pub_details[project_id] = detail
            self.hub.publish("project.updated", detail)

    def _remember(self, now: float, now_ms: int) -> None:
        self._pub_projects = self.projects(datetime.fromtimestamp(now))
        self._pub_skipped = self.skipped_cards()
        self._pub_details = {x.id: d for x in self._pub_projects if (d := self.detail(x.id)) is not None}
        self._pub_tasks = self.tasks()
        self._pub_limit = self.limit(now_ms)

    def _publish(self, changed: list[Path], now: float, now_ms: int) -> None:
        projects = self.projects(datetime.fromtimestamp(now))
        skipped = self.skipped_cards()
        if projects != self._pub_projects or skipped != self._pub_skipped:
            self._pub_projects, self._pub_skipped = projects, skipped
            self.hub.publish("projects.changed", p.ProjectsChanged(projects=projects, skipped_cards=skipped))
        touched = {self._card_path_of(x) for x in changed if note_kind(x)}
        for card_path in sorted(touched & set(self._cards)):
            detail = self.detail(self._cards[card_path].id)
            if detail is not None and detail != self._pub_details.get(detail.project.id):
                self._pub_details[detail.project.id] = detail  # periyodik yeniden okuma sahte olay üretmesin
                self.hub.publish("project.updated", detail)
        self._pub_details = {k: v for k, v in self._pub_details.items() if any(x.id == k for x in projects)}
        tasks, hidden = self._visible_tasks()
        if hidden != self._hidden_logged:
            self._hidden_logged = hidden
            LOG.info("pano: %d satır gizlendi (görünür kartı yok)", hidden)
        if tasks != self._pub_tasks:
            self._pub_tasks = tasks
            self.hub.publish("tasks.changed", p.TasksChanged(tasks=tasks))
        limit = self.limit(now_ms)
        if limit != self._pub_limit:
            self._pub_limit = limit
            self.hub.publish("limit.updated", limit or p.Limit(stale=True))

    # --- yaşam döngüsü ve komutlar ---

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                loaded, now, now_ms = await asyncio.to_thread(self._scan_and_load)
                self._publish(loaded, now, now_ms)
            except Exception as e:
                LOG.warning("vault turu başarısız (%s)", type(e).__name__)

    async def start(self) -> None:
        if self._runner is None:
            self._runner = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._runner is not None:
            self._runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None

    def project_get(self, params: p.ProjectGetParams) -> p.ProjectDetail:
        detail = self.detail(params.project_id)
        if detail is None:
            raise ControlError("not_found", "proje yok")
        self.last_project_id = params.project_id
        return detail

    async def inbox_append(self, params: p.InboxAppendParams) -> p.Empty:
        inbox = self.root / "inbox.md"
        if not inbox.is_file():
            raise ControlError("not_found", "inbox.md yok")
        try:
            await asyncio.to_thread(append_inbox, inbox, params.text)  # kilit beklemesi olay döngüsünü tutmaz
        except ValueError:
            raise ControlError("bad_request", "boş metin") from None
        except TimeoutError:
            raise ControlError("internal", "inbox meşgul, tekrar dene") from None
        return p.Empty()
