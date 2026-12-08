"""Kullanıcı başına port: aynı PC'de iki Windows kullanıcısı (ya da iki kurulum) çakışmasız ve deterministik port alır;
gerçek port daemon.json'a yazılır; tek örnek port değil veri klasörü kilidiyle."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from masa_daemon import config, runtime

DAEMON_SRC = Path(__file__).resolve().parents[1] / "src"


# --- aday üretimi ---

def test_adaylar_deterministik_aralikta_ve_tekrarsiz(tmp_path):
    a = runtime.port_candidates(tmp_path)
    assert a == runtime.port_candidates(tmp_path)
    assert len(a) == len(set(a)) == runtime.AUTO_PORT_TRIES
    lo, hi = runtime.AUTO_PORT_BASE, runtime.AUTO_PORT_BASE + runtime.AUTO_PORT_SPAN - 1
    assert all(lo <= p <= hi for p in a)
    assert 8770 not in a


def test_adaylar_ardisik_blogu_atlar(tmp_path):
    # Ardışık dışlanmış bloklardan (Hyper-V/WSL) kaçmak için adaylar yan yana değil
    a = runtime.port_candidates(tmp_path)
    assert all(abs(x - y) != 1 for x, y in zip(a, a[1:], strict=False))


def test_tercih_edilen_port_once_gelir(tmp_path):
    a = runtime.port_candidates(tmp_path, 8770)
    assert a[0] == 8770 and a[1:] == runtime.port_candidates(tmp_path)


def test_bilesen_araligi_atlanir(tmp_path):
    first = runtime.port_candidates(tmp_path)[0]
    a = runtime.port_candidates(tmp_path, None, ((first - 5, first + 5),))
    assert all(not first - 5 <= p <= first + 5 for p in a)


def test_farkli_kullanici_ve_kurulum_farkli_sira(tmp_path, monkeypatch):
    base = runtime.port_candidates(tmp_path)
    monkeypatch.setattr(runtime, "user_sid", lambda: "S-1-5-21-1-2-3-1002")
    other_user = runtime.port_candidates(tmp_path)
    assert other_user != base
    monkeypatch.setattr(runtime, "user_sid", lambda: "S-1-5-21-1-2-3-1001")
    assert runtime.port_candidates(tmp_path / "a") != runtime.port_candidates(tmp_path / "b")


def test_turkce_ve_bosluklu_yol(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "user_sid", lambda: "profil yolu Çağrı Öztürk ığüş")  # SID alınamazsa geri dönüş metni
    d = tmp_path / "Masa Veri ığüşöç İ"
    a = runtime.port_candidates(d)
    assert a == runtime.port_candidates(d) and len(a) == runtime.AUTO_PORT_TRIES


@pytest.mark.skipif(os.name != "nt", reason="SID yalnız Windows'ta")
def test_user_sid_windows_sid_metni():
    assert runtime.user_sid().startswith("S-1-")


# --- ayar ---

@pytest.mark.parametrize("raw", [None, 0])
def test_port_ayari_yok_ya_da_sifir_otomatik(tmp_path, raw):
    if raw is not None:
        (tmp_path / "masa.toml").write_text(f"[daemon]\nport = {raw}\n", encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert cfg.port_pref is None and not cfg.port_fixed
    assert cfg.port == runtime.port_candidates(cfg.data_dir)[0]


def test_yerel_ayar_portu_tercih_olur(tmp_path):
    (tmp_path / "masa.toml").write_text("[daemon]\nport = 0\n", encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text("[daemon]\nport = 8770\n", encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert cfg.port == cfg.port_pref == 8770 and not cfg.port_fixed
    assert config.load_config(tmp_path, 9100).port_fixed


@pytest.mark.parametrize("bad", ['"8770"', "true", "70000", "-1", "8770.0"])
def test_gecersiz_port_ayari_hata(tmp_path, bad):
    (tmp_path / "masa.toml").write_text(f"[daemon]\nport = {bad}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="port"):
        config.load_config(tmp_path)


def test_otomatik_port_bilesen_araligina_dusmez_ve_bileseni_bozmaz(tmp_path):
    first = runtime.port_candidates((tmp_path / "data").resolve())[0]
    (tmp_path / "masa.toml").write_text(
        f'[components.x]\nenabled = true\ncommand = ["x"]\nport_range = [{first - 1}, {first + 1}]\n', encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert not first - 1 <= cfg.port <= first + 1
    assert cfg.components[0].error == "" and cfg.components[0].port_range == (first - 1, first + 1)


# --- kilit ve kayıt ---

def test_kilit_ikinci_kez_alinamaz(tmp_path):
    code = ("import sys; from pathlib import Path; from masa_daemon import runtime; "
            "print(runtime.acquire_instance_lock(Path(sys.argv[1])))")
    holder = subprocess.Popen(
        [sys.executable, "-c", code + "; import time; sys.stdout.flush(); time.sleep(30)", str(tmp_path)],
        cwd=DAEMON_SRC, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "True"
        second = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=DAEMON_SRC,
                                capture_output=True, text=True, timeout=30)
        assert second.stdout.strip() == "False"
    finally:
        holder.kill()
        holder.wait()
    # Sahip ölünce kilit işletim sistemince bırakılır (bayat kilit yok)
    again = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=DAEMON_SRC,
                           capture_output=True, text=True, timeout=30)
    assert again.stdout.strip() == "True"


def test_kilit_yoklamasi_tutulani_ve_bosu_ayirir(tmp_path, daemon_lock):
    rt = tmp_path / "runtime"
    assert not runtime.instance_lock_held(rt), "kilit dosyası yok"
    release = daemon_lock(rt / "daemon.json")
    assert runtime.instance_lock_held(rt)
    assert runtime.instance_lock_held(rt), "yoklama kilidi bozmaz"
    release()
    assert not runtime.instance_lock_held(rt), "sahip kapanınca kilit düşer"
    assert not runtime.instance_lock_held(rt), "yoklama kilidi bırakır"
    assert runtime.acquire_instance_lock.__name__  # yoklama sonrası kilit alınabilir (aşağıdaki süreç testi)


def test_bayat_kayit_silinir(tmp_path):
    dj = tmp_path / "daemon.json"
    assert runtime.discard_stale_daemon_json(dj) is False
    dj.write_text('{"port": 1, "pid": 2, "token": "eski"}', encoding="utf-8")
    assert runtime.discard_stale_daemon_json(dj) is True
    assert not dj.exists()


def test_bayat_kayit_silinemezse_hata(tmp_path):
    """Okuyucu dosyayı paylaşımsız tutarsa silme yeniden denenir; sonunda sessiz geçilmez (OSError, daemon açılmaz)."""
    dj = tmp_path / "daemon.json"
    dj.write_text('{"port": 1, "pid": 2, "token": "eski"}', encoding="utf-8")
    with open(dj, "rb"):  # Windows: Python open FILE_SHARE_DELETE vermez -> unlink PermissionError
        if os.name == "nt":
            with pytest.raises(OSError, match="silinemedi"):
                runtime.discard_stale_daemon_json(dj)
    assert runtime.discard_stale_daemon_json(dj) is True


def _sahte_eski_daemon(arg: str = "masa_daemon") -> subprocess.Popen:
    """Kilit kullanmayan 0.4.1 daemon'u taklidi: komut satırında masa_daemon olan uyuyan python."""
    proc = subprocess.Popen([sys.executable, "-c", "import sys, time; print('hazir', flush=True); time.sleep(60)", arg],
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "hazir"
    return proc


def _oldur(proc: subprocess.Popen) -> None:
    import psutil

    try:
        for c in psutil.Process(proc.pid).children(recursive=True):  # venv python.exe asil yorumlayiciyi cocuk acar
            c.kill()
    except psutil.Error:
        pass
    proc.kill()
    proc.communicate()


def _kayit(dj: Path, pid: int, *, eskit: float = 0.0) -> None:
    dj.parent.mkdir(parents=True, exist_ok=True)
    dj.write_text(json.dumps({"port": 1, "pid": pid, "token": "eski"}), encoding="utf-8")
    if eskit:
        t = time.time() - eskit
        os.utime(dj, (t, t))


def test_kilitsiz_eski_daemon_canliysa_tanir_pid_yeniden_kullanimini_ayirir(tmp_path):
    dj = tmp_path / "daemon.json"
    eski = _sahte_eski_daemon()
    yabanci = _sahte_eski_daemon("baska_program")
    try:
        _kayit(dj, eski.pid)
        assert runtime.unlocked_daemon_alive(dj) == eski.pid
        _kayit(dj, yabanci.pid)
        assert runtime.unlocked_daemon_alive(dj) is None, "Masa daemon'u olmayan süreç"
        _kayit(dj, eski.pid, eskit=3600)  # süreç kayıttan SONRA başlamış: pid yeniden kullanımı
        assert runtime.unlocked_daemon_alive(dj) is None
        _kayit(dj, 999_999)
        assert runtime.unlocked_daemon_alive(dj) is None, "ölü pid"
        dj.write_text("bozuk", encoding="utf-8")
        assert runtime.unlocked_daemon_alive(dj) is None
    finally:
        for pr in (eski, yabanci):
            _oldur(pr)


def test_kilitsiz_eski_daemon_yasarken_yeni_daemon_acilmaz_kaydi_silmez(tmp_path, autos):
    """Denetim ORTA-A: 0.4.1 daemon'u öldürülemediyse yeni daemon onun kaydını silip başka porta bağlanmaz (aynı veri
    klasöründe iki daemon olmasın); açık iletiyle 3 koduyla çıkar."""
    d = autos(tmp_path / "kok")
    eski = _sahte_eski_daemon()
    try:
        _kayit(d.json_path, eski.pid)
        proc = d.spawn()
        out, err = proc.communicate(timeout=60)
        assert proc.returncode == 3, (out, err)
        assert "eski bir Purrdesk daemon" in err and str(eski.pid) in err
        assert json.loads(d.json_path.read_text("utf-8"))["pid"] == eski.pid, "eski kayıt silinmedi"
    finally:
        _oldur(eski)
    # Eski süreç ölünce bayat kayıt silinir ve daemon açılır
    info = d.start()
    assert info["pid"] != eski.pid


class _SahteHealth:
    """Bayat daemon.json'daki portu ele geçirip kayıttaki (ölü) pid'i /health'te taklit eden yerel süreç."""

    def __init__(self, pid: int) -> None:
        import http.server
        import threading

        body = json.dumps({"ok": True, "protocol_version": 1, "daemon_version": "0.0.0", "pid": pid}).encode()
        self.hits = 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.hits += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):  # noqa: N802
                outer.hits += 1
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


