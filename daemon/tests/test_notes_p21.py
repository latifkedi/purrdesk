"""P21: Notlar kuyruğu — depo, göç, API (kontrol soketi) ve ajan CLI'si (tools/notlar.py)."""

import json
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, notes
from masa_daemon import protocol as p
from masa_daemon.app import create_app
from masa_daemon.db import Database, SafeModeError, register

ROOT = Path(__file__).resolve().parents[2]
REAL_MIGRATIONS = ROOT / "migrations"
CLI = ROOT / "tools" / "notlar.py"
TOKEN = "not-test"
HOST = "127.0.0.1:8770"


def make_db(tmp_path, migrations=REAL_MIGRATIONS) -> Database:
    return Database(tmp_path / "masa.db", migrations, tmp_path / "backups")


def add(db: Database, text, **kw) -> p.Note:
    return db.with_conn(lambda c: notes.add_note(c, text, **kw), write=True)


# --- depo ---

def test_ekleme_tur_ve_normalize(tmp_path):
    db = make_db(tmp_path)
    link = add(db, "  bak: HTTPS://github.com/ornek/skill  ")
    assert link.kind == "link" and link.status == "acik" and link.source == "masa"
    assert link.text == "bak: HTTPS://github.com/ornek/skill"  # baş/son boşluk kırpıldı
    duz = add(db, "satır1\r\nsatır2\rsatır3\x1b[31mkırmızı\x07\x9b", source="cli", project="  Masa \n proje ")
    assert duz.kind == "metin" and duz.source == "cli" and duz.project == "Masa proje"
    assert duz.text == "satır1\nsatır2\nsatır3[31mkırmızı"  # CRLF/CR -> LF, ESC/BEL/C1 atıldı
    assert add(db, "ftp://x.y ve javascript:alert(1) ve file:///C:/x").kind == "metin"  # yalnız http(s) link
    emoji = add(db, "Çağrı ğüşiöç İ ı 🧥👍🏽 \t sekme")
    assert emoji.text == "Çağrı ğüşiöç İ ı 🧥👍🏽 \t sekme"
    assert [n.id for n in db.with_conn(notes.list_notes)] == [emoji.id, 3, duz.id, link.id]  # en yeni üstte
    db.close()


@pytest.mark.parametrize("bad", ["", "   ", "\r\n\t ", "\x00\x1b", 5, None])
def test_bos_ya_da_metin_olmayan_reddedilir(tmp_path, bad):
    db = make_db(tmp_path)
    with pytest.raises(notes.NoteError) as e:
        add(db, bad)
    assert e.value.code == "bad_request"
    assert db.with_conn(notes.list_notes) == []


