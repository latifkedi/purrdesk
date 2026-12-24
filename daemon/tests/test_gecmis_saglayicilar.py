"""Fırsat #5: geçmiş dizini sağlayıcı adaptörleri (Claude + Codex + OpenCode)."""

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.config import AccountConfig
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root, _hidden_marker, is_private_file_path
from masa_daemon.history.service import HistoryStore, codex_roots, history_roots, opencode_roots, setup_history
from masa_daemon.ws_control import ControlError

VAULT = "ornek-vault"
CXID = "0199a111-2222-7333-8444-555555555555"
CXID2 = "0199a222-2222-7333-8444-555555555555"


def _l(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


@pytest.fixture
def db(tmp_path: Path):
    d = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    yield d
    d.close()


def _index(db: Database, roots: list[Root], *, vault: str = VAULT, project_of=lambda c: "alfa" if "alfa" in c else None):
    idx = Indexer(db.path, project_of, vault_name=vault)
    try:
        return idx.run(roots)
    finally:
        idx.close()


def _store(db: Database) -> HistoryStore:
    return HistoryStore(db.path)


def _codex_body(cwd: str = "C:\\code\\alfa", prompt: str = "Kod incelemesi yap",
                answer: str = "İnceleme bitti.", files: list[str] | None = None) -> str:
    lines = [
        {"timestamp": "2026-12-11T09:00:00Z", "type": "session_meta",
         "payload": {"id": CXID, "timestamp": "2026-12-11T09:00:00Z", "cwd": cwd, "cli_version": "0.50"}},
        {"timestamp": "2026-12-11T09:00:01Z", "type": "response_item",
         "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}},
        # Yeni biçimde event_msg aynı istemi yansıtır: ikinci tur sayılmamalı.
        {"timestamp": "2026-12-11T09:00:01Z", "type": "event_msg",
         "payload": {"type": "user_message", "message": prompt}},
        {"timestamp": "2026-12-11T09:00:02Z", "type": "response_item",
         "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "Planlıyorum."}]}},
        {"timestamp": "2026-12-11T09:00:03Z", "type": "response_item",
         "payload": {"type": "function_call", "name": "shell",
                     "arguments": json.dumps({"file_path": "a.py"}), "call_id": "c1"}},
        {"timestamp": "2026-12-11T09:00:04Z", "type": "response_item",
         "payload": {"type": "function_call_output", "call_id": "c1", "output": "ok"}},
        {"timestamp": "2026-12-11T09:00:05Z", "type": "response_item",
         "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": answer}]}},
        {"timestamp": "2026-12-11T09:00:05Z", "type": "event_msg",
         "payload": {"type": "agent_message", "message": answer}},
        {"timestamp": "2026-12-11T09:00:06Z", "type": "event_msg",
         "payload": {"type": "token_count", "info": {"total_token_usage": {
             "input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 120}}}},
    ]
    extra = [
        {"timestamp": "2026-12-11T09:00:03Z", "type": "response_item",
         "payload": {"type": "function_call", "name": "edit",
                     "arguments": json.dumps({"file_path": fp}), "call_id": f"ce{i}"}}
        for i, fp in enumerate(files or [])
    ]
    if extra:
        lines[6:6] = extra
    return "".join(_l(x) for x in lines)


def _codex_file(root: Path, sid: str = CXID, body: str | None = None) -> Path:
    f = root / "sessions" / "2026" / "12" / "15" / f"rollout-2026-12-15T09-00-00-{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_codex_body() if body is None else body, encoding="utf-8", newline="\n")
    return f


def _opencode_db(path: Path, cwd: str = "C:\\code\\alfa") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE session_v2 (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, directory TEXT NOT NULL,
      title TEXT, version TEXT, parent_id TEXT, cost REAL DEFAULT 0, tokens_input INTEGER DEFAULT 0,
      tokens_output INTEGER DEFAULT 0, tokens_cache_read INTEGER DEFAULT 0, tokens_cache_write INTEGER DEFAULT 0,
      metadata TEXT, hidden INTEGER DEFAULT 0, model TEXT, agent TEXT, time_created INTEGER, time_updated INTEGER);
    CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL,
      seq INTEGER NOT NULL, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL);
    CREATE TABLE session_part (message_id TEXT NOT NULL, session_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
      type TEXT, call_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL,
      PRIMARY KEY (message_id, ordinal));
    CREATE INDEX session_message_session_seq_idx ON session_message(session_id, seq);
    """)
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_1", "prj_1", cwd, "OpenCode sohbeti", "2.5.1", None, 0.25, 1200, 300, 100, 0,
                 None, 0, "model-x", "build", 1765600000000, 1765600100000))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m1", "ses_1", "user", 1, 1765600000000, 1765600000000,
                 json.dumps({"time": {"created": 1765600000000}, "text": "Merhaba dünya", "files": [], "agents": []})))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m2", "ses_1", "assistant", 2, 1765600001000, 1765600001000,
                 json.dumps({"time": {"created": 1765600001000},
                             "tokens": {"input": 1000, "output": 200, "reasoning": 50,
                                        "cache": {"read": 100, "write": 0}}, "content": [], "cost": 0.25})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 0, "reasoning", None, 1765600001000, 1765600001000,
                 json.dumps({"type": "reasoning", "text": "Düşünüyorum", "time": {"created": 1765600001000}})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 1, "text", None, 1765600002000, 1765600002000,
                 json.dumps({"type": "text", "text": "Cevap hazır.", "time": {"created": 1765600002000}})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 2, "tool", "call_1", 1765600003000, 1765600004000,
                 json.dumps({"type": "tool", "name": "bash",
                             "state": {"status": "completed", "input": {"path": "b.py"},
                                       "content": [{"type": "text", "text": "merhaba"}]},
                             "time": {"created": 1765600003000, "completed": 1765600004000}})))
    # özel klasördeki oturum, alt ajan oturumu ve açık gizli işaretli oturum dizine girmez
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_ozel", "prj_2", "C:\\Users\\kullanici\\ornek-vault\\ozel", "Gizli", "2.5.1", None, 0, 0, 0, 0, 0,
                 None, 0, None, None, 1, 2))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mz", "ses_ozel", "user", 1, 1, 1, json.dumps({"text": "gizlisir1"})))
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_cocuk", "prj_1", "C:\\code\\alfa", "Alt ajan", "2.5.1", "ses_1", 0, 0, 0, 0, 0,
                 None, 0, None, None, 3, 4))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mc", "ses_cocuk", "user", 1, 3, 3, json.dumps({"text": "altajansir"})))
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_meta", "prj_1", "C:\\code\\alfa", "Meta gizli", "2.5.1", None, 0, 0, 0, 0, 0,
                 json.dumps({"hidden": True}), 0, None, None, 5, 6))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mm", "ses_meta", "user", 1, 5, 5, json.dumps({"text": "metagizlisir"})))
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_satir", "prj_1", "C:\\code\\alfa", "Satır gizli", "2.5.1", None, 0, 0, 0, 0, 0,
                 None, 0, None, None, 7, 8))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("ms", "ses_satir", "user", 1, 7, 7, json.dumps({"text": "satirgizlisir"})))
    con.commit()
    con.close()
    return path


def _opencode_legacy_db(path: Path, cwd: str = "C:\\code\\alfa", file_path: str = "b.py") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT NOT NULL, title TEXT, parent_id TEXT,
      time_created INTEGER, time_updated INTEGER, metadata TEXT);
    CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER, data TEXT NOT NULL);
    CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL,
      time_created INTEGER, data TEXT NOT NULL);
    """)
    con.execute("INSERT INTO session VALUES (?,?,?,?,?,?,?)",
                ("ses_eski", cwd, "Eski sohbet", None, 1765600000000, 1765600100000, None))
    con.execute("INSERT INTO message VALUES (?,?,?,?)",
                ("m1", "ses_eski", 1765600000000, json.dumps({"role": "user", "text": "Eski istem"})))
    con.execute("INSERT INTO message VALUES (?,?,?,?)",
                ("m2", "ses_eski", 1765600001000, json.dumps({"role": "assistant", "text": "Eski yanıt."})))
    con.execute("INSERT INTO part VALUES (?,?,?,?,?)",
                ("p1", "m2", "ses_eski", 1765600001000,
                 json.dumps({"type": "tool", "tool": "edit",
                             "state": {"input": {"file_path": file_path}}})))
    con.commit()
    con.close()
    return path


def test_codex_artimli_turlar_ve_saglayici_filtresi(db, tmp_path):
    home = tmp_path / "home"
    root = home / ".codex"
    f = _codex_file(root)
    st = _index(db, [Root(root, None, "codex")])
    assert st.files == 1
    store = _store(db)
    try:
        d = store.session(CXID)
        assert d is not None
        s = d.session
        assert s.provider == "codex" and s.project == "alfa" and s.account is None
        assert s.title == "Kod incelemesi yap" and s.turns == 1 and s.last_ctx_tokens == 500
        t = d.turns[0]
        assert t.prompt == "Kod incelemesi yap"
        assert t.tools == ["shell"] and t.files == ["a.py"] and t.reply_head == "İnceleme bitti."
        hits = store.search(p.HistorySearchParams(query="inceleme"))
        assert [h.session_id for h in hits.hits] == [CXID] and hits.hits[0].provider == "codex"
        assert [s.id for s in store.sessions(p.HistorySessionsParams(provider="codex")).sessions] == [CXID]
        assert store.sessions(p.HistorySessionsParams(provider="claude")).sessions == []
        assert store.search(p.HistorySearchParams(query="inceleme", provider="claude")).hits == []
    finally:
        store.close()

    # artımlı: yeni tur + yarım satır
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(_l({"timestamp": "2026-12-11T09:05:00Z", "type": "response_item",
                     "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ikinci istem"}]}}))
        fh.write(_l({"timestamp": "2026-12-11T09:05:01Z", "type": "response_item",
                     "payload": {"type": "message", "role": "assistant",
                                 "content": [{"type": "output_text", "text": "İkinci yanıt."}]}}))
        fh.write('{"type": "response_item", "payload": {"type": "message", "role": "user", "content":'
                 ' [{"type": "input_text", "text": "yar')
    _index(db, [Root(root, None, "codex")])
    store = _store(db)
    try:
        d = store.session(CXID)
        assert [x.prompt for x in d.turns] == ["Kod incelemesi yap", "ikinci istem"]
    finally:
        store.close()
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('ım"}], "role": "user"}}\n')
    _index(db, [Root(root, None, "codex")])
    store = _store(db)
    try:
        assert [x.prompt for x in store.session(CXID).turns][-1] == "yarım"
        # tekrar tarama çift tur yazmaz
        _index(db, [Root(root, None, "codex")])
        assert store.session(CXID).session.turns == 3
    finally:
        store.close()


