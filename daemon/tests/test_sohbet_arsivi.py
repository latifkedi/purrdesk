"""0.5.0 sohbet arşivi: sağlayıcı adaptörleri, artımlı içe alma, gizlilik, FTS, sayfalama, silme, dışa aktarma."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.sohbet.adapters import ClaudeParser, CodexParser, opencode_db_paths
from masa_daemon.sohbet.ingest import ArchiveIndexer, IngestStats, archive_id
from masa_daemon.sohbet.redact import mask_secrets
from masa_daemon.sohbet.service import ArchiveStore, SohbetService
from masa_daemon.ws_control import ControlError

SID = "11111111-2222-3333-4444-555555555555"
SID2 = "66666666-2222-3333-4444-555555555555"
CXID = "99999999-2222-3333-4444-555555555555"
VAULT = "ornek-vault"


def _l(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _claude_body(secret: str = "sk-testgizli1234567890") -> str:
    lines = [
        _l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:00Z",
            "message": {"role": "user", "content": "Islak zemin uyarısı ve şekerli çözüm"}}),
        _l({"type": "assistant", "timestamp": "2026-12-10T10:01:00Z", "message": {
            "role": "assistant", "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 40},
            "content": [{"type": "thinking", "thinking": "Önce dosyaya bakayım."},
                        {"type": "text", "text": "Tamam, bakıyorum."},
                        {"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": "a.py"}}]}}),
        _l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:01:05Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "çıktı"}]}}),
        _l({"type": "assistant", "timestamp": "2026-12-10T10:02:00Z", "message": {
            "role": "assistant", "usage": {"input_tokens": 20, "output_tokens": 10},
            "content": [{"type": "text", "text": f"Test eklendi. Anahtar: {secret} password=hunter2"}]}}),
        _l({"type": "custom-title", "customTitle": "Zemin testi"}),
    ]
    return "".join(lines)


def _codex_body() -> str:
    lines = [
        _l({"timestamp": "2026-12-11T09:00:00Z", "type": "session_meta",
            "payload": {"id": CXID, "timestamp": "2026-12-11T09:00:00Z", "cwd": "C:\\code\\alfa", "cli_version": "0.50"}}),
        _l({"timestamp": "2026-12-11T09:00:01Z", "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Kod incelemesi yap"}]}}),
        _l({"timestamp": "2026-12-11T09:00:01Z", "type": "event_msg",
            "payload": {"type": "user_message", "message": "Kod incelemesi yap"}}),
        _l({"timestamp": "2026-12-11T09:00:02Z", "type": "response_item",
            "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "Planlıyorum."}]}}),
        _l({"timestamp": "2026-12-11T09:00:03Z", "type": "response_item",
            "payload": {"type": "function_call", "name": "shell", "arguments": "{\"cmd\":\"ls\"}", "call_id": "c1"}}),
        _l({"timestamp": "2026-12-11T09:00:04Z", "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "c1", "output": "dosya.py"}}),
        _l({"timestamp": "2026-12-11T09:00:05Z", "type": "response_item",
            "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "İnceleme bitti."}]}}),
        _l({"timestamp": "2026-12-11T09:00:05Z", "type": "event_msg",
            "payload": {"type": "agent_message", "message": "İnceleme bitti."}}),
        _l({"timestamp": "2026-12-11T09:00:06Z", "type": "event_msg",
            "payload": {"type": "token_count", "info": {"total_token_usage": {
                "input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 120}}}}),
    ]
    return "".join(lines)


def _opencode_db(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE session_v2 (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, directory TEXT NOT NULL,
      title TEXT, version TEXT, parent_id TEXT, cost REAL DEFAULT 0, tokens_input INTEGER DEFAULT 0,
      tokens_output INTEGER DEFAULT 0, model TEXT, agent TEXT, time_created INTEGER, time_updated INTEGER);
    CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL,
      seq INTEGER NOT NULL, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL);
    CREATE TABLE session_part (message_id TEXT NOT NULL, session_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
      type TEXT, call_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT NOT NULL,
      PRIMARY KEY (message_id, ordinal));
    """)
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_1", "prj_1", "C:\\code\\alfa", "OpenCode sohbeti", "2.5.1", None, 0.25, 1200, 300, "model-x",
                 "build", 1765600000000, 1765600100000))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m1", "ses_1", "user", 1, 1765600000000, 1765600000000,
                 json.dumps({"time": {"created": 1765600000000}, "text": "Merhaba dünya", "files": [], "agents": []})))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("m2", "ses_1", "assistant", 2, 1765600001000, 1765600001000,
                 json.dumps({"time": {"created": 1765600001000}, "tokens": {"input": 1000, "output": 200,
                             "reasoning": 50, "cache": {"read": 100, "write": 0}},
                             "content": [], "cost": 0.25})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 0, "reasoning", None, 1765600001000, 1765600001000,
                 json.dumps({"type": "reasoning", "text": "Düşünüyorum", "time": {"created": 1765600001000}})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 1, "text", None, 1765600002000, 1765600002000,
                 json.dumps({"type": "text", "text": "Cevap hazır.", "time": {"created": 1765600002000}})))
    con.execute("INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                ("m2", "ses_1", 2, "tool", "call_1", 1765600003000, 1765600004000,
                 json.dumps({"type": "tool", "name": "bash", "state": {"status": "completed",
                             "input": {"command": "echo merhaba"}, "content": [{"type": "text", "text": "merhaba"}]},
                             "time": {"created": 1765600003000, "completed": 1765600004000}})))
    # özel klasördeki oturum arşive girmez
    con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ses_ozel", "prj_2", "C:\\vault\\ornek-vault\\ozel", "Gizli", "2.5.1", None, 0, 0, 0, None, None, 1, 2))
    con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                ("mz", "ses_ozel", "user", 1, 1, 1, json.dumps({"text": "gizli metin"})))
    con.commit()
    con.close()
    return path


@pytest.fixture
def env(tmp_path: Path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    data_dir = tmp_path / "data"
    vault = tmp_path / "ornek-vault"
    (home / ".claude" / "projects" / "C--code-alfa").mkdir(parents=True)
    (home / ".codex" / "sessions" / "2026" / "12" / "15").mkdir(parents=True)
    cfg = SimpleNamespace(accounts=(), data_dir=data_dir, vault_root=vault)
    yield db, home, cfg, tmp_path, vault
    db.close()


def _write_all(home: Path, *, claude: str | None = None, codex: str | None = None) -> tuple[Path, Path]:
    cf = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text(_claude_body() if claude is None else claude, encoding="utf-8", newline="\n")
    xf = home / ".codex" / "sessions" / "2026" / "12" / "15" / f"rollout-2026-12-15T09-00-00-{CXID}.jsonl"
    xf.parent.mkdir(parents=True, exist_ok=True)
    xf.write_text(_codex_body() if codex is None else codex, encoding="utf-8", newline="\n")
    return cf, xf


def _index(db: Database, home: Path, cfg, full: bool = False, vault_name: str = VAULT,
           project_of=lambda c: "alfa" if "alfa" in c else None) -> IngestStats:
    idx = ArchiveIndexer(db.path, db.path.parent / "archive", project_of, vault_name)
    try:
        return idx.run(cfg, home, full=full)
    finally:
        idx.close()


def test_mask_secrets():
    text = ("sk-ant-" "abcdef1234567890 ghp_" "abcdefghijklmnopqrstuvwxyz Bearer abcdef.ghij "
            '{"password": "hunter2", "api_key": "xyzxyz"} parola=sifre123 '
            "https://user:gec@example.com/x MASA_TOKEN=secretvalue123")
    out = mask_secrets(text)
    for secret in ("abcdef1234567890", "abcdefghijklmnopqrstuvwxyz", "abcdef.ghij", "hunter2", "xyzxyz", "sifre123",
                   "gec@", "secretvalue123"):
        assert secret not in out, secret
    assert "password" in out and "Bearer ***" in out
    assert mask_secrets("normal metin, token sayısı 3") == "normal metin, token sayısı 3"


def test_adapters_parse_lines():
    cp = ClaudeParser(VAULT, 0, "hesap1")
    for line in _claude_body().encode().splitlines(True):
        cp.feed(line)
    res = cp.result(archive_id("claude", SID), "claude")
    kinds = [(m.role, m.kind) for m in res.messages]
    assert kinds == [("user", "text"), ("assistant", "thinking"), ("assistant", "text"),
                     ("assistant", "tool_call"), ("tool", "tool_result"), ("assistant", "text")]
    assert res.title == "Zemin testi"
    assert res.tokens_in_add == 170 and res.tokens_out_add == 50
    alltext = " ".join(m.text for m in res.messages)
    assert "sk-test" not in alltext and "hunter2" not in alltext
    xp = CodexParser(VAULT, 0, None, event_messages=False)
    for line in _codex_body().encode().splitlines(True):
        xp.feed(line)
    xr = xp.result(archive_id("codex", CXID), "codex")
    assert [(m.role, m.kind) for m in xr.messages] == [
        ("user", "text"), ("assistant", "thinking"), ("assistant", "tool_call"), ("tool", "tool_result"),
        ("assistant", "text")]
    assert xr.tokens_in_max == 500 and xr.tokens_out_max == 120
    assert xr.title == "Kod incelemesi yap"


def test_tam_ice_alma_ve_ham_koruma(env):
    db, home, cfg, tmp_path, _vault = env
    cf, _xf = _write_all(home)
    _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db")
    st = _index(db, home, cfg)
    assert st.files == 2 and st.opencode >= 1 and st.skipped_private >= 1
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=cfg.vault_root)
    try:
        lst = store.list_sessions(p.SohbetListParams())
        ids = {s.id for s in lst.sessions}
        assert archive_id("claude", SID) in ids
        assert archive_id("codex", CXID) in ids
        assert "opencode:ses_1" in ids
        assert "opencode:ses_ozel" not in ids
        # ham dosya birebir korunur
        row = db.with_conn(lambda c: c.execute("SELECT raw_path, raw_sha256, title, message_count, tool_count,"
                                               " tokens_input, tokens_output FROM archive_sessions WHERE id=?",
                                               (archive_id("claude", SID),)).fetchone())
        raw = Path(row[0])
        assert raw.is_file() and raw.read_bytes() == cf.read_bytes()
        assert row[1] == hashlib.sha256(cf.read_bytes()).hexdigest()
        assert row[2] == "Zemin testi" and row[3] == 6 and row[4] == 1
        assert row[5] == 170 and row[6] == 50
        # sır normalize metinde maskeli, ham dosyada orijinal
        d = store.get(archive_id("claude", SID), 0, 50)
        assert d and any("sk-test" not in m.text and "password=***" in m.text for m in d.messages)
        assert "sk-testgizli" in raw.read_text(encoding="utf-8")
        assert d.session.tokens_input == 170 and d.session.tokens_output == 50
        # OpenCode
        od = store.get("opencode:ses_1", 0, 50)
        assert od and od.total == 5
        assert {m.kind for m in od.messages} == {"text", "thinking", "tool_call", "tool_result"}
        assert od.session.tokens_input == 1200 and od.session.tokens_output == 300
        assert od.session.cost_estimate == 0.25
        assert od.messages[0].text == "Merhaba dünya"
        tc = next(m for m in od.messages if m.kind == "tool_call")
        assert tc.tool_name == "bash" and "echo merhaba" in (tc.tool_input_json or "")
        raw_oc = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id='opencode:ses_1'")
                                   .fetchone())[0])
        assert raw_oc.is_file() and json.loads(raw_oc.read_text(encoding="utf-8"))["format"] == "opencode-session-v2"
    finally:
        store.close()


def test_artimli_yarim_bozuk_ve_tekrar_yok(env):
    db, home, cfg, tmp_path, _vault = env
    cf = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    cf.write_text(_claude_body(), encoding="utf-8", newline="\n")
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
    try:
        assert store.get(archive_id("claude", SID), 0, 100).total == 6
        # değişmeyen dosya tekrar işlenmez (stats.files artar ama mesaj çoğalmaz)
        _index(db, home, cfg)
        assert store.get(archive_id("claude", SID), 0, 100).total == 6
        # bozuk satır + yeni tur + yarım son satır
        with open(cf, "a", encoding="utf-8", newline="\n") as f:
            f.write("{bozuk satır\n")
            f.write(_l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T11:00:00Z",
                        "message": {"content": "ikinci istem"}}))
            f.write('{"type":"assistant","message":{"content":[{"type":"text","text":"yarım')
        st = _index(db, home, cfg)
        assert st.bad == 1
        d = store.get(archive_id("claude", SID), 0, 100)
        assert d.total == 7 and d.messages[-1].text == "ikinci istem"
        assert d.session.title == "Zemin testi"  # sonradan okunan istem başlığı ezmez
        # yarım satır tamamlanınca alınır, duplike yok
        with open(cf, "a", encoding="utf-8", newline="\n") as f:
            f.write(' kaldı"}]}}\n')
        _index(db, home, cfg)
        d = store.get(archive_id("claude", SID), 0, 100)
        assert d.total == 8 and d.messages[-1].text == "yarım kaldı"
        # ham arşiv büyümüş kaynağın aynısı
        raw = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?",
                                                    (archive_id("claude", SID),)).fetchone())[0])
        assert raw.read_bytes() == cf.read_bytes()
    finally:
        store.close()


