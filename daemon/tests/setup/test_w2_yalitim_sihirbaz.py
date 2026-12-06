"""Karar 26.11 23:00 (b): sihirbazda isteğe bağlı, onaylı ajan yalıtımı adımı (`agent_isolation`).
Sahte ev (tmp_path); gerçek ~/.claude* dosyalarına dokunulmaz."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.setup import wizard


@pytest.fixture()
def ev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    e = tmp_path / "sahte ev ş"
    e.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(e))
    (e / ".claude").mkdir()
    (e / ".claude-hesap2").mkdir()
    (e / ".claude-hesap2" / "settings.json").write_bytes(b'{\r\n  "permissions": {"deny": ["Read(x)"]}\r\n}\r\n')
    return e


def _submit(tmp_path: Path, vault: Path, *, iso: bool | None) -> dict:
    root = tmp_path / "kurulum"
    root.mkdir(exist_ok=True)
    kw = {} if iso is None else {"agent_isolation": iso}
    wizard.submit_wizard(config_root=root, data_dir=tmp_path / "Masa" / "data",
                         params=p.SetupWizardSubmitParams(lang="tr", user_name="Deniz", vault_root=str(vault),
                                                          selected_tools=["claude"], **kw))
    return json.loads((tmp_path / "Masa" / "data" / "kurulum" / "durum.json").read_text(encoding="utf-8"))


def test_sunucu_varsayilani_kapali_settings_yazilmaz(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    durum = _submit(tmp_path, empty_vault, iso=None)
    assert not (ev / ".claude" / "settings.json").exists()
    assert b"Read(x)" in (ev / ".claude-hesap2" / "settings.json").read_bytes()
    assert not (ev / ".claude-hesap2" / "settings.json.masa-yalitim").exists()
    assert durum["sihirbaz"]["isolation_results"] == []


def test_onayli_deny_blogu_her_hesaba_ve_geri_alinir(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    ozgun = (ev / ".claude-hesap2" / "settings.json").read_bytes()
    durum = _submit(tmp_path, empty_vault, iso=True)
    for d in (".claude", ".claude-hesap2"):
        deny = json.loads((ev / d / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        assert any(x.endswith("/ozel/**)") for x in deny) and any("data/runtime/daemon.json" in x for x in deny)
        assert any("data/kasa/**" in x for x in deny)
    assert "Read(x)" in json.loads((ev / ".claude-hesap2" / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    sonuc = durum["sihirbaz"]["isolation_results"]
    assert len(sonuc) == 2 and not any(s.startswith("hata") for s in sonuc)
    # temizlik listesi silme yapar: settings.json oraya girmemeli
    assert not any("settings.json" in x for x in durum["adimlar"]["yapilandirma"]["olusturulanlar"])
    # ajan_yalitim kaldir özgün baytları geri yazar
    mod = wizard._load_yalitim()
    assert mod.main(["kaldir", "--ev", str(ev)]) == 0
    assert (ev / ".claude-hesap2" / "settings.json").read_bytes() == ozgun
    assert not (ev / ".claude" / "settings.json").exists()


def test_bozuk_settings_sihirbazi_dusurmez(tmp_path: Path, empty_vault: Path, ev: Path) -> None:
    (ev / ".claude" / "settings.json").write_text("{bozuk", encoding="utf-8")
    durum = _submit(tmp_path, empty_vault, iso=True)
    assert durum["sihirbaz"]["completed"] is True
    sonuc = durum["sihirbaz"]["isolation_results"]
    assert any(s.startswith("hata") for s in sonuc) and any(not s.startswith("hata") for s in sonuc)
    assert (ev / ".claude" / "settings.json").read_text(encoding="utf-8") == "{bozuk"
