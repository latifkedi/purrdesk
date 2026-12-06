"""Kurulum exe'sine gömülecek Python çalışma zamanı + wheel klasörünü hazırlar (K2).

1. python-build-standalone 3.14 `install_only_stripped` (Windows x64) indirilir, sha256 SABİT değere karşı
   doğrulanır, önbelleğe alınır (`data/kurulum-onbellek/`), `<cikti>/runtime/python/` altına açılır.
2. Daemon bağımlılıkları (daemon/pyproject.toml) cp314 win_amd64 wheel olarak `<cikti>/wheels/` altına iner.
   Sürümler bu betiği koşturan Python'un (geliştirici .venv'i, testli sürümler) `pip freeze` çıktısıyla kısıtlanır.
   `wheels/gereksinimler.txt` her wheel için `--hash=sha256:` taşır: kurulumda pip bozuk/yarım dosyayı reddeder.

  .venv\\Scripts\\python.exe tools\\runtime_hazirla.py [--cikti data\\kurulum-kaynak]
Çıkış: 0 hazır, 1 hata (indirme, sha256, eksik cp314 wheel...).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Sabit sürüm: değiştirirken üçünü birlikte güncelle (sha256 GitHub release "digest" alanından).
PBS_ETIKET = "20261110"
PY_SURUM = "3.14.10"
PBS_DOSYA = f"cpython-{PY_SURUM}+{PBS_ETIKET}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
PBS_SHA256 = "32b6cf90a03e2bc15fda8d2ab7ff78c4870f138887d612932650ce764efaab8f"
PBS_URL = f"https://github.com/astral-sh/python-build-standalone/releases/download/{PBS_ETIKET}/{PBS_DOSYA}"

# Gömülü çalışma zamanında gereksiz, boyutu büyük parçalar (Tk arayüzü, CPython test paketi).
ATILACAKLAR = (
    "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/turtle.py", "tcl",
    "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "include", "libs",
)
WHEEL_AD = re.compile(r"^(?P<ad>[^-]+)-(?P<surum>[^-]+)-")


class HazirlamaHatasi(RuntimeError):
    pass


def sha256_dosya(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for parca in iter(lambda: f.read(1 << 20), b""):
            h.update(parca)
    return h.hexdigest()


def indir(url: str, hedef: Path, sha256: str) -> Path:
    """Önbellekte doğru dosya varsa onu kullanır; yoksa `.part`a indirir, doğrular, yerine koyar."""
    if hedef.is_file() and sha256_dosya(hedef) == sha256:
        return hedef
    hedef.parent.mkdir(parents=True, exist_ok=True)
    gecici = hedef.with_name(hedef.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as yanit, open(gecici, "wb") as f:
            shutil.copyfileobj(yanit, f, 1 << 20)
    except OSError as exc:  # ağ yok, disk dolu, zaman aşımı
        gecici.unlink(missing_ok=True)
        raise HazirlamaHatasi(f"indirilemedi: {url}\n  {exc}") from exc
    gercek = sha256_dosya(gecici)
    if gercek != sha256:
        gecici.unlink(missing_ok=True)
        raise HazirlamaHatasi(f"sha256 uyuşmadı ({hedef.name}): beklenen {sha256}, gelen {gercek}")
    os.replace(gecici, hedef)
    return hedef


def runtime_hazirla(cikti: Path, onbellek: Path) -> Path:
    """`<cikti>/runtime/python` (python.exe + pythonw.exe). Damga aynıysa dokunmaz."""
    hedef = cikti / "runtime" / "python"
    damga = cikti / "runtime" / ".pbs-sha256"
    if (hedef / "python.exe").is_file() and damga.is_file() and damga.read_text().strip() == PBS_SHA256:
        return hedef
    arsiv = indir(PBS_URL, onbellek / PBS_DOSYA, PBS_SHA256)
    (cikti / "runtime").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cikti / "runtime") as gecici:
        with tarfile.open(arsiv, "r:gz") as tar:
            tar.extractall(gecici, filter="data")  # yol kaçışı/bağlantı saldırılarını reddeder
        acilan = Path(gecici) / "python"
        if not (acilan / "python.exe").is_file() or not (acilan / "pythonw.exe").is_file():
            raise HazirlamaHatasi("arşivde python/python.exe ya da pythonw.exe yok (yapı değişmiş)")
        for rel in ATILACAKLAR:
            p = acilan / rel
            if p.is_dir():
                shutil.rmtree(p)
            elif p.is_file():
                p.unlink()
        if hedef.exists():
            shutil.rmtree(hedef)
        damga.unlink(missing_ok=True)
        os.replace(acilan, hedef)
    surum = subprocess.run([str(hedef / "python.exe"), "-I", "-B", "-c", "import sys, venv, ensurepip; print(sys.version)"],
                           capture_output=True, text=True, timeout=60)
    if surum.returncode != 0 or not surum.stdout.startswith(PY_SURUM):
        raise HazirlamaHatasi(f"gömülü Python çalışmadı: {surum.stdout}{surum.stderr}")
    damga.write_text(PBS_SHA256 + "\n", encoding="ascii")
    return hedef


def daemon_bagimliliklari(root: Path) -> list[str]:
    with open(root / "daemon" / "pyproject.toml", "rb") as f:
        return list(tomllib.load(f)["project"]["dependencies"])


def kisitlar(python: str) -> str:
    """Testli sürümler: geliştirici ortamının pip freeze çıktısı (yerel/düzenlenebilir paketler hariç)."""
    cikti = subprocess.run([python, "-m", "pip", "freeze", "--exclude-editable"], capture_output=True,
                           text=True, check=True, timeout=120).stdout
    return "\n".join(s for s in cikti.splitlines() if "==" in s and " @ " not in s) + "\n"


def gereksinim_yaz(wheels: Path) -> str:
    """Klasördeki her wheel için `ad==sürüm --hash=sha256:...` satırı; aynı ad iki kez varsa hata."""
    satirlar: dict[str, str] = {}
    for whl in sorted(wheels.glob("*.whl")):
        m = WHEEL_AD.match(whl.name)
        if not m:
            raise HazirlamaHatasi(f"tanınmayan wheel adı: {whl.name}")
        ad = m["ad"].lower().replace("_", "-")
        if ad in satirlar:
            raise HazirlamaHatasi(f"aynı paketin iki wheel'i: {ad}")
        satirlar[ad] = f"{ad}=={m['surum']} --hash=sha256:{sha256_dosya(whl)}"
    metin = "\n".join(satirlar[a] for a in sorted(satirlar)) + "\n"
    (wheels / "gereksinimler.txt").write_text(metin, encoding="utf-8")
    return metin


def wheels_hazirla(cikti: Path, root: Path, python: str = sys.executable) -> Path:
    hedef = cikti / "wheels"
    bagimliliklar = daemon_bagimliliklari(root)
    kisit = kisitlar(python)
    damga_icerik = json.dumps({"bag": bagimliliklar, "kisit": kisit, "py": PY_SURUM}, sort_keys=True)
    damga = hedef / ".damga"
    if damga.is_file() and damga.read_text(encoding="utf-8") == damga_icerik and (hedef / "gereksinimler.txt").is_file():
        return hedef
    cikti.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cikti) as gecici:
        g = Path(gecici)
        (g / "kisit.txt").write_text(kisit, encoding="utf-8")
        komut = [python, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary=:all:",
                 "--platform", "win_amd64", "--python-version", PY_SURUM.rsplit(".", 1)[0],
                 "--implementation", "cp", "-c", str(g / "kisit.txt"), "-d", str(g / "wheels"), *bagimliliklar]
        sonuc = subprocess.run(komut, capture_output=True, text=True, timeout=900)
        if sonuc.returncode != 0:
            kuyruk = "\n  ".join((sonuc.stdout + sonuc.stderr).strip().splitlines()[-10:])
            raise HazirlamaHatasi(
                "wheel indirilemedi (cp314 win_amd64 wheel'i olmayan paket ya da ağ yok):\n  " + kuyruk)
        gereksinim_yaz(g / "wheels")
        if hedef.exists():
            shutil.rmtree(hedef)
        os.replace(g / "wheels", hedef)
    damga.write_text(damga_icerik, encoding="utf-8")
    return hedef


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gömülü Python + wheel hazırlığı")
    ap.add_argument("--cikti", type=Path, default=ROOT / "data" / "kurulum-kaynak")
    ap.add_argument("--onbellek", type=Path, default=ROOT / "data" / "kurulum-onbellek")
    args = ap.parse_args(argv)
    try:
        py = runtime_hazirla(args.cikti.resolve(), args.onbellek.resolve())
        wh = wheels_hazirla(args.cikti.resolve(), ROOT)
    except (HazirlamaHatasi, OSError, subprocess.SubprocessError) as exc:
        print(f"[runtime] HATA: {exc}", file=sys.stderr)
        return 1
    print(f"[runtime] Python {PY_SURUM}: {py}")
    print(f"[runtime] wheels: {wh} ({len(list(wh.glob('*.whl')))} adet)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
