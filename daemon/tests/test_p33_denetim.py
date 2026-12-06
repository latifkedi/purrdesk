"""P33 bağımsız denetim: saldırgan uç-nokta testleri (zehirli gelecek sıfırlanma, kilitli havuz dosyası, kaba yükler)."""

import json
import os
import threading
from pathlib import Path

import pytest

from masa_daemon import quota
from test_p33 import H, NOW, _post, client, payload, rows, svc  # noqa: F401


def test_gelecekte_absurt_sifirlanma_kabul_edilmez_ve_sonraki_olcumleri_kilitlemez(svc, tmp_path):
    d = tmp_path / "h2"
    zehir = NOW // 1000 + 50 * 365 * 24 * H  # 50 yıl sonra: 5 saatlik pencere için imkânsız
    assert svc.ingest_claude(payload(d, five=(5.0, zehir), week=None)) == 1
    svc.clock["now"] += 1000
    assert svc.ingest_claude(payload(d, five=(30.0, NOW // 1000 + 3 * H), week=None)) == 1
    assert svc.official_usage("h2", svc.clock["now"]).five_hour_pct == 30.0


def test_yedi_gunluk_pencere_icin_dokuz_gunden_ileri_sifirlanma_reddedilir():
    out = quota.parse_rate_limits({"seven_day": {"used_percentage": 5, "resets_at": NOW // 1000 + 9 * 24 * H}}, NOW)
    assert out == {"7d": (5.0, None)}


def test_havuz_dosyasi_kilitliyken_son_gecerli_deger_korunur(svc, tmp_path, monkeypatch):
    f = tmp_path / "pool.json"
    f.write_text(json.dumps({"used_pct": 42, "updated": NOW // 1000}), encoding="utf-8")
    svc.cfg.quota_pool_file = f
    assert svc.view().pool.pct == 42
    real_open = open

    def kilitli(path, *a, **k):
        if Path(path) == f:
            raise PermissionError(13, "kilitli")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", kilitli)
    os.utime(f, (os.path.getmtime(f) + 5, os.path.getmtime(f) + 5))
    pool = svc.view().pool
    assert pool is not None and pool.pct == 42  # kilit anlık: gösterge "bilinmiyor"a düşmez


def test_havuz_dev_ic_ice_ve_nan_yukleri_none(svc, tmp_path):
    f = tmp_path / "pool.json"
    svc.cfg.quota_pool_file = f
    for i, text in enumerate(("[" * 50000, '{"used_pct": NaN}', '{"used_pct": true}', '{"used_pct": "50"}',
                              '[1,2]', '{"used_pct": 50, "label": 7}')):
        f.write_text(text, encoding="utf-8")
        os.utime(f, (NOW // 1000 + i, NOW // 1000 + i))
        pool = svc.view().pool
        if text.endswith('"label": 7}'):
            assert pool is not None and pool.label is None
        else:
            assert pool is None


@pytest.mark.parametrize("pct", [float("nan"), float("inf"), -0.1, 1000.1, "50", True, None, [], {}])
def test_kaba_yuzdeler_hicbir_satir_yazmaz(svc, tmp_path, pct):
    assert svc.ingest_claude(payload(tmp_path / "h2", five=(pct, None), week=None)) == 0
    assert rows(svc) == []


def test_ayni_anda_cok_kosutlu_yazma_veritabanini_bozmaz(svc, tmp_path):
    d = tmp_path / "h2"
    errs = []

    def isci(k):
        try:
            for i in range(200):
                svc.ingest_claude(payload(d, five=(float((i + k) % 90), NOW // 1000 + 3 * H), week=None))
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=isci, args=(k,)) for k in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert svc.official_usage("h2", svc.clock["now"]) is not None


def test_http_kaba_govdeler(client):
    assert _post(client, b"\xff\xfe\x00bozuk").status_code == 400
    assert _post(client, "[" * 100000).status_code in (400, 413)
    assert _post(client, "null").status_code == 400
    assert _post(client, '{"rate_limits": {"five_hour": {"used_percentage": NaN}}, "config_dir": 5}').status_code == 200
    assert _post(client, {"rate_limits": {}}, token="yanlis").status_code == 401
    assert _post(client, {"rate_limits": {}}, token=None).status_code == 401


# --- durum satırı sarmalayıcısı ---

def _ms():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import masa_statusline
    return masa_statusline


def test_kurulum_geri_alma_ek_anahtarlar_ve_zor_komutla_birebir(tmp_path):
    ms = _ms()
    s = tmp_path / "settings.json"
    orig = {"theme": "dark", "statusLine": {"type": "command", "command":
            'python "C:/Program Files/x y/hud.py" --a "b c" & echo %PATH%', "padding": 2, "refreshInterval": 5},
            "hooks": {"Stop": []}}
    s.write_text(json.dumps(orig, ensure_ascii=False, indent=2), encoding="utf-8")
    assert ms.install(s, root=tmp_path, script=tmp_path / "masa_statusline.py", force=True) not in (False,)
    mid = json.loads(s.read_text(encoding="utf-8"))
    assert mid["statusLine"]["padding"] == 2 and mid["hooks"] == {"Stop": []}
    assert ms.install(s, root=tmp_path, script=tmp_path / "masa_statusline.py") is False
    assert ms.uninstall(s) is True
    assert json.loads(s.read_text(encoding="utf-8")) == orig


def test_uninstall_bozuk_gomulu_komutta_ozgun_kayboldu_diye_anahtari_silmez(tmp_path):
    ms = _ms()
    s = tmp_path / "settings.json"
    s.write_text(json.dumps({"statusLine": {"type": "command",
                 "command": f'python "{ms.MARKER}" "--daemon-json=x" --inner-b64=!!!!'}}), encoding="utf-8")
    with pytest.raises(ValueError):
        ms.uninstall(s)
    # bozuk gömülü komut çözülemiyorsa dosya elle bakılsın diye değiştirilmemeli (sessiz veri kaybı yok)
    assert "statusLine" in json.loads(s.read_text(encoding="utf-8"))
