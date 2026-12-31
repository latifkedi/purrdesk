"""P28 — Antigravity satırı: agy hook eşlemesi, konuşma db yoklaması, terminal eşleme, hooks.json kurulumu, Codex.

Fixture yükleri sahtedir (gerçek konuşma içeriği yok); db şeması gerçek agy konuşma dosyasının şemasıdır.
"""

import asyncio
import http.server
import importlib.util
import io
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config
from masa_daemon.agents import AgentRegistry, antigravity as agy, codex
from masa_daemon.app import create_app
from masa_daemon.ws_control import ControlHub

TOKEN = "gizli-p28-token-112233"
HOST = "127.0.0.1:8770"
ROOT = Path(__file__).resolve().parents[2]
SID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


def _load_masa_hook():
    spec = importlib.util.spec_from_file_location("masa_hook_p28", ROOT / "tools" / "masa_hook.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _db(path: Path, steps: list[tuple[int, int]]) -> Path:
    """Gerçek agy şemasıyla (yalnız steps) sahte konuşma db'si: [(step_type, status)]."""
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE `steps` (`idx` integer,`step_type` integer NOT NULL DEFAULT 0,`status` integer NOT NULL "
                "DEFAULT 0,`has_subtrajectory` numeric NOT NULL DEFAULT false,`metadata` blob,`error_details` blob,"
                "`permissions` blob,`task_details` blob,`render_info` blob,`step_payload` blob,"
                "`step_format` integer NOT NULL DEFAULT 0,PRIMARY KEY (`idx`))")
    con.executemany("INSERT INTO steps (idx, step_type, status) VALUES (?, ?, ?)",
                    [(i, t, s) for i, (t, s) in enumerate(steps)])
    con.commit()
    con.close()
    return path


@dataclass
class _Sess:
    exited: bool = False


@dataclass
class _Term:
    id: str
    profile: str
    cwd: str
    started_at: int
    launch_id: str = "l1"
    project_id: str | None = "masa"
    session: _Sess = field(default_factory=_Sess)


def _reg(now: list[int]) -> AgentRegistry:
    return AgentRegistry(ControlHub(TOKEN, {HOST}, "0.1.0"), now_fn=lambda: now[0], probe_fn=lambda: None)


# --- 1. hook eşlemesi ---


def test_agy_hook_eslemesi_ve_icerik_suzgeci():
    def ev(name, **kw):
        return agy.to_event({"conversationId": SID, "_masa_event": name, **kw}, 1)

    assert ev("SessionStart").kind == "session.start"
    assert ev("PreInvocation", lastUserInput="gizli soru").kind == "prompt"
    e = ev("PreToolUse", toolName="run_command", toolArgs="rm -rf /")
    assert e.kind == "tool.start" and e.detail == {"tool_name": "run_command"} and e.provider == "antigravity"
    assert ev("PostToolUse", toolResultIsError=True).kind == "tool.error"
    assert ev("PostToolUse").kind == "tool.end"
    assert ev("Stop").kind == "turn.end"
    assert ev("Stop", terminationReason="TERMINATION_REASON_ERROR").kind == "turn.error"
    assert ev("PostInvocation") is None and ev("Bilinmeyen") is None
    # kimlik yedek alanlardan da alınır; yol/boşluk içeren araç adı düşer
    alt = agy.to_event({"cascadeId": "c-1", "_masa_event": "PreToolUse", "toolName": "C:\\x y"}, 1)
    assert alt.session_id == "c-1" and alt.detail == {}
    for bad in ({"_masa_event": "Stop"}, {"conversationId": SID}, {"conversationId": "a b", "_masa_event": "Stop"}, []):
        with pytest.raises(agy.HookPayloadError):
            agy.to_event(bad, 1)


# --- 2. db durum eşlemesi (gerçek enum değerleri) ---


@pytest.mark.parametrize(("steps", "want"), [
    ([], None),
    ([(14, 3), (15, 3)], "your_turn"),           # tur bitti
    ([(14, 3), (15, 3), (17, 3)], "error"),      # ERROR_MESSAGE son adım
    ([(14, 3), (15, 8)], "running"),             # GENERATING
    ([(14, 3), (132, 2)], "tool"),               # araç RUNNING
    ([(14, 3), (132, 9)], "permission"),         # WAITING
    ([(14, 3), (132, 7), (15, 2)], "running"),   # araç hatası turu bitirmez
    ([(14, 3)], "running"),                      # istem yazıldı
    ([(14, 3), (15, 6)], "your_turn"),           # yanıt iptal edildi (Ada durdurdu): sıra sende
])
def test_db_durum_eslemesi(tmp_path: Path, steps, want):
    assert agy.read_db_state(_db(tmp_path / f"{SID}.db", steps)) == want


def test_db_yok_bozuk_ya_da_tablosuz_sessiz(tmp_path: Path):
    assert agy.read_db_state(tmp_path / "yok.db") is None
    bad = tmp_path / "bozuk.db"
    bad.write_bytes(b"bu bir sqlite degil" * 100)
    assert agy.read_db_state(bad) is None
    empty = tmp_path / "bos.db"
    sqlite3.connect(empty).close()
    assert agy.read_db_state(empty) is None


def test_db_yazma_kilidi_varken_okuma_atlanir_ya_da_gecer(tmp_path: Path):
    path = _db(tmp_path / f"{SID}.db", [(14, 3), (15, 3)])
    lock = sqlite3.connect(path, timeout=0)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        assert agy.read_db_state(path) in (None, "your_turn")  # kilitliyse None (tur atlanır), çökme yok
    finally:
        lock.rollback()
        lock.close()


# --- 3. yoklama: hook birincil, izin/hata yedekten, bayatlık ve agy kapalı ---


def test_yoklama_hook_taze_iken_yalniz_izin_hata_gecer():
    now = [100_000]
    reg = _reg(now)
    reg.apply(agy.to_event({"conversationId": SID, "_masa_event": "PreInvocation"}, now[0]))
    assert reg.list()[0].provider == "antigravity" and reg.list()[0].state == "running"
    now[0] += 1000
    assert reg.apply_polled("antigravity", SID, "your_turn", ts=now[0]) is None  # hook taze: yok sayılır
    m = reg.apply_polled("antigravity", SID, "permission", ts=now[0])
    assert m.state == "permission" and m.attention and reg.attention()[0].state == "permission"
    m = reg.apply_polled("antigravity", SID, "tool", ts=now[0] + 500)  # izin çözüldü
    assert m.state == "tool" and not m.attention
    now[0] += 60_000  # hook bayat: yoklama tam yetkili
    m = reg.apply_polled("antigravity", SID, "your_turn", ts=now[0])
    assert m.state == "your_turn" and m.attention


def test_ilk_goruste_sira_sende_dikkat_kaldirmaz_ve_kapanan_dirilmez():
    reg = _reg([0])
    m = reg.apply_polled("antigravity", "c1", "your_turn", ts=10)
    assert m.state == "your_turn" and not m.attention and m.terminal_id is None
    assert reg.apply_polled("antigravity", "yok", "ended", ts=10) is None  # bitmiş kayıt yaratılmaz
    reg.apply_polled("antigravity", "c1", "ended", ts=20)
    assert not reg.list()
    assert reg.apply_polled("antigravity", "c1", "your_turn", ts=30) is None   # kapanan diriltilmez
    assert reg.apply_polled("antigravity", "c1", "running", ts=40).state == "running"  # yeniden yazıldı: döner


def test_watcher_bayat_calisiyor_ve_agy_kapali(tmp_path: Path):
    now = [time.time()]
    reg = _reg([int(now[0] * 1000)])
    a = _db(tmp_path / "a.db", [(14, 3), (15, 8)])
    _db(tmp_path / "b.db", [(14, 3), (15, 3)])
    _db(tmp_path / "eski.db", [(14, 3), (15, 8)])
    old = now[0] - agy.ACTIVE_WINDOW_S - 60
    os.utime(tmp_path / "eski.db", (old, old))
    alive = [True]
    w = agy.AntigravityWatcher(reg, tmp_path, now_fn=lambda: now[0], proc_fn=lambda: alive[0])
    w.apply(*w.scan())
    states = {x.session_id: x.state for x in reg.list()}
    assert states == {"a": "running", "b": "your_turn"}  # pencere dışı dosya yoklanmaz
    # 11 dk değişmeyen "çalışıyor" bayat → bitti; sıra sende kalır
    stale = now[0] - agy.STALE_S - 60
    os.utime(a, (stale, stale))
    w.apply(*w.scan())
    assert {x.session_id: x.state for x in reg.list()} == {"b": "your_turn"}
    # agy kapandı: güncel kayıtlar da kapanır
    alive[0] = False
    now[0] += agy.STALE_S + 1
    reg.now_fn = lambda: int(now[0] * 1000)
    w.apply(*w.scan())
    assert reg.list() == []


def test_watcher_kok_yoksa_sessiz(tmp_path: Path):
    reg = _reg([0])
    w = agy.AntigravityWatcher(reg, tmp_path / "yok", proc_fn=lambda: True)
    w.apply(*w.scan())
    assert reg.list() == []


# --- 4. terminal eşleme: env yoksa cwd + zaman; birden çok pencere ---


def test_terminal_eslemesi_cwd_zaman_ve_mesgul_terminal(tmp_path: Path):
    reg = _reg([0])
    proj, other = tmp_path / "proje", tmp_path / "baska"
    proj.mkdir()
    other.mkdir()
    terms = {t.id: t for t in (
        _Term("t_eski", "agy", str(proj), 1_000), _Term("t_yeni", "agy", str(proj), 5_000),
        _Term("t_claude", "claude", str(proj), 6_000), _Term("t_baska", "agy", str(other), 7_000),
        _Term("t_gelecek", "agy", str(proj), 99_000))}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    assert reg.match_terminal("antigravity", str(proj / "alt"), 8_000) == "t_yeni"
    assert reg.match_terminal("antigravity", None, 8_000) == "t_baska"
    reg.apply_polled("antigravity", "c1", "running", ts=8_000, terminal_id="t_yeni")
    assert reg.list()[0].terminal_id == "t_yeni" and reg.list()[0].confidence == "certain"
    # ikinci pencere: meşgul terminal atlanır, bir öncekine düşer
    assert reg.match_terminal("antigravity", str(proj), 8_000) == "t_eski"
    terms["t_eski"].session.exited = True
    assert reg.match_terminal("antigravity", str(proj), 8_000) is None  # belirsiz/eşleşme yok → dış oturum
    assert reg.match_terminal("codex", str(proj), 8_000) is None


# --- 5. /hook/antigravity ucu ---


@pytest.fixture
def app(tmp_path: Path):
    return create_app(config.load_config(tmp_path, 8770), TOKEN)


def _post(client, payload, token=TOKEN, headers=None):
    hdrs = {"host": HOST, **({"x-masa-token": token} if token else {}), **(headers or {})}
    body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    return client.post("/hook/antigravity", content=body, headers=hdrs)


def test_hook_ucu_token_yuk_ve_terminal_basligi(app, tmp_path: Path):
    client = TestClient(app, base_url=f"http://{HOST}")
    assert _post(client, {"conversationId": SID, "_masa_event": "Stop"}, token=None).status_code == 401
    assert _post(client, {"conversationId": SID, "_masa_event": "Stop"}, token="yanlis").status_code == 401
    assert _post(client, b"{bozuk").status_code == 400
    assert _post(client, {"_masa_event": "Stop"}).status_code == 400
    assert _post(client, b"x" * (70 * 1024)).status_code == 413
    term = _Term("term_9", "agy", str(tmp_path), 0, launch_id="l9")
    app.state.agents.get_terminal = lambda tid: term if tid == "term_9" else None
    r = _post(client, {"conversationId": SID, "_masa_event": "SessionStart"},
              headers={"x-masa-terminal-id": "term_9", "x-masa-launch-id": "l9"})
    assert r.status_code == 200 and r.json() == {}
    _post(client, {"conversationId": SID, "_masa_event": "PreInvocation"})
    a = {x.session_id: x for x in app.state.agents.list()}[SID]
    assert a.provider == "antigravity" and a.terminal_id == "term_9" and a.state == "running"


def test_hook_ucu_basliksiz_cwd_ile_eslenir(app, tmp_path: Path):
    client = TestClient(app, base_url=f"http://{HOST}")
    term = _Term("term_c", "agy", str(tmp_path), 0)
    app.state.agents.terminals_list = lambda: [term]
    app.state.agents.get_terminal = lambda tid: term if tid == "term_c" else None
    _post(client, {"conversationId": "c-cwd", "_masa_event": "SessionStart", "workspacePaths": [str(tmp_path)]})
    assert {x.session_id: x.terminal_id for x in app.state.agents.list()}["c-cwd"] == "term_c"
    # Masa dışı klasör: eşleşme yok → dış oturum
    _post(client, {"conversationId": "c-dis", "_masa_event": "SessionStart", "workspacePaths": ["Z:\\baska"]})
    assert {x.session_id: x.terminal_id for x in app.state.agents.list()}["c-dis"] is None


# --- 6. masa_hook.py agy köprüsü ve hooks.json kurulumu ---


def test_masa_hook_agy_icerigi_atar_olay_adini_ekler(tmp_path: Path, capsys, daemon_lock):
    mh = _load_masa_hook()
    got: dict = {}

    class _H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got["path"] = self.path
            got["hdr"] = {k.lower(): v for k, v in self.headers.items()}
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    dj = tmp_path / "daemon.json"
    dj.write_text(json.dumps({"port": srv.server_port, "token": TOKEN}), encoding="utf-8")
    daemon_lock(dj)
    payload = {"conversationId": SID, "lastUserInput": "GIZLI", "toolArgs": "GIZLI", "toolName": "run_command",
               "workspacePaths": ["C:\\kod\\masa", "C:\\ikinci"], "invocationNum": 2}
    mh.send_hook(io.StringIO(json.dumps(payload)), daemon_json=dj, env={"MASA_TERMINAL_ID": "t1"},
                 agy_event="PreToolUse", timeout=2)
    srv.server_close()
    assert got["path"] == "/hook/antigravity" and got["hdr"]["x-masa-terminal-id"] == "t1"
    assert got["body"] == {"conversationId": SID, "toolName": "run_command", "invocationNum": 2,
                           "workspacePaths": ["C:\\kod\\masa"], "_masa_event": "PreToolUse"}
    assert "GIZLI" not in json.dumps(got["body"]) and capsys.readouterr().out == "{}"


def test_masa_hook_agy_daemon_kapali_sessiz(tmp_path: Path, capsys):
    mh = _load_masa_hook()
    dj = tmp_path / "daemon.json"
    dj.write_text(json.dumps({"port": 1, "token": TOKEN}), encoding="utf-8")
    assert mh.main(["agy", "Stop"], stdin=io.StringIO("bozuk{"), daemon_json=dj, timeout=0.05) == 0
    assert mh.main(["agy"], stdin=io.StringIO("{}"), daemon_json=dj, timeout=0.05) == 0
    assert capsys.readouterr().out == "{}{}"


def test_hooks_json_birlestirerek_kurulum_ve_kaldirma(tmp_path: Path):
    mh = _load_masa_hook()
    hp = tmp_path / "hooks.json"
    graf = {"vault-graf": {"SessionStart": [{"type": "command", "command": "python graf.py hook agy-start",
                                             "timeout": 10}]}}
    hp.write_text(json.dumps(graf), encoding="utf-8")
    backup = mh.install_agy_hooks(hp)
    data = json.loads(hp.read_text(encoding="utf-8"))
    assert backup is not None and json.loads(backup.read_text(encoding="utf-8")) == graf
    assert data["vault-graf"] == graf["vault-graf"]
    assert set(data["masa"]) == set(mh.AGY_EVENTS)
    assert all("masa_hook.py" in h[0]["command"] and h[0]["command"].endswith(f"agy {ev}")
               for ev, h in data["masa"].items())
    assert mh.install_agy_hooks(hp) is None  # ikinci kurulum değiştirmez, yedek çoğaltmaz
    assert mh.uninstall_agy_hooks(hp) is True
    assert json.loads(hp.read_text(encoding="utf-8")) == graf
    assert mh.uninstall_agy_hooks(hp) is False


def test_hooks_json_bozuksa_hicbir_sey_yazilmaz(tmp_path: Path, capsys):
    mh = _load_masa_hook()
    hp = tmp_path / "hooks.json"
    hp.write_text("{bozuk", encoding="utf-8")
    assert mh.main(["--install-agy", "--hooks", str(hp)]) == 1
    assert hp.read_text(encoding="utf-8") == "{bozuk" and list(tmp_path.iterdir()) == [hp]
    hp.write_text("[1, 2]", encoding="utf-8")
    assert mh.main(["--install-agy", "--hooks", str(hp)]) == 1
    # yoksa oluşturulur
    new = tmp_path / "alt" / "hooks.json"
    assert mh.main(["--install-agy", "--hooks", str(new)]) == 0 and "masa" in json.loads(new.read_text("utf-8"))


# --- 7. Codex okuyucu iskeleti ---


def _codex(root: Path, events: list[str], sid: str = "cx-1") -> Path:
    d = root / "2026" / "11" / "17"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"rollout-{sid}.jsonl"
    lines = [{"type": "session_meta", "payload": {"id": sid, "cwd": "C:\\kod"}}]
    lines += [{"type": "event_msg", "payload": {"type": e, "message": "GIZLI"}} for e in events]
    lines += [{"type": "response_item", "payload": {"type": "message"}}]
    f.write_text("\n".join(json.dumps(x) for x in lines) + "\n{yarim", encoding="utf-8")
    return f


def test_codex_okuyucu(tmp_path: Path):
    now = time.time()
    assert codex.scan(now, tmp_path / "yok") == []
    _codex(tmp_path, ["task_started", "exec_command_begin"], "a")
    _codex(tmp_path, ["task_started", "exec_approval_request"], "b")
    _codex(tmp_path, ["task_started", "task_complete"], "c")
    _codex(tmp_path, ["task_started", "error"], "d")
    old = _codex(tmp_path, ["task_started"], "e")
    os.utime(old, (now - codex.STALE_S - 5, now - codex.STALE_S - 5))
    got = {sid: (prov, st, cwd) for prov, sid, st, cwd in codex.scan(now, tmp_path)}
    assert got == {"a": ("codex", "tool", "C:\\kod"), "b": ("codex", "permission", "C:\\kod"),
                   "c": ("codex", "your_turn", "C:\\kod"), "d": ("codex", "error", "C:\\kod"),
                   "e": ("codex", "ended", "C:\\kod")}
    bad = tmp_path / "bozuk.jsonl"
    bad.write_text("bozuk\n", encoding="utf-8")
    assert codex.read_session(bad) is None


def test_ek_okuyucunun_birakan_oturumu_kapanir(tmp_path: Path):
    """Codex okuyucusu 30 dk'dan eski rollout'u döndürmez; 'sıra sende' durumundaki oturum hiç kapanmıyordu."""
    now = [time.time()]
    reg = _reg([int(now[0] * 1000)])
    bildirim = [[("codex", "cx-1", "your_turn", None)]]
    w = agy.AntigravityWatcher(reg, tmp_path, now_fn=lambda: now[0], proc_fn=lambda: False,
                               extra=[lambda _t: bildirim[0]])
    asyncio.run(w.poll_once())
    assert {x.session_id: x.state for x in reg.list()} == {"cx-1": "your_turn"}
    bildirim[0] = []  # pencereden çıktı
    asyncio.run(w.poll_once())
    assert all(x.session_id != "cx-1" or x.state == "ended" for x in reg.list())
    assert not [x for x in reg.list() if x.session_id == "cx-1" and x.state == "your_turn"]


def test_codex_64kb_ustu_session_meta_satiri_okunur(tmp_path: Path):
    """Talimat metni session_meta'ya girince ilk satır 64 KB'ı aşıyor, oturum hiç görünmüyordu."""
    d = tmp_path / "2026" / "12" / "19"
    d.mkdir(parents=True)
    meta = {"timestamp": "2026-12-19T10:00:00Z", "type": "session_meta",
            "payload": {"id": "uzun-1", "timestamp": "2026-12-19T10:00:00Z", "cwd": "C:\\kod \"tırnak\"",
                        "instructions": "x" * (codex.TAIL_BYTES + 5000)}}
    satirlar = [json.dumps(meta), json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}})]
    (d / "rollout-uzun-1.jsonl").write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    got = {sid: (st, cwd) for _prov, sid, st, cwd in codex.scan(time.time(), tmp_path)}
    assert got == {"uzun-1": ("your_turn", "C:\\kod \"tırnak\"")}


