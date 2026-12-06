"""U6: sihirbaz tamamlanınca seçilen araçlara skill bağlanır. Yalnız sahte ev dizini."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.setup import wizard

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junction yalnız Windows")


def _params(tmp_path: Path, araclar: list[str]) -> p.SetupWizardSubmitParams:
    return p.SetupWizardSubmitParams(
        lang="tr", user_name="Deniz", vault_root=str(tmp_path / "vault"), code_root=None, projects=[],
        selected_tools=araclar, skill_profile="minimal",
    )


def _kurulum(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    ev = tmp_path / "Kullanıcı Ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    root = tmp_path / "kurulum"
    d = root / "paket" / "skills" / "kendi" / "capture-idea"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: capture-idea\n---\n", encoding="utf-8")
    return ev, root


def test_sihirbaz_secilen_araclara_skill_baglar(tmp_path: Path, monkeypatch) -> None:
    ev, root = _kurulum(tmp_path, monkeypatch)
    (ev / ".claude").mkdir()
    wizard.submit_wizard(config_root=root, data_dir=tmp_path / "data", params=_params(tmp_path, ["claude", "agy"]))
    assert (ev / ".claude" / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert (ev / ".agents" / "skills" / "capture-idea" / "SKILL.md").is_file()


def test_secilmeyen_arac_ve_paketsiz_kurulumda_ev_dizinine_dokunulmaz(tmp_path: Path, monkeypatch) -> None:
    ev, root = _kurulum(tmp_path, monkeypatch)
    wizard.submit_wizard(config_root=root, data_dir=tmp_path / "data", params=_params(tmp_path, []))
    assert list(ev.iterdir()) == []
    root2 = tmp_path / "kurulum2"
    root2.mkdir()
    wizard.submit_wizard(config_root=root2, data_dir=tmp_path / "data2", params=_params(tmp_path, ["claude", "agy"]))
    assert list(ev.iterdir()) == []


def test_v04_sihirbaz_profil_ve_algilanan_opsiyonel_cli_baglar(tmp_path: Path, monkeypatch) -> None:
    import json
    from masa_daemon.setup import arac_algi

    ev, root = _kurulum(tmp_path, monkeypatch)
    (ev / ".claude").mkdir()
    for alt, ad in (("kendi", "vault-audit"), ("opsiyonel", "antigravity-fleet"), ("opsiyonel", "codex-fleet")):
        d = root / "paket" / "skills" / alt / ad
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {ad}\nlicense: MIT\n---\n", encoding="utf-8")
    (root / "paket" / "skills" / "IHRACAT.json").write_text(
        json.dumps({
            "version": "1.0.0",
            "skills_count": 4,
            "skills": {
                "capture-idea": {"dizin": "kendi/capture-idea"},
                "vault-audit": {"dizin": "kendi/vault-audit"},
                "antigravity-fleet": {"dizin": "opsiyonel/antigravity-fleet", "opsiyonel": True, "gerekli_arac": "agy"},
                "codex-fleet": {"dizin": "opsiyonel/codex-fleet", "opsiyonel": True, "gerekli_arac": "codex"},
            },
            "opsiyonel_arac": {"antigravity-fleet": "agy", "codex-fleet": "codex"},
            "profiller": {"minimal": ["capture-idea"], "yazilim": ["capture-idea", "vault-audit"]},
        }),
        encoding="utf-8",
    )

    def fake_refresh(data_dir: Path, **_kw):
        payload = arac_algi.detect_capabilities(
            which_fn=lambda t: f"/bin/{t}" if t in ("claude", "agy") else None,
            version_fn=lambda _p: "2.1.0",
        )
        arac_algi.write_capabilities(data_dir, payload)
        return payload

    monkeypatch.setattr(wizard.arac_algi, "refresh_capabilities", fake_refresh)
    data_dir = tmp_path / "data"
    params = p.SetupWizardSubmitParams(
        lang="tr", user_name="Deniz", vault_root=str(tmp_path / "vault"), code_root=None, projects=[],
        selected_tools=["claude"], skill_profile="minimal",
    )
    wizard.submit_wizard(config_root=root, data_dir=data_dir, params=params)
    assert (ev / ".claude" / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert not (ev / ".claude" / "skills" / "vault-audit").exists()
    assert (ev / ".claude" / "skills" / "antigravity-fleet" / "SKILL.md").is_file()
    assert not (ev / ".claude" / "skills" / "codex-fleet").exists()
    cap = arac_algi.read_capabilities(data_dir)
    assert cap is not None and cap["mode"] == "multi" and cap["recommended_optional_skills"] == ["antigravity-fleet"]

