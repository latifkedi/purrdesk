"""U2 denetim 1 / tur 1: manifest yol doğrulama (KRİTİK-1). Windows'ta sondaki nokta/boşluk, 8.3 ve ayrılmış adlar."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import manifest as mf  # noqa: E402

SHA = "a" * 64


def _m(**ek) -> dict:
    m = {
        "$schema": mf.SCHEMA_ID,
        "version": "1.0.0",
        "files": {"tools/a.py": {"sha256": SHA, "size": 1}},
    }
    m.update(ek)
    return m


KOTU_YOLLAR = [
    "data./notlar.txt",
    "masa.local.toml.",
    "masa.local.toml ",
    "tools/a.py.",
    "tools/a ",
    "tools./a.py",
    "tools/PROGRA~1/x.py",
    "tools/abcdef~2.txt",
    "tools/CON",
    "tools/con.txt",
    "tools/NUL",
    "tools/aux.tar.gz",
    "tools/PRN.py",
    "tools/COM1",
    "tools/com9.log",
    "tools/LPT1.txt",
    "tools/lpt9",
    "CON/x.py",
    "tools/a:b",
    "tools/a.py:ads",
    "tools/a\x01b",
    "tools/a\x7fb",
    "tools/a*b",
    "tools/a?b",
    'tools/a"b',
    "tools/a<b",
]


@pytest.mark.parametrize("yol", KOTU_YOLLAR)
def test_yol_dogrula_reddeder(yol: str):
    with pytest.raises(mf.ManifestHatasi):
        mf.yol_dogrula(yol)


@pytest.mark.parametrize("yol", KOTU_YOLLAR)
def test_manifest_dogrula_files_reddeder(yol: str):
    m = _m(files={yol: {"sha256": SHA, "size": 1}})
    with pytest.raises(mf.ManifestHatasi):
        mf.manifest_dogrula(m)


@pytest.mark.parametrize("yol", ["data./notlar.txt", "masa.local.toml.", ".masa-kurulum ", "manifest.json.", "DATA /x"])
def test_korunan_yol_sonda_nokta_bosluk_atlatamaz(yol: str):
    assert mf.korunan_yol_mu(yol) is True


@pytest.mark.parametrize("ad", ["data.", "tools.", "tools ", "CON", "nul", "PROGRA~1", "a:b", "data ", "x/y"])
def test_managed_directories_ayni_dogrulama(ad: str):
    with pytest.raises(mf.ManifestHatasi):
        mf.manifest_dogrula(_m(managed_directories=[ad]))


@pytest.mark.parametrize("desen", ["data./**", "masa.local.toml.", "CON/**", "tools/PROGRA~1", "../x", "/x/**", "a\x00b"])
def test_protected_paths_ayni_dogrulama(desen: str):
    with pytest.raises(mf.ManifestHatasi):
        mf.manifest_dogrula(_m(protected_paths=[desen]))


def test_protected_paths_joker_ve_varsayilan_gecerli():
    m = mf.manifest_dogrula(_m(protected_paths=list(mf.VARSAYILAN_KORUNAN) + ["tools/benim_*.py"]))
    assert "tools/benim_*.py" in m["protected_paths"]


def test_meşru_adlar_kabul_edilir():
    for ok in ["tools/console.py", "tools/a.b.c", "tools/connect.exe", "tools/Çağrı Öz/x.txt", "tools/com10.txt", "tools/a~b.txt"]:
        assert mf.yol_dogrula(ok) == ok


def test_hedef_yol_coz_sonda_nokta_reddeder(tmp_path: Path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "notlar.txt").write_text("kullanici", encoding="utf-8")
    with pytest.raises(mf.ManifestHatasi):
        mf.hedef_yol_coz(tmp_path, "data./notlar.txt")
    with pytest.raises(mf.ManifestHatasi):
        mf.hedef_yol_coz(tmp_path, "masa.local.toml.")


def test_config_template_alani_uretilmez(tmp_path: Path):
    (tmp_path / "masa.toml").write_text("a=1\n", encoding="utf-8")
    m = mf.manifest_uret(tmp_path, surum="1.0.0")
    assert "config_template" not in m["files"]["masa.toml"]
