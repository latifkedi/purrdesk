"""0.6.0 #14: küresel arama — birleşik sonuçlar, süzgeçler, sayfalama, fail-closed gizlilik."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root, fold, strip_marks
from masa_daemon.history.service import HistoryStore
from masa_daemon.search_global import GlobalSearchService, setup_search_global

SID = "11111111-2222-3333-4444-555555555555"
VAULT = "ornek-vault"


def _l(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _user(text: str, cwd: str = "C:\\code\\alfa", ts: str = "2026-11-17T10:00:00Z") -> str:
    return _l({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"role": "user", "content": text}})


def _assistant(text: str = "", tools: list[tuple[str, dict]] | None = None) -> str:
    content = [{"type": "text", "text": text}] if text else []
    content += [{"type": "tool_use", "id": f"tu{i}", "name": n, "input": inp} for i, (n, inp) in enumerate(tools or [])]
    return _l({"type": "assistant", "timestamp": "2026-11-17T10:01:00Z", "message": {"content": content}})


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


def _raw_session(db: Database, sid: str, prompt: str, *, provider: str = "codex", title: str | None = None,
                 cwd: str = "C:\\code\\alfa", ts: int = 1794380400000, files: list[str] | None = None,
                 transcript: str = "C:\\tmp\\x.jsonl", project: str | None = "alfa", hidden: int = 0,
                 started: int | None = None, ended: int | None = None, reply: str = "") -> None:
    st = started if started is not None else ts
    en = ended if ended is not None else ts
    norm = fold(" ".join([prompt, reply, " ".join(files or [])]))

    def ins(c):
        c.execute(
            "INSERT INTO sessions(id, provider, account, project, cwd, transcript_path, title, turns, hidden,"
            " started, ended) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (sid, provider, "hesap1", project, cwd, transcript, title if title is not None else prompt,
             1, hidden, st, en))
        c.execute(
            "INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (sid, 0, ts, prompt, "[]", json.dumps(files or [], ensure_ascii=False), reply, norm))
    db.with_conn(ins)


def _raw_archive(db: Database, aid: str, text: str, *, provider: str = "claude", title: str = "Arşiv oturumu",
                 cwd: str = "C:\\code\\alfa", hidden: int = 0, deleted: int = 0) -> None:
    norm = fold(text)

    def ins(c):
        c.execute(
            "INSERT INTO archive_sessions(id, provider, account_id, project, title, started_at, ended_at,"
            " message_count, hidden, deleted, source_path, meta_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (aid, provider, "hesap1", "alfa", title, 1794380400000, 1794380400000, 1, hidden, deleted,
             "C:\\tmp\\raw.jsonl", json.dumps({"cwd": cwd})))
        c.execute(
            "INSERT INTO archive_messages(session_id, idx, role, ts, kind, text, norm)"
            " VALUES (?,?,?,?,?,?,?)",
            (aid, 0, "user", 1794380400000, "text", text, norm))
    db.with_conn(ins)


def _service(db: Database, *, templates: list[p.LaunchTemplate] | None = None,
             projects: list[p.Project] | None = None, **kw) -> GlobalSearchService:
    return GlobalSearchService(
        db.path,
        templates=lambda: templates or [],
        projects=lambda: projects or [],
        vault_name=VAULT,
        **kw,
    )


def _index_history(db: Database, tmp_path: Path) -> None:
    cfg = tmp_path / "c1"
    body = (_user("Islak zemin testini yaz")
            + _assistant("Tamam. Islak plan hazır.", [("Read", {"file_path": "src/islak_zemin.py"})]))
    _session_file(cfg, SID, body)
    idx = Indexer(db.path, lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT)
    idx.run([Root(cfg, "hesap1")])
    idx.close()


def _tpl() -> list[p.LaunchTemplate]:
    return [
        p.LaunchTemplate(id="islak-plan", label="Islak zemin planı", profile="claude-ilk", where="project",
                         prompt="ıslak zemin için adım listesi çıkar", role="plan"),
        p.LaunchTemplate(id="baska", label="Başka şablon", profile="claude-ilk", where="chief", prompt="başka"),
    ]


def _proj() -> list[p.Project]:
    return [
        p.Project(id="alfa", name="Islak Alfa", workers=[], description="küresel arama denemesi"),
        p.Project(id="beta", name="Beta", workers=[]),
    ]


def test_birlesik_sonuclar_ve_vurgulu_snippet(db, tmp_path):
    _index_history(db, tmp_path)
    _raw_archive(db, "claude:arc1", "Arşivde ıslak zemin notu")
    svc = _service(db, templates=_tpl(), projects=_proj())
    try:
        res = svc.search(p.SearchGlobalParams(query="islak"))
    finally:
        svc.close()
    kinds = {r.kind for r in res.results}
    assert kinds == {"turn", "session", "file", "template", "project"}
    assert {r.origin for r in res.results if r.kind == "turn"} == {"history", "archive"}
    assert all(any(s.hit for s in r.snippet) for r in res.results)
    assert "gizli" not in res.model_dump_json()
    assert res.more is False and res.counts["turn"] >= 2 and res.counts["file"] == 1
    # dosya sonucu tıklanınca gidilecek oturum/tur bilgisini taşır
    f = next(r for r in res.results if r.kind == "file")
    assert f.session_id == SID and f.seq == 0 and f.title == "src/islak_zemin.py"


def test_tur_kaynaklari_ve_tiklama_hedefleri(db, tmp_path):
    _index_history(db, tmp_path)
    _raw_archive(db, "claude:arc1", "sohbette tekilkelime geçer")
    svc = _service(db, templates=_tpl(), projects=_proj())
    try:
        turns = svc.search(p.SearchGlobalParams(query="islak", kind="turn")).results
        hist = next(r for r in turns if r.origin == "history")
        assert hist.session_id == SID and hist.seq == 0
        arch = svc.search(p.SearchGlobalParams(query="tekilkelime")).results
        assert len(arch) == 1 and arch[0].origin == "archive" and arch[0].session_id == "claude:arc1"
        assert svc.search(p.SearchGlobalParams(query="islak", kind="project")).counts["project"] == 1
    finally:
        svc.close()


def test_saglayici_ve_tarih_filtresi(db, tmp_path):
    _raw_session(db, "s-claude", "ortakkelime claude", provider="claude", ts=1_000, started=1_000, ended=1_000)
    _raw_session(db, "s-codex", "ortakkelime codex", provider="codex", ts=5_000, started=5_000, ended=5_000)
    svc = _service(db)
    try:
        codex = svc.search(p.SearchGlobalParams(query="ortakkelime", provider="codex", kind="turn"))
        assert [r.session_id for r in codex.results] == ["s-codex"]
        assert codex.counts["session"] == 1
        win = svc.search(p.SearchGlobalParams(query="ortakkelime", since=4_000, until=6_000, kind="session"))
        assert [r.session_id for r in win.results] == ["s-codex"]
        assert svc.search(p.SearchGlobalParams(query="ortakkelime", since=9_000)).results == []
        assert svc.search(p.SearchGlobalParams(query="ortakkelime", until=500)).results == []
    finally:
        svc.close()


def test_sayfalama_limit_30_ve_kind_filtresi(db, tmp_path):
    for i in range(35):
        _raw_session(db, f"s{i:02d}", f"sayfalimtoken {i}", ts=10_000 + i)
    svc = _service(db)
    try:
        first = svc.search(p.SearchGlobalParams(query="sayfalimtoken", limit=30))
        assert len(first.results) == 30 and first.more is True
        second = svc.search(p.SearchGlobalParams(query="sayfalimtoken", offset=30, limit=30))
        assert len(second.results) == 30 and second.more is True
        third = svc.search(p.SearchGlobalParams(query="sayfalimtoken", offset=60, limit=30))
        assert len(third.results) == 10 and third.more is False
        ids = {r.id for r in first.results} | {r.id for r in second.results} | {r.id for r in third.results}
        assert len(ids) == 70  # 35 tur + 35 oturum, hepsi tekil
        only = svc.search(p.SearchGlobalParams(query="sayfalimtoken", kind="turn", limit=30))
        assert all(r.kind == "turn" for r in only.results)
    finally:
        svc.close()


@pytest.mark.parametrize("cwd,tp", [
    ("C:\\Users\\kullanici\\ornek-vault\\ozel\\saglik", "C:\\tmp\\x.jsonl"),
    ("C:/Users/kullanici/ornek-vault/.depolar/x", "C:\\tmp\\x.jsonl"),
    ("C:\\Users\\kullanici\\ornek-vault\\projeler\\..\\ozel\\a", "C:\\tmp\\x.jsonl"),
    ("C:\\Users\\kullanici\\ornek-vault\\o\u0308zel\\x", "C:\\tmp\\x.jsonl"),
    ("C:\\Users\\kullanici\\ornek-vault\\o\u200bzel\\x", "C:\\tmp\\x.jsonl"),
    ("C:\\code\\alfa", "C:\\cfg\\projects\\C--kullanici-ornek-vault--zel\\" + SID + ".jsonl"),
    ("C:\\code\\alfa", "C:\\cfg\\projects\\C--kullanici-ornek-vault--depolar\\" + SID + ".jsonl"),
])
def test_ozel_depolar_kodlu_ve_normalize_yollar_gizli(db, cwd, tp):
    _raw_session(db, SID, "gizlikelime burada", cwd=cwd, transcript=tp,
                 files=["C:\\Users\\kullanici\\ornek-vault\\ozel\\saglik\\rapor.md"])
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query="gizlikelime"))
        assert res.results == []
        assert "rapor.md" not in res.model_dump_json()
    finally:
        svc.close()


def test_goreli_ozel_dosya_yolu_sonuclardan_cikmaz(db):
    _raw_session(db, SID, "normal istem", files=["ozel\\saglik\\gizlirapor.md"])
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query="gizlirapor"))
        assert "gizlirapor.md" not in res.model_dump_json()
        assert all(r.kind != "file" for r in res.results)
    finally:
        svc.close()


def test_gizli_oturum_pencere_ve_arsiv_sonuclari_gorunmez(db, tmp_path):
    _raw_session(db, "s-gizli", "gizlioturum", hidden=1)
    _raw_session(db, "s-pencere", "gizlipencere", started=10_000, ended=10_000)
    HistoryStore(db.path).hide_window("C:\\code\\alfa", 9_000)
    _raw_archive(db, "claude:gizli", "gizliarsiv", hidden=1)
    _raw_archive(db, "claude:ozel", "gizliarsivozel", cwd="C:\\Users\\kullanici\\ornek-vault\\.depolar\\x")
    svc = _service(db)
    try:
        assert svc.search(p.SearchGlobalParams(query="gizlioturum")).results == []
        assert svc.search(p.SearchGlobalParams(query="gizlipencere")).results == []
        assert svc.search(p.SearchGlobalParams(query="gizliarsiv")).results == []
        assert svc.search(p.SearchGlobalParams(query="gizliarsivozel")).results == []
    finally:
        svc.close()


def test_kisitli_mod_ve_suzgec_hatasi_fail_closed(db):
    _raw_session(db, SID, "kapalikelime burada", project="alfa")
    svc = _service(db, filter_snapshot=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    try:
        res = svc.search(p.SearchGlobalParams(query="kapalikelime"))
        assert [r for r in res.results if r.kind in ("turn", "session", "file")] == []
    finally:
        svc.close()


def test_varsayilan_limit_30_ve_bos_sorgu(db):
    params = p.SearchGlobalParams(query="x")
    assert params.limit == 30 and params.offset == 0
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query="  ...  "))
        assert res.results == [] and res.more is False and res.indexing is False
    finally:
        svc.close()


def test_salt_okuma_istemcisi_gizli_oturumlari_suzer():
    from masa_daemon.ws_control import ControlHub
    hub = ControlHub("t0k", {"127.0.0.1:8770"}, "0.0.0")
    hub.hidden_terminals = lambda: set()
    hub.hidden_sessions = lambda: {"GIZLI-SID"}
    out = hub.redact_result("search.global", {"results": [
        {"session_id": "gizli-sid", "kind": "turn"}, {"session_id": "acik", "kind": "turn"}, {"kind": "template"}]})
    assert [r.get("session_id") for r in out["results"]] == ["acik"]
    assert "search.global" in __import__("masa_daemon.auth", fromlist=["READ_COMMANDS"]).READ_COMMANDS

    def boom():
        raise RuntimeError("suzgec")
    hub.hidden_sessions = boom
    assert hub.redact_result("search.global", {"results": [{"session_id": "acik"}]})["results"] == []


def test_salt_okuma_search_global_sablon_ve_izin_kapsamini_suzer():
    from masa_daemon.ws_control import ControlHub
    hub = ControlHub("t0k", {"127.0.0.1:8770"}, "0.0.0")
    hub.hidden_terminals = lambda: set()
    hub.hidden_sessions = lambda: {"GIZLI-SID"}
    hub.hidden_projects = lambda: {"gizli-proje"}
    payload = {
        "results": [
            {"kind": "turn", "id": "turn:gizli-sid:0", "session_id": "gizli-sid"},
            {"kind": "turn", "id": "turn:acik:0", "session_id": "acik"},
            {"kind": "template", "id": "tpl:islak", "title": "Islak plan",
             "snippet": [{"text": "gizli prompt sırrı", "hit": True}]},
            {"kind": "project", "id": "project:gizli-proje", "project": "gizli-proje", "title": "Gizli proje"},
            {"kind": "project", "id": "project:acik-proje", "project": "acik-proje", "title": "Açık proje"},
        ],
        "counts": {"turn": 2, "session": 0, "template": 1, "file": 0, "project": 2},
        "more": True, "indexing": False,
    }
    out = hub.redact_result("search.global", payload)
    assert [(r["kind"], r.get("session_id"), r.get("project")) for r in out["results"]] == [
        ("turn", "acik", None), ("project", None, "acik-proje")]
    assert "gizli prompt sırrı" not in json.dumps(out, ensure_ascii=False)
    assert out["counts"] == {"turn": 1, "session": 0, "template": 0, "file": 0, "project": 1}
    assert out["more"] is False


def test_salt_okuma_search_global_fail_closed_sayaclari_sifirlar():
    from masa_daemon.ws_control import ControlHub
    hub = ControlHub("t0k", {"127.0.0.1:8770"}, "0.0.0")
    hub.hidden_terminals = lambda: set()

    def boom():
        raise RuntimeError("suzgec")
    hub.hidden_sessions = boom
    out = hub.redact_result("search.global", {
        "results": [{"kind": "turn", "session_id": "acik"}],
        "counts": {"turn": 5, "session": 3, "template": 2, "file": 1, "project": 1},
        "more": True, "indexing": False})
    assert out["results"] == []
    assert out["counts"] == {"turn": 0, "session": 0, "template": 0, "file": 0, "project": 0}
    assert out["more"] is False


def test_sayaclar_offset_ve_limitden_bagimsiz_gercek_toplam_verir(db):
    for i in range(5):
        _raw_session(db, f"c{i}", f"sayackelimesi {i}", ts=10_000 + i,
                     started=10_000 + i, ended=10_000 + i)
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query="sayackelimesi", offset=2, limit=1))
        assert res.counts["turn"] == 5
        assert res.counts["session"] == 5
        assert len(res.results) == 1 and res.more is True
        last = svc.search(p.SearchGlobalParams(query="sayackelimesi", offset=4, limit=1))
        assert last.counts["turn"] == 5 and last.counts["session"] == 5
    finally:
        svc.close()


def test_provider_ve_tarih_filtreleri_sablon_proje_sonucunu_disar(db):
    _raw_session(db, "s-codex", "filtrekelime codex", provider="codex", ts=5_000, started=5_000, ended=5_000)
    tpl = p.LaunchTemplate(id="filtre-tpl", label="filtrekelime şablon", profile="claude-ilk",
                           where="project", prompt="filtrekelime prompt")
    proj = p.Project(id="filtre-proj", name="filtrekelime proje", workers=[], description="filtrekelime")
    svc = _service(db, templates=[tpl], projects=[proj])
    try:
        bos = svc.search(p.SearchGlobalParams(query="filtrekelime", provider="claude"))
        assert bos.results == []
        assert bos.counts["template"] == 0 and bos.counts["project"] == 0 and bos.counts["turn"] == 0
        codex = svc.search(p.SearchGlobalParams(query="filtrekelime", provider="codex"))
        assert codex.counts["turn"] == 1 and codex.counts["session"] == 1
        assert codex.counts["template"] == 0 and codex.counts["project"] == 0
        for kw in ({"since": 9_000}, {"until": 500}):
            r = svc.search(p.SearchGlobalParams(query="filtrekelime", **kw))
            assert r.counts["template"] == 0 and r.counts["project"] == 0
            assert all(x.kind not in ("template", "project") for x in r.results)
        tam = svc.search(p.SearchGlobalParams(query="filtrekelime"))
        assert tam.counts["template"] == 1 and tam.counts["project"] == 1
    finally:
        svc.close()


def test_proje_arama_gizli_ve_kisitli_kapsamda_suzulur(db):
    projs = [
        p.Project(id="alfa", name="Alfa", workers=[], description="ortak proje"),
        p.Project(id="beta", name="Beta", workers=[], description="ortak proje"),
    ]
    svc = _service(db, projects=projs, hidden_projects=lambda: {"beta"})
    try:
        r = svc.search(p.SearchGlobalParams(query="ortak", kind="project"))
        assert [x.project for x in r.results] == ["alfa"] and r.counts["project"] == 1
    finally:
        svc.close()
    svc2 = _service(db, projects=projs, restricted=True, visible_folders=lambda: {"alfa": Path("C:/code/alfa")})
    try:
        r2 = svc2.search(p.SearchGlobalParams(query="ortak", kind="project"))
        assert [x.project for x in r2.results] == ["alfa"] and r2.counts["project"] == 1
    finally:
        svc2.close()


def test_sayfalama_kaynak_sirasi_ile_birlesik_sira_farkliyken_tekrar_ve_eksik_yok(db):
    """En alakalı tur en eski olunca kaynak kesimi (bm25) ile birleşik sıra (kalite, yeni önce) ayrışıyordu:
    offset büyüyünce aynı sonuç iki sayfada çıkıyor, yeni oturumlar hiçbir sayfada görünmüyordu."""
    for i in range(6):
        metin = " ".join(["sayfatutarli"] * (6 - i) + ["dolgu"] * (i * 5))
        _raw_session(db, f"{i:08d}-2222-3333-4444-555555555555", metin, title=f"baslik{i}",
                     ts=1794380400000 + i * 1000, project=None)
    svc = _service(db)
    try:
        gorulen: list[str] = []
        for off in range(0, 6, 2):
            res = svc.search(p.SearchGlobalParams(query="sayfatutarli", kind="turn", limit=2, offset=off))
            gorulen += [r.id for r in res.results]
    finally:
        svc.close()
    assert len(gorulen) == 6 and len(set(gorulen)) == 6


def test_gizli_kart_klasorundeki_dosya_yolu_dosya_sonucu_olmaz(db, tmp_path):
    gizli = tmp_path / "vault" / "projeler" / "gizlikart"
    _raw_session(db, SID, "planı oku", cwd=str(tmp_path / "code" / "alfa"), project=None,
                 files=[str(gizli / "maas-pazarligi.md"), str(tmp_path / "code" / "alfa" / "maas-tablosu.md")])
    svc = _service(db, hidden_folders=lambda: [gizli])
    try:
        res = svc.search(p.SearchGlobalParams(query="maas", kind="file"))
        ham = svc.search(p.SearchGlobalParams(query="gizlikart"))
    finally:
        svc.close()
    assert [Path(r.title).name for r in res.results] == ["maas-tablosu.md"]
    assert res.counts["file"] == 1
    assert not [r for r in ham.results if r.kind == "file"]


def test_bm25_gerideki_tam_baslik_eslesmesi_sayfalama_oncesi_siralanir(db):
    """#1 KRİTİK regresyon: tam başlık eşleşmesi bm25'te geride kalsa da ilk sayfada görünmeli.

    35 gürültü turu sorgu terimini defalarca içerir (yüksek bm25); başlığı tam eşleşen tek geçişli
    tur bm25'te sonda kalır. Eski kod `need = offset + limit + 1` satırı çekip kırptığı için bu turu
    hiç aday havuzuna almıyor, kalite sıralaması ise kırpmadan sonra çalışıyordu.
    """
    q = "hedefbaslik"
    for i in range(35):
        _raw_session(db, f"gurultu-{i:02d}", " ".join([q] * 60), title="Gurultu", ts=10_000 + i)
    _raw_session(db, "hedef", f"{q} tek gecis", title=q, ts=1)
    svc = _service(db)
    try:
        first = svc.search(p.SearchGlobalParams(query=q, kind="turn", limit=5))
        assert [r.session_id for r in first.results][0] == "hedef"
        assert first.results[0].title == q
        assert first.more is True
        # sıralama yalnız ilk sayfa değil tüm aday havuzu üzerinde: hedef ilk sayfada, sonraki sayfada yok
        second = svc.search(p.SearchGlobalParams(query=q, kind="turn", offset=5, limit=5))
        assert all(r.session_id != "hedef" for r in second.results)
    finally:
        svc.close()


def test_unicode_baslik_eslesmesi_kalite_siralamasinda_one_gelir(db):
    """#1 kenar durum: birleşik işaretli başlık (ç→c) katlanmış sorguyla tam eşleşir."""
    q = "çiçek"
    for i in range(35):
        _raw_session(db, f"u{i:02d}", " ".join([q] * 60), title="Gurultu", ts=10_000 + i)
    _raw_session(db, "unicode-hedef", f"{q} tek gecis", title=q, ts=1)
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query=q, kind="turn", limit=5))
        assert res.results[0].session_id == "unicode-hedef"
        assert res.results[0].title == q
    finally:
        svc.close()


