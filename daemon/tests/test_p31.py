"""P31: salt-okuma token'ı ve tools/masa_mcp.py (stdio MCP sunucusu)."""

import importlib.util
import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, runtime
from masa_daemon.app import create_app

ROOT = Path(__file__).resolve().parents[2]
TOKEN, READ = "yaz-token", "oku-token"
HOST = "127.0.0.1:8770"


def _load():
    spec = importlib.util.spec_from_file_location("masa_mcp", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mcp = _load()


# --- daemon: 'oku' kapsamı ---

@pytest.fixture
def client(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.hub.read_token = READ
    return TestClient(app, base_url=f"http://{HOST}")


def _connect(client, token):
    ws = client.websocket_connect("/ws/control", headers={"host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
    return ws, ws.receive_json()


def _call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def test_oku_token_okuma_komutlarini_cagirir(client):
    ws, hello = _connect(client, READ)
    assert hello["ok"] is True
    assert _call(ws, "snapshot", {})["ok"] is True


@pytest.mark.parametrize("cmd,data", [
    ("settings.set", {"key": "a", "value": 1}),
    ("terminal.open", {"profile": "pwsh"}),
    ("inbox.append", {"text": "x"}),
    ("daemon.shutdown", {"kill_terminals": True}),
    ("settings.get", {}),  # okuma gibi görünse de liste dışı: varsayılan ret
])
def test_oku_token_yazma_komutlari_reddedilir(client, cmd, data):
    ws, _ = _connect(client, READ)
    reply = _call(ws, cmd, data)
    assert reply["ok"] is False and reply["error"]["code"] == "unauthorized"


def test_yazma_token_hala_tam_yetkili_ve_yanlis_token_ret(client):
    ws, hello = _connect(client, TOKEN)
    assert hello["ok"] is True
    assert _call(ws, "settings.get", {})["ok"] is True
    _, bad = _connect(client, "yanlis")
    assert bad["ok"] is False and bad["error"]["code"] == "unauthorized"


def test_read_token_yoksa_bos_token_kabul_edilmez(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)  # read_token None
    c = TestClient(app, base_url=f"http://{HOST}")
    _, hello = _connect(c, "")
    assert hello["ok"] is False


def test_oku_token_terminal_soketine_ve_hook_ucuna_giremez(client):
    r = client.post("/hook/claude", json={"hook_event_name": "Stop", "session_id": "s"},
                    headers={"host": HOST, "x-masa-token": READ})
    assert r.status_code in (401, 403)
    ws = client.websocket_connect("/ws/term/yok", headers={"host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"type": "attach", "token": READ, "cols": 80, "rows": 24}))
    frame = ws.receive_json()
    assert frame.get("type") == "error"


def test_daemon_json_read_token_alani(tmp_path):
    path = tmp_path / "daemon.json"
    runtime.write_daemon_json(path, 8770, TOKEN, READ)
    assert json.loads(path.read_text("utf-8"))["read_token"] == READ
    runtime.write_daemon_json(path, 8770, TOKEN)
    assert "read_token" not in json.loads(path.read_text("utf-8"))


# --- MCP: JSON-RPC ---

def _serve(lines: list[str]) -> list[dict]:
    out = io.StringIO()
    mcp.serve(io.StringIO("\n".join(lines) + "\n"), out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_initialize_surum_muzakeresi_ve_tools_list():
    res = _serve([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}),
    ])
    by = {r["id"]: r for r in res}
    assert len(res) == 3  # bildirime yanıt yok
    assert by[1]["result"]["protocolVersion"] == "2025-06-18"
    assert by[1]["result"]["capabilities"]["tools"] is not None
    assert by[3]["result"]["protocolVersion"] == mcp.SUPPORTED_VERSIONS[0]
    names = {t["name"] for t in by[2]["result"]["tools"]}
    assert names == {"masa_projeler", "masa_devir", "masa_ajanlar", "masa_git_durum", "masa_gecmis_ara",
                     "masa_son_gezilenler", "masa_tarayici_ara", "masa_acik_sayfa_metni",
                     "masa_kasa_ara", "masa_kasa_doldur",  # W2-H + H2: yalnız meta / kullanıcı onaylı doldurma
                     "masa_tarayici_sekmeler", "masa_tarayici_git", "masa_tarayici_ozet",
                     "masa_tarayici_tikla", "masa_tarayici_yaz", "masa_tarayici_kaydir",
                     "masa_tarayici_bekle", "masa_tarayici_geri", "masa_tarayici_islem", "masa_tarayici_tus", "masa_tarayici_ekran_goruntusu"}  # v0.3 (6): ajan tarayıcı kontrolü
    assert all(t["inputSchema"]["type"] == "object" for t in by[2]["result"]["tools"])


def test_bozuk_json_rpc():
    res = _serve(["{bozuk", "[1,2]", json.dumps({"id": 5, "method": "x"}),
                  json.dumps({"jsonrpc": "2.0", "id": 6, "method": "yok/yontem"}),
                  json.dumps({"jsonrpc": "2.0", "id": True, "method": "ping"}),
                  json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "yok"}}),
                  json.dumps({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": []}),
                  json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}), "", "   "])
    codes = [r.get("error", {}).get("code") for r in res]
    assert codes.count(mcp.PARSE_ERROR) == 1
    by = {r["id"]: r for r in res if r.get("id") is not None}
    assert by[5]["error"]["code"] == mcp.INVALID_REQUEST
    assert by[6]["error"]["code"] == mcp.METHOD_NOT_FOUND
    assert by[7]["error"]["code"] == mcp.INVALID_PARAMS
    assert by[8]["error"]["code"] == mcp.INVALID_PARAMS
    assert by[9]["result"] == {}
    assert len(res) == 8


def test_eszamanli_cagrilar_karismaz(monkeypatch):
    def slow(_args):
        time.sleep(0.2)
        return "tamam"
    monkeypatch.setitem(mcp.TOOLS, "masa_ajanlar", (slow, "d", {"type": "object"}))
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                         "params": {"name": "masa_ajanlar", "arguments": {}}}) for i in range(8)]
    t0 = time.monotonic()
    res = _serve(lines)
    assert time.monotonic() - t0 < 1.2  # 4 işçi: sırayla olsa 1.6 s
    assert sorted(r["id"] for r in res) == list(range(8))
    assert all(r["result"]["content"][0]["text"] == "tamam" for r in res)