def test_turkce_arama_ve_sayfalama(env):
    db, home, cfg, tmp_path, _vault = env
    _write_all(home)
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
    try:
        for q in ("ıslak", "ISLAK", "islak", "şekerli", "SEKERLI"):
            res = store.search(p.SohbetAraParams(query=q))
            assert res.hits, q
            assert any(s.hit for s in res.hits[0].snippet)
        # FTS enjeksiyonu düz metin sayılır
        assert store.search(p.SohbetAraParams(query='" OR 1=1 --')).hits == []
        # sağlayıcı/proje/tarih süzgeçleri
        assert {h.provider for h in store.search(p.SohbetAraParams(query="kod")).hits} == {"codex"}
        assert store.list_sessions(p.SohbetListParams(provider="codex")).sessions[0].provider == "codex"
        assert store.list_sessions(p.SohbetListParams(project="yok")).sessions == []
        # metin süzgeçli listeleme
        l = store.list_sessions(p.SohbetListParams(query="incelemesi"))
        assert len(l.sessions) == 1 and l.sessions[0].provider == "codex"
        # sayfalama
        page = store.list_sessions(p.SohbetListParams(limit=1, offset=0))
        assert len(page.sessions) == 1 and page.more is True
        d = store.get(archive_id("claude", SID), 2, 2)
        assert [m.idx for m in d.messages] == [2, 3] and d.total == 6 and d.more is True
    finally:
        store.close()


def test_gizlilik_ozel_ve_masa_oturumlari(env):
    db, home, cfg, tmp_path, vault = env
    # cwd sonradan ozel/ olan dosya hiç arşive girmez
    pdir = home / ".claude" / "projects" / "C--code-vault-ozel"
    pdir.mkdir(parents=True)
    body = _l({"type": "user", "cwd": str(vault / "ozel"), "message": {"content": "özel sır"}}) + \
        _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "cevap"}]}})
    (pdir / f"{SID2}.jsonl").write_text(body, encoding="utf-8", newline="\n")
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns) VALUES (?,?,?,?,?,?)",
                                     ("m1", "custom", "", "C:\\code\\alfa", "Masa oturumu", 1)), write=True)
    db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                     " VALUES (?,?,?,?,?,?,?,?)", ("m1", 0, 1000, "Masa istemi", '["Read"]', "[]", "Yanıt", "")),
                 write=True)
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=vault)
    try:
        assert store.get(archive_id("claude", SID2)) is None
        assert store.search(p.SohbetAraParams(query="özel")).hits == []
        m = store.get("masa:m1")
        assert m is not None and m.session.title == "Masa oturumu" and m.session.tool_count == 1
        assert [x.text for x in m.messages if x.kind == "text"] == ["Masa istemi", "Yanıt"]
        durum = store.durum(indexing=False, paused=False, settings={})
        prov = {x.provider: x for x in durum.providers}
        assert prov["agy"].supported is False and prov["claude"].supported is True
    finally:
        store.close()


def test_silme_db_ham_fts_ve_tombstone(env):
    db, home, cfg, tmp_path, _vault = env
    _write_all(home)
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
    sid = archive_id("claude", SID)
    try:
        raw_path = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (sid,)).fetchone())[0])
        assert raw_path.is_file()
        assert store.delete(sid) is True
        assert store.get(sid) is None
        assert not raw_path.exists()
        assert store.search(p.SohbetAraParams(query="ıslak")).hits == []
        remaining = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_messages WHERE session_id=?", (sid,)).fetchone())[0]
        assert remaining == 0
        # yeniden tarama silinen oturumu geri getirmez
        _index(db, home, cfg)
        assert store.get(sid) is None
    finally:
        store.close()


def test_kaynak_silinen_isaretlenir_ve_export(env):
    db, home, cfg, tmp_path, vault = env
    cf, _xf = _write_all(home)
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=vault)
    sid = archive_id("claude", SID)
    try:
        exports = tmp_path / "exports" / "ozel-degil"
        res = store.export(p.SohbetExportParams(id=sid, format="json", out_dir=str(exports)))
        out = Path(res.path)
        assert out.is_file() and res.size == out.stat().st_size
        doc = json.loads(out.read_text(encoding="utf-8"))
        assert doc["session"]["provider"] == "claude"
        assert "sk-testgizli" not in out.read_text(encoding="utf-8")
        md = store.export(p.SohbetExportParams(id=sid, format="markdown", out_dir=""))
        assert Path(md.path).parent == tmp_path / "exports"
        assert "# Zemin testi" in Path(md.path).read_text(encoding="utf-8")
        # vault içine / ozel klasörüne / göreli yola dışa aktarma reddedilir
        vault.mkdir()
        for bad in (str(vault), str(tmp_path / "ozel"), "goreli/yol"):
            with pytest.raises(ControlError) as ei:
                store.export(p.SohbetExportParams(id=sid, out_dir=bad))
            assert ei.value.code == "forbidden_path"
        # kaynak dosya silinirse oturum deleted=1 işaretlenir; arşiv kopyası okunabilir kalır
        cf.unlink(missing_ok=True)
        _index(db, home, cfg)
        after = store.get(sid)
        assert after is not None and after.session.deleted is True and after.total == 6
        row = db.with_conn(lambda c: c.execute("SELECT deleted FROM archive_sessions WHERE id=?", (sid,)).fetchone())
        assert row[0] == 1
        assert any(x.id == sid for x in store.list_sessions(p.SohbetListParams()).sessions)
    finally:
        store.close()


def test_ingest_kilidi_ve_servis(env):
    db, home, cfg, tmp_path, _vault = env
    _write_all(home)
    home_acc = home
    svc = SohbetService(db.path, cfg, lambda: {"alfa": Path("C:\\code\\alfa")}, db.settings, home=home_acc,
                        interval=3600, first_delay=3600, vault_name=VAULT)
    try:
        # kilitliyken ikinci tetikleme already_running döner
        assert svc._run_lock.acquire(blocking=False)
        try:
            r = svc.start_background()
            assert r.started is False and r.already_running is True
            assert svc.scan_now() is False
        finally:
            svc._run_lock.release()
        assert svc.scan_now() is True
        d = svc.durum()
        assert d.sessions >= 2 and d.messages >= 10 and d.enabled is True
        assert d.last_ingest is not None and d.last_ingest.sessions >= 2
        assert d.providers and any(x.provider == "claude" and x.sessions >= 1 for x in d.providers)
        # geri doldurma (full) duplike üretmez
        before = d.messages
        assert svc.scan_now(full=True) is True
        after = svc.durum()
        assert after.messages == before
        # arşiv kapalı ayarı taramayı durdurur
        db.set_setting("sohbet_arsiv_acik", False)
        d2 = svc.durum()
        assert d2.enabled is False
        assert svc.scan_now() is True
        assert svc.durum().sessions == after.sessions
        db.set_setting("sohbet_saklama_gun", 30)
        db.set_setting("sohbet_max_gb", 2)
        d3 = svc.durum()
        assert d3.retention_days == 30 and d3.max_gb == 2.0
    finally:
        svc.stop_sync()
        svc.store.close()


def test_saklama_temizligi(env):
    db, home, cfg, tmp_path, _vault = env
    _write_all(home)
    _index(db, home, cfg)
    # 2026-12 tarihli oturumlar; 1 günlük saklama hepsini siler
    idx = ArchiveIndexer(db.path, db.path.parent / "archive")
    try:
        removed = idx.cleanup(retention_days=1, max_bytes=0)
        assert removed >= 2
    finally:
        idx.close()
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
    try:
        assert store.list_sessions(p.SohbetListParams()).sessions == []
    finally:
        store.close()


def test_protokol_isleyicileri_uclari(env):
    import asyncio

    from masa_daemon.sohbet.service import setup_sohbet

    db, home, cfg, tmp_path, vault = env
    _write_all(home)
    handlers: dict = {}
    events: dict = {}

    class Router:
        def add_event_handler(self, name, fn):
            events[name] = fn

    app = SimpleNamespace(
        state=SimpleNamespace(config=cfg, db=db, hub=SimpleNamespace(register=lambda n, f: handlers.__setitem__(n, f)),
                              vault=SimpleNamespace(folders=lambda: {"alfa": Path("C:\\code\\alfa")},
                                                    hidden_folders=lambda: (), hidden_projects=lambda: ())),
        router=Router())
    svc = setup_sohbet(app, home=home)
    try:
        assert set(handlers) == {"sohbet.durum", "sohbet.list", "sohbet.ara", "sohbet.get",
                                 "sohbet.sil", "sohbet.export", "sohbet.ingest"}
        assert svc.scan_now() is True
        durum = asyncio.run(handlers["sohbet.durum"](p.Empty()))
        assert durum.sessions >= 2 and durum.export_dir
        lst = asyncio.run(handlers["sohbet.list"](p.SohbetListParams(provider="claude")))
        assert [x.id for x in lst.sessions] == [archive_id("claude", SID)]
        ara = asyncio.run(handlers["sohbet.ara"](p.SohbetAraParams(query="ıslak")))
        assert ara.hits and ara.hits[0].session_id == archive_id("claude", SID)
        sid = archive_id("claude", SID)
        det = asyncio.run(handlers["sohbet.get"](p.SohbetGetParams(id=sid, limit=2)))
        assert det.total == 6 and len(det.messages) == 2 and det.more is True
        exp = asyncio.run(handlers["sohbet.export"](p.SohbetExportParams(id=sid, format="markdown",
                                                                        out_dir=str(tmp_path / "disa"))))
        assert Path(exp.path).is_file()
        res = asyncio.run(handlers["sohbet.ingest"](p.SohbetIngestParams(full=False)))
        assert res.started or res.already_running
        if svc._worker is not None:
            svc._worker.join(timeout=5)
        sil = asyncio.run(handlers["sohbet.sil"](p.SohbetSilParams(id=sid)))
        assert sil.deleted is True
        with pytest.raises(ControlError):
            asyncio.run(handlers["sohbet.get"](p.SohbetGetParams(id=sid)))
    finally:
        asyncio.run(svc.stop())


# --- Düzeltme turu 1 (denetim B1-B16) regresyon testleri ---

def _write_claude_file(root: Path, sid: str, cwd: str, text: str, folder: str = "C--code-alfa") -> Path:
    f = root / "projects" / folder / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    body = _l({"type": "user", "cwd": cwd, "timestamp": "2026-12-12T10:00:00Z", "message": {"content": text}}) + \
        _l({"type": "assistant", "timestamp": "2026-12-12T10:00:01Z", "message": {"content": [
            {"type": "text", "text": "yanıt " + text[:30]}]}})
    f.write_text(body, encoding="utf-8", newline="\n")
    return f


def test_mask_secrets_genis_ve_clamp_siniri():
    samples = [
        'MASA_TOKEN="secretvalue123"', "DB_PASSWORD='hunter2_secret'", '{"password": "my secret pass"}',
        "Authorization: Token gercek_gizli_token_123", "Authorization: Basic dXNlcjpwYXNzMTIz",
        "DB_SIFRE=trsifre123", "UYGULAMA_PAROLA=uygulama_parolasi", "postgres://admin:" "superpass@db/x",
        "redis://:redispass@host:6379", "sk_live_livekey123456", "hf_huggingfacetoken12345",
        "glpat-gitlabtoken12345",
    ]
    for text in samples:
        out = mask_secrets(text)
        for leaked in ("secretvalue123", "hunter2_secret", "my secret pass", "gercek_gizli_token_123",
                       "dXNlcjpwYXNzMTIz", "trsifre123", "uygulama_parolasi", "superpass", "redispass",
                       "livekey123456", "huggingfacetoken12345", "gitlabtoken12345"):
            assert leaked not in out, (text, out)
    # PEM metin kesme sınırında yarım kalıyor olsa bile gövde sızmaz (maskeleme clamp'ten önce)
    pem = "-----BEGIN RSA " "PRIVATE KEY-----\nTOPSECRETKEYBODY\n-----END RSA " "PRIVATE KEY-----"
    from masa_daemon.sohbet.adapters import MAX_TEXT, ClaudeParser
    big = "a" * (MAX_TEXT - 20) + pem + " son"
    cp = ClaudeParser(VAULT)
    cp.feed(json.dumps({"type": "assistant", "timestamp": "2026-12-12T10:00:00Z",
                        "message": {"content": [{"type": "text", "text": big}]}}, ensure_ascii=False).encode())
    out_text = cp.messages[0].text
    assert len(out_text) <= MAX_TEXT + 60 and "TOPSECRETKEYBODY" not in out_text and "BEGIN RSA" not in out_text


