"""K1R Denetim 6 bulguları: hardlink (YÜKSEK), TOCTOU tanıtıcı doğrulaması (ORTA),
history E4/gizli kart sorgu anı süzgeci (ORTA), etiketli id çakışması ve sensitivity:<TAB>E2 (DÜŞÜK).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root
from masa_daemon.history.service import HistoryStore, setup_history
from masa_daemon.vault import cards, fs_safety, gate
from masa_daemon.vault.poller import Poller
from masa_daemon.vault.writer import VaultWriter, WriteRefused
from masa_daemon.ws_control import ControlError

ROOT = Path(__file__).resolve().parents[2]
SID1 = "11111111-2222-3333-4444-555555555551"
SID2 = "22222222-2222-3333-4444-555555555552"
SID3 = "33333333-2222-3333-4444-555555555553"


class _FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_denetim6", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _user(text: str, cwd: str, ts: str = "2026-11-23T05:00:00Z") -> str:
    return _line({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"role": "user", "content": text}})


# --- 1. YÜKSEK: Hardlink (st_nlink > 1) ---

def test_bulgu1_hardlink_st_nlink_ve_tum_kapilar_reddeder(tmp_path: Path):
    mcp = _mcp()
    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    (vault / "projeler" / "H").mkdir(parents=True)
    (vault / "projeler" / "HD").mkdir(parents=True)

    secret = vault / "ozel" / "giz.md"
    secret.write_bytes(b"---\ntype: proje\nid: hlid\nsensitivity: E2\n---\n## Aktif Hedef\nSECRET_HL\n")
    assert os.lstat(secret).st_nlink == 1

    hl_card = vault / "projeler" / "H" / "H.md"
    hl_devir = vault / "projeler" / "HD" / "HD - devir.md"
    (vault / "projeler" / "HD" / "HD.md").write_bytes(b"---\ntype: proje\nid: hdid\nsensitivity: E2\n---\n")

    os.link(secret, hl_card)
    # Windows'ta gerçek hardlink için st_nlink == 2 doğrulaması
    assert os.lstat(hl_card).st_nlink == 2
    assert os.stat(hl_card).st_nlink == 2
    with open(hl_card, "rb") as fh:
        assert os.fstat(fh.fileno()).st_nlink == 2

    os.link(secret, hl_devir)
    assert os.lstat(hl_devir).st_nlink == 3

    # gate: is_closed, walk_projeler, read_note_bytes, evaluate_file
    assert gate.is_closed(vault, hl_card) is True
    assert gate.is_closed(vault, hl_devir) is True
    assert hl_card not in list(gate.walk_projeler(vault))
    assert hl_devir not in list(gate.walk_projeler(vault))
    with pytest.raises(OSError):
        gate.read_note_bytes(hl_card, vault_root=vault)
    assert gate.evaluate_file(hl_card, vault_root=vault).visible is False
    assert gate.evaluate_file(hl_card).visible is False

    # Poller: hardlink kartı hiç görünmez
    pl = Poller(vault, _FakeHub())
    assert "hlid" not in {x.id for x in pl.projects()}
    assert "H" not in {x.name for x in pl.projects()}

    # VaultWriter: hardlink reddi
    w = VaultWriter(vault)
    with pytest.raises(WriteRefused) as ei:
        w.read("projeler/H/H.md")
    assert ei.value.code == "forbidden"

    # MCP: card_state ve tool_devir hardlink'i sızdırmaz
    assert mcp._card_state(vault, "hlid") != "visible"
    assert mcp._card_state(vault, "H") == "hidden"
    mcp.daemon_call = lambda cmd, data=None: {
        "vault_root": str(vault),
        "code_root": str(tmp_path),
        "projects": [{"id": "hdid", "name": "HD"}],
    }
    with pytest.raises(mcp.ToolError):
        mcp.tool_devir({"proje": "HD"})


# --- 2. ORTA: TOCTOU — açılmış dosya tanıtıcısından doğrulama ---

@pytest.mark.skipif(os.name != "nt", reason="NTFS junction TOCTOU testi yalnız Windows")
def test_bulgu2_toctou_ust_dizin_junction_ozel_ve_disari(tmp_path: Path, monkeypatch):
    import _winapi

    mcp = _mcp()
    vault = tmp_path / "vault"
    outside = tmp_path / "disari"
    (vault / "ozel").mkdir(parents=True)
    (vault / "projeler" / "T").mkdir(parents=True)
    outside.mkdir(parents=True)

    t_file = vault / "projeler" / "T" / "T.md"
    t_file.write_bytes(b"---\ntype: proje\nid: tid\nsensitivity: E2\n---\nTEMIZ\n")
    (vault / "ozel" / "T.md").write_bytes(b"---\ntype: proje\nid: tid\nsensitivity: E2\n---\nSECRET_TOCTOU\n")
    (vault / "ozel" / "T - devir.md").write_bytes(
        b"---\nsensitivity: E2\n---\n## Aktif Hedef\nSECRET_DEVIR\n"
    )
    (outside / "T.md").write_bytes(b"---\ntype: proje\nid: tid\nsensitivity: E2\n---\nOUTSIDE_SECRET\n")

    # İlk kontrol temizken geçer
    assert gate.is_closed(vault, t_file) is False

    # Yarış penceresi: üst dizin silinip ozel'e junction yapılır
    shutil.rmtree(vault / "projeler" / "T")
    _winapi.CreateJunction(str(vault / "ozel"), str(vault / "projeler" / "T"))

    # Ön kontrol (is_closed) atlatılmış gibi simüle edilir: karar AÇILMIŞ tanıtıcıdan gelmeli
    monkeypatch.setattr(fs_safety, "is_closed", lambda _v, _p: False)
    with pytest.raises(OSError):
        gate.read_note_bytes(t_file, vault_root=vault)
    assert gate.evaluate_file(t_file, vault_root=vault).visible is False

    # Poller._load aynı tanıtıcı doğrulamasıyla sızdırmaz
    pl = Poller(vault, _FakeHub())
    monkeypatch.setattr("masa_daemon.vault.poller.is_closed", lambda _v, _p: False)
    with pytest.raises(OSError):
        pl._load(t_file, 0)
    assert pl.projects() == []

    # VaultWriter.read_doc ön kontrol atlatılsa da tanıtıcıdan yakalar
    from masa_daemon.vault import writer as wmod
    with pytest.raises(WriteRefused) as ei:
        wmod.read_doc(t_file, vault_root=vault)
    assert ei.value.code == "forbidden"

    # MCP tool_devir ön kontrol atlatılsa da tanıtıcıdan yakalar
    monkeypatch.setattr(mcp, "_is_closed", lambda _v, _p: False)
    monkeypatch.setattr(mcp, "_vault_forbidden", lambda _p, _v: False)
    monkeypatch.setattr(mcp, "_inside", lambda _c, _p: True)
    monkeypatch.setattr(mcp, "_proj_hidden", lambda _v, _pr: False)
    mcp.daemon_call = lambda cmd, data=None: {
        "vault_root": str(vault),
        "code_root": str(tmp_path),
        "projects": [{"id": "tid", "name": "T"}],
    }
    with pytest.raises(mcp.ToolError):
        mcp.tool_devir({"proje": "T"})

    # Üst dizin vault DIŞINA junction yapılırsa da tanıtıcı reddeder
    os.rmdir(vault / "projeler" / "T")
    _winapi.CreateJunction(str(outside), str(vault / "projeler" / "T"))
    with pytest.raises(OSError):
        gate.read_note_bytes(t_file, vault_root=vault)


def test_bulgu2_toctou_dosya_symlink_tanitici_reddi(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    (vault / "projeler" / "S").mkdir(parents=True)
    secret = vault / "ozel" / "s.md"
    secret.write_bytes(b"---\nsensitivity: E2\n---\nSECRET_SYM\n")
    sym = vault / "projeler" / "S" / "S.md"
    try:
        os.symlink(secret, sym)
    except OSError:
        pytest.skip("dosya symlink yetkisi yok")

    # Ön kontrol atlatılsa bile FILE_FLAG_OPEN_REPARSE_POINT + tanıtıcı kontrolü reddeder
    monkeypatch.setattr(fs_safety, "is_closed", lambda _v, _p: False)
    with pytest.raises(OSError):
        gate.read_note_bytes(sym, vault_root=vault)


# --- 3. ORTA: History — E4/gizli kartlı projenin oturumları sorgu anında kapanır ---

def test_bulgu3_history_gizli_proje_oturumu_sorgu_aninda_gizlenir(tmp_path: Path):
    mcp = _mcp()
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        vault = tmp_path / "vault"
        code_acik = tmp_path / "code" / "acik"
        code_gizli = tmp_path / "code" / "gizli_proj"
        code_tainted = tmp_path / "code" / "tainted_proj"
        code_bozuk = tmp_path / "code" / "bozuk_proj"
        for d in (code_acik, code_gizli, code_tainted, code_bozuk):
            d.mkdir(parents=True)

        (vault / "projeler" / "Acik").mkdir(parents=True)
        (vault / "projeler" / "Acik" / "Acik.md").write_text(
            f"---\ntype: proje\nid: acik\nsensitivity: E2\nklasör: {code_acik}\n---\n",
            encoding="utf-8",
        )
        (vault / "projeler" / "Gizli").mkdir(parents=True)
        (vault / "projeler" / "Gizli" / "Gizli.md").write_text(
            f"---\ntype: proje\nid: gizli\nsensitivity: E4\nklasör: {code_gizli}\n---\n",
            encoding="utf-8",
        )
        # Tainted proje: görünür kart + aynı id'li E4 kartı
        (vault / "projeler" / "Tainted").mkdir(parents=True)
        (vault / "projeler" / "Tainted" / "Tainted.md").write_text(
            f"---\ntype: proje\nid: cakisan\nsensitivity: E2\nklasör: {code_tainted}\n---\n",
            encoding="utf-8",
        )
        (vault / "projeler" / "Tainted" / "TaintedE4.md").write_text(
            "---\ntype: proje\nid: cakisan\nsensitivity: E4\n---\n",
            encoding="utf-8",
        )
        # Bozuk YAML'lı gizli kart: yedek klasör çıkarımı ile kapanır
        (vault / "projeler" / "Bozuk").mkdir(parents=True)
        (vault / "projeler" / "Bozuk" / "Bozuk.md").write_text(
            f"---\ntype: proje\nid: !!str bozuk\nsensitivity: E4\nklasör: {code_bozuk}\n---\n",
            encoding="utf-8",
        )

        # Dökümler: gizli klasörlerde (alt dizin dahil) project=None olacak şekilde dizinlenir
        sid4 = "44444444-2222-3333-4444-555555555554"
        cfg_dir = tmp_path / "claude"
        for sid, folder_tag, cwd, prompt in (
            (SID1, "C--code-acik", str(code_acik), "ortakkelime acik oturum"),
            (SID2, "C--code-gizli", str(code_gizli / "alt"), "ortakkelime gizli oturum"),
            (SID3, "C--code-tainted", str(code_tainted), "ortakkelime tainted oturum"),
            (sid4, "C--code-bozuk", str(code_bozuk), "ortakkelime bozuk oturum"),
        ):
            f = cfg_dir / "projects" / folder_tag / f"{sid}.jsonl"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(_user(prompt, cwd=cwd), encoding="utf-8", newline="\n")

        poller = Poller(vault, _FakeHub())
        assert "acik" in poller.folders()
        assert "gizli" not in poller.folders()
        assert "cakisan" not in poller.folders()
        assert "bozuk" not in poller.folders()

        # Eski indeks kaydı senaryosu: Indexer gizli klasörleri bilmeden dizinledi (project=None)
        idx = Indexer(db.path, lambda c: "acik" if str(code_acik).lower() in c.lower() else None, vault_name="vault")
        idx.run([Root(cfg_dir, None)])
        idx.close()

        # setup_history üzerinden tüm okuma yolları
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
        try:
            # 1) history.search: gizli, tainted ve bozuk klasör oturumları dönmemeli (project=None olsalar bile!)
            sr = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="ortakkelime")))
            assert [h.session_id for h in sr.hits] == [SID1]

            # 2) history.sessions: yalnız açık oturum (sayfalama limit=1 ile de doğru döner)
            sl = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams(limit=1)))
            assert [s.id for s in sl.sessions] == [SID1]
            assert sl.more is False

            # 3) history.session: gizli, tainted ve bozuk oturumlar not_found
            for hidden_sid in (SID2, SID3, sid4):
                with pytest.raises(ControlError) as ei:
                    asyncio.run(handlers["history.session"](p.HistorySessionParams(id=hidden_sid)))
                assert ei.value.code == "not_found"

            # 4) history.continue: gizli oturum not_found
            with pytest.raises(ControlError) as ei4:
                asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID2)))
            assert ei4.value.code == "not_found"

            # 5) MCP masa_gecmis_ara: gizli oturum sızmaz
            def fake_daemon_call(cmd, data=None):
                if cmd == "snapshot":
                    return {"vault_root": str(vault), "code_root": str(tmp_path / "code"), "projects": []}
                if cmd == "history.search":
                    res = asyncio.run(handlers["history.search"](p.HistorySearchParams(**data)))
                    return res.model_dump(mode="json")
                raise AssertionError(cmd)

            mcp.daemon_call = fake_daemon_call
            out = json.loads(mcp.tool_gecmis_ara({"sorgu": "ortakkelime"}))
            assert [h["oturum"] for h in out["sonuclar"]] == [SID1]

            # 6) Kart sonradan E2 -> E4 olunca eski indeksli kayıt (project="acik") hemen kapanır (migration yok)
            (vault / "projeler" / "Acik" / "Acik.md").write_text(
                f"---\ntype: proje\nid: acik\nsensitivity: E4\nklasör: {code_acik}\n---\n",
                encoding="utf-8",
            )
            poller.refresh(publish=False)
            sr_after = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="ortakkelime")))
            assert sr_after.hits == []
            sl_after = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams()))
            assert sl_after.sessions == []
            with pytest.raises(ControlError):
                asyncio.run(handlers["history.session"](p.HistorySessionParams(id=SID1)))

            # 7) Süzgeç sağlayıcısı hata verirse fail-closed: hiçbir oturum dönmez
            broken_store = HistoryStore(
                db.path,
                hidden_folders=lambda: (_ for _ in ()).throw(RuntimeError("hata")),
                vault_name="vault",
            )
            try:
                assert broken_store.search(p.HistorySearchParams(query="ortakkelime")).hits == []
                assert broken_store.sessions(p.HistorySessionsParams()).sessions == []
                assert broken_store.session(SID1) is None
            finally:
                broken_store.close()
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


# --- 4. DÜŞÜK: Etiketli id çakışması ve sensitivity:<TAB>E2 ---

@pytest.mark.parametrize("e4_card", [
    b"---\ntype: proje\nid: !!str dup1\nsensitivity: E4\n---\n",
    b'---\ntype: proje\nid: !!str "dup1"\nsensitivity: E4\n---\n',
    b"---\ntype: proje\nid: !<tag:yaml.org,2002:str> dup1\nsensitivity: E4\n---\n",
    b"---\ntype: proje\nid: &anc dup1\nsensitivity: E4\n---\n",
    b"---\ntype: proje\n!!str id: dup1\nsensitivity: E4\n---\n",
    b"---\n{type: proje, id: dup1, sensitivity: E4}\n---\n",
    b'---\n{type: proje, id: !!str "dup1", sensitivity: E4}\n---\n',
])
def test_bulgu4_etiketli_ve_akis_id_cakismasi_karartilir(tmp_path: Path, e4_card: bytes):
    mcp = _mcp()
    vault = tmp_path / "vault"
    pr = vault / "projeler" / "Dup"
    pr.mkdir(parents=True)
    (pr / "Dup.md").write_bytes(b"---\ntype: proje\nid: dup1\nsensitivity: E2\n---\n")
    (pr / "DupE4.md").write_bytes(e4_card)

    assert "dup1" in gate.frontmatter_ids(e4_card)
    assert mcp._card_state(vault, "dup1") == "hidden"
    pl = Poller(vault, _FakeHub())
    assert "dup1" not in {x.id for x in pl.projects()}


def test_bulgu5_sensitivity_tab_gecerli_gorunur_e4_atlatmasi_kapali():
    mcp = _mcp()
    for ok in (
        b"---\nsensitivity:\tE2\n---\n# govde\n",
        b"---\nsensitivity: \tE2\n---\n# govde\n",
        b"---\nsensitivity:\t'E2'\n---\n# govde\n",
        b'---\nsensitivity:\t"E2"\t# yorum\n---\n# govde\n',
        b"---\nsensitivity:\tE1\t\n---\n# govde\n",
    ):
        res = gate.evaluate_bytes(ok)
        assert res.visible is True, (ok, res.reason)
        assert mcp._is_e4(ok) is False, ok

    for bad in (
        b"---\nsensitivity:\tE4\n---\n",
        b"---\nsensitivity:\tE2\t# E4\n---\n",
        b"---\nsensitivity:\tE2\nsensitivity:\tE4\n---\n",
        b"---\n\tsensitivity: E2\n---\n",
        b"---\nsensitivity:\t\n  E2\n---\n",
        b'---\nsensitivity:\t"E2\t"\n---\n',
        b"---\nsensitivity:\t!!str E2\n---\n",
        b"---\nsensitivity:\tE2\tE4\n---\n",
    ):
        res = gate.evaluate_bytes(bad)
        assert res.visible is False, (bad, res.reason)
        assert mcp._is_e4(bad) is True, bad
