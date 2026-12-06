"""v04 sertleştirme Y1: daemon'un kendi Python ayarları kullanıcı terminallerine / bileşenlere sızmaz."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from masa_daemon.terminal import profiles, yalitim

KENDI_SRC = str(Path(yalitim.__file__).resolve().parents[2])


def test_terminal_ortaminda_yan_modul_import_eden_betik_calisir(tmp_path: Path, monkeypatch):
    proje = tmp_path / "Kullanıcı Projesi"
    proje.mkdir()
    (proje / "yardimci.py").write_text("DEGER = 123\n", encoding="utf-8")
    (proje / "app.py").write_text("import yardimci, os; print('OK', yardimci.DEGER, os.environ.get('PYTHONFOO'))\n", encoding="utf-8")
    kullanici_yolu = str(tmp_path / "kullanici-lib")
    for ad in ("PYTHONSAFEPATH", "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(ad, raising=False)
    monkeypatch.setenv("PYTHONPATH", KENDI_SRC + os.pathsep + kullanici_yolu)  # eski kabuk/elle başlatma sızıntısı
    monkeypatch.setenv("PYTHONFOO", "kullanicinin")  # kullanıcının kendi PYTHON* değeri korunur
    env = profiles.build_env("t", "l", None, "http://127.0.0.1:1/h")
    assert env["PYTHONPATH"] == kullanici_yolu
    assert env["PYTHONFOO"] == "kullanicinin"
    assert "PYTHONSAFEPATH" not in env
    r = subprocess.run([sys.executable, "app.py"], cwd=proje, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["OK", "123", "kullanicinin"]


def test_yalniz_kendi_src_varsa_pythonpath_silinir():
    env = {"PYTHONPATH": KENDI_SRC, "PATH": "x"}
    yalitim.daemon_python_izini_ayikla(env)
    assert env == {"PATH": "x"}
    env = {"PATH": "x"}
    yalitim.daemon_python_izini_ayikla(env)
    assert env == {"PATH": "x"}


def test_daemon_rs_baslatma_kodu_gercek_python_ile_yalitilmis(tmp_path: Path):
    """daemon.rs DAEMON_BASLAT: -I altında daemon/src yalnız argümanla eklenir; cwd/PYTHONPATH gölgesi ve
    daemon/src'deki sitecustomize yürümez; argv masa_daemon'a doğru geçer."""
    import json
    import re

    rs = (Path(__file__).resolve().parents[2] / "shell" / "src-tauri" / "src" / "daemon.rs").read_text(encoding="utf-8")
    kod = re.search(r'DAEMON_BASLAT: &str =\s*"([^"]+)"', rs).group(1)
    assert re.search(r'"-I", "-B", "-X", "utf8", "-c", DAEMON_BASLAT', rs)
    cikti = tmp_path / "sonuc.json"
    src, golge, dis = tmp_path / "src", tmp_path / "calisma", tmp_path / "dis"
    for d, kaynak in ((src, "src"), (golge, "cwd"), (dis, "pythonpath")):
        (d / "masa_daemon").mkdir(parents=True)
        (d / "masa_daemon" / "__init__.py").write_text(f"KAYNAK = {kaynak!r}\n", encoding="utf-8")
        (d / "masa_daemon" / "__main__.py").write_text(
            "import json, sys, masa_daemon\n"
            f"json.dump({{'argv': sys.argv[1:], 'kaynak': masa_daemon.KAYNAK, 'izole': sys.flags.isolated, 'utf8': sys.flags.utf8_mode,"
            f" 'sc': 'sitecustomize' in sys.modules and getattr(sys.modules['sitecustomize'], 'BIZIM', False)}}, open({str(cikti)!r}, 'w'))\n",
            encoding="utf-8")
    (src / "sitecustomize.py").write_text("BIZIM = True\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(dis), "PYTHONSAFEPATH": "", "PYTHONWARNINGS": "error", "PYTHONHASHSEED": "bozuk"}
    r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", kod, str(src), "--root", "C:/Masa Kök"],
                       cwd=golge, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    d = json.loads(cikti.read_text(encoding="utf-8"))
    assert d == {"argv": ["--root", "C:/Masa Kök"], "kaynak": "src", "izole": 1, "utf8": 1, "sc": False}