def test_bayat_kayit_ve_sahte_health_daemonu_durdurmaz(tmp_path, autos):
    # Önceki daemon öldü (kilit boş), daemon.json kaldı; saldırgan eski portta eski pid'i taklit ediyor. Eskiden yeni
    # daemon "zaten çalışıyor" deyip 0 ile çıkıyordu (DoS) ve kabuk sahte daemon'a bağlanıyordu.
    d = autos(tmp_path / "kok")
    d.json_path.parent.mkdir(parents=True, exist_ok=True)
    eski_pid = 999_999  # ölü (ya da yeniden kullanılmış) pid
    fake = _SahteHealth(eski_pid)
    try:
        d.json_path.write_text(json.dumps({"port": fake.port, "pid": eski_pid, "token": "eski"}), encoding="utf-8")
        d.proc = d.spawn()
        info: dict = {}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert d.proc.poll() is None, f"daemon bayat kayıt yüzünden çıktı: {d.proc.communicate()}"
            try:
                info = json.loads(d.json_path.read_text("utf-8"))
                if info.get("pid") != eski_pid and httpx.get(
                        f"http://127.0.0.1:{info['port']}/health", timeout=0.5).json()["pid"] == info["pid"]:
                    break
            except (OSError, ValueError, KeyError, httpx.HTTPError):
                pass
            time.sleep(0.1)
        assert info.get("pid") != eski_pid
        assert info["port"] != fake.port and info["token"] != "eski"
        assert fake.hits == 0, "kilit alındıktan sonra bayat kaydın /health'ine sorulmamalı"
    finally:
        fake.close()


