"""P11 düzeltme turu 1: bağımsız inceleme bulguları (1-6) için gerileme testleri."""

import asyncio
import http.server
import importlib.util
import io
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.agents import AgentRegistry, claude, registry, state
from masa_daemon.app import create_app
from masa_daemon.ws_control import ControlHub

TOKEN = "gizli-p11-duzeltme-token"
HOST = "127.0.0.1:8770"
ROOT = Path(__file__).resolve().parents[2]


def _hook_mod():
    spec = importlib.util.spec_from_file_location("masa_hook", ROOT / "tools" / "masa_hook.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _reg() -> AgentRegistry:
    return AgentRegistry(ControlHub(TOKEN, {HOST}, "0.1.0"))


def _send(reg: AgentRegistry, payload: dict, *, ts: int, terminal_id: str | None = None,
          launch_id: str | None = None) -> p.Agent | None:
    ev = claude.to_event(payload, ts)
    if ev is None:
        return None
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    return reg.apply(ev, terminal_id=terminal_id, launch_id=launch_id, cwd=cwd)


def _ev(reg: AgentRegistry, sid: str, name: str, ts: int, **extra):
    return _send(reg, {"session_id": sid, "hook_event_name": name, **extra}, ts=ts)


def _get(reg: AgentRegistry, sid: str) -> p.Agent | None:
    return next((a for a in reg.list() if a.session_id == sid), None)


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    return TestClient(app, base_url=f"http://{HOST}")


# --- Bulgu 1: alt ajan izni sonrası ana oturum "permission"da takılmamalı ---


def test_b1_alt_ajan_izni_sonrasi_alt_ajan_arac_olayi_running_yapar():
    for kind in ("tool.end", "tool.error"):
        assert state.step("permission", kind, {"agent_id": "sub1"})[0] == "running"
    reg = _reg()
    _ev(reg, "s1", "SessionStart", 1)
    _ev(reg, "s1", "UserPromptSubmit", 2)
    _ev(reg, "s1", "SubagentStart", 3, agent_id="sub1")
    _ev(reg, "s1", "PermissionRequest", 4, agent_id="sub1", tool_name="Bash")
    assert _get(reg, "s1").state == "permission" and len(reg.attention()) == 1
    _ev(reg, "s1", "PostToolUse", 5, agent_id="sub1", tool_name="Bash", tool_use_id="t1")
    assert _get(reg, "s1").state == "running" and reg.attention() == []


# --- Bulgu 2: sınırlar ve interrupted + SessionEnd ---


def test_b2_interrupted_iken_session_end_kaydi_temizler():
    reg = _reg()
    _ev(reg, "s1", "UserPromptSubmit", 1)
    reg._agents["s1"].terminal_id = "t1"
    reg.terminal_exited("t1", ts=5)
    assert _get(reg, "s1").state == "interrupted"
    _ev(reg, "s1", "SessionEnd", 6)
    assert _get(reg, "s1") is None


def test_b2_kayit_defteri_boyut_siniri_ve_alt_ajan_kimlik_siniri(monkeypatch):
    monkeypatch.setattr(registry, "MAX_AGENTS", 5)
    monkeypatch.setattr(registry, "MAX_SUBAGENT_IDS", 3)
    reg = _reg()
    for i in range(20):
        _ev(reg, f"s{i}", "UserPromptSubmit", 10 + i)
    assert len(reg.list()) <= 5
    assert _get(reg, "s19") is not None  # en yeni kalır
    for i in range(10):
        _ev(reg, "s19", "SubagentStart", 100 + i, agent_id=f"x{i}")
    assert len(reg._agents["s19"].subagent_ids) <= 3


def test_b2_eski_final_kayitlar_ttl_ile_temizlenir(monkeypatch):
    monkeypatch.setattr(registry, "FINAL_TTL_MS", 1000)
    reg = _reg()
    _ev(reg, "old", "UserPromptSubmit", 1)
    reg._agents["old"].terminal_id = "t1"
    reg.terminal_exited("t1", ts=10)
    assert _get(reg, "old") is not None
    _ev(reg, "new", "UserPromptSubmit", 5000)
    assert _get(reg, "old") is None


# --- Bulgu 3: masa_hook kurulum/kaldırma ---


def test_b3_kurulum_atomik_zaman_damgali_yedek_ve_bozuk_dosya(tmp_path: Path, monkeypatch):
    mh = _hook_mod()
    s = tmp_path / "settings.json"
    s.write_text(json.dumps({"env": {"A": "1"}}), encoding="utf-8")
    replaced: list[tuple] = []
    real = os.replace
    monkeypatch.setattr(mh.os, "replace", lambda a, b: (replaced.append((a, b)), real(a, b))[1])
    b1 = mh.install_hooks(s)
    assert replaced and b1 is not None and b1.exists()
    assert not list(tmp_path.glob("*.tmp"))
    # dosya değişince ikinci kurulum önceki yedeği ezmez
    d = json.loads(s.read_text(encoding="utf-8"))
    d["env"]["B"] = "2"
    d["hooks"].pop("Stop")
    s.write_text(json.dumps(d), encoding="utf-8")
    time.sleep(0.01)
    b2 = mh.install_hooks(s)
    assert b2 is not None and b2 != b1 and b1.exists() and b2.exists()
    assert json.loads(b1.read_text(encoding="utf-8")) == {"env": {"A": "1"}}
    # bozuk dosya: hiçbir şey yazılmaz
    s.write_text("{bozuk", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())
    assert mh.main(["--install", "--settings", str(s)]) != 0
    assert mh.main(["--uninstall", "--settings", str(s)]) != 0
    assert s.read_text(encoding="utf-8") == "{bozuk"
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_b3_kaldirma_ayni_gruptaki_diger_hooklari_korur(tmp_path: Path):
    mh = _hook_mod()
    s = tmp_path / "settings.json"
    mixed = {"hooks": {"Stop": [{"matcher": "x", "hooks": [
        {"type": "command", "command": 'python "C:/x/masa_hook.py"'},
        {"type": "command", "command": "node baska.mjs"}]}]}}
    s.write_text(json.dumps(mixed), encoding="utf-8")
    assert mh.uninstall_hooks(s) is True
    after = json.loads(s.read_text(encoding="utf-8"))
    assert after["hooks"]["Stop"] == [{"matcher": "x", "hooks": [{"type": "command", "command": "node baska.mjs"}]}]


# --- Bulgu 4: stdin bayt olarak, büyük yük kırpılır ---


class _BufStdin:
    def __init__(self, data: bytes) -> None:
        self.buffer = io.BytesIO(data)


def _serve_once():
    got: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got["body"] = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.handle_request, daemon=True)
    th.start()
    return srv, th, got


