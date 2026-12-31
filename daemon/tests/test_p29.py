"""P29: oturum geçmişi dizini ve tam metin arama."""

import json
import sqlite3
import time
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root, fold, is_private
from masa_daemon.history.service import HistoryStore, claude_roots, fts_query, project_matcher, snippet, terms_of

SID = "11111111-2222-3333-4444-555555555555"
SID2 = "66666666-2222-3333-4444-555555555555"


def _l(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def user(text: str, cwd: str = "C:\\code\\alfa", ts: str = "2026-11-17T10:00:00Z") -> str:
    return _l({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"role": "user", "content": text}})


def tool_result(cwd: str = "C:\\code\\alfa") -> str:
    return _l({"type": "user", "cwd": cwd, "message": {"content": [{"type": "tool_result", "content": "çıktı"}]}})


def assistant(text: str = "", tools: list[tuple[str, dict]] | None = None, side: bool = False) -> str:
    content = [{"type": "text", "text": text}] if text else []
    content += [{"type": "tool_use", "id": f"tu{i}", "name": n, "input": inp} for i, (n, inp) in enumerate(tools or [])]
    return _l({"type": "assistant", "isSidechain": side, "timestamp": "2026-11-17T10:01:00Z",
               "message": {"content": content, "usage": {"input_tokens": 10, "cache_read_input_tokens": 990}}})


@pytest.fixture
def db(tmp_path: Path):
    d = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    yield d
    d.close()


def _session_file(cfg_dir: Path, sid: str, body: str, folder: str = "C--code-alfa") -> Path:
    f = cfg_dir / "projects" / folder / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8", newline="\n")
    return f


VAULT = "ornek-vault"  # sahte test vault adı (kodda sabit değil; Indexer yapılandırmadan alır)


def _index(db: Database, roots: list[Root], project_of=lambda c: "alfa" if "alfa" in c else None) -> Indexer:
    idx = Indexer(db.path, project_of, vault_name=VAULT)
    idx.run(roots)
    idx.close()
    return idx


def _search(db: Database, q: str, **kw) -> p.HistorySearchResult:
    st = HistoryStore(db.path)
    try:
        return st.search(p.HistorySearchParams(query=q, **kw))
    finally:
        st.close()


def test_fold_turkce():
    assert fold("ISLAK") == fold("ıslak") == fold("islak") == "islak"
    assert fold("İstanbul") == "istanbul"
    assert terms_of("Şeker ÇİÇEK") == ["seker", "cicek"]


def test_tur_cikarimi_ve_artimli(db, tmp_path):
    cfg = tmp_path / "c1"
    body = (user("Islak zemin testini yaz") + assistant("Tamam. Önce dosyaya bakıyorum.", [("Read", {"file_path": "a.py"})])
            + tool_result() + assistant("Test eklendi. Ayrıntı şu.", [("Edit", {"file_path": "b.py"})]))
    f = _session_file(cfg, SID, body)
    _index(db, [Root(cfg, "hesap1")])
    st = HistoryStore(db.path)
    d = st.session(SID)
    assert d is not None and d.session.turns == 1 and d.session.project == "alfa" and d.session.account == "hesap1"
    t = d.turns[0]
    assert t.prompt == "Islak zemin testini yaz" and t.tools == ["Read", "Edit"] and t.files == ["a.py", "b.py"]
    assert t.reply_head == "Test eklendi."
    assert d.session.last_ctx_tokens == 1000
    # artımlı: yeni tur + yarım son satır
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(user("ikinci istem") + assistant("İkinci yanıt.") + '{"type": "user", "mess')
    _index(db, [Root(cfg, "hesap1")])
    d = st.session(SID)
    assert [x.prompt for x in d.turns] == ["Islak zemin testini yaz", "ikinci istem"]
    with open(f, "a", encoding="utf-8", newline="\n") as fh:  # yarım satır tamamlanır
        fh.write('age": {"content": "üçüncü"}}\n')
    _index(db, [Root(cfg, "hesap1")])
    assert [x.prompt for x in st.session(SID).turns][-1] == "üçüncü"
    st.close()


def test_turkce_arama_esdegerligi(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("Islak zemin uyarısı") + assistant("Şekerli çözüm."))
    _index(db, [Root(cfg, None)])
    for q in ("ıslak", "ISLAK", "islak", "Islak", "isla", "sekerli", "ŞEKERLİ"):
        assert len(_search(db, q).hits) == 1, q
    hit = _search(db, "ıslak").hits[0]
    assert any(s.hit and s.text == "Islak" for s in hit.snippet)


