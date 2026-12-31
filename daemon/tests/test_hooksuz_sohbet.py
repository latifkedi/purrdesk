"""Hook kurulu olmayan bilgisayar: sohbet görünümü oturumu Claude Code'un kendi dosyalarından tanır ve dökümü okur.

31.12.2026, Cebrail: terminalde Claude ile konuşurken sohbet görünümüne geçince ekran boş kalıyor, yazılamıyordu.
Nedeni: Purrdesk oturumu yalnız hook'tan öğreniyordu, Setup ise hook kurmuyor."""

import asyncio
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

from masa_daemon import protocol as p
from masa_daemon.agents import AgentRegistry, claude, oturum_dosyalari
from masa_daemon.sohbet.adapters import ClaudeParser
from masa_daemon.sohbet.canli import LiveTranscripts, setup_canli
from masa_daemon.ws_control import ControlError, ControlHub

SID = "8730a115-5dba-4730-a3ba-a2fd6b1b04f2"
SID2 = "40c94cb5-f355-4346-a737-6df893a7dd17"


@pytest.fixture
def surec():
    """Terminaldeki `claude` yerine geçen, yaşayan süreçler."""
    acik: list[subprocess.Popen] = []

    def ac() -> int:
        acik.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return acik[-1].pid

    yield ac
    for x in acik:
        x.kill()
        x.wait()


def _yaz(config, pid: int, sid: str = SID, status: str | None = "idle", at: int = 0, **ek):
    d = config / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    row = {"pid": pid, "sessionId": sid, "cwd": "C:\\kod\\alfa", "kind": "interactive", "startedAt": 9_999_999_999_999, **ek}
    if status:
        row |= {"status": status, "statusUpdatedAt": at}
    (d / f"{pid}.json").write_text(json.dumps(row), "utf-8")
    (d / f"{pid}.abc.key").write_text("okunmamalı", "utf-8")


def _kayit(dirs, pids: dict[str, int], ajan: str | None = "claude", cli=lambda: pytest.fail("komutla sorulmamalı")):
    saat = SimpleNamespace(ms=int(time.time() * 1000))
    reg = AgentRegistry(ControlHub("t", {"x"}, "0"), now_fn=lambda: saat.ms, probe_fn=cli)
    terms = {t: SimpleNamespace(id=t, launch_id=f"l-{t}", project_id=None, session=SimpleNamespace(exited=False)) for t in pids}
    reg.get_terminal = terms.get
    reg.terminal_pids = lambda: dict(pids)
    reg.session_dirs = lambda: list(dirs)
    asil = reg._trees.scan
    reg._trees.scan = lambda roots: (asil(roots)[0], dict.fromkeys(roots, ajan))
    return reg, saat


def _tur(reg):
    asyncio.run(reg.poll_once())
    return {a.session_id: a for a in reg.list()}


def test_hooksuz_oturum_terminaline_baglanir_ve_durumu_izlenir(tmp_path, surec):
    pid = surec()
    reg, saat = _kayit([tmp_path], {"t1": pid})
    gorulen, surecler = [], []
    reg.on_session = lambda lid, sid: gorulen.append((lid, sid))
    reg.on_process = lambda tid, a: surecler.append((tid, a))
    _yaz(tmp_path, pid, at=10)
    a = _tur(reg)[SID]
    assert (a.terminal_id, a.state, a.attention, a.turns_done) == ("t1", "your_turn", False, 0)
    assert gorulen == [("l-t1", SID)] and surecler == [("t1", "claude")]
    assert reg._waiting_terms == {"t1"}  # hook gelmiyor: sık yoklanır

    _yaz(tmp_path, pid, status="busy", at=20)
    assert _tur(reg)[SID].state == "running"
    _yaz(tmp_path, pid, status="waiting", at=30, waitingFor="permission prompt")
    a = _tur(reg)[SID]
    assert (a.state, a.attention) == ("permission", True)
    _yaz(tmp_path, pid, status="busy", at=40)
    assert _tur(reg)[SID].attention is False
    saat.ms += 100  # "idle" kesindir, beklenmez: sıradaki istem hemen gidebilsin
    _yaz(tmp_path, pid, status="idle", at=50)
    a = _tur(reg)[SID]
    assert (a.state, a.attention, a.turns_done) == ("your_turn", True, 1)


