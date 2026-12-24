"""MCP bağlama katmanı: çökmeden kalan kilit ve TOML'da masa bloğunun altındaki kullanıcı satırları."""

from __future__ import annotations

import os
import time
import tomllib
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


@pytest.mark.parametrize("action", ["bagla", "ayir"])
def test_toml_masa_blogunun_altindaki_kullanici_yorumlari_silinmez(tmp_path: Path, action: str) -> None:
    yol = tmp_path / "config.toml"
    yol.write_text(
        'model = "x"\n\n'
        "[mcp_servers.masa]\n"
        'command = "eski"\n'
        "# masa girdisinin kendi notu\n"
        'args = ["eski.py"]\n'
        "\n"
        "# gecici kapali sunucu\n"
        "# [mcp_servers.arsiv]\n"
        '# command = "arsiv.exe"\n'
        "\n"
        "[mcp_servers.notlar]\n"
        'command = "notlar.exe"\n', encoding="utf-8")
    hedef = _hedef(yol, "codex_toml", "codex")
    mb.uygula(mb.hesapla(hedef, action, PY, BETIK))
    metin = yol.read_text(encoding="utf-8")
    assert '# gecici kapali sunucu\n# [mcp_servers.arsiv]\n# command = "arsiv.exe"\n\n[mcp_servers.notlar]\n' in metin
    assert "eski.py" not in metin and "kendi notu" not in metin
    veri = tomllib.loads(metin)
    assert ("masa" in veri["mcp_servers"]) is (action == "bagla")


def test_toml_dosya_sonundaki_masa_blogunun_ardindaki_yorum_silinmez(tmp_path: Path) -> None:
    yol = tmp_path / "config.toml"
    yol.write_text('[mcp_servers.masa]\ncommand = "eski"\nargs = []\n\n# kullanicinin son notu\n', encoding="utf-8")
    mb.uygula(mb.hesapla(_hedef(yol, "codex_toml", "codex"), "ayir", PY, BETIK))
    assert "# kullanicinin son notu" in yol.read_text(encoding="utf-8")


def test_dogrulama_aninda_ajanin_yazdigi_yeni_ayar_eski_halle_ezilmez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ajan, Masa'nın yazımından hemen sonra dosyayı kendi belleğindeki halle yazarsa geri yükleme onu silmemeli."""
    yol = tmp_path / ".claude.json"
    yol.write_text('{"tema": "koyu"}', encoding="utf-8")
    hedef = _hedef(yol)
    plan = mb.hesapla(hedef, "bagla", PY, BETIK)
    gercek_durum = mb.durum

    def araya_giren(*a: str) -> tuple[str, str]:
        yol.write_text('{"tema": "koyu", "projeler": {"yeni": 1}}', encoding="utf-8")
        return gercek_durum(*a)

    monkeypatch.setattr(mb, "durum", araya_giren)
    with pytest.raises(mb.McpBaglamaHatasi) as hata:
        mb.uygula(plan)
    assert hata.value.kod == "confirm_required"
    assert yol.read_text(encoding="utf-8") == '{"tema": "koyu", "projeler": {"yeni": 1}}'
    yedekler = list(tmp_path.glob("*.bak"))
    assert [y.read_text(encoding="utf-8") for y in yedekler] == ['{"tema": "koyu"}']


def test_dogrulama_basarisizsa_masanin_kendi_yazimi_geri_alinir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    yol = tmp_path / ".claude.json"
    yol.write_text('{"tema": "koyu"}', encoding="utf-8")
    plan = mb.hesapla(_hedef(yol), "bagla", PY, BETIK)
    monkeypatch.setattr(mb, "durum", lambda *_a: ("bozuk", "deneme"))
    with pytest.raises(mb.McpBaglamaHatasi) as hata:
        mb.uygula(plan)
    assert hata.value.kod == "internal" and "geri yüklendi" in hata.value.mesaj
    assert yol.read_text(encoding="utf-8") == '{"tema": "koyu"}'
    assert not list(tmp_path.glob("*.bak"))