def test_ic_hata_ayrinti_sizdirmaz(monkeypatch):
    def boom(_args):
        raise RuntimeError("C:\\gizli\\yol")
    monkeypatch.setitem(mcp.TOOLS, "masa_ajanlar", (boom, "d", {"type": "object"}))
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "masa_ajanlar"}})
    assert r["result"]["isError"] is True and "gizli" not in r["result"]["content"][0]["text"]


def test_buyuk_yanit_kesilir(monkeypatch):
    monkeypatch.setitem(mcp.TOOLS, "masa_ajanlar", (lambda a: "x" * 100_000, "d", {"type": "object"}))
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "masa_ajanlar"}})
    text = r["result"]["content"][0]["text"]
    assert len(text) < mcp.MAX_TEXT + 100 and "kesildi" in text


# --- MCP: daemon yok / token yok ---

def test_daemon_kapali_ve_token_yok(tmp_path, monkeypatch, daemon_lock):
    djson = tmp_path / "daemon.json"
    monkeypatch.setenv("MASA_DAEMON_JSON", str(djson))
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "masa_projeler"}})
    assert r["result"]["isError"] and "çalışmıyor" in r["result"]["content"][0]["text"]
    djson.write_text(json.dumps({"port": 1, "token": "yazma"}), "utf-8")
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "masa_projeler"}})
    assert r["result"]["isError"] and "salt-okuma" in r["result"]["content"][0]["text"]
    djson.write_text("{bozuk", "utf-8")
    with pytest.raises(mcp.ToolError):
        mcp.daemon_call("snapshot")
    djson.write_text(json.dumps({"port": 1, "read_token": "x"}), "utf-8")  # port kapalı
    daemon_lock(djson)  # kilit tutuluyor (canlı sayılır) ama port kapalı
    with pytest.raises(mcp.ToolError, match="bağlanılamadı"):
        mcp.daemon_call("snapshot")


