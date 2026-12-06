"""W1-C: Fikirler paneli: depo, içe aktarma adayları (vault salt okunur), kontrol soketi komutları, MCP aracı `masa_fikir_ekle`."""

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, ideas
from masa_daemon.app import create_app
from masa_daemon.db import Database

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "fikir-test"
HOST = "127.0.0.1:8770"


def make_db(tmp_path) -> Database:
    return Database(tmp_path / "masa.db", ROOT / "migrations", tmp_path / "backups")


def run(db, fn, write=True):
    return db.with_conn(fn, write=write)


def test_ekle_listele_guncelle_sil_ve_dogrulama(tmp_path):
    db = make_db(tmp_path)
    a = run(db, lambda c: ideas.add_idea(c, "  Gece   modu\u0007 okuma uygulaması ", "kısa\r\nnot"))
    assert a["title"] == "Gece modu okuma uygulaması" and a["note"] == "kısa\nnot"
    assert a["status"] == "demleniyor" and a["source"] == "masa"
    b = run(db, lambda c: ideas.add_idea(c, "İkinci", status="plana_alindi"))
    assert [i["title"] for i in run(db, ideas.list_ideas, write=False)] == ["İkinci", "Gece modu okuma uygulaması"]
    assert [i["id"] for i in run(db, lambda c: ideas.list_ideas(c, "plana_alindi"), write=False)] == [b["id"]]
    up = run(db, lambda c: ideas.update_idea(c, a["id"], status="birakildi", note="vazgeçtim"))
    assert up["status"] == "birakildi" and up["note"] == "vazgeçtim" and up["title"] == a["title"]
    run(db, lambda c: ideas.delete_idea(c, a["id"]))
    with pytest.raises(ideas.IdeaError) as e:
        run(db, lambda c: ideas.delete_idea(c, a["id"]))
    assert e.value.code == "not_found"
    for bad in ("", "   ", "x" * 121, 5):
        with pytest.raises(ideas.IdeaError):
            run(db, lambda c, bad=bad: ideas.add_idea(c, bad))
    with pytest.raises(ideas.IdeaError):
        run(db, lambda c: ideas.add_idea(c, "t", "n" * 2001))
    with pytest.raises(ideas.IdeaError):
        run(db, lambda c: ideas.add_idea(c, "t", status="bilinmiyor"))
    with pytest.raises(ideas.IdeaError):
        run(db, lambda c: ideas.add_idea(c, "\ud800"))  # eşsiz vekil SQLite'a yazılamaz: temiz hata
    db.close()


def test_html_metin_olarak_saklanir_ve_origin_tekrar_eklemez(tmp_path):
    db = make_db(tmp_path)
    a = run(db, lambda c: ideas.add_idea(c, "<img src=x onerror=alert(1)>", origin="inbox:abc", source="ice_aktarim"))
    assert a["title"] == "<img src=x onerror=alert(1)>"  # düz metin; arayüz metin düğümü basar
    again = run(db, lambda c: ideas.add_idea(c, "başka başlık", origin="inbox:abc", source="ice_aktarim"))
    assert again["id"] == a["id"] and len(run(db, ideas.list_ideas, write=False)) == 1
    db.close()


INBOX = """---
id: inbox
sensitivity: E3
---
# Inbox

- 2026-11-23 · fırsat · Baykar stajı son gün 15.01.2027
- 2026-11-24 · Fikir · Offline okuma listesi için küçük bir uygulama fikri
- 2026-11-25 · araçlar · FİKİR: yer imi düzenleyici
düz satır fikir geçse de madde işareti yok
"""


def test_inbox_adaylari():
    out = ideas.inbox_candidates(INBOX)
    assert [c["title"] for c in out] == [
        "fırsat · Baykar stajı son gün 15.01.2027",
        "Fikir · Offline okuma listesi için küçük bir uygulama fikri",
        "araçlar · FİKİR: yer imi düzenleyici",
    ]
    assert all(c["origin"].startswith("inbox:") and c["file"] == "inbox.md" for c in out)
    assert ideas.inbox_candidates(INBOX) == out  # kararlı kimlik: tekrar çalıştırınca aynı origin