def test_codex_eski_event_bicimi_ve_ozel_gizli_disla(db, tmp_path):
    home = tmp_path / "home"
    root = home / ".codex"
    body = (_l({"timestamp": "2026-12-11T09:00:00Z", "type": "session_meta",
                "payload": {"id": CXID2, "cwd": "C:\\code\\alfa"}})
            + _l({"timestamp": "2026-12-11T09:00:01Z", "type": "event_msg",
                  "payload": {"type": "user_message", "message": "eski bicim istem"}})
            + _l({"timestamp": "2026-12-11T09:00:02Z", "type": "event_msg",
                  "payload": {"type": "agent_message", "message": "Eski yanıt."}}))
    _codex_file(root, CXID2, body)
    # özel klasör: cwd ozel ve dosya da ozel klasörde
    f_ozel = _codex_file(root, "0199a333-2222-7333-8444-555555555555",
                         _codex_body(cwd="C:\\Users\\kullanici\\ornek-vault\\ozel\\saglik", prompt="ozelsir1"))
    # açık gizli işareti
    hidden_body = _codex_body()
    hidden_body = hidden_body.replace('"cwd": "C:\\\\code\\\\alfa"', '"cwd": "C:\\\\code\\\\alfa", "hidden": true', 1)
    _codex_file(root, "0199a444-2222-7333-8444-555555555555", hidden_body)
    # Masa tarafında gizli işaretlenmiş oturum
    _codex_file(root, CXID, _codex_body(prompt="gizlisatir"))
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden)"
                                     " VALUES (?, 'codex', '', '', 'x', 1, 1)", (CXID,)), write=True)
    _index(db, [Root(root, None, "codex")], vault=VAULT)
    store = _store(db)
    try:
        assert store.search(p.HistorySearchParams(query="ozelsir")).hits == []
        assert store.search(p.HistorySearchParams(query="gizli")).hits == []
        assert store.session(CXID) is None
        d = store.session(CXID2)
        assert d is not None and d.turns[0].prompt == "eski bicim istem" and d.turns[0].reply_head == "Eski yanıt."
    finally:
        store.close()
    assert f_ozel.is_file()
    # vault adı boşken de fail-closed: ozel/ ve .depolar her yerde özel
    db2 = Database(tmp_path / "masa2.db", MIGRATIONS_DIR)
    try:
        _index(db2, [Root(root, None, "codex")], vault="")
        st2 = _store(db2)
        assert st2.search(p.HistorySearchParams(query="ozelsir")).hits == []
        st2.close()
    finally:
        db2.close()