def test_b4_cok_baytli_buyuk_yuk_ustverisiyle_kirpilip_gonderilir(tmp_path: Path, capsys, daemon_lock):
    mh = _hook_mod()
    srv, th, got = _serve_once()
    djson = tmp_path / "d.json"
    djson.write_text(json.dumps({"port": srv.server_port, "token": TOKEN}), encoding="utf-8")
    daemon_lock(djson)
    payload = {"session_id": "s1", "hook_event_name": "UserPromptSubmit", "cwd": "C:/x",
               "prompt": "ş" * 40000}  # 40k karakter = 80k bayt
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    assert len(raw) > mh.MAX_BYTES
    mh.send_hook(_BufStdin(raw), daemon_json=djson, timeout=1.0)
    th.join(timeout=3)
    srv.server_close()
    assert capsys.readouterr().out == "{}"
    sent = json.loads(got["body"].decode("utf-8"))
    assert sent["session_id"] == "s1" and sent["hook_event_name"] == "UserPromptSubmit"
    assert "prompt" not in sent and len(got["body"]) <= mh.MAX_BYTES


# --- Bulgu 5: claude yolu, süreç ağacı, to_thread ---


def test_b5_claude_yolu_cwd_den_cozulmez(tmp_path: Path, monkeypatch):
    cwd_dir, path_dir = tmp_path / "cwd", tmp_path / "bin"
    cwd_dir.mkdir()
    path_dir.mkdir()
    for ext in (".exe", ".cmd", ".bat", ""):
        (cwd_dir / f"claude{ext}").write_text("x")
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("PATH", f"{os.curdir}{os.pathsep}{path_dir}")
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD;.BAT")
    assert registry._resolve_claude() is None
    (path_dir / "claude.cmd").write_text("x")
    assert Path(registry._resolve_claude()).parent == path_dir


