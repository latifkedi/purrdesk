"""U4: kaldir.py talimat blokları adımı. Sahte ev (tmp_path); gerçek ~/.claude* ~/.gemini ~/.codex'e dokunulmaz."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest
from test_kaldir import ortam  # noqa: F401  (fikstür)

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import kaldir  # noqa: E402
import talimat  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="kaldir yalnız Windows")

KULLANICI_DOSYASI = ("# Kişisel hafıza\r\n\r\n@D:/Notlar/ornek-vault/sistem/AJAN-TALIMATI.md\r\n").encode()


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _kur(o) -> dict[Path, bytes | None]:
    """Çoklu hesap + agy + codex dosyaları; vault'a AJAN-TALIMATI. Özgün bayt dizilerini döner (None: dosya yoktu)."""
    ev, vault = o["ev"], o["vault"]
    (vault / "sistem").mkdir(exist_ok=True)
    (vault / "sistem" / "AJAN-TALIMATI.md").write_text("# Talimat\n", encoding="utf-8")
    (ev / ".claude").mkdir()
    (ev / ".claude-hesap3").mkdir()
    (ev / ".claude-hesap3" / "settings.json").write_text("{}", encoding="utf-8")
    (ev / ".gemini").mkdir()
    (ev / ".codex").mkdir()
    ozgun: dict[Path, bytes | None] = {
        ev / ".claude" / "CLAUDE.md": "OMC içeriği\r\nikinci satır".encode(),  # CRLF, son satır sonu yok
        ev / ".claude-hesap2" / "CLAUDE.md": b"\xef\xbb\xbfhesap2\n",  # BOM + LF (kayıtlı CLAUDE_CONFIG_DIR hesabı)
        ev / ".claude-hesap3" / "CLAUDE.md": None,  # yok -> oluşturulur -> kaldırınca silinir
        ev / ".gemini" / "GEMINI.md": None,
        ev / ".codex" / "AGENTS.md": b"",
    }
    for yol, ham in ozgun.items():
        if ham is not None:
            yol.write_bytes(ham)
    return ozgun


def test_kaldir_butun_bloklari_bayt_bayt_geri_alir(ortam):  # noqa: F811
    o = ortam
    ozgun = _kur(o)
    for h in talimat.kesfet(o["ev"], talimat.ARACLAR, (o["hesap2"],)):
        assert talimat.ekle(h, o["vault"]).durum == "eklendi", h
    for yol in ozgun:
        assert b"masa:basla" in yol.read_bytes()
    kod = kaldir.calistir(o["kok"], sessiz=True)
    assert kod == 0
    for yol, ham in ozgun.items():
        if ham is None:
            assert not yol.exists(), yol
        else:
            assert yol.read_bytes() == ham, yol
        assert not list(yol.parent.glob("*.masa-*")), yol  # yedek/kilit/geçici kalmadı


def test_kuru_calisma_bloklari_degistirmez(ortam):  # noqa: F811
    o = ortam
    ozgun = _kur(o)
    for h in talimat.kesfet(o["ev"], talimat.ARACLAR, (o["hesap2"],)):
        talimat.ekle(h, o["vault"])
    once = {y: _sha(y) for y in ozgun if y.exists()}
    kaldir.calistir(o["kok"], kuru=True, sessiz=True)
    assert {y: _sha(y) for y in ozgun if y.exists()} == once


def test_masa_dis_icerik_ve_mevcut_import_dokunulmaz(ortam):  # noqa: F811
    o = ortam
    _kur(o)
    bagli = o["ev"] / ".claude" / "CLAUDE.md"
    bagli.write_bytes(KULLANICI_DOSYASI)
    for h in talimat.kesfet(o["ev"], talimat.ARACLAR, (o["hesap2"],)):
        talimat.ekle(h, o["vault"])
    assert bagli.read_bytes() == KULLANICI_DOSYASI  # zaten bağlı: hiç blok eklenmedi
    kaldir.calistir(o["kok"], sessiz=True)
    assert bagli.read_bytes() == KULLANICI_DOSYASI


def test_elle_degistirilmis_blok_kalir_ve_uyari_kodu(ortam):  # noqa: F811
    o = ortam
    ozgun = _kur(o)
    for h in talimat.kesfet(o["ev"], talimat.ARACLAR, (o["hesap2"],)):
        talimat.ekle(h, o["vault"])
    hedef = o["ev"] / ".claude" / "CLAUDE.md"
    bozuk = hedef.read_bytes().replace("yönetilir".encode(), b"yonetilir")
    hedef.write_bytes(bozuk)
    kod = kaldir.calistir(o["kok"], sessiz=True)
    assert kod == 3
    assert hedef.read_bytes() == bozuk
    diger = [y for y in ozgun if y != hedef and ozgun[y] is not None]
    assert all(y.read_bytes() == ozgun[y] for y in diger)  # diğer dosyalar yine de temizlendi


def test_dosya_yoksa_ya_da_blok_yoksa_sessiz(ortam):  # noqa: F811
    o = ortam
    ozgun = _kur(o)
    kod = kaldir.calistir(o["kok"], sessiz=True)
    assert kod == 0
    for yol, ham in ozgun.items():
        assert (yol.read_bytes() == ham) if ham is not None else (not yol.exists())
