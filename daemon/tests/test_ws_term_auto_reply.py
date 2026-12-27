"""Terminalin kendiliğinden yanıtları (odak, DA, CPR, fare) dikkat bayrağını silmemeli; gerçek tuşlar silmeli."""

import pytest

from masa_daemon.ws_term import _AUTO_REPLY


@pytest.mark.parametrize("text", [
    "\x1b[I", "\x1b[O", "\x1b[?1;2c", "\x1b[>0;276;0c", "\x1b[12;40R", "\x1b[0n",
    "\x1b[<0;10;5M", "\x1b[<0;10;5m", "\x1b]11;rgb:0000/0000/0000\x07", "\x1b[I\x1b[?1;2c",
    "\x1b[?2026;2$y", "\x1b[4;2$y", "\x1bP1$r0m\x1b\\",
])
def test_otomatik_yanitlar_girdi_sayilmaz(text):
    assert _AUTO_REPLY.fullmatch(text)


@pytest.mark.parametrize("text", ["a", "\r", "evet\r", "\x1b[A", "\x1b", "\x03", "\x1b[200~yapistir\x1b[201~", "\x1b[Ia"])
def test_gercek_girdi_dikkati_siler(text):
    assert not _AUTO_REPLY.fullmatch(text)