def test_daemon_baglantisi_sistem_vekiline_gitmez(tmp_path, monkeypatch, daemon_lock):
    """HTTP_PROXY tanımlı bilgisayarda köprü yerel daemon'a doğrudan bağlanır (vekile gidince her araç hata veriyordu)."""
    from websockets.sync.server import serve

    def yanit(ws):
        for raw in ws:
            msg = json.loads(raw)
            ws.send(json.dumps({"id": msg["id"], "ok": True, "data": {"cmd": msg["cmd"]}}))

    for ad in ("NO_PROXY", "no_proxy", "http_proxy", "https_proxy", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(ad, raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")  # dinleyen yok: vekile giden bağlantı düşer
    djson = tmp_path / "daemon.json"
    monkeypatch.setenv("MASA_DAEMON_JSON", str(djson))
    with serve(yanit, "127.0.0.1", 0) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        djson.write_text(json.dumps({"port": srv.socket.getsockname()[1], "read_token": "x"}), "utf-8")
        daemon_lock(djson)
        assert mcp.daemon_call("snapshot") == {"cmd": "snapshot"}
        srv.shutdown()


# --- MCP: filtreler ---

def _vault(tmp_path):
    vault = tmp_path / "vault"
    code = tmp_path / "code"
    for name, sens in (("Acik", "E2"), ("Gizli", "E4")):
        d = vault / "projeler" / name
        d.mkdir(parents=True)
        (d / f"{name}.md").write_text(f"---\nsensitivity: {sens}\n---\n# {name}\n", "utf-8")
        (d / f"{name} - devir.md").write_text(
            "---\nsensitivity: E2\n---\n# devir\n## Aktif Hedef\nhedef metni\n## Rastgele\nalakasız\n"
            "## Sıradaki Adım\nsonraki\n", "utf-8")
    (vault / "ozel").mkdir()
    (vault / "ozel" / "sir.md").write_text("SIR", "utf-8")
    code.mkdir()
    snap = {"vault_root": str(vault), "code_root": str(code), "agents": [],
            "projects": [{"id": "p1", "name": "Acik", "status": "aktif", "next_action": "test",
                          "folder": str(code / "acik")},
                         {"id": "p2", "name": "Gizli", "status": "aktif", "folder": None},
                         {"id": "p3", "name": "Dis", "folder": str(tmp_path)},
                         {"id": "p4", "name": "Ozelci", "folder": str(vault / "ozel")}]}
    return vault, code, snap


@pytest.fixture
def fake(tmp_path, monkeypatch):
    vault, code, snap = _vault(tmp_path)
    calls = []

    def call(cmd, data=None):
        calls.append(cmd)
        if cmd == "snapshot":
            return snap
        raise mcp.ToolError("not_found: komut henüz yok: " + cmd)
    monkeypatch.setattr(mcp, "daemon_call", call)
    return vault, code, snap


def test_projeler_e4_gizlenir(fake):
    out = json.loads(mcp.tool_projeler({}))
    names = [p["ad"] for p in out]
    assert "Acik" in names and "Gizli" not in names
    assert out[0]["sonraki_eylem"] == "test"


def test_devir_ozet_bolumleri_ve_e4_ret(fake):
    text = mcp.tool_devir({"proje": "acik"})
    assert "hedef metni" in text and "sonraki" in text and "alakasız" not in text and "sensitivity" not in text
    with pytest.raises(mcp.ToolError, match="E4"):
        mcp.tool_devir({"proje": "Gizli"})
    with pytest.raises(mcp.ToolError):
        mcp.tool_devir({"proje": "../ozel"})


def test_devir_notu_e4_ise_ret(fake):
    vault, _, _ = fake
    (vault / "projeler" / "Acik" / "Acik - devir.md").write_text("---\nsensitivity: E4\n---\nSIR", "utf-8")
    with pytest.raises(mcp.ToolError, match="E4"):
        mcp.tool_devir({"proje": "Acik"})


def test_devir_junction_ozel_e_cikamaz(fake):
    vault, _, snap = fake
    link = vault / "projeler" / "Kaçak"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(vault / "ozel")], capture_output=True)
    if r.returncode != 0:
        pytest.skip("junction oluşturulamadı")
    (vault / "ozel" / "Kaçak - devir.md").write_text("## Aktif Hedef\nSIR", "utf-8")
    snap["projects"].append({"id": "p5", "name": "Kaçak", "folder": None})
    with pytest.raises(mcp.ToolError, match="reddedildi"):
        mcp.tool_devir({"proje": "Kaçak"})


def test_devir_uzunluk_siniri():
    text = "## Aktif Hedef\n" + "a" * 50_000
    assert len(mcp.devir_summary(text)) < mcp.DEVIR_MAX + 100


def test_git_durum_kok_disi_ve_ozel_reddedilir(fake):
    with pytest.raises(mcp.ToolError, match="reddedildi"):
        mcp.tool_git_durum({"proje": "Dis"})
    with pytest.raises(mcp.ToolError, match="reddedildi"):
        mcp.tool_git_durum({"proje": "Ozelci"})
    with pytest.raises(mcp.ToolError, match="tanımlı değil"):
        mcp.tool_git_durum({"proje": "Gizli"})
    with pytest.raises(mcp.ToolError, match="bulunamadı"):
        mcp.tool_git_durum({"proje": "yok"})


def test_git_durum_salt_okuma(fake):
    _, code, _ = fake
    repo = code / "acik"
    repo.mkdir()
    g = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*g, "init", "-q"], check=True)
    (repo / "a.txt").write_text("1", "utf-8")
    subprocess.run([*g, "add", "."], check=True)
    subprocess.run([*g, "commit", "-qm", "ilk"], check=True)
    (repo / "b.txt").write_text("2", "utf-8")
    out = mcp.tool_git_durum({"proje": "Acik"})
    assert "?? b.txt" in out and "ilk" in out


def test_gecmis_ara_henuz_yok(fake):
    assert "henüz yok" in mcp.tool_gecmis_ara({"sorgu": "x"})
    with pytest.raises(mcp.ToolError):
        mcp.tool_gecmis_ara({"sorgu": " "})