def test_ozel_yol_varyantlari_ve_ic_ice_vault():
    from masa_daemon.sohbet.ingest import is_private
    assert is_private("C:/ornek-vault/Özel", VAULT)
    assert is_private("C:/ornek-vault/alt/ozel", VAULT)
    assert is_private("C:/ornek-vault/o\u200bzel", VAULT)
    assert is_private("C:/ornek-vault/.DEPOLAR", VAULT)
    assert not is_private("C:/code/ozellik", VAULT)


def test_ozel_varyantlari_arsive_girmez(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_claude_file(home / ".claude", SID, "C:\\code\\ozel", "gizli ozel istem")
        _write_claude_file(home / ".claude", SID2, "C:\\ornek-vault\\alt\\ozel", "gizli derin istem")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.list_sessions(p.SohbetListParams()).sessions == []
            assert store.search(p.SohbetAraParams(query="gizli")).hits == []
        finally:
            store.close()
        assert not (db.path.parent / "archive" / "sessions").exists() or not any(
            (db.path.parent / "archive" / "sessions").rglob("*.jsonl"))
    finally:
        db.close()


def test_junction_hardlink_ve_gecersiz_satir_reddi(tmp_path):
    import os
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    vault = tmp_path / "ornek-vault"
    (vault / "ozel").mkdir(parents=True)
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=vault)
    try:
        secret = "GIZLI-JUNCTION-ICERIK 12345"
        (vault / "ozel" / f"{SID}.jsonl").write_text("düz metin " + secret + "\n", encoding="utf-8")
        junc = home / ".claude" / "projects" / "C--code-masum-junc"
        junc.parent.mkdir(parents=True, exist_ok=True)
        import subprocess
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(vault / "ozel")],
                           capture_output=True, text=True)
        assert junc.exists() or r.returncode == 0
        # hardlink ile bağlı geçerli JSONL de reddedilir
        src = tmp_path / "kaynak.jsonl"
        _write_claude_file(tmp_path, SID2, "C:\\code\\alfa", "hardlink gizli")
        src = tmp_path / ".claude" / "projects" / "C--code-alfa" / f"{SID2}.jsonl"
        hl_dir = home / ".claude" / "projects" / "C--code-alfa"
        hl_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, hl_dir / f"{SID2}.jsonl")
            linked = True
        except OSError:
            linked = False
        # düz metin geçersiz satırlı normal dosya: ham kopya alınmaz
        _write_claude_file(home / ".claude", "77777777-2222-3333-4444-555555555555", "C:\\code\\alfa",
                           "x", folder="C--code-duz")
        plain = home / ".claude" / "projects" / "C--code-duz" / "77777777-2222-3333-4444-555555555555.jsonl"
        plain.write_text("bu bir jsonl değil\nikinci satır\n", encoding="utf-8", newline="\n")
        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        try:
            st = idx.run(cfg, home)
            # keşif junction dosyasını zaten atlar; doğrudan ingest_file çağrısı da reddeder
            idx.ingest_file(junc / f"{SID}.jsonl", "claude", None)
            st2 = idx.stats
        finally:
            idx.close()
        assert st2.skipped_private >= 1
        raw_root = db.path.parent / "archive" / "sessions"
        raws = list(raw_root.rglob("*")) if raw_root.exists() else []
        assert not any(secret.encode() in f.read_bytes() for f in raws if f.is_file())
        assert not any(f.is_file() and f.suffix == ".jsonl" for f in raws), "geçersiz satırlı dosya kopyalanmamalı"
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.list_sessions(p.SohbetListParams()).sessions == []
            if linked:
                assert store.search(p.SohbetAraParams(query="hardlink")).hits == []
        finally:
            store.close()
    finally:
        db.close()


def test_hidden_vault_vurgu_ve_kancalar(tmp_path):
    import subprocess
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    hidden_dir = tmp_path / "gizli-proje"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_claude_file(home / ".claude", SID, "C:\\code\\alfa", "görünür oturum")
        # gizli proje klasöründeki oturum
        f_hidden = home / ".claude" / "projects" / "C--gizli-proje" / f"{SID2}.jsonl"
        f_hidden.parent.mkdir(parents=True, exist_ok=True)
        f_hidden.write_text(_l({"type": "user", "cwd": str(hidden_dir), "message": {"content": "gizli proje istemi"}})
                            + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "cevap"}]}}),
                            encoding="utf-8", newline="\n")
        hidden_folders = lambda: [hidden_dir]  # noqa: E731
        svc = SohbetService(db.path, cfg, lambda: {"alfa": Path("C:\\code\\alfa"), "gizli": hidden_dir},
                            db.settings, home=home, vault_name=VAULT, hidden_folders=hidden_folders)
        try:
            assert svc.scan_now() is True
            store = svc.store
            assert store.get(archive_id("claude", SID)) is not None
            assert store.get(archive_id("claude", SID2)) is None
            assert store.search(p.SohbetAraParams(query="gizli proje")).hits == []
            assert not any((db.path.parent / "archive" / "sessions").rglob("*gizli*"))
            # hidden_projects süzgeci okuma tarafında da uygular
            snap = lambda: SimpleNamespace(hidden_folders=(), hidden_projects=["alfa"], visible_folders={}, restricted=False)  # noqa: E731
            store2 = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=cfg.vault_root,
                                  filter_snapshot=snap)
            try:
                assert store2.list_sessions(p.SohbetListParams()).sessions == []
                assert store2.search(p.SohbetAraParams(query="görünür")).hits == []
                assert store2.get(archive_id("claude", SID)) is None
            finally:
                store2.close()
            # sessions.hidden=1 sonrası değişmeyen dosya yeni taramada hâlâ gizli kalmaz
            db.with_conn(lambda c: c.execute("INSERT OR REPLACE INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden)"
                                             " VALUES (?, 'claude', ?, ?, 'g', 1, 0)",
                                             (SID, str(home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"),
                                              "C:\\code\\alfa")), write=True)
            db.with_conn(lambda c: c.execute("UPDATE sessions SET hidden=1 WHERE id=?", (SID,)), write=True)
            assert svc.scan_now() is True
            assert svc.store.get(archive_id("claude", SID)) is None
            assert svc.store.search(p.SohbetAraParams(query="görünür")).hits == []
            # hidden_windows karantinası: klasördeki yeni döküm arşive girmez
            f_q = home / ".claude" / "projects" / "C--karantina" / f"{SID}.jsonl"
            f_q.parent.mkdir(parents=True, exist_ok=True)
            f_q.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "karantina istemi"}})
                           + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "cevap"}]}}),
                           encoding="utf-8", newline="\n")
            db.with_conn(lambda c: c.execute("INSERT INTO hidden_windows(terminal_id, dir, since, until) VALUES (?,?,?,?)",
                                             ("tq", "C--karantina", 0.0, None)), write=True)
            svc.store.meta_set(dummy=1)
            idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
            try:
                idx.run(cfg, home, full=True)
            finally:
                idx.close()
            assert svc.store.search(p.SohbetAraParams(query="karantina")).hits == []
            # on_hidden_session / hide_window kancaları: anında DB+raw sil + tombstone
            store3 = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
            try:
                row = db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?",
                                                       (archive_id("codex", CXID),)).fetchone())
                # codex temiz bir ortamda yok; claude SID2'yi elle geri koyup gizle
                store3.hide_session(SID2)
                assert store3.get(archive_id("claude", SID2)) is None
            finally:
                store3.close()
        finally:
            svc.stop_sync()
            svc.store.close()
    finally:
        db.close()


def test_codex_ve_opencode_hidden_kontrolu(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db")
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden)"
                                         " VALUES (?, 'codex', '', '', 'x', 1, 1)", (CXID,)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden)"
                                         " VALUES (?, 'opencode', '', '', 'x', 1, 1)", ("ses_1",)), write=True)
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            ids = {x.id for x in store.list_sessions(p.SohbetListParams()).sessions}
            assert archive_id("claude", SID) in ids
            assert archive_id("codex", CXID) not in ids
            assert "opencode:ses_1" not in ids
            assert store.search(p.SohbetAraParams(query="İnceleme")).hits == []
            assert store.search(p.SohbetAraParams(query="Merhaba")).hits == []
        finally:
            store.close()
    finally:
        db.close()


def test_ayni_klasordeki_gorunur_terminalin_sohbeti_arsivde_kalir(tmp_path):
    """Gizli terminal penceresi (açık, sonra kapalı) aynı klasördeki görünür terminalin Claude, Codex ve OpenCode
    sohbetini silmez; sahibi bilinmeyen ya da gizli işaretli oturum yine arşive girmez."""
    from masa_daemon.history.ingest import _claude_encode
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    hooksuz = "77777777-2222-3333-4444-555555555555"
    gorunur = {archive_id("claude", SID), archive_id("codex", CXID), "opencode:ses_1"}
    try:
        _write_all(home)
        _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db")
        _write_claude_file(home / ".claude", SID2, "C:\\code\\alfa", "gizli konuşma")
        _write_claude_file(home / ".claude", hooksuz, "C:\\code\\alfa", "sahibi bilinmeyen")
        for n, sid in enumerate((SID, CXID, "ses_1")):
            db.open_run(f"l{n}", "claude", "C:\\code\\alfa")
            db.set_run_session(f"l{n}", sid)
        db.open_run("l-gizli", "claude", "C:\\code\\alfa")
        db.add_hidden_mark("session", SID2)
        db.set_run_session("l-gizli", SID2)
        for until in (None, 4e9):  # pencere açıkken, sonra kapandığında
            for klasor in ("C--code-alfa", _claude_encode("C:\\code\\alfa")):
                db.set_hidden_window(f"t-{klasor}", klasor, 0.0, until)
            _index(db, home, cfg, full=True)
            store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
            try:
                assert {x.id for x in store.list_sessions(p.SohbetListParams()).sessions} == gorunur
                assert store.hide_window("C:\\code\\alfa", 0) == 0
                assert {x.id for x in store.list_sessions(p.SohbetListParams()).sessions} == gorunur
            finally:
                store.close()
        # kayıt yoksa eski davranış: klasördeki her şey silinir
        db.with_conn(lambda c: c.execute("UPDATE terminal_runs SET last_session_id=NULL"), write=True)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.hide_window("C:\\code\\alfa", 0) >= 1
            assert archive_id("claude", SID) not in {x.id for x in store.list_sessions(p.SohbetListParams()).sessions}
        finally:
            store.close()
    finally:
        db.close()


def test_safe_export_dir_guvenlik(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        _index(db, home, cfg)
        vault = tmp_path / "ornek-vault"
        dis = tmp_path / "dis"
        (dis / "ozel").mkdir(parents=True)
        junc = tmp_path / "masum_junc"
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(dis / "ozel")], capture_output=True)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=vault)
        sid = archive_id("claude", SID)
        try:
            for bad in (junc, junc / "alt", tmp_path / "Özel", tmp_path / "o\u200bzel",
                        tmp_path / "CON", tmp_path / "NUL", r"\\127.0.0.1\share\x", tmp_path / "ornek-vault" / "alt"):
                with pytest.raises(ControlError) as ei:
                    store.export(p.SohbetExportParams(id=sid, out_dir=str(bad)))
                assert ei.value.code == "forbidden_path", bad
            good = tmp_path / "guvenli-cikti"
            res = store.export(p.SohbetExportParams(id=sid, out_dir=str(good)))
            assert Path(res.path).is_file()
            # tmp dosyası hedefte kalıntı bırakmaz
            assert not list(good.glob(".~*"))
        finally:
            store.close()
    finally:
        db.close()