def test_bozuk_ve_bilinmeyen_satir(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, "{bozuk\n" + _l({"type": "yeni-tur", "x": 1}) + "[]\n" + user("sağlam istem")
                  + assistant("Yanıt."))
    idx = _index(db, [Root(cfg, None)])
    assert idx.stats.bad == 2 and idx.stats.unknown == 1
    assert len(_search(db, "sağlam").hits) == 1


def test_dokum_kesilip_yeniden_yazilirsa(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, user("eski konu elma") + assistant("Eski."))
    _index(db, [Root(cfg, None)])
    assert len(_search(db, "elma").hits) == 1
    # baştan yeniden yazıldı, daha uzun
    time.sleep(0.02)
    f.write_text(user("yeni konu armut") + assistant("Yeni.") + user("devam armut iki") + assistant("Tamam."),
                 encoding="utf-8", newline="\n")
    _index(db, [Root(cfg, None)])
    assert _search(db, "elma").hits == []
    assert len(_search(db, "armut").hits) == 2
    # kısaldı
    time.sleep(0.02)
    f.write_text(user("kısa kiraz") + assistant("K."), encoding="utf-8", newline="\n")
    _index(db, [Root(cfg, None)])
    assert _search(db, "armut").hits == [] and len(_search(db, "kiraz").hits) == 1


def test_ozel_sizintisi_yok(db, tmp_path):
    cfg = tmp_path / "c1"
    ozel = "C:\\Users\\kullanici\\Documents\\ornek-vault\\ozel\\saglik"
    _session_file(cfg, SID, user("gizlisirkelime", cwd=ozel) + assistant("Yanıt."), folder="C--kullanici-ornek-vault-ozel")
    _session_file(cfg, SID2, user("normal") + user("sonra gizlisirkelime2", cwd=ozel), folder="C--code-alfa")
    _index(db, [Root(cfg, None)])
    assert _search(db, "gizlisirkelime").hits == [] and _search(db, "gizlisirkelime2").hits == []
    n = db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM turns WHERE norm LIKE '%gizli%'").fetchone()[0])
    assert n == 0
    assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]) == 0
    assert is_private("C:/Users/kullanici/ornek-vault/ozel", VAULT) and not is_private("C:/ornek-vault/ozellik", VAULT)


def test_ozel_sonradan_gelirse_yazilmis_turlar_silinir(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, user("ilk bölüm portakal"))
    _index(db, [Root(cfg, None)])
    assert len(_search(db, "portakal").hits) == 1
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(user("şimdi ozel", cwd="D:\\ornek-vault\\ozel"))
    _index(db, [Root(cfg, None)])
    assert _search(db, "portakal").hits == []


def test_gizli_bayrakli_oturum_yazilmaz(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, user("muz"))
    _index(db, [Root(cfg, None)])
    db.with_conn(lambda c: c.execute("UPDATE sessions SET hidden=1 WHERE id=?", (SID,)), write=True)
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(user("muz iki"))
    _index(db, [Root(cfg, None)])
    assert _search(db, "muz").hits == []
    assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM turns").fetchone()[0]) == 0


def test_ayni_oturum_iki_hesapta_tek_kayit(db, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    base = user("karpuz konusu") + assistant("Bir.")
    _session_file(a, SID, base)
    _session_file(b, SID, base + user("karpuz devam b hesabında") + assistant("İki."))  # P26 kopyası + devam
    _index(db, [Root(a, "A"), Root(b, "B")])
    rows = db.with_conn(lambda c: c.execute("SELECT id, account, turns FROM sessions").fetchall())
    assert rows == [(SID, "B", 2)]
    assert len(_search(db, "karpuz").hits) == 2  # tur başına, çift değil
    _index(db, [Root(a, "A"), Root(b, "B")])  # tekrar tarama değişiklik yapmaz
    assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM turns").fetchone()[0]) == 2


@pytest.mark.parametrize("q", ['"', '""', 'a"b', "NEAR(a b)", "*", "a*", "AND", "OR x", "norm:x", "x -y", "(", "^a",
                               "'; DROP TABLE turns; --", "\\", "{}", "ş:ç"])
def test_fts_enjeksiyonu_guvenli(db, tmp_path, q):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("near and or norm drop table"))
    _index(db, [Root(cfg, None)])
    res = _search(db, q)  # hata fırlatmaz
    assert isinstance(res.hits, list)
    assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM turns").fetchone()[0]) == 1
    for t in terms_of(q):
        assert '"' not in t and "*" not in t


