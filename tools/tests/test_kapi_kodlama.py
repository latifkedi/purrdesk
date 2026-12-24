"""Sır ve iz kapıları dosyanın kodlamasına ya da anahtarın yazımına göre sessizce geçmemeli."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import iz_kapisi as iz  # noqa: E402
import yayin_hazirla as yh  # noqa: E402

# Çalışma anında üretilir: depo taraması bu dosyada sır görmesin
TOKEN = "ghp_" + "aB3dE5" * 6
RASTGELE = "Zx9Qw7Lk" + "2Vb4Nm6T" + "y8Rp0Sd3"
KIMLIK = iz.Kimlik(adlar=("Ayşe Yılmaz",), kullanicilar=("aysey",))


def _kurallar(kok: Path) -> set[str]:
    return {b.kural for b in yh.sir_tara(kok)}


@pytest.mark.parametrize("kodlama", ["utf-16", "utf-16-le", "cp1254", "cp857"])
def test_sir_taramasi_utf8_olmayan_metni_de_okur(tmp_path, kodlama):
    """PowerShell 5 `>` UTF-16, `Set-Content` ANSI (cp1254) yazar."""
    (tmp_path / "çıktı.txt").write_bytes(f"açıklama\r\ntoken {TOKEN}\r\n".encode(kodlama))
    assert _kurallar(tmp_path) == {"github-token"}


def test_sir_taramasi_ikili_dosyadaki_anahtari_bulur(tmp_path):
    (tmp_path / "veri.bin").write_bytes(b"\x00\x01\x02" * 9000 + b"\xff\n" + TOKEN.encode() + b"\n\x00")
    assert _kurallar(tmp_path) == {"github-token"}


@pytest.mark.parametrize("satir", [
    '{"client_secret": "%s"}',
    "ayar = {'api_key': '%s'}",
    '{"access_token": "example-placeholder-value-1234", "client_secret": "%s"}',
])
def test_sir_taramasi_tirnakli_anahtar_ve_satirdaki_ikinci_deger(tmp_path, satir):
    (tmp_path / "ayar.json").write_text(satir % RASTGELE, encoding="utf-8")
    assert _kurallar(tmp_path) == {"yuksek-entropi-sir"}


def _iz(tmp_path: Path) -> set[str]:
    return {b.desen for b in iz.tara([tmp_path], kimlik=KIMLIK, bolgeler=[]).engelleyici}


@pytest.mark.parametrize("kodlama", ["cp1254", "cp857"])
def test_iz_kapisi_ansi_metindeki_turkce_adi_bulur(tmp_path, kodlama):
    (tmp_path / "not.txt").write_bytes("hazırlayan: Ayşe Yılmaz\r\n".encode(kodlama))
    assert "kimlik-ad" in _iz(tmp_path)


def test_iz_kapisi_ansi_metinde_eposta_ve_telefon(tmp_path):
    (tmp_path / "not.txt").write_bytes("iletişim: biri@ornek-sirket.com.tr 0532 111 22 33\r\n".encode("cp1254"))
    assert {"eposta", "telefon"} <= _iz(tmp_path)


@pytest.mark.parametrize("kodlama", ["cp1254", "utf-16"])
def test_iz_kapisi_utf8_olmayan_gizli_not_gecmez(tmp_path, kodlama):
    """UTF-8 olmayan notta hassasiyet bulgusu siliniyor, E4 not kapıdan geçiyordu."""
    (tmp_path / "not.md").write_bytes("---\nsensitivity: E4\n---\nkişisel günlük\n".encode(kodlama))
    assert "hassasiyet" in _iz(tmp_path)


def test_iz_kapisi_nulsuz_ikili_dosya_metin_sayilmaz(tmp_path):
    (tmp_path / "sikistirilmis.dat").write_bytes(b"\x01\x02\xff biri@ornek-sirket.com.tr \xfe\x03")
    assert _iz(tmp_path) == set()