def test_opencode_salt_okuma_artimli_ve_ozel_disla(db, tmp_path):
    home = tmp_path / "home"
    oc_dir = home / ".local" / "share" / "opencode"
    db_path = _opencode_db(oc_dir / "opencode.db")
    before = (db_path.stat().st_size, db_path.stat().st_mtime_ns)
    # Masa tarafında gizli bayraklı satır
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden)"
                                     " VALUES ('ses_satir', 'opencode', '', '', 'x', 1, 1)"), write=True)
    st = _index(db, [Root(oc_dir, None, "opencode")])
    assert st.files >= 1
    after = (db_path.stat().st_size, db_path.stat().st_mtime_ns)
    assert before == after and not (oc_dir / "opencode.db-wal").exists()  # salt-okunur: kaynak DB'ye yazılmadı
    store = _store(db)
    try:
        ids = [s.id for s in store.sessions(p.HistorySessionsParams()).sessions]
        assert ids == ["ses_1"]
        d = store.session("ses_1")
        assert d is not None
        s = d.session
        assert s.provider == "opencode" and s.project == "alfa" and s.title == "OpenCode sohbeti"
        assert s.turns == 1 and s.last_ctx_tokens == 1100
        t = d.turns[0]
        assert t.prompt == "Merhaba dünya" and t.reply_head == "Cevap hazır."
        assert t.tools == ["bash"] and t.files == ["b.py"]
        assert [h.session_id for h in store.search(p.HistorySearchParams(query="dünya", provider="opencode")).hits] == ["ses_1"]
        assert store.search(p.HistorySearchParams(query="dünya", provider="codex")).hits == []
        for q in ("gizlisir1", "altajansir", "metagizlisir", "satirgizlisir"):
            assert store.search(p.HistorySearchParams(query=q)).hits == [], q
    finally:
        store.close()

    # artımlı: yeni mesajlar + son yanıt metni güncellemesi
    con = sqlite3.connect(db_path)
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m3", "ses_1", "user", 3, 1765600200000, 1765600200000,
                 json.dumps({"time": {"created": 1765600200000}, "text": "İkinci istem"})))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m4", "ses_1", "assistant", 4, 1765600201000, 1765600201000,
                 json.dumps({"time": {"created": 1765600201000},
                             "tokens": {"input": 500, "cache": {"read": 50, "write": 0}}, "content": []})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m4", "ses_1", 0, "text", None, 1765600201000, 1765600201000,
                 json.dumps({"type": "text", "text": "İkinci yanıt.", "time": {"created": 1765600201000}})))
    con.execute("UPDATE session_v2 SET time_updated=? WHERE id='ses_1'", (1765600201000,))
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        d = store.session("ses_1")
        assert [x.prompt for x in d.turns] == ["Merhaba dünya", "İkinci istem"]
        assert d.turns[-1].reply_head == "İkinci yanıt." and d.session.last_ctx_tokens == 550
        # aynı son mesajın parçası sonradan tamamlanırsa tur güncellenir, çoğalmaz
        con = sqlite3.connect(db_path)
        con.execute("UPDATE session_part SET data=? WHERE message_id='m4' AND ordinal=0",
                    (json.dumps({"type": "text", "text": "Güncel yanıt.", "time": {"created": 1765600201000}}),))
        con.execute("UPDATE session_v2 SET time_updated=? WHERE id='ses_1'", (1765600202000,))
        con.commit()
        con.close()
        _index(db, [Root(oc_dir, None, "opencode")])
        d = store.session("ses_1")
        assert d.session.turns == 2 and d.turns[-1].reply_head == "Güncel yanıt."
    finally:
        store.close()