def test_bos_sorgu_ve_suzgecler(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("ortak kelime", ts="2026-01-01T00:00:00Z"))
    _session_file(cfg, SID2, user("ortak kelime", cwd="C:\\code\\beta", ts="2026-11-01T00:00:00Z"), folder="C--code-beta")
    _index(db, [Root(cfg, None)])
    assert _search(db, "   ").hits == []
    assert len(_search(db, "ortak").hits) == 2
    assert [h.session_id for h in _search(db, "ortak", project="alfa").hits] == [SID]
    since = 1_760_000_000_000  # 2025 sonu
    assert len(_search(db, "ortak", since=since).hits) == 2
    assert [h.session_id for h in _search(db, "ortak", since=1_780_000_000_000).hits] == [SID2]
    assert _search(db, "ortak", provider="codex").hits == []
    page = _search(db, "ortak", limit=1)
    assert len(page.hits) == 1 and page.more


def test_alt_ajan_dokumu_oturum_sayilmaz(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("ana"))
    sub = cfg / "projects" / "C--code-alfa" / SID / "subagents" / f"{SID2}.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text(user("altajan"), encoding="utf-8")
    _index(db, [Root(cfg, None)])
    assert _search(db, "altajan").hits == []


def test_snippet_vurgu():
    parts = snippet("Bu bir İSLAK zemin örneğidir", ["islak"])
    assert [x.text for x in parts if x.hit] == ["İSLAK"]
    assert "".join(x.text for x in parts) == "Bu bir İSLAK zemin örneğidir"


def test_proje_eslesme_en_uzun_onek(tmp_path):
    m = project_matcher(lambda: {"a": Path("C:/code/masa"), "b": Path("C:/code/masa/.claude/worktrees/p29")})
    assert m("C:\\code\\masa\\ui") == "a"
    assert m("C:\\code\\masa\\.claude\\worktrees\\p29\\ui") == "b"
    assert m("C:\\code\\masalar") is None


def test_hesap_kokleri(tmp_path):
    from masa_daemon.config import AccountConfig
    cfg = type("C", (), {"accounts": (AccountConfig("ana", "Ana", "claude", {}),
                                      AccountConfig("h2", "H2", "claude", {"CLAUDE_CONFIG_DIR": str(tmp_path / "h2")}),
                                      AccountConfig("cx", "Cx", "codex", {}))})()
    roots = claude_roots(cfg, home=tmp_path)
    assert Root(tmp_path / "h2", "h2") in roots and Root(tmp_path / ".claude", "ana") in roots and len(roots) == 2


def test_bin_oturum_dizin_ve_hiz(db, tmp_path):
    cfg = tmp_path / "c1"
    words = ["elma", "armut", "kiraz", "ıslak", "zemin", "proje", "terminal", "hesap", "dizin", "arama"]
    for i in range(1000):
        sid = f"{i:08d}-2222-3333-4444-555555555555"
        body = "".join(user(f"istem {i} {words[i % 10]} {words[(i * 7) % 10]} ayrıntı metni") +
                       assistant(f"Yanıt {i} tamam.", [("Edit", {"file_path": f"f{i}.py"})]) for _ in range(5))
        _session_file(cfg, sid, body, folder=f"C--code-p{i % 20}")
    t0 = time.perf_counter()
    _index(db, [Root(cfg, None)])
    first = time.perf_counter() - t0
    assert first < 60, first
    assert db.with_conn(lambda c: c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]) == 1000
    t0 = time.perf_counter()
    res = _search(db, "ISLAK armut")
    took = time.perf_counter() - t0
    assert res.hits and took < 1.0, took
    t0 = time.perf_counter()
    _index(db, [Root(cfg, None)])  # değişiklik yok: hızlı
    assert time.perf_counter() - t0 < 10


def test_dev_jsonl(db, tmp_path):
    cfg = tmp_path / "c1"
    big = "x" * (9 * 1024 * 1024)
    _session_file(cfg, SID, user("önce") + _l({"type": "user", "message": {"content": big}}) + user("sonra dev"))
    idx = _index(db, [Root(cfg, None)])
    assert idx.stats.bad == 1
    assert len(_search(db, "dev").hits) == 1


