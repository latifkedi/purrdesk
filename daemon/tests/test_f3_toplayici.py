"""F3-1 toplayıcı çerçevesi: panel sözleşmesi, HTTP yardımcısı, atomik yazma, panel yalıtımı, daemon okuyucu,
süreç yönetimi, Günlük Bakış taşınması. Ağ testleri yerel sahte sunucuyla; gerçek internet yok."""

import contextlib
import importlib.util
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from masa_collectors import runner
from masa_collectors.http import Http, HttpError, build_opener
from masa_collectors.panel import PanelError, check, discover, load_spec
from masa_daemon import protocol as p
from masa_daemon.config import load_config
from masa_daemon.panels import PanelService, collector_command, panel_settings
from masa_daemon.vault.daily_brief import DailyBriefReader, read_panel_brief
from masa_daemon.ws_control import ControlError

from conftest import free_port

FIX = Path(__file__).parent / "fixtures" / "panels"
REPO = Path(__file__).resolve().parents[2]
NOW_MS = int(time.time() * 1000)


@pytest.fixture(autouse=True)
def _taze_simdi():
    """Tam koşu dakikalar sürer: "şimdi" her testte tazelenir (modül yüklenme anı değil)."""
    global NOW_MS
    NOW_MS = runner.now_ms()


def make_panel(root: Path, dirname: str, code: str, schema: dict | None = None, **conf) -> Path:
    d = root / dirname
    d.mkdir(parents=True)
    conf = {"interval_s": 10, "stale_after_s": 60, "timeout_s": 10, "privacy": "E0", **conf}
    (d / "panel.toml").write_text("\n".join(f"{k} = {json.dumps(v)}" for k, v in conf.items()) + "\n", "utf-8")
    (d / "collect.py").write_text(code, "utf-8")
    (d / "schema.json").write_text(json.dumps(schema or {"type": "object"}), "utf-8")
    return d


def wait_for(pred, timeout: float = 20, step: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if (got := pred()):
            return got
        time.sleep(step)
    raise AssertionError("koşul zamanında sağlanmadı")


# ---------------- panel sözleşmesi ----------------

def test_merhaba_paneli_gecerli():
    spec = load_spec(FIX / "merhaba", FIX)
    assert (spec.name, spec.title, spec.privacy, spec.interval_s, spec.stale_after_s) == ("merhaba", "Merhaba", "E0", 10, 60)
    assert spec.settings == {"mesaj": "Merhaba, Masa"}


@pytest.mark.parametrize("name", ["..", ".", "Buyuk", "a b", "x" * 41, "-bas", "a/b", "ç"])
def test_panel_adi_yol_kacisi_ve_gecersiz_ad(tmp_path, name):
    with pytest.raises(PanelError):
        load_spec(tmp_path / name, tmp_path)


@pytest.mark.parametrize("conf,msg", [
    ({"privacy": "E3"}, "privacy"), ({"name": "baska"}, "name"), ({"interval_s": 1}, "interval_s"),
    ({"timeout_s": True}, "timeout_s"), ({"stale_after_s": "x"}, "stale_after_s"), ({"title": ""}, "title"),
])
def test_panel_toml_gecersiz_degerler(tmp_path, conf, msg):
    make_panel(tmp_path, "p", "def collect(ctx): return {}", **conf)
    with pytest.raises(PanelError, match=msg):
        load_spec(tmp_path / "p", tmp_path)


def test_kesif_eksik_bozuk_ve_gizli_klasorler(tmp_path):
    make_panel(tmp_path, "iyi", "def collect(ctx): return {}")
    make_panel(tmp_path, "eksik", "")
    (tmp_path / "eksik" / "collect.py").unlink()
    make_panel(tmp_path, "bozuk-toml", "")
    (tmp_path / "bozuk-toml" / "panel.toml").write_text("name = ", "utf-8")
    make_panel(tmp_path, "sema-dizi", "")
    (tmp_path / "sema-dizi" / "schema.json").write_text("[]", "utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "_taslak").mkdir()
    (tmp_path / "dosya.txt").write_text("x", "utf-8")
    specs, errors = discover(tmp_path)
    assert [s.name for s in specs] == ["iyi"]
    assert set(errors) == {"eksik", "bozuk-toml", "sema-dizi"}
    assert discover(tmp_path / "yok") == ([], {})


def test_kok_disina_junction_reddedilir(tmp_path):
    root, dis = tmp_path / "panels", tmp_path / "dis"
    root.mkdir()
    make_panel(dis, "kacak", "def collect(ctx): return {}")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "kacak"), str(dis / "kacak")], check=True,
                   capture_output=True)
    specs, errors = discover(root)
    assert specs == [] and "dışına" in errors["kacak"]