def test_buyuk_aday_havuzu_ust_sinirda_da_calisir(db):
    """#1 kenar durum: 1000+ satır çökmez, sayaç doğru kalır, havuz içindeki eşleşme önde gelir."""
    q = "buyukkelime"
    n = 1010
    for i in range(n):
        _raw_session(db, f"b{i:04d}", " ".join([q] * 20), title="Gurultu", ts=10_000 + i)
    # bm25 eşit; ts ile tam ortaya (cap=1000 içine) düşen güçlü başlık eşleşmesi
    _raw_session(db, "buyuk-hedef", " ".join([q] * 20), title=q, ts=10_500)
    svc = _service(db)
    try:
        res = svc.search(p.SearchGlobalParams(query=q, kind="turn", limit=10))
        assert len(res.results) == 10 and res.results[0].session_id == "buyuk-hedef"
        assert res.counts["turn"] == n + 1  # sayaç üst sınırdan bağımsız, tüm satırlar gezilir
        assert res.more is True
        # Derin sayfalama: offset aday havuzu üst sınırını (1000) aşınca sayfa boşalmamalı.
        derin = svc.search(p.SearchGlobalParams(query=q, kind="turn", offset=1000, limit=10))
        assert len(derin.results) == 10 and derin.more is True
        son = svc.search(p.SearchGlobalParams(query=q, kind="turn", offset=1001, limit=10))
        assert len(son.results) == 10 and son.more is False
    finally:
        svc.close()