def test_gecmis_ara_sozlesme_ve_e4_filtre(fake, monkeypatch):
    _, _, snap = fake
    seen = {}

    def call(cmd, data=None):
        if cmd == "snapshot":
            return snap
        seen[cmd] = data
        return {"hits": [{"session_id": "s1", "seq": 0, "project": "Acik", "provider": "claude",
                          "snippet": [{"text": "a", "hit": False}, {"text": "b", "hit": True}]},
                         {"session_id": "s2", "seq": 1, "project": "Gizli", "provider": "claude", "snippet": []}],
                "more": False, "indexing": False}
    monkeypatch.setattr(mcp, "daemon_call", call)
    out = json.loads(mcp.tool_gecmis_ara({"sorgu": "b", "proje": "Acik"}))
    assert seen["history.search"] == {"query": "b", "limit": 20, "project": "Acik"}
    assert [h["oturum"] for h in out["sonuclar"]] == ["s1"] and out["sonuclar"][0]["parca"] == "ab"


def test_print_config_yazmaz():
    text = mcp.print_config()
    assert "claude mcp add" in text and "opencode mcp add masa --global" in text and "masa_mcp.py" in text
    # Claude ve OpenCode JSON blokları ayrı ayrı geçerli (print-config iki blok basar)
    claude_blok = text.split("mcp.json içeriği:\n", 1)[1].split("\n\n# OpenCode", 1)[0]
    claude = json.loads(claude_blok)
    assert claude["mcpServers"]["masa"]["args"][0].endswith("masa_mcp.py")
    oc_blok = text.split("mcp.servers bölümü:\n", 1)[1]
    oc = json.loads(oc_blok)
    assert oc["mcp"]["servers"]["masa"]["type"] == "local"
    assert oc["mcp"]["servers"]["masa"]["command"][1].endswith("masa_mcp.py")


# --- uçtan uca: gerçek daemon süreci + stdio sunucu ---

def test_uctan_uca_gercek_daemon(make_daemon, monkeypatch):
    d = make_daemon().start()
    info = d.info
    assert info["read_token"] and info["read_token"] != info["token"]
    monkeypatch.setenv("MASA_DAEMON_JSON", str(d.json_path))
    assert isinstance(mcp.daemon_call("snapshot").get("projects"), list)
    with pytest.raises(mcp.ToolError, match="unauthorized"):
        mcp.daemon_call("daemon.shutdown", {"kill_terminals": True})
    assert "sonuclar" in mcp.tool_gecmis_ara({"sorgu": "x"})  # P29 var: okuma kapsamı history.search'e izin verir
    with pytest.raises(mcp.ToolError, match="unauthorized"):  # history.continue terminal açar: okuma kapsamında değil
        mcp.daemon_call("history.continue", {"id": "11111111-2222-3333-4444-555555555555"})
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "masa_mcp.py")], capture_output=True, text=True, encoding="utf-8",
        env={**__import__("os").environ, "MASA_DAEMON_JSON": str(d.json_path)}, timeout=30,
        input="\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "masa_ajanlar", "arguments": {}}},
        ]) + "\n")
    res = {r["id"]: r for r in map(json.loads, proc.stdout.splitlines())}
    assert res[2]["result"]["isError"] is False and json.loads(res[2]["result"]["content"][0]["text"]) == []
    assert threading.active_count() >= 1


def test_git_durum_vault_kokunde_ozel_adlari_ve_e4_proje(fake):
    vault, _, snap = fake
    g = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*g, "init", "-q"], check=True)
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "ilk"], check=True)
    (vault / "ozel").mkdir(exist_ok=True)
    (vault / "ozel" / "gizli-dosya.md").write_text("x", "utf-8")
    (vault / "Ozel").mkdir(exist_ok=True)
    (vault / "normal.md").write_text("x", "utf-8")
    (vault / "projeler" / "Vaultp").mkdir(parents=True, exist_ok=True)
    (vault / "projeler" / "Vaultp" / "Vaultp.md").write_text("---\nid: p6\nsensitivity: E2\n---\n", "utf-8")
    snap["projects"].append({"id": "p6", "name": "Vaultp", "folder": str(vault)})
    out = mcp.tool_git_durum({"proje": "Vaultp"})
    assert "normal.md" in out and "gizli-dosya" not in out
    snap["projects"].append({"id": "p7", "name": "Gizli", "folder": str(vault / "projeler")})
    with pytest.raises(mcp.ToolError, match="E4"):
        mcp.tool_git_durum({"proje": "p7"})


def test_arac_adi_liste_ise_yanit_doner():
    r = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": ["a"]}})
    assert r["error"]["code"] == mcp.INVALID_PARAMS