def test_sema_alt_kumesi():
    s = {"type": "object", "required": ["a"], "additionalProperties": False,
         "properties": {"a": {"type": "array", "maxItems": 2, "items": {"type": "integer", "minimum": 0}},
                        "b": {"type": ["string", "null"], "maxLength": 3, "enum": ["x", None]}}}
    assert check(s, {"a": [1, 2]}) is None
    assert check(s, {"a": [1, 2], "b": None}) is None
    assert "zorunlu" in check(s, {})
    assert "öğe" in check(s, {"a": [1, 2, 3]})
    assert "aralık" in check(s, {"a": [-1]})
    assert "tür" in check(s, {"a": [True]})  # bool tam sayı sayılmaz
    assert "fazla" in check(s, {"a": [], "c": 1})
    assert "izinli" in check(s, {"a": [], "b": "y"})


# ---------------- HTTP yardımcısı (yerel sahte sunucu) ----------------

class _Handler(BaseHTTPRequestHandler):
    hits: dict[str, int] = {}

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        if not any(k == "Content-Length" for k, _ in headers):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(body)

    def do_GET(self):
        n = self.hits[self.path] = self.hits.get(self.path, 0) + 1
        if self.path == "/ok":
            self._send(200, b'{"a": 1}')
        elif self.path == "/ua":
            self._send(200, self.headers.get("User-Agent", "").encode())
        elif self.path == "/flaky":
            self._send(503) if n < 3 else self._send(200, b"tamam")
        elif self.path == "/404":
            self._send(404)
        elif self.path == "/buyuk-baslik":
            self._send(200, b"x", [("Content-Length", "999999999")])
        elif self.path == "/buyuk-akis":
            self.send_response(200)
            self.end_headers()
            with contextlib.suppress(OSError):
                for _ in range(64):
                    self.wfile.write(b"y" * 4096)
            self.close_connection = True
        elif self.path in ("/dongu1", "/dongu2"):
            self._send(302, headers=[("Location", "/dongu2" if self.path == "/dongu1" else "/dongu1")])
        elif self.path == "/yavas":
            time.sleep(3)
            self._send(200, b"gec")
        elif self.path == "/nan":
            self._send(200, b'{"a": NaN}')
        else:
            self._send(404)


@pytest.fixture
def server():
    _Handler.hits = {}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", _Handler.hits
    srv.shutdown()
    srv.server_close()


def test_http_basari_json_ve_tarayici_kimligi(server):
    base, _ = server
    h = Http(retries=0)
    assert h.get_json(base + "/ok") == {"a": 1}
    assert h.get(base + "/ua").decode().startswith("Mozilla/5.0")


def test_http_5xx_artan_beklemeyle_yeniden_dener(server):
    base, hits = server
    sleeps: list[float] = []
    assert Http(retries=3, backoff=0.5, sleep=sleeps.append).get(base + "/flaky") == b"tamam"
    assert hits["/flaky"] == 3 and sleeps == [0.5, 1.0]


def test_http_4xx_tekrar_denemez(server):
    base, hits = server
    with pytest.raises(HttpError, match="HTTP 404"):
        Http(retries=3, sleep=lambda _s: None).get(base + "/404")
    assert hits["/404"] == 1


@pytest.mark.parametrize("path", ["/buyuk-baslik", "/buyuk-akis"])
def test_http_boyut_ust_siniri(server, path):
    base, hits = server
    with pytest.raises(HttpError, match="çok büyük"):
        Http(retries=2, max_bytes=10_000, sleep=lambda _s: None).get(base + path)
    assert hits[path] == 1  # boyut hatası tekrar denenmez


def test_http_yonlendirme_dongusu(server):
    base, hits = server
    t = time.monotonic()
    with pytest.raises(HttpError):
        Http(retries=3, sleep=lambda _s: None).get(base + "/dongu1")
    assert time.monotonic() - t < 5 and hits["/dongu1"] + hits.get("/dongu2", 0) <= 4


