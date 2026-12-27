"""P9: SQLite katmanı. Tüm veritabanları tmp_path altında; gerçek veri klasörüne yazılmaz."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config
from masa_daemon.app import create_app
from masa_daemon.db import register
from masa_daemon.db import Database, MigrationError, SafeModeError, migrate
from masa_daemon.db.migrate import _backup

pytestmark = pytest.mark.smoke

REAL_MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
VERSIONS = sorted(int(p.name[:4]) for p in REAL_MIGRATIONS.glob("*.sql"))  # paralel dal boşluğu olabilir
LAST = VERSIONS[-1]  # gerçek son sürüm; test migration'ı bundan sonra eklenir
NEXT = f"{LAST + 1:04d}"
TOKEN = "t0k"
HOST = "127.0.0.1:8770"
DAY = 24 * 3600 * 1000


def make_db(tmp_path, migrations=REAL_MIGRATIONS) -> Database:
    return Database(tmp_path / "masa.db", migrations, tmp_path / "backups")


def tables(path) -> set[str]:
    with sqlite3.connect(path) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_bos_veritabanindan_kurulum(tmp_path):
    db = make_db(tmp_path)
    db.close()
    assert db.safe_mode is None
    assert {"settings", "terminal_runs", "activity_events", "schema_migrations"} <= tables(tmp_path / "masa.db")
    assert {"session_summaries", "routines", "routine_runs", "mcp_external_servers"} <= tables(tmp_path / "masa.db")
    with sqlite3.connect(tmp_path / "masa.db") as c:
        assert c.execute("SELECT version FROM schema_migrations").fetchall() == [(v,) for v in VERSIONS]
        assert c.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert not (tmp_path / "backups").exists()  # boş veritabanında yedek gerekmez


def test_045_den_050_yukseltme(tmp_path):
    """0.4.5 veritabani (0011) 0.5.0'a (0016) veri kaybetmeden yukselir; yeni tablo/indeksler gelir."""
    old = tmp_path / "mig045"
    old.mkdir()
    for f in sorted(REAL_MIGRATIONS.glob("*.sql")):
        if int(f.name[:4]) <= 11:
            shutil.copy2(f, old / f.name)
    db = make_db(tmp_path, old)
    db.set_setting("layout", {"cols": [1, 2]})
    assert db.safe_mode is None
    db.close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 11
    db = make_db(tmp_path)
    assert db.safe_mode is None
    assert db.settings()["layout"] == {"cols": [1, 2]}
    db.close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        assert c.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [(v,) for v in VERSIONS]
        idx = {r[1] for r in c.execute("PRAGMA index_list(sessions)")}
        assert "sessions_provider_ended" in idx
    assert {"diagnostic_events", "local_usage_samples", "archive_sessions"} <= tables(tmp_path / "masa.db")


def test_050_den_060_yukseltme(tmp_path):
    """0.5.0 veritabani (0016) 0.6.0'a (0020) veri kaybetmeden yukselir; yeni tablo/indeksler gelir."""
    old = tmp_path / "mig050"
    old.mkdir()
    for f in sorted(REAL_MIGRATIONS.glob("*.sql")):
        if int(f.name[:4]) <= 16:
            shutil.copy2(f, old / f.name)
    db = make_db(tmp_path, old)
    db.set_setting("layout", {"cols": [1, 2]})
    assert db.safe_mode is None
    db.close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 16
    db = make_db(tmp_path)
    assert db.safe_mode is None
    assert db.settings()["layout"] == {"cols": [1, 2]}
    db.close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        assert c.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [(v,) for v in VERSIONS]
        assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 20
    assert {"session_summaries", "routines", "routine_runs", "mcp_external_servers"} <= tables(tmp_path / "masa.db")


def test_ikinci_acilis_migration_tekrarlamaz(tmp_path):
    make_db(tmp_path).close()
    db = make_db(tmp_path)
    assert db.safe_mode is None