def test_opencode_kimlik_buyuk_kucuk_harf(db, tmp_path):
    """OpenCode kimlikleri büyük/küçük harf duyarlıdır; dizin kimliği normalize etse de kaynak sorgusu özgün kimlikle yapılır."""
    oc_dir = tmp_path / "opencode"
    dbp = _opencode_db(oc_dir / "opencode.db")
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session_v2 SET id='ses_MixCase' WHERE id='ses_1'")
    con.execute("UPDATE session_message SET session_id='ses_MixCase' WHERE session_id='ses_1'")
    con.execute("UPDATE session_part SET session_id='ses_MixCase' WHERE session_id='ses_1'")
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        d = store.session("ses_mixcase")
        assert d is not None and d.session.provider == "opencode"
        assert [t.prompt for t in d.turns] == ["Merhaba dünya"]
        assert d.turns[0].tools == ["bash"] and d.turns[0].reply_head == "Cevap hazır."
    finally:
        store.close()


def test_kokler_service_worker_uctan_uca(db, tmp_path):
    home = tmp_path / "home"
    proj = tmp_path / "code" / "alfa"
    proj.mkdir(parents=True)
    (home / ".claude" / "projects" / "C--code-alfa").mkdir(parents=True)
    claude_sid = "11111111-2222-3333-4444-555555555555"
    (home / ".claude" / "projects" / "C--code-alfa" / f"{claude_sid}.jsonl").write_text(
        _l({"type": "user", "cwd": str(proj), "timestamp": "2026-12-11T09:00:00Z",
            "message": {"role": "user", "content": "claude istem"}}), encoding="utf-8", newline="\n")
    _codex_file(home / ".codex-codex2", body=_codex_body(cwd=str(proj)))
    _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db", cwd=str(proj))
    cfg = SimpleNamespace(accounts=(
        AccountConfig("claude-ana", "Claude Ana", "claude", {}),
        AccountConfig("codex-2", "Codex 2", "codex", {"CODEX_HOME": str(home / ".codex-codex2")}),
        AccountConfig("oc-2", "OC 2", "opencode", {"XDG_DATA_HOME": str(home / ".oc-hesap" / "data")}),
    ), vault_root=tmp_path / "ornek-vault")
    assert any(r.provider == "codex" and r.account == "codex-2" for r in codex_roots(cfg, home))
    assert any(r.provider == "opencode" and r.account == "oc-2" for r in opencode_roots(cfg, home))
    roots = history_roots(cfg, home)
    assert {"claude", "codex", "opencode"} <= {r.provider for r in roots}

    handlers: dict = {}
    opened: list = []

    class _Terms:
        terminals: dict = {}

        def list_worktrees(self, _root):
            return []

        async def _cwd(self, _project, _wt):
            return proj

        async def open_restored(self, item, sid):
            opened.append((item, sid))
            return "TERM"

    app = SimpleNamespace(
        state=SimpleNamespace(config=cfg, db=db, terminals=_Terms(),
                              vault=SimpleNamespace(folders=lambda: {"alfa": proj}, hidden_folders=lambda: ()),
                              hub=SimpleNamespace(register=lambda n, f: handlers.__setitem__(n, f))),
        router=SimpleNamespace(add_event_handler=lambda *_a: None))
    svc = setup_history(app, home=home)
    try:
        svc.scan_process()  # gerçek alt süreç: sağlayıcı üçlüsü worker'a iletilir
        lst = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams(project="alfa")))
        got = {(s.provider, s.id) for s in lst.sessions}
        assert ("claude", claude_sid) in got and ("codex", CXID) in got and ("opencode", "ses_1") in got
        codex_only = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams(project="alfa", provider="codex")))
        assert [s.id for s in codex_only.sessions] == [CXID]
        # Codex: hesabın sessions klasöründeki oturum kimliğiyle sürer; OpenCode buradan sürdürülemez.
        assert asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=CXID))) == "TERM"
        item, sid = opened[0]
        assert (item.profile, item.account_id, item.project_id, item.resume, sid) == ("codex", "codex-2", "alfa", True, CXID)
        with pytest.raises(ControlError) as exc:
            asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id="ses_1")))
        assert exc.value.code == "bad_request"
    finally:
        asyncio.run(svc.stop())