def test_codex_eski_bicim_ve_sahiplik_devri(tmp_path):
    from masa_daemon.config import AccountConfig
    from masa_daemon.sohbet.adapters import codex_uses_event_messages
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    old = home / ".codex" / "sessions" / "2025" / "01" / "01" / "rollout-eski-uuid.jsonl"
    old.parent.mkdir(parents=True)
    old.write_text(
        _l({"timestamp": "2025-01-01T10:00:00Z", "type": "session_meta",
            "payload": {"id": "old-uuid", "timestamp": "2025-01-01T10:00:00Z", "cwd": "C:\\code\\alfa"}})
        + _l({"timestamp": "2025-01-01T10:00:01Z", "type": "event_msg", "payload": {"type": "user_message", "message": "eski istem"}})
        + _l({"timestamp": "2025-01-01T10:00:02Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "eski yanıt"}}),
        encoding="utf-8", newline="\n")
    d1, d2 = tmp_path / "h1", tmp_path / "h2"
    c1 = AccountConfig("h1", "H1", "claude", {"CLAUDE_CONFIG_DIR": str(d1)})
    c2 = AccountConfig("h2", "H2", "claude", {"CLAUDE_CONFIG_DIR": str(d2)})
    cfg = SimpleNamespace(accounts=(c1, c2), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    f2 = d2 / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    f1 = d1 / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    for f in (f1, f2):
        f.parent.mkdir(parents=True, exist_ok=True)
    def body(prefix: str, n: int) -> str:
        out = ""
        for i in range(n):
            out += _l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": f"2026-12-12T10:0{i}:00Z",
                       "message": {"content": f"{prefix} istem {i}"}})
            out += _l({"type": "assistant", "timestamp": f"2026-12-12T10:0{i}:01Z",
                       "message": {"content": [{"type": "text", "text": f"{prefix} yanıt {i}"}]}})
        return out
    f1.write_text(body("h1", 2), encoding="utf-8", newline="\n")
    f2.write_text(body("h2", 1), encoding="utf-8", newline="\n")
    try:
        assert codex_uses_event_messages(old) is True
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            oc = store.get("codex:old-uuid")
            assert oc is not None and [m.text for m in oc.messages if m.kind == "text"] == ["eski istem", "eski yanıt"]
            # sahiplik: önce h2 küçük dosya, sonra h1 büyük devraldı
            d = store.get(archive_id("claude", SID))
            assert d is not None and d.total == 4 and "h1 istem 0" in " ".join(m.text for m in d.messages)
            # h2 büyüyüp devralınca duplike olmaz ve tek raw kalır
            with open(f2, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(body("h2b", 2))
            _index(db, home, cfg)
            d = store.get(archive_id("claude", SID))
            texts = [m.text for m in d.messages]
            assert d.total == len(texts) == 6 and len(set(m.idx for m in d.messages)) == 6
            assert sum(1 for t in texts if t == "h2 istem 0") == 1
            raws = list((db.path.parent / "archive" / "sessions" / "claude").rglob("*.jsonl"))
            assert len(raws) == 1 and raws[0].read_bytes() == f2.read_bytes()
        finally:
            store.close()
    finally:
        db.close()


def test_tombstone_yarisi_ve_buyuk_get(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        orig = idx._preserve_file
        sid = archive_id("claude", SID)
        def race(source, target, restart):
            res = orig(source, target, restart)
            idx.conn.execute("INSERT OR REPLACE INTO archive_cursors(source_key, provider, path, size, offset, mtime,"
                             " session_id, skip, state_json, updated_at) VALUES (?, 'claude', '', 0,0,0,?,1,'{}',0)",
                             (f"tombstone:{sid}", sid))
            return res
        idx._preserve_file = race  # type: ignore[method-assign]
        try:
            idx.ingest_file(home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl", "claude", None)
        finally:
            idx.close()
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.get(sid) is None
            assert not any((db.path.parent / "archive" / "sessions").rglob("*.jsonl"))
        finally:
            store.close()
        # büyük oturum get: 4 MB bütçesi, more=True, en az 1 mesaj
        db.with_conn(lambda c: c.execute("INSERT INTO archive_sessions(id, provider, title, message_count, source_kind)"
                                         " VALUES ('claude:big','claude','büyük',40,'file')"), write=True)
        big = "x" * 300_000
        db.with_conn(lambda c: c.executemany(
            "INSERT INTO archive_messages(session_id, idx, role, kind, text, norm) VALUES ('claude:big', ?, 'assistant', 'text', ?, ?)",
            [(i, big, "") for i in range(40)]), write=True)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            det = store.get("claude:big", 0, 200)
            assert det is not None and det.total == 40 and det.more is True and 1 <= len(det.messages) < 40
            assert len(json.dumps(det.model_dump(), ensure_ascii=False).encode("utf-8")) <= 4 * 1024 * 1024
            last = store.get("claude:big", 39, 200)
            assert last is not None and last.total == 40 and last.more is False and [m.idx for m in last.messages] == [39]
        finally:
            store.close()
    finally:
        db.close()


def test_cleanup_max_bytes_ve_full_geri_doldurma(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns) VALUES (?,?,?,?,?,?)",
                                         ("m1", "custom", "", "C:\\code\\alfa", "Masa", 1)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES ('m1', 0, 1000, 'masa istemi', '[]', '[]', 'yanıt', '')"), write=True)
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            ids = {x.id for x in store.list_sessions(p.SohbetListParams()).sessions}
            assert {"masa:m1", archive_id("claude", SID), archive_id("codex", CXID)} <= ids
            idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
            try:
                idx.cleanup(max_bytes=1)
                remaining = {x.id for x in store.list_sessions(p.SohbetListParams()).sessions}
                assert "masa:m1" in remaining
                assert archive_id("claude", SID) not in remaining
                # saklama tombstone yazmaz; full geri doldurma geri getirir (masa_db raw'sız ve yeni kalır)
                idx.cleanup(retention_days=1)
                after_ret = {x.id for x in store.list_sessions(p.SohbetListParams()).sessions}
                assert "masa:m1" in after_ret and archive_id("claude", SID) not in after_ret
                st = idx.run(cfg, home, full=True)
                assert st.sessions >= 2
                assert store.get(archive_id("claude", SID)) is not None
                assert store.get("masa:m1") is not None
            finally:
                idx.close()
        finally:
            store.close()
    finally:
        db.close()


def test_protokol_sinirlari_ve_ingest_dayaniklilik(tmp_path, monkeypatch):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        p.SohbetAraParams(query="x" * 1000)
    with pytest.raises(ValidationError):
        p.SohbetListParams(query="x" * 1000)
    with pytest.raises(ValidationError):
        p.SohbetGetParams(id="x" * 1000)
    with pytest.raises(ValidationError):
        p.SohbetExportParams(id="claude:x", out_dir="x" * 5000)
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "eski mesaj"}})
                     + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "yanıt"}]}}),
                     encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        # dosya ortası değişiklik + büyüme: baş/kuyruk hash'i restart tetikler
        data = f.read_text(encoding="utf-8").replace("eski mesaj", "yeni mesaj", 1)
        data += _l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "ek mesaj"}})
        f.write_text(data, encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            d = store.get(archive_id("claude", SID), 0, 100)
            texts = [m.text for m in d.messages]
            assert "yeni mesaj" in texts and "ek mesaj" in texts and "eski mesaj" not in texts
            raw = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?",
                                                        (archive_id("claude", SID),)).fetchone())[0])
            assert raw.read_bytes() == f.read_bytes()
        finally:
            store.close()
        # aşırı uzun satır RAM'i şişirmeden atlanır (MAX_LINE küçültülmüş)
        monkeypatch.setattr("masa_daemon.sohbet.ingest.MAX_LINE", 200)
        f2 = home / ".claude" / "projects" / "C--code-uzun" / f"{SID2}.jsonl"
        f2.parent.mkdir(parents=True, exist_ok=True)
        f2.write_text("z" * 5000 + "\n" + _l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "sağlam satır"}})
                      + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "yanıt"}]}}),
                      encoding="utf-8", newline="\n")
        st = _index(db, home, cfg)
        assert st.bad >= 1
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.search(p.SohbetAraParams(query="sağlam")).hits
        finally:
            store.close()
    finally:
        db.close()


def test_safe_component_ve_terms_of_ve_thread_kilidi(tmp_path, monkeypatch):
    from masa_daemon.sohbet.ingest import safe_component
    from masa_daemon.history.service import terms_of
    for bad in ("CON", "NUL", "PRN", "AUX", "COM1", "LPT9", "con.txt"):
        out = safe_component(bad)
        assert out != bad and out.split(".", 1)[0].upper() not in {"CON", "NUL", "PRN", "AUX", "COM1", "LPT9"}
    assert safe_component("a/b") != safe_component("a:b")
    assert len(safe_component("x" * 500)) <= 64
    assert terms_of("my_func_name") == ["my", "func", "name"]
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        db.with_conn(lambda c: c.execute("INSERT INTO archive_sessions(id, provider, title, source_kind) VALUES ('claude:s','claude','s','file')"), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO archive_messages(session_id, idx, role, kind, text, norm)"
                                         " VALUES ('claude:s',0,'user','text','my_func_name çağrısı','my_func_name çağrısı')"), write=True)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.search(p.SohbetAraParams(query="my_func_name")).hits
        finally:
            store.close()
        svc = SohbetService(db.path, cfg, lambda: {}, db.settings, home=tmp_path / "home", vault_name=VAULT)
        try:
            def boom(self):
                raise RuntimeError("start yok")
            monkeypatch.setattr("masa_daemon.sohbet.service.threading.Thread.start", boom)
            with pytest.raises(RuntimeError):
                svc.start_background()
            assert svc._run_lock.acquire(blocking=False) is True
            svc._run_lock.release()
            assert svc.indexing is False
        finally:
            svc.stop_sync()
            svc.store.close()
    finally:
        db.close()


def test_sync_masa_clamp_ve_mask(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        huge = "a" * 400_020 + " sk-abcdefgh12345678 son"
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns) VALUES (?,?,?,?,?,?)",
                                         ("m1", "custom", "", "C:\\code\\alfa", "Masa", 1)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES (?, 0, 1000, ?, '[]', '[]', 'yanıt bozuk', '')", ("m1", huge)), write=True)
        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        try:
            idx.sync_masa()
        finally:
            idx.close()
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            d = store.get("masa:m1", 0, 10)
            assert d is not None
            text = d.messages[0].text
            assert len(text) <= 400_100 and "abcdefgh12345678" not in text
            assert "bozuk" in d.messages[-1].text
        finally:
            store.close()
    finally:
        db.close()


def test_migration_0011_den_0012_ye(tmp_path):
    import shutil
    from masa_daemon.db.migrate import migrate
    mini = tmp_path / "eski_mig"
    mini.mkdir()
    for f in sorted(MIGRATIONS_DIR.glob("*.sql"))[:11]:
        shutil.copy2(f, mini / f.name)
    path = tmp_path / "eski.db"
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys=ON")
    assert migrate(con, mini, None) == 11
    con.execute("INSERT INTO notes(text, kind, status, source, created_at, updated_at) VALUES ('x','metin','acik','masa',1,1)")
    con.commit()
    newest = max(int(f.name[:4]) for f in MIGRATIONS_DIR.glob("*.sql"))
    assert migrate(con, MIGRATIONS_DIR, None) == newest
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"archive_sessions", "archive_messages", "archive_messages_fts", "archive_cursors"} <= tables
    assert con.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
    con.close()


def test_setup_sohbet_gizlilik_kancalari_aninda_siler(tmp_path):
    import asyncio
    from masa_daemon.sohbet.service import setup_sohbet
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        # ikinci görünür oturum (pencere kancası için)
        other_dir = tmp_path / "proje2"
        _write_claude_file(home / ".claude", SID2, str(other_dir), "pencere gizli", folder="C--proje2")
        handlers: dict = {}

        class Terms:
            on_hidden_session = lambda self, sid: None  # noqa: E731
            on_hidden_window = lambda self, cwd, since: None  # noqa: E731

        terms = Terms()
        app = SimpleNamespace(
            state=SimpleNamespace(config=cfg, db=db, terminals=terms,
                                  hub=SimpleNamespace(register=lambda n, f: handlers.__setitem__(n, f)),
                                  vault=SimpleNamespace(folders=lambda: {"alfa": Path("C:\\code\\alfa"), "p2": other_dir},
                                                        hidden_folders=lambda: (), hidden_projects=lambda: ())),
            router=SimpleNamespace(add_event_handler=lambda *_a: None))
        svc = setup_sohbet(app, home=home)
        try:
            assert svc.scan_now() is True
            sid = archive_id("claude", SID)
            raw = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (sid,)).fetchone())[0])
            assert svc.store.get(sid) is not None and raw.is_file()
            # on_hidden_session: DB + raw anında silinir, tombstone; yeniden taramada geri gelmez
            terms.on_hidden_session(SID)
            assert svc.store.get(sid) is None and not raw.exists()
            assert svc.store.search(p.SohbetAraParams(query="zemin")).hits == []
            svc.store.hide_session(SID)
            assert svc.scan_now() is True
            assert svc.store.get(sid) is None
            # on_hidden_window: cwd + zaman penceresiyle eşleşen arşiv oturumu silinir
            sid2 = archive_id("claude", SID2)
            row2 = db.with_conn(lambda c: c.execute("SELECT raw_path, started_at FROM archive_sessions WHERE id=?", (sid2,)).fetchone())
            assert row2 is not None and svc.store.get(sid2) is not None
            terms.on_hidden_window(str(other_dir), int(row2[1] or 0))
            assert svc.store.get(sid2) is None and not Path(row2[0]).exists()
            assert svc.store.search(p.SohbetAraParams(query="pencere")).hits == []
        finally:
            asyncio.run(svc.stop())
    finally:
        db.close()