@pytest.mark.parametrize("url", ["file:///C:/Windows/win.ini", "ftp://x/y", "javascript:alert(1)", "C:\\x"])
def test_http_yalniz_http_https(url):
    with pytest.raises(HttpError, match="yalnız"):
        Http().get(url)


def test_http_zaman_asimi(server):
    base, _ = server
    t = time.monotonic()
    with pytest.raises(HttpError):
        Http(timeout=0.5, retries=0).get(base + "/yavas")
    assert time.monotonic() - t < 2.5


def test_http_gecersiz_json_sabiti(server):
    base, _ = server
    with pytest.raises(HttpError, match="JSON"):
        Http(retries=0).get_json(base + "/nan")


def test_tls_dogrulamasi_acik():
    handlers = [h for h in build_opener().handlers if h.__class__.__name__ == "HTTPSHandler"]
    ctx = handlers[0]._context
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


# ---------------- atomik yazma ----------------

def test_atomik_yazma_eszamanli_yazici_okuyucu(tmp_path):
    target = tmp_path / "p.json"
    bad: list[str] = []
    stop = threading.Event()

    errors: list[Exception] = []

    def writer(tag):
        try:
            for i in range(60):
                runner.atomic_write(target, {"w": tag, "i": i, "pad": "x" * 2000})
        except OSError as e:
            errors.append(e)

    def reader():
        while not stop.is_set():
            try:
                json.loads(target.read_bytes())
            except FileNotFoundError:
                pass
            except PermissionError:
                pass  # Windows: replace anındaki paylaşım ihlali okuyucuya da yansır; yarım içerik değil
            except ValueError as e:
                bad.append(str(e))
            time.sleep(0.001)  # daemon okuyucusu sıcak döngü değil (2 sn'de bir); yine de sık okur

    rt = threading.Thread(target=reader)
    rt.start()
    ws = [threading.Thread(target=writer, args=(t,)) for t in "ab"]
    for w in ws:
        w.start()
    for w in ws:
        w.join()
    stop.set()
    rt.join()
    assert bad == [] and errors == []
    assert json.loads(target.read_bytes())["i"] == 59
    assert [x.name for x in tmp_path.iterdir()] == ["p.json"]  # geçici dosya kalmadı


def test_atomik_yazma_kilitliyse_yeniden_dener(tmp_path, monkeypatch):
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("kilitli")
        real(a, b)

    monkeypatch.setattr(runner.os, "replace", flaky)
    runner.atomic_write(tmp_path / "x.json", {"a": 1}, sleep=lambda _s: None)
    assert json.loads((tmp_path / "x.json").read_text("utf-8")) == {"a": 1} and len(calls) == 3


def test_atomik_yazma_hep_kilitliyse_hata_ve_temiz(tmp_path, monkeypatch):
    def locked(a, b):
        raise PermissionError("kilitli")

    monkeypatch.setattr(runner.os, "replace", locked)
    with pytest.raises(PermissionError):
        runner.atomic_write(tmp_path / "x.json", {"a": 1}, attempts=3, sleep=lambda _s: None)
    assert list(tmp_path.iterdir()) == []


def test_nan_yazilmaz(tmp_path):
    with pytest.raises(ValueError):
        runner.atomic_write(tmp_path / "x.json", {"a": float("nan")})


# ---------------- tek panel koşusu (alt süreç) ----------------

def _run(tmp_path, code, schema=None, settings=None, **conf):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir(exist_ok=True)
    spec = load_spec(make_panel(panels, "t", code, schema, **conf), panels)
    return runner.run_panel(spec, out, settings or {}), out


def _data(out: Path, name="t"):
    env = json.loads((out / f"{name}.json").read_text("utf-8"))
    assert env["panel"] == name and isinstance(env["generated_at"], int)
    return env["data"]


def test_koşu_basarili_print_sonucu_bozmaz(tmp_path):
    err, out = _run(tmp_path, "def collect(ctx):\n    print('gürültü')\n    return {'a': ctx.settings['x']}\n",
                    settings={"x": "ç"})
    assert err is None and _data(out) == {"a": "ç"}


def test_onceki_veri_ctx_previous(tmp_path):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir()
    shutil.copytree(FIX / "merhaba", panels / "merhaba")
    spec = load_spec(panels / "merhaba", panels)
    assert runner.run_panel(spec, out, spec.settings) is None
    assert runner.run_panel(spec, out, spec.settings) is None
    assert _data(out, "merhaba") == {"mesaj": "Merhaba, Masa", "sayac": 2}


