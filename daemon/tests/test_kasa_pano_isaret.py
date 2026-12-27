"""Şifre panoya yazılırken bir işaret biçimi başarısız olursa şifre panoda sahipsiz kalmamalı."""

import pytest

from masa_daemon.kasa import winapi


class _SahtePano:
    """user32 + kernel32: `bozuk` biçimi yazılamaz."""

    def __init__(self, bozuk: int | None) -> None:
        self.bozuk, self.icerik, self.kapali = bozuk, {}, True

    def EmptyClipboard(self) -> int:
        self.icerik.clear()
        return 1

    def RegisterClipboardFormatW(self, ad: str) -> int:
        return 50_000 + len(ad)

    def GetClipboardSequenceNumber(self) -> int:
        return 7


def _pano(monkeypatch, bozuk_ad: str | None) -> tuple[winapi.WinClipboard, _SahtePano]:
    u = _SahtePano(None if bozuk_ad is None else 50_000 + len(bozuk_ad))
    pano = winapi.WinClipboard.__new__(winapi.WinClipboard)
    pano.u = u

    def put(fmt: int, data: bytes) -> None:
        if fmt == u.bozuk:
            raise winapi.ClipboardError("panoya yazılamadı")
        u.icerik[fmt] = data

    monkeypatch.setattr(pano, "_open", lambda: 1)
    monkeypatch.setattr(pano, "_close", lambda hwnd: None)
    monkeypatch.setattr(pano, "_put", put)
    return pano, u


@pytest.mark.parametrize("ad", ["ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory",
                                "CanUploadToCloudClipboard"])
def test_isaret_yazilamazsa_sifre_panoda_kalmaz(monkeypatch, ad):
    pano, u = _pano(monkeypatch, ad)
    with pytest.raises(winapi.ClipboardError):
        pano.set_text("parola")
    assert winapi.CF_UNICODETEXT not in u.icerik


def test_basarida_metin_ve_isaretler_yazilir(monkeypatch):
    pano, u = _pano(monkeypatch, None)
    assert pano.set_text("parola") == 7
    assert u.icerik[winapi.CF_UNICODETEXT].decode("utf-16-le") == "parola\0"
    assert len(u.icerik) == 4
