"""P30 bağımsız denetim: saldırgan uç noktalar ve ayırt edicilik (kırmızı -> yeşil). Yalnız sahte vault."""

import json
import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root
from masa_daemon.history.service import HistoryStore
from masa_daemon.vault import edits
from masa_daemon.vault.pano import parse_pano
from masa_daemon.vault.proposals import VaultEdits
from masa_daemon.vault.writer import EditError, VaultWriter, WriteRefused, check_path

from test_p30 import (  # noqa: F401
    CARD, DEV, MIGRATIONS, OLD, PANO, PANO_REL, READ, SID, TOKEN, W, _call, _fake_term, _mklink, _transcript, _ws,
    app_client, card_text, vault)


def _term(tid: str, hidden: bool = False):
    t = _fake_term(tid, hidden, set())
    t.model = lambda: p.Terminal(id=tid, launch_id="l" + tid, profile="claude", hidden=t.hidden, title="x",
                                 cwd="C:\\x", status="running", started_at=0, last_activity_at=0)
    return t


# --- gizli oturum: kalıcılık (terminal kapanınca / daemon yeniden başlayınca gizlilik düşmemeli) ---

def test_gizli_terminal_kapandiktan_sonra_etkinligi_mcp_den_gizli(app_client):
    client, app = app_client
    mgr, db = app.state.terminals, app.state.db
    mgr.terminals["t1"] = _term("t1")
    ws = _ws(client, TOKEN)
    assert _call(ws, "terminal.set_hidden", {"id": "t1", "hidden": True})["ok"]
    mgr.bind_session("lt1", "sess-gizli")
    del mgr.terminals["t1"]  # terminal kapandı: canlı gizli kümesi artık boş
    db.add_activity("prompt", terminal_id="t1", session_id="sess-gizli", detail={})
    db.add_activity("tool.end", session_id="sess-gizli", detail={})  # yalnız oturum kimliği
    db.add_activity("tool.end", terminal_id="t1", detail={})  # yalnız terminal kimliği
    db.add_activity("prompt", project_id="projeler-alfa", detail={"açık": "görünür"})
    read = _call(_ws(client, READ), "activity.list", {"limit": 50})
    assert read["ok"]
    assert [x["detail"] for x in read["data"]["items"]] == [{"açık": "görünür"}]
    write = _call(ws, "activity.list", {"limit": 50}, "2")
    assert len(write["data"]["items"]) == 4  # yazma token'ı hepsini görür


def test_gizlilik_isareti_yeni_acilista_da_kalir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    db.add_hidden_mark("terminal", "t9")
    db.add_hidden_mark("session", "s9")
    db.add_hidden_mark("session", "s9")  # tekrar zararsız
    db.close()
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    assert db.hidden_marks("terminal") == {"t9"} and db.hidden_marks("session") == {"s9"}
    db.close()


def test_ozel_klasorde_acilan_terminal_acilirken_isaretlenir(app_client, vault):
    _client, app = app_client
    mgr = app.state.terminals
    marks: list[tuple[str, str]] = []
    mgr.on_hidden_mark = lambda kind, ident: marks.append((kind, ident))
    mgr._mark_hidden(_term("t7", True))
    assert ("terminal", "t7") in marks


# --- gizli oturum: olay yolu (gerçek yayın) ---

def _events_until_response(ws, rid):
    out = []
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return out, msg
        out.append(msg)


def test_salt_okuma_istemcisi_gizli_olaylari_gercek_yayinda_almaz(app_client):
    client, app = app_client
    hub = app.state.hub
    hub.hidden_terminals = lambda: {"t1"}
    hub.hidden_sessions = lambda: {"s1"}

    def emit():
        hub.publish("terminal.opened", {"id": "t1", "launch_id": "l", "title": "GİZLİ-BAŞLIK", "hidden": True})
        hub.publish("agent.updated", {"session_id": "s1", "terminal_id": None, "state": "working"})
        hub.publish("activity.appended", {"id": "a", "terminal_id": "t1", "kind": "prompt"})
        hub.publish("terminal.exited", {"id": "t1"})
        hub.publish("restore.changed", {"items": [{"title": "GİZLİ-BAŞLIK"}]})
        hub.publish("attention.changed", {"items": [{"session_id": "s1"}, {"session_id": "s2"}]})
        hub.publish("terminal.updated", {"id": "t2", "launch_id": "m", "title": "açık"})

    reader = _ws(client, READ)
    _call(reader, "snapshot", {}, "0")  # istemci kayıtlı
    reader.portal.call(emit)  # olay döngüsünde yayınla (gerçek hub.publish yolu)
    events, _resp = _events_until_response(_send(reader, "snapshot", {}, "z"), "z")
    names = [e["event"] for e in events]
    assert "GİZLİ-BAŞLIK" not in json.dumps(events, ensure_ascii=False)
    assert names == ["attention.changed", "terminal.updated"], names
    assert events[0]["data"]["items"] == [{"session_id": "s2"}]