def test_sir_maskeleme_fts_ve_export_sizmaz(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True)
        body = _l({"type": "user", "cwd": "C:\\code\\alfa", "message": {
            "content": 'MASA_TOKEN="secretvalue123" postgres://admin:' 'superpass@db/x sk_live_livekey123456'}})
        body += _l({"type": "assistant", "message": {"content": [{"type": "text",
            "text": 'DB_PASSWORD=\'hunter2_secret\' {"password": "my secret pass"}'}]}})
        f.write_text(body, encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        sid = archive_id("claude", SID)
        try:
            for secret in ("secretvalue123", "superpass", "livekey123456", "hunter2_secret", "my secret pass"):
                assert store.search(p.SohbetAraParams(query=secret)).hits == [], secret
            res = store.export(p.SohbetExportParams(id=sid, format="json", out_dir=str(tmp_path / "disa")))
            out = Path(res.path).read_text(encoding="utf-8")
            md = Path(store.export(p.SohbetExportParams(id=sid, format="markdown", out_dir=str(tmp_path / "disa"))).path).read_text(encoding="utf-8")
            for secret in ("secretvalue123", "superpass", "livekey123456", "hunter2_secret", "my secret pass"):
                assert secret not in out and secret not in md, secret
            assert json.loads(out)["messages"][0]["text"]
        finally:
            store.close()
    finally:
        db.close()


def test_okunamayan_arsiv_yarim_dosyayi_aktarildi_demez(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "merhaba"}}), encoding="utf-8", newline="\n")
    store = None
    try:
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        asil = store.conn

        class Bozuk:
            def execute(self, sql, *a):
                if "ORDER BY idx LIMIT" in sql:
                    raise sqlite3.OperationalError("disk I/O error")
                return asil.execute(sql, *a)

        store.conn = Bozuk()
        with pytest.raises(ControlError):
            store.export(p.SohbetExportParams(id=archive_id("claude", SID), out_dir=str(tmp_path / "disa")))
        store.conn = asil
        assert list((tmp_path / "disa").iterdir()) == []
    finally:
        if store is not None:
            store.close()
        db.close()


# --- Düzeltme turu 2 (Y1-Y9) regresyon testleri ---

def test_y1_restricted_gorunur_arsivi_silmez(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    proje = tmp_path / "masa"
    proje.mkdir()
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_claude_file(home / ".claude", SID, str(proje), "görünür istem", folder="C--masa")
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, project, title, turns)"
                                         " VALUES (?,?,?,?,?,?,?)", ("m1", "custom", "", str(proje), "masa", "Masa", 1)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES ('m1', 0, 1000, 'masa görünür istem', '[]', '[]', 'yanıt', '')"), write=True)
        # başka görünmeyen (fail-closed) oturum
        _write_claude_file(home / ".claude", SID2, "C:\\code\\alfa", "gizli kalan istem", folder="C--code-alfa")
        snap = lambda: SimpleNamespace(hidden_folders=(), hidden_projects=(), visible_folders={"masa": proje}, restricted=True)  # noqa: E731
        svc = SohbetService(db.path, cfg, lambda: {"masa": proje}, db.settings, home=home, vault_name=VAULT,
                            filter_snapshot=snap, restricted=True)
        try:
            assert svc.scan_now() is True
            assert svc.store.get(archive_id("claude", SID)) is not None
            assert svc.store.get("masa:m1") is not None
            assert svc.store.get(archive_id("claude", SID2)) is None
            raw = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?",
                                                        (archive_id("claude", SID),)).fetchone())[0])
            assert raw.is_file()
            # ikinci tarama da görünür oturumları silmemeli
            assert svc.scan_now() is True
            assert svc.store.get(archive_id("claude", SID)) is not None and raw.is_file()
            assert svc.durum().sessions == 2
        finally:
            svc.stop_sync()
            svc.store.close()
    finally:
        db.close()


def test_y2_sync_masa_sonradan_gizlenen_silinir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        for mid, hidden in (("m1", 0), ("m2", 0)):
            db.with_conn(lambda c, mid=mid, hidden=hidden: c.execute(
                "INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, hidden) VALUES (?,?,?,?,?,?,?)",
                (mid, "custom", "", "C:\\code\\alfa", f"Masa {mid}", 1, hidden)), write=True)
            db.with_conn(lambda c, mid=mid: c.execute(
                "INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                " VALUES (?, 0, 1000, ?, '[]', '[]', 'yanıt', '')", (mid, f"gizlenecek istem {mid}")), write=True)
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.get("masa:m1") is not None and store.get("masa:m2") is not None
            db.with_conn(lambda c: c.execute("UPDATE sessions SET hidden=1 WHERE id='m1'"), write=True)
            db.with_conn(lambda c: c.execute("INSERT OR IGNORE INTO hidden_marks(kind, id, ts) VALUES ('session','m2',1000)"), write=True)
            _index(db, home, cfg)
            assert store.get("masa:m1") is None and store.get("masa:m2") is None
            assert store.list_sessions(p.SohbetListParams()).sessions == []
            assert store.search(p.SohbetAraParams(query="gizlenecek")).hits == []
            assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_messages WHERE session_id IN ('masa:m1','masa:m2')").fetchone())[0] == 0
            row = db.with_conn(lambda c: c.execute("SELECT skip FROM archive_cursors WHERE source_key='tombstone:masa:m1'").fetchone())
            assert row is not None and row[0] == 1
        finally:
            store.close()
    finally:
        db.close()


def test_y3_unc_karma_egik_cizgi_reddi(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_all(home)
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports", vault_root=cfg.vault_root)
        sid = archive_id("claude", SID)
        try:
            for bad in (r"\/127.0.0.1\share\x", r"/\127.0.0.1\share\x", r"\/?\C:\Windows"):
                with pytest.raises(ControlError) as ei:
                    store.export(p.SohbetExportParams(id=sid, out_dir=bad))
                assert ei.value.code == "forbidden_path", bad
            assert not (tmp_path / "Windows").exists()
        finally:
            store.close()
    finally:
        db.close()


def test_y4_gelismis_sir_maskeleme_fts_export(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True)
        secrets = ["tool_escaped_pw_777", "tool_escaped_key_666", "bash_escaped_pw_555", "dXNlcjpwYXNz",
                   "tr_buyuk_i_sifre_999", "ic_tirnak_sifre_888", "quoted_gizli_token", "PGPBODY123", "uzun_gizli_parola"]
        long_pw = "a" * 700 + " uzun_gizli_parola"
        lines = [
            _l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "normal metin korunur"}}),
            _l({"type": "assistant", "timestamp": "2026-12-12T10:00:00Z", "message": {"content": [
                {"type": "tool_use", "name": "Write", "input": {
                    "content": "{\"password\": \"tool_escaped_pw_777\", \"api_key\": \"tool_escaped_key_666\"}",
                    "cmd": "DB_PASSWORD=\\\"bash_escaped_pw_555\\\"",
                    "headers": {"Authorization": "Basic dXNlcjpwYXNz"},
                }},
                {"type": "text", "text": (
                    "DB_ŞİFRE=tr_buyuk_i_sifre_999 "
                    '{"password": "my \\"ic_tirnak_sifre_888\\" x"} '
                    'Authorization: Token "quoted_gizli_token" '
                    "-----BEGIN PGP PRIVATE KEY BLOCK-----\nPGPBODY123\n-----END PGP PRIVATE KEY BLOCK----- "
                    f'{{"password": "{long_pw}"}}'
                )},
            ]}}),
        ]
        f.write_text("".join(lines), encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        sid = archive_id("claude", SID)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            d = store.get(sid, 0, 50)
            assert d is not None
            joined = json.dumps(d.model_dump(), ensure_ascii=False)
            for sec in secrets:
                assert sec not in joined, sec
            assert "normal metin korunur" in joined
            for sec in secrets:
                assert store.search(p.SohbetAraParams(query=sec)).hits == [], sec
            outs = [Path(store.export(p.SohbetExportParams(id=sid, format=fmt, out_dir=str(tmp_path / "disa"))).path).read_text(encoding="utf-8")
                    for fmt in ("json", "markdown")]
            for sec in secrets:
                assert all(sec not in o for o in outs), sec
        finally:
            store.close()
    finally:
        db.close()


def test_y5_codex_karantina_ve_e4_ham_silme_ve_durum(tmp_path):
    from masa_daemon.history.ingest import _claude_encode
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    proje = tmp_path / "proje-x"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        # Codex hidden_windows: cwd'den kodlanan klasör adıyla karantina
        xf = home / ".codex" / "sessions" / "2026" / "12" / "15" / f"rollout-2026-12-15T09-00-00-{CXID}.jsonl"
        xf.parent.mkdir(parents=True)
        xf.write_text(_codex_body().replace("C:\\\\code\\\\alfa", str(proje).replace("\\", "\\\\")), encoding="utf-8", newline="\n")
        db.with_conn(lambda c: c.execute("INSERT INTO hidden_windows(terminal_id, dir, since, until) VALUES (?,?,?,?)",
                                         ("tq", _claude_encode(str(proje)), 0.0, None)), write=True)
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.get(archive_id("codex", CXID)) is None
        finally:
            store.close()
        db.with_conn(lambda c: c.execute("DELETE FROM hidden_windows"), write=True)
        db.with_conn(lambda c: c.execute("DELETE FROM archive_cursors"), write=True)  # karantina skip'ini sıfırla
        # E4: arşivlendikten sonra gizli proje yapılan Codex oturumunun ham dosyası diskten silinir
        hidden: list[Path] = []
        svc = SohbetService(db.path, cfg, lambda: {"px": proje}, db.settings, home=home, vault_name=VAULT,
                            hidden_folders=lambda: hidden)
        try:
            assert svc.scan_now() is True
            sid = archive_id("codex", CXID)
            raw = Path(db.with_conn(lambda c: c.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (sid,)).fetchone())[0])
            assert svc.store.get(sid) is not None and raw.is_file()
            hidden.append(proje)
            assert svc.scan_now() is True
            assert svc.store.get(sid) is None and not raw.exists()
            assert svc.durum().sessions == 0
        finally:
            svc.stop_sync()
            svc.store.close()
    finally:
        db.close()