def test_b5_zaman_asiminda_surec_agaci_kapatilir(tmp_path: Path):
    marker = tmp_path / "child.pid"
    code = ("import subprocess,sys,time;"
            "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            f"open(r'{marker}','w').write(str(c.pid));time.sleep(60)")
    t0 = time.perf_counter()
    assert registry._run_tree([sys.executable, "-c", code], timeout=2.0) is None
    assert time.perf_counter() - t0 < 10
    pid = int(marker.read_text())
    time.sleep(0.3)
    assert not psutil.pid_exists(pid)


def test_b5_surec_agaci_taramasi_to_thread_icinde(monkeypatch):
    reg = _reg()
    reg.register_unknown("s1")
    main = threading.get_ident()
    seen: list[int] = []

    def spy(roots):
        seen.append(threading.get_ident())
        return {}, {}

    monkeypatch.setattr(reg._trees, "scan", spy)
    reg.terminal_pids = lambda: {"t1": 1}
    reg.probe_fn = lambda: [{"sessionId": "s1", "pid": os.getpid(), "status": "busy"}]
    asyncio.run(reg.poll_once())
    assert seen and all(t != main for t in seen)


# --- Bulgu 6: Origin, chunked 413, QUEUE_MAX ---


def test_b6_yabanci_origin_http_katmaninda_reddedilir(client: TestClient):
    evil = {"host": HOST, "origin": "http://evil.example"}
    assert client.get("/health", headers=evil).status_code == 403
    body = json.dumps({"session_id": "s1", "hook_event_name": "Stop"})
    assert client.post("/hook/claude", content=body, headers={**evil, "x-masa-token": TOKEN}).status_code == 403
    assert client.get("/health", headers={"host": HOST, "origin": "http://tauri.localhost"}).status_code == 200
    assert client.get("/health", headers={"host": HOST}).status_code == 200


def test_b6_chunked_govde_413(client: TestClient):
    def gen():
        for _ in range(70):
            yield b"a" * 1024

    r = client.post("/hook/claude", content=gen(), headers={"host": HOST, "x-masa-token": TOKEN})
    assert r.status_code == 413


def test_b6_kuyruk_tasmasi_olayi_dusurur_ama_200_doner(client: TestClient, monkeypatch):
    from masa_daemon import hook_api

    monkeypatch.setattr(hook_api, "QUEUE_MAX", 0)
    body = json.dumps({"session_id": "s1", "hook_event_name": "UserPromptSubmit"})
    r = client.post("/hook/claude", content=body, headers={"host": HOST, "x-masa-token": TOKEN})
    assert r.status_code == 200 and r.json() == {}
    assert client.app.state.agents.list() == []


def test_p13b_2_poll_once_bosken_hooksiz_ve_yeniden_baslatma_kesfi(tmp_path: Path):
    import os
    from masa_daemon.agents import AgentRegistry
    from masa_daemon.ws_control import ControlHub

    hub = ControlHub(TOKEN, {HOST}, "0.1.0")
    events: list[tuple[str, object]] = []
    hub.publish = lambda ev, pl=None: events.append((ev, pl))

    reg = AgentRegistry(hub, now_fn=lambda: 2000)
    my_pid = os.getpid()
    proj = tmp_path / "masa"
    proj.mkdir()
    reg.project_roots = lambda: {"masa": proj}
    from types import SimpleNamespace
    reg.get_terminal = lambda tid: SimpleNamespace(id="t1", launch_id="l1", project_id="masa") if tid == "t1" else None
    reg.terminal_pids = lambda: {"t1": my_pid}

    # Daemon yeniden başladığında ve hiç ajan yokken (_agents boş) poll_once çalışmalı
    called = 0

    def fake_probe():
        nonlocal called
        called += 1
        return [
            {"sessionId": "s_hookless", "pid": my_pid, "status": "waiting", "waitingFor": "permission"},
            {"sessionId": "s_ext", "cwd": str(proj), "status": "busy"},
            {"sessionId": "s_nostatus"},
        ]

    reg.probe_fn = fake_probe
    assert reg.list() == []
    asyncio.run(reg.poll_once())

    assert called == 1
    ag1 = _get(reg, "s_hookless")
    assert ag1 is not None and ag1.state == "permission" and ag1.attention is True
    assert ag1.terminal_id == "t1" and ag1.project_id == "masa" and ag1.confidence == "certain"

    ag2 = _get(reg, "s_ext")
    assert ag2 is not None and ag2.state == "running" and ag2.project_id == "masa" and ag2.confidence == "external"

    ag3 = _get(reg, "s_nostatus")
    assert ag3 is not None and ag3.state == "unknown" and ag3.confidence == "external"

    updated_ids = [pl.session_id for ev, pl in events if ev == "agent.updated"]
    assert updated_ids.count("s_hookless") == 1
    assert updated_ids.count("s_ext") == 1
    assert updated_ids.count("s_nostatus") == 1
    assert any(ev == "attention.changed" for ev, _ in events)

    # SessionEnd sonrası kapanan oturum süreç taramasıyla diriltilmez
    _send(reg, {"session_id": "s_closed", "hook_event_name": "SessionStart", "terminal_id": "t1"}, ts=2010)
    _send(reg, {"session_id": "s_closed", "hook_event_name": "SessionEnd"}, ts=2020)
    reg.reconcile_processes([{"sessionId": "s_closed", "pid": my_pid, "status": "idle"}], ts=2030)
    assert _get(reg, "s_closed") is None


def test_p13b_4_masa_hook_kucuk_yukte_kirpar_toml_ve_venv(tmp_path: Path, monkeypatch, daemon_lock):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    masa_hook = _hook_mod()
    captured: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            ln = int(self.headers.get("content-length", "0"))
            captured.append(self.rfile.read(ln))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1) Küçük yükte (<64 KiB) bile prompt ve tool_input atılmalı
        small = json.dumps({
            "session_id": "s_small",
            "hook_event_name": "UserPromptSubmit",
            "tool_name": "Bash",
            "prompt": "gizli istem metni",
            "tool_input": {"command": "echo gizli"},
        })
        assert len(small.encode("utf-8")) < masa_hook.MAX_BYTES
        djson = tmp_path / "d.json"
        djson.write_text(json.dumps({"port": port, "token": "tok"}), encoding="utf-8")
        daemon_lock(djson)
        masa_hook.send_hook(stdin=io.StringIO(small), daemon_json=djson, timeout=1.0)
        assert len(captured) == 1
        sent = json.loads(captured[0].decode("utf-8"))
        assert sent == {"session_id": "s_small", "hook_event_name": "UserPromptSubmit", "tool_name": "Bash"}
        assert "prompt" not in sent and "tool_input" not in sent
    finally:
        srv.shutdown()
        srv.server_close()

    # 2) daemon.json yolu masa.toml + masa.local.toml data_dir'den çözülür
    monkeypatch.delenv("MASA_DAEMON_JSON", raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "masa.toml").write_text('[paths]\ndata_dir = "custom_data"\n', encoding="utf-8")
    assert masa_hook._resolve_daemon_json(repo) == (repo / "custom_data").resolve() / "runtime" / "daemon.json"
    (repo / "masa.local.toml").write_text('[paths]\ndata_dir = "local_data"\n', encoding="utf-8")
    assert masa_hook._resolve_daemon_json(repo) == (repo / "local_data").resolve() / "runtime" / "daemon.json"

    # 3) --install: .venv varsa tam yolu, yoksa python yazar
    settings_no_venv = tmp_path / "settings_novenv.json"
    masa_hook.install_hooks(settings_no_venv, root=repo)
    data_nv = json.loads(settings_no_venv.read_text(encoding="utf-8"))
    cmd_nv = data_nv["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert cmd_nv.startswith("python ")

    venv_py = repo / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    settings_venv = tmp_path / "settings_venv.json"
    masa_hook.install_hooks(settings_venv, root=repo)
    data_v = json.loads(settings_venv.read_text(encoding="utf-8"))
    cmd_v = data_v["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert cmd_v.startswith(f'"{venv_py.resolve()}" ')


def test_p13b_1_clear_attention_ws_term_ve_terminal_focus(tmp_path: Path):
    (tmp_path / "vault").mkdir()
    (tmp_path / "code").mkdir()
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo"]\n',
        encoding="utf-8",
    )
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    origin = {"Host": f"{cfg.host}:{cfg.port}", "Origin": "http://127.0.0.1:5173"}
    with TestClient(app, base_url=f"http://{HOST}") as c:
        with c.websocket_connect("/ws/control", headers=origin) as ctrl:
            def recv_reply(rid: str) -> dict:
                while True:
                    msg = ctrl.receive_json()
                    if msg.get("id") == rid:
                        return msg

            ctrl.send_json({"v": 1, "id": "h1", "cmd": "hello",
                            "data": {"token": TOKEN, "protocol_version": 1}})
            hello = recv_reply("h1")
            assert hello["ok"] is True, hello
            ctrl.send_json({"v": 1, "id": "o1", "cmd": "terminal.open",
                            "data": {"profile": "pwsh", "project_id": None}})
            opened = recv_reply("o1")
            assert opened["ok"] is True, opened
            tid = opened["data"]["id"]

            agents = app.state.agents
            _send(agents, {"session_id": "s_p13b_1", "hook_event_name": "SessionStart"}, terminal_id=tid, ts=100)
            _send(agents, {"session_id": "s_p13b_1", "hook_event_name": "UserPromptSubmit"}, terminal_id=tid, ts=105)
            entry = _get(agents, "s_p13b_1")
            assert entry is not None and entry.terminal_id == tid

            # 1) ws_term'den ikili girdi gelince dikkat temizlenir
            _send(agents, {
                "session_id": "s_p13b_1",
                "hook_event_name": "PermissionRequest",
                "tool_name": "Bash",
            }, ts=110)
            assert [x.session_id for x in agents.attention()] == ["s_p13b_1"]

            with c.websocket_connect(f"/ws/term/{tid}", headers=origin) as term_ws:
                term_ws.send_json({"type": "attach", "token": TOKEN, "cols": 80, "rows": 24})
                _ = term_ws.receive()  # replay
                term_ws.send_bytes(b"echo ok\r")
                deadline = time.monotonic() + 2.0
                while agents.attention() and time.monotonic() < deadline:
                    time.sleep(0.02)
            assert agents.attention() == []

            # 2) ws_control terminal.focus komutu da dikkati temizler; olmayan terminal not_found döner
            _send(agents, {
                "session_id": "s_p13b_1",
                "hook_event_name": "Notification",
                "notification_type": "idle_prompt",
            }, ts=120)
            assert [x.session_id for x in agents.attention()] == ["s_p13b_1"]

            ctrl.send_json({"v": 1, "id": "f1", "cmd": "terminal.focus", "data": {"id": tid}})
            focus_reply = recv_reply("f1")
            assert focus_reply["ok"] is True, focus_reply
            assert agents.attention() == []

            ctrl.send_json({"v": 1, "id": "f2", "cmd": "terminal.focus", "data": {"id": "yok"}})
            missing_reply = recv_reply("f2")
            assert missing_reply["ok"] is False and missing_reply["error"]["code"] == "not_found"

            ctrl.send_json({"v": 1, "id": "c1", "cmd": "terminal.close", "data": {"id": tid, "force": True}})
            assert recv_reply("c1")["ok"] is True


def test_p13b_13_olu_kod_ve_dolu_gitkeep_yok():
    from masa_daemon.db.store import Database
    from masa_daemon.git.poller import GitPoller
    from masa_daemon.vault.poller import Poller as VaultPoller

    assert not hasattr(GitPoller, "worktree_paths")
    assert not hasattr(VaultPoller, "hidden_task_count")
    assert not hasattr(Database, "get_run")
    assert not hasattr(AgentRegistry, "get")
    assert not hasattr(AgentRegistry, "handle_payload")
    assert ":adim" not in (ROOT / "kontrol.cmd").read_text(encoding="utf-8")

    skip = {".git", ".venv", ".claude", "node_modules", "__pycache__"}
    for gk in ROOT.rglob(".gitkeep"):
        if any(part in skip for part in gk.parts):
            continue
        siblings = [x for x in gk.parent.iterdir() if x.name != ".gitkeep"]
        assert siblings == [], f"dolu klasörde .gitkeep kalmış: {gk}"






def test_p13_denetim_slim_icerik_ve_hata_iletisi_atilir():
    masa_hook = _hook_mod()
    ev = {"session_id": "s1", "hook_event_name": "StopFailure", "prompt": "GIZLI", "tool_input": {"command": "GIZLI"},
          "error": {"type": "rate_limit", "message": "GIZLI"}}
    out = json.loads(masa_hook._slim(json.dumps(ev).encode()))
    assert out == {"session_id": "s1", "hook_event_name": "StopFailure", "error": {"type": "rate_limit"}}
    assert "GIZLI" not in json.dumps(out)
    assert masa_hook._slim(b"{bozuk") == b""


def test_yeni_oturum_ilk_istemi_beklerken_basliyorda_kalmaz(monkeypatch):
    """Süreç yoklaması bu oturumu görmese de (başka hesap) kısa süre sonra "sıra sende" olur, dikkat istemez."""
    monkeypatch.setattr(registry, "START_CONFIRM_MS", 30)

    async def go() -> None:
        reg = AgentRegistry(ControlHub(TOKEN, {HOST}, "0.1.0"), probe_fn=lambda: None)
        reg.terminals_list = lambda: []
        _ev(reg, "bos", "SessionStart", registry._now_ms())
        _ev(reg, "dolu", "SessionStart", registry._now_ms())
        _ev(reg, "dolu", "UserPromptSubmit", registry._now_ms())
        assert {a.session_id: a.state for a in reg.list()} == {"bos": "starting", "dolu": "running"}
        await asyncio.sleep(0.2)
        by = {a.session_id: a for a in reg.list()}
        assert (by["bos"].state, by["bos"].attention, by["bos"].turns_done) == ("your_turn", False, 0)
        assert by["dolu"].state == "running"

    asyncio.run(go())


def test_baska_hesaptaki_sessiz_oturum_o_hesabin_ortamiyla_yoklanir(monkeypatch):
    now, asked = [100_000], []
    reg = AgentRegistry(ControlHub(TOKEN, {HOST}, "0.1.0"), now_fn=lambda: now[0], probe_fn=lambda: None)
    reg.get_terminal = lambda tid: SimpleNamespace(id=tid, project_id=None, cwd="", launch_id="l")
    reg.account_envs = lambda tids: asked.append(("t", tids)) or [{"CLAUDE_CONFIG_DIR": "/h2"}]
    _send(reg, {"session_id": "s9", "hook_event_name": "UserPromptSubmit"}, ts=now[0], terminal_id="t9")

    def probe(env=None):
        asked.append(("env", env))
        return [{"sessionId": "s9", "pid": 0, "status": "idle"}]

    monkeypatch.setattr(registry, "_probe_claude_agents", probe)
    asyncio.run(reg.poll_once())
    assert asked == []  # yeni hook geldi: ek süreç açılmaz
    now[0] += registry.IDLE_CONFIRM_MS + 1
    asyncio.run(reg.poll_once())
    assert asked == [("t", {"t9"}), ("env", {"CLAUDE_CONFIG_DIR": "/h2"})]