def test_not_adaylari_tip_ve_etiket_e4_haric():
    note = "---\nsensitivity: E1\ntype: fikir\ntags: [fikir]\n---\n# Başlık\n\nİlk paragraf burada.\n"
    c = ideas.note_candidate("Oyun fikri", note)
    assert c["title"] == "Oyun fikri" and c["note"] == "İlk paragraf burada." and c["origin"] == "not:oyun fikri"
    assert ideas.note_candidate("x", "---\nsensitivity: E1\ntags: [bilgi, fikir]\n---\nmetin")["note"] == "metin"
    assert ideas.note_candidate("x", "---\nsensitivity: E1\ntags:\n  - sistem\n  - fikir\n---\nmetin") is not None
    assert ideas.note_candidate("x", "---\ntype: fikir\nsensitivity: E4\n---\ngizli") is None
    assert ideas.note_candidate("x", "---\nsensitivity: E1\ntags: [fikirler-disi, fikir-x]\n---\nmetin") is None  # tam eşleşme
    assert ideas.note_candidate("x", "frontmatter yok") is None
    assert ideas.note_candidate("x", "---\ntype: fikir\n---\nduyarlılık alanı yok") is None  # ortak kapı: fail-closed


def test_vault_adaylari_salt_okunur_ve_ozel_disarida(tmp_path):
    vault = tmp_path / "vault"
    (vault / "02-notlar").mkdir(parents=True)
    (vault / "ozel").mkdir()
    (vault / "inbox.md").write_text(INBOX, encoding="utf-8")
    (vault / "02-notlar" / "Fikirli not.md").write_text("---\nsensitivity: E1\ntype: fikir\n---\nbir fikir",
                                                         encoding="utf-8")
    (vault / "02-notlar" / "Sıradan.md").write_text("---\nsensitivity: E1\ntype: bilgi\n---\nfikir yok", encoding="utf-8")
    (vault / "ozel" / "Gizli fikir.md").write_text("---\nsensitivity: E1\ntype: fikir\n---\nözel", encoding="utf-8")
    before = {p: p.read_bytes() for p in vault.rglob("*.md")}
    found = ideas.vault_candidates(vault, set())
    assert sorted(c["file"] for c in found) == ["02-notlar/Fikirli not.md", "inbox.md", "inbox.md", "inbox.md"]
    assert not any("Gizli" in c["title"] for c in found)
    known = {found[0]["origin"]}
    assert len(ideas.vault_candidates(vault, known)) == len(found) - 1  # eklenmiş kaynak listede çıkmaz
    assert {p: p.read_bytes() for p in vault.rglob("*.md")} == before  # vault'a dokunulmadı
    assert ideas.vault_candidates(tmp_path / "yok", set()) == []


# --- kontrol soketi ---

def connect(client):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if "event" in msg:
            continue
        assert msg["id"] == rid
        return msg


