"""MCP bağlama katmanı: çökmeden kalan kilit."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from masa_daemon.araclar import mcp_baglama as mb

PY, BETIK = "C:/Py/python.exe", "C:/Masa/tools/masa_mcp.py"


def _hedef(yol: Path, bicim: str = "claude_json", agent: str = "claude") -> mb.Hedef:
    return mb.Hedef(id=f"{agent}:ana", agent=agent, etiket=agent, hesap="ana", yol=yol, bicim=bicim)


def test_cokmeden_kalan_eski_kilit_baglamayi_sonsuza_dek_engellemez(tmp_path: Path) -> None:
    yol = tmp_path / ".claude.json"
    yol.write_text('{"tema": "koyu"}', encoding="utf-8")
    kilit = tmp_path / ".claude.json.masa.lock"
    kilit.write_bytes(b"")
    eski = time.time() - 3600
    os.utime(kilit, (eski, eski))
    hedef = _hedef(yol)
    mb.uygula(mb.hesapla(hedef, "bagla", PY, BETIK))
    assert mb.durum(hedef, PY, BETIK)[0] == "bagli"
    assert '"tema": "koyu"' in yol.read_text(encoding="utf-8")
    assert not kilit.exists()


def test_suren_yazimin_taze_kilidi_hala_engeller(tmp_path: Path) -> None:
    yol = tmp_path / ".claude.json"
    yol.write_text("{}", encoding="utf-8")
    kilit = tmp_path / ".claude.json.masa.lock"
    kilit.write_bytes(b"")
    with pytest.raises(mb.McpBaglamaHatasi) as hata:
        mb.uygula(mb.hesapla(_hedef(yol), "bagla", PY, BETIK))
    assert hata.value.kod == "confirm_required"
    assert kilit.exists() and yol.read_text(encoding="utf-8") == "{}"
