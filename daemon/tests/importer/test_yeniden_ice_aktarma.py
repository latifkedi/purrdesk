"""Yeniden içe aktarma: kullanıcının düzenlediği not ezilmez, okunamayan dizin/manifest kaydı silinmez."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from masa_daemon.importer import guvenlik as sec
from masa_daemon.importer import servis
from masa_daemon.setup import vault_init

GUN = "2026-12-10"


@pytest.fixture
def ortam(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    data_dir = tmp_path / "data"
    vault_root = tmp_path / "vault"
    raw_dir = tmp_path / "purrdesk-veri" / "ham-veri"
    vault_init.init_skeleton(vault_root, user_name="Test", lang="tr", raw_data_dir=raw_dir)
    (data_dir / "kurulum").mkdir(parents=True, exist_ok=True)
    (data_dir / "kurulum" / "durum.json").write_text(json.dumps({"sihirbaz": {
        "lang": "tr", "vault_root": str(vault_root), "vault_mode": "yeni_iskelet", "raw_data_dir": str(raw_dir)}}),
        encoding="utf-8")
    indirilen = tmp_path / "downloads"
    indirilen.mkdir()
    return data_dir, vault_root, raw_dir, indirilen


def _yer_imi(klasor: Path, ad: str, adres: str) -> Path:
    f = klasor / ad
    f.write_text(f'<DL><DT><H3>Is</H3><DL><DT><A HREF="{adres}">Belge</A></DL></DL>', encoding="utf-8")
    return f


def _aktar(data_dir: Path, dosya: Path, gun: str = GUN) -> dict:
    return servis.commit_import(data_dir, source_id="bookmarks", file_path=str(dosya), today=gun)


def test_ham_arsiv_silinmisse_duzenlenen_not_ezilmez(ortam) -> None:
    data_dir, vault_root, raw_dir, indirilen = ortam
    dosya = _yer_imi(indirilen, "yer-imleri.html", "https://docs.example.org")
    ilk = _aktar(data_dir, dosya)
    note = vault_root / ilk["vault_note_rel"]
    duzenli = note.read_text(encoding="utf-8") + "\n## Kendi notlarım\n- elle eklenen satır\n"
    note.write_text(duzenli, encoding="utf-8")
    shutil.rmtree(raw_dir / "bookmarks")  # kullanıcı yer açmak için ham arşivi sildi

    sonuc = _aktar(data_dir, dosya, "2026-12-11")

    assert note.read_text(encoding="utf-8") == duzenli
    assert sonuc["vault_written"] is False
    assert sonuc["vault_note_rel"] == ilk["vault_note_rel"]
    assert sonuc["raw_copied"] is True and Path(sonuc["raw_archive_path"]).is_file()
    assert "korundu" in sonuc["message"]


@pytest.mark.parametrize("bozuk", [b'{"surum": 1, "by_sha256": {', b"\x00\x00\x00\x00"])
def test_bozuk_dizin_kaydi_ustune_yazilmadan_yedeklenir(ortam, bozuk: bytes) -> None:
    data_dir, _vault, raw_dir, indirilen = ortam
    _aktar(data_dir, _yer_imi(indirilen, "a.html", "https://a.example.org"))
    index = raw_dir / "index.json"
    manifest = raw_dir / "bookmarks" / GUN / "manifest.json"
    index.write_bytes(bozuk)
    manifest.write_bytes(bozuk)

    _aktar(data_dir, _yer_imi(indirilen, "b.html", "https://b.example.org"))

    for f in (index, manifest):
        assert isinstance(json.loads(f.read_text(encoding="utf-8")), dict)
        assert [y.read_bytes() for y in f.parent.glob(f"{f.stem}.bozuk-*.json")] == [bozuk]


def test_bom_ile_kaydedilen_dizin_kayitlari_korunur(ortam) -> None:
    data_dir, _vault, raw_dir, indirilen = ortam
    ilk_dosya = _yer_imi(indirilen, "a.html", "https://a.example.org")
    _aktar(data_dir, ilk_dosya)
    index = raw_dir / "index.json"
    index.write_bytes(b"\xef\xbb\xbf" + index.read_bytes())  # Not Defteri "UTF-8 (BOM)" ile kaydetti

    _aktar(data_dir, _yer_imi(indirilen, "b.html", "https://b.example.org"))

    assert len(json.loads(index.read_text(encoding="utf-8"))["by_import_key"]) == 2
    assert _aktar(data_dir, ilk_dosya)["duplicate"] is True


def test_dizin_okunamiyorsa_kayitlar_silinmeden_durulur(ortam, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir, _vault, raw_dir, indirilen = ortam
    _aktar(data_dir, _yer_imi(indirilen, "a.html", "https://a.example.org"))
    index = raw_dir / "index.json"
    once = index.read_bytes()
    asil = Path.read_bytes

    def kilitli(self: Path) -> bytes:
        if self.name == "index.json":
            raise PermissionError(13, "dosya kullanımda")
        return asil(self)

    monkeypatch.setattr(Path, "read_bytes", kilitli)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: kilitli(self).decode("utf-8"))
    with pytest.raises(sec.ImporterError):
        _aktar(data_dir, _yer_imi(indirilen, "b.html", "https://b.example.org"))
    monkeypatch.undo()
    assert index.read_bytes() == once