def test_iki_yoklama_arasina_sigan_tur_da_sayilir(tmp_path, surec):
    pid = surec()
    reg, _ = _kayit([tmp_path], {"t1": pid})
    _yaz(tmp_path, pid, at=10)
    _tur(reg)
    assert _tur(reg)[SID].turns_done == 0
    _yaz(tmp_path, pid, at=25)
    assert _tur(reg)[SID].turns_done == 1
    assert _tur(reg)[SID].turns_done == 1


def test_clear_yeni_oturuma_gecer_ve_resume_kapanani_yeniden_acar(tmp_path, surec):
    pid = surec()
    reg, _ = _kayit([tmp_path], {"t1": pid}, cli=lambda: None)
    _yaz(tmp_path, pid, at=10)
    _tur(reg)
    _yaz(tmp_path, pid, SID2, at=10)
    son = _tur(reg)
    assert son[SID2].terminal_id == "t1" and (SID not in son or son[SID].state == "interrupted")
    # /exit, sonra aynı kabukta `claude --resume`: yeni süreç, aynı oturum
    (tmp_path / "sessions" / f"{pid}.json").unlink()
    pid2 = surec()
    reg._agents[SID2].pid = 2**22 + 1  # süreç kapandı
    assert _tur(reg)[SID2].state == "interrupted"
    reg.terminal_pids = lambda: {"t1": pid2}
    _yaz(tmp_path, pid2, SID2, at=90)
    a = _tur(reg)[SID2]
    assert (a.terminal_id, a.state) == ("t1", "your_turn")


def test_hookla_kapanan_oturum_kapanista_geri_acilmaz_surdurulunce_acilir(tmp_path, surec):
    pid = surec()
    reg, saat = _kayit([tmp_path], {"t1": pid})
    for ad in ("SessionStart", "SessionEnd"):
        ev = claude.to_event({"session_id": SID, "hook_event_name": ad}, saat.ms)
        reg.apply(ev, terminal_id="t1", launch_id="l-t1")
    _yaz(tmp_path, pid, startedAt=saat.ms - 500, status="idle", at=5)
    assert SID not in _tur(reg)  # süreç kapanırken dosyası kısa süre daha durur
    _yaz(tmp_path, pid, startedAt=saat.ms + 5000, status="idle", at=5)
    assert _tur(reg)[SID].terminal_id == "t1"


def test_baska_hesabin_oturumu_yalniz_purrdesk_terminalindeyse_gorunur(tmp_path, surec):
    ici, disi = surec(), surec()
    reg, _ = _kayit([tmp_path / "a", tmp_path / "b"], {"t1": ici})
    _yaz(tmp_path / "b", ici, at=10)
    _yaz(tmp_path / "b", disi, SID2, at=10)
    assert set(_tur(reg)) == {SID}
    _yaz(tmp_path / "a", disi, SID2, at=10)
    assert set(_tur(reg)) == {SID, SID2}


def test_dosya_yazmayan_eski_surumde_komutla_sorulur(tmp_path, surec):
    pid = surec()
    sorulan = []

    def cli():
        sorulan.append(1)
        return [{"sessionId": SID, "pid": pid, "status": "idle", "cwd": "C:\\kod"}]

    reg, _ = _kayit([tmp_path], {"t1": pid}, cli=cli)
    assert _tur(reg)[SID].terminal_id == "t1" and sorulan == [1]