def test_api_fikir_komutlari_ve_aday_ice_aktarma(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "inbox.md").write_text(INBOX, encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        r = call(ws, "idea.add", {"title": "Yeni fikir", "note": "ayrıntı"}, "a")
        assert r["ok"] and r["data"]["status"] == "demleniyor" and "origin" not in r["data"]
        iid = r["data"]["id"]
        assert call(ws, "idea.update", {"id": iid, "status": "plana_alindi"}, "b")["data"]["status"] == "plana_alindi"
        assert call(ws, "idea.update", {"id": 999, "status": "birakildi"}, "c")["error"]["code"] == "not_found"
        assert call(ws, "idea.add", {"title": "   "}, "d")["ok"] is False
        assert [i["title"] for i in call(ws, "idea.list", {"status": "plana_alindi"}, "f")["data"]["ideas"]] == ["Yeni fikir"]
        cands = call(ws, "idea.candidates", {}, "g")
        assert cands["ok"] is True
        got = cands["data"]["candidates"]
        if got:  # test vault'u yapılandırmada vault_root olarak kullanılıyorsa aday gelir
            assert all(c["file"] for c in got)
        pick = [{"origin": "inbox:x1", "title": "Seçilen aday", "note": "n"}]
        imp = call(ws, "idea.import", {"items": pick}, "h")
        assert imp["ok"] and "Seçilen aday" in [i["title"] for i in imp["data"]["ideas"]]
        again = call(ws, "idea.import", {"items": pick}, "i")
        assert [i["title"] for i in again["data"]["ideas"]].count("Seçilen aday") == 1
        assert call(ws, "idea.delete", {"id": iid}, "k")["ok"] is True
        ws.__exit__(None, None, None)


def test_api_oku_tokeni_fikir_yazamaz(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.hub.read_token = "oku-token"
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
        ws.__enter__()
        ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "oku-token", "protocol_version": 1}}))
        assert ws.receive_json()["ok"] is True
        assert call(ws, "idea.add", {"title": "yazamaz"}, "a")["ok"] is False
        assert call(ws, "idea.list", {}, "b")["ok"] is False  # fikirler MCP okuma kapsamında değil
        ws.__exit__(None, None, None)


# --- MCP aracı ---

def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_w1c", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_mcp_fikir_ekle_yalniz_fikir_oneki_ile(tmp_path, monkeypatch):
    monkeypatch.setenv("MASA_DATA_DIR", str(tmp_path))
    mcp = _mcp()
    desc = mcp.TOOLS["masa_fikir_ekle"][1]
    assert "fikir:" in desc and "YALNIZ" in desc
    for bad in ({}, {"mesaj": "bir fikrim var"}, {"mesaj": "bu bir fikir: değil"}, {"mesaj": 5}):
        with pytest.raises(mcp.ToolError):
            mcp.tool_fikir_ekle(bad)
    assert not (tmp_path / "masa.db").exists()  # reddedilen çağrı hiçbir şey yazmadı
    out = mcp.tool_fikir_ekle({"mesaj": "Fikir: gece modlu okuma uygulaması\nayrıntı satırı"})
    assert "Fikir eklendi" in out
    out2 = mcp.tool_fikir_ekle({"mesaj": "fikir:x", "baslik": "Özel başlık", "not": "n"})
    assert "Özel başlık" in out2
    conn = sqlite3.connect(tmp_path / "masa.db")
    rows = conn.execute("SELECT title, note, status, source FROM ideas ORDER BY id").fetchall()
    conn.close()
    assert rows == [("gece modlu okuma uygulaması", "ayrıntı satırı", "demleniyor", "ajan"),
                    ("Özel başlık", "n", "demleniyor", "ajan")]
    # araç tools/list'te görünür
    assert "masa_fikir_ekle" in mcp._visible_tools()


@pytest.mark.parametrize("fm", ["gizlilik: E4", '"sensitivity": E4', "tags: [e4, fikir]", "sensitivity: e4"])
def test_denetim_e4_not_hicbir_yazimda_aday_olmaz(fm):
    assert ideas.note_candidate("Gizli", f"---\ntype: fikir\n{fm}\n---\nGIZLI satir\n") is None


def test_denetim_e4_inbox_hic_aday_vermez(tmp_path):
    (tmp_path / "inbox.md").write_text("---\ngizlilik: E4\n---\n- 2026-11-23 · fikir · gizli şey\n", encoding="utf-8")
    assert ideas.vault_candidates(tmp_path, set()) == []
    (tmp_path / "inbox.md").write_text("---\nsensitivity: E3\n---\n- 2026-11-23 · fikir · açık şey\n", encoding="utf-8")
    assert [c["file"] for c in ideas.vault_candidates(tmp_path, set())] == ["inbox.md"]