def test_bozuk_migration_guvenli_kip_ve_dosya_korunur(tmp_path):
    mig = tmp_path / "mig"
    shutil.copytree(REAL_MIGRATIONS, mig)
    make_db(tmp_path, mig).close()
    db_file = tmp_path / "masa.db"
    with sqlite3.connect(db_file) as c:
        c.execute("INSERT INTO settings VALUES ('keep', '1')")
    (mig / f"{NEXT}_bozuk.sql").write_text("CREATE TABLE yarim (a INTEGER);\nBU GECERLI SQL DEGIL;\n", encoding="utf-8")

    db = make_db(tmp_path, mig)
    assert db.safe_mode and NEXT in db.safe_mode
    assert "_db_safe_mode" not in db.settings()
    with pytest.raises(SafeModeError):  # kalıcı yazma güvenli kipte reddedilir
        db.set_setting("x", 1)
    db.close()

    assert "yarim" not in tables(db_file)  # başarısız migration geri alındı
    assert "x" not in {r[0] for r in sqlite3.connect(db_file).execute("SELECT key FROM settings")}
    assert sqlite3.connect(db_file).execute("SELECT value_json FROM settings WHERE key='keep'").fetchone() == ("1",)
    assert list((tmp_path / "backups").glob(f"masa.db.v{LAST}.*.bak"))  # migration öncesi yedek alındı


def test_tamamen_bozuk_migration_bos_kipte_cokmez(tmp_path):
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_bozuk.sql").write_text("BOZUK;", encoding="utf-8")
    db = make_db(tmp_path, mig)
    assert db.safe_mode
    assert db.list_activity(None, None, 10) == []
    db.add_activity("prompt")  # tablo yok: atlanır, istisna yok


def test_bozuk_dosya_guvenli_kip(tmp_path):
    (tmp_path / "masa.db").write_bytes(b"bu bir sqlite dosyasi degil" * 50)
    db = make_db(tmp_path)
    assert db.safe_mode
    assert (tmp_path / "masa.db").read_bytes().startswith(b"bu bir sqlite")  # dosyaya dokunulmadı


def test_degismis_migration_reddedilir(tmp_path):
    mig = tmp_path / "mig"
    shutil.copytree(REAL_MIGRATIONS, mig)
    make_db(tmp_path, mig).close()
    (mig / "0001_init.sql").write_text("-- değişti\n" + (mig / "0001_init.sql").read_text("utf-8"), "utf-8")
    assert "değişmiş" in (make_db(tmp_path, mig).safe_mode or "")


def test_daha_yeni_veritabani_reddedilir(tmp_path):
    make_db(tmp_path).close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        c.execute("INSERT INTO schema_migrations VALUES (99, 'gelecek', 'x', 0)")
    assert "yeni" in (make_db(tmp_path).safe_mode or "")


def test_gecersiz_dosya_adi_migration_hatasi(tmp_path):
    (tmp_path / "ek.sql").write_text("SELECT 1;", encoding="utf-8")
    conn = sqlite3.connect(":memory:", isolation_level=None)
    with pytest.raises(MigrationError):
        migrate(conn, tmp_path, None)


def test_ayarlar_yeniden_baslatmada_korunur(tmp_path):
    db = make_db(tmp_path)
    db.set_setting("layout", {"cols": [1, 2], "ok": True})
    db.set_setting("layout", {"cols": [3]})
    db.set_setting("notify", False)
    db.close()
    assert make_db(tmp_path).settings() == {"layout": {"cols": [3]}, "notify": False}


def test_etkinlik_listeleme_sayfalama_ve_olay(tmp_path):
    db = make_db(tmp_path)
    seen = []
    db.on_activity = seen.append
    for i in range(5):
        db.add_activity("tool.start", project_id="A" if i % 2 == 0 else "B", ts=1000 + i,
                        detail={"tool": "Bash", "n": i})
    assert len(seen) == 5 and seen[0].detail == {"tool": "Bash", "n": 0}
    assert [e.ts for e in db.list_activity(None, None, 10)] == [1004, 1003, 1002, 1001, 1000]
    assert [e.ts for e in db.list_activity("A", None, 10)] == [1004, 1002, 1000]
    assert [e.ts for e in db.list_activity(None, 1003, 2)] == [1002, 1001]
    with pytest.raises(ValueError):
        db.add_activity("bilinmeyen.tur")