def _send(ws, cmd, data, rid):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    return ws


# --- geçmiş: hidden bayrağı her sorguda süzer (dizinleyici yarışta turları yazmış olsa bile) ---

def test_gizli_bayrakli_oturum_arama_liste_detay_ve_devamda_gorunmez(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "sızıntıkelimesi içeren istem")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    idx.conn.execute("UPDATE sessions SET hidden=1 WHERE id=?", (SID,))  # bayrak var, turlar yerinde
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    store = HistoryStore(db.path)
    assert store.search(p.HistorySearchParams(query="sızıntıkelimesi")).hits == []
    assert store.sessions(p.HistorySessionsParams()).sessions == []
    assert store.session(SID) is None and store.row(SID) is None
    idx.close()
    store.close()
    db.close()


# --- hook'suz gizli terminal: döküm kimlik bağlanana kadar dizine girmemeli ---

def test_karantina_penceresindeki_dokum_dizine_girmez(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    gizli = _transcript(cfg, SID, "karantinasözcüğü")
    baska = cfg / "projects" / "C--code-beta" / "bbbbbbbb-2222-3333-4444-555555555555.jsonl"
    baska.parent.mkdir(parents=True)
    baska.write_text(json.dumps({"type": "user", "cwd": "C:\\code\\beta", "timestamp": "2026-11-17T10:00:00Z",
                                 "message": {"role": "user", "content": "serbest"}}) + "\n", "utf-8")
    now = time.time()
    q = [("C--code-alfa", now - 60, None)]
    idx = Indexer(db.path, quarantine=lambda: q)
    idx.run([Root(cfg, None)])
    n = idx.conn.execute("SELECT COUNT(*) FROM turns WHERE norm LIKE '%karantinasozcugu%'").fetchone()[0]
    assert n == 0
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1  # yalnız beta
    # pencere kalksa da bir kez karantinaya giren dosya yeniden yazılmaz (terminal kapandı, kimlik hiç bağlanmadı)
    with open(gizli, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "ikinci"}}) + "\n")
    q.clear()
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    idx.close()
    db.close()


def test_karantina_penceresi_kapandiktan_sonra_dogan_dokum_dizine_girer(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "pencere kapandıktan sonra")
    now = time.time()
    idx = Indexer(db.path, quarantine=lambda: [("C--code-alfa", now - 3600, now - 1800)])  # yarım saat önce kapandı
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    idx.close()
    db.close()


def test_ayni_klasordeki_gorunur_terminalin_oturumu_karantinaya_girmez(tmp_path):
    """Gizli terminal açıkken aynı projede açılan görünür Claude'un konuşması geçmişte kalır; gizlininki yine girmez."""
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    gizli_sid, hooksuz_sid = "cccccccc-2222-3333-4444-555555555555", "dddddddd-2222-3333-4444-555555555555"
    db.set_hidden_window("t-gizli", "C--code-alfa", time.time() - 60, None)
    _transcript(cfg, SID, "görünür konuşma")
    db.open_run("l-gorunur", "claude", "C:\\code\\alfa")
    db.set_run_session("l-gorunur", SID)
    _transcript(cfg, gizli_sid, "gizli konuşma")
    db.open_run("l-gizli", "claude", "C:\\code\\alfa")
    db.add_hidden_mark("session", gizli_sid)
    db.set_run_session("l-gizli", gizli_sid)
    _transcript(cfg, hooksuz_sid, "sahibi bilinmeyen")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    assert [r[0] for r in idx.conn.execute("SELECT DISTINCT session_id FROM turns")] == [SID]
    idx.close()
    db.close()