def test_y6_cwd_junction_ozel_ve_derin_enc_ozel(tmp_path):
    import subprocess
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    target = tmp_path / "dis" / "ozel"
    target.mkdir(parents=True)
    link = tmp_path / "dis" / "masum-link"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    assert link.exists() or r.returncode == 0
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _write_claude_file(home / ".claude", SID, str(link), "junction ozel istem", folder="C--dis-masum-link")
        # cwd'siz dosya, kodlanmış klasör adı <vault>-alt-ozel
        folder = f"C--{VAULT}-alt-ozel"
        f2 = home / ".claude" / "projects" / folder / f"{SID2}.jsonl"
        f2.parent.mkdir(parents=True)
        f2.write_text(_l({"type": "user", "message": {"content": "derin enc ozel istem"}}), encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            assert store.list_sessions(p.SohbetListParams()).sessions == []
            assert store.search(p.SohbetAraParams(query="ozel istem")).hits == []
        finally:
            store.close()
        assert not (db.path.parent / "archive" / "sessions").exists() or not any(
            (db.path.parent / "archive" / "sessions").rglob("*.jsonl"))
        from masa_daemon.history.ingest import is_private
        assert is_private(folder, VAULT)
    finally:
        db.close()


def test_y7_tek_dev_mesaj_kirpilir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    try:
        db.with_conn(lambda c: c.execute("INSERT INTO archive_sessions(id, provider, title, message_count, source_kind)"
                                         " VALUES ('claude:dev','claude','dev',1,'file')"), write=True)
        huge = "x" * 4_600_000
        db.with_conn(lambda c: c.execute("INSERT INTO archive_messages(session_id, idx, role, kind, text, norm)"
                                         " VALUES ('claude:dev',0,'assistant','text',?,'')", (huge,)), write=True)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            det = store.get("claude:dev", 0, 200)
            assert det is not None and det.truncated is True and det.more is False and len(det.messages) == 1
            data = json.dumps(det.model_dump(), ensure_ascii=False).encode("utf-8")
            assert len(data) <= 4 * 1024 * 1024
            assert "[kısaltıldı]" in det.messages[0].text
            small = store.get("claude:dev", 0, 200)
            assert small is not None and small.truncated is True
        finally:
            store.close()
    finally:
        db.close()


def test_y8_saklama_sonrasi_normal_tarama_geri_yazmaz(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db")
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns, started, ended)"
                                         " VALUES ('mold','custom','','C:\\\\code\\\\alfa','Eski Masa',1,1000,2000)"), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES ('mold',0,1000,'eski masa istemi','[]','[]','yanıt','')"), write=True)
        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        try:
            idx.run(cfg, home)
            store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
            try:
                assert store.get("opencode:ses_1") is not None and store.get("masa:mold") is not None
                removed = idx.cleanup(retention_days=1)
                assert removed >= 2
                assert store.get("opencode:ses_1") is None and store.get("masa:mold") is None
                # normal tarama saklama eşiğiyle birlikte eski oturumları geri yazmaz (yaz-sil döngüsü yok)
                idx.run(cfg, home, retention_days=1)
                assert store.get("opencode:ses_1") is None and store.get("masa:mold") is None
                # full=True + saklama kapalı geri getirebilir
                idx.run(cfg, home, full=True)
                assert store.get("opencode:ses_1") is not None and store.get("masa:mold") is not None
            finally:
                store.close()
        finally:
            idx.close()
    finally:
        db.close()


# --- Cerrahi düzeltme tur 3 (T3-1..T3-5) regresyon testleri ---

def test_t3_1_redact_redos_linear():
    import time
    for n in (20, 36, 60):
        for q in ('"', "'"):
            s = f"password={q}" + "\\" * n + "X"
            t0 = time.perf_counter()
            out = mask_secrets(s)
            dt = (time.perf_counter() - t0) * 1000
            assert dt < 50.0, (n, q, dt)
            assert isinstance(out, str)


def test_t3_2_sir_sizintisi_regresyonu_fts_export(tmp_path):
    # 1) küçük/karma harf + Türkçe env, çoklu ters eğik çizgili tırnak
    s = ('db_password=fts_lower_leak_111 app_api_key="fts_lower_key_222" '
         'db_sifre=lower_sifre_112 db_şifre=tr_lower_sifre_113 DB_PASSWORD=\\\\\\"multi_bs_114\\\\\\"')
    out = mask_secrets(s)
    for leak in ("fts_lower_leak_111", "fts_lower_key_222", "lower_sifre_112", "tr_lower_sifre_113", "multi_bs_114"):
        assert leak not in out, leak
    # 2) Authorization Digest response + Token/ApiKey
    digest = 'Authorization: Digest username="u", response="fts_digest_leak_333", nonce="n"'
    assert "fts_digest_leak_333" not in mask_secrets(digest)
    assert "digestkey_444" not in mask_secrets('Authorization: ApiKey "digestkey_444"')
    # 3) Claude metninde Digest, Codex JSON string arguments içinde Unicode kaçışlı DB_ŞİFRE
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": digest}})
                     + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "normal"}]}}),
                     encoding="utf-8", newline="\n")
        args_str = json.dumps({"cmd": "DB_\u015e\u0130FRE=codex_tr_201 DB_PASSWORD=\\\"codex_bs_202\\\""}, ensure_ascii=True)
        xf = home / ".codex" / "sessions" / "2026" / "12" / "15" / f"rollout-2026-12-15T09-00-00-{CXID}.jsonl"
        xf.parent.mkdir(parents=True)
        xf.write_text(
            _l({"timestamp": "2026-12-11T09:00:00Z", "type": "session_meta",
                "payload": {"id": CXID, "timestamp": "2026-12-11T09:00:00Z", "cwd": "C:\\code\\alfa"}})
            + _l({"timestamp": "2026-12-11T09:00:03Z", "type": "response_item",
                  "payload": {"type": "function_call", "name": "shell", "arguments": args_str, "call_id": "c1"}})
            + _l({"timestamp": "2026-12-11T09:00:05Z", "type": "response_item",
                  "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "bitti"}]}}),
            encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        try:
            csid = archive_id("codex", CXID)
            det = store.get(csid, 0, 50)
            assert det is not None
            dump = json.dumps(det.model_dump(), ensure_ascii=False)
            for leak in ("codex_tr_201", "codex_bs_202"):
                assert leak not in dump, leak
                assert store.search(p.SohbetAraParams(query=leak)).hits == []
            outs = [Path(store.export(p.SohbetExportParams(id=csid, format=fmt, out_dir=str(tmp_path / "disa"))).path).read_text(encoding="utf-8")
                    for fmt in ("json", "markdown")]
            clsid = archive_id("claude", SID)
            outs += [Path(store.export(p.SohbetExportParams(id=clsid, format=fmt, out_dir=str(tmp_path / "disa"))).path).read_text(encoding="utf-8")
                     for fmt in ("json", "markdown")]
            for leak in ("codex_tr_201", "codex_bs_202", "fts_digest_leak_333"):
                assert all(leak not in o for o in outs), leak
                assert store.search(p.SohbetAraParams(query=leak)).hits == []
        finally:
            store.close()
    finally:
        db.close()


def test_t3_3_escaped_json_mesru_alan_korunur(tmp_path):
    raw = r'{\"password\": \"s1\", \"important_user_field\": \"KEEP_ME_444\"}'
    masked = mask_secrets(raw)
    assert "KEEP_ME_444" in masked and "s1" not in masked
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        f = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": raw}})
                     + _l({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}),
                     encoding="utf-8", newline="\n")
        _index(db, home, cfg)
        store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
        sid = archive_id("claude", SID)
        try:
            det = store.get(sid, 0, 10)
            assert det is not None and "KEEP_ME_444" in det.messages[0].text and "s1" not in det.messages[0].text
            assert store.search(p.SohbetAraParams(query="KEEP_ME_444")).hits
            res = store.export(p.SohbetExportParams(id=sid, format="markdown", out_dir=str(tmp_path / "disa")))
            txt = Path(res.path).read_text(encoding="utf-8")
            assert "KEEP_ME_444" in txt and "s1" not in txt
        finally:
            store.close()
    finally:
        db.close()


def test_t3_4_e4_masa_db_db_fts_artigi_silinir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    proje = tmp_path / "proje-e4"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns) VALUES (?,?,?,?,?,?)",
                                         ("m_e4", "custom", "", str(proje), "E4 Masa", 1)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES ('m_e4', 0, 1000, 'e4 gizli masa metni', '[]', '[]', 'yanıt', '')"), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, cwd, title, turns) VALUES (?,?,?,?,?,?)",
                                         ("m_priv", "custom", "", "C:\\code\\alfa", "Ozel Masa", 1)), write=True)
        db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                         " VALUES ('m_priv', 0, 1000, 'ozel masa metni', '[]', '[]', 'yanıt', '')"), write=True)
        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        try:
            idx.sync_masa()
            store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
            try:
                assert store.get("masa:m_e4") is not None and store.get("masa:m_priv") is not None
            finally:
                store.close()
            # E4/gizli proje: satır + mesaj + FTS tamamen silinir (deleted=1 artığı kalmaz)
            idx2 = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT,
                                  is_hidden=lambda p, c, s: c == str(proje))
            try:
                idx2.sync_masa()
            finally:
                idx2.close()
            rows = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_sessions WHERE id='masa:m_e4'").fetchone())[0]
            msgs = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_messages WHERE session_id='masa:m_e4'").fetchone())[0]
            fts = db.with_conn(lambda c: c.execute(
                "SELECT COUNT(*) FROM archive_messages_fts JOIN archive_messages m ON m.id=archive_messages_fts.rowid"
                " WHERE archive_messages_fts MATCH '\"e4\"'").fetchone())[0]
            assert rows == 0 and msgs == 0 and fts == 0
            # özel cwd: silinir + tombstone eklenir
            db.with_conn(lambda c: c.execute("UPDATE sessions SET cwd='C:\\\\code\\\\ozel' WHERE id='m_priv'"), write=True)
            idx3 = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
            try:
                idx3.sync_masa()
            finally:
                idx3.close()
            rows = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_sessions WHERE id='masa:m_priv'").fetchone())[0]
            msgs = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM archive_messages WHERE session_id='masa:m_priv'").fetchone())[0]
            tomb = db.with_conn(lambda c: c.execute("SELECT skip FROM archive_cursors WHERE source_key='tombstone:masa:m_priv'").fetchone())
            assert rows == 0 and msgs == 0 and tomb is not None and tomb[0] == 1
        finally:
            idx.close()
    finally:
        db.close()


# --- Denetim tur 3 (T3-1..T3-3) açık bulgu PoC regresyon testleri ---

def test_denetim_t3_1_40000_ters_egik_cizgi_50ms_altinda():
    import time
    s = 'password="' + "\\" * 40_000 + "X"
    t0 = time.perf_counter()
    out = mask_secrets(s)
    dt = (time.perf_counter() - t0) * 1000
    assert dt < 50.0, dt
    assert isinstance(out, str)


def test_denetim_t3_2_a_b_iki_nokta_kacisli_deger_ve_unicode_codex():
    # a) ':' ayraçlı ve alt çizgili önekli sırlar
    for s, leak in (
        ('db_password: "colon_secret_888"', "colon_secret_888"),
        ("db_password: colon_plain_777", "colon_plain_777"),
    ):
        out = mask_secrets(s)
        assert leak not in out, (s, out)
    # b) kaçışsız anahtar + kaçışlı değer
    out = mask_secrets(r'password=\"escaped_val_555\"')
    assert "escaped_val_555" not in out, out
    # c) \uXXXX kaçışlı anahtar (doğrudan ve Codex kesik/geçersiz JSON + üst düzey JSON string)
    assert "direct_u_leak_666" not in mask_secrets(r"DB_\u015e\u0130FRE=direct_u_leak_666")
    trunc_arg = '{"cmd": "DB_\\u015e\\u0130FRE=codex_trunc_leak_999'
    str_arg = json.dumps('{"cmd": "DB_\\u015e\\u0130FRE=codex_str_leak_888"}')
    xp = CodexParser(VAULT, 0, None, event_messages=False)
    for arg in (trunc_arg, str_arg):
        xp.feed(_l({"timestamp": "2026-12-11T09:00:03Z", "type": "response_item",
                    "payload": {"type": "function_call", "name": "shell", "arguments": arg,
                                "call_id": "c1"}}).encode())
    calls = [m for m in xp.messages if m.kind == "tool_call"]
    assert len(calls) == 2
    assert "codex_trunc_leak_999" not in (calls[0].tool_input_json or "")
    assert "codex_str_leak_888" not in (calls[1].tool_input_json or "")


def test_denetim_t3_3_kacisli_tirnak_erken_kesmez():
    raw = r'{\"password\": \"abc\\\"def\", \"safe\": \"KEEP\"}'
    out = mask_secrets(raw)
    assert "abc" not in out and "def" not in out, out
    assert "KEEP" in out, out


def test_t3_1_tireli_zincir_redos_poc_perf():
    import time
    for s in (("a-" * 8000) + "zz", ("ab-" * 5333) + 'api-key="secret"'):
        t0 = time.perf_counter()
        out = mask_secrets(s)
        dt = (time.perf_counter() - t0) * 1000
        assert dt < 100.0, dt
        assert isinstance(out, str)
    # PoC 2 sonundaki anahtar hâlâ maskelenir
    assert "secret" not in mask_secrets(("ab-" * 5333) + 'api-key="secret"')