def test_es_zamanli_arama_tutarli_sonuc_verir(db):
    """#1 kenar durum: aynı bağlantı üzerinde paralel aramalar sıralamayı bozmaz."""
    q = "eskelime"
    for i in range(40):
        _raw_session(db, f"e{i:02d}", " ".join([q] * 40), title="Gurultu", ts=10_000 + i)
    _raw_session(db, "es-hedef", f"{q} tek gecis", title=q, ts=1)
    svc = _service(db)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            ilkler = list(pool.map(
                lambda _: svc.search(p.SearchGlobalParams(query=q, kind="turn", limit=5)).results[0].session_id,
                range(8)))
        assert ilkler == ["es-hedef"] * 8
    finally:
        svc.close()


def _setup_app(db, *, safe_mode: bool = False, vault_extra: dict | None = None):
    handlers: dict = {}
    events: dict = {}

    class Hub:
        def register(self, name: str, fn) -> None:
            handlers[name] = fn

    vault = SimpleNamespace(
        projects=lambda: [], folders=lambda: {},
        hidden_project_ids=lambda: set(), history_restricted=False,
    )
    for key, value in (vault_extra or {}).items():
        setattr(vault, key, value)
    st = SimpleNamespace(
        db=SimpleNamespace(path=db.path, safe_mode=safe_mode),
        vault=vault,
        templates=SimpleNamespace(items=lambda: []),
        config=SimpleNamespace(vault_root=Path("C:/kullanici/ornek-vault")),
        hub=Hub(),
    )
    app = SimpleNamespace(
        state=st,
        router=SimpleNamespace(add_event_handler=lambda name, fn: events.__setitem__(name, fn)),
    )
    return app, handlers, events