def test_codex_oturumu_masa_terminaline_baglanir(tmp_path: Path):
    """Codex hook yollamaz; oturum hiçbir terminale bağlanmıyordu (sohbet görünümü ve sekme noktası çalışmıyordu)."""
    now = [10.0]
    reg = _reg([10_000])
    proj = tmp_path / "proje"
    proj.mkdir()
    terms = {t.id: t for t in (_Term("t1", "codex", str(proj), 5_000), _Term("t_claude", "claude", str(proj), 6_000))}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    bulunan: list = [[("codex", "eski", "your_turn", str(proj), 1_000)]]
    w = agy.AntigravityWatcher(reg, tmp_path / "yok", now_fn=lambda: now[0], proc_fn=lambda: True, extra=[lambda _t: bulunan[0]])

    def tur() -> dict:
        asyncio.run(w.poll_once())
        return {a.session_id: a.terminal_id for a in reg.list() if a.state != "ended"}

    assert tur() == {"eski": None}  # terminal açılmadan önce yazılmış dış oturum bağlanmaz
    bulunan[0] = [("codex", "c1", "running", str(proj), 9_000)]
    now[0] = 11.0
    assert tur()["c1"] == "t1"
    # /new: eski oturum boşta, aynı terminalde yenisi başladı → terminal yeniye geçer
    bulunan[0] = [("codex", "c1", "your_turn", str(proj), 11_500)]
    now[0] = 12.0
    tur()
    bulunan[0] = [("codex", "c1", "your_turn", str(proj), 11_500), ("codex", "c2", "running", str(proj), 13_000)]
    now[0] = 13.0
    assert tur() == {"c2": "t1"}
    # iki boş Codex terminali: hangisi olduğu belirsiz, istem yanlış terminale gitmesin diye bağlanmaz
    terms["t2"], terms["t3"] = _Term("t2", "codex", str(proj), 13_500), _Term("t3", "codex", str(proj), 13_600)
    assert reg.claim_terminal("codex", "c3", str(proj), 14_000) is None