@pytest.mark.parametrize("code,needle", [
    ("def collect(ctx):\n    raise RuntimeError('kaynak düştü')\n", "kaynak düştü"),
    ("def collect(ctx):\n    return [1]\n", "sözlük"),
    ("def collect(ctx):\n    return {'a': float('nan')}\n", "ValueError"),
    ("import sys\ndef collect(ctx):\n    sys.exit(3)\n", "SystemExit"),
    ("import os\ndef collect(ctx):\n    os._exit(3)\n", "okunamadı"),
    ("def collect(ctx):\n    return {'a': 'metin'}\n", "şemaya"),
    ("sözdizimi hatası (\n", "SyntaxError"),
])
def test_koşu_hatalari_onceki_veriyi_korur(tmp_path, code, needle):
    out = tmp_path / "out"
    out.mkdir()
    runner.atomic_write(out / "t.json", {"panel": "t", "generated_at": 1, "data": {"a": 1}})
    err, _ = _run(tmp_path, code, schema={"type": "object", "properties": {"a": {"type": "integer"}}})
    assert err and needle in err, err
    assert _data(out) == {"a": 1}


def test_asili_panel_zaman_asimiyla_oldurulur(tmp_path):
    t = time.monotonic()
    err, _ = _run(tmp_path, "import time\ndef collect(ctx):\n    time.sleep(120)\n", timeout_s=2)
    assert err and "zaman aşımı" in err and time.monotonic() - t < 10


def test_cok_buyuk_cikti(tmp_path):
    err, out = _run(tmp_path, "def collect(ctx):\n    return {'x': 'a' * 50000}\n", max_bytes=10_000)
    assert err and "çok büyük" in err and not (out / "t.json").exists()


def test_alt_surec_ortami_vault_ve_token_tasimaz(tmp_path, monkeypatch):
    monkeypatch.setenv("MASA_TOKEN", "gizli-token-123")
    monkeypatch.setenv("MASA_VAULT", "C:\\gizli-vault")
    err, out = _run(tmp_path, "import os, sys\ndef collect(ctx):\n    return {'env': dict(os.environ), 'argv': sys.argv,"
                              " 'cwd': os.getcwd()}\n")
    assert err is None
    text = json.dumps(_data(out))
    assert "gizli-token-123" not in text and "gizli-vault" not in text and "MASA_" not in text


def test_toplayici_paketi_masa_daemon_import_etmez():
    code = "import sys, masa_collectors.runner, masa_collectors.http; print([m for m in sys.modules if m.startswith('masa_daemon')])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=runner.clean_env(), check=True)
    assert out.stdout.strip() == "[]"


# ---------------- zamanlayıcı: bir panel diğerini etkilemez ----------------

def test_asili_ve_coken_panel_digerini_etkilemez(tmp_path):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir()
    make_panel(panels, "asili", "import time\ndef collect(ctx):\n    time.sleep(120)\n", timeout_s=4)
    make_panel(panels, "coken", "def collect(ctx):\n    raise ValueError('bozuk kaynak')\n")
    make_panel(panels, "iyi", "def collect(ctx):\n    return {'ok': True}\n")
    stop = threading.Event()
    sched = runner.Scheduler(panels, out, {}, stop.is_set)
    th = threading.Thread(target=sched.loop, kwargs={"step": 0.1}, daemon=True)
    th.start()
    try:
        wait_for(lambda: (out / "iyi.json").exists(), timeout=4)  # asılı panel 4 sn sürerken
        h = wait_for(lambda: runner.read_json(out / "asili.health.json", 10_000), timeout=15)
        assert "zaman aşımı" in h["last_error"] and h["failures"] == 1 and h["stale"] is True
        hc = runner.read_json(out / "coken.health.json", 10_000)
        assert "bozuk kaynak" in hc["last_error"] and hc["last_success"] is None
        hi = runner.read_json(out / "iyi.health.json", 10_000)
        assert hi["failures"] == 0 and hi["stale"] is False and isinstance(hi["last_success"], int)
    finally:
        stop.set()
        th.join(5)


