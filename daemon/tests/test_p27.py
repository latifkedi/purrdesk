"""P27: oturum geri yükleme, bağlam göstergesi, mühürle ve kapat."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from masa_daemon import account_info, config, protocol as p
from masa_daemon.app import create_app
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.restore import LayoutKeeper, remap_layout
from masa_daemon.terminal.manager import Terminal, TerminalManager
from masa_daemon.ws_control import ControlError

from conftest import write_term_toml

SID = "11111111-2222-3333-4444-555555555555"
SID2 = "66666666-2222-3333-4444-555555555555"


class Hub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []
        self.shutdown_hooks: list = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))

    def register(self, *_a) -> None:
        pass

    def register_snapshot(self, *_a) -> None:
        pass


# --- bağlam doluluğu ---

def _line(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def _assistant(inp: int, cache: int, model: str = "claude-opus-5-5", side: bool = False) -> str:
    return _line({"type": "assistant", "isSidechain": side, "message": {"model": model, "content": "GİZLİ", "usage": {
        "input_tokens": inp, "cache_creation_input_tokens": 0, "cache_read_input_tokens": cache, "output_tokens": 500}}})


def test_baglam_son_ana_assistant_kaydindan(tmp_path: Path):
    f = tmp_path / "s.jsonl"
    f.write_text(_assistant(10, 100) + _assistant(2_000, 138_000) + _line({"type": "user", "message": {}})
                 + _assistant(50, 190_000, side=True), encoding="utf-8")
    assert account_info.read_context(f) == (70.0, True)  # 140k / 200k varsayılan, alt ajan kaydı sayılmaz


def test_baglam_1m_model_ve_buyuk_kullanim(tmp_path: Path):
    f = tmp_path / "s.jsonl"
    f.write_text(_assistant(0, 500_000, model="claude-sonnet-5-5[1m]"), encoding="utf-8")
    assert account_info.read_context(f) == (50.0, False)
    f.write_text(_assistant(0, 300_000), encoding="utf-8")
    assert account_info.read_context(f) == (30.0, True)  # 200k'yı aşan kullanım: pencere 1M (yaklaşık)


def test_baglam_okunamaz_ya_da_kullanimsiz_none(tmp_path: Path):
    assert account_info.read_context(tmp_path / "yok.jsonl") is None
    f = tmp_path / "s.jsonl"
    f.write_text('{"type": "assistant", "usage": yarım\n' + _line({"type": "assistant", "message": {"usage": {}}}),
                 encoding="utf-8")
    assert account_info.read_context(f) is None


def test_oturum_dosyasi_bulma(tmp_path: Path):
    cdir = tmp_path / ".claude"
    cwd = "C:\\kod\\proje"
    assert account_info.find_session(cdir, cwd, SID) is None
    d = cdir / "projects" / account_info.project_dir_name(cwd)
    d.mkdir(parents=True)
    (d / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")
    assert account_info.find_session(cdir, cwd, SID) == d / f"{SID}.jsonl"
    assert account_info.find_session(cdir, "C:\\baska", SID) == d / f"{SID}.jsonl"  # kimlikle tek düzey arama
    assert account_info.find_session(cdir, cwd, "../../x") is None


# --- geri yükleme (birim) ---

def _db(tmp_path: Path) -> Database:
    return Database(tmp_path / "masa.db", MIGRATIONS_DIR)


def _keeper(tmp_path: Path, db: Database, terms: dict | None = None, accounts=(), roots=None, profiles=None):
    cfg = SimpleNamespace(profiles=profiles or {"pwsh": {}, "claude": {}, "claude-surdur": {}}, accounts=accounts)
    terminals = SimpleNamespace(terminals=terms or {})
    return LayoutKeeper(Hub(), db, terminals, cfg, lambda: roots if roots is not None else {"pr": tmp_path},
                        home=tmp_path / "home")


def _pending(db: Database, items: list, layout=None, clean=False, saved_at=1_000) -> None:
    db.save_layout("pending", saved_at, clean, json.dumps(items), json.dumps(layout) if layout else None)


def _item(key: str, profile: str = "pwsh", **kw) -> dict:
    return {"key": key, "profile": profile, "project_id": None, "title": profile, "cwd": "", **kw}


def test_migration_ve_promote(tmp_path: Path):
    db = _db(tmp_path)
    assert db.safe_mode is None
    db.promote_layout()  # current yok: zararsız
    assert db.get_layout("pending") is None
    db.save_layout("current", 5, True, "[]", None)
    db.promote_layout()
    assert db.get_layout("current") is None and db.get_layout("pending") == (5, True, "[]", None)


def test_yanitlanmamis_oneri_bir_acilis_daha_kalir(tmp_path: Path):
    db = _db(tmp_path)

    def onerilen() -> list[str]:
        got = db.get_layout("pending")
        return [x["key"] for x in json.loads(got[2])] if got else []

    _pending(db, [_item("a", session_id="s-a"), _item("b"), _item("c")])
    # a'nın oturumu yeni terminalde elle sürdürüldü; b ve c hâlâ önerilir
    db.save_layout("current", 5, True, json.dumps([_item("yeni", session_id="s-a")]), '{"tabs": []}')
    db.promote_layout()
    assert onerilen() == ["yeni", "b", "c"] and db.get_layout("pending")[3] == '{"tabs": []}'
    # ikinci kez de yanıtlanmazsa eskiler birikmez
    db.save_layout("current", 6, True, json.dumps([_item("son")]), None)
    db.promote_layout()
    assert onerilen() == ["son", "yeni"]
    # bozuk eski öneri yenisini etkilemez
    db.save_layout("pending", 1, False, "{bozuk", None)
    db.save_layout("current", 7, True, json.dumps([_item("x")]), None)
    db.promote_layout()
    assert onerilen() == ["x"]


def test_bozuk_ve_bos_kayit_oneri_vermez_ve_silinir(tmp_path: Path):
    db = _db(tmp_path)
    k = _keeper(tmp_path, db)
    db.save_layout("pending", 1, False, "{bozuk", None)
    assert k.offer() is None and db.get_layout("pending") is None
    db.save_layout("pending", 1, False, json.dumps([{"profile": 3}]), None)
    assert k.offer() is None and db.get_layout("pending") is None
    _pending(db, [])
    assert k.offer() is None


def test_kayit_kontrolleri_proje_klasor_hesap_oturum(tmp_path: Path):
    db = _db(tmp_path)
    home = tmp_path / "home"
    # Claude girişi dosyadan kesin bilinmez (kasada olabilir); Codex'te auth.json yoksa girişsiz
    acc_yok = SimpleNamespace(id="girissiz", label="G", tool="codex", env={"CODEX_HOME": str(home / ".cx")})
    cwd = str(tmp_path)
    d = home / ".claude" / "projects" / account_info.project_dir_name(cwd)
    d.mkdir(parents=True)
    (d / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")
    k = _keeper(tmp_path, db, accounts=(acc_yok,), profiles={"pwsh": {}, "claude": {}, "codex": {}})
    _pending(db, [
        _item("a", "claude", cwd=cwd, session_id=SID),
        _item("b", "claude", cwd=cwd, session_id=SID),  # aynı oturum ikinci kez sürdürülmez
        _item("c", "claude", cwd=cwd, session_id=SID2),  # dosya yok
        _item("d", "pwsh", project_id="silinmis", cwd=cwd),
        _item("e", "pwsh", cwd=str(tmp_path / "yok")),
        _item("f", "claude", cwd=cwd, account_id="silinen-hesap", session_id=SID2),
        _item("g", "codex", cwd=cwd, account_id="girissiz"),
        _item("h", "eski-profil", cwd=cwd),
    ])
    offer = k.offer()
    by = {i.key: i for i in offer.items}
    assert by["a"].resume and by["a"].problem is None and by["a"].note is None
    assert not by["b"].resume and "aynı oturum" in by["b"].note
    assert not by["c"].resume and "oturum dosyası" in by["c"].note
    assert "proje" in by["d"].problem and "silinmiş" in by["e"].problem
    assert by["f"].account_id is None and "hesap silinmiş" in by["f"].note
    assert "giriş yok" in by["g"].note
    assert "profil" in by["h"].problem


def test_oteki_hesapta_suren_oturumu_yeni_terminal_surdurur(tmp_path: Path):
    """Limit dolunca iş öteki hesaba geçti: iki terminal aynı oturum kimliğini taşır, güncel döküm yeni hesaptadır."""
    db = _db(tmp_path)
    cwd, home = str(tmp_path), tmp_path / "home"
    iki = home / ".claude-iki"
    for base in (home / ".claude", iki):
        d = base / "projects" / account_info.project_dir_name(cwd)
        d.mkdir(parents=True)
        (d / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")
    acc = SimpleNamespace(id="iki", label="İki", tool="claude", env={"CLAUDE_CONFIG_DIR": str(iki)})
    k = _keeper(tmp_path, db, accounts=(acc,), profiles={"claude": {}})
    _pending(db, [
        _item("kimliksiz", "claude", cwd=cwd, started_at=1),
        _item("eski", "claude", cwd=cwd, session_id=SID, started_at=1000),
        _item("yeni", "claude", cwd=cwd, session_id=SID, account_id="iki", started_at=2000),
    ])
    items = k.offer().items
    assert [i.key for i in items] == ["kimliksiz", "eski", "yeni"]  # sekme sırası değişmez
    assert [i.resume for i in items] == [False, False, True]
    assert "aynı oturum" in items[1].note


def test_devam_sekmesi_baska_sekmede_suren_oturumu_ikinci_kez_acmaz(tmp_path: Path):
    """`claude-devam` = `claude -c`: oturum öteki sekmede sürerken bu profille açmak aynı konuşmayı iki kez açardı."""
    db = _db(tmp_path)
    cwd = tmp_path / "proje"
    f = tmp_path / "home" / ".claude" / "projects" / account_info.project_dir_name(cwd) / f"{SID}.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text("{}\n", encoding="utf-8")
    cwd.mkdir()
    k = _keeper(tmp_path, db, profiles={"claude": {}, "claude-devam": {}, "claude-surdur": {}})
    _pending(db, [_item("a", "claude-devam", cwd=str(cwd), session_id=SID, started_at=1_000),
                  _item("b", "claude-devam", cwd=str(cwd), session_id=SID, started_at=2_000)])
    offer = k.offer()
    assert offer is not None
    a, b = offer.items
    assert b.resume and not a.resume and "yeni oturum" in (a.note or "")
    assert a.profile == "claude"


def test_codex_oturumu_geri_yuklemede_surer(tmp_path: Path):
    db = _db(tmp_path)
    cwd, kimlik = str(tmp_path), "0199a111-2222-7333-8444-555555555555"
    ev = tmp_path / "cx2"
    gun = ev / "sessions" / "2026" / "12" / "22"
    gun.mkdir(parents=True)
    (gun / f"rollout-2026-12-22T10-00-00-{kimlik}.jsonl").write_text("{}\n", encoding="utf-8")
    (ev / "auth.json").write_text("{}", encoding="utf-8")
    acc = SimpleNamespace(id="cx2", label="C", tool="codex", env={"CODEX_HOME": str(ev)})
    items = [_item("a", "codex", cwd=cwd, account_id="cx2", session_id=kimlik), _item("b", "codex", cwd=cwd, account_id="cx2", session_id=kimlik),
             _item("c", "codex", cwd=cwd, session_id=kimlik[:-1] + "6"), _item("d", "codex", cwd=cwd, session_id="../kotu"), _item("e", "codex", cwd=cwd)]
    k = _keeper(tmp_path, db, accounts=(acc,), profiles={"codex": {}, "codex-surdur": {}})
    _pending(db, items)
    by = {i.key: i for i in k.offer().items}
    assert by["a"].resume and not by["b"].resume and "aynı oturum" in by["b"].note
    assert not by["c"].resume and "Codex yeni oturumla" in by["c"].note  # bu hesapta dosyası yok
    assert not by["d"].resume and not by["e"].resume and by["e"].note is None
    eski = _keeper(tmp_path, db, accounts=(acc,), profiles={"codex": {}})  # sürdürme profili olmayan eski masa.toml
    assert not any(i.resume for i in eski.offer().items)


def test_acik_terminalde_suren_oturum_yeniden_surdurulmez(tmp_path: Path):
    db = _db(tmp_path)
    cwd = str(tmp_path)
    d = tmp_path / "home" / ".claude" / "projects" / account_info.project_dir_name(cwd)
    d.mkdir(parents=True)
    (d / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")
    live = SimpleNamespace(last_session_id=SID, session=SimpleNamespace(exited=False))
    k = _keeper(tmp_path, db, terms={"x": live})
    _pending(db, [_item("a", "claude", cwd=cwd, session_id=SID)])
    assert not k.offer().items[0].resume


def test_remap_duzen():
    layout = {"tabs": [{"id": "t1", "name": "İki", "dir": "rows", "panes": ["a", "b"], "focus": "b"},
                       {"id": "t2", "name": "", "dir": "cols", "panes": ["c"], "focus": "c"}, "bozuk", {"panes": 3}]}
    out = remap_layout(layout, {"a": "A", "b": "B"})
    assert out == {"tabs": [{"id": "tab-r-A", "old_id": "t1", "name": "İki", "dir": "rows", "panes": ["A", "B"], "focus": "B"}]}
    assert remap_layout(None, {"a": "A"}) == {"tabs": []}


def test_remap_acilamayan_bolme_dizilimi_bozmaz():
    """Solda büyük terminal, sağda alt alta tarayıcı + terminal: tarayıcı yerinde kalır, açılamayan terminalin komşusu yerini doldurur."""
    sag = {"d": "rows", "r": 0.4, "a": 0, "b": 0}
    tab = {"id": "t", "name": "", "dir": "rows", "panes": ["a", "page:1", "b"], "focus": "page:1",
           "shape": {"d": "cols", "r": 0.7, "a": 0, "b": sag}}
    out = remap_layout({"tabs": [tab]}, {"a": "A", "b": "B"})["tabs"][0]
    assert out["panes"] == ["A", "page:1", "B"] and out["shape"] == tab["shape"] and out["focus"] == "page:1" and out["id"] == "tab-r-A"
    out = remap_layout({"tabs": [tab]}, {"a": "A"})["tabs"][0]
    assert out["panes"] == ["A", "page:1"] and out["shape"] == {"d": "cols", "r": 0.7, "a": 0, "b": 0}
    out = remap_layout({"tabs": [tab]}, {"b": "B"})["tabs"][0]
    assert out["panes"] == ["page:1", "B"] and out["shape"] == sag and out["id"] == "tab-r-B"
    assert remap_layout({"tabs": [tab]}, {"c": "C"}) == {"tabs": []}
    kirik = remap_layout({"tabs": [{**tab, "shape": {"d": "cols", "r": 0.5, "a": 0, "b": 0}}]}, {"a": "A", "b": "B"})["tabs"][0]
    assert kirik["shape"] == {"d": "cols", "r": 0.5, "a": 0, "b": 0}


def test_kismi_hata_kalanlar_acilir_ve_kayit_silinir(tmp_path: Path):
    db = _db(tmp_path)
    opened: list = []

    async def open_restored(item, sid):
        if item.key == "b":
            raise ControlError("forbidden_cwd", "worktree bu projenin değil")
        if item.key == "c":
            raise RuntimeError("beklenmedik")
        opened.append(item.key)
        return p.Terminal(id=f"N{item.key}", launch_id="l", profile=item.profile, title=item.title, cwd=".",
                          status="running", started_at=0, last_activity_at=0)

    k = _keeper(tmp_path, db)
    k.terminals.open_restored = open_restored
    _pending(db, [_item("a"), _item("b"), _item("c"), _item("d", project_id="silinmis")],
             layout={"tabs": [{"id": "x", "name": "", "dir": "cols", "panes": ["a", "b"], "focus": "b"}]})
    res = asyncio.run(k.run())
    assert opened == ["a"] and [o.terminal.id for o in res.opened] == ["Na"]
    assert {f.key: f.reason for f in res.failed}.keys() == {"b", "c", "d"}
    assert res.layout == {"tabs": [{"id": "tab-r-Na", "old_id": "x", "name": "", "dir": "cols", "panes": ["Na"], "focus": "Na"}]}
    assert db.get_layout("pending") is None
    with pytest.raises(ControlError):
        asyncio.run(k.run())  # ikinci kez: geri yüklenecek düzen yok
    assert ("restore.changed", p.RestoreChanged(offer=None)) in k.hub.events


def test_kayit_kapanista_temiz_ve_donar_hepsi_kapaninca_silinir(tmp_path: Path):
    db = _db(tmp_path)
    term = SimpleNamespace(id="t1", profile="pwsh", project_id=None, worktree_id=None, account_id=None,
                           account_label=None, title="İş", cwd=tmp_path, last_session_id=None, seal=None,
                           session=SimpleNamespace(exited=False))
    terms = {"t1": term}
    db.set_setting("terminal_layout", {"tabs": [{"id": "x", "panes": ["t1"]}]})
    k = _keeper(tmp_path, db, terms=terms)
    k.save()
    saved_at, clean, items, layout = db.get_layout("current")
    assert not clean and json.loads(items)[0]["title"] == "İş" and json.loads(layout)["tabs"][0]["panes"] == ["t1"]
    k.shutdown()
    assert db.get_layout("current")[1] is True
    terms.clear()
    k.save()  # donmuş: kapanırken boş görüntü yazılmaz
    assert db.get_layout("current") is not None
    k2 = _keeper(tmp_path, db, terms={})
    k2.save()
    assert db.get_layout("current") is None


def test_gercek_daemon_kapanis_acilis_oneri_ve_geri_yukleme(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    write_term_toml(tmp_path)
    hdr = {"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"}

    def call(ws, rid: str, cmd: str, data: dict) -> dict:
        ws.send_json({"v": 1, "id": rid, "cmd": cmd, "data": data})
        while (msg := ws.receive_json()).get("id") != rid:
            pass
        return msg

    cfg = config.load_config(tmp_path, 8770)
    client = TestClient(create_app(cfg, "tok"), base_url="http://127.0.0.1:8770")
    with client, client.websocket_connect("/ws/control", headers=hdr) as ws:
        assert call(ws, "1", "hello", {"token": "tok", "protocol_version": 1})["ok"]
        t = call(ws, "2", "terminal.open", {"profile": "pwsh"})["data"]
        call(ws, "3", "terminal.rename", {"id": t["id"], "title": "Benim sekmem"})
        call(ws, "4", "daemon.shutdown", {"kill_terminals": True})
    client = TestClient(create_app(config.load_config(tmp_path, 8770), "tok"), base_url="http://127.0.0.1:8770")
    with client, client.websocket_connect("/ws/control", headers=hdr) as ws:
        call(ws, "1", "hello", {"token": "tok", "protocol_version": 1})
        offer = call(ws, "2", "snapshot", {})["data"]["restore"]
        assert offer["clean"] is True and [i["title"] for i in offer["items"]] == ["Benim sekmem"]
        res = call(ws, "3", "restore.run", {})["data"]
        assert res["failed"] == [] and res["opened"][0]["terminal"]["title"] == "Benim sekmem"
        assert call(ws, "4", "snapshot", {})["data"]["restore"] is None
        call(ws, "5", "terminal.close", {"id": res["opened"][0]["terminal"]["id"], "force": True})


# --- mühürle ve kapat ---

class FakeSession:
    def __init__(self) -> None:
        self.exited, self.written = False, []
        self.exit_code, self.last_activity_at = None, 0

    async def write(self, text: str) -> None:
        self.written.append(text)


def _manager(profile: str = "claude", timeout: float = 300.0):
    cfg = SimpleNamespace(profiles={"claude": {"command": "pwsh"}, "pwsh": {"command": "pwsh"}}, accounts=(),
                          seal_prompt="Devir yaz, MÜHÜRLENDİ de.", seal_timeout_s=timeout, host="127.0.0.1", port=1,
                          max_exited=8)
    m = TerminalManager(cfg, Hub())
    sess = FakeSession()
    term = Terminal("t1", "l1", None, profile, Path("."), sess)  # type: ignore[arg-type]
    m.terminals["t1"] = term
    closed: list = []
    m._start_close_task = lambda t, force: closed.append((t.id, force))  # type: ignore[method-assign]
    return m, term, sess, closed


def test_muhur_bosta_hemen_yazar_tur_sonunda_kapatir():
    async def go():
        m, term, sess, closed = _manager()
        out = await m.seal(p.TerminalSealParams(id="t1"))
        assert out.seal == "sent" and sess.written == ["Devir yaz, MÜHÜRLENDİ de.", "\r"]
        m.seal_event("t1", "your_turn", "turn.end")  # yazıdan hemen sonra eski Stop: sayılmaz
        assert term.seal == "sent" and closed == []
        m.seal_event("t1", "running", "prompt")
        m.seal_event("t1", "your_turn", "turn.end")
        assert term.seal == "done" and closed == [("t1", True)]
    asyncio.run(go())


def test_muhur_ajan_calisirken_bekler_izin_isteminde_takilmaz():
    async def go():
        m, term, sess, closed = _manager()
        m.agent_state = lambda _tid: "tool"
        assert (await m.seal(p.TerminalSealParams(id="t1"))).seal == "waiting" and sess.written == []
        m.seal_event("t1", "permission", "permission.request")  # izin: yazılmaz, kullanıcıya dikkat düşer
        assert sess.written == []
        m.seal_event("t1", "your_turn", "turn.end")
        await asyncio.sleep(0.3)
        assert term.seal == "sent" and sess.written[-1] == "\r"
        m.seal_event("t1", "your_turn", "waiting.user")  # ikinci olay ikinci kez yazmaz
        await asyncio.sleep(0.3)
        assert len(sess.written) == 2
    asyncio.run(go())


def test_muhur_tur_bitisi_gelmese_de_ajan_bosa_dusunce_yazilir():
    """Yeni açılan oturumda ya da Esc ile kesilen turda tur bitişi gelmez: süreç yoklaması "sıra sende" der."""
    async def go():
        m, term, sess, _closed = _manager()
        m.agent_state = lambda _tid: "starting"
        assert (await m.seal(p.TerminalSealParams(id="t1"))).seal == "waiting"
        m.seal_event("t1", "your_turn", "poll")
        await asyncio.sleep(0.3)
        assert term.seal == "sent" and sess.written[-1] == "\r"
    asyncio.run(go())


def test_muhur_claude_disi_ve_cikmis_terminal_reddi():
    async def go():
        m, term, _s, _c = _manager(profile="pwsh")
        with pytest.raises(ControlError):
            await m.seal(p.TerminalSealParams(id="t1"))
        m2, term2, sess2, _ = _manager()
        sess2.exited = True
        with pytest.raises(ControlError):
            await m2.seal(p.TerminalSealParams(id="t1"))
    asyncio.run(go())


def test_muhur_zaman_asimi_ve_vazgec():
    async def go():
        m, term, _s, closed = _manager(timeout=0.05)
        await m.seal(p.TerminalSealParams(id="t1"))
        await asyncio.sleep(0.2)
        assert term.seal == "timeout" and closed == []
        m2, term2, _s2, _ = _manager()
        m2.agent_state = lambda _tid: "running"
        await m2.seal(p.TerminalSealParams(id="t1"))
        assert (await m2.seal_cancel(p.TerminalSealParams(id="t1"))).seal is None and term2.seal_task is None
        m2.seal_event("t1", "your_turn", "turn.end")
        assert term2.seal is None
    asyncio.run(go())


def test_muhur_ayari_bozuksa_varsayilan(tmp_path: Path):
    write_term_toml(tmp_path)
    (tmp_path / "masa.local.toml").write_text('[seal]\nprompt = ""\ntimeout_s = "çok"\n', encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    assert cfg.seal_prompt == config.DEFAULT_SEAL_PROMPT and cfg.seal_timeout_s == 300.0
    (tmp_path / "masa.local.toml").write_text('[seal]\nprompt = "satır1\\nsatır2"\ntimeout_s = 60\n', encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    assert cfg.seal_prompt == "satır1 satır2" and cfg.seal_timeout_s == 60.0  # tek satır: Enter yalnız sonda


def test_ajan_baglami_tur_sonunda_okunur_ve_yayinlanir(tmp_path: Path):
    from masa_daemon.agents.registry import AgentRegistry

    f = tmp_path / "s.jsonl"
    f.write_text(_assistant(0, 180_000), encoding="utf-8")
    hub = Hub()
    reg = AgentRegistry(hub)
    term = SimpleNamespace(id="t1", launch_id="l1", project_id=None)
    reg.get_terminal = lambda tid: term if tid == "t1" else None
    reg.session_file = lambda tid, sid: f if (tid, sid) == ("t1", SID) else None
    states: list = []
    reg.on_state = lambda tid, st, kind: states.append((tid, st, kind))

    def ev(kind: str, ts: int) -> p.AgentEvent:
        return p.AgentEvent(ts=ts, provider="claude", kind=kind, source="hook", confidence="certain",
                            session_id=SID, terminal_id="t1", launch_id="l1", detail={})

    async def go():
        reg.apply(ev("session.start", 1))
        await asyncio.gather(*reg._ctx_tasks)
        assert reg.list()[0].context_pct == 90.0 and reg.list()[0].context_approx
        f.write_text("", encoding="utf-8")  # okunamaz/kullanımsız: gösterilmez
        reg._agents[SID].context_read_at = 0
        reg.apply(ev("prompt", 2))
        reg.apply(ev("turn.end", 3))
        await asyncio.gather(*reg._ctx_tasks)
        assert reg.list()[0].context_pct is None
    asyncio.run(go())
    assert ("t1", "your_turn", "turn.end") in states


# --- C2: hook token'ı her çağrıda daemon.json'dan taze okur ---

def _hook_mod():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "tools" / "masa_hook.py"
    spec = importlib.util.spec_from_file_location("masa_hook_p27", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hook_server(handler_fn, count: int):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("content-length", 0)))
            code = handler_fn(self.headers.get("x-masa-token"))
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=lambda: [srv.handle_request() for _ in range(count)], daemon=True)
    th.start()
    return srv, th


def test_hook_eski_ortam_tokeni_dosyayi_ezmez_ve_401de_taze_token(tmp_path: Path, monkeypatch, capsys, daemon_lock):
    import io
    mh = _hook_mod()
    djson = tmp_path / "daemon.json"
    seen: list = []

    def handler(tok):
        seen.append(tok)
        if tok == "yeni":
            return 200
        djson.write_text(json.dumps({"port": srv.server_port, "token": "yeni"}), encoding="utf-8")  # daemon yeniden başladı
        return 401

    srv, th = _hook_server(handler, 2)
    monkeypatch.setenv("MASA_TOKEN", "ortamdaki-eski")
    djson.write_text(json.dumps({"port": srv.server_port, "token": "eski"}), encoding="utf-8")
    daemon_lock(djson)
    mh.send_hook(io.StringIO('{"session_id": "s", "hook_event_name": "Stop"}'), daemon_json=djson, timeout=2, env={})
    th.join(timeout=3)
    srv.server_close()
    assert seen == ["eski", "yeni"] and capsys.readouterr().out == "{}"


def test_hook_tokensiz_istek_gondermez(tmp_path: Path, capsys):
    import io
    mh = _hook_mod()
    seen: list = []
    srv, th = _hook_server(lambda tok: seen.append(tok) or 200, 1)
    djson = tmp_path / "daemon.json"
    djson.write_text(json.dumps({"port": srv.server_port}), encoding="utf-8")
    mh.send_hook(io.StringIO('{"session_id": "s", "hook_event_name": "Stop"}'), daemon_json=djson, timeout=0.5, env={})
    srv.server_close()
    assert seen == [] and capsys.readouterr().out == "{}"


# --- C3: kilitli release\masa.exe derlemeyi sessizce deps\ altında bırakmaz ---

def test_derle_yerlestir_guncel_kilitli_ve_yok(tmp_path: Path, monkeypatch):
    import importlib.util
    import os
    import shutil
    path = Path(__file__).resolve().parents[2] / "tools" / "derle.py"
    spec = importlib.util.spec_from_file_location("derle_p27", path)
    derle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(derle)
    rel = tmp_path / "release"
    assert derle.yerlestir(tmp_path) == ("yok", None)
    (rel / "deps").mkdir(parents=True)
    (rel / "deps" / "masa.exe").write_bytes(b"yeni")
    assert derle.yerlestir(tmp_path) == ("guncel", rel / "masa.exe") and (rel / "masa.exe").read_bytes() == b"yeni"
    (rel / "deps" / "masa.exe").write_bytes(b"daha-yeni")
    os.utime(rel / "masa.exe", (1, 1))
    real = shutil.copy2

    def kilitli(src, dst, *a, **k):
        if Path(dst).name == "masa.exe":
            raise PermissionError("kilitli")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(derle.shutil, "copy2", kilitli)
    durum, exe = derle.yerlestir(tmp_path)
    assert (durum, exe.name) == ("yan-kopya", "masa-yeni.exe") and exe.read_bytes() == b"daha-yeni"
    assert (rel / "masa.exe").read_bytes() == b"yeni"


# --- arkadas-hata(2): eski terminal / şef geri yükleme sertleştirmesi ---

def test_sef_klasoru_eksikse_guncel_chef_cwd_kullanilir(tmp_path: Path):
    db = _db(tmp_path)
    chef = tmp_path / "sef-guncel"
    chef.mkdir()
    cfg = SimpleNamespace(
        profiles={"claude": {}, "claude-surdur": {}},
        accounts=(),
        chef_cwd=chef,
    )
    k = LayoutKeeper(Hub(), db, SimpleNamespace(terminals={}), cfg, lambda: {}, home=tmp_path / "home")
    _pending(db, [_item("s1", "claude", title="Claude · Şef", cwd=str(tmp_path / "eski-silinmis"))])
    offer = k.offer()
    assert offer is not None and len(offer.items) == 1
    it = offer.items[0]
    assert it.problem is None
    assert it.cwd == str(chef)
    assert it.note is not None
    assert "oturum kimliği yok" not in it.note
    assert "yeni oturumla açılacak" in it.note


def test_hooksiz_claude_oturumu_son_jsonl_ile_bulunur_ve_gizlide_aranmaz(tmp_path: Path):
    import os
    import time

    db = _db(tmp_path)
    home = tmp_path / "home"
    cwd = tmp_path / "proje"
    cwd.mkdir()
    pdir = home / ".claude" / "projects" / account_info.project_dir_name(cwd)
    pdir.mkdir(parents=True)
    now_ms = int(time.time() * 1000)
    old_f = pdir / f"{SID2}.jsonl"
    old_f.write_text("{}\n", encoding="utf-8")
    os.utime(old_f, ((now_ms - 3600_000) / 1000.0, (now_ms - 3600_000) / 1000.0))
    new_f = pdir / f"{SID}.jsonl"
    new_f.write_text("{}\n", encoding="utf-8")

    k = _keeper(tmp_path, db)
    _pending(db, [
        _item("a", "claude", cwd=str(cwd), session_id=None, started_at=now_ms - 10_000),
        _item("b", "claude", cwd=str(cwd), session_id=None, started_at=now_ms - 10_000, hidden=True),
    ])
    offer = k.offer()
    by = {i.key: i for i in offer.items}
    assert by["a"].resume is True and by["a"].problem is None and by["a"].note is None
    assert by["b"].resume is False and "oturum kimliği yok" not in (by["b"].note or "")


def test_open_restored_surdurme_profili_yoksa_veya_sid_yoksa_claude_ile_acar(tmp_path: Path):
    async def go():
        started: list[tuple[str, dict]] = []
        cfg = SimpleNamespace(
            profiles={"claude": {"command": "pwsh"}, "claude-surdur": {"command": "pwsh"}, "claude-ilk": {"command": "pwsh"}},
            accounts=(),
            max_terminals=8,
            max_exited=8,
            host="127.0.0.1",
            port=1,
            vault_root=tmp_path,
            chef_cwd=tmp_path,
        )
        m = TerminalManager(cfg, Hub())

        async def fake_start(params, _profile, cwd, _acc, extra_env=None):
            started.append((params.profile, dict(extra_env or {})))
            term = Terminal("t-new", "l-new", params.project_id, params.profile, cwd, FakeSession())  # type: ignore[arg-type]
            m.terminals[term.id] = term
            return term.model()

        m._start = fake_start  # type: ignore[method-assign]
        # 1) claude-surdur kaydedilmiş ama resume_sid yoksa düz 'claude' açılır (claude -c değil)
        item_no_sid = p.RestoreItem(key="k1", profile="claude-surdur", title="Claude · Şef", cwd=str(tmp_path), resume=False)
        await m.open_restored(item_no_sid, None)
        assert started[-1] == ("claude", {})

        # 2) claude-surdur profili yoksa resume_sid olsa bile 'claude' profiline güvenli düşer
        cfg.profiles.pop("claude-surdur")
        item_with_sid = p.RestoreItem(key="k2", profile="claude", title="Claude · Şef", cwd=str(tmp_path), resume=True)
        await m.open_restored(item_with_sid, SID)
        assert started[-1] == ("claude", {})

    asyncio.run(go())


@pytest.mark.parametrize("user_title", [None, "Ödev"])
def test_oturumsuz_geri_gelen_claude_basligi_yalniz_kullanici_adinda_sabit_kalir(tmp_path: Path, user_title):
    """Konuşması olmadan geri gelen Claude terminali yeni konuşmanın başlığını alabilmeli."""
    cfg = SimpleNamespace(profiles={"claude": {"command": "pwsh"}}, accounts=(), max_terminals=8, max_exited=8,
                          host="127.0.0.1", port=1, vault_root=tmp_path, chef_cwd=tmp_path)
    m = TerminalManager(cfg, Hub())

    async def fake_start(params, _profile, cwd, _acc, extra_env=None):
        term = Terminal("t-new", "l-new", params.project_id, params.profile, cwd, FakeSession())  # type: ignore[arg-type]
        m.terminals[term.id] = term
        return term.model()

    m._start = fake_start  # type: ignore[method-assign]
    item = p.RestoreItem(key="k1", profile="claude", title="Claude · Şef", user_title=user_title, cwd=str(tmp_path),
                         resume=False)
    model = asyncio.run(m.open_restored(item, None))
    term = m.terminals["t-new"]
    term.last_session_id = SID  # kullanıcı yazınca hook yeni oturumu bağlar
    assert model.title == (user_title or "Claude · Şef")
    assert m._can_auto_title(term) is (user_title is None)