def test_sureci_ogrenilmeden_coken_hooklu_ajan_calisiyor_kalmaz(tmp_path, surec):
    """Açılıp birkaç saniyede habersiz çöken ajanın süreç numarası bilinmezdi: sonsuza dek "çalışıyor" görünürdü."""
    pid = surec()
    reg, saat = _kayit([tmp_path], {"t1": pid}, cli=list)
    agac = reg._trees.scan
    for ad in ("SessionStart", "UserPromptSubmit"):
        reg.apply(claude.to_event({"session_id": SID, "hook_event_name": ad}, saat.ms), terminal_id="t1", launch_id="l-t1")
    assert _tur(reg)[SID].state == "running"
    reg._trees.scan = lambda roots: ({}, dict.fromkeys(roots))
    assert _tur(reg)[SID].state == "running"  # süreç bir taramada okunamamış olabilir
    reg._trees.scan = agac
    assert _tur(reg)[SID].state == "running"
    reg._trees.scan = lambda roots: ({}, dict.fromkeys(roots))
    _tur(reg)
    assert _tur(reg)[SID].state == "interrupted" and not reg.attention()


def test_oturum_dosyasi_bozuk_olu_ve_anahtar_dosyalari_atlanir(tmp_path, surec):
    assert oturum_dosyalari.read_sessions([tmp_path]) is None
    pid = surec()
    _yaz(tmp_path, pid)
    d = tmp_path / "sessions"
    (d / "1.json").write_text("{yarım", "utf-8")
    (d / "2.json").write_text(json.dumps({"pid": 2**22 + 5, "sessionId": SID2}), "utf-8")
    (d / "3.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": SID2, "startedAt": 1000}), "utf-8")  # kimliği başkası aldı
    assert [x["sessionId"] for x in oturum_dosyalari.read_sessions([tmp_path])] == [SID]


@pytest.mark.parametrize("ad,komut,beklenen", [
    ("claude.exe", (), "claude"), ("codex", (), "codex"), ("pwsh.exe", (), None), ("git.exe", ("git", "claude"), None),
    ("node.exe", ("node", r"C:\npm\node_modules\@anthropic-ai\claude-code\cli.js"), "claude"),
    ("node.exe", ("node", "/usr/lib/node_modules/@openai/codex/bin/codex.js"), "codex"),
    ("node.exe", ("node", "server.js"), None)])
def test_ajan_sureci_adindan_taninir(ad, komut, beklenen):
    assert oturum_dosyalari.agent_of(ad, komut) == beklenen


