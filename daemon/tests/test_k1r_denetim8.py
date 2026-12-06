"""K1R Denetim 8 bulguları (kırmızı → yeşil):
1. YÜKSEK: _gate_cache bayat karar — Windows NTFS ChangeTime (FileBasicInfo), okunamazsa fail-closed, tanıtıcı sızıntısı yok
2. ORTA: Kısıtlı mod üst dizin sızıntısı — yalnız tam eşit cwd (normalleştirilmiş gerçek yol), bilinen gizli öncelikli
3. DÜŞÜK-a: _dir_is_hidden ve _dir_in_visible_project önbellek okuması epoch doğrular
4. DÜŞÜK-b: Klasör kararı önbelleği ≤5 sn TTL (junction yeniden hedeflenince bayat kalmaz)
5. DÜŞÜK-c: Sil-yaz yapan editör — gizli kart kaydı ardışık 3 tur yok görünmeden silinmez
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root
from masa_daemon.history.service import HistoryStore, project_matcher, setup_history
from masa_daemon.vault import fs_safety, gate
from masa_daemon.vault.poller import Poller
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
SID_1 = "aaaa1111-1111-4111-8111-111111111111"
SID_2 = "aaaa2222-2222-4222-8222-222222222222"
SID_3 = "aaaa3333-3333-4333-8333-333333333333"
SID_4 = "aaaa4444-4444-4444-8444-444444444444"


class _FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_denetim8", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _user(text: str, cwd: str, ts: str = "2026-11-23T17:00:00Z") -> str:
    return _line({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"role": "user", "content": text}})


def _setup_app(db: Database, vault: Path, poller: object, tmp_path: Path):
    handlers: dict = {}

    class _Terms:
        terminals: dict = {}

    app = SimpleNamespace(
        state=SimpleNamespace(
            config=SimpleNamespace(accounts=(), vault_root=vault),
            db=db,
            terminals=_Terms(),
            vault=poller,
            hub=SimpleNamespace(register=lambda n, fn: handlers.__setitem__(n, fn)),
        ),
        router=SimpleNamespace(add_event_handler=lambda *_a: None),
    )
    svc = setup_history(app, home=tmp_path)
    return svc, handlers


def _seed_sessions(db: Database, cfg_dir: Path, entries: list[tuple[str, str, str, str]], project_of):
    for sid, folder_tag, cwd, prompt in entries:
        f = cfg_dir / "projects" / folder_tag / f"{sid}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(_user(prompt, cwd=cwd), encoding="utf-8", newline="\n")
    idx = Indexer(db.path, project_of, vault_name="vault")
    idx.run([Root(cfg_dir, None)])
    idx.close()


# --- 1. YÜKSEK: _gate_cache aynı boyut + korunan mtime yerinde E2->E4 ilk refresh'te gizlenmeli ---

def test_bulgu1_ayni_boyut_korunan_mtime_yerinde_e2_e4_ilk_refreshte_gizlenir(tmp_path: Path):
    vault = tmp_path / "vault"
    d = vault / "projeler" / "Alfa"
    d.mkdir(parents=True)
    card = d / "Alfa.md"
    e2_bytes = b"---\ntype: proje\nid: alfa\nsensitivity: E2\n---\n# Alfa\n"
    e4_bytes = b"---\ntype: proje\nid: alfa\nsensitivity: E4\n---\n# Alfa\n"
    assert len(e2_bytes) == len(e4_bytes)
    card.write_bytes(e2_bytes)

    hub = _FakeHub()
    poller = Poller(vault, hub)
    assert [x.id for x in poller.projects()] == ["alfa"]

    st0 = os.lstat(card)
    # NTFS ChangeTime en az 1 tick ilerlesin
    time.sleep(0.02)
    card.write_bytes(e4_bytes)
    os.utime(card, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    st1 = os.lstat(card)
    assert st1.st_size == st0.st_size
    assert st1.st_mtime_ns == st0.st_mtime_ns

    # İLK refresh'te hemen gizlenmeli (RECHECK_EVERY beklemeden!)
    poller.refresh(publish=True)
    assert "alfa" not in {x.id for x in poller.projects()}
    assert any(ev == "projects.changed" for ev, _ in hub.events)


@pytest.mark.skipif(os.name != "nt", reason="NTFS ChangeTime ve tanıtıcı sayımı yalnız Windows")
def test_bulgu1_win_change_time_tanitici_sizintisi_yok(tmp_path: Path):
    f = tmp_path / "probe.md"
    f.write_bytes(b"---\nsensitivity: E2\n---\n")
    # Isınma
    ct = gate.win_change_time(f)
    assert isinstance(ct, int) and ct > 0

    proc = psutil.Process()
    before = proc.num_handles()
    for _ in range(400):
        val = gate.win_change_time(f)
        assert val == ct
    after = proc.num_handles()
    assert after - before < 20, f"Tanıtıcı sızıntısı: {before} -> {after}"


def test_bulgu1_change_time_okunamazsa_fail_closed_onbellek_kullanilmaz(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    d = vault / "projeler" / "Beta"
    d.mkdir(parents=True)
    card = d / "Beta.md"
    card.write_bytes(b"---\ntype: proje\nid: beta\nsensitivity: E2\n---\n# Beta\n")

    poller = Poller(vault, _FakeHub())
    assert [x.id for x in poller.projects()] == ["beta"]

    if os.name == "nt":
        monkeypatch.setattr(fs_safety, "win_change_time", lambda _p: None)
    else:
        orig_sig = fs_safety.stat_sig
        monkeypatch.setattr(fs_safety, "stat_sig", lambda st, path=None: (*orig_sig(st, path)[:-1], None))
        monkeypatch.setattr(gate, "stat_sig", fs_safety.stat_sig)

    eval_calls = 0
    orig_eval = gate.evaluate_bytes

    def spy_eval(raw: bytes, limit: int = gate.MAX_NOTE_BYTES):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(raw, limit)

    monkeypatch.setattr(gate, "evaluate_bytes", spy_eval)
    poller.refresh(publish=False)
    assert eval_calls >= 1
    assert card not in poller._gate_cache

    # İkinci turda da önbelleğe alınmamış olmalı (fail-closed)
    eval_calls = 0
    poller.refresh(publish=False)
    assert eval_calls >= 1


def test_bulgu1_posix_st_ctime_ns_korunur(monkeypatch):
    monkeypatch.setattr(fs_safety.os, "name", "posix")
    fake_st = SimpleNamespace(
        st_mode=0o100644,
        st_mtime_ns=111,
        st_size=222,
        st_dev=3,
        st_ino=4,
        st_nlink=1,
        st_ctime_ns=999_888_777,
    )
    sig = fs_safety.stat_sig(fake_st)
    assert sig[-1] == 999_888_777


# --- 2. ORTA: Kısıtlı modda üst dizin sızıntısı yok — yalnız tam eşit cwd, bilinen gizli öncelikli ---

def test_bulgu2_kisitli_mod_ust_dizin_alt_klasor_sizdirmaz_tum_yollar(tmp_path: Path):
    mcp = _mcp()
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vault = tmp_path / "vault"
        monorepo = tmp_path / "code" / "monorepo"
        gizli_alt = monorepo / "gizli_alt"
        normal_alt = monorepo / "normal_alt"
        for d in (monorepo, gizli_alt, normal_alt):
            d.mkdir(parents=True)

        (vault / "projeler" / "Monorepo").mkdir(parents=True)
        (vault / "projeler" / "Monorepo" / "Monorepo.md").write_bytes(
            f"---\ntype: proje\nid: monorepo\nsensitivity: E2\nklasör: {monorepo}\n---\n".encode("utf-8")
        )
        # Göreli klasörlü E4 kartı: klasörü belirlenemez → kısıtlı mod AÇIK
        (vault / "projeler" / "GizliAlt").mkdir(parents=True)
        (vault / "projeler" / "GizliAlt" / "GizliAlt.md").write_bytes(
            b"---\ntype: proje\nid: gizlialt\nsensitivity: E4\nklas\xc3\xb6r: monorepo/gizli_alt\n---\n"
        )

        poller = Poller(vault, _FakeHub())
        assert poller.history_restricted() is True

        _seed_sessions(
            db,
            tmp_path / "claude",
            [
                (SID_1, "C--code-monorepo", str(monorepo), "ustdizintest kok"),
                (SID_2, "C--code-monorepo-gizli", str(gizli_alt), "ustdizintest gizlialt"),
                (SID_3, "C--code-monorepo-normal", str(normal_alt), "ustdizintest normalalt"),
                (SID_4, "C--code-monorepo-sep", str(monorepo) + os.sep, "ustdizintest koksep"),
            ],
            project_matcher(poller.folders),
        )

        svc, handlers = _setup_app(db, vault, poller, tmp_path)
        try:
            # 1. search
            sr = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="ustdizintest")))
            assert {h.session_id for h in sr.hits} == {SID_1, SID_4}
            # 2. sessions
            sl = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams()))
            assert {s.id for s in sl.sessions} == {SID_1, SID_4}
            # 3. session
            assert asyncio.run(handlers["history.session"](p.HistorySessionParams(id=SID_1))) is not None
            for blocked in (SID_2, SID_3):
                with pytest.raises(ControlError) as ei:
                    asyncio.run(handlers["history.session"](p.HistorySessionParams(id=blocked)))
                assert ei.value.code == "not_found"
                # 4. continue
                with pytest.raises(ControlError) as ei2:
                    asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=blocked)))
                assert ei2.value.code == "not_found"
            # 5. masa_gecmis_ara (MCP)
            def fake_daemon_call(cmd, data=None):
                if cmd == "snapshot":
                    return {"vault_root": str(vault), "code_root": str(tmp_path / "code"), "projects": []}
                if cmd == "history.search":
                    return asyncio.run(handlers["history.search"](p.HistorySearchParams(**data))).model_dump(mode="json")
                raise AssertionError(cmd)

            mcp.daemon_call = fake_daemon_call
            out = json.loads(mcp.tool_gecmis_ara({"sorgu": "ustdizintest"}))
            assert {h["oturum"] for h in out["sonuclar"]} == {SID_1, SID_4}
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


def test_bulgu2_kisitli_mod_bilinen_gizli_klasor_her_zaman_oncelikli(tmp_path: Path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        ortak = tmp_path / "code" / "ortak"
        ortak.mkdir(parents=True)
        _seed_sessions(
            db,
            tmp_path / "claude",
            [(SID_1, "C--code-ortak", str(ortak), "gizlioncelik mesaj")],
            lambda _cwd: "acik",
        )
        store = HistoryStore(
            db.path,
            hidden_folders=lambda: (ortak,),
            hidden_projects=lambda: frozenset(),
            visible_folders=lambda: {"acik": ortak},
            restricted=True,
            vault_name="vault",
        )
        try:
            assert store.search(p.HistorySearchParams(query="gizlioncelik")).hits == []
            assert store.sessions(p.HistorySessionsParams()).sessions == []
            assert store.session(SID_1) is None
            assert store.row(SID_1) is None
        finally:
            store.close()
    finally:
        db.close()


# --- 3a. DÜŞÜK: _dir_is_hidden / _dir_in_visible_project önbellek okuması epoch doğrular ---

def test_bulgu3a_dir_is_hidden_ve_visible_onbellek_okumasi_epoch_dogrular(tmp_path: Path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        sec_dir = tmp_path / "code" / "sec"
        sec_dir.mkdir(parents=True)
        hidden_list: list[Path] = []
        vis_map: dict[str, Path] = {"sec": sec_dir}
        store = HistoryStore(
            db.path,
            hidden_folders=lambda: tuple(hidden_list),
            hidden_projects=lambda: frozenset(),
            visible_folders=lambda: dict(vis_map),
            restricted=True,
            vault_name="vault",
        )
        try:
            snap_old = store._hidden_snapshot()
            assert store._dir_is_hidden(str(sec_dir), None, snap_old) is False
            assert store._dir_in_visible_project("sec", str(sec_dir), snap_old) is True

            # Yeni küme: sec_dir artık gizli ve görünür listeden çıktı
            hidden_list.append(sec_dir)
            vis_map.clear()
            snap_new = store._hidden_snapshot()
            assert snap_new.epoch != snap_old.epoch

            # Eşzamanlılık yarışı simülasyonu: eski epoch geç yazılıp önbelleği eski kararlarla doldurdu
            with store._filter_lock:
                store._cache_epoch = snap_old.epoch
                store._hidden_dir_cache.clear()
                store._visible_dir_cache.clear()
            assert store._dir_is_hidden(str(sec_dir), None, snap_old) is False
            assert store._dir_in_visible_project("sec", str(sec_dir), snap_old) is True

            # Yeni snap ile okuma eski epoch önbelleğini ASLA kullanmamalı
            assert store._dir_is_hidden(str(sec_dir), None, snap_new) is True
            assert store._dir_in_visible_project("sec", str(sec_dir), snap_new) is False
        finally:
            store.close()
    finally:
        db.close()


# --- 3b. DÜŞÜK: Junction yeniden hedeflenince ≤5 sn içinde bayat önbellek düşer ---

@pytest.mark.skipif(os.name != "nt", reason="NTFS junction yalnız Windows")
def test_bulgu3b_junction_yeniden_hedeflenince_5sn_ttl_bayat_kalmaz(tmp_path: Path):
    import _winapi

    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vis_dir = tmp_path / "code" / "acik"
        hid_dir = tmp_path / "code" / "gizli"
        vis_dir.mkdir(parents=True)
        hid_dir.mkdir(parents=True)
        junc = tmp_path / "code" / "junc"
        _winapi.CreateJunction(str(vis_dir), str(junc))
        try:
            _seed_sessions(
                db,
                tmp_path / "claude",
                [(SID_1, "C--code-junc", str(junc), "juncttl mesaj")],
                lambda _cwd: "acik",
            )
            now = [100.0]
            store = HistoryStore(
                db.path,
                hidden_folders=lambda: (hid_dir,),
                hidden_projects=lambda: frozenset(),
                visible_folders=lambda: {"acik": vis_dir},
                restricted=False,
                vault_name="vault",
                clock=lambda: now[0],
            )
            try:
                assert [h.session_id for h in store.search(p.HistorySearchParams(query="juncttl")).hits] == [SID_1]

                # Junction'ı görünürden gizliye yeniden hedefle (epoch değişmedi!)
                os.rmdir(junc)
                _winapi.CreateJunction(str(hid_dir), str(junc))

                # 5 sn geçince klasör kararı önbelleği düşmeli ve oturum gizlenmeli
                now[0] = 105.0
                assert store.search(p.HistorySearchParams(query="juncttl")).hits == []
                assert store.sessions(p.HistorySessionsParams()).sessions == []
                assert store.session(SID_1) is None
            finally:
                store.close()
        finally:
            if os.path.lexists(junc):
                os.rmdir(junc)
    finally:
        db.close()


def test_bulgu3b_visible_dir_cache_5sn_ttl(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vis_dir = tmp_path / "code" / "acik"
        other_dir = tmp_path / "code" / "baska"
        link_dir = tmp_path / "code" / "bag"
        vis_dir.mkdir(parents=True)
        other_dir.mkdir(parents=True)
        _seed_sessions(
            db,
            tmp_path / "claude",
            [(SID_1, "C--code-bag", str(link_dir), "visttl mesaj")],
            lambda _cwd: "acik",
        )
        target = [vis_dir]
        orig_realpath = os.path.realpath

        def fake_realpath(pth, *a, **kw):
            if os.path.normcase(os.path.normpath(str(pth))) == os.path.normcase(os.path.normpath(str(link_dir))):
                return orig_realpath(target[0])
            return orig_realpath(pth, *a, **kw)

        monkeypatch.setattr(os.path, "realpath", fake_realpath)
        now = [50.0]
        store = HistoryStore(
            db.path,
            hidden_folders=lambda: (),
            hidden_projects=lambda: frozenset(),
            visible_folders=lambda: {"acik": vis_dir},
            restricted=True,
            vault_name="vault",
            clock=lambda: now[0],
        )
        try:
            assert [h.session_id for h in store.search(p.HistorySearchParams(query="visttl")).hits] == [SID_1]
            target[0] = other_dir
            now[0] = 55.0
            assert store.search(p.HistorySearchParams(query="visttl")).hits == []
        finally:
            store.close()
    finally:
        db.close()


# --- 3c. DÜŞÜK: Sil-yaz yapan editör — ardışık 3 tur yok görünmeden gizli klasör kaydı silinmez ---

def test_bulgu3c_sil_yaz_editor_3_ardisik_tur_gecikmesi(tmp_path: Path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vault = tmp_path / "vault"
        code_giz = tmp_path / "code" / "gizli"
        code_giz.mkdir(parents=True)
        card = vault / "projeler" / "Gizli" / "Gizli.md"
        card.parent.mkdir(parents=True)
        e4_raw = f"---\ntype: proje\nid: giz\nsensitivity: E4\nklasör: {code_giz}\n---\n".encode("utf-8")
        card.write_bytes(e4_raw)

        poller = Poller(vault, _FakeHub())
        assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())

        _seed_sessions(
            db,
            tmp_path / "claude",
            [(SID_1, "C--code-gizli", str(code_giz), "silyaztest gizli")],
            lambda _cwd: None,
        )
        svc, handlers = _setup_app(db, vault, poller, tmp_path)
        try:
            assert asyncio.run(handlers["history.search"](p.HistorySearchParams(query="silyaztest"))).hits == []

            # Sil-yaz editör kartı siliyor: 1. ve 2. turda gizli klasör ve kimlik kaydı SİLİNMEZ
            card.unlink()
            for turn in (1, 2):
                poller.refresh(publish=False)
                assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders()), f"tur {turn}"
                assert "giz" in poller.hidden_project_ids(), f"tur {turn}"
                assert asyncio.run(handlers["history.search"](p.HistorySearchParams(query="silyaztest"))).hits == []

            # Editör yazımı tamamladı: kart geri geldi -> sayaç sıfırlanır, hiç sızıntı olmaz
            card.write_bytes(e4_raw)
            poller.refresh(publish=False)
            assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())

            # Şimdi kart kalıcı silinir: 1. ve 2. turda hâlâ gizli, ARDIŞIK 3. turda temizlenir
            card.unlink()
            poller.refresh(publish=False)
            assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())
            poller.refresh(publish=False)
            assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())
            poller.refresh(publish=False)
            assert poller.hidden_folders() == ()
            assert "giz" not in poller.hidden_project_ids()
            hits = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="silyaztest"))).hits
            assert [h.session_id for h in hits] == [SID_1]
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()