def test_codex_uzun_arac_ciktisi_oturumu_bitmis_gostermez(tmp_path: Path):
    f = _codex(tmp_path, ["task_started"], "uzun")
    with f.open("a", encoding="utf-8") as fh:
        fh.write("\n" + json.dumps({"type": "response_item", "payload": {"output": "x" * (codex.TAIL_BYTES * 2)}}) + "\n")
    assert codex.read_session(f) == ("uzun", "running", "C:\\kod")


def test_surdurulen_codex_oturumu_kendi_terminaline_donger(tmp_path: Path):
    """`codex resume` ile açılan terminal (codex-surdur) ve 30 dk sessizlikten sonra devam eden oturum yeniden bağlanır."""
    now = [10.0]
    reg = _reg([10_000])
    proj = tmp_path / "proje"
    proj.mkdir()
    terms = {"t1": _Term("t1", "codex", str(proj), 5_000)}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    bulunan: list = [[("codex", "c1", "your_turn", str(proj), 9_000)]]
    w = agy.AntigravityWatcher(reg, tmp_path / "yok", now_fn=lambda: now[0], proc_fn=lambda: True, extra=[lambda _t: bulunan[0]])

    def tur() -> dict:
        now[0] += 1.0
        asyncio.run(w.poll_once())
        return {a.session_id: (a.terminal_id, a.state) for a in reg.list()}

    assert tur() == {"c1": ("t1", "your_turn")}
    terms["t1"].last_session_id = "c1"
    bulunan[0] = []  # 30 dk yazılmadı: pencere dışı
    assert tur() == {}
    bulunan[0] = [("codex", "c1", "running", str(proj), 12_000)]
    assert tur() == {"c1": ("t1", "running")}
    # terminal kapandı, oturum yeni bir terminalde sürdürüldü; aynı klasörde boş bir Codex terminali daha var
    terms["t1"].session.exited = True
    reg.terminal_exited("t1")
    terms["t2"], terms["t3"] = _Term("t2", "codex-surdur", str(proj), 20_000), _Term("t3", "codex", str(proj), 20_000)
    terms["t2"].last_session_id = "c1"
    bulunan[0] = [("codex", "c1", "your_turn", str(proj), 12_000)]  # henüz yeni yazma yok
    assert tur() == {"c1": ("t2", "your_turn")}
    assert reg.claim_terminal("codex", "c1", str(proj), 12_000) is None  # zaten bağlı