def test_karantina_pencere_oncesi_dokume_dokunmaz(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "eski oturum")
    idx = Indexer(db.path, quarantine=lambda: [("C--code-alfa", time.time() + 3600, None)])  # pencere gelecekte
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    idx.close()
    db.close()


def test_hide_window_gorunur_terminalin_oturumunu_birakir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "görünür konuşma")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    idx.close()
    db.open_run("l1", "claude", "C:\\code\\alfa")
    db.set_run_session("l1", SID)
    store = HistoryStore(db.path)
    assert store.hide_window("C:\\code\\alfa", 0) == 0
    db.add_hidden_mark("session", SID)  # aynı oturum gizli terminalde sürerse yine silinir
    assert store.hide_window("C:\\code\\alfa", 0) == 1
    store.close()
    db.close()


def test_isareti_yazilamayan_gizli_oturum_gorunur_sayilmaz(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    db.open_run("l1", "claude", "C:\\code\\alfa")
    db._write_hidden = lambda store: None  # DB kilitli: işaret yalnız bellekte
    db.add_hidden_mark("session", SID)
    db.set_run_session("l1", SID)
    assert db.with_conn(lambda c: c.execute("SELECT last_session_id FROM terminal_runs").fetchone())[0] is None
    db.close()


def test_hook_gelmeyen_gizli_terminalin_penceresi_ve_sonradan_gizleme(app_client):
    _client, app = app_client
    mgr = app.state.terminals
    got: list[tuple[str, int]] = []
    wins: list[tuple] = []
    mgr.on_hidden_window = lambda cwd, since: got.append((cwd, since))
    mgr.on_window = lambda *a: wins.append(a)
    t = _term("t5")
    t.cwd, t.started_at = Path("C:/x/alfa"), 1_000_000
    mgr._apply_hidden(t, True)
    assert got == [(str(Path("C:/x/alfa")), 1_000_000)]
    assert wins == [("t5", "C--x-alfa", 1000.0, None)]
    mgr._apply_hidden(t, False)  # gizlilik kalkınca pencere kapanır (içindekiler gizli kalır)
    assert wins[1][:3] == ("t5", "C--x-alfa", 1000.0) and wins[1][3] is not None


def test_pencere_veritabanina_yazilir_ve_dizinleyici_oradan_okur(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "veritabanı penceresi")
    db.set_hidden_window("t1", "C--code-alfa", time.time() - 60, None)
    idx = Indexer(db.path)  # varsayılan: hidden_windows tablosu
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    db.set_hidden_window("t1", "C--code-alfa", time.time() - 60, time.time() - 30)  # kapandı; dosya zaten atlandı
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    idx.close()
    db.close()


def test_gecmis_hide_window_kimlik_olmadan_dizine_girmis_oturumu_siler(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "pencere içi gizli")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    store = HistoryStore(db.path)
    assert store.sessions(p.HistorySessionsParams()).sessions
    started = idx.conn.execute("SELECT started FROM sessions WHERE id=?", (SID,)).fetchone()[0]
    assert store.hide_window("C:\\code\\alfa", started - 5_000) == 1
    assert store.sessions(p.HistorySessionsParams()).sessions == []
    assert store.hide_window("C:\\code\\beta", 0) == 0
    idx.close()
    store.close()
    db.close()


# --- yazma: kapalı liste, gerçek dosyalarla (var olmayan dosya başka katmanda reddedilmesin) ---

@pytest.mark.parametrize("rel", ["projeler/ozel/ozel.md", "projeler/.depolar/.depolar.md",
                                 "projeler/Özel/Özel.md", "projeler/OZEL/OZEL.md"])
def test_ozel_adli_proje_klasoru_gercek_dosyayla_da_reddedilir(vault, rel):
    d = vault / "projeler" / Path(rel).parent.name
    d.mkdir(exist_ok=True)
    (d / Path(rel).name).write_text(card_text("x", []), "utf-8")
    with pytest.raises(WriteRefused) as e:
        check_path(vault, rel)
    assert e.value.code == "forbidden"


def test_hedef_klasorse_duz_dosya_degil(vault):
    (vault / "projeler" / "Beta").mkdir()
    (vault / "projeler" / "Beta" / "Beta.md").mkdir()
    with pytest.raises(WriteRefused) as e:
        check_path(vault, "projeler/Beta/Beta.md")
    assert e.value.code == "forbidden"


def test_junction_ve_realpath_birbirinin_yerine_gecmez(vault, tmp_path):
    """Ara klasör junction: hem 'bağlantı' denetimi hem realpath eşleşmesi tek başına yeterli olmalı."""
    import masa_daemon.vault.writer as w

    out = tmp_path / "dis" / "Gama"
    out.mkdir(parents=True)
    (out / "Gama.md").write_text(card_text("g", []), "utf-8")
    _mklink(vault / "projeler" / "Gama", out)
    orig = w._is_link
    w._is_link = lambda _p: False  # bağlantı denetimi devre dışıyken realpath yakalamalı
    try:
        with pytest.raises(WriteRefused):
            check_path(vault, "projeler/Gama/Gama.md")
    finally:
        w._is_link = orig
    with pytest.raises(WriteRefused):  # realpath normal; bağlantı denetimi yakalar
        check_path(vault, "projeler/Gama/Gama.md")


@pytest.mark.parametrize("rel", ["projeler/Alfa/Alfa.md:akis", "projeler/ALFA~1/Alfa.md", "\\\\s\\p\\Alfa.md",
                                 "projeler/Alfa/Alfa.md::$DATA"])
def test_surucu_akis_kisa_ad_ilk_katmanda_reddedilir(vault, rel):
    with pytest.raises(WriteRefused) as e:
        check_path(vault, rel)
    assert e.value.code == "forbidden"  # not_found değil: dosyaya erişmeden


# --- yazma: değerler ---

@pytest.mark.parametrize("bad", ["a\x00b", "a\x07b", "\u202eters", "\u2066x\u2069", "a\x7fb"])
def test_kontrol_ve_cift_yonlu_karakterler_reddedilir(vault, bad):
    with pytest.raises(EditError):
        edits.set_task_status("x", bad)
    with pytest.raises(EditError):
        edits.set_next_step(bad)


@pytest.mark.parametrize("bad", ["[[a", "x]]y[[", "[[a]] [[b", "]] [["])
def test_dengesiz_vikibaglanti_durum_hucresini_bozmaz(vault, bad):
    ids = [t for _, t in edits.task_ids(PANO)]
    with pytest.raises(EditError):
        edits.set_task_status(ids[0], bad)


@pytest.mark.parametrize("good", ["]]", "[[a]]", "[[a|b]]", "a|b", "a\\", "x \\| y", "[[a]] ve [[b]]", "`kod`", "# başlık"])
def test_pano_durum_enjeksiyonu_satiri_bozmaz(vault, good):
    ids = [t for _, t in edits.task_ids(PANO)]
    new = edits.set_task_status(ids[0], good)(PANO)
    before, after = parse_pano(PANO), parse_pano(new)
    assert len(before) == len(after)
    assert [t.id for t in before] == [t.id for t in after]
    assert after[0].status == " ".join(good.split())
    assert [(t.title, t.model, t.path) for t in before] == [(t.title, t.model, t.path) for t in after]
    assert new.count("\n") == PANO.count("\n")  # satır sayısı değişmez


def test_uzunluk_sinirlari(vault):
    ids = [t for _, t in edits.task_ids(PANO)]
    with pytest.raises(EditError):
        edits.set_task_status(ids[0], "x" * (edits.STATUS_MAX + 1))
    with pytest.raises(EditError):
        edits.set_next_step("x" * (edits.NEXT_MAX + 1))
    edits.set_task_status(ids[0], "x" * edits.STATUS_MAX)(PANO)  # sınırda geçer


# --- yazma: komut katmanı ---

def _svc(vault, db=None):
    poller = SimpleNamespace(root=vault, card_path=lambda pid: vault / "projeler" / "Alfa" / "Alfa.md",
                             tasks=lambda: [], pano_path=vault / PANO_REL)
    return VaultEdits(poller, VaultWriter(vault, vault.parent / "locks"), db)


def test_guvenli_kipte_vault_a_yazilmaz(vault):
    db = SimpleNamespace(safe_mode="bellek içi")
    svc = _svc(vault, db)
    before = (vault / DEV).read_bytes()
    params = p.VaultApplyParams(kind="handoff.next_step", project_id="projeler-alfa", value="yeni",
                                base_sha256="0" * 64)
    from masa_daemon.ws_control import ControlError

    with pytest.raises(ControlError):
        svc.apply_sync(params)
    assert (vault / DEV).read_bytes() == before


def test_degisiklik_yoksa_oneri_reddedilir(vault):
    svc = _svc(vault)
    from masa_daemon.ws_control import ControlError

    cur = "eski adım"
    with pytest.raises(ControlError) as e:
        svc.propose_sync(p.VaultEditParams(kind="handoff.next_step", project_id="projeler-alfa", value=cur))
    assert e.value.code == "bad_request"


def test_tekrar_oynatma_ikinci_uygulama_yazmaz(vault):
    svc = _svc(vault)
    prop = svc.propose_sync(p.VaultEditParams(kind="handoff.next_step", project_id="projeler-alfa", value="bir"))
    params = p.VaultApplyParams(kind="handoff.next_step", project_id="projeler-alfa", value="bir",
                                base_sha256=prop.sha256)
    assert svc.apply_sync(params).status == "written"
    after = (vault / DEV).read_bytes()
    assert svc.apply_sync(params).status == "conflict"
    other = p.VaultApplyParams(kind="handoff.next_step", project_id="projeler-alfa", value="iki",
                               base_sha256=prop.sha256)
    assert svc.apply_sync(other).status == "conflict"
    assert (vault / DEV).read_bytes() == after


def test_kilit_dosyasi_yetim_kalsa_da_yazma_tikanmaz(vault, tmp_path):
    """Çökmüş süreçten kalan kilit dosyası (içerik/boyut ne olursa olsun) yeni yazmayı engellemez."""
    locks = vault.parent / "locks"
    locks.mkdir()
    w = W(vault)
    prop = w.propose(DEV, edits.set_next_step("a"))
    import hashlib
    from masa_daemon.vault.writer import _key

    real = check_path(vault, DEV)
    (locks / (hashlib.sha1(_key(str(real)).encode()).hexdigest() + ".lock")).write_bytes(b"x" * 100)
    assert w.apply(DEV, edits.set_next_step("a"), prop.sha, "t", "t").status == "written"


@pytest.fixture
def app_pwsh(tmp_path, vault):
    from starlette.testclient import TestClient

    from masa_daemon import config
    from masa_daemon.app import create_app

    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n', "utf-8")
    (tmp_path / "code").mkdir()
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.hub.read_token = READ
    yield TestClient(app, base_url="http://127.0.0.1:8770"), app  # yaşam döngüsü (startup) başlatılmaz
    app.state.db.close()


def test_gercek_gizli_terminal_acilis_ve_kapanisinda_isaret_ve_pencere(app_pwsh):
    client, app = app_pwsh
    db = app.state.db
    ws = _ws(client, TOKEN)
    r = _call(ws, "terminal.open", {"profile": "pwsh", "hidden": True})
    assert r["ok"], r
    tid = r["data"]["id"]
    try:
        assert tid in db.hidden_marks("terminal")
        row = db.with_conn(lambda c: c.execute("SELECT dir, since, until FROM hidden_windows WHERE terminal_id=?",
                                               (tid,)).fetchone())
        assert row is not None and row[2] is None and row[1] <= time.time() + 1
        assert tid in app.state.hub.hidden_terminals()
    finally:
        assert _call(ws, "terminal.close", {"id": tid, "force": True}, "2")["ok"]
    row = db.with_conn(lambda c: c.execute("SELECT until FROM hidden_windows WHERE terminal_id=?", (tid,)).fetchone())
    assert row[0] is not None  # kapanınca pencere kapanır
    assert tid in app.state.hub.hidden_terminals()  # terminal gitti ama gizlilik kalıcı
    r2 = _call(ws, "terminal.open", {"profile": "pwsh", "hidden": False}, "3")  # açık terminal işaretlenmez
    try:
        assert r2["ok"] and r2["data"]["id"] not in db.hidden_marks("terminal")
    finally:
        _call(ws, "terminal.close", {"id": r2["data"]["id"], "force": True}, "4")
