"""U4: sihirbaz talimat bağlantısı (`link_instructions`). Sahte ev (tmp_path); gerçek ~/.claude* ~/.gemini ~/.codex'e dokunulmaz."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.setup import wizard


@pytest.fixture()
def ev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    e = tmp_path / "sahte ev"  # boşluklu ev dizini
    e.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(e))
    for d in (".claude", ".claude-hesap2", ".gemini", ".codex"):
        (e / d).mkdir()
    (e / ".claude-hesap2" / "settings.json").write_text("{}", encoding="utf-8")
    return e


def _submit(tmp_path: Path, vault: Path, tools: list[str], *, link: bool) -> dict:
    root = tmp_path / "kurulum"
    root.mkdir(exist_ok=True)
    wizard.submit_wizard(
        config_root=root,
        data_dir=tmp_path / "data",
        params=p.SetupWizardSubmitParams(
            lang="tr", user_name="Deniz", vault_root=str(vault), selected_tools=tools, link_instructions=link,
        ),
    )
    return json.loads((tmp_path / "data" / "kurulum" / "durum.json").read_text(encoding="utf-8"))


def test_varsayilan_kapali_hicbir_global_dosya_yazilmaz(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    assert p.SetupWizardSubmitParams(vault_root="x").link_instructions is False
    durum = _submit(tmp_path, empty_vault, ["claude", "agy", "codex"], link=False)
    assert not list(ev.rglob("CLAUDE.md")) and not list(ev.rglob("GEMINI.md")) and not list(ev.rglob("AGENTS.md"))
    assert durum["sihirbaz"]["instruction_results"] == []


def test_onayli_secili_araclara_blok_eklenir(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    (ev / ".claude" / "CLAUDE.md").write_bytes(b"OMC\r\n")
    durum = _submit(tmp_path, empty_vault, ["claude", "agy"], link=True)
    claude = (ev / ".claude" / "CLAUDE.md").read_bytes()
    assert claude.startswith(b"OMC\r\n") and b"masa:basla" in claude
    assert b"masa:basla" in (ev / ".claude-hesap2" / "CLAUDE.md").read_bytes()  # çoklu hesap
    assert b"@[Ajan talimat" in (ev / ".gemini" / "GEMINI.md").read_bytes()
    assert not (ev / ".codex" / "AGENTS.md").exists()  # codex seçilmedi
    sonuc = durum["sihirbaz"]["instruction_results"]
    assert len(sonuc) == 3 and all(s.startswith("eklendi|") for s in sonuc)
    # temizlik listesi silme yapar: talimat yolları oraya GİRMEMELİ
    assert not any("CLAUDE.md" in x or "GEMINI.md" in x for x in durum["adimlar"]["yapilandirma"]["olusturulanlar"])


def test_gemini_secimi_agy_dosyasina_baglanir_codex_ayri(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    _submit(tmp_path, empty_vault, ["gemini", "codex"], link=True)
    assert b"masa:basla" in (ev / ".gemini" / "GEMINI.md").read_bytes()
    assert b"masa:basla" in (ev / ".codex" / "AGENTS.md").read_bytes()
    assert not (ev / ".claude" / "CLAUDE.md").exists()


def test_mevcut_ajan_talimati_importu_dokunulmaz(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    ham = b"@C:/x/ornek-vault/sistem/AJAN-TALIMATI.md\r\n"
    (ev / ".claude" / "CLAUDE.md").write_bytes(ham)
    durum = _submit(tmp_path, empty_vault, ["claude"], link=True)
    assert (ev / ".claude" / "CLAUDE.md").read_bytes() == ham
    assert any(s.startswith("zaten_bagli|") for s in durum["sihirbaz"]["instruction_results"])


def test_tek_dosya_hatasi_sihirbazi_dusurmez(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    hedef = ev / ".claude" / "CLAUDE.md"
    hedef.write_bytes(b"x\n")
    os.chmod(hedef, stat.S_IREAD)
    try:
        durum = _submit(tmp_path, empty_vault, ["claude"], link=True)
        assert hedef.read_bytes() == b"x\n"
        assert any(s.startswith("hata|") for s in durum["sihirbaz"]["instruction_results"])
        assert durum["sihirbaz"]["completed"] is True
        assert b"masa:basla" in (ev / ".claude-hesap2" / "CLAUDE.md").read_bytes()  # diğer hesap yine bağlandı
    finally:
        os.chmod(hedef, stat.S_IWRITE | stat.S_IREAD)


def test_bosluklu_turkce_vault_yolunda_bloga_ulasilabilir_yol_yazilir(tmp_path: Path, ev: Path) -> None:
    v = tmp_path / "Türkçe Klasör" / "benim vault"
    v.mkdir(parents=True)
    _submit(tmp_path, v, ["claude"], link=True)
    metin = (ev / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    # boşluklu/Türkçe yolda ham @ yolu YAZILMAZ: ya 8.3 (boşluksuz ASCII) ya da gömülü içerik
    for satir in metin.splitlines():
        if satir.startswith("@"):
            assert " " not in satir and satir.isascii(), satir
    assert "masa:basla" in metin and "Oturum Başı" in metin or any(x.startswith("@") for x in metin.splitlines())