def test_history_continue_dogru_hesapta_resume(db, tmp_path):
    import asyncio
    from types import SimpleNamespace

    from masa_daemon.config import AccountConfig
    from masa_daemon.history.service import setup_history
    from masa_daemon.ws_control import ControlError

    h2 = tmp_path / "h2"
    proj = tmp_path / "code" / "alfa"
    proj.mkdir(parents=True)
    _session_file(h2, SID, user("devam edilecek konu", cwd=str(proj / "alt")), folder="C--baska")
    handlers: dict = {}
    opened: list = []

    class Terms:
        terminals: dict = {}

        def list_worktrees(self, _root):
            return []

        async def _cwd(self, project, _wt):
            assert project == "alfa"
            return proj

        async def open_restored(self, item, sid):
            opened.append((item, sid))
            return "TERM"

    acc = AccountConfig("h2", "Hesap 2", "claude", {"CLAUDE_CONFIG_DIR": str(h2)})
    app = SimpleNamespace(
        state=SimpleNamespace(config=SimpleNamespace(accounts=(acc,), vault_root=Path("x/ornek-vault")), db=db, terminals=Terms(),
                              vault=SimpleNamespace(folders=lambda: {"alfa": proj}, hidden_folders=lambda: ()),
                              hub=SimpleNamespace(register=lambda n, f: handlers.__setitem__(n, f))),
        router=SimpleNamespace(add_event_handler=lambda *_a: None))
    svc = setup_history(app, home=tmp_path)
    svc.scan_process()  # gerçek alt süreç (düşük öncelik)
    res = asyncio.run(handlers["history.search"](p.HistorySearchParams(query="KONU")))
    assert res.hits and res.hits[0].account == "h2" and res.hits[0].project == "alfa"
    lst = asyncio.run(handlers["history.sessions"](p.HistorySessionsParams(project="alfa")))
    assert [s.id for s in lst.sessions] == [SID]
    assert asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID))) == "TERM"
    item, sid = opened[0]
    assert sid == SID and item.account_id == "h2" and item.project_id == "alfa" and item.resume
    from masa_daemon.account_info import project_dir_name
    assert (h2 / "projects" / project_dir_name(proj) / f"{SID}.jsonl").is_file()  # --resume klasöründe
    # Bitmiş terminali plan modundaysa plan modunda sürer; olağan terminalde olağan profil
    assert item.profile == "claude"
    for profil, beklenen in (("claude-plan-ilk", "claude-plan-ilk"), ("claude-surdur", "claude")):
        Terms.terminals = {"t": SimpleNamespace(last_session_id=SID, session=SimpleNamespace(exited=True), project_id="alfa", profile=profil, cwd=proj)}
        assert asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID))) == "TERM"
        assert opened[-1][0].profile == beklenen
    with pytest.raises(ControlError):
        asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID2)))
    # Az önce biten oturum henüz dizinde yok: terminali listedeyse dizin o an tazelenir, "oturum yok" denmez
    _session_file(h2, SID2, user("yeni biten konu", cwd=str(proj)), folder="C--baska")
    with pytest.raises(ControlError):
        asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID2)))
    Terms.terminals = {"t": SimpleNamespace(last_session_id=SID2, session=SimpleNamespace(exited=True), project_id="alfa", profile="claude", cwd=proj)}
    assert asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=SID2))) == "TERM"
    assert opened[-1][1] == SID2
    asyncio.run(svc.stop())


def test_cok_uzun_oturumda_son_turlar_gosterilir(tmp_path: Path, monkeypatch):
    """Sınırı aşan oturumda pencere yalnız ilk turları gösteriyor, son yazılanlar görünmüyordu."""
    from masa_daemon.history import service

    monkeypatch.setattr(service, "DETAIL_TURNS", 3)
    db = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    st = HistoryStore(db.path)
    try:
        with sqlite3.connect(db.path) as c:
            c.execute("INSERT INTO sessions(id, provider, turns, transcript_path) VALUES (?, 'claude', 5, 'x.jsonl')", (SID,))
            c.executemany("INSERT INTO turns(session_id, seq, prompt, norm) VALUES (?, ?, ?, ?)",
                          [(SID, i, f"istem {i}", f"istem {i}") for i in range(5)])
        d = st.session(SID)
        assert [x.prompt for x in d.turns] == ["istem 2", "istem 3", "istem 4"] and d.session.turns == 5
    finally:
        st.close()
        db.close()
