"""kaldir.cmd ince sarmalayıcısı: yalnız ön koruma. Asıl mantık tools/tests/test_kaldir.py'de."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="kaldir.cmd yalnız Windows")


def _calistir(kok: Path) -> subprocess.CompletedProcess[str]:
    (kok / "kurulum").mkdir(parents=True, exist_ok=True)
    cmd = kok / "kurulum" / "kaldir.cmd"
    cmd.write_bytes((REPO_ROOT / "kurulum" / "kaldir.cmd").read_bytes())
    return subprocess.run(["cmd", "/c", str(cmd)], input="\n", capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


@pytest.mark.parametrize("bozma", ["masa.toml-yok", ".git-var", "venv-yok", "exe-yok"])
def test_sarmalayici_reddeder_ve_hicbir_sey_silmez(tmp_path: Path, bozma: str) -> None:
    kok = tmp_path / "Türkçe Klasör" / "Masa"
    kok.mkdir(parents=True)
    (kok / "data").mkdir()
    (kok / "masa.toml").write_text("x = 1\n", encoding="utf-8")
    if bozma == "masa.toml-yok":
        (kok / "masa.toml").unlink()
    elif bozma == ".git-var":
        (kok / ".git").mkdir()
    sonuc = _calistir(kok)
    assert sonuc.returncode != 0, sonuc.stdout
    assert (kok / "data").exists()
    assert not (kok / ".masa-kurulum").exists()


def test_sarmalayici_eksik_kurulumda_isaret_yazmaz(tmp_path: Path) -> None:
    kok = tmp_path / "Masa"
    (kok / ".venv" / "Scripts").mkdir(parents=True)
    (kok / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (kok / "masa.toml").write_text("x = 1\n", encoding="utf-8")  # masa.exe ve masa_hook.py yok
    sonuc = _calistir(kok)
    assert sonuc.returncode == 2, sonuc.stdout
    assert not (kok / ".masa-kurulum").exists()