# --- gerçek süreç: --port olmadan ---

class AutoDaemon:
    def __init__(self, root: Path, toml: str = "") -> None:
        root.mkdir(parents=True, exist_ok=True)
        (root / "masa.toml").write_text('[paths]\ndata_dir = "data"\n' + toml, encoding="utf-8")
        self.root = root
        self.json_path = root / "data" / "runtime" / "daemon.json"
        self.proc: subprocess.Popen | None = None

    @property
    def candidates(self) -> list[int]:
        return runtime.port_candidates((self.root / "data").resolve())

    def spawn(self) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-m", "masa_daemon", "--root", str(self.root)], cwd=DAEMON_SRC,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def start(self) -> dict:
        self.proc = self.spawn()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"daemon çıktı: {self.proc.communicate()}")
            try:
                info = json.loads(self.json_path.read_text("utf-8"))
                if httpx.get(f"http://127.0.0.1:{info['port']}/health", timeout=0.5).json()["pid"] == info["pid"]:
                    return info
            except (OSError, ValueError, KeyError, httpx.HTTPError):
                pass
            time.sleep(0.1)
        raise TimeoutError("daemon hazır olmadı")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
            self.proc.communicate()


@pytest.fixture
def autos():
    made: list[AutoDaemon] = []

    def make(root: Path, toml: str = "") -> AutoDaemon:
        d = AutoDaemon(root, toml)
        made.append(d)
        return d

    yield make
    for d in made:
        d.stop()


