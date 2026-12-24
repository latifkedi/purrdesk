"""Claude dökümünde kullanıcının yazmadığı satırlar (kesme işareti, yerel komut çıktısı) tur sayılmaz."""

import json
from pathlib import Path

import pytest

from masa_daemon.history.ingest import Parser


def _satir(tur: str, icerik) -> bytes:
    return (json.dumps({"type": tur, "cwd": "C:\\code\\alfa", "timestamp": "2026-12-10T10:00:00Z",
                        "message": {"role": tur, "content": icerik}}, ensure_ascii=False) + "\n").encode("utf-8")


def _metin(tur: str, metin: str) -> bytes:
    return _satir(tur, [{"type": "text", "text": metin}])


def _oku(*satirlar: bytes) -> list[tuple[str, str]]:
    ayristirici = Parser(None, 0, "ornek-vault")
    for s in satirlar:
        ayristirici.feed(s)
    return [(t.prompt, t.reply_head) for t in ayristirici.turns]


@pytest.mark.parametrize("isaret", [
    "[Request interrupted by user]",
    "[Request interrupted by user for tool use]",
    "<local-command-stdout>Bağlam sıkıştırıldı</local-command-stdout>",
    "<system-reminder>arka plan görevi bitti</system-reminder>\n",
])
@pytest.mark.parametrize("bicim", ["metin", "liste"])
def test_kullanicinin_yazmadigi_satir_tur_acmaz(isaret: str, bicim: str) -> None:
    kesme = _satir("user", isaret) if bicim == "metin" else _metin("user", isaret)
    assert _oku(_metin("user", "Testleri düzelt"), _metin("assistant", "Başladım."), kesme,
                _metin("assistant", "Üç test düzeldi.")) == [("Testleri düzelt", "Üç test düzeldi.")]


def test_isareti_anan_gercek_istem_korunur() -> None:
    istem = "Dökümde [Request interrupted by user] ne demek?"
    karma = "<system-reminder>not</system-reminder>\nTestleri düzelt"
    assert _oku(_metin("user", istem), _satir("user", karma)) == [(istem, ""), (karma, "")]