def test_opencode_gereksiz_oturumlar_ve_erken_durma_parse_etmez(tmp_path, monkeypatch):
    import time
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(), data_dir=tmp_path / "data", vault_root=tmp_path / "ornek-vault")
    try:
        oc_db = _opencode_db(home / ".local" / "share" / "opencode" / "opencode.db")
        con = sqlite3.connect(oc_db)
        try:
            # Eski (retention dışı) ve tombstoned oturumlar ekle
            now_ms = int(time.time() * 1000)
            con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("ses_tomb", "prj_1", "C:\\code\\alfa", "Tomb", "2.5.1", None, 0.0, 10, 10, "m", "b",
                         now_ms, now_ms))
            con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("ses_old", "prj_1", "C:\\code\\alfa", "Old", "2.5.1", None, 0.0, 10, 10, "m", "b",
                         1000, 2000))
            con.execute("INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ("ses_none", "prj_1", "C:\\code\\alfa", "NoUpd", "2.5.1", None, 0.0, 10, 10, "m", "b",
                         now_ms, None))
            for sid in ("ses_tomb", "ses_old", "ses_none"):
                con.execute("INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                            (f"m_{sid}", sid, "user", 1, now_ms, now_ms,
                             json.dumps({"time": {"created": now_ms}, "text": "selam"})))
            con.commit()
        finally:
            con.close()

        idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
        try:
            # İlk tarama: ses_1 ve ses_none arşivlenir; ses_ozel skip/tombstone olur
            idx.run(cfg, home)
            # ses_tomb'u tombstone olarak işaretle
            from masa_daemon.sohbet.ingest import tombstone
            idx.conn.execute("BEGIN IMMEDIATE")
            tombstone(idx.conn, "opencode:ses_tomb")
            idx.conn.execute("COMMIT")

            import masa_daemon.sohbet.ingest as ing_mod
            import masa_daemon.sohbet.adapters as adp_mod
            parse_calls: list[str] = []
            mask_calls = 0
            orig_parse = ing_mod.parse_opencode_session
            orig_mask = adp_mod.mask_secrets

            def spy_parse(row, messages, parts, vault_name):
                parse_calls.append(str(row.get("id")))
                return orig_parse(row, messages, parts, vault_name)

            def spy_mask(text):
                nonlocal mask_calls
                mask_calls += 1
                return orig_mask(text)

            monkeypatch.setattr(ing_mod, "parse_opencode_session", spy_parse)
            monkeypatch.setattr(adp_mod, "mask_secrets", spy_mask)

            # İkinci tarama (retention_days=1):
            # - ses_1 değişmedi -> parse edilmemeli
            # - ses_ozel gizli -> parse edilmemeli
            # - ses_tomb tombstoned -> parse edilmemeli
            # - ses_old retention dışı -> parse edilmemeli
            # - ses_none time_updated=None -> yeniden işlenmeli
            idx.run(cfg, home, retention_days=1)
            assert parse_calls == ["ses_none"], f"Beklenmeyen parse çağrıları: {parse_calls}"

            # prev.deleted=1 geri alma (full=False ile tekrar eklenir)
            idx.conn.execute("UPDATE archive_sessions SET deleted=1 WHERE id='opencode:ses_none'")
            parse_calls.clear()
            idx.ingest_opencode(oc_db, None, full=False)
            assert "ses_none" in parse_calls
            row_restored = idx.conn.execute("SELECT deleted FROM archive_sessions WHERE id='opencode:ses_none'").fetchone()
            assert row_restored is not None and row_restored[0] == 0

            # Erken durma (should_stop): ingest_opencode içinde durursa parse etmez ve ses_none silinmez
            parse_calls.clear()
            mask_calls = 0
            idx._should_stop = lambda: True
            idx.ingest_opencode(oc_db, None, full=True)
            assert parse_calls == [] and mask_calls == 0
            row_none = idx.conn.execute("SELECT deleted FROM archive_sessions WHERE id='opencode:ses_none'").fetchone()
            assert row_none is not None and row_none[0] == 0
        finally:
            idx.close()
    finally:
        db.close()



def test_mesajsiz_ek_satir_arsivdeki_oturumu_silmez(env):
    """Claude Code tur aralarında yalnız üst veri satırı (file-history-snapshot, system…) yazar; tarama tam o ana
    denk gelince arşivdeki bütün oturum ve ham kopyası siliniyordu."""
    db, home, cfg, tmp, _ = env
    cf, _xf = _write_all(home)
    _index(db, home, cfg)
    aid = archive_id("claude", SID)
    con = sqlite3.connect(tmp / "masa.db")
    say = "SELECT COUNT(*) FROM archive_messages WHERE session_id=?"
    once = con.execute(say, (aid,)).fetchone()[0]
    ham = Path(con.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (aid,)).fetchone()[0])
    assert once > 0 and ham.is_file()
    with open(cf, "a", encoding="utf-8", newline="\n") as f:
        f.write(_l({"type": "file-history-snapshot", "messageId": "m1", "snapshot": {}}))
    _index(db, home, cfg)
    assert con.execute(say, (aid,)).fetchone()[0] == once
    ham = Path(con.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (aid,)).fetchone()[0])
    assert ham.is_file() and ham.read_bytes() == cf.read_bytes()
    # sıradaki gerçek mesaj kaldığı sıradan devam eder
    with open(cf, "a", encoding="utf-8", newline="\n") as f:
        f.write(_l({"type": "user", "timestamp": "2026-12-10T10:05:00Z", "message": {"role": "user", "content": "devam"}}))
    _index(db, home, cfg)
    son = con.execute("SELECT idx, text FROM archive_messages WHERE session_id=? ORDER BY idx DESC LIMIT 1", (aid,)).fetchone()
    assert son == (once, "devam")
    con.close()


@pytest.mark.parametrize("bozuk", ["bos", "sifir_bayt"])
@pytest.mark.parametrize("full", [False, True])
def test_bosalan_kaynak_arsivdeki_oturumu_silmez(env, bozuk, full):
    """Elektrik kesintisi ya da dolu disk oturum dosyasını boş veya sıfır baytlı bırakabilir; arşiv tek nüshayı siliyordu."""
    db, home, cfg, tmp, _ = env
    cf, xf = _write_all(home)
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    say = "SELECT COUNT(*) FROM archive_messages WHERE session_id=?"
    kimlikler = (archive_id("claude", SID), f"codex:{CXID}")
    once = {a: con.execute(say, (a,)).fetchone()[0] for a in kimlikler}
    hamlar = {a: Path(con.execute("SELECT raw_path FROM archive_sessions WHERE id=?", (a,)).fetchone()[0]) for a in kimlikler}
    icerik = {a: hamlar[a].read_bytes() for a in kimlikler}
    for f in (cf, xf):
        f.write_bytes(b"" if bozuk == "bos" else b"\0" * f.stat().st_size)
    _index(db, home, cfg, full=full)
    _index(db, home, cfg)
    for a in kimlikler:
        assert once[a] > 0 and con.execute(say, (a,)).fetchone()[0] == once[a]
        assert hamlar[a].read_bytes() == icerik[a]
    con.close()


def test_silinen_hesabin_uzun_oturumunu_kisa_kopya_devralmaz(env):
    """Hesap değişiminde eski hesapta kalan kısa kopya, uzun olan silinince arşivdeki tam sohbetin üzerine yazıyordu."""
    db, home, cfg, tmp, _ = env
    cf, _xf = _write_all(home)
    kisa = home / ".claude-iki" / "projects" / cf.parent.name / cf.name
    kisa.parent.mkdir(parents=True)
    kisa.write_bytes(b"".join(cf.read_bytes().splitlines(keepends=True)[:1]))
    _index(db, home, cfg)
    aid = archive_id("claude", SID)
    con = sqlite3.connect(tmp / "masa.db")
    satir = "SELECT source_path, raw_path, message_count FROM archive_sessions WHERE id=?"
    once = con.execute(satir, (aid,)).fetchone()
    assert once[0] == str(cf) and once[2] > 1
    ham = Path(once[1]).read_bytes()
    cf.unlink()
    _index(db, home, cfg, full=True)
    assert con.execute(satir, (aid,)).fetchone() == once and Path(once[1]).read_bytes() == ham
    con.close()


def test_temizlikle_silinen_oturum_buyuyunce_butun_doner(env):
    db, home, cfg, tmp, _ = env
    cf, _xf = _write_all(home)
    _index(db, home, cfg)
    aid = archive_id("claude", SID)
    con = sqlite3.connect(tmp / "masa.db")
    say = "SELECT COUNT(*) FROM archive_messages WHERE session_id=?"
    once = con.execute(say, (aid,)).fetchone()[0]
    con.execute("DELETE FROM archive_messages WHERE session_id=?", (aid,))
    con.execute("DELETE FROM archive_sessions WHERE id=?", (aid,))
    con.commit()
    with open(cf, "a", encoding="utf-8", newline="\n") as f:
        f.write(_l({"type": "user", "timestamp": "2026-12-10T10:05:00Z", "message": {"role": "user", "content": "devam"}}))
    _index(db, home, cfg)
    assert con.execute(say, (aid,)).fetchone()[0] == once + 1
    con.close()


def test_eski_surum_imleci_bir_kez_bastan_okunur(env):
    """Eski sürümün mesajsız satırda sildiği oturum, kaynak dosya hiç değişmese de güncellemeden sonra geri gelir."""
    db, home, cfg, tmp, _ = env
    _write_all(home)
    _index(db, home, cfg)
    aid = archive_id("claude", SID)
    con = sqlite3.connect(tmp / "masa.db")
    con.execute("DELETE FROM archive_messages WHERE session_id=?", (aid,))
    con.execute("DELETE FROM archive_sessions WHERE id=?", (aid,))
    con.execute("UPDATE archive_cursors SET state_json='{}' WHERE session_id=?", (aid,))
    con.commit()
    assert _index(db, home, cfg).sessions == 1
    assert con.execute("SELECT message_count FROM archive_sessions WHERE id=?", (aid,)).fetchone()[0] == 6
    assert _index(db, home, cfg).sessions == 0  # ikinci taramada yeniden okunmaz
    con.close()


def test_claude_token_ayni_yanitin_satirlarinda_bir_kez_sayilir(env):
    db, home, cfg, tmp, _ = env

    def yanit(blok: dict, out: int) -> str:
        return _l({"type": "assistant", "requestId": "req_1", "timestamp": "2026-12-10T10:01:00Z", "message": {
            "id": "msg_1", "role": "assistant", "usage": {"input_tokens": 100, "output_tokens": out}, "content": [blok]}})

    govde = (_l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:00Z",
                 "message": {"role": "user", "content": "selam"}})
             + yanit({"type": "text", "text": "bakıyorum"}, 40))
    cf, _xf = _write_all(home, claude=govde)
    _index(db, home, cfg)
    with open(cf, "a", encoding="utf-8", newline="\n") as f:  # aynı yanıtın öteki blokları sonraki taramada gelir
        f.write(yanit({"type": "tool_use", "id": "t1", "name": "Read", "input": {}}, 40))
        f.write(yanit({"type": "tool_use", "id": "t2", "name": "Read", "input": {}}, 55))
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    got = con.execute("SELECT tokens_input, tokens_output FROM archive_sessions WHERE id=?",
                      (archive_id("claude", SID),)).fetchone()
    con.close()
    assert got == (100, 55)


def test_codex_ortam_bloklari_mesaj_degil():
    ps = CodexParser(VAULT)
    for metin in ("# AGENTS.md instructions for C:\\code\\alfa\n\n<INSTRUCTIONS>kurallar</INSTRUCTIONS>",
                  "<environment_context>\n  <cwd>C:\\code\\alfa</cwd>\n</environment_context>", "Gerçek istem"):
        ps.feed(_l({"timestamp": "2026-12-11T09:00:01Z", "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": metin}]}}).encode())
    assert [m.text for m in ps.messages] == ["Gerçek istem"]


def test_masa_kopyasi_yinelenmez_ve_degismeyen_yeniden_yazilmaz(env):
    db, home, cfg, tmp, _ = env
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, title, turns) VALUES (?,?,?,?,?)",
                                     (SID, "claude", "", "Zemin", 1)), write=True)
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, transcript_path) VALUES ('bos', '')"), write=True)
    db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                     " VALUES (?,?,?,?,?,?,?,?)", (SID, 0, 1000, "Istem", "[]", "[]", "Yanıt", "")), write=True)
    con = sqlite3.connect(tmp / "masa.db")

    def ids() -> list[str]:
        return sorted(r[0] for r in con.execute("SELECT id FROM archive_sessions WHERE hidden=0"))

    assert _index(db, home, cfg).masa == 1
    assert ids() == [f"masa:{SID}"]  # turu olmayan "bos" oturum listelenmez
    assert _index(db, home, cfg).masa == 0  # değişmedi: silip yeniden yazılmaz
    _write_all(home, codex="")
    _index(db, home, cfg)
    assert ids() == [archive_id("claude", SID)]  # aynı sohbet iki kez görünmez
    con.close()


