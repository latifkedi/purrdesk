"""K1R Denetim 7 bulguları (kırmızı → yeşil):
1. YÜKSEK: History sızıntısı — ham bayttan sağlam klasör çıkarımı + kısıtlı mod (fail-closed)
2. ORTA: Poller performansı — değişmeyen notta önbellek + silinen not temizliği
3. ORTA: History performansı — satır başı realpath yok, sınırlı klasör önbelleği + geçersizleştirme
4. DÜŞÜK: Poller hidden_folders / history_filter_snapshot kilitli tutarlı okuma + eksik sağlayıcı fail-closed
5. DÜŞÜK: id:<TAB> geçerli YAML görünürlüğü + E4 atlatmaları kapalı
6. DÜŞÜK: Eşzamanlı gerçek TOCTOU yarışı + test boşlukları
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root
from masa_daemon.history.service import HistoryStore, project_matcher, setup_history
from masa_daemon.vault import gate
from masa_daemon.vault.poller import Poller
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
SID_ACIK = "11111111-1111-4111-8111-111111111111"
SID_GIZ1 = "22222222-2222-4222-8222-222222222222"
SID_GIZ2 = "33333333-3333-4333-8333-333333333333"
SID_ORPH = "44444444-4444-4444-8444-444444444444"
SID_MISM = "55555555-5555-4555-8555-555555555555"


class _FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_denetim7", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _user(text: str, cwd: str, ts: str = "2026-11-23T06:00:00Z") -> str:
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


# --- 1a. YÜKSEK: Ham bayttan sağlam klasör çıkarımı (ters bölü, bozuk UTF-8, tırnak, yorum) ---

def test_bulgu1a_gecersiz_kacis_ve_bozuk_utf8_klasor_cikarimi_ve_tum_yollar(tmp_path: Path):
    mcp = _mcp()
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vault = tmp_path / "vault"
        code_acik = tmp_path / "code" / "acik"
        code_esc = tmp_path / "code" / "a2"
        code_utf8 = tmp_path / "code" / "bozuk_utf8"
        code_orph = tmp_path / "code" / "sahipsiz"
        for d in (code_acik, code_esc, code_utf8, code_orph):
            d.mkdir(parents=True)

        (vault / "projeler" / "Acik").mkdir(parents=True)
        (vault / "projeler" / "Acik" / "Acik.md").write_bytes(
            f"---\ntype: proje\nid: acik\nsensitivity: E2\nklasör: {code_acik}\n---\n".encode("utf-8")
        )
        # Çift tırnak içinde geçersiz YAML kaçışı (\c, \a vb.) + satır içi yorum
        (vault / "projeler" / "Kacis").mkdir(parents=True)
        (vault / "projeler" / "Kacis" / "Kacis.md").write_bytes(
            f'---\ntype: proje\nid: kacis\nsensitivity: E4\nklasör: "{code_esc}" # yorum\n---\n'.encode("utf-8")
        )
        # Tek geçersiz UTF-8 baytı (\xff) başka alanda, klasör temiz
        (vault / "projeler" / "BozukUtf8").mkdir(parents=True)
        (vault / "projeler" / "BozukUtf8" / "BozukUtf8.md").write_bytes(
            f"---\ntype: proje\nid: butf8\nsensitivity: E4\nklasör: {code_utf8}\nnot: ".encode("utf-8")
            + b"\xff\n---\n"
        )
        # Klasör alanı gerçekten olmayan E4 kartı: tek başına kısıtlı moda GEÇİRMEZ
        (vault / "projeler" / "Klasorsuz").mkdir(parents=True)
        (vault / "projeler" / "Klasorsuz" / "Klasorsuz.md").write_bytes(
            b"---\ntype: proje\nid: klasorsuz\nsensitivity: E4\n---\n"
        )

        poller = Poller(vault, _FakeHub())
        assert poller.history_restricted() is False

        _seed_sessions(
            db,
            tmp_path / "claude",
            [
                (SID_ACIK, "C--code-acik", str(code_acik), "ortakkelime acik"),
                (SID_GIZ1, "C--code-a2", str(code_esc), "ortakkelime kacis gizli"),
                (SID_GIZ2, "C--code-butf8", str(code_utf8 / "alt"), "ortakkelime utf8 gizli"),
                (SID_ORPH, "C--code-orph", str(code_orph), "ortakkelime sahipsiz"),
            ],
            project_matcher(poller.folders),
        )

        svc, handlers = _setup_app(db, vault, poller, tmp_path)
        try:
            # Arama: açık ve sahipsiz görünür; kaçışlı ve bozuk-UTF-8 gizli kart oturumları GİZLİ
            sr = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="ortakkelime")))
            assert {h.session_id for h in sr.hits} == {SID_ACIK, SID_ORPH}

            sl = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams()))
            assert {s.id for s in sl.sessions} == {SID_ACIK, SID_ORPH}

            for hidden_sid in (SID_GIZ1, SID_GIZ2):
                with pytest.raises(ControlError) as ei:
                    asyncio.run(handlers["history.session"](p.HistorySessionParams(id=hidden_sid)))
                assert ei.value.code == "not_found"
                with pytest.raises(ControlError) as ei2:
                    asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=hidden_sid)))
                assert ei2.value.code == "not_found"

            # MCP masa_gecmis_ara aynı tek süzgeçten geçer
            def fake_daemon_call(cmd, data=None):
                if cmd == "snapshot":
                    return {"vault_root": str(vault), "code_root": str(tmp_path / "code"), "projects": []}
                if cmd == "history.search":
                    return asyncio.run(handlers["history.search"](p.HistorySearchParams(**data))).model_dump(mode="json")
                raise AssertionError(cmd)

            mcp.daemon_call = fake_daemon_call
            out = json.loads(mcp.tool_gecmis_ara({"sorgu": "ortakkelime"}))
            assert {h["oturum"] for h in out["sonuclar"]} == {SID_ACIK, SID_ORPH}
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


# --- 1b. YÜKSEK: Kısıtlı mod (hardlink, reparse, kilitli, boyut aşımı, bozuk klasör) + son bilinen koruma ---

def test_bulgu1b_hardlink_reparse_kilitli_boyut_asimi_kisitli_mod(tmp_path: Path, monkeypatch):
    mcp = _mcp()
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vault = tmp_path / "vault"
        code_acik = tmp_path / "code" / "acik"
        code_giz = tmp_path / "code" / "giz"
        code_orph = tmp_path / "code" / "orph"
        for d in (code_acik, code_giz, code_orph):
            d.mkdir(parents=True)

        (vault / "ozel").mkdir(parents=True)
        (vault / "projeler" / "Acik").mkdir(parents=True)
        (vault / "projeler" / "Acik" / "Acik.md").write_bytes(
            f"---\ntype: proje\nid: acik\nsensitivity: E2\nklasör: {code_acik}\n---\n".encode("utf-8")
        )
        # Hardlink kart (açılmamalı!)
        secret_src = vault / "ozel" / "hlsrc.md"
        secret_src.write_bytes(
            f"---\ntype: proje\nid: hl\nsensitivity: E4\nklasör: {code_giz}\n---\n".encode("utf-8")
        )
        (vault / "projeler" / "HL").mkdir(parents=True)
        hl_card = vault / "projeler" / "HL" / "HL.md"
        os.link(secret_src, hl_card)

        opened_paths: list[Path] = []
        orig_read_bytes = gate.read_note_bytes

        def spy_read_bytes(path: Path, limit: int = gate.MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> bytes:
            opened_paths.append(path)
            return orig_read_bytes(path, limit, vault_root=vault_root)

        monkeypatch.setattr(gate, "read_note_bytes", spy_read_bytes)
        poller = Poller(vault, _FakeHub())
        # Hardlink kart klasör çıkarmak için HİÇ açılmadı
        assert hl_card not in opened_paths
        assert poller.history_restricted() is True

        _seed_sessions(
            db,
            tmp_path / "claude",
            [
                (SID_ACIK, "C--code-acik", str(code_acik), "k1rtest acik"),
                (SID_GIZ1, "C--code-giz", str(code_giz), "k1rtest gizli"),
                (SID_ORPH, "C--code-orph", str(code_orph), "k1rtest sahipsiz"),
            ],
            project_matcher(poller.folders),
        )
        # project=None ama cwd açık klasör + project="acik" ama cwd başka klasör (eşleşmeyen)
        db.with_conn(
            lambda c: (
                c.execute(
                    "INSERT INTO sessions(id, provider, project, title, cwd, transcript_path, turns, hidden)"
                    " VALUES (?, 'claude', NULL, 'pnone', ?, '', 1, 0)",
                    (SID_GIZ2, str(code_acik)),
                ),
                c.execute(
                    "INSERT INTO turns(session_id, seq, prompt, norm) VALUES (?, 0, 'k1rtest pnone', 'k1rtest pnone')",
                    (SID_GIZ2,),
                ),
                c.execute(
                    "INSERT INTO sessions(id, provider, project, title, cwd, transcript_path, turns, hidden)"
                    " VALUES (?, 'claude', 'acik', 'mism', ?, '', 1, 0)",
                    (SID_MISM, str(code_orph)),
                ),
                c.execute(
                    "INSERT INTO turns(session_id, seq, prompt, norm) VALUES (?, 0, 'k1rtest mism', 'k1rtest mism')",
                    (SID_MISM,),
                ),
            ),
            write=True,
        )

        svc, handlers = _setup_app(db, vault, poller, tmp_path)
        try:
            # Kısıtlı mod: yalnız GÖRÜNÜR kart klasörü (SID_ACIK); project=None, sahipsiz, eşleşmeyen DÖNMEZ
            sr = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="k1rtest")))
            assert [h.session_id for h in sr.hits] == [SID_ACIK]
            sl = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams()))
            assert [s.id for s in sl.sessions] == [SID_ACIK]
            for blocked in (SID_GIZ1, SID_GIZ2, SID_ORPH, SID_MISM):
                with pytest.raises(ControlError):
                    asyncio.run(handlers["history.session"](p.HistorySessionParams(id=blocked)))
                with pytest.raises(ControlError):
                    asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=blocked)))

            def fake_daemon_call(cmd, data=None):
                if cmd == "snapshot":
                    return {"vault_root": str(vault), "code_root": str(tmp_path / "code"), "projects": []}
                if cmd == "history.search":
                    return asyncio.run(handlers["history.search"](p.HistorySearchParams(**data))).model_dump(mode="json")
                raise AssertionError(cmd)

            mcp.daemon_call = fake_daemon_call
            out = json.loads(mcp.tool_gecmis_ara({"sorgu": "k1rtest"}))
            assert [h["oturum"] for h in out["sonuclar"]] == [SID_ACIK]

            # Hardlink silinince kısıtlı mod kapanır
            hl_card.unlink()
            poller.refresh(publish=False)
            assert poller.history_restricted() is False
            sr2 = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="k1rtest")))
            assert SID_ORPH in {h.session_id for h in sr2.hits}

            # Boyut aşımı (fm_too_large) -> kısıtlı mod açılır
            big_card = vault / "projeler" / "Big" / "Big.md"
            big_card.parent.mkdir(parents=True)
            big_card.write_bytes(
                b"---\ntype: proje\nid: big\nsensitivity: E4\np: " + b"x" * (gate.MAX_FM_BYTES + 200) + b"\n---\n"
            )
            poller.refresh(publish=False)
            assert poller.history_restricted() is True
            sr_big = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="k1rtest")))
            assert [h.session_id for h in sr_big.hits] == [SID_ACIK]
            big_card.unlink()
            for _ in range(3):
                poller.refresh(publish=False)
            assert poller.history_restricted() is False

            # Kilitli/okunamayan kart -> son bilinen gizli klasör bellekte korunur VE kısıtlı mod açılır
            lock_card = vault / "projeler" / "Kilitli" / "Kilitli.md"
            lock_card.parent.mkdir(parents=True)
            lock_card.write_bytes(
                f"---\ntype: proje\nid: kil\nsensitivity: E4\nklasör: {code_giz}\n---\n".encode("utf-8")
            )
            poller.refresh(publish=False)
            assert poller.history_restricted() is False
            assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())

            # Kart değişip okunamaz hale gelince (PermissionError)
            st_before = lock_card.stat()
            os.utime(lock_card, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 2_000_000_000))

            def locked_read(path: Path, limit: int = gate.MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> bytes:
                if path == lock_card:
                    raise PermissionError("kilitli")
                return orig_read_bytes(path, limit, vault_root=vault_root)

            monkeypatch.setattr(gate, "read_note_bytes", locked_read)
            poller.refresh(publish=False)
            assert poller.history_restricted() is True
            # Son bilinen gizli klasör hâlâ bellekte
            assert any(str(f).lower() == str(code_giz).lower() for f in poller.hidden_folders())
            sr_lock = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="k1rtest")))
            assert [h.session_id for h in sr_lock.hits] == [SID_ACIK]
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


@pytest.mark.skipif(os.name != "nt", reason="NTFS junction yalnız Windows")
def test_bulgu1b_junction_klasor_kisitli_mod_ve_acilmaz(tmp_path: Path, monkeypatch):
    import _winapi

    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    (vault / "ozel" / "G.md").write_bytes(b"---\ntype: proje\nid: g\nsensitivity: E2\n---\nSECRET\n")
    (vault / "projeler").mkdir(parents=True)
    junc = vault / "projeler" / "JuncProje"
    _winapi.CreateJunction(str(vault / "ozel"), str(junc))

    opened: list[Path] = []
    orig = gate.read_note_bytes

    def spy(path: Path, limit: int = gate.MAX_NOTE_BYTES, *, vault_root: Path | None = None) -> bytes:
        opened.append(path)
        return orig(path, limit, vault_root=vault_root)

    monkeypatch.setattr(gate, "read_note_bytes", spy)
    poller = Poller(vault, _FakeHub())
    assert poller.history_restricted() is True
    assert not any("JuncProje" in str(p) for p in opened)


def test_bulgu4_setup_history_eksik_hidden_folders_fail_closed_kisitli_mod(tmp_path: Path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        code_acik = tmp_path / "code" / "acik"
        code_orph = tmp_path / "code" / "orph"
        code_acik.mkdir(parents=True)
        code_orph.mkdir(parents=True)
        fake_vault = SimpleNamespace(folders=lambda: {"acik": code_acik})
        _seed_sessions(
            db,
            tmp_path / "claude",
            [
                (SID_ACIK, "C--code-acik", str(code_acik), "eksiksaglayici acik"),
                (SID_ORPH, "C--code-orph", str(code_orph), "eksiksaglayici sahipsiz"),
            ],
            project_matcher(fake_vault.folders),
        )
        svc, handlers = _setup_app(db, tmp_path / "vault", fake_vault, tmp_path)
        try:
            sr = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="eksiksaglayici")))
            assert [h.session_id for h in sr.hits] == [SID_ACIK]
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


# --- 2. ORTA: Poller performansı ve önbellek geçersizleştirme ---

def test_bulgu2_poller_onbellek_ve_222_not_hiz(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    for i in range(74):
        d = vault / "projeler" / f"P{i:03d}"
        d.mkdir(parents=True)
        (d / f"P{i:03d}.md").write_bytes(
            f"---\ntype: proje\nid: p{i:03d}\nsensitivity: E2\n---\n# P{i:03d}\n".encode("utf-8")
        )
        (d / f"P{i:03d} - devir.md").write_bytes(b"---\nsensitivity: E2\n---\n- **Aktif Hedef:** x\n")
        (d / f"P{i:03d} - oturumlar.md").write_bytes(b"---\nsensitivity: E2\n---\n# oturumlar\n")
    # 74 * 3 = 222 .md not
    poller = Poller(vault, _FakeHub())
    assert len(poller.projects()) == 74

    # Değişiklik yokken evaluate_bytes tekrar çağrılmamalı (ilk 4 turda)
    eval_calls = 0
    orig_eval = gate.evaluate_bytes

    def count_eval(raw: bytes, limit: int = gate.MAX_NOTE_BYTES):
        nonlocal eval_calls
        eval_calls += 1
        return orig_eval(raw, limit)

    monkeypatch.setattr(gate, "evaluate_bytes", count_eval)
    t0 = time.perf_counter()
    poller.refresh(publish=False)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert eval_calls == 0
    assert elapsed_ms < 100.0, f"222 notta refresh çok yavaş: {elapsed_ms:.1f} ms"

    # Silinen notun önbellek kaydı temizlenir
    victim = vault / "projeler" / "P000" / "P000.md"
    assert victim in poller._gate_cache
    victim.unlink()
    poller.refresh(publish=False)
    assert victim not in poller._gate_cache

    # Hardlink eklenince (st_nlink değişince) önbellek geçersizleşir ve kart hemen kapanır
    target = vault / "projeler" / "P001" / "P001.md"
    extra_link = tmp_path / "hardlink_copy.md"
    os.link(target, extra_link)
    poller.refresh(publish=False)
    assert "p001" not in {x.id for x in poller.projects()}
    assert poller.history_restricted() is True


# --- 3. ORTA: History performansı — 20.000 oturum, satır başı realpath yok, önbellek geçersizleştirme ---

def test_bulgu3_history_20k_oturum_hiz_ve_onbellek_gecersizlestirme(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        hidden_dirs = [tmp_path / "code" / f"giz{i}" for i in range(5)]
        vis_dir = tmp_path / "code" / "acik"
        for d in (*hidden_dirs, vis_dir):
            d.mkdir(parents=True)

        # 20.000 oturum: ~%99 gizli (5 gizli klasör), ~%1 açık
        conn = sqlite3.connect(str(db.path))
        try:
            conn.execute("BEGIN")
            sessions_rows = []
            turns_rows = []
            for i in range(20_000):
                sid = f"{i:08d}-1111-4111-8111-111111111111"
                if i % 100 == 0:
                    cwd = str(vis_dir)
                    proj = "acik"
                    tp = f"C:\\claude\\projects\\C--code-acik\\{sid}.jsonl"
                else:
                    hd = hidden_dirs[i % 5]
                    cwd = str(hd)
                    proj = None
                    tp = f"C:\\claude\\projects\\C--code-giz{i % 5}\\{sid}.jsonl"
                sessions_rows.append((sid, "claude", None, proj, f"Baslik {i}", cwd, tp, 1, 1000 + i, 2000 + i, 0))
                turns_rows.append((sid, 0, 2000 + i, f"ortakhedef mesaj {i}", "[]", "[]", "yanit", f"ortakhedef mesaj {i}"))
            conn.executemany(
                "INSERT INTO sessions(id, provider, account, project, title, cwd, transcript_path, turns, started, ended, hidden)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                sessions_rows,
            )
            conn.executemany(
                "INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                " VALUES (?,?,?,?,?,?,?,?)",
                turns_rows,
            )
            conn.commit()
        finally:
            conn.close()

        active_hidden = list(hidden_dirs)
        store = HistoryStore(
            db.path,
            hidden_folders=lambda: tuple(active_hidden),
            hidden_projects=lambda: frozenset(),
            vault_name="vault",
        )
        try:
            realpath_calls = 0
            orig_realpath = os.path.realpath

            def count_realpath(pth, *a, **kw):
                nonlocal realpath_calls
                realpath_calls += 1
                return orig_realpath(pth, *a, **kw)

            monkeypatch.setattr(os.path, "realpath", count_realpath)

            t0 = time.perf_counter()
            res = store.search(p.HistorySearchParams(query="ortakhedef", limit=20))
            search_ms = (time.perf_counter() - t0) * 1000.0
            assert len(res.hits) == 20
            assert all(h.project == "acik" for h in res.hits)
            assert realpath_calls < 50, f"Satır başı realpath yapılıyor: {realpath_calls}"
            assert search_ms <= 300.0, f"20k search çok yavaş: {search_ms:.1f} ms"

            # Gizli klasör kümesi değişince önbellek geçersizleşir
            active_hidden.append(vis_dir)
            res2 = store.search(p.HistorySearchParams(query="ortakhedef", limit=20))
            assert res2.hits == []

            # Geri açılınca yeniden görünür
            active_hidden.pop()
            res3 = store.search(p.HistorySearchParams(query="ortakhedef", limit=20))
            assert len(res3.hits) == 20
        finally:
            store.close()
    finally:
        db.close()


# --- 4. DÜŞÜK: Poller hidden_folders eşzamanlı kilitli okuma ---

def test_bulgu4_poller_hidden_folders_kilitli_tutarli_okuma(tmp_path: Path):
    vault = tmp_path / "vault"
    for i in range(10):
        d = vault / "projeler" / f"P{i}"
        d.mkdir(parents=True)
        (d / f"P{i}.md").write_bytes(
            f"---\ntype: proje\nid: p{i}\nsensitivity: E4\nklasör: {tmp_path / f'c{i}'}\n---\n".encode("utf-8")
        )
    poller = Poller(vault, _FakeHub())
    errors: list[Exception] = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                snap = poller.history_filter_snapshot()
                _ = poller.hidden_folders()
                _ = poller.hidden_project_ids()
                assert isinstance(snap.hidden_folders, tuple)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                return

    t = threading.Thread(target=reader)
    t.start()
    try:
        for round_i in range(15):
            f = vault / "projeler" / f"P{round_i % 10}" / f"P{round_i % 10}.md"
            sens = "E2" if round_i % 2 == 0 else "E4"
            f.write_bytes(
                f"---\ntype: proje\nid: p{round_i % 10}\nsensitivity: {sens}\nklasör: {tmp_path / f'c{round_i % 10}'}\n---\n".encode("utf-8")
            )
            st = f.stat()
            os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + (round_i + 1) * 1_000_000_000))
            poller.refresh(publish=False)
    finally:
        stop.set()
        t.join(timeout=5)
    assert errors == []


# --- 5. DÜŞÜK: id:<TAB> geçerli YAML görünürlüğü ---

def test_bulgu5_id_tab_gecerli_gorunur_ve_atlatma_kapali():
    mcp = _mcp()
    for ok in (
        b"---\nsensitivity:\tE3\nid:\ta\n---\n",
        b"---\nsensitivity: E2\nid:\t'a'\t# yorum\n---\n",
        b'---\nsensitivity: E2\nid:\t"a"\t\n---\n',
        b"---\nsensitivity:\tE2\nid: \ta\t# yorum\n---\n",
    ):
        res = gate.evaluate_bytes(ok)
        assert res.visible is True, (ok, res.reason)
        assert res.card_id == "a", (ok, res.card_id)
        assert mcp._is_e4(ok) is False, ok
        assert mcp._frontmatter_ids(ok) == ["a"]

    for bad in (
        b"---\nsensitivity:\tE3\nid:\ta\t# E4\n---\n",
        b"---\nsensitivity:\tE3\n\tid: a\n---\n",
        b"---\nsensitivity:\tE3\nid:\t\n  a\n---\n",
        b"---\nsensitivity:\tE3\nid:\t!!str a\n---\n",
    ):
        res = gate.evaluate_bytes(bad)
        assert res.visible is False, (bad, res.reason)
        assert mcp._is_e4(bad) is True, bad


# --- 6. DÜŞÜK: Gerçek eşzamanlı TOCTOU yarışı ---

@pytest.mark.skipif(os.name != "nt", reason="NTFS junction yarışı yalnız Windows")
def test_bulgu6_gercek_eszamanli_toctou_yarisi_sizdirmaz(tmp_path: Path):
    import _winapi

    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    clean_dir = tmp_path / "clean_src"
    clean_dir.mkdir(parents=True)
    (vault / "ozel" / "R.md").write_bytes(b"---\nsensitivity: E2\n---\nSECRET_RACE\n")
    (clean_dir / "R.md").write_bytes(b"---\nsensitivity: E2\n---\nTEMIZ_RACE\n")
    target_dir = vault / "projeler" / "R"
    (vault / "projeler").mkdir(parents=True)
    target_file = target_dir / "R.md"

    stop = threading.Event()
    leaked: list[bytes] = []

    def swapper():
        toggle = False
        while not stop.is_set():
            try:
                if os.path.lexists(target_dir):
                    if gate.is_reparse_or_link(target_dir):
                        os.rmdir(target_dir)
                    else:
                        shutil.rmtree(target_dir, ignore_errors=True)
                if toggle:
                    _winapi.CreateJunction(str(vault / "ozel"), str(target_dir))
                else:
                    target_dir.mkdir(exist_ok=True)
                    (target_dir / "R.md").write_bytes(b"---\nsensitivity: E2\n---\nTEMIZ_RACE\n")
                toggle = not toggle
            except OSError:
                pass

    t = threading.Thread(target=swapper)
    t.start()
    try:
        for _ in range(150):
            try:
                raw = gate.read_note_bytes(target_file, vault_root=vault)
                if b"SECRET_RACE" in raw:
                    leaked.append(raw)
                    break
            except OSError:
                pass
    finally:
        stop.set()
        t.join(timeout=5)
        if os.path.lexists(target_dir):
            if gate.is_reparse_or_link(target_dir):
                os.rmdir(target_dir)
            else:
                shutil.rmtree(target_dir, ignore_errors=True)

    assert leaked == [], "Eşzamanlı TOCTOU yarışında ozel/ içeriği sızdı!"


def test_bulgu1_ek_kenar_durumlar_bozuk_klasor_ve_yapisal_bicimler(tmp_path: Path):
    # 1. Çift tırnak sonda ters bölü, tek tırnak, blok skaler, akış eşleme: hepsi doğru çıkarılır
    c1 = tmp_path / "c1"
    c2 = tmp_path / "c2"
    c3 = tmp_path / "c3"
    c4 = tmp_path / "c4"
    cases = [
        f'---\nsensitivity: E4\nklasör: "{c1}\\" # yorum\n---\n'.encode("utf-8"),
        f"---\nsensitivity: E4\nklasör: '{c2}' # yorum\n---\n".encode("utf-8"),
        f"---\nsensitivity: E4\nklasör: >\n  {c3}\n---\n".encode("utf-8"),
        f'---\n{{sensitivity: E4, klasör: "{c4}"}}\n---\n'.encode("utf-8"),
    ]
    expected = [str(c1) + "\\", str(c2), str(c3), str(c4)]
    for raw, exp in zip(cases, expected):
        res = gate.evaluate_bytes(raw)
        assert res.visible is False
        folders, unc = gate.extract_hidden_folders_bytes(raw, res)
        assert unc is False, (raw, folders)
        assert any(f.rstrip("\\") == exp.rstrip("\\") for f in folders), (raw, folders, exp)

    # 2. klasör değerinin İÇİNDE geçersiz UTF-8 baytı -> kısıtlı mod (uncertain=True)
    bad_utf8_folder = f"---\nsensitivity: E4\nklasör: {tmp_path}\\sec".encode("utf-8") + b"\xffret\n---\n"
    _, unc_bad = gate.extract_hidden_folders_bytes(bad_utf8_folder, gate.evaluate_bytes(bad_utf8_folder))
    assert unc_bad is True

    # 3. YAML alias (klasör: *dir) -> kısıtlı mod (uncertain=True)
    alias_card = b"---\nsensitivity: E4\nklas\xc3\xb6r: *dir\n---\n"
    _, unc_alias = gate.extract_hidden_folders_bytes(alias_card, gate.evaluate_bytes(alias_card))
    assert unc_alias is True

    # 4. Dosya boyutu > MAX_NOTE_BYTES -> kısıtlı mod (uncertain=True)
    oversize = b"---\nsensitivity: E4\n---\n" + b"a" * (gate.MAX_NOTE_BYTES + 10)
    _, unc_big = gate.extract_hidden_folders_bytes(oversize, gate.evaluate_bytes(oversize))
    assert unc_big is True

    # 5. klasör altında iç içe eşleme -> kısıtlı mod (uncertain=True)
    nested_map = f"---\nsensitivity: E4\nklasör:\n  yol: {c1}\n---\n".encode("utf-8")
    _, unc_map = gate.extract_hidden_folders_bytes(nested_map, gate.evaluate_bytes(nested_map))
    assert unc_map is True

    # 6. Çok satırlı akış eşlemede tırnaksız virgüllü klasör -> hem ham hem virgülsüz çıkarılır
    mflow = f"---\n{{\n  sensitivity: E4,\n  klasör: {c2},\n  durum: aktif\n}}\n---\n".encode("utf-8")
    f_mf, unc_mf = gate.extract_hidden_folders_bytes(mflow, gate.evaluate_bytes(mflow))
    assert unc_mf is False and str(c2) in f_mf


@pytest.mark.skipif(os.name != "nt", reason="NTFS junction yalnız Windows")
def test_bulgu1b_kisitli_modda_gorunur_klasor_icinden_junction_kacisi_sizdirmaz(tmp_path: Path):
    import _winapi

    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        code_acik = tmp_path / "code" / "acik"
        code_giz = tmp_path / "code" / "giz"
        code_acik.mkdir(parents=True)
        code_giz.mkdir(parents=True)
        junc = code_acik / "kacis"
        _winapi.CreateJunction(str(code_giz), str(junc))
        try:
            _seed_sessions(
                db,
                tmp_path / "claude",
                [
                    (SID_ACIK, "C--code-acik", str(code_acik), "juncescape temiz"),
                    (SID_GIZ1, "C--code-acik-kacis", str(junc), "juncescape gizli"),
                ],
                lambda cwd: "acik",
            )
            store = HistoryStore(
                db.path,
                hidden_folders=lambda: (),
                hidden_projects=lambda: frozenset(),
                visible_folders=lambda: {"acik": code_acik},
                restricted=True,
                vault_name="vault",
            )
            try:
                sr = store.search(p.HistorySearchParams(query="juncescape"))
                assert [h.session_id for h in sr.hits] == [SID_ACIK]
                sl = store.sessions(p.HistorySessionsParams())
                assert [s.id for s in sl.sessions] == [SID_ACIK]
                assert store.session(SID_GIZ1) is None
            finally:
                store.close()
        finally:
            os.rmdir(junc)
    finally:
        db.close()


def test_bulgu1b_hardlink_karti_silinince_bellekten_tam_temizlenir(tmp_path: Path):
    vault = tmp_path / "vault"
    code_p = tmp_path / "code" / "p1"
    code_p.mkdir(parents=True)
    (vault / "projeler" / "P1").mkdir(parents=True)
    card = vault / "projeler" / "P1" / "P1.md"
    card.write_bytes(f"---\ntype: proje\nid: p1\nsensitivity: E2\nklasör: {code_p}\n---\n".encode("utf-8"))
    poller = Poller(vault, _FakeHub())
    assert [x.id for x in poller.projects()] == ["p1"]

    # Hardlink'e dönüşünce son bilinen gizli klasör bellekte korunur
    hl = tmp_path / "hl_p1.md"
    os.link(card, hl)
    poller.refresh(publish=False)
    assert poller.history_restricted() is True
    assert any(str(f).lower() == str(code_p).lower() for f in poller.hidden_folders())

    # Hardlink kart silinince ardışık 3 tur sonunda kısıtlı mod ve bellekteki eski gizli kayıtlar tamamen temizlenir
    card.unlink()
    for _ in range(3):
        poller.refresh(publish=False)
    assert poller.history_restricted() is False
    assert poller.hidden_folders() == ()
    assert "p1" not in poller.hidden_project_ids()


@pytest.mark.skipif(os.name != "nt", reason="Paylaşımsız dosya kilidi yalnız Windows")
def test_bulgu1b_windows_paylasimsiz_kilitli_kart_kisitli_mod(tmp_path: Path):
    import ctypes
    from ctypes import wintypes

    vault = tmp_path / "vault"
    (vault / "projeler" / "Lock").mkdir(parents=True)
    lock_card = vault / "projeler" / "Lock" / "Lock.md"
    lock_card.write_bytes(b"---\ntype: proje\nid: lk\nsensitivity: E4\nklas\xc3\xb6r: C:\\code\\lk\n---\n")

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    invalid = ctypes.c_void_p(-1).value
    # dwShareMode=0: paylaşımsız kilit
    handle = k32.CreateFileW(str(lock_card), 0x80000000 | 0x40000000, 0, None, 3, 0, None)
    assert handle != invalid
    try:
        poller = Poller(vault, _FakeHub())
        assert poller.history_restricted() is True
    finally:
        k32.CloseHandle(handle)
    poller.refresh(publish=False)
    assert poller.history_restricted() is False


def test_bulgu2_poller_onbellek_anahtar_alanlari_gecersizlestirme(tmp_path: Path):
    vault = tmp_path / "vault"
    d = vault / "projeler" / "Swap"
    d.mkdir(parents=True)
    card = d / "Swap.md"
    orig_bytes = b"---\ntype: proje\nid: sw\nsensitivity: E2\n---\n# A\n"
    card.write_bytes(orig_bytes)
    st0 = os.lstat(card)

    poller = Poller(vault, _FakeHub())
    assert [x.id for x in poller.projects()] == ["sw"]

    # Aynı boyut ve aynı mtime ama FARKLI dosya kimliği (st_ino değişimi: başka dosya os.replace)
    alt = tmp_path / "alt.md"
    e4_bytes = b"---\ntype: proje\nid: sw\nsensitivity: E4\n---\n# A\n"
    assert len(e4_bytes) == len(orig_bytes)
    alt.write_bytes(e4_bytes)
    os.utime(alt, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    os.replace(alt, card)
    st1 = os.lstat(card)
    assert st1.st_size == st0.st_size and st1.st_mtime_ns == st0.st_mtime_ns
    if st1.st_ino != st0.st_ino:
        # Tek refresh turunda (RECHECK_EVERY beklemeden!) st_ino değişimi önbelleği kırar ve E4 hemen gizlenir
        poller.refresh(publish=False)
        assert poller.projects() == []
