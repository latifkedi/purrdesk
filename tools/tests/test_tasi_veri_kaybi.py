"""tasi.py: paketlenip geri yüklenen kod deposu ve SQLite dosyaları eksiksiz ve tutarlı gelmeli."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "daemon" / "src"))
import tasi  # noqa: E402

PAROLA = "sahte-test-parolasi"


@pytest.fixture(autouse=True)
def _yalitim(monkeypatch):
    monkeypatch.setattr(tasi, "_ajan_yollari", lambda *a: [])


def _git(*args: str, cwd: Path) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                       capture_output=True, text=True)
    return r.stdout.strip()


def _depo(yol: Path, dosya: str = "a.txt") -> Path:
    yol.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=yol)
    (yol / dosya).write_text("içerik\n", encoding="utf-8")
    _git("add", ".", cwd=yol)
    _git("commit", "-q", "-m", "ilk", cwd=yol)
    return yol


def _tasi(tmp_path: Path, secim: dict, *, zorla: bool = False) -> Path:
    eski, yeni = tmp_path / "eski ev", tmp_path / "yeni ev"
    p = tasi.paketle({"ev": str(eski), **secim}, tmp_path / "usb", PAROLA, credential=[])
    tasi.geri_yukle(Path(p["paket"]), ev=yeni, parola=PAROLA, zorla=zorla)
    return yeni


def test_deponun_icindeki_izlenmeyen_depo_geri_yuklenir(tmp_path):
    """`git ls-files -o` iç içe depoyu `ic/depo/` diye sonda eğik çizgiyle verir."""
    kod = _depo(tmp_path / "eski ev" / "kod" / "uygulama")
    _depo(kod / "ic" / "çalışma", "b.txt")
    yeni = _tasi(tmp_path, {"kod": [str(kod)]}) / "kod" / "uygulama"
    assert (yeni / "a.txt").is_file()
    assert (yeni / "ic" / "çalışma" / "b.txt").read_text(encoding="utf-8") == "içerik\n"
    assert _git("log", "--format=%s", cwd=yeni / "ic" / "çalışma") == "ilk"


def test_build_onekli_dallar_kaybolmaz(tmp_path):
    """Kod kökü depo değilken içindeki depoların `.git/refs/heads/build/` klasörü derleme çıktısı sayılmamalı."""
    kok = tmp_path / "eski ev" / "kod"
    d = _depo(kok / "uygulama")
    _git("checkout", "-q", "-b", "build/ozellik", cwd=d)
    (d / "c.txt").write_text("dal\n", encoding="utf-8")
    _git("add", ".", cwd=d)
    _git("commit", "-q", "-m", "dal işi", cwd=d)
    (d / "build").mkdir()
    (d / "build" / "cikti.bin").write_bytes(b"x")
    yeni = _tasi(tmp_path, {"kod": [str(kok)]}) / "kod" / "uygulama"
    assert _git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=yeni).splitlines() == ["build/ozellik", "main"]
    assert _git("log", "-1", "--format=%s", cwd=yeni) == "dal işi"
    assert not (yeni / "build").exists()  # gerçek derleme çıktısı yine taşınmaz