def test_surec_agaci_torunlari_bulur_ve_tarama_basina_bir_kez_listelenir(monkeypatch):
    kod = "import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','input()'],stdin=subprocess.PIPE); print(p.pid,flush=True); input()"
    kok = [subprocess.Popen([sys.executable, "-c", kod], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(3)]
    try:
        torun = [int(x.stdout.readline()) for x in kok]
        kac = []
        asil = psutil._ppid_map
        monkeypatch.setattr(psutil, "_ppid_map", lambda: kac.append(1) or asil())
        pids, _ = oturum_dosyalari.ProcessTrees().scan({f"t{i}": x.pid for i, x in enumerate(kok)})
        for i, x in enumerate(kok):
            assert pids[x.pid] == pids[torun[i]] == f"t{i}"
        assert len(kac) == 1
        monkeypatch.delattr(psutil, "_ppid_map")  # psutil bu iç işlevi kaldırırsa açık yoldan sürer
        monkeypatch.setattr(psutil.Process, "children", lambda self, recursive=False: [])
        assert oturum_dosyalari.ProcessTrees().scan({"t0": kok[0].pid})[0] == {kok[0].pid: "t0"}
    finally:
        for x in kok:
            for c in psutil.Process(x.pid).children():
                c.kill()
            x.kill()
            x.communicate()


# --- döküm ---


def _satir(rol: str, icerik, **ek) -> str:
    return json.dumps({"type": rol, "cwd": "C:\\kod\\alfa", "timestamp": "2026-12-31T16:00:00Z",
                       "message": {"role": rol, "content": icerik}, **ek}, ensure_ascii=False) + "\n"


def _iste(live, **ek):
    return live.get(p.TerminalTranscriptParams(id="t1", provider="claude", session_id=SID, **ek))


def test_canli_dokum_artimli_okunur_yarim_satir_beklenir(tmp_path):
    f = tmp_path / f"{SID}.jsonl"
    live = LiveTranscripts(lambda *_: f if f.is_file() else None, "kasa")
    assert _iste(live).found is False
    f.write_text(_satir("user", "merhaba") + _satir("assistant", [{"type": "text", "text": "selam"}]), "utf-8")
    d = _iste(live)
    assert [(m.role, m.text) for m in d.messages] == [("user", "merhaba"), ("assistant", "selam")] and d.total == 2
    yeni = _satir("user", "çok sağ ol")
    with f.open("a", encoding="utf-8") as h:
        h.write(yeni[:40])
    assert _iste(live, offset=2).messages == []
    with f.open("a", encoding="utf-8") as h:
        h.write(yeni[40:])
    d = _iste(live, offset=2)
    assert [(m.idx, m.text) for m in d.messages] == [(2, "çok sağ ol")] and not d.more
    f.write_text(_satir("user", "baştan"), "utf-8")  # dosya yeniden yazıldı
    assert [m.text for m in _iste(live).messages] == ["baştan"]


def test_oturum_baska_hesaba_tasininca_yeni_kopya_okunur(tmp_path):
    eski, yeni = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    eski.write_text(_satir("user", "ilk"), "utf-8")
    yer = [eski]
    live = LiveTranscripts(lambda *_: yer[0], "kasa")
    assert _iste(live).total == 1
    yeni.write_text(_satir("user", "ilk") + _satir("user", "öteki hesapta"), "utf-8")
    yer[0] = yeni
    assert [m.text for m in _iste(live, offset=1).messages] == ["öteki hesapta"]


def test_kendi_yanitladigi_komutlar_canli_dokumde_var_arsivde_yok(tmp_path):
    f = tmp_path / "s.jsonl"
    rows = [{"type": "system", "subtype": "local_command", "content": "<command-name>/context</command-name>"},
            {"type": "system", "subtype": "local_command", "content": "<local-command-stdout>Bağlam %1</local-command-stdout>"},
            {"type": "system", "subtype": "informational", "level": "warning", "content": "Unknown command: /yok"},
            {"type": "system", "subtype": "turn_duration", "durationMs": 5}]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")
    got = _iste(LiveTranscripts(lambda *_: f, "kasa")).messages
    assert [m.text for m in got] == ["<command-name>/context</command-name>", "<local-command-stdout>Bağlam %1</local-command-stdout>",
                                     "<local-command-stdout>Unknown command: /yok</local-command-stdout>"]
    arsiv = ClaudeParser("kasa")
    for line in f.read_bytes().splitlines():
        arsiv.feed(line)
    assert arsiv.messages == []


def test_rewind_ile_geri_alinan_mesajlar_bildirilir_paralel_araclar_sayilmaz(tmp_path):
    """Gerçek 2.1.358 dökümü: /rewind satır silmez, sonraki istem geri dönülen satıra (ilk isteme dönülünce hiçbirine) bağlanır."""
    f = tmp_path / f"{SID}.jsonl"
    live = LiveTranscripts(lambda *_a: f, "Vault")
    arac = [{"type": "tool_use", "id": "x1", "name": "Read", "input": {}}]
    sonuc = [{"type": "tool_result", "tool_use_id": "x1", "content": "tamam"}]
    f.write_text(_satir("user", "bir", uuid="a", parentUuid=None) + _satir("assistant", arac, uuid="b", parentUuid="a")
                 + _satir("assistant", "yanıt 1", uuid="c", parentUuid="b") + _satir("user", sonuc, uuid="d", parentUuid="b")
                 + _satir("user", "iki", uuid="e", parentUuid="c"), "utf-8")
    assert "rewind" not in [m.tool_name for m in _iste(live).messages]
    with f.open("a", encoding="utf-8") as h:
        h.write(_satir("user", "üç", uuid="g", parentUuid="c"))
    m = _iste(live).messages
    geri = next(x for x in m if x.tool_name == "rewind")
    assert (geri.role, m[-1].text) == ("system", "üç") and m[int(geri.text) - 1].text == "yanıt 1"
    with f.open("a", encoding="utf-8") as h:
        h.write(_satir("user", "baştan", uuid="h", parentUuid=None))
    assert [x.text for x in _iste(live).messages if x.tool_name == "rewind"][-1] == "0"


def test_canli_dokum_sirri_maskeler_ozel_klasoru_gostermez(tmp_path):
    f = tmp_path / f"{SID}.jsonl"
    live = LiveTranscripts(lambda *_: f, "kasa")
    sir = "sk-ant-" + "api03-" + "a1B2" * 12
    f.write_text(_satir("user", f"anahtar {sir}"), "utf-8")
    assert sir not in _iste(live).messages[0].text
    f.write_text(_satir("user", "x").replace("C:\\\\kod\\\\alfa", "C:\\\\kasa\\\\ozel\\\\gunluk"), "utf-8")
    d = _iste(live)
    assert (d.found, d.private, d.messages) == (False, True, [])


def test_ajanin_tarayicida_yazdigi_sifre_sohbette_gizlenir(tmp_path):
    f = tmp_path / f"{SID}.jsonl"
    adim = {"adimlar": [{"islem": "yaz", "ref": "e1", "metin": "cebrail"}, {"islem": "yaz", "ref": "e2", "gizli_metin": "Kedi1234"}]}
    f.write_text(_satir("assistant", [{"type": "tool_use", "id": "t1", "name": "mcp__masa__masa_tarayici_islem", "input": adim}]), "utf-8")
    girdi = _iste(LiveTranscripts(lambda *_: f, "kasa")).messages[0].tool_input_json
    assert "Kedi1234" not in girdi and "cebrail" in girdi and "•••" in girdi


def test_dokum_yalniz_o_terminalin_oturumu_icin_verilir(tmp_path):
    cfg = tmp_path / ".claude" / "projects" / "x"
    cfg.mkdir(parents=True)
    (cfg / f"{SID}.jsonl").write_text(_satir("user", "merhaba"), "utf-8")
    term = SimpleNamespace(id="t1", cwd=tmp_path, hidden=False, session_ids={SID})
    terminals = SimpleNamespace(get=lambda t: term if t == "t1" else None, session_file=lambda *_: None)
    kayitli = {}
    app = SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(accounts=(), vault_root=tmp_path / "kasa"), terminals=terminals,
                                                hub=SimpleNamespace(register=kayitli.__setitem__)))
    setup_canli(app, tmp_path)

    def sor(sid):
        return asyncio.run(kayitli["sohbet.canli"](p.TerminalTranscriptParams(id="t1", provider="claude", session_id=sid)))

    assert [m.text for m in sor(SID).messages] == ["merhaba"]
    with pytest.raises(ControlError):
        sor(SID2)
    term.hidden = True
    with pytest.raises(ControlError):
        sor(SID)