def _v7(ms: int) -> str:
    h = f"{ms:012x}7abc8abc0123456789ab"[:32]
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def test_ayni_klasorde_iki_codex_terminali_surecin_acilisindan_ayrilir(tmp_path: Path):
    """İki Codex terminali açılınca ikisinin de sohbeti boş kalıyordu: oturum hiçbirine bağlanmıyordu."""
    reg = _reg([200_000])
    proj = tmp_path / "proje"
    proj.mkdir()
    terms = {t.id: t for t in (_Term("t1", "codex", str(proj), 100_000), _Term("t2", "powershell", str(proj), 100_000))}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    bir, iki = _v7(102_000), _v7(131_000)
    assert reg.claim_terminal("codex", bir, str(proj), 140_000) == "t1"  # kabuk terminali, süreci görülmeden aday değil
    reg._procs = {"t1": ("codex", 101_000), "t2": ("codex", 130_000)}  # ikincisinde codex elle açılmış
    assert reg.claim_terminal("codex", bir, str(proj), 140_000) == "t1"
    assert reg.claim_terminal("codex", iki, str(proj), 140_000) == "t2"
    assert reg.claim_terminal("codex", _v7(190_000), str(proj), 195_000) is None  # iki terminalde de olabilir
    assert reg.claim_terminal("codex", "eski-bicim", str(proj), 195_000) is None
    # terminali sonradan anlaşılan oturum, durumu değişmese de bağlanır
    reg.apply_polled("codex", iki, "your_turn", cwd=str(proj))
    reg.apply_polled("codex", iki, "your_turn", cwd=str(proj), terminal_id="t2")
    assert {a.session_id: a.terminal_id for a in reg.list()} == {iki: "t2"}