# --- T1 KIRMIZI duzeltmeleri: gizli pencere, goreli ozel yollar, parent_id, _hidden_marker ---

def test_gizli_pencere_codex_oturumunu_dizinlemez_ve_onceki_turlari_siler(db, tmp_path):
    import time as _t
    root = tmp_path / "codex"
    _codex_file(root)
    q = [("C--code-alfa", _t.time() - 60, None)]
    idx = Indexer(db.path, project_of=lambda c: "alfa", vault_name=VAULT, quarantine=lambda: q)
    try:
        idx.run([Root(root, None, "codex")])
    finally:
        idx.close()
    store = _store(db)
    try:
        assert store.session(CXID) is None
        assert store.search(p.HistorySearchParams(query="inceleme")).hits == []
    finally:
        store.close()
    # penceresiz once dizinle, sonra pencere acilinca yeni turda eski turlar silinir
    root2 = tmp_path / "codex2"
    f = _codex_file(root2)
    idx = Indexer(db.path, project_of=lambda c: "alfa", vault_name=VAULT, quarantine=lambda: [])
    try:
        idx.run([Root(root2, None, "codex")])
    finally:
        idx.close()
    assert _store(db).session(CXID) is not None
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(_l({"timestamp": "2026-12-11T09:05:00Z", "type": "response_item",
                     "payload": {"type": "message", "role": "user",
                                 "content": [{"type": "input_text", "text": "gizli pencere turu"}]}}))
    idx = Indexer(db.path, project_of=lambda c: "alfa", vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", _t.time() - 60, None)])
    try:
        idx.run([Root(root2, None, "codex")])
    finally:
        idx.close()
    store = _store(db)
    try:
        assert store.session(CXID) is None
        assert store.search(p.HistorySearchParams(query="gizli pencere")).hits == []
    finally:
        store.close()


def test_gizli_pencere_opencode_oturumunu_dizinlemez_ve_onceki_turlari_siler(db, tmp_path):
    import time as _t
    oc_dir = tmp_path / "oc"
    dbp = _opencode_db(oc_dir / "opencode.db")
    now_ms = int(_t.time() * 1000)
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session_v2 SET time_created=?, time_updated=? WHERE id='ses_1'", (now_ms, now_ms + 1000))
    con.commit()
    con.close()
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", _t.time() - 60, None)])
    try:
        idx.run([Root(oc_dir, None, "opencode")])
    finally:
        idx.close()
    store = _store(db)
    try:
        assert store.session("ses_1") is None
        assert store.search(p.HistorySearchParams(query="dünya")).hits == []
    finally:
        store.close()
    # penceresiz once dizinle, sonra pencere acilinca onceki turlar silinir
    dbp2 = _opencode_db(tmp_path / "oc2" / "opencode.db")
    con = sqlite3.connect(dbp2)
    con.execute("UPDATE session_v2 SET time_created=?, time_updated=? WHERE id='ses_1'", (now_ms, now_ms + 1000))
    con.commit()
    con.close()
    oc_dir2 = tmp_path / "oc2"
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [])
    try:
        idx.run([Root(oc_dir2, None, "opencode")])
    finally:
        idx.close()
    assert _store(db).session("ses_1") is not None
    con = sqlite3.connect(dbp2)
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m9", "ses_1", "user", 9, now_ms + 5000, now_ms + 5000,
                 json.dumps({"time": {"created": now_ms + 5000}, "text": "gizli pencere turu"})))
    con.execute("UPDATE session_v2 SET time_updated=? WHERE id='ses_1'", (now_ms + 5000,))
    con.commit()
    con.close()
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", now_ms / 1000.0 - 60, None)])
    try:
        idx.run([Root(oc_dir2, None, "opencode")])
    finally:
        idx.close()
    store = _store(db)
    try:
        assert store.session("ses_1") is None
        assert store.search(p.HistorySearchParams(query="gizli pencere")).hits == []
    finally:
        store.close()