def test_ilk_gecikme_taze_bayat_gelecek_bozuk(tmp_path):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir()
    spec = load_spec(make_panel(panels, "t", "", interval_s=600), panels)
    sched = runner.Scheduler(panels, out, {}, lambda: True)
    assert sched._first_delay(spec) == 0  # veri yok
    now = runner.now_ms()
    for gen, expect in [(now - 60_000, "bekle"), (now - 900_000, 0), (now + 86_400_000, 0)]:
        runner.atomic_write(out / "t.json", {"panel": "t", "generated_at": gen, "data": {}})
        got = sched._first_delay(spec)
        assert (500 < got <= 540) if expect == "bekle" else got == 0
    (out / "t.json").write_text("{yarım", "utf-8")
    assert sched._first_delay(spec) == 0


def test_saglik_dosyasi_yeniden_baslatmada_korunur(tmp_path):
    panels, out = tmp_path / "panels", tmp_path / "out"
    out.mkdir()
    make_panel(panels, "t", "")
    runner.atomic_write(out / "t.health.json", {"panel": "t", "last_success": 5, "last_error": None,
                                                "last_error_at": None, "failures": 0})
    sched = runner.Scheduler(panels, out, {}, lambda: True)
    sched.rescan()
    assert sched.health["t"]["last_success"] == 5


# ---------------- daemon: panel okuyucu ----------------

def _cfg(tmp_path, local: str = ""):
    (tmp_path / "vault").mkdir(exist_ok=True)
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "."\ndata_dir = "data"\n', "utf-8")
    if local:
        (tmp_path / "masa.local.toml").write_text(local, "utf-8")
    return load_config(tmp_path, free_port())


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _svc(tmp_path, **kw):
    cfg = _cfg(tmp_path)
    svc = PanelService(cfg, SimpleNamespace(publish=lambda *a: None), spawn=False, **kw)
    svc.out.mkdir(parents=True, exist_ok=True)
    return svc


def _write(svc, name, gen, data=None):
    runner.atomic_write(svc.out / f"{name}.json", {"panel": name, "generated_at": gen, "data": data or {"v": gen}})


def test_bayat_yalniz_kendi_karti_o14(tmp_path):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "eski", "", stale_after_s=60)
    make_panel(svc.panels_dir, "taze", "", stale_after_s=60)
    _write(svc, "eski", NOW_MS - 7_200_000)
    _write(svc, "taze", NOW_MS - 5_000)
    svc.rescan()
    svc.poll_once()
    got = {x.name: x for x in svc.panels()}
    assert got["eski"].stale is True and got["eski"].data == {"v": NOW_MS - 7_200_000}  # son veri yine görünür
    assert got["taze"].stale is False


def test_bozuk_yarim_dosya_son_iyi_veriyi_korur_silinince_bosalir(tmp_path):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "t", "")
    _write(svc, "t", NOW_MS)
    svc.rescan()
    svc.poll_once()
    (svc.out / "t.json").write_text('{"panel": "t", "generated_at": ', "utf-8")
    svc.poll_once()
    assert svc.build("t").data == {"v": NOW_MS}
    (svc.out / "t.json").write_text(json.dumps({"panel": "baska", "generated_at": 1, "data": {}}), "utf-8")
    svc.poll_once()
    assert svc.build("t").data == {"v": NOW_MS}
    (svc.out / "t.json").unlink()
    svc.poll_once()
    assert svc.build("t").data is None and svc.build("t").stale


def test_saat_geri_gitmesi(tmp_path):
    clock = Clock()
    svc = _svc(tmp_path, mono=clock)
    make_panel(svc.panels_dir, "t", "", stale_after_s=60)
    _write(svc, "t", NOW_MS + 86_400_000)  # açılışta gelecek tarihli: güvenilmez → bayat
    svc.rescan()
    svc.poll_once()
    assert svc.build("t").stale
    time.sleep(0.02)
    _write(svc, "t", NOW_MS + 86_400_000 + 1)  # çalışırken yazıldı: yaş monoton saatle ölçülür
    svc.poll_once()
    assert not svc.build("t").stale
    clock.t += 61
    assert svc.build("t").stale