def test_iki_codex_terminalinden_birinde_new_yapilinca_sohbet_yeni_konusmaya_gecer(tmp_path: Path):
    now = [100_000]
    reg = _reg(now)
    proj = tmp_path / "proje"
    proj.mkdir()
    terms = {t.id: t for t in (_Term("t1", "codex", str(proj), 90_000), _Term("t2", "codex", str(proj), 90_000))}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    reg._procs = {"t1": ("codex", 91_000), "t2": ("codex", 130_000)}
    bir = _v7(92_000)
    assert reg.claim_terminal("codex", bir, str(proj), 95_000) == "t1"
    reg.apply_polled("codex", bir, "your_turn", cwd=str(proj), terminal_id="t1")
    # t2 daha konuşmadı; t1'de /new: tek boş terminal t2 olsa da oturum t1'indir
    now[0] = 200_000
    reg.note_enter("t2")
    now[0] = 201_000
    reg.note_enter("t1")
    yeni = _v7(201_400)
    now[0] = 240_000
    reg.note_enter("t1")
    assert reg.claim_terminal("codex", yeni, str(proj), 241_000) == "t1"
    reg.apply_polled("codex", yeni, "your_turn", cwd=str(proj), terminal_id="t1")
    assert {a.session_id: a.state for a in reg.list() if a.terminal_id == "t1"} == {yeni: "your_turn"}
    # ikisi de dolu ve boşta: yine Enter'a basılan
    iki = _v7(132_000)
    reg.apply_polled("codex", iki, "your_turn", cwd=str(proj), terminal_id="t2")
    now[0] = 300_000
    reg.note_enter("t2")
    assert reg.claim_terminal("codex", _v7(300_200), str(proj), 310_000) == "t2"
    # o sırada çalışan oturumun terminali alınmaz; iz yoksa bağlanmaz
    now[0] = 400_000
    reg.note_enter("t1")
    reg.apply_polled("codex", yeni, "running")
    assert reg.claim_terminal("codex", _v7(400_100), str(proj), 410_000) is None