@pytest.mark.parametrize("rel", [
    "ozel\\saglik\\gizlirapor.md",
    ".depolar\\yedek\\gizlirapor.md",
    "\uff4f\uff5ael/saglik/gizlirapor.md",        # NFKC: tam genislik o/z
    "oz\u200bel/saglik/gizlirapor.md",             # Cf: sifir genislik
    "\u00f6zel/saglik/gizlirapor.md",              # o-umlaut -> o katlamasi
])
def test_codex_goreli_ozel_dosya_yollari_sizmaz(db, tmp_path, rel):
    root = tmp_path / "codex"
    _codex_file(root, body=_codex_body(files=[rel]))
    _index(db, [Root(root, None, "codex")])
    store = _store(db)
    try:
        d = store.session(CXID)
        assert d is not None and d.turns[0].files == ["a.py"]
        assert store.search(p.HistorySearchParams(query="gizlirapor")).hits == []
    finally:
        store.close()
    row = db.with_conn(lambda c: c.execute("SELECT files_json FROM turns WHERE session_id=?", (CXID,)).fetchone())
    assert row is not None and "gizlirapor" not in row[0]


@pytest.mark.parametrize("rel", ["ozel\\saglik\\gizlirapor.md", "\u00f6zel/saglik/gizlirapor.md"])
def test_opencode_v2_goreli_ozel_dosya_yolu_sizmaz(db, tmp_path, rel):
    oc_dir = tmp_path / "oc"
    dbp = _opencode_db(oc_dir / "opencode.db")
    con = sqlite3.connect(dbp)
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 3, "tool", "call_3", 1765600005000, 1765600005000,
                 json.dumps({"type": "tool", "name": "edit",
                             "state": {"input": {"file_path": rel}},
                             "time": {"created": 1765600005000}})))
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        d = store.session("ses_1")
        assert d is not None and d.turns[0].files == ["b.py"]
        assert store.search(p.HistorySearchParams(query="gizlirapor")).hits == []
    finally:
        store.close()
    row = db.with_conn(lambda c: c.execute("SELECT files_json FROM turns WHERE session_id='ses_1'").fetchone())
    assert row is not None and "gizlirapor" not in row[0]


@pytest.mark.parametrize("rel", ["ozel\\saglik\\gizlirapor.md", ".depolar/gizlirapor.md"])
def test_opencode_legacy_goreli_ozel_dosya_yolu_sizmaz(db, tmp_path, rel):
    oc_dir = tmp_path / "oc-legacy"
    _opencode_legacy_db(oc_dir / "opencode.db", file_path=rel)
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        d = store.session("ses_eski")
        assert d is not None and d.turns[0].files == []
        assert store.search(p.HistorySearchParams(query="gizlirapor")).hits == []
    finally:
        store.close()
    row = db.with_conn(lambda c: c.execute("SELECT files_json FROM turns WHERE session_id='ses_eski'").fetchone())
    assert row is not None and "gizlirapor" not in row[0]


def test_opencode_parent_id_sonradan_ataninca_onceki_turlar_silinir(db, tmp_path):
    oc_dir = tmp_path / "oc-v2"
    dbp = _opencode_db(oc_dir / "opencode.db")
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    assert store.session("ses_1") is not None
    store.close()
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session_v2 SET parent_id='ses_0' WHERE id='ses_1'")
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        assert store.session("ses_1") is None
        assert store.search(p.HistorySearchParams(query="dünya")).hits == []
    finally:
        store.close()


