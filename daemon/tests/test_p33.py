"""P33: kota toplayıcı (quota_samples, /hook/quota, durum satırı sarmalayıcısı, hesap kullanımı önceliği)."""

import base64
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from masa_daemon import account_info, config, protocol as p, quota
from masa_daemon.agents import antigravity
from masa_daemon.app import create_app
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.wiring import account_summaries, merge_usage

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import masa_statusline as ms  # noqa: E402

NOW = 1_800_000_000_000  # ms
H = 3600


def mig_dir(tmp_path: Path) -> Path:
    """P32'nin 0007'si henüz birleşmediyse sahte 0007 ile ardışıklığı tamamlar (migrate boşluk kabul etmez)."""
    d = tmp_path / "mig"
    shutil.copytree(MIGRATIONS_DIR, d)
    if not list(d.glob("0007_*.sql")):
        (d / "0007_test.sql").write_text("SELECT 1;", encoding="utf-8")
    return d


class Hub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def acc(aid: str, cfgdir: str | None = None, tool: str = "claude"):
    return SimpleNamespace(id=aid, label=aid, tool=tool, env={"CLAUDE_CONFIG_DIR": cfgdir} if cfgdir else {},
                           order=1, default=False)


@pytest.fixture
def svc(tmp_path: Path):
    clock = {"now": NOW}
    db = Database(tmp_path / "m.db", mig_dir(tmp_path))
    home = tmp_path / "home"
    cfg = SimpleNamespace(accounts=(acc("ana"), acc("h2", str(tmp_path / "h2"))), quota_pool_file=None)
    s = quota.QuotaService(db, Hub(), cfg, home, now_fn=lambda: clock["now"])
    s.clock = clock
    s.db_ = db
    s.home_ = home
    yield s
    db.close()