def test_codex_sessiz_kalinca_bitmez_sureci_kapaninca_biter(tmp_path: Path):
    """30 dk yazmayan Codex oturumu, terminalde açık olduğu hâlde bitti sayılıyor, konuşması sohbetten siliniyordu;
    /quit sonrası ise 30 dk "sıra sende" kalıp yazılan istem kabuğa gidiyordu."""
    now = [10.0]
    reg = _reg([10_000])
    proj = tmp_path / "proje"
    proj.mkdir()
    terms = {"t1": _Term("t1", "codex", str(proj), 5_000)}
    reg.terminals_list = lambda: list(terms.values())
    reg.get_terminal = terms.get
    bulunan: list = [[("codex", "c1", "running", str(proj), 9_000)]]
    w = agy.AntigravityWatcher(reg, tmp_path / "yok", now_fn=lambda: now[0], proc_fn=lambda: True, extra=[lambda _t: bulunan[0]])

    def tur() -> dict:
        now[0] += 1.0
        asyncio.run(w.poll_once())
        return {a.session_id: a.state for a in reg.list()}

    acik, kapali = {"t1": "codex"}, {"t1": None}
    reg._end_vanished(acik)
    reg._procs = {"t1": ("codex", 6_000)}
    assert tur() == {"c1": "running"}
    bulunan[0] = [("codex", "c1", "ended", str(proj), 9_000)]  # 10 dk süren adım
    assert tur() == {"c1": "running"}
    bulunan[0] = [("codex", "c1", "your_turn", str(proj), 9_500)]
    tur()
    bulunan[0] = []  # 30 dk sessiz
    assert tur() == tur() == {"c1": "your_turn"}
    bulunan[0] = [("codex", "c1", "your_turn", str(proj), 9_500)]
    reg._end_vanished(kapali)
    assert tur() == {"c1": "your_turn"}
    reg._end_vanished(kapali)
    reg._procs = {"t1": (None, 0)}
    assert tur() == tur() == {"c1": "interrupted"}


def test_codex_butun_hesaplarin_klasorleri(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "ana"))
    _codex(tmp_path / "ana" / "sessions", ["task_complete"], "bir")
    _codex(tmp_path / "ikinci" / "sessions", ["task_started"], "iki")
    got = codex.scan_homes(time.time(), [tmp_path / "ana", tmp_path / "ikinci", tmp_path / "yok"])
    assert sorted((x[1], x[2]) for x in got) == [("bir", "your_turn"), ("iki", "running")]