def test_otuz_gunluk_temizlik(tmp_path):
    db = make_db(tmp_path)
    now = 100 * DAY
    db.add_activity("prompt", ts=now - 31 * DAY)
    db.add_activity("prompt", ts=now - 29 * DAY)
    assert db.prune(now) == 1
    assert [e.ts for e in db.list_activity(None, None, 10)] == [now - 29 * DAY]


_RUN_COLS = ("id", "launch_id", "project_id", "profile", "cwd", "started_at", "ended_at", "exit_code", "last_session_id")


def _get_run(db: Database, launch_id: str) -> dict | None:
    rows = db._exec(f"SELECT {', '.join(_RUN_COLS)} FROM terminal_runs WHERE launch_id = ?", (launch_id,))
    return dict(zip(_RUN_COLS, rows[0])) if rows else None


def test_terminal_runs_ac_kapat(tmp_path):
    db = make_db(tmp_path)
    db.open_run("L1", "claude", "C:/p", project_id="Masa", started_at=10)
    db.open_run("L1", "baska", "C:/q", started_at=99)  # yinelenen launch_id yok sayılır
    run = _get_run(db, "L1")
    assert run["profile"] == "claude" and run["ended_at"] is None and run["project_id"] == "Masa"
    db.set_run_session("L1", "S1")
    db.close_run("L1", 3, ended_at=50)
    db.close_run("L1", 7, ended_at=60)  # kapanmış çalışma değişmez
    run = _get_run(db, "L1")
    assert (run["ended_at"], run["exit_code"], run["last_session_id"]) == (50, 3, "S1")
    assert _get_run(db, "yok") is None


def test_acik_kalan_calisma_yeniden_baslatmada_kapanir(tmp_path):
    db = make_db(tmp_path)
    db.open_run("L1", "claude", "C:/p", started_at=10)
    db.close()
    run = _get_run(make_db(tmp_path), "L1")
    assert run["ended_at"] is not None and run["exit_code"] is None


# --- kontrol soketi üzerinden ---

def connect(client):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    return ws.receive_json()


@pytest.fixture
def root(tmp_path):
    return tmp_path


def test_ws_ayarlar_ve_snapshot_yeniden_baslatmada_korunur(root):
    app = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        assert call(ws, "settings.set", {"key": "layout", "value": {"a": [1]}})["ok"] is True
        assert call(ws, "settings.set", {"key": "_db_safe_mode", "value": "x"})["error"]["code"] == "bad_request"
        assert call(ws, "settings.set", {"key": "big", "value": "x" * 70000})["error"]["code"] == "bad_request"
        ws.__exit__(None, None, None)
    app.state.db.close()

    app2 = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app2, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        assert call(ws, "settings.get", {})["data"]["values"] == {"layout": {"a": [1]}}
        assert call(ws, "snapshot", {})["data"]["settings"] == {"layout": {"a": [1]}}
        ws.__exit__(None, None, None)


def test_ws_activity_list_ve_yayin(root):
    app = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        item = app.state.db.add_activity("turn.end", project_id="Masa", ts=5, detail={"tool": "x"})
        event = ws.receive_json()
        assert event["event"] == "activity.appended" and event["data"]["id"] == item.id
        res = call(ws, "activity.list", {"project_id": "Masa", "limit": 10})
        assert [i["id"] for i in res["data"]["items"]] == [item.id]
        assert call(ws, "activity.list", {"project_id": "Baska", "limit": 10})["data"]["items"] == []
        ws.__exit__(None, None, None)