def test_codex_ilk_satiri_yazilmadan_taranirsa_kimlik_dogru_kalir(env):
    """Codex dosyayı açıp session_meta satırını sonra yazar; tarama araya girerse oturum yanlış kimlikle kalıyordu."""
    db, home, cfg, tmp, _ = env
    govde = _codex_body()
    _cf, xf = _write_all(home, codex="")
    _index(db, home, cfg)
    xf.write_text(govde[:40], encoding="utf-8", newline="\n")  # yarım ilk satır
    _index(db, home, cfg)
    xf.write_text(govde, encoding="utf-8", newline="\n")
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    assert [r[0] for r in con.execute("SELECT id FROM archive_sessions WHERE provider='codex'")] == [f"codex:{CXID}"]
    con.close()


def test_codex_arsive_tasinan_oturumun_eski_ham_kopyasi_kalmaz(env):
    """Codex oturumu `archived_sessions`e taşıyınca eski ham kopya sahipsiz kalıyordu; sohbet silinse de diskte duruyordu."""
    db, home, cfg, tmp, _ = env
    _cf, xf = _write_all(home)
    _index(db, home, cfg)
    arsiv = db.path.parent / "archive"
    assert len(list(arsiv.rglob(f"*{CXID}*.jsonl"))) == 1
    yeni = home / ".codex" / "archived_sessions" / xf.name
    yeni.parent.mkdir(parents=True)
    xf.rename(yeni)
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    [(raw, kaynak)] = con.execute("SELECT raw_path, source_path FROM archive_sessions WHERE id=?", (f"codex:{CXID}",)).fetchall()
    con.close()
    assert Path(kaynak).parent.name == "archived_sessions"
    assert [str(x) for x in arsiv.rglob(f"*{CXID}*.jsonl")] == [raw]


def test_codex_catal_oturum_ust_oturumu_ezmez(env):
    db, home, cfg, tmp, _ = env
    _write_all(home)
    fork = "77777777-2222-3333-4444-555555555555"
    meta = _l({"timestamp": "2026-12-12T09:00:00Z", "type": "session_meta", "payload": {"id": fork, "cwd": "C:\\code\\alfa"}})
    yeni = _l({"timestamp": "2026-12-12T09:01:00Z", "type": "response_item", "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": "çatal istemi"}]}})
    p2 = home / ".codex" / "sessions" / "2026" / "12" / "15" / f"rollout-2026-12-16T09-00-00-{fork}.jsonl"
    p2.write_text(meta + _codex_body() + yeni, encoding="utf-8", newline="\n")
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    got = dict(con.execute("SELECT id, message_count FROM archive_sessions WHERE provider='codex'"))
    con.close()
    assert got[f"codex:{CXID}"] + 1 == got[f"codex:{fork}"]


def test_maliyet_tahmini_onbellek_okumasini_tam_fiyattan_saymaz(env):
    """Girişin çoğu önbellekten okunur (~%10 fiyat); hepsi tam fiyattan sayılınca tahmin birkaç kat şişiyordu."""
    db, home, cfg, tmp, _ = env

    def yanit(n: int) -> str:
        return _l({"type": "assistant", "requestId": f"req_{n}", "timestamp": f"2026-12-10T10:0{n}:00Z", "message": {
            "id": f"m{n}", "role": "assistant", "content": [{"type": "text", "text": f"yanit {n}"}],
            "usage": {"input_tokens": 1000, "cache_creation_input_tokens": 2000,
                      "cache_read_input_tokens": 100_000, "output_tokens": 500}}})

    ilk = _l({"type": "user", "timestamp": "2026-12-10T10:00:00Z", "cwd": "C:\\code\\alfa",
              "message": {"role": "user", "content": "soru"}})
    cf, _xf = _write_all(home, claude=ilk + yanit(1))
    _index(db, home, cfg)
    with cf.open("a", encoding="utf-8", newline="\n") as f:
        f.write(yanit(2))  # artımlı tarama da aynı ağırlığı kullanır
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    tin, cost = con.execute("SELECT tokens_input, cost_estimate FROM archive_sessions WHERE provider='claude'").fetchone()
    cx = con.execute("SELECT cost_estimate FROM archive_sessions WHERE provider='codex'").fetchone()[0]
    con.close()
    assert tin == 206_000
    assert cost == pytest.approx(2 * ((1000 + 2500 + 10_000) * 3 + 500 * 15) / 1_000_000)
    assert cx == pytest.approx(((500 - 90) * 2.5 + 120 * 10) / 1_000_000)


def test_silinen_sohbet_masa_kopyasi_olarak_geri_gelmez(env):
    db, home, cfg, tmp, _ = env
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, title, turns) VALUES (?,?,?,?,?)",
                                     (SID, "claude", "", "Zemin", 1)), write=True)
    db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                     " VALUES (?,?,?,?,?,?,?,?)", (SID, 0, 1000, "Istem", "[]", "[]", "Yanıt", "")), write=True)
    _write_all(home, codex="")
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp / "exports")
    try:
        assert store.delete(archive_id("claude", SID)) is True
        _index(db, home, cfg)
        assert [s.id for s in store.list_sessions(p.SohbetListParams()).sessions] == []
    finally:
        store.close()


def test_boyut_siniriyla_temizlenen_sohbet_kisa_kopya_olarak_donmez(env):
    """Temizlenen sohbetin yerine sonraki taramada Masa'nın kısa kopyası geliyordu: liste yer açmış gibi görünmüyordu."""
    db, home, cfg, tmp, _ = env
    db.with_conn(lambda c: c.execute("INSERT INTO sessions(id, provider, transcript_path, title, turns) VALUES (?,?,?,?,?)",
                                     (SID, "claude", "", "Zemin", 1)), write=True)
    db.with_conn(lambda c: c.execute("INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                                     " VALUES (?,?,?,?,?,?,?,?)", (SID, 0, 1000, "Istem", "[]", "[]", "Yanıt", "")), write=True)
    _write_all(home, codex="")
    _index(db, home, cfg)
    idx = ArchiveIndexer(db.path, db.path.parent / "archive", lambda c: None, VAULT)
    try:
        assert idx.cleanup(max_bytes=1) == 1
    finally:
        idx.close()
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp / "exports")
    try:
        _index(db, home, cfg)
        assert [s.id for s in store.list_sessions(p.SohbetListParams()).sessions] == []
        _index(db, home, cfg, full=True)  # elle istenen tam tarama kaynağından geri getirir
        assert [s.id for s in store.list_sessions(p.SohbetListParams()).sessions] == [archive_id("claude", SID)]
    finally:
        store.close()


def test_geri_gelen_kaynak_dosya_silinmis_gorunmez(env):
    db, home, cfg, tmp, _ = env
    dosyalar = _write_all(home)
    _index(db, home, cfg)
    con = sqlite3.connect(tmp / "masa.db")
    durum = "SELECT id, deleted, message_count FROM archive_sessions ORDER BY id"
    once = con.execute(durum).fetchall()
    assert len(once) == 2 and all(r[1] == 0 for r in once)
    for f in dosyalar:
        f.rename(tmp / f.name)
    _index(db, home, cfg)
    assert [r[1] for r in con.execute(durum)] == [1, 1]
    for f in dosyalar:  # aynı boyut ve zamanla geri konur
        (tmp / f.name).rename(f)
    _index(db, home, cfg)
    assert con.execute(durum).fetchall() == once
    assert _index(db, home, cfg).sessions == 0  # her taramada yeniden okunmaz
    con.close()


def test_arama_basligi_da_bulur(env):
    db, home, cfg, tmp, _ = env
    _write_all(home)
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp / "exports")
    try:
        # "Zemin testi" yalnız başlıkta geçer; hiçbir mesajda iki sözcük birden yok
        r = store.search(p.SohbetAraParams(query="zemin testi"))
        assert [(h.session_id, h.idx) for h in r.hits] == [(archive_id("claude", SID), 0)] and r.more is False
        assert any(x.hit for x in r.hits[0].snippet)
        assert store.search(p.SohbetAraParams(query="zemin testi", offset=1)).hits == []
        assert store.search(p.SohbetAraParams(query="zemin testi", provider="codex")).hits == []
        # mesajı da eşleşen oturum başlık yüzünden ikinci kez gelmez
        assert [h.idx for h in store.search(p.SohbetAraParams(query="zemin")).hits] == [0]
    finally:
        store.close()


def test_tek_oturum_okuma(env):
    """Açık sohbet görünümü: yalnız istenen oturumun dosyası okunur; bilinmeyen, silinen ve arşivi kapalı oturumda okunmaz."""
    db, home, cfg, _tmp, _vault = env
    _write_all(home)
    svc = SohbetService(db.path, cfg, lambda: {"alfa": Path("C:\\code\\alfa")}, db.settings, home=home,
                        interval=3600, first_delay=3600, vault_name=VAULT)
    try:
        assert svc.scan_session("claude:yok").read is False
        assert svc.scan_now() is True
        rows = db.with_conn(lambda c: c.execute(
            "SELECT id, source_path, message_count FROM archive_sessions WHERE provider='claude' AND message_count>0").fetchall())
        sid, src, _n = rows[0]
        before = svc.store.get(sid).total
        others = {r[0]: svc.store.get(r[0]).total for r in rows[1:]}
        line = json.dumps({"type": "assistant", "timestamp": "2026-12-28T05:00:00Z",
                           "message": {"role": "assistant", "content": [{"type": "text", "text": "canlı satır"}]}}, ensure_ascii=False)
        for r in rows:
            with Path(r[1]).open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        got = svc.scan_session(sid)
        assert got.read is True and got.started is False and got.already_running is False
        assert svc.store.get(sid).total == before + 1
        assert svc.store.get(sid, offset=before).messages[0].text == "canlı satır"
        assert {k: svc.store.get(k).total for k in others} == others
        # aynı satır ikinci kez eklenmez; tam tarama sürerken beklenmez
        svc.scan_session(sid)
        assert svc.store.get(sid).total == before + 1
        assert svc._run_lock.acquire(blocking=False)
        try:
            assert svc.scan_session(sid).already_running is True
        finally:
            svc._run_lock.release()
        # silinen oturum dosyası uzasa da geri gelmez
        assert svc.store.delete(sid) is True
        with Path(src).open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        assert svc.scan_session(sid).read is False
        assert svc.store.get(sid) is None
    finally:
        svc.stop_sync()
        svc.store.close()


def test_arac_sonucu_cagrisiyla_eslenir_taramalar_arasinda_da(env):
    """Paralel çağrıların sonuçları başka sırayla yazılabilir; sonuç satırı ait olduğu çağrının sırasını taşır."""
    db, home, cfg, tmp_path, _vault = env
    cf = home / ".claude" / "projects" / "C--code-alfa" / f"{SID}.jsonl"

    def cagri(cid: str) -> dict:
        return {"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": cid}}

    def sonuc(cid: str | None) -> str:
        return _l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:02Z", "message": {"content": [
            {"type": "tool_result", "content": f"çıktı {cid}", **({"tool_use_id": cid} if cid else {})}]}})

    cf.write_text(_l({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:00Z", "message": {"content": "istem"}})
                  + _l({"type": "assistant", "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:01Z",
                        "message": {"content": [cagri("a"), cagri("b"), cagri("c")]}})
                  + sonuc("b"), encoding="utf-8", newline="\n")
    _index(db, home, cfg)
    with open(cf, "a", encoding="utf-8", newline="\n") as f:  # çağrılar önceki taramada okunmuştu
        f.write(sonuc("a") + sonuc("bilinmeyen") + sonuc(None))
    _index(db, home, cfg)
    store = ArchiveStore(db.path, db.path.parent / "archive", tmp_path / "exports")
    try:
        d = store.get(archive_id("claude", SID), 0, 100)
        assert [(m.tool_output_text, m.tool_input_json) for m in d.messages if m.kind == "tool_result"] == [
            ("çıktı b", '{"call": 2}'), ("çıktı a", '{"call": 1}'), ("çıktı bilinmeyen", None), ("çıktı None", None)]
    finally:
        store.close()


def test_codex_sonucu_cagrisiyla_eslenir():
    ps = CodexParser(VAULT)
    for govde in ({"type": "function_call", "name": "exec_command", "arguments": '{"cmd": "x"}', "call_id": "1"},
                  {"type": "custom_tool_call", "name": "apply_patch", "input": "*** Begin Patch", "call_id": "2"},
                  {"type": "custom_tool_call_output", "call_id": "2", "output": "tamam"},
                  {"type": "function_call_output", "call_id": "1", "output": "x"}):
        ps.feed(_l({"timestamp": "2026-12-11T09:00:01Z", "type": "response_item", "payload": govde}).encode())
    assert [m.tool_input_json for m in ps.messages[2:]] == ['{"call": 1}', '{"call": 0}']
    assert ps.acik_durumu() == {}