def payload(cfgdir, five=(40.0, None), week=(10.0, None), **extra):
    rl = {}
    if five is not None:
        rl["five_hour"] = {"used_percentage": five[0], "resets_at": five[1] or (NOW // 1000 + 3 * H)}
    if week is not None:
        rl["seven_day"] = {"used_percentage": week[0], "resets_at": week[1] or (NOW // 1000 + 80 * H)}
    return {"rate_limits": rl, "config_dir": str(cfgdir), **extra}


def rows(s, where=""):
    return s.db_.with_conn(lambda c: c.execute(f"SELECT provider, account, window, pct, resets_at, certainty "
                                               f"FROM quota_samples {where} ORDER BY id").fetchall())


# --- ayrıştırma ve doğrulama ---

def test_migration_0008_tablo_ve_kisitlar(svc):
    c = svc.db_._conn
    c.execute("INSERT INTO quota_samples(ts, provider, window, pct, certainty) VALUES (1,'claude','5h',50,'official')")
    for bad in ("(1,'claude','5h',101,'official')", "(1,'claude','5h',-1,'official')",
                "(1,'claude','1h',5,'official')", "(1,'claude','5h',5,'gercek')"):
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"INSERT INTO quota_samples(ts, provider, window, pct, certainty) VALUES {bad}")


def test_ayristirma_gecersiz_degerler_atlanir():
    soon = NOW // 1000 + H
    ok = quota.parse_rate_limits({"five_hour": {"used_percentage": 23.5, "resets_at": soon}}, NOW)
    assert ok == {"5h": (23.5, soon * 1000)}
    for bad in (None, [], "x", {"five_hour": None}, {"five_hour": {}},
                {"five_hour": {"used_percentage": -1, "resets_at": soon}},
                {"five_hour": {"used_percentage": float("nan"), "resets_at": soon}},
                {"five_hour": {"used_percentage": float("inf")}},
                {"five_hour": {"used_percentage": True}},
                {"five_hour": {"used_percentage": "50", "resets_at": soon}},
                {"five_hour": {"used_percentage": 5000}}):
        assert quota.parse_rate_limits(bad, NOW) == {}, bad


def test_yuzde_100un_ustu_doyurulur_ve_sifirlanma_gecmisse_pencere_atlanir():
    soon = NOW // 1000 + H
    assert quota.parse_rate_limits({"seven_day": {"used_percentage": 137, "resets_at": soon}}, NOW)["7d"][0] == 100.0
    past = NOW // 1000 - 5
    assert quota.parse_rate_limits({"five_hour": {"used_percentage": 90, "resets_at": past}}, NOW) == {}
    # milisaniye karışmış sıfırlanma saniye olamaz: sıfırlanma yok sayılır, yüzde korunur
    assert quota.parse_rate_limits({"five_hour": {"used_percentage": 9, "resets_at": NOW}}, NOW) == {"5h": (9.0, None)}


def test_tek_pencere_gelirse_digeri_uydurulmaz(svc):
    assert svc.ingest_claude(payload(svc.home_ / ".claude", week=None)) == 1
    u = svc.official_usage("ana", NOW)
    assert u.five_hour_pct == 40.0 and u.weekly_pct is None and u.weekly_certainty is None
    assert u.five_hour_certainty == "official"


def test_rate_limits_yok_ya_da_null_hicbir_sey_yazmaz(svc):
    for pl in ({"config_dir": str(svc.home_ / ".claude")}, {"rate_limits": None, "config_dir": str(svc.home_ / ".claude")},
               {"rate_limits": {}, "config_dir": str(svc.home_ / ".claude")}, "bozuk", None, []):
        assert svc.ingest_claude(pl) == 0
    assert rows(svc) == [] and svc.official_usage("ana", NOW) is None


# --- hesap eşleme ---

def test_dogru_hesaba_yazilir(svc, tmp_path):
    svc.ingest_claude(payload(tmp_path / "h2", five=(77.0, None), week=None))
    svc.ingest_claude(payload(svc.home_ / ".claude", five=(11.0, None), week=None))
    assert svc.official_usage("h2", NOW).five_hour_pct == 77.0
    assert svc.official_usage("ana", NOW).five_hour_pct == 11.0
    assert [r[1] for r in rows(svc)] == ["h2", "ana"]


def test_eslesmeyen_dizin_ya_da_bos_yazilmaz_ipucu_dizini_ezemez(svc, tmp_path):
    assert svc.ingest_claude(payload(tmp_path / "baska")) == 0
    assert svc.ingest_claude({"rate_limits": payload("x")["rate_limits"]}) == 0  # dizin yok: tahmin edilmez
    # MASA_ACCOUNT_ID ipucu yanlışsa bile dizin yetkilidir
    svc.ingest_claude(payload(tmp_path / "h2", account_id="ana"))
    assert svc.official_usage("ana", NOW) is None and svc.official_usage("h2", NOW) is not None


def test_dizin_buyuk_kucuk_harf_ve_son_ayirac_farki_ayni_hesap(svc, tmp_path):
    d = str(tmp_path / "h2")
    svc.ingest_claude(payload(d.upper() + os.sep, week=None))
    if os.name == "nt":
        assert svc.official_usage("h2", NOW) is not None


def test_ayni_dizini_paylasan_iki_hesapta_yalniz_ipucu_secer(tmp_path):
    cfg = SimpleNamespace(accounts=(acc("a", str(tmp_path / "x")), acc("b", str(tmp_path / "x"))))
    assert quota.resolve_account(cfg.accounts, str(tmp_path / "x"), None) is None
    assert quota.resolve_account(cfg.accounts, str(tmp_path / "x"), "b") == "b"
    assert quota.resolve_account(cfg.accounts, str(tmp_path / "x"), "c") is None


def test_agy_ve_codex_hesaplari_claude_ornegine_aday_degil(tmp_path):
    accs = (acc("agy1", str(tmp_path / "x"), tool="agy"),)
    assert quota.resolve_account(accs, str(tmp_path / "x"), "agy1") is None


# --- seyreltme, eski oturum, saklama ---

def test_300ms_cagrisi_veritabanini_sisirmez(svc, tmp_path):
    d = tmp_path / "h2"
    for i in range(2000):  # 10 dk boyunca her 300 ms, değerler aynı
        svc.clock["now"] = NOW + i * 300
        svc.ingest_claude(payload(d, five=(40.0, NOW // 1000 + 3 * H), week=(10.0, NOW // 1000 + 80 * H)))
    n = len(rows(svc))
    assert n <= 2 * 12, n  # iki pencere × (ilk + dakikada bir ≈ 10)
    assert n >= 2


def test_deger_degisince_kaydedilir_ama_5sn_altinda_kucuk_degisim_atlanir(svc, tmp_path):
    d = tmp_path / "h2"
    rs = NOW // 1000 + 3 * H
    for t, pct in ((0, 40.0), (1000, 40.4), (2000, 40.8), (6000, 41.0), (6100, 55.0)):
        svc.clock["now"] = NOW + t
        svc.ingest_claude(payload(d, five=(pct, rs), week=None))
    assert [r[3] for r in rows(svc)] == [40.0, 41.0, 55.0]  # 40.4/40.8 atlandı; büyük sıçrama beklemeden
    assert svc.official_usage("h2", NOW + 6100).five_hour_pct == 55.0  # gösterge her zaman en yeni değer


def test_eski_oturum_daha_yeni_olcumu_ezemez(svc, tmp_path):
    d, rs = tmp_path / "h2", NOW // 1000 + 3 * H
    svc.ingest_claude(payload(d, five=(60.0, rs), week=None))
    svc.clock["now"] += 1000
    assert svc.ingest_claude(payload(d, five=(50.0, rs), week=None)) == 0  # boşta oturumun bayat görünümü
    assert svc.ingest_claude(payload(d, five=(60.0, rs - 5 * H), week=None)) == 0  # eski pencere
    assert svc.official_usage("h2", svc.clock["now"]).five_hour_pct == 60.0
    # yeni pencere (sıfırlanma ileri) düşük yüzdeyle kabul edilir
    assert svc.ingest_claude(payload(d, five=(3.0, rs + 5 * H), week=None)) == 1
    assert svc.official_usage("h2", svc.clock["now"]).five_hour_pct == 3.0


def test_otuz_gunden_eski_ornekler_silinir(svc):
    c = svc.db_._conn
    old = NOW - quota.RETENTION_MS - 1000
    c.execute("INSERT INTO quota_samples(ts, provider, window, pct, certainty) VALUES (?,?,?,?,?)",
              (old, "claude", "5h", 1, "official"))
    c.execute("INSERT INTO quota_samples(ts, provider, window, pct, certainty) VALUES (?,?,?,?,?)",
              (NOW - 1000, "claude", "5h", 2, "official"))
    assert svc.prune(NOW, force=True) == 1
    assert [r[3] for r in rows(svc)] == [2.0]


def test_yeniden_baslayinca_son_olcum_geri_gelir(tmp_path):
    db = Database(tmp_path / "m.db", mig_dir(tmp_path))
    cfg = SimpleNamespace(accounts=(acc("ana"),), quota_pool_file=None)
    home = tmp_path / "home"
    a = quota.QuotaService(db, Hub(), cfg, home, now_fn=lambda: NOW)
    a.ingest_claude(payload(home / ".claude", week=None))
    b = quota.QuotaService(db, Hub(), cfg, home, now_fn=lambda: NOW + 1000)
    assert b.official_usage("ana").five_hour_pct == 40.0
    db.close()


# --- kesinlik ve hesap kullanımı önceliği ---

def test_sifirlanma_gecmisse_sifir_ama_tahmini(svc, tmp_path):
    d = tmp_path / "h2"
    svc.ingest_claude(payload(d, five=(95.0, None), week=None))
    later = NOW + 4 * H * 1000  # 3 saatlik pencere bitti
    u = svc.official_usage("h2", later)
    assert u.five_hour_pct == 0.0 and u.five_hour_certainty == "estimated" and u.five_hour_resets_at is None
    assert u.stale is True


def test_resmi_veri_onbellege_tercih_edilir_bayatsa_onbellek(tmp_path):
    fresh = p.AccountUsage(five_hour_pct=10, five_hour_certainty="official", measured_at=NOW, stale=False)
    cache = p.AccountUsage(five_hour_pct=90, measured_at=NOW - 1, stale=False)
    assert merge_usage(fresh, cache).five_hour_pct == 10
    old = fresh.model_copy(update={"stale": True})
    m = merge_usage(old, cache)
    assert m.five_hour_pct == 90 and m.five_hour_certainty == "measured"
    assert merge_usage(old, None) is old and merge_usage(None, None) is None
    assert merge_usage(None, cache).weekly_certainty is None  # pencere verisi yoksa etiket de yok


def test_hesap_ozeti_resmi_kullanimi_gosterir_ve_otomatik_gecis_bunu_kullanir(tmp_path):
    home = tmp_path / "home"
    accs = (acc("ana"), acc("h2", str(tmp_path / "h2")))
    cached = {"cachedUsageUtilization": {"fetchedAtMs": NOW, "utilization": {"five_hour": {"utilization": 5}}}}
    (home).mkdir()
    (home / ".claude.json").write_text(json.dumps(cached), encoding="utf-8")
    official = lambda aid, now: (p.AccountUsage(five_hour_pct=97, five_hour_certainty="official",
                                               measured_at=NOW, stale=False) if aid == "ana" else None)
    out = account_summaries(accs, home, NOW, official)
    assert out[0].usage.five_hour_pct == 97 and out[0].usage.five_hour_certainty == "official"
    assert out[1].usage is None  # kaynak yok: uydurma yok
    sw = SimpleNamespace(limit_for=lambda _a: 95)
    pick = account_info.pick_account(accs, "claude", "ana", usage={s.id: s.usage for s in out},
                                     logged_in={}, switch=sw, skip_start=False)
    assert pick == "h2"  # önbellek %5 diyor ama resmi %97: ana dolu sayılır


# --- Antigravity ve havuz ---

def test_agy_son_kota_hatasi(svc):
    svc.record_error("antigravity", NOW - 5000)
    svc.record_error("antigravity", NOW - 9000)  # eski: yok sayılır
    svc.record_error("antigravity", NOW)
    assert svc.view().antigravity_last_error_at == NOW
    assert [r[2] for r in rows(svc)] == ["error", "error"]
    assert ("quota.updated", svc.view()) in svc.hub.events


def test_agy_hook_yukunde_kota_hatasi_algilanir():
    pl = {"conversationId": "c1", "_masa_event": "Stop", "terminationReason": "RESOURCE_EXHAUSTED"}
    ev = antigravity.to_event(pl, NOW)
    assert ev.kind == "turn.error" and ev.detail.get("quota_error") is True
    plain = antigravity.to_event({**pl, "terminationReason": "TERMINATION_REASON_ERROR"}, NOW)
    assert plain.kind == "turn.error" and "quota_error" not in plain.detail
    ok = antigravity.to_event({**pl, "terminationReason": "STOP"}, NOW)
    assert ok.kind == "turn.end"


def test_agy_db_hata_adimi_kota_izi(tmp_path):
    def mk(name, blob, status=7):
        f = tmp_path / name
        con = sqlite3.connect(f)
        con.execute("CREATE TABLE steps(idx INTEGER, step_type INTEGER, status INTEGER, error_details BLOB)")
        con.execute("INSERT INTO steps VALUES (1, 132, ?, ?)", (status, blob))
        con.commit()
        con.close()
        return f
    assert antigravity.db_quota_error(mk("a.db", b"\x08\x01code: RESOURCE_EXHAUSTED: quota"))
    assert not antigravity.db_quota_error(mk("b.db", b"\x08\x01permission denied"))
    assert not antigravity.db_quota_error(mk("c.db", b"RESOURCE_EXHAUSTED", status=3))  # hata adımı değil
    assert not antigravity.db_quota_error(tmp_path / "yok.db")


def test_havuz_yapilandirma_yoksa_bilinmiyor_varsa_tek_gosterge(svc, tmp_path):
    assert svc.view().pool is None
    f = tmp_path / "pool.json"
    svc.cfg.quota_pool_file = f
    assert svc.view().pool is None  # dosya yok
    f.write_text(json.dumps({"used_pct": 42, "updated": NOW // 1000, "label": "Havuz"}), encoding="utf-8")
    pool = svc.view().pool
    assert pool.pct == 42 and pool.certainty == "measured" and pool.label == "Havuz"
    f.write_text(json.dumps({"used_pct": -3}), encoding="utf-8")
    time.sleep(0.02)
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert svc.view().pool is None  # geçersiz değer uydurulmaz
    f.write_text("{bozuk", encoding="utf-8")
    os.utime(f, (time.time() + 9, time.time() + 9))
    assert svc.view().pool is None


# --- HTTP ucu ---

@pytest.fixture
def client(tmp_path):
    (tmp_path / "vault").mkdir()
    (tmp_path / "code").mkdir()
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
                                        '[profiles.pwsh]\ncommand = "pwsh"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text(
        f'[[accounts]]\nid = "h2"\nlabel = "H2"\ntool = "claude"\norder = 1\n[accounts.env]\n'
        f'CLAUDE_CONFIG_DIR = {json.dumps(str(tmp_path / "h2"))}\n', encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    shutil.copytree(MIGRATIONS_DIR, tmp_path / "mig")
    if not list((tmp_path / "mig").glob("0007_*.sql")):
        (tmp_path / "mig" / "0007_test.sql").write_text("SELECT 1;", encoding="utf-8")
    import masa_daemon.db.register as reg
    old = reg.MIGRATIONS_DIR
    reg.MIGRATIONS_DIR = tmp_path / "mig"
    try:
        app = create_app(cfg, "tok")
        with TestClient(app, base_url="http://127.0.0.1:8770") as c:
            c.tmp = tmp_path
            yield c
    finally:
        reg.MIGRATIONS_DIR = old


def _post(client, body, token="tok"):
    headers = {"X-Masa-Token": token} if token else {}
    data = body if isinstance(body, (bytes, str)) else json.dumps(body)
    return client.post("/hook/quota", content=data, headers=headers)


def test_http_token_bozuk_json_buyuk_govde_ve_basari(client):
    body = payload(client.tmp / "h2", week=None)
    assert _post(client, body, token=None).status_code == 401
    assert _post(client, body, token="yanlis").status_code == 401
    assert _post(client, b"{bozuk").status_code == 400
    assert _post(client, "[1,2]").status_code == 400
    assert _post(client, b"x" * (quota.MAX_BODY_BYTES + 1)).status_code == 413
    assert client.app.state.quota.official_usage("h2") is None
    assert _post(client, body).status_code == 200
    u = client.app.state.quota.official_usage("h2")
    assert u.five_hour_pct == 40.0
    snap_accounts = {a.id: a for a in __import__("masa_daemon.wiring", fromlist=["x"]).account_summaries(
        client.app.state.config.accounts, None, None, client.app.state.quota.official_usage)}
    assert snap_accounts["h2"].usage.five_hour_certainty == "official"


def test_http_token_gunluge_yazilmaz(client, caplog):
    _post(client, {"x": 1}, token="gizli-yanlis-token")
    assert "gizli-yanlis-token" not in caplog.text


# --- sarmalayıcı ---

STATUS_IN = json.dumps({"model": {"display_name": "M"}, "rate_limits": {
    "five_hour": {"used_percentage": 23.5, "resets_at": NOW // 1000 + 3 * H},
    "seven_day": {"used_percentage": 41.2, "resets_at": NOW // 1000 + 80 * H},
    "spend_limit": {"used_percentage": 99, "resets_at": 1, "used_usd": 12}}})


def test_payload_yalniz_rate_limits_ve_hesap_ipucu():
    body = json.loads(ms.build_payload(STATUS_IN.encode(), {"CLAUDE_CONFIG_DIR": "D:\\h", "MASA_ACCOUNT_ID": "h2"}))
    assert set(body) == {"rate_limits", "config_dir", "account_id"}
    assert set(body["rate_limits"]) == {"five_hour", "seven_day"}  # spend_limit ve model gitmez
    assert body["config_dir"] == "D:\\h" and "GİZLİ" not in json.dumps(body)
    assert ms.build_payload(b"{}", {}) is None and ms.build_payload(b"x", {}) is None
    assert ms.build_payload(json.dumps({"rate_limits": {"five_hour": {}}}).encode(), {}) is None
    assert ms.build_payload(json.dumps({"rate_limits": None}).encode(), {}) is None
    home = json.loads(ms.build_payload(STATUS_IN.encode(), {"USERPROFILE": "C:\\u"}))
    assert home["config_dir"].replace("/", "\\") == "C:\\u\\.claude"  # ortamsız: ev dizini


class _Collector(BaseHTTPRequestHandler):
    got: list = []

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("content-length", 0))
        _Collector.got.append((self.path, self.headers.get("x-masa-token"), self.rfile.read(n)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_daemon(tmp_path, daemon_lock):
    _Collector.got = []
    srv = HTTPServer(("127.0.0.1", 0), _Collector)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dj = tmp_path / "daemon.json"
    dj.write_text(json.dumps({"port": srv.server_address[1], "token": "T0K"}), encoding="utf-8")
    daemon_lock(dj)  # canlı daemon: kilit tutuluyor
    yield dj
    srv.shutdown()


def run_wrapper(inner, stdin, dj, extra_env=None, args=()):
    env = {**os.environ, "MASA_DAEMON_JSON": str(dj), **(extra_env or {})}
    argv = [sys.executable, str(ROOT / "tools" / "masa_statusline.py"), *args]
    if inner is not None:
        argv.append(f"{ms.INNER_ARG}={ms.encode_inner(inner)}")
    return subprocess.run(argv, input=stdin, capture_output=True, env=env, timeout=30)


def test_sarmalayici_cikti_ve_cikis_kodunu_aynen_gecirir_ve_post_eder(fake_daemon, tmp_path):
    script = tmp_path / "ic yol" / "hud.py"  # boşluklu yol: Windows tırnaklama
    script.parent.mkdir()
    script.write_text("import sys\nd=sys.stdin.buffer.read()\nsys.stdout.buffer.write(b'HUD:'+d[:12]+'ş'.encode())\n"
                      "sys.stderr.write('uyari')\nsys.exit(7)\n", encoding="utf-8")
    inner = f'"{sys.executable}" "{script}"'
    r = run_wrapper(inner, STATUS_IN.encode(), fake_daemon, {"CLAUDE_CONFIG_DIR": str(tmp_path / "h2")})
    assert r.returncode == 7
    assert r.stdout == b'HUD:' + STATUS_IN.encode()[:12] + "ş".encode()
    assert b"uyari" in r.stderr
    path, token, body = _Collector.got[0]
    assert path == "/hook/quota" and token == "T0K"
    assert json.loads(body)["config_dir"] == str(tmp_path / "h2")


def test_sarmalayici_daemon_yokken_sessiz_ve_rate_limits_yokken_post_yok(tmp_path, fake_daemon):
    inner = f'"{sys.executable}" -c "import sys; sys.stdout.write(\'tamam\')"'
    r = run_wrapper(inner, STATUS_IN.encode(), tmp_path / "yok.json")
    assert r.returncode == 0 and r.stdout == b"tamam" and r.stderr == b""
    run_wrapper(inner, b'{"model": {"display_name": "M"}}', fake_daemon)  # abone değil: alan yok
    assert _Collector.got == []
    # daemon.json var ama port kapalı: yine sessiz ve hızlı
    dj = tmp_path / "olu.json"
    dj.write_text(json.dumps({"port": 1, "token": "x"}), encoding="utf-8")
    t0 = time.monotonic()
    r = run_wrapper(inner, STATUS_IN.encode(), dj)
    assert r.returncode == 0 and r.stdout == b"tamam" and time.monotonic() - t0 < 5


def test_sarmalayici_bozuk_stdin_ve_ic_komut_yok(fake_daemon):
    r = run_wrapper(f'"{sys.executable}" -c "print(1)"', b"\xff\xfe bozuk", fake_daemon)
    assert r.returncode == 0 and r.stdout.strip() == b"1"
    r = run_wrapper(None, STATUS_IN.encode(), fake_daemon)  # özgün durum satırı yoktu: çıktı boş
    assert r.returncode == 0 and r.stdout == b""
    r = run_wrapper("bu-komut-yok-xyz", b"{}", fake_daemon)
    assert r.returncode != 0  # iç komutun hatası geçirilir


# --- kurulum ---

def settings_with(tmp_path, command, **extra):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"theme": "dark", "statusLine": {"type": "command", "command": command, **extra},
                             "hooks": {"Stop": []}}), encoding="utf-8")
    return f


HUD = '"C:\\Program Files\\FlyEnv-Data\\env\\node\\node.exe" "C:/Users/kullanici/.claude/hud/omc-hud.mjs"'


def test_kurulum_sarar_yedekler_diger_anahtarlara_dokunmaz_ve_geri_alir(tmp_path):
    f = settings_with(tmp_path, HUD, padding=2)
    orig = f.read_bytes()
    backup = ms.install(f)
    assert backup is not None and backup.read_bytes() == orig
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and data["hooks"] == {"Stop": []} and data["statusLine"]["padding"] == 2
    cmd = data["statusLine"]["command"]
    assert ms.MARKER in cmd and ms.inner_of(cmd) == HUD  # tırnaklı boşluklu yol aynen gömülü
    assert ms.install(f) is False  # ikinci kurulum yeni sarmaz
    assert ms.uninstall(f) is True
    assert json.loads(f.read_text(encoding="utf-8"))["statusLine"] == {"type": "command", "command": HUD, "padding": 2}
    assert ms.uninstall(f) is False


def test_kurulum_statusline_yoksa_ekler_kaldirinca_siler(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('{"a": 1}', encoding="utf-8")
    ms.install(f)
    assert ms.inner_of(json.loads(f.read_text())["statusLine"]["command"]) is None
    ms.uninstall(f)
    assert json.loads(f.read_text()) == {"a": 1}
    new = tmp_path / "yeni" / "settings.json"
    assert ms.install(new) is None and "statusLine" in json.loads(new.read_text())


def test_kurulum_bozuk_dosya_komut_olmayan_ve_bash_sozdizimi_reddedilir(tmp_path):
    bad = tmp_path / "b.json"
    bad.write_text("{bozuk", encoding="utf-8")
    with pytest.raises(ValueError):
        ms.install(bad)
    assert bad.read_text() == "{bozuk" and not list(tmp_path.glob("b.json.masa.*"))
    odd = tmp_path / "o.json"
    odd.write_text('{"statusLine": {"type": "text"}}', encoding="utf-8")
    with pytest.raises(ValueError):
        ms.install(odd)
    if os.name == "nt":
        sh = settings_with(tmp_path, "jq -r '.model.display_name'")
        with pytest.raises(ValueError):
            ms.install(sh)
        assert ms.install(sh, force=True)


def test_kurulum_symlink_baglantisini_bozmaz(tmp_path):
    real = settings_with(tmp_path, HUD)
    link = tmp_path / "hesap" / "settings.json"
    link.parent.mkdir()
    try:
        os.symlink(real, link)
    except OSError:
        pytest.skip("symlink izni yok")
    ms.install(link)
    assert link.is_symlink() and ms.MARKER in real.read_text(encoding="utf-8")


def test_gomulu_komut_base64_turkce_ve_tirnak():
    cmd = 'python "C:/a b/ş.py" --x "q\'t"'
    assert ms.decode_inner(ms.encode_inner(cmd)) == cmd
    assert ms.decode_inner("%%%") is None and ms.decode_inner("") is None
    base64.urlsafe_b64decode  # noqa: B018 - alfabe: komut satırında güvenli (+ / yok)
    assert not set(ms.encode_inner(cmd)) & set("+/ \"'")


def test_statusline_gercek_stdin_quota_samples_ve_snapshot_official(tmp_path, daemon_lock):
    """Önbellek doğrulaması: gerçek statusline betiği üretim biçiminde (`--daemon-json=` + `--inner-b64=`)
    stdin JSON'unu izole canlı daemon'a POST eder; quota_samples satırı düşer, snapshot'ta quota ve hesap kullanımı
    official + measured_at + sıfırlanma zamanlarını taşır."""
    from conftest import TERM_TOKEN, Live

    (tmp_path / "vault").mkdir()
    (tmp_path / "code").mkdir()
    (tmp_path / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n', encoding="utf-8")
    cfgdir = tmp_path / "h2"
    (tmp_path / "masa.local.toml").write_text(
        f'[[accounts]]\nid = "h2"\nlabel = "H2"\ntool = "claude"\norder = 1\n[accounts.env]\n'
        f'CLAUDE_CONFIG_DIR = {json.dumps(str(cfgdir))}\n', encoding="utf-8")
    srv = Live(tmp_path)
    try:
        dj = srv.cfg.runtime_dir / "daemon.json"
        dj.parent.mkdir(parents=True, exist_ok=True)
        dj.write_text(json.dumps({"port": srv.cfg.port, "token": TERM_TOKEN}), encoding="utf-8")
        daemon_lock(dj)  # canlı daemon kilidi: sarmalayıcı daemon.json'a güvenir
        now_s = int(time.time())
        five_reset, week_reset = now_s + 3 * H, now_s + 80 * H
        raw = json.dumps({"model": {"display_name": "M"}, "rate_limits": {
            "five_hour": {"used_percentage": 37.5, "resets_at": five_reset},
            "seven_day": {"used_percentage": 12.0, "resets_at": week_reset}}}).encode()
        ic = tmp_path / "ic_hud.py"
        ic.write_text("import sys\nsys.stdin.buffer.read()\nsys.stdout.write('HUD-TAMAM')\n", encoding="utf-8")
        inner = f'"{sys.executable}" "{ic}"'
        prod = ms.wrapped_command(inner, root=tmp_path, script=ROOT / "tools" / "masa_statusline.py",
                                  daemon_json=dj)  # üretim komut biçimi
        parts = [p_.strip('"') for p_ in shlex.split(prod, posix=False)]
        dj_arg = next(p_ for p_ in parts if p_.startswith(ms.DAEMON_ARG + "="))
        inner_arg = next(p_ for p_ in parts if p_.startswith(ms.INNER_ARG + "="))
        assert dj_arg == f"{ms.DAEMON_ARG}={dj.as_posix()}" and inner_arg == f"{ms.INNER_ARG}={ms.encode_inner(inner)}"
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(cfgdir)}
        env.pop("MASA_DAEMON_JSON", None)  # yalnız --daemon-json= bayrağıyla bağlanmalı
        env.pop("MASA_ACCOUNT_ID", None)
        start_ms = int(time.time() * 1000)
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "masa_statusline.py"), dj_arg, inner_arg],
                           input=raw, capture_output=True, env=env, timeout=30)
        assert r.returncode == 0 and r.stdout == b"HUD-TAMAM", r.stderr
        deadline = time.monotonic() + 5
        rows_ = []
        while time.monotonic() < deadline:
            rows_ = srv.app.state.db.with_conn(lambda c: c.execute(
                "SELECT provider, account, window, pct, certainty, ts FROM quota_samples ORDER BY id").fetchall())
            if len(rows_) >= 2:
                break
            time.sleep(0.05)
        assert [(x[0], x[1], x[2], x[3], x[4]) for x in rows_] == [
            ("claude", "h2", "5h", 37.5, "official"), ("claude", "h2", "7d", 12.0, "official")]
        assert all(start_ms - 1000 <= x[5] <= int(time.time() * 1000) for x in rows_)
        snap = srv.call("snapshot", {})["data"]
        acc = next(a for a in snap["accounts"] if a["id"] == "h2")
        usage = acc["usage"]
        assert usage["five_hour_pct"] == 37.5 and usage["weekly_pct"] == 12.0
        assert usage["five_hour_certainty"] == "official" and usage["weekly_certainty"] == "official"
        assert usage["five_hour_resets_at"] == five_reset * 1000 and usage["weekly_resets_at"] == week_reset * 1000
        assert usage["measured_at"] == max(x[5] for x in rows_) and usage["stale"] is False
        assert start_ms - 1000 <= usage["measured_at"] <= int(time.time() * 1000)
        quota_state = snap["quota"]
        assert quota_state is not None and quota_state["pool"] is None
        assert quota_state["pool_configured"] is False and quota_state["antigravity_last_error_at"] is None
    finally:
        srv.stop()


# --- otomatik hesap seçimi resmi yüzdeyi görür ---

def test_otomatik_hesap_secimi_resmi_kullanimi_gorur(tmp_path: Path, monkeypatch):
    """Önbellek (.claude.json) yokken resmi ölçümü dolu olan hesapta yeni terminal açılmaz, dolu hesap hedef seçilmez."""
    import asyncio
    import time

    from masa_daemon.app import create_app
    from masa_daemon.config import AccountSwitchConfig, load_config

    from conftest import write_term_toml

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    write_term_toml(tmp_path)
    cfg = load_config(tmp_path, 8770)
    dirs = {a: tmp_path / a for a in ("a", "b", "c")}
    object.__setattr__(cfg, "accounts", tuple(acc(k, str(d)) for k, d in dirs.items()))
    object.__setattr__(cfg, "account_switch", AccountSwitchConfig(auto=True, threshold_pct=95))
    app = create_app(cfg, "tok")
    soon = int(time.time()) + H
    for k, pct in (("a", 98.0), ("b", 99.0), ("c", 5.0)):
        assert app.state.quota._ingest(payload(dirs[k], five=(pct, soon), week=None)) == 1
    chosen = asyncio.run(app.state.terminals._auto_account(cfg.accounts[0]))
    app.state.db.close()
    assert chosen.id == "c"


def test_ayni_klasorde_baska_hesaba_giris_eski_yuzdeyi_birakir(svc, tmp_path):
    """/login ile hesap değişince eski hesabın %95'i haftalık sıfırlanmaya dek kalıyor, yeni hesabın yüzdesi reddediliyordu."""
    assert svc.note_logins({"h2": "bir@example.com", "ana": None}) is False  # ilk görülüş: değişim değil
    svc.ingest_claude(payload(tmp_path / "h2", five=(95.0, None), week=(80.0, None)))
    assert svc.note_logins({"h2": "BIR@example.com"}) is False
    svc.clock["now"] += 60_000
    assert svc.note_logins({"h2": None}) is False and svc.official_usage("h2").weekly_pct == 80.0
    assert svc.note_logins({"h2": "iki@example.com"}) is True
    assert svc.official_usage("h2") is None
    svc.clock["now"] += 1000
    erken = NOW // 1000 + 40 * H
    svc.ingest_claude(payload(tmp_path / "h2", five=None, week=(5.0, erken)))
    assert svc.official_usage("h2").weekly_pct == 5.0
    yeniden = quota.QuotaService(svc.db_, Hub(), svc.cfg, svc.home_, now_fn=lambda: svc.clock["now"])
    kullanim = yeniden.official_usage("h2")
    assert (kullanim.five_hour_pct, kullanim.weekly_pct) == (None, 5.0)  # yeniden başlayınca da eski hesap dönmez
    assert "example" not in str(svc.db_.settings())  # e-posta yazılmaz