def test_ws_guvenli_kip_arayuze_uyari_olarak_gorunur(root, monkeypatch):
    mig = root / "mig"
    shutil.copytree(REAL_MIGRATIONS, mig)
    (mig / f"{NEXT}_bozuk.sql").write_text("BOZUK;", encoding="utf-8")
    monkeypatch.setattr(register, "MIGRATIONS_DIR", mig)
    (root / "data").mkdir()
    (root / "data" / "masa.db").write_bytes(b"")  # boş dosya: geçerli, gerçekler uygulanır, sonraki patlar
    app = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        snap = call(ws, "snapshot", {})["data"]
        assert snap["safe_mode"] is True
        assert "_db_safe_mode" not in snap["settings"]
        ws.__exit__(None, None, None)


def _safe_mode_app(root, monkeypatch, kind):
    if kind == "bozuk_dosya":
        (root / "data").mkdir()
        (root / "data" / "masa.db").write_bytes(b"sqlite degil" * 100)
    else:  # tablosuz: 0001 bozuk, bellek içi kipte hiç tablo yok
        mig = root / "mig"
        mig.mkdir()
        (mig / "0001_bozuk.sql").write_text("BOZUK;", encoding="utf-8")
        monkeypatch.setattr(register, "MIGRATIONS_DIR", mig)
    return create_app(config.load_config(root, 8770), TOKEN)


@pytest.mark.parametrize("kind", ["bozuk_dosya", "tablosuz"])
def test_guvenli_kipte_settings_set_hata_okuma_ve_ic_kayit_calisir(root, monkeypatch, kind):
    app = _safe_mode_app(root, monkeypatch, kind)
    db = app.state.db
    assert db.safe_mode
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        reply = call(ws, "settings.set", {"key": "layout", "value": 1})
        assert reply["ok"] is False and "güvenli kipte" in reply["error"]["message"]
        assert "_db_safe_mode" not in call(ws, "settings.get", {})["data"]["values"]
        assert call(ws, "snapshot", {})["data"]["safe_mode"] is True
        assert "layout" not in call(ws, "settings.get", {})["data"]["values"]
        assert call(ws, "activity.list", {"limit": 5})["ok"] is True
        db.add_activity("prompt")  # istisna yok
        db.open_run("L", "claude", "C:/p")
        db.close_run("L", 0)
        db.set_run_session("L", "S")
        ws.__exit__(None, None, None)


def test_ic_kayit_normal_kipte_db_hatasinda_dusmez(tmp_path):
    db = make_db(tmp_path)
    db._conn.execute("DROP TABLE activity_events")
    db._conn.execute("DROP TABLE terminal_runs")
    db.add_activity("prompt")
    db.open_run("L", "claude", "C:/p")
    db.close_run("L", 0)


def test_settings_nan_anahtar_siniri(root):
    app = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        for raw in ("NaN", "Infinity", "-Infinity", '{"a": [1, NaN]}'):
            ws.send_text('{"v": 1, "id": "n", "cmd": "settings.set", "data": {"key": "k", "value": %s}}' % raw)
            assert ws.receive_json()["ok"] is False
        assert call(ws, "settings.set", {"key": "k" * 129, "value": 1})["ok"] is False
        assert call(ws, "settings.set", {"key": "k" * 128, "value": 1})["ok"] is True
        assert call(ws, "settings.get", {})["data"]["values"] == {"k" * 128: 1}
        ws.__exit__(None, None, None)
    with pytest.raises(ValueError):
        app.state.db.set_setting("z", float("nan"))


def test_yedek_dondurme_yalniz_kendi_dosyalarini_siler(tmp_path):
    mig = tmp_path / "mig"
    shutil.copytree(REAL_MIGRATIONS, mig)
    make_db(tmp_path, mig).close()
    backups = tmp_path / "backups"
    backups.mkdir()
    benzer = ["masa.db.v1.notlarim.bak", "masa.db.v1.123.bak.eski", "yedek.bak", "masa.db.vX.1.bak"]
    for name in benzer:
        (backups / name).write_text("benim", encoding="utf-8")
    for i in range(8):
        (backups / f"masa.db.v1.{i}.bak").write_text("eski", encoding="utf-8")
    (mig / f"{NEXT}_ek.sql").write_text("CREATE TABLE ek (a INTEGER);", encoding="utf-8")
    assert make_db(tmp_path, mig).safe_mode is None
    kalan = {p.name for p in backups.iterdir()}
    assert set(benzer) <= kalan
    assert len([n for n in kalan if n not in benzer]) == 5