def test_opencode_legacy_parent_id_sonradan_ataninca_onceki_turlar_silinir(db, tmp_path):
    oc_dir = tmp_path / "oc-legacy"
    dbp = _opencode_legacy_db(oc_dir / "opencode.db")
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    assert store.session("ses_eski") is not None
    store.close()
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session SET parent_id='ses_0' WHERE id='ses_eski'")
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        assert store.session("ses_eski") is None
        assert store.search(p.HistorySearchParams(query="Eski istem")).hits == []
    finally:
        store.close()


def test_hidden_marker_fail_closed():
    assert _hidden_marker({"metadata": '{"hidden": true'}) is True
    assert _hidden_marker({"hidden": 2}) is True
    assert _hidden_marker({"hidden": "bilinmiyor"}) is True
    assert _hidden_marker({"metadata": '{"hidden": true}'}) is True
    assert _hidden_marker({"hidden": True}) is True
    assert _hidden_marker({"hidden": 0}) is False
    assert _hidden_marker({"hidden": False}) is False
    assert _hidden_marker({"hidden": "0"}) is False
    assert _hidden_marker({"metadata": "{}"}) is False
    assert _hidden_marker({"metadata": None}) is False


def test_opencode_bozuk_metadata_ve_hidden_2_dizinlenmez(db, tmp_path):
    oc_dir = tmp_path / "oc"
    dbp = _opencode_db(oc_dir / "opencode.db")
    con = sqlite3.connect(dbp)
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_bozuk", "prj_1", "C:\\code\\alfa", "Bozuk", "2.5.1", None, 0, 0, 0, 0, 0,
                 '{"hidden": true', 0, None, None, 9, 10))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mb", "ses_bozuk", "user", 1, 9, 9, json.dumps({"text": "bozukmetasir"})))
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_iki", "prj_1", "C:\\code\\alfa", "Iki", "2.5.1", None, 0, 0, 0, 0, 0,
                 None, 2, None, None, 11, 12))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mi", "ses_iki", "user", 1, 11, 11, json.dumps({"text": "ikimetasir"})))
    con.commit()
    con.close()
    _index(db, [Root(oc_dir, None, "opencode")])
    store = _store(db)
    try:
        assert store.session("ses_bozuk") is None and store.session("ses_iki") is None
        assert store.search(p.HistorySearchParams(query="bozukmetasir")).hits == []
        assert store.search(p.HistorySearchParams(query="ikimetasir")).hits == []
    finally:
        store.close()


# --- T2 KIRMIZI duzeltmeleri: degismeyen kaynakta karantina temizligi + mutlak Unicode/Mn ozel yol ---

def test_codex_kaynak_degismeden_karantina_onceki_turlari_temizler(db, tmp_path):
    import time as _t
    root = tmp_path / "codex-t2"
    f = _codex_file(root)
    idx = Indexer(db.path, project_of=lambda c: "alfa", vault_name=VAULT, quarantine=lambda: [])
    try:
        idx.run([Root(root, None, "codex")])
    finally:
        idx.close()
    assert _store(db).session(CXID) is not None
    before = (f.stat().st_size, f.stat().st_mtime_ns)
    idx = Indexer(db.path, project_of=lambda c: "alfa", vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", _t.time() - 60, None)])
    try:
        idx.run([Root(root, None, "codex")])
    finally:
        idx.close()
    after = (f.stat().st_size, f.stat().st_mtime_ns)
    assert before == after  # kaynak dosya hic degismedi
    store = _store(db)
    try:
        assert store.session(CXID) is None
        assert store.search(p.HistorySearchParams(query="inceleme")).hits == []
    finally:
        store.close()


def test_opencode_db_degismeden_karantina_onceki_turlari_temizler(db, tmp_path):
    import time as _t
    oc_dir = tmp_path / "oc-t2"
    dbp = _opencode_db(oc_dir / "opencode.db")
    now_ms = int(_t.time() * 1000)
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session_v2 SET time_created=?, time_updated=? WHERE id='ses_1'", (now_ms, now_ms + 1000))
    con.commit()
    con.close()
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [])
    try:
        idx.run([Root(oc_dir, None, "opencode")])
    finally:
        idx.close()
    assert _store(db).session("ses_1") is not None
    before = (dbp.stat().st_size, dbp.stat().st_mtime_ns)
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", _t.time() - 60, None)])
    try:
        idx.run([Root(oc_dir, None, "opencode")])
    finally:
        idx.close()
    after = (dbp.stat().st_size, dbp.stat().st_mtime_ns)
    assert before == after and not (oc_dir / "opencode.db-wal").exists()  # DB hic degismedi
    store = _store(db)
    try:
        assert store.session("ses_1") is None
        assert store.search(p.HistorySearchParams(query="dünya")).hits == []
    finally:
        store.close()


