"""Denetim (04.12): yükseltmede masa.local.toml'daki eski varsayılan `[daemon] port = 8770` kullanıcı başına otomatik
porta taşınır; kullanıcının bilerek yazdığı başka port ve başka bölümler dokunulmaz."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import guncelle  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402

ESKI = (
    "# Masa yerel makine ayarları (kurulum sihirbazı tarafından üretildi).\r\n\r\n"
    "[paths]\r\nvault_root = \"D:/Vault Çağrı/notlar\"\r\nport = 8770\r\n\r\n"
    "[daemon]\r\nport = 8770\r\n\r\n[daily_brief]\r\nsaat = \"08:00\"\r\n"
)


@pytest.fixture(autouse=True)
def _sahte_surecler(monkeypatch):
    monkeypatch.setattr(gs, "surecleri_tara", lambda _h: ([], []))


def _port(yol: Path) -> int | None:
    return tomllib.loads(yol.read_text(encoding="utf-8-sig")).get("daemon", {}).get("port")


def test_eski_varsayilan_port_yorum_yapilir_ve_bir_kez(tmp_path: Path):
    yol = tmp_path / "masa.local.toml"
    yol.write_bytes(ESKI.encode("utf-8"))
    assert guncelle.eski_port_satirini_tasi(tmp_path) is True
    metin = yol.read_text(encoding="utf-8")
    assert _port(yol) is None, "daemon portu artık otomatik"
    assert tomllib.loads(metin)["paths"]["port"] == 8770, "başka bölümdeki aynı ad dokunulmaz"
    assert guncelle.PORT_TASINDI_ISARETI in metin and "# port = 8770" in metin
    ham = yol.read_bytes()
    assert b"\r\n" in ham and b"\n" not in ham.replace(b"\r\n", b""), "CRLF satır sonu korunur"
    assert guncelle.eski_port_satirini_tasi(tmp_path) is False
    # Kullanıcı sonradan 8770'i bilerek geri yazdı: bir sonraki yükseltme dokunmaz
    yol.write_bytes(ham.replace(b"# port = 8770", b"port = 8770"))
    assert guncelle.eski_port_satirini_tasi(tmp_path) is False
    assert _port(yol) == 8770


@pytest.mark.parametrize("satir", ["port = 8771", "port = 0", "port=18770", "# port = 8770"])
def test_kullanici_portu_dokunulmaz(tmp_path: Path, satir: str):
    yol = tmp_path / "masa.local.toml"
    once = f"[daemon]\n{satir}\n".encode()
    yol.write_bytes(once)
    assert guncelle.eski_port_satirini_tasi(tmp_path) is False
    assert yol.read_bytes() == once


def test_bom_yorumlu_ve_dosyasiz(tmp_path: Path):
    assert guncelle.eski_port_satirini_tasi(tmp_path) is False  # dosya yok
    yol = tmp_path / "masa.local.toml"
    yol.write_bytes(b"\xef\xbb\xbf[daemon]  # yerel\n  port   =  8770   # eski varsayilan\n")
    assert guncelle.eski_port_satirini_tasi(tmp_path) is True
    ham = yol.read_bytes()
    assert ham.startswith(b"\xef\xbb\xbf") and _port(yol) is None


def test_yerinde_yukseltme_tasir(tmp_path: Path):
    hedef = tmp_path / "Çağrı Öz" / "Masa"
    (hedef / "daemon" / "src").mkdir(parents=True)
    (hedef / "daemon" / "src" / "a.py").write_text("v2\n", encoding="utf-8")
    m = mf.manifest_uret(hedef, surum="0.2.0")
    mf.manifest_yaz(hedef / mf.MANIFEST_DOSYASI, m)
    (hedef / ka.ISARET_DOSYASI).write_text("masa 0.1.0\n", encoding="utf-8")
    (hedef / "masa.local.toml").write_bytes(ESKI.encode("utf-8"))
    sonuc = guncelle.yerinde_tamamla(hedef, surum="0.2.0")
    assert _port(hedef / "masa.local.toml") is None
    assert any("8770" in u for u in sonuc.uyarilar)


def test_cok_satirli_dizge_icindeki_bolum_ve_port_dokunulmaz(tmp_path: Path):
    """Denetim2: çok satırlı TOML dizgesi (üç tek/çift tırnak) içindeki `[daemon]` ve `port = 8770` ayar sayılmaz;
    dizgeden sonra bölüm takibi doğru sürer."""
    yol = tmp_path / "masa.local.toml"
    metin = (
        "[notlar]\n"
        "metin = '''\n[daemon]\nport = 8770\n'''\n"
        "diger = \"\"\"tek satir\"\"\"  # [daemon]\n"
        "uzun = \"\"\"\n[paths]\n\"\"\"\n"
        "port = 8770\n"
        "[daemon]\n"
        "aciklama = \"\"\"\nport = 8770\n\"\"\"\n"
        "port = 8770\n"
    )
    yol.write_text(metin, encoding="utf-8")
    once = tomllib.loads(metin)
    assert guncelle.eski_port_satirini_tasi(tmp_path) is True
    sonra = tomllib.loads(yol.read_text(encoding="utf-8"))
    assert "port" not in sonra["daemon"], "gerçek [daemon] port satırı taşındı"
    assert sonra["notlar"] == once["notlar"], "dizge içeriği ve [notlar] altındaki port değişmedi"
    assert sonra["daemon"]["aciklama"] == once["daemon"]["aciklama"]