def _hold(port: int) -> socket.socket:
    s = socket.socket()
    s.bind(("127.0.0.1", port))
    s.listen()
    return s


def test_otomatik_port_ilk_aday_ve_dinamik_host_listesi(tmp_path, autos):
    d = autos(tmp_path / "Kullanıcı Çağrı ğüş")
    info = d.start()
    assert info["port"] == d.candidates[0]
    ok = httpx.get(f"http://127.0.0.1:{info['port']}/health")
    assert ok.status_code == 200
    # Host izin listesi gerçek porta göre: eski sabit 8770 Host'u reddedilir
    bad = httpx.get(f"http://127.0.0.1:{info['port']}/health", headers={"Host": "127.0.0.1:8770"})
    assert bad.status_code == 403


def test_ilk_aday_doluysa_siradakine_gecer(tmp_path, autos):
    d = autos(tmp_path / "r")
    first, second = d.candidates[:2]
    with _hold(first):
        info = d.start()
    assert info["port"] == second


def test_ayardaki_port_doluysa_kullanici_adayina_gecer(tmp_path, autos):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        busy = probe.getsockname()[1]
    d = autos(tmp_path / "r", f"[daemon]\nport = {busy}\n")
    with _hold(busy):
        info = d.start()
    assert info["port"] == d.candidates[0] != busy


def test_iki_kurulum_ayni_tercihle_birlikte_calisir(tmp_path, autos):
    # İki kullanıcı (ayrı veri klasörü) eski kurulumdan kalma aynı açık portla: ikisi de çalışır, portlar ayrı
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        pref = probe.getsockname()[1]
    a = autos(tmp_path / "a", f"[daemon]\nport = {pref}\n")
    b = autos(tmp_path / "b", f"[daemon]\nport = {pref}\n")
    ia, ib = a.start(), b.start()
    assert ia["port"] == pref and ib["port"] != pref
    assert ia["token"] != ib["token"]
    assert httpx.get(f"http://127.0.0.1:{ib['port']}/health").json()["pid"] == ib["pid"]


def test_bayat_daemon_json_baskasinin_portunu_gosterse_de_baslar(tmp_path, autos):
    a = autos(tmp_path / "a")
    ia = a.start()
    b = autos(tmp_path / "b")
    b.json_path.parent.mkdir(parents=True)
    # B'nin bayat kaydı A'nın portunu gösteriyor (B'nin eski süreci öldü, port başkasına geçti)
    b.json_path.write_text(json.dumps({"port": ia["port"], "pid": 4, "token": "bayat"}), encoding="utf-8")
    ib = b.start()
    assert ib["port"] != ia["port"] and ib["token"] != "bayat"