def test_yarim_kalan_yedek_silinir_saglam_yedegin_yerini_almaz(tmp_path):
    class YarimBaglanti:
        def backup(self, out):
            out.execute("CREATE TABLE yarim (a)")
            raise sqlite3.OperationalError("database or disk is full")

    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "masa.db.v1.5.bak").write_text("saglam", encoding="utf-8")
    for _ in range(6):
        with pytest.raises(sqlite3.OperationalError):
            _backup(YarimBaglanti(), backups, 1)
    assert [p.name for p in backups.iterdir()] == ["masa.db.v1.5.bak"]


def test_shutdown_db_yi_temiz_kapatir_wal_kalmaz(root):
    app = create_app(config.load_config(root, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = connect(client)
        assert call(ws, "settings.set", {"key": "a", "value": 1})["ok"] is True
        wal = root / "data" / "masa.db-wal"
        assert wal.exists() and wal.stat().st_size > 0
        assert call(ws, "daemon.shutdown", {"kill_terminals": False})["ok"] is True
        assert not wal.exists() or wal.stat().st_size == 0
        with pytest.raises(sqlite3.ProgrammingError):
            app.state.db._conn.execute("SELECT 1")  # bağlantı kapandı
        ws.__exit__(None, None, None)
    with sqlite3.connect(root / "data" / "masa.db") as c:
        assert c.execute("SELECT value_json FROM settings WHERE key='a'").fetchone() == ("1",)


def test_kilitlenme_yok_geri_cagrida_db_ve_baska_is_parcacigi(tmp_path):
    import threading
    db = make_db(tmp_path)
    sonuc = []

    def geri_cagri(item):  # yayın sırasında aynı iş parçacığından db'ye yeniden giriş
        sonuc.append(db.list_activity(None, None, 5))
        db.set_setting("son", item.ts)

    db.on_activity = geri_cagri

    def is_():
        for i in range(50):
            db.add_activity("prompt", ts=i)
        db.prune()

    threads = [threading.Thread(target=is_) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not any(t.is_alive() for t in threads)
    assert len(sonuc) == 200


ESKI_0002_SHA = "19249857f377c79ab85a925b42a7dcf6b7e06a347bf7ed45c02f37636f474280"


def test_eski_veritabani_yorumu_degisen_0002_ile_acilir(tmp_path):
    """Eski kullanıcı DB'si 0002'nin ESKİ sağlama toplamını kaydetmiştir; yorum satırı değişse de güvenli kipe düşmemeli."""
    make_db(tmp_path).close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        c.execute("UPDATE schema_migrations SET sha256=? WHERE version=2", (ESKI_0002_SHA,))
        notes_before = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    db = make_db(tmp_path)
    db.close()
    assert db.safe_mode is None
    assert tables(tmp_path / "masa.db") == notes_before


def test_eski_toplam_yalniz_kendi_surumu_icin_kabul_edilir(tmp_path):
    make_db(tmp_path).close()
    with sqlite3.connect(tmp_path / "masa.db") as c:
        c.execute("UPDATE schema_migrations SET sha256=? WHERE version=1", (ESKI_0002_SHA,))
    assert "değişmiş" in (make_db(tmp_path).safe_mode or "")
    with sqlite3.connect(tmp_path / "masa.db") as c:
        c.execute("UPDATE schema_migrations SET sha256=? WHERE version=2", ("0" * 64,))
    assert "değişmiş" in (make_db(tmp_path).safe_mode or "")
