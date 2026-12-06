"""P28 denetim — saldırgan uç noktalar (BOM/CRLF, WAL salt okuma, ölçek, yük sızıntısı)."""

import hashlib
import json
import logging
import sqlite3
import time
from pathlib import Path

from starlette.testclient import TestClient

from masa_daemon.agents import antigravity as agy
from masa_daemon.app import create_app
from masa_daemon import config

from test_p28 import HOST, SID, TOKEN, _db, _load_masa_hook, _post, _reg

GRAF = {"vault-graf": {"SessionStart": [{"type": "command", "command": "python graf.py", "timeout": 10}]}}


def test_hooks_json_bom_crlf_bos_dosya(tmp_path: Path):
    mh = _load_masa_hook()
    hp = tmp_path / "hooks.json"
    raw = json.dumps(GRAF, indent=2).replace("\n", "\r\n")
    hp.write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))
    assert mh.install_agy_hooks(hp) is not None
    data = json.loads(hp.read_text(encoding="utf-8"))
    assert data["vault-graf"] == GRAF["vault-graf"] and "masa" in data
    assert mh.install_agy_hooks(hp) is None
    assert mh.uninstall_agy_hooks(hp) is True
    assert json.loads(hp.read_text(encoding="utf-8")) == GRAF
    empty = tmp_path / "bos" / "hooks.json"
    empty.parent.mkdir()
    empty.write_text("  \n", encoding="utf-8")
    assert mh.install_agy_hooks(empty) is not None and "masa" in json.loads(empty.read_text("utf-8"))


def test_hooks_json_eski_masa_grubu_guncellenir_digerleri_kalir(tmp_path: Path):
    mh = _load_masa_hook()
    hp = tmp_path / "hooks.json"
    hp.write_text(json.dumps({**GRAF, "masa": {"Stop": [{"type": "command", "command": "eski"}]}}), encoding="utf-8")
    mh.install_agy_hooks(hp)
    data = json.loads(hp.read_text(encoding="utf-8"))
    assert set(data["masa"]) == set(mh.AGY_EVENTS) and data["vault-graf"] == GRAF["vault-graf"]
    mh.uninstall_agy_hooks(hp)
    assert "masa" not in json.loads(hp.read_text(encoding="utf-8"))


def test_db_wal_acik_yazici_varken_salt_okuma_dosyayi_degistirmez(tmp_path: Path):
    path = _db(tmp_path / f"{SID}.db", [(14, 3), (15, 3)])
    w = sqlite3.connect(path)
    w.execute("PRAGMA journal_mode=WAL")
    w.execute("INSERT INTO steps (idx, step_type, status) VALUES (2, 132, 9)")
    w.commit()
    w.execute("BEGIN IMMEDIATE")
    w.execute("INSERT INTO steps (idx, step_type, status) VALUES (3, 15, 3)")  # commit edilmemiş yazı

    def digest():
        return [hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(tmp_path.iterdir()) if f.suffix == ".db"]

    before = digest()
    try:
        assert agy.read_db_state(path) in (None, "permission")  # yazıcı kilidi: çökmez, taahhütlü veriyi görür
        assert digest() == before
    finally:
        w.rollback()
        w.close()
    # yazıcı kapandıktan sonra (wal/shm silinmiş) okuma çökmez
    assert agy.read_db_state(path) in (None, "permission")


def test_db_bozuk_ve_salt_okunur_yazma_reddi(tmp_path: Path):
    bad = tmp_path / "x.db"
    bad.write_bytes(b"SQLite format 3\x00" + b"\xff" * 300)
    assert agy.read_db_state(bad) is None
    assert agy.read_db_state(tmp_path / "yok.db") is None
    ok = _db(tmp_path / "ok.db", [(15, 3)])
    con = sqlite3.connect(f"{ok.as_uri()}?mode=ro", uri=True)
    try:
        con.execute("INSERT INTO steps (idx) VALUES (99)")
        raise AssertionError("yazma geçmemeliydi")
    except sqlite3.OperationalError:
        pass
    finally:
        con.close()


def test_yoklama_maliyeti_250_dosya(tmp_path: Path):
    for i in range(250):
        _db(tmp_path / f"c{i}.db", [(14, 3), (15, 3)])
    w = agy.AntigravityWatcher(_reg([0]), tmp_path, proc_fn=lambda: True)
    t = time.perf_counter()
    found, alive = w.scan()
    assert len(found) == 250 and alive and time.perf_counter() - t < 5


def test_yoklama_tarama_sirasinda_silinen_dosya(tmp_path: Path):
    _db(tmp_path / "a.db", [(15, 3)])
    (tmp_path / "b.db").mkdir()  # db adlı klasör: okuma hata verir, tarama sürer
    found, _ = agy.AntigravityWatcher(_reg([0]), tmp_path, proc_fn=lambda: True).scan()
    assert [f[0] for f in found] == ["a"]


def test_hook_ucu_yuk_sinirinda_ve_icerik_loga_sizmaz(tmp_path: Path, caplog):
    client = TestClient(create_app(config.load_config(tmp_path, 8770), TOKEN), base_url=f"http://{HOST}")
    caplog.set_level(logging.DEBUG)
    gizli = "GIZLI-ISTEM-METNI"
    big = {"conversationId": SID, "_masa_event": "PreInvocation", "lastUserInput": gizli, "toolName": gizli * 50}
    assert _post(client, big).status_code == 200
    assert _post(client, b'{"conversationId":"' + b"a" * (64 * 1024) + b'"}').status_code == 413
    assert _post(client, {"conversationId": "../../etc/passwd", "_masa_event": "Stop"}).status_code == 400
    assert _post(client, [1, 2]).status_code == 400
    assert _post(client, {"conversationId": SID, "_masa_event": "Stop", "workspacePaths": "x"}).status_code == 200
    assert gizli not in caplog.text and TOKEN not in caplog.text


def test_to_event_taninmayan_olay_ve_hata_nedeni():
    assert agy.to_event({"conversationId": SID, "_masa_event": "PostInvocation"}, 1) is None
    e = agy.to_event({"conversationId": SID, "_masa_event": "Stop", "terminationReason": "TERMINATION_ERROR"}, 1)
    assert e.kind == "turn.error"
    e = agy.to_event({"conversationId": SID, "_masa_event": "Stop", "stopReason": "x" * 500}, 1)
    assert e.kind == "turn.end" and "reason" not in e.detail