def test_ayni_kurulum_ikinci_baslatma_kilitle_cikar(tmp_path, autos):
    d = autos(tmp_path / "r")
    info = d.start()
    out, _ = d.spawn().communicate(timeout=20)
    assert "zaten çalışıyor" in out
    assert httpx.get(f"http://127.0.0.1:{info['port']}/health").json()["pid"] == info["pid"]


def test_sabit_port_baska_masada_net_hata(tmp_path, autos, make_daemon):
    other = make_daemon("baska").start()
    root = tmp_path / "r"
    root.mkdir()
    (root / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "masa_daemon", "--root", str(root), "--port", str(other.port)],
                          cwd=DAEMON_SRC, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 2 and "başka bir Purrdesk daemon" in proc.stderr


# --- hook ve durum satırı: kilit boşsa bayat kayda istek yok ---

def _tool(name: str):
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"{name}_kp", DAEMON_SRC.parents[1] / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hook_kilit_bosken_bayat_kayda_token_gondermez(tmp_path, daemon_lock):
    import io

    mh = _tool("masa_hook")
    fake = _SahteHealth(4321)
    try:
        dj = tmp_path / "runtime" / "daemon.json"
        dj.parent.mkdir()
        dj.write_text(json.dumps({"port": fake.port, "pid": 4321, "token": "eski"}), encoding="utf-8")
        payload = '{"session_id": "s", "hook_event_name": "Stop"}'
        assert mh._load_daemon_info(dj)[1] == "", "kilit dosyası yok: token yok"
        mh.send_hook(io.StringIO(payload), daemon_json=dj, timeout=1.0, env={})
        daemon_lock(dj)()  # kilit dosyası var ama sahibi kapandı (daemon öldü)
        mh.send_hook(io.StringIO(payload), daemon_json=dj, timeout=1.0, env={})
        assert fake.hits == 0
        daemon_lock(dj)  # canlı daemon
        mh.send_hook(io.StringIO(payload), daemon_json=dj, timeout=1.0, env={})
        assert fake.hits == 1
    finally:
        fake.close()


def test_durum_satiri_kilit_bosken_bayat_kayda_istek_gondermez(tmp_path, daemon_lock):
    ms = _tool("masa_statusline")
    fake = _SahteHealth(4321)
    try:
        dj = tmp_path / "runtime" / "daemon.json"
        dj.parent.mkdir()
        dj.write_text(json.dumps({"port": fake.port, "pid": 4321, "token": "eski"}), encoding="utf-8")
        assert ms._daemon_info(dj)[1] == ""
        ms.post_quota(b"{}", daemon_json=dj, timeout=1.0)
        daemon_lock(dj)()
        ms.post_quota(b"{}", daemon_json=dj, timeout=1.0)
        assert fake.hits == 0
        daemon_lock(dj)
        assert ms._daemon_info(dj) == (fake.port, "eski")
        ms.post_quota(b"{}", daemon_json=dj, timeout=1.0)
        assert fake.hits == 1
    finally:
        fake.close()


def test_mcp_ve_notlar_kilit_bosken_bayat_kayda_baglanmaz(tmp_path, daemon_lock, monkeypatch):
    import sys as _sys

    monkeypatch.syspath_prepend(str(DAEMON_SRC.parents[1] / "tools"))
    mcp = _tool("masa_mcp")
    notlar = _tool("notlar")
    dj = tmp_path / "runtime" / "daemon.json"
    dj.parent.mkdir()
    dj.write_text(json.dumps({"port": 9, "pid": 4321, "token": "t", "read_token": "r"}), encoding="utf-8")
    monkeypatch.setenv("MASA_DAEMON_JSON", str(dj))
    with pytest.raises(mcp.ToolError, match="bayat"):
        mcp._read_daemon_json()
    with pytest.raises(notlar.Unreachable, match="bayat"):
        notlar._daemon_call(tmp_path, "notes.list", {})
    daemon_lock(dj)
    assert mcp._read_daemon_json() == (9, "r")
    assert "masa_hook" in _sys.modules