def test_yeni_terminalde_ajan_sik_aranir_sonra_olagan_araliga_doner():
    reg = AgentRegistry(ControlHub("t", {"x"}, "0"), poll_interval=5.0)
    reg._polled_at = 100.0
    assert not reg._poll_due(101.0)
    reg.terminal_pids = lambda: {"t1": 10}
    assert reg._poll_due(102.0) and reg._poll_due(121.0)
    reg._polled_at = 121.0
    assert not reg._poll_due(123.0) and reg._poll_due(126.0)


def test_hooksuz_istem_ve_tur_sonu_terminale_bildirilir(tmp_path, surec):
    """ "Mühürle ve kapat" tur sonunu bekler; hook'suz bilgisayarda bu haber gelmediği için süresi dolana dek açık kalıyordu."""
    pid = surec()
    reg, _ = _kayit([tmp_path], {"t1": pid})
    olay = []
    reg.on_state = lambda tid, durum, tur: olay.append((durum, tur))
    for durum, at, ek in (("idle", 10, {}), ("busy", 20, {}), ("waiting", 30, {"waitingFor": "permission prompt"}), ("busy", 40, {}),
                          ("idle", 50, {}), ("idle", 60, {}), ("waiting", 70, {"waitingFor": "dialog open"})):
        _yaz(tmp_path, pid, status=durum, at=at, **ek)
        _tur(reg)
    assert olay[-2:] == [("running", "prompt"), ("your_turn", "turn.end")]  # yoklama arasına sığan tur
    assert ("running", "prompt") in olay and [t for _, t in olay].count("turn.end") == 2
    assert [t for d, t in olay if d == "permission"] == ["ask"]