def test_ag_yokken_son_veriyle_acilis_ve_olay(tmp_path):
    import asyncio
    published = []
    cfg = _cfg(tmp_path)
    svc = PanelService(cfg, SimpleNamespace(publish=lambda e, d: published.append((e, d))), spawn=False, poll_s=0.05)
    make_panel(svc.panels_dir, "t", "", stale_after_s=3600)
    svc.out.mkdir(parents=True)
    _write(svc, "t", NOW_MS - 600_000)

    async def main():
        await svc.start()
        first = svc.panels()
        time.sleep(0.02)
        _write(svc, "t", NOW_MS, {"yeni": 1})
        for _ in range(100):
            await asyncio.sleep(0.02)
            if published:
                break
        await svc.stop()
        return first

    first = asyncio.run(main())
    assert first[0].data == {"v": NOW_MS - 600_000} and first[0].stale is False
    assert published and published[-1][0] == "panel.updated" and published[-1][1].data == {"yeni": 1}


def test_get_kacis_ve_sorunlu_panel(tmp_path):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "iyi", "")
    make_panel(svc.panels_dir, "sorunlu", "", privacy="E4")
    svc.rescan()
    for name in ("../iyi", "..", "sorunlu", "yok", "İYİ"):
        with pytest.raises(ControlError):
            svc.get(p.DataPanelGetParams(name=name))
    assert svc.get(p.DataPanelGetParams(name="iyi")).name == "iyi"
    probs = {x.name: x.problem for x in svc.panels()}
    assert probs["iyi"] is None and "privacy" in probs["sorunlu"]


def test_saglik_hatasi_yalniz_son_deneme_basarisizsa(tmp_path):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "t", "")
    svc.rescan()
    h = {"panel": "t", "last_success": 10, "last_error": "HTTP 503", "last_error_at": 20, "failures": 1}
    runner.atomic_write(svc.out / "t.health.json", h)
    assert svc.build("t").last_error == "HTTP 503"
    runner.atomic_write(svc.out / "t.health.json", {**h, "last_success": 30})
    assert svc.build("t").last_error is None


def test_panel_ayarlari_vaulta_isaret_edeni_dusurur(tmp_path):
    vault = (tmp_path / "vault").resolve()
    cfg = _cfg(tmp_path, "[panels.haber]\nkaynak = \"https://ornek.test/rss\"\n"
                         f"mutlak = {json.dumps(str(vault / 'projeler'))}\n"
                         "goreli = \"vault/ozel\"\n"
                         f"liste = [\"a\", {json.dumps(str(vault).replace(chr(92), '/') + '/x')}]\n"
                         "sayi = 3\n"
                         "[panels.\"../kacak\"]\nx = 1\n")
    got = panel_settings(cfg)
    assert got == {"haber": {"kaynak": "https://ornek.test/rss", "sayi": 3}}


def test_toplayici_komutu_vault_ve_token_icermez(tmp_path):
    cfg = _cfg(tmp_path)
    cmd = " ".join(collector_command(cfg.root / "panels", cfg.data_dir / "panels"))
    assert str(cfg.vault_root) not in cmd and "token" not in cmd.lower()
    assert not any(k.startswith("MASA_") for k in runner.clean_env())


# ---------------- Günlük Bakış taşınması ----------------