def test_setup_search_global_safe_mode_kapali(db):
    """#2: güvenli kipte servis kurulmaz, komut/kanca kaydedilmez."""
    app, handlers, events = _setup_app(db, safe_mode=True)
    assert setup_search_global(app) is None
    assert not hasattr(app.state, "search_global")
    assert "search.global" not in handlers and "shutdown" not in events


def test_setup_search_global_fail_closed_kisitli_modda(db):
    """#2: gizli kart sağlayıcısı yoksa restricted_fn=True (fail-closed)."""
    app, handlers, events = _setup_app(db)
    svc = setup_search_global(app)
    try:
        assert svc is not None and app.state.search_global is svc
        assert svc.filter._restricted is True
        assert "search.global" in handlers and "shutdown" in events
        _raw_session(db, "s-projesiz", "kisitkelime", project=None)
        assert svc.search(p.SearchGlobalParams(query="kisitkelime")).results == []
    finally:
        svc.close()


def test_setup_search_global_indexing_bayragi_ve_wiring(db):
    """#2: normal vault bağlantısı, indexing bayrağı ve kapatma kancası."""
    app, handlers, events = _setup_app(db, vault_extra={"hidden_folders": lambda: ()})
    app.state.history = SimpleNamespace(indexing=True)
    app.state.sohbet = SimpleNamespace(indexing=False)
    svc = setup_search_global(app)
    try:
        assert svc is not None and svc.filter._restricted is False
        assert svc._vault_name == "ornek-vault"
        res = asyncio.run(handlers["search.global"](p.SearchGlobalParams(query="yokkelime")))
        assert res.indexing is True
        app.state.history.indexing = False
        assert asyncio.run(handlers["search.global"](p.SearchGlobalParams(query="yokkelime"))).indexing is False
        app.state.sohbet.indexing = True
        assert asyncio.run(handlers["search.global"](p.SearchGlobalParams(query="yokkelime"))).indexing is True
        assert callable(events["shutdown"])
    finally:
        svc.close()


def test_ayni_istem_gecmisten_ve_arsivden_iki_kez_gelmez(db):
    """Aynı Claude dökümü hem geçmişe hem arşive yazılır; arama her istemi iki satır gösteriyordu."""
    _raw_session(db, SID, "Islak zemin testini yaz", provider="claude")
    _raw_archive(db, f"claude:{SID}", "Islak zemin testini yaz")
    _raw_archive(db, "claude:baska-oturum", "ıslak başka oturum")
    svc = _service(db)
    res = svc.search(p.SearchGlobalParams(query="ıslak", kind="turn"))
    assert sorted((r.origin, r.session_id) for r in res.results) == [("archive", "claude:baska-oturum"), ("history", SID)]
    assert res.counts["turn"] == 2
    svc.close()