def test_boyut_siniri_bayt_olarak(tmp_path):
    db = make_db(tmp_path)
    assert add(db, "a" * notes.MAX_TEXT_BYTES).text == "a" * notes.MAX_TEXT_BYTES
    with pytest.raises(notes.NoteError, match="çok uzun"):
        add(db, "a" * (notes.MAX_TEXT_BYTES + 1))
    with pytest.raises(notes.NoteError, match="çok uzun"):  # 5462 karakter ama 16386 bayt
        add(db, "ğ" * (notes.MAX_TEXT_BYTES // 2 + 1))
    with pytest.raises(notes.NoteError, match="geçersiz karakter"):  # eşsiz vekil
        add(db, "a\ud800b")
    with pytest.raises(notes.NoteError, match="proje"):
        add(db, "x", project="p" * 81)


def test_guncelleme_silme_ve_olmayan_kimlik(tmp_path):
    db = make_db(tmp_path)
    n = add(db, "iş", now=1000)
    up = db.with_conn(lambda c: notes.update_note(c, n.id, status="isleniyor", agent_note=" başladım ", now=2000),
                      write=True)
    assert (up.status, up.agent_note, up.created_at, up.updated_at) == ("isleniyor", "başladım", 1000, 2000)
    cleared = db.with_conn(lambda c: notes.update_note(c, n.id, agent_note="", project=""), write=True)
    assert cleared.agent_note is None and cleared.project is None and cleared.status == "isleniyor"
    for fn in (lambda c: notes.update_note(c, 999, status="bitti"), lambda c: notes.update_note(c, 999),
               lambda c: notes.delete_note(c, 999)):
        with pytest.raises(notes.NoteError) as e:
            db.with_conn(fn, write=True)
        assert e.value.code == "not_found"
    for bad in (0, -1, True, "1"):
        with pytest.raises(notes.NoteError) as e:
            db.with_conn(lambda c, b=bad: notes.delete_note(c, b), write=True)
        assert e.value.code == "bad_request"
    with pytest.raises(notes.NoteError, match="geçersiz durum"):
        db.with_conn(lambda c: notes.update_note(c, n.id, status="silindi"), write=True)
    db.with_conn(lambda c: notes.delete_note(c, n.id), write=True)
    assert db.with_conn(notes.list_notes) == []


def test_sayi_siniri_eszamanli_eklemede_asilmaz(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "MAX_NOTES", 10)
    make_db(tmp_path).close()
    results: list[str] = []

    def worker():
        conn = sqlite3.connect(tmp_path / "masa.db", timeout=10, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=10000")
        try:
            for _ in range(5):
                try:
                    notes.add_note(conn, "eşzamanlı", source="cli")
                    results.append("ok")
                except notes.NoteError as e:
                    results.append(e.code)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert results.count("ok") == 10 and results.count("limit_reached") == 10
    with sqlite3.connect(tmp_path / "masa.db") as c:
        ids = [r[0] for r in c.execute("SELECT id FROM notes")]
    assert len(ids) == len(set(ids)) == 10


def test_eski_veritabani_goc_ile_yukselir_ve_korunur(tmp_path):
    old = tmp_path / "old_mig"
    old.mkdir()
    shutil.copy(REAL_MIGRATIONS / "0001_init.sql", old)
    make_db(tmp_path, old).close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        c.execute("INSERT INTO settings VALUES ('layout', '{\"a\": 1}')")
    db = make_db(tmp_path)
    assert db.safe_mode is None
    assert db.settings() == {"layout": {"a": 1}}
    add(db, "göçten sonra")
    db.close()
    assert list((tmp_path / "backups").glob("masa.db.v1.*.bak"))  # göç öncesi yedek
    db = make_db(tmp_path)  # yeniden açılış: notlar kalıcı
    assert [n.text for n in db.with_conn(notes.list_notes)] == ["göçten sonra"]
    db.close()


def test_guvenli_kipte_not_yazilmaz(tmp_path):
    (tmp_path / "masa.db").write_bytes(b"sqlite degil" * 100)
    db = make_db(tmp_path)
    assert db.safe_mode
    with pytest.raises(SafeModeError):
        add(db, "kaybolur")


# --- API ---

def connect(client):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def call(ws, cmd, data, rid="1"):
    """Yanıtı döner; araya giren olayları `ws.events` listesine biriktirir."""
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if "event" in msg:
            ws.events = [*getattr(ws, "events", []), msg]
            continue
        assert msg["id"] == rid  # hata yanıtı da istek kimliğini taşır
        return msg


def test_api_ekle_listele_guncelle_sil_ve_olaylar(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        r = call(ws, "note.add", {"text": "https://ornek.com/a\r\nikinci", "project": "Masa"}, "a")
        assert r["ok"] and r["data"]["kind"] == "link" and r["data"]["text"] == "https://ornek.com/a\nikinci"
        nid = r["data"]["id"]
        assert [e["event"] for e in ws.events] == ["note.changed"]
        call(ws, "note.add", {"text": "düz not 🎯", "source": "cli"}, "b")
        listed = call(ws, "note.list", {}, "c")["data"]["notes"]
        assert [n["text"] for n in listed] == ["düz not 🎯", "https://ornek.com/a\nikinci"]
        assert call(ws, "note.list", {"status": "bitti"}, "d")["data"]["notes"] == []
        up = call(ws, "note.update", {"id": nid, "status": "bitti", "agent_note": "tamam"}, "e")
        assert up["data"]["status"] == "bitti" and up["data"]["agent_note"] == "tamam"
        snap = call(ws, "snapshot", {}, "f")["data"]
        assert {n["id"]: n["status"] for n in snap["notes"]}[nid] == "bitti"
        ws.events = []
        assert call(ws, "note.delete", {"id": nid}, "g")["ok"] is True
        assert ws.events[-1]["event"] == "note.deleted" and ws.events[-1]["data"] == {"id": nid}
        assert len(call(ws, "snapshot", {}, "h")["data"]["notes"]) == 1
        ws.__exit__(None, None, None)


def test_api_hatalari_kimligi_korur(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        for rid, cmd, data, code in (
            ("1", "note.add", {"text": "   "}, "bad_request"),
            ("2", "note.add", {"text": "x" * (16 * 1024 + 1)}, "bad_request"),
            ("3", "note.update", {"id": 4242, "status": "bitti"}, "not_found"),
            ("4", "note.delete", {"id": 4242}, "not_found"),
        ):
            r = call(ws, cmd, data, rid)
            assert r["ok"] is False and r["error"]["code"] == code, r
        assert call(ws, "note.list", {}, "5")["data"]["notes"] == []
        ws.__exit__(None, None, None)


def test_api_notlar_yeniden_baslatmada_kalici(tmp_path):
    for i in range(2):
        app = create_app(config.load_config(tmp_path, 8770), TOKEN)
        with TestClient(app, base_url=f"http://{HOST}") as client:
            ws = connect(client)
            if i == 0:
                assert call(ws, "note.add", {"text": "kalıcı mı?"})["ok"]
            else:
                assert [n["text"] for n in call(ws, "snapshot", {})["data"]["notes"]] == ["kalıcı mı?"]
            ws.__exit__(None, None, None)


def test_tablosuz_guvenli_kipte_liste_bos_ekleme_hata(tmp_path, monkeypatch):
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_bozuk.sql").write_text("BOZUK;", encoding="utf-8")
    monkeypatch.setattr(register, "MIGRATIONS_DIR", mig)
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        assert call(ws, "note.list", {}, "1")["data"]["notes"] == []
        assert call(ws, "snapshot", {}, "2")["data"]["notes"] == []
        r = call(ws, "note.add", {"text": "x"}, "3")
        assert r["ok"] is False and "güvenli kipte" in r["error"]["message"]
        ws.__exit__(None, None, None)


# --- CLI ---

def cli(root: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), "--root", str(root), *args], input=stdin,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


@pytest.fixture
def cli_root(tmp_path):
    (tmp_path / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
    return tmp_path


def test_cli_daemon_kapaliyken_sqlite(cli_root):
    r = cli(cli_root, "ekle", "Skill deposu: https://github.com/ornek/x 🚀", "--proje", "Masa")
    assert r.returncode == 0, r.stderr
    assert "eklendi #1 (link, sqlite)" in r.stdout
    assert cli(cli_root, "ekle", "-", stdin="çok\nsatırlı\n").returncode == 0  # metin kipi boru Windows'ta CRLF yollar
    r = cli(cli_root, "durum", "1", "bitti", "--not", "karantinaya alındı")
    assert r.returncode == 0 and "#1 -> bitti (sqlite)" in r.stdout
    out = json.loads(cli(cli_root, "liste", "--json").stdout)
    assert [(n["id"], n["status"], n["source"]) for n in out] == [(2, "acik", "cli"), (1, "bitti", "cli")]
    assert out[1]["agent_note"] == "karantinaya alındı" and out[0]["text"] == "çok\nsatırlı"
    acik = cli(cli_root, "liste", "--durum", "acik")
    assert acik.returncode == 0 and "#2 [açık]" in acik.stdout and "#1" not in acik.stdout
    for args, msg in ((("ekle", "  "), "boş"), (("durum", "99", "bitti"), "not yok"), (("durum", "0", "bitti"), "pozitif")):
        r = cli(cli_root, *args)
        assert r.returncode == 1 and msg in r.stderr, r.stderr
    assert cli(cli_root, "durum", "1", "silindi").returncode == 2  # argparse seçenek dışı
    # bayat daemon.json (kapalı port) -> SQLite'a düşer
    rt = cli_root / "data" / "runtime"
    rt.mkdir(parents=True)
    from conftest import free_port
    (rt / "daemon.json").write_text(json.dumps({"port": free_port(), "pid": 1, "token": "x"}), encoding="utf-8")
    assert "(metin, sqlite)" in cli(cli_root, "ekle", "bayat").stdout


def test_cli_daemon_acikken_api_ve_yeniden_baslatma(make_daemon):
    d = make_daemon().start()
    r = cli(d.root, "ekle", "API yolu https://ornek.com")
    assert r.returncode == 0 and "(link, daemon)" in r.stdout, r.stderr
    r = cli(d.root, "durum", "1", "isleniyor")
    assert r.returncode == 0 and "(daemon)" in r.stdout
    r = cli(d.root, "durum", "77", "bitti")
    assert r.returncode == 1 and "not yok" in r.stderr  # hata SQLite'a düşürmez
    d.kill()
    d.start()  # yeniden başlatma: not kalıcı
    out = json.loads(cli(d.root, "liste", "--json").stdout)
    assert [(n["text"], n["status"], n["source"]) for n in out] == [("API yolu https://ornek.com", "isleniyor", "cli")]
