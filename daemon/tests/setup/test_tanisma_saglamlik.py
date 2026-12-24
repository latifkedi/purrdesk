"""Tanışma taslağı: okunamayan ya da bozuk taslak boş taslakla ezilmez."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from masa_daemon.setup import tanisma


def _taslak(data_dir: Path) -> tuple[Path, str]:
    """İki normal soruya cevap içeren kayıtlı taslak; (dosya, ikinci soru kimliği)."""
    sorular = [q.id for q in tanisma.load_question_bank("tr").questions if not q.hassas_e4][:2]
    tanisma.save_draft(data_dir, lang="tr", answers={sorular[0]: "ilk cevap"})
    return tanisma.state_file(data_dir), sorular[1]


def _yaz(islem: str, data_dir: Path, soru: str) -> None:
    if islem == "kaydet":
        tanisma.save_draft(data_dir, answers={soru: "yeni"})
    elif islem == "bitir":
        tanisma.finish_tanisma(data_dir, answers={soru: "yeni"})
    else:
        tanisma.dismiss_tanisma(data_dir)


@pytest.mark.parametrize("islem", ["kaydet", "bitir", "vazgec"])
def test_gecici_okunamayan_taslagin_uzerine_bos_taslak_yazilmaz(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, islem: str) -> None:
    dosya, soru = _taslak(tmp_path)
    once = dosya.read_bytes()
    gercek_bayt, gercek_metin = Path.read_bytes, Path.read_text

    def kilitli_bayt(self: Path) -> bytes:
        if self == dosya:
            raise PermissionError(13, "dosya kullanımda")
        return gercek_bayt(self)

    def kilitli_metin(self: Path, *a: str, **k: str) -> str:
        if self == dosya:
            raise PermissionError(13, "dosya kullanımda")
        return gercek_metin(self, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", kilitli_bayt)
        m.setattr(Path, "read_text", kilitli_metin)
        with pytest.raises(OSError):
            _yaz(islem, tmp_path, soru)
        assert tanisma.get_tanisma(tmp_path)["state"]  # yalnız okuma yapan ekran açılmaya devam eder
    assert dosya.read_bytes() == once


@pytest.mark.parametrize("islem", ["kaydet", "bitir", "vazgec"])
def test_bozuk_taslak_ezilmeden_once_yanina_saklanir(tmp_path: Path, islem: str) -> None:
    dosya, soru = _taslak(tmp_path)
    bozuk = dosya.read_bytes()[:-5]  # yarım kalmış yazım
    dosya.write_bytes(bozuk)
    _yaz(islem, tmp_path, soru)
    assert isinstance(json.loads(dosya.read_text(encoding="utf-8")), dict)
    assert [f.read_bytes() for f in dosya.parent.glob("tanisma-durum.bozuk-*.json")] == [bozuk]
