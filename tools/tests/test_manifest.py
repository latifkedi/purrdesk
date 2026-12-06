"""U2 Dilim 1 testleri: tools/manifest.py, derle.py manifest üretimi ve iz_kapisi manifest kuralı."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import derle  # noqa: E402
import iz_kapisi  # noqa: E402
import manifest as mf  # noqa: E402

SAHTE_KIMLIK = iz_kapisi.Kimlik(kullanicilar=("sahtekisi42",), vault_adlari=("sahte-kasa",), kaynak="test")


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def test_manifest_uret_ozgun_yazim_korunur_ve_sha_dogru(tmp_path: Path):
    uyg = tmp_path / "uygulama"
    _yaz(uyg, "BENIOKU.txt", "Merhaba Masa\n")
    _yaz(uyg, "masa.toml", "[paths]\n")
    _yaz(uyg, "daemon/src/MasaDaemon.py", "print('ok')\n")
    _yaz(uyg, "masa.exe", b"MZ\x00\x01")
    rt = tmp_path / "runtime" / "python"
    _yaz(rt, "python.exe", b"PY\x00")
    wh = tmp_path / "wheels"
    _yaz(wh, "pkg-1.0.whl", b"PK")

    m = mf.manifest_uret(
        uyg,
        surum="0.2.0",
        ek_dizinler={"runtime/python": rt, "wheels": wh},
    )
    assert m["$schema"] == "masa-manifest-v1"
    assert m["version"] == "0.2.0"
    assert m["generator"] == "tools/derle.py"
    # Şef notu: yollar küçük harfe çevrilip saklanmaz, özgün yazım korunur.
    assert "BENIOKU.txt" in m["files"]
    assert "daemon/src/MasaDaemon.py" in m["files"]
    assert "runtime/python/python.exe" in m["files"]
    assert "wheels/pkg-1.0.whl" in m["files"]
    assert m["files"]["BENIOKU.txt"]["sha256"] == hashlib.sha256(b"Merhaba Masa\n").hexdigest()
    assert m["files"]["BENIOKU.txt"]["size"] == len(b"Merhaba Masa\n")
    assert m["files"]["masa.exe"]["executable"] is True
    assert "config_template" not in m["files"]["masa.toml"]

    # Diskten yaz/oku yuvarlak tur
    yol = mf.manifest_yaz(uyg / "manifest.json", m)
    okunan = mf.manifest_oku(yol)
    assert okunan == m
    assert "manifest.json" not in okunan["files"]


@pytest.mark.parametrize(
    "yasak",
    [
        "data/masa.db",
        "Data/Kurulum/durum.json",
        "DATA/not.txt",
        "masa.local.toml",
        "MASA.LOCAL.TOML",
        ".masa-kurulum",
        ".env",
        "tools/.env.local",
        ".git/config",
        ".venv/Scripts/python.exe",
    ],
)
def test_korunan_ve_yasakli_dosyalar_manifest_uretiminde_reddedilir(tmp_path: Path, yasak: str):
    uyg = tmp_path / "uyg"
    _yaz(uyg, "masa.toml", "x = 1\n")
    _yaz(uyg, yasak, "gizli\n")
    with pytest.raises(mf.ManifestHatasi):
        mf.manifest_uret(uyg, surum="0.1.0")


@pytest.mark.parametrize(
    "kotu_yol",
    [
        "../disari.txt",
        "tools/../../disari.txt",
        "..\\disari.txt",
        "/etc/passwd",
        "\\Windows\\System32\\x.dll",
        "C:/Windows/win.ini",
        "C:\\Windows\\win.ini",
        "\\\\sunucu\\paylasim\\a.txt",
        "//sunucu/paylasim/a.txt",
        "tools/./a.py",
        "tools//a.py",
        "tools/a.py\x00.txt",
        "tools\\a.py",
        "data/masa.db",
        "Data/Sub/x.db",
        "masa.local.toml",
        "MASA.LOCAL.TOML",
        ".env",
    ],
)
def test_manifest_dogrula_enjeksiyon_ve_yasakli_yollari_reddeder(kotu_yol: str):
    veri = {
        "$schema": "masa-manifest-v1",
        "version": "0.1.0",
        "files": {kotu_yol: {"sha256": "a" * 64, "size": 1}},
    }
    with pytest.raises(mf.ManifestHatasi):
        mf.manifest_dogrula(veri)


def test_manifest_casefold_cakismasi_reddedilir():
    veri = {
        "$schema": "masa-manifest-v1",
        "version": "0.1.0",
        "files": {
            "Tools/A.py": {"sha256": "a" * 64, "size": 1},
            "tools/a.py": {"sha256": "b" * 64, "size": 1},
        },
    }
    with pytest.raises(mf.ManifestHatasi, match="çakışma"):
        mf.manifest_dogrula(veri)


def test_manifest_farki_casefold_ve_sha_esasli():
    eski = {
        "$schema": "masa-manifest-v1",
        "version": "0.1.0",
        "files": {
            "Tools/Ortak.py": {"sha256": "1" * 64, "size": 10},
            "daemon/Degisen.py": {"sha256": "2" * 64, "size": 20},
            "daemon/EskiArtik.py": {"sha256": "3" * 64, "size": 5},
        },
    }
    yeni = {
        "$schema": "masa-manifest-v1",
        "version": "0.2.0",
        "files": {
            "tools/ortak.py": {"sha256": "1" * 64, "size": 10},
            "daemon/Degisen.py": {"sha256": "4" * 64, "size": 22},
            "daemon/Yeni.py": {"sha256": "5" * 64, "size": 8},
        },
    }
    fark = mf.manifest_farki(eski, yeni)
    assert fark.eklenecek == ("daemon/Yeni.py",)
    assert fark.guncellenecek == ("daemon/Degisen.py",)
    assert fark.silinecek == ("daemon/EskiArtik.py",)
    assert fark.degismeyen == ("tools/ortak.py",)
    assert fark.ad_degisen == {"Tools/Ortak.py": "tools/ortak.py"}


def test_derle_kurulum_kaynagi_manifest_uretir(tmp_path: Path):
    kok = tmp_path / "depo"
    for rel in derle.KURULUM_KLASORLERI:
        (kok / rel).mkdir(parents=True)
    _yaz(kok, "daemon/pyproject.toml", "[project]\n")
    _yaz(kok, "daemon/src/Uygulama.py", "X = 1\n")
    for ad in ("kurulum_adim.py", "masa_hook.py", "manifest.py"):
        _yaz(kok, f"tools/{ad}", "x = 1\n")
    _yaz(kok, "kurulum/BENIOKU.txt", "Bilgi\n")
    _yaz(kok, "shell/src-tauri/tauri.conf.json", json.dumps({"version": "0.9.1"}))
    kaynak = tmp_path / "kaynak"
    _yaz(kaynak, "runtime/python/python.exe", b"PY")
    _yaz(kaynak, "wheels/ornek-1.0.whl", b"WHL")

    uyg = derle.kurulum_kaynagi_hazirla(kok, kaynak, kimlik=SAHTE_KIMLIK)
    m_yol = uyg / "manifest.json"
    assert m_yol.is_file()
    m = mf.manifest_oku(m_yol)
    assert m["version"] == "0.9.1"
    assert "daemon/src/Uygulama.py" in m["files"]
    assert "BENIOKU.txt" in m["files"]
    assert "runtime/python/python.exe" in m["files"]
    assert "wheels/ornek-1.0.whl" in m["files"]
    assert not any(mf.korunan_yol_mu(k) for k in m["files"])


def test_iz_kapisi_manifest_yasak_yollari_yakalar(tmp_path: Path):
    paket = tmp_path / "paket"
    _yaz(paket, "masa.toml", "[paths]\n")
    kotu = {
        "$schema": "masa-manifest-v1",
        "version": "0.1.0",
        "files": {
            "masa.toml": {"sha256": "a" * 64, "size": 8},
            "data/masa.db": {"sha256": "b" * 64, "size": 100},
            "MASA.LOCAL.TOML": {"sha256": "c" * 64, "size": 12},
            "../kacis.txt": {"sha256": "d" * 64, "size": 4},
        },
    }
    _yaz(paket, "manifest.json", json.dumps(kotu))
    rapor = iz_kapisi.tara([paket], kimlik=SAHTE_KIMLIK, izin=iz_kapisi.izin_yukle())
    assert not rapor.temiz
    yasaklar = {b.konum for b in rapor.engelleyici if b.desen == "manifest-yasak-yol"}
    assert {"data/masa.db", "MASA.LOCAL.TOML", "../kacis.txt"} <= yasaklar


def test_iz_kapisi_temiz_manifest_gecer(tmp_path: Path):
    paket = tmp_path / "paket"
    _yaz(paket, "masa.toml", "[paths]\n")
    _yaz(paket, "BENIOKU.txt", "Temiz metin\n")
    m = mf.manifest_uret(paket, surum="0.1.0")
    mf.manifest_yaz(paket / "manifest.json", m)
    rapor = iz_kapisi.tara([paket], kimlik=SAHTE_KIMLIK, izin=iz_kapisi.izin_yukle())
    assert rapor.temiz, rapor.metin()
