"""Windows CI konsolu (cp1252/cp1254) ve manifest uç durumları: Türkçe çıktı çökmemeli."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yayin_hazirla as yh  # noqa: E402

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent


def _calistir(betik: str, *args: str, kodlama: str) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": kodlama}
    return subprocess.run([sys.executable, str(TOOLS / betik), *args], capture_output=True, env=env, timeout=60, check=False)


@pytest.mark.parametrize("kodlama", ["cp1252", "cp1254", "ascii"])
def test_surum_check_dar_konsolda_cokmez(kodlama: str) -> None:
    r = _calistir("surum.py", "--check", kodlama=kodlama)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in r.stderr


@pytest.mark.parametrize("kodlama", ["cp1252", "cp1254"])
def test_yayin_hata_iletisi_turkce_cokmez(kodlama: str, tmp_path: Path) -> None:
    kotu = tmp_path / "yayin-manifest.json"
    kotu.write_text(json.dumps({"$schema": "yanlış-şema"}), encoding="utf-8")
    r = _calistir("yayin_hazirla.py", "--kontrol-manifest", "--manifest", str(kotu), kodlama=kodlama)
    assert r.returncode == 1
    assert b"UnicodeEncodeError" not in r.stderr
    assert "uyuşmuyor".encode("utf-8") not in r.stdout  # hata iletisi stderr'e gider


def _gecerli() -> dict:
    return {
        "$schema": yh.SCHEMA_ID,
        "version": "0.4.2",
        "tag": "v0.4.2",
        "channel": "preview",
        "denendi": True,
        "deneme_tarihi": "2026-12-10",
        "notlar": "Türkçe not: şğüöçı İ",
    }


def test_manifest_bom_ve_crlf_ve_turkce_yol(tmp_path: Path) -> None:
    klasor = tmp_path / "Çalışma Klasörü ığ"
    klasor.mkdir()
    yol = klasor / "yayin-manifest.json"
    metin = json.dumps(_gecerli(), ensure_ascii=False, indent=2).replace("\n", "\r\n")
    yol.write_bytes(b"\xef\xbb\xbf" + metin.encode("utf-8"))
    m = yh.manifest_oku(yol, beklenen_surum="0.4.2", beklenen_etiket="v0.4.2")
    assert m["notlar"] == "Türkçe not: şğüöçı İ"


@pytest.mark.parametrize("alan", ["version", "tag", "channel", "denendi", "deneme_tarihi"])
def test_manifest_eksik_alan_reddedilir(alan: str) -> None:
    veri = _gecerli()
    del veri[alan]
    with pytest.raises(yh.YayinHatasi):
        yh.manifest_dogrula(veri, beklenen_surum="0.4.2", denendi_zorunlu=True)


def test_depodaki_manifest_VERSION_ile_uyumlu() -> None:
    surum = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
    m = yh.manifest_oku(ROOT / "tools" / "yayin-manifest.json", beklenen_surum=surum, denendi_zorunlu=False)
    assert m["tag"] == f"v{surum}"