def test_opencode_legacy_db_degismeden_karantina_onceki_turlari_temizler(db, tmp_path):
    import time as _t
    oc_dir = tmp_path / "oc-legacy-t2"
    dbp = _opencode_legacy_db(oc_dir / "opencode.db")
    now_ms = int(_t.time() * 1000)
    con = sqlite3.connect(dbp)
    con.execute("UPDATE session SET time_created=?, time_updated=? WHERE id='ses_eski'", (now_ms, now_ms + 1000))
    con.commit()
    con.close()
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [])
    try:
        idx.run([Root(oc_dir, None, "opencode")])
    finally:
        idx.close()
    assert _store(db).session("ses_eski") is not None
    before = (dbp.stat().st_size, dbp.stat().st_mtime_ns)
    idx = Indexer(db.path, project_of=lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT,
                  quarantine=lambda: [("C--code-alfa", _t.time() - 60, None)])
    try:
        idx.run([Root(oc_dir, None, "opencode")])
    finally:
        idx.close()
    after = (dbp.stat().st_size, dbp.stat().st_mtime_ns)
    assert before == after and not (oc_dir / "opencode.db-wal").exists()
    store = _store(db)
    try:
        assert store.session("ses_eski") is None
        assert store.search(p.HistorySearchParams(query="Eski istem")).hits == []
    finally:
        store.close()


@pytest.mark.parametrize("val", [
    "C:\\Users\\kullanici\\ornek-vault\\özel\\gizlirapor.md",
    "C:\\Users\\kullanici\\ornek-vault\\ÖZEL\\gizlirapor.md",
    "C:/Users/kullanici/ornek-vault/\uff4f\uff5ael/gizlirapor.md",
    "C:\\Users\\kullanici\\ornek-vault\\oz\u200bel\\gizlirapor.md",
    "C:\\Users\\kullanici\\ornek-vault\\oz\ufe0fel\\gizlirapor.md",
    "C:\\Users\\kullanici\\ornek-vault\\oz\ufe00el\\gizlirapor.md",
    "oz\ufe0fel\\x.md",
])
def test_mutlak_unicode_ve_mn_ozel_yol(val):
    assert is_private_file_path(val, VAULT) is True


def test_codex_mutlak_unicode_ozel_dosya_yolu_sizmaz(db, tmp_path):
    root = tmp_path / "codex-t2-abs"
    rel = "C:\\Users\\kullanici\\ornek-vault\\özel\\gizlirapor.md"
    _codex_file(root, body=_codex_body(files=[rel]))
    _index(db, [Root(root, None, "codex")])
    store = _store(db)
    try:
        d = store.session(CXID)
        assert d is not None and d.turns[0].files == ["a.py"]
        assert store.search(p.HistorySearchParams(query="gizlirapor")).hits == []
    finally:
        store.close()


def test_codex_yalniz_kendi_sessions_klasorunden_ve_uuid_ile_surer(tmp_path):
    from masa_daemon.history.service import codex_resumable

    ev = tmp_path / ".codex"
    ic = ev / "sessions" / "2026" / f"rollout-{CXID}.jsonl"
    arsiv = ev / "archived_sessions" / f"rollout-{CXID}.jsonl"
    for f in (ic, arsiv):
        f.parent.mkdir(parents=True)
        f.write_text("{}", "utf-8")
    assert codex_resumable(ev, ic, CXID)
    assert not codex_resumable(ev, arsiv, CXID)  # codex resume arşivi görmez
    assert not codex_resumable(tmp_path / "baska", ic, CXID)
    assert not codex_resumable(ev, ic, "a & calc.exe")  # .cmd shim'inden komut geçemez


@pytest.mark.parametrize("kur", [_opencode_db, _opencode_legacy_db])
def test_opencode_gecici_hatada_oturum_sonraki_turda_alinir(db: Database, tmp_path: Path, kur) -> None:
    """Dizin o an kilitliyse OpenCode deposu 'işlendi' sayılmaz; depo bir daha değişmese de oturum kaybolmaz."""
    veri = tmp_path / "oc"
    kur(veri / "opencode.db")
    kilitli = [True]

    def project_of(_cwd: str) -> str:
        if kilitli.pop() if kilitli else False:
            raise sqlite3.OperationalError("database is locked")
        return "alfa"

    kok = [Root(veri, None, "opencode")]
    _index(db, kok, project_of=project_of)
    assert not kilitli
    _index(db, kok, project_of=project_of)

    temiz = Database(tmp_path / "temiz.db", MIGRATIONS_DIR)  # hiç hata görmeyen dizin: beklenen sonuç
    _index(temiz, kok, project_of=project_of)
    sorgu = "SELECT id, turns, project FROM sessions WHERE turns>0 ORDER BY id"
    with sqlite3.connect(db.path) as a, sqlite3.connect(temiz.path) as b:
        beklenen = b.execute(sorgu).fetchall()
        assert beklenen and a.execute(sorgu).fetchall() == beklenen
    temiz.close()
