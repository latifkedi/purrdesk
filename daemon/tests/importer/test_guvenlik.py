"""v0.4 P4 güvenlik katmanı testleri: zip bombası, zip-slip, symlink, hardlink, ham-veri/vault sınırı."""

from __future__ import annotations

import os
import stat
import zipfile
from pathlib import Path

import pytest

from masa_daemon.importer import guvenlik as sec


def _make_zip(path: Path, members: list[tuple[str, bytes, int | None]]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, mode in members:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    return path


def test_clean_text_bom_crlf_bidi_ve_emoji_korur() -> None:
    raw = "\ufeffMerhaba\r\nDünya \u202e🚀\x00\x07\ud800!"
    out = sec.clean_text(raw)
    assert out == "Merhaba\nDünya 🚀!"
    assert "\ufeff" not in out
    assert "\r" not in out
    assert "\u202e" not in out
    assert "\x00" not in out


def test_zip_slip_mutlak_yol_ve_ust_dizin_reddedilir(tmp_path: Path) -> None:
    bad_cases = [
        "../disari.txt",
        "alt/../../disari.txt",
        "/etc/passwd",
        "C:\\Windows\\system.ini",
        "a\\..\\..\\b.txt",
    ]
    for idx, bad_name in enumerate(bad_cases):
        zp = _make_zip(tmp_path / f"slip_{idx}.zip", [(bad_name, b"x", None)])
        with pytest.raises(sec.ImporterError):
            with sec.SafeZipArchive(zp):
                pass
    # ZipInfo.__init__ NUL baytını kestiği için kontrol karakteri reddi doğrudan üye doğrulayıcıda sınanır.
    with pytest.raises(sec.ImporterError):
        sec.validate_zip_member_name("ad\x00gizli.txt")
    with pytest.raises(sec.ImporterError):
        sec.validate_zip_member_name("ad\x1bgizli.txt")


def test_zip_ici_symlink_reddedilir(tmp_path: Path) -> None:
    zp = _make_zip(tmp_path / "sym.zip", [("link.txt", b"/target", stat.S_IFLNK | 0o777)])
    with pytest.raises(sec.ImporterError, match="sembolik bağ"):
        with sec.SafeZipArchive(zp):
            pass


def test_zip_bombasi_oran_ve_boyut_siniri_reddedilir(tmp_path: Path) -> None:
    # 3 MiB sıfır bayt -> deflate oranı > 100x
    zp = _make_zip(tmp_path / "bomb_ratio.zip", [("zeros.txt", b"\x00" * (3 * 1024 * 1024), None)])
    with pytest.raises(sec.ImporterError, match="sıkıştırma oranı|boyut"):
        with sec.SafeZipArchive(zp):
            pass


def test_zip_bombasi_giris_sayisi_siniri_reddedilir(tmp_path: Path) -> None:
    members = [(f"f{i}.txt", b"a", None) for i in range(12)]
    zp = _make_zip(tmp_path / "many.zip", members)
    with pytest.raises(sec.ImporterError, match="giriş sınırı"):
        with sec.SafeZipArchive(zp, max_entries=10):
            pass


def test_zip_akista_gercek_boyut_siniri_reddedilir(tmp_path: Path) -> None:
    # Küçük toplam sınırla gerçek akışlı okuma kesintisini doğrula (sahte başlık koruması).
    data = bytes(range(256)) * 400  # ~100 KiB düşük sıkıştırma
    zp = _make_zip(tmp_path / "stream.zip", [("a.bin", data, None), ("b.bin", data, None)])
    with sec.SafeZipArchive(zp, max_total_bytes=250_000) as zf:
        with pytest.raises(sec.ImporterError, match="boyut"):
            zf.read_bytes(zf.entries[0], max_member_bytes=50_000)


def test_bozuk_zip_temiz_hata_verir(tmp_path: Path) -> None:
    bad = tmp_path / "bozuk.zip"
    bad.write_bytes(b"PK\x03\x04bozuk_icerik_degil")
    with pytest.raises(sec.ImporterError, match="bozuk"):
        with sec.SafeZipArchive(bad):
            pass


def test_validate_input_file_unc_goreli_kapali_ve_hardlink_reddedilir(tmp_path: Path) -> None:
    with pytest.raises(sec.ImporterError):
        sec.validate_input_file("goreli/dosya.txt")
    with pytest.raises(sec.ImporterError):
        sec.validate_input_file("\\\\sunucu\\paylasim\\dosya.txt")

    ozel = tmp_path / "ozel"
    ozel.mkdir()
    secret_file = ozel / "gizli.txt"
    secret_file.write_text("gizli", encoding="utf-8")
    with pytest.raises(sec.ImporterError, match="Kapalı"):
        sec.validate_input_file(str(secret_file))

    empty = tmp_path / "bos.txt"
    empty.write_bytes(b"")
    with pytest.raises(sec.ImporterError, match="boş"):
        sec.validate_input_file(str(empty))

    orig = tmp_path / "orig.txt"
    orig.write_text("merhaba", encoding="utf-8")
    hl = tmp_path / "hardlink.txt"
    os.link(orig, hl)
    with pytest.raises(sec.ImporterError, match="Hardlink"):
        sec.validate_input_file(str(hl))


def test_validate_raw_data_dir_vault_icini_ve_kapsayani_reddeder(tmp_path: Path) -> None:
    vault = tmp_path / "my-vault"
    vault.mkdir()
    with pytest.raises(sec.ImporterError, match="vault klasörünün içinde"):
        sec.validate_raw_data_dir(vault / "ham-veri", vault)
    with pytest.raises(sec.ImporterError, match="vault klasörünün içinde"):
        sec.validate_raw_data_dir(vault, vault)
    with pytest.raises(sec.ImporterError, match="vault klasörünün içinde"):
        sec.validate_raw_data_dir(tmp_path, vault)

    outside = tmp_path / "purrdesk-veri" / "ham-veri"
    ok = sec.validate_raw_data_dir(outside, vault)
    assert ok == outside


def test_validate_vault_target_e3_ve_e4_sinirlari(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    # E4 yalnız ozel/ altına yazılabilir
    with pytest.raises(sec.ImporterError, match="ozel/"):
        sec.validate_vault_target(vault, "03-kaynaklar/whatsapp.md", sensitivity="E4")
    with pytest.raises(sec.ImporterError, match="ozel/"):
        sec.validate_vault_target(vault, "00-ozet/whatsapp.md", sensitivity="E4")
    ok_e4 = sec.validate_vault_target(vault, "ozel/icerial-whatsapp-1234.md", sensitivity="E4")
    assert ok_e4 == vault / "ozel" / "icerial-whatsapp-1234.md"

    # E3 yalnız 03-kaynaklar/ altına yazılabilir
    with pytest.raises(sec.ImporterError, match="03-kaynaklar/"):
        sec.validate_vault_target(vault, "ozel/icerial-bookmarks.md", sensitivity="E3")
    with pytest.raises(sec.ImporterError, match="03-kaynaklar/"):
        sec.validate_vault_target(vault, "00-ozet/icerial-bookmarks.md", sensitivity="E3")
    with pytest.raises(sec.ImporterError):
        sec.validate_vault_target(vault, "03-kaynaklar/../ozel/escape.md", sensitivity="E3")
    ok_e3 = sec.validate_vault_target(vault, "03-kaynaklar/icerial-bookmarks-1234.md", sensitivity="E3")
    assert ok_e3 == vault / "03-kaynaklar" / "icerial-bookmarks-1234.md"


def test_archive_raw_file_idempotent_ve_sha256_manifesti(tmp_path: Path) -> None:
    src = tmp_path / "bookmarks.html"
    src.write_text("<A HREF='https://example.com'>Example</A>", encoding="utf-8")
    raw_dir = tmp_path / "ham-veri"

    r1 = sec.archive_raw_file(
        src,
        raw_dir,
        "bookmarks",
        "2026-12-03",
        vault_note_rel="03-kaynaklar/icerial-bookmarks-1.md",
        import_key="key1",
        imported_at="2026-12-03T10:00:00+00:00",
    )
    assert r1.copied is True
    assert r1.raw_archive_path.is_file()
    assert r1.manifest_path.is_file()

    # Aynı dosya yeniden arşivlendiğinde yinelenen kopya oluşturmaz
    r2 = sec.archive_raw_file(
        src,
        raw_dir,
        "bookmarks",
        "2026-12-03",
        vault_note_rel="03-kaynaklar/icerial-bookmarks-1.md",
        import_key="key1",
        imported_at="2026-12-03T10:05:00+00:00",
    )
    assert r2.copied is False
    assert r2.raw_archive_path == r1.raw_archive_path
    assert r2.sha256 == r1.sha256