def test_hooksuz_tur_limitle_biterse_hata_olur_istem_gelince_kalkar(tmp_path, surec):
    """Otomatik hesap geçişi ve limit sonrası sürdürme "tur hatayla bitti" bilgisine bakar; hook'suz bilgisayarda hiç gelmiyordu."""
    pid = surec()
    reg, _ = _kayit([tmp_path], {"t1": pid})
    dokum = tmp_path / "d.jsonl"
    reg.session_file = lambda tid, sid: dokum
    olay = []
    reg.on_state = lambda tid, durum, tur: olay.append(tur)
    hata = _satir("assistant", [{"type": "text", "text": "You've hit your limit"}], isApiErrorMessage=True, error="rate_limit")
    dokum.write_text(_satir("user", "iş") + hata, "utf-8")
    for durum, at in (("idle", 10), ("busy", 20), ("idle", 30)):
        _yaz(tmp_path, pid, status=durum, at=at)
        a = _tur(reg)[SID]
    assert (a.state, a.error_reason, a.attention, a.turns_done) == ("error", "rate_limit", True, 0)
    assert "turn.error" in olay and "turn.end" not in olay
    assert _tur(reg)[SID].state == "error"  # yoklama hatayı silmez
    _yaz(tmp_path, pid, status="idle", at=35)  # iki yoklama arasında yine hatayla biten tur
    assert (_tur(reg)[SID].state, olay.count("turn.error")) == ("error", 2)
    dokum.write_text(dokum.read_text("utf-8") + _satir("user", "sonra") + _satir("assistant", [{"type": "text", "text": "You've hit your limit yazısı dosyada geçiyor"}]), "utf-8")
    for durum, at in (("busy", 40), ("idle", 50)):
        _yaz(tmp_path, pid, status=durum, at=at)
        a = _tur(reg)[SID]
    assert (a.state, a.error_reason) == ("your_turn", None) and olay.count("turn.end") == 1


def test_surdurulen_oturum_ilk_tustan_once_bilinir_ve_yeni_terminale_gecer(tmp_path, surec):
    """Limit dolunca öteki hesapta sürdürülen oturum: eski terminaldeki Claude hâlâ açık, yenisi dosyasını henüz yazmadı."""
    eski, yeni = surec(), surec()
    reg, saat = _kayit([tmp_path], {"t1": eski, "t2": yeni}, cli=lambda: None)
    _yaz(tmp_path, eski, at=10, startedAt=saat.ms)
    assert _tur(reg)[SID].terminal_id == "t1"
    asil, dogum = reg._trees.scan, saat.ms + 1000

    def scan(roots):
        got = asil(roots)
        reg._trees.resumed = [(yeni, SID, dogum)]
        return got

    reg._trees.scan = scan
    saat.ms += 2000
    assert _tur(reg)[SID].terminal_id == "t1"  # henüz açılıyor
    saat.ms += 5000
    a = _tur(reg)[SID]
    assert (a.terminal_id, a.state, a.attention) == ("t2", "your_turn", False)
    assert _tur(reg)[SID].terminal_id == "t2"  # eskisi geri almaz


@pytest.mark.parametrize(("komut", "beklenen"), [
    (["claude", "--resume", SID], SID), (["node", "cli.js", "-r", SID.upper()], SID), (["claude", f"--resume={SID}"], SID),
    (["claude", "--resume", SID, "--fork-session"], None), (["claude", "--resume"], None), (["claude", SID], None)])
def test_surdurulen_oturum_kimligi_komut_satirindan(komut, beklenen):
    assert oturum_dosyalari.resumed_session(komut) == beklenen