def _gunluk_bakis():
    spec = importlib.util.spec_from_file_location("gb_test", REPO / "panels" / "gunluk-bakis" / "collect.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeHttp:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        for key, body in self.routes.items():
            if key in url:
                return body
        raise HttpError("ağ yok")


YAHOO = json.dumps({"chart": {"result": [{"meta": {"regularMarketPrice": 10000.0, "previousClose": 9900.0}}]}}).encode()
TRUNCGIL = json.dumps({"USD": {"Satış": "34,50", "Değişim": "%0,10"}, "EUR": {"Satış": "37,10", "Değişim": "%-0,20"},
                       "gram-altin": {"Satış": "3.050,25", "Değişim": "%1,00"}}, ensure_ascii=False).encode()


def test_gunluk_bakis_toplayicisi_sema_ve_okuyucu(tmp_path, monkeypatch):
    mod = _gunluk_bakis()
    monkeypatch.setattr(mod.db, "http_get", mod.db.http_get)  # test sonunda modül geneli geri gelir
    ctx = SimpleNamespace(http=FakeHttp({"yahoo": YAHOO, "truncgil": TRUNCGIL}), previous=None,
                          settings={"ahbar_path": str(tmp_path / "yok.json"), "market_4": "EUR/TRY"},
                          now=lambda: __import__("datetime").datetime.now(__import__("datetime").UTC))
    data = mod.collect(ctx)
    spec = load_spec(REPO / "panels" / "gunluk-bakis", REPO / "panels")
    assert check(spec.schema, data) is None
    assert [m["key"] for m in data["markets"]] == ["bist100", "usd_try", "gram_altin", "eur_try"]
    assert not any(m["stale"] for m in data["markets"])
    path = tmp_path / "gunluk-bakis.json"
    runner.atomic_write(path, {"panel": "gunluk-bakis", "generated_at": NOW_MS, "data": data})
    brief = read_panel_brief(path)
    assert brief is not None and brief.stale is False and brief.markets[1].value == 34.5


def test_gunluk_bakis_ag_yokken_hata_verir_son_veri_kalir(tmp_path, monkeypatch):
    mod = _gunluk_bakis()
    monkeypatch.setattr(mod.db, "http_get", mod.db.http_get)
    ctx = SimpleNamespace(http=FakeHttp({}), previous=None, settings={"ahbar_path": str(tmp_path / "yok.json")},
                          now=lambda: __import__("datetime").datetime.now(__import__("datetime").UTC))
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        mod.collect(ctx)


def test_okuyucu_once_panel_sonra_eski_dosya(tmp_path):
    base = {"generated_at": "2026-11-17T08:00:00+00:00", "expires_at": "2099-01-01T00:00:00+00:00", "news": [],
            "markets": [{"key": k, "label": k, "value": 1.0, "change_pct": 0.0, "as_of": "x", "stale": False}
                        for k in ("a", "b", "c", "d")]}
    legacy, panel = tmp_path / "daily-brief.json", tmp_path / "panels" / "gunluk-bakis.json"
    reader = DailyBriefReader(legacy, panel)
    assert reader.read() is None
    legacy.write_text(json.dumps(base), "utf-8")
    assert reader.read().markets[0].key == "a"
    runner.atomic_write(panel, {"panel": "gunluk-bakis", "generated_at": NOW_MS,
                                "data": {**base, "markets": [{**m, "key": "p" + m["key"]} for m in base["markets"]]}})
    assert reader.read().markets[0].key == "pa"
    panel.write_text("{bozuk", "utf-8")
    assert reader.read().markets[0].key == "a"  # panel bozuk: eski dosya


# ---------------- uçtan uca: gerçek daemon + toplayıcı süreci ----------------

def _children(pid):
    try:
        return [c for c in psutil.Process(pid).children(recursive=True)
                if "masa_collectors" in " ".join(c.cmdline()) and " run " in f" {' '.join(c.cmdline())} "]
    except psutil.Error:
        return []


def _call(port, token, cmd, data):
    from websockets.sync.client import connect
    with connect(f"ws://127.0.0.1:{port}/ws/control", proxy=None, max_size=None) as ws:
        ws.send(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
        assert json.loads(ws.recv(timeout=10))["ok"]
        ws.send(json.dumps({"v": 1, "id": "c", "cmd": cmd, "data": data}))
        while (msg := json.loads(ws.recv(timeout=10))).get("id") != "c":
            pass
        return msg


def test_uctan_uca_o15_yalitim_yeniden_baslatma_yetim(make_daemon):
    d = make_daemon()
    (d.root / "vault").mkdir()
    (d.root / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "."\ndata_dir = "data"\n', "utf-8")
    (d.root / "masa.local.toml").write_text('[panels.probe]\nacik = "deger"\nkapali = "vault/ozel"\n', "utf-8")
    shutil.copytree(FIX / "merhaba", d.root / "panels" / "merhaba")  # Ö15: yalnız klasör
    make_panel(d.root / "panels", "probe", "import os, sys\ndef collect(ctx):\n    return {'env': dict(os.environ),"
               " 'argv': sys.argv, 'cwd': os.getcwd(), 'settings': ctx.settings}\n")
    d.start()
    out = d.root / "data" / "panels"
    probe = wait_for(lambda: runner.read_json(out / "probe.json", 1_000_000), timeout=30)
    info, vault = d.info, str((d.root / "vault").resolve())
    def strings(x):
        if isinstance(x, dict):
            return [s for k, v in x.items() for s in (k, *strings(v))]
        return [s for v in x for s in strings(v)] if isinstance(x, list) else [str(x)]

    text = "\n".join(os.path.normcase(s) for s in strings(probe["data"]))
    assert os.path.normcase(info["token"]) not in text and os.path.normcase(vault) not in text
    assert not any(k.upper().startswith("MASA_") for k in probe["data"]["env"])
    assert os.path.normcase(str(d.root)) in text  # kontrol: yol karşılaştırması gerçekten çalışıyor (cwd)
    assert probe["data"]["settings"] == {"acik": "deger"}
    runners = wait_for(lambda: _children(info["pid"]), timeout=10)
    for proc in runners:
        blob = (" ".join(proc.cmdline()) + json.dumps(proc.environ())).lower()
        assert info["token"].lower() not in blob and vault.lower() not in blob

    got = wait_for(lambda: [x for x in _call(d.port, info["token"], "panel.list", {})["data"]["panels"]
                            if x["name"] == "merhaba" and x["data"]], timeout=20)
    assert got[0]["data"]["mesaj"] == "Merhaba, Masa" and got[0]["stale"] is False
    bad = _call(d.port, info["token"], "panel.get", {"name": "../merhaba"})
    assert bad["ok"] is False and bad["error"]["code"] == "not_found"

    old = {r.pid for r in runners}
    for r in runners:
        with contextlib.suppress(psutil.Error):
            r.kill()
    wait_for(lambda: {c.pid for c in _children(info["pid"])} - old, timeout=20)  # yeniden başladı

    alive = _children(info["pid"])
    psutil.Process(info["pid"]).kill()  # yalnız daemon: toplayıcı yetim kalmamalı
    def _yasiyor(c: psutil.Process) -> bool:
        try:  # is_running ile status arasında süreç ölebilir
            return c.is_running() and c.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    wait_for(lambda: not any(_yasiyor(c) for c in alive), timeout=15)
    d.proc.communicate()


# ---------------- denetçi (17.11): tek bozuk dosya snapshot'ı düşürmez ----------------

@pytest.mark.parametrize("health", [
    {"panel": "t", "last_error": "x", "last_error_at": -5},
    {"panel": "t", "last_error": "x", "last_error_at": True},
    {"panel": "t", "last_error": "x", "last_error_at": 5, "last_success": "dun"},
])
def test_denetim_bozuk_saglik_dosyasi_panelleri_dusurmez(tmp_path, health):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "t", "")
    make_panel(svc.panels_dir, "u", "")
    svc.rescan()
    runner.atomic_write(svc.out / "t.health.json", health)
    got = {x.name: x for x in svc.panels()}
    assert set(got) == {"t", "u"} and got["t"].problem is None


@pytest.mark.parametrize("body", [
    '{"panel":"t","generated_at":5,"data":{"a":NaN}}',
    '{"panel":"t","generated_at":5,"data":{"a":-Infinity}}',
    '{"panel":"t","generated_at":5,"data":{"a":' + "[" * 900 + "]" * 900 + "}}",
    '{"panel":"t","generated_at":5,"data":{"a":' + "[" * 60000 + "]" * 60000 + "}}",
])
def test_denetim_nan_ve_asiri_ic_ice_veri_son_iyi_veriyi_korur(tmp_path, body):
    svc = _svc(tmp_path)
    make_panel(svc.panels_dir, "t", "", max_bytes=200_000)
    _write(svc, "t", NOW_MS)
    svc.rescan()
    svc.poll_once()
    time.sleep(0.02)
    (svc.out / "t.json").write_text(body, "utf-8")
    for panel in svc.poll_once() + svc.panels():
        json.dumps(panel.model_dump(mode="json"), allow_nan=False)  # tarayıcı JSON.parse'ı kırılmaz
    assert svc.build("t").data == {"v": NOW_MS}


def test_denetim_gunluk_bakis_asiri_ic_ice_dosya(tmp_path):
    from masa_daemon.vault.daily_brief import read_daily_brief, read_panel_brief
    f = tmp_path / "g.json"
    f.write_text("[" * 100_000 + "]" * 100_000, "utf-8")
    assert read_daily_brief(f) is None and read_panel_brief(f) is None


@pytest.fixture(autouse=True)
def _yerel_sunucu_ssrf_serbest(monkeypatch):
    """Bu dosyadaki Http testleri 127.0.0.1 üzerindeki sahte sunucuya bağlanır; SSRF süzgeci testleri test_skill_p1.py'de."""
    monkeypatch.setattr("masa_collectors.http.check_url", lambda url, resolver=None: None)
