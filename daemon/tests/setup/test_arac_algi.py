"""v0.4 P2: `arac_algi.py` (Algıla + Yapılandır) ve `ORKESTRASYON.md` doğrulama testleri.

Gerçek PATH veya dış süreçlere bağlı değildir; sahte `which_fn`/`version_fn` ve `tmp_path` kullanılır.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from masa_daemon.setup import arac_algi as aa

REPO = Path(__file__).resolve().parents[3]


def _make_fake(installed: dict[str, tuple[str, str | None]]):
    def which_fn(tool: str) -> str | None:
        return installed[tool][0] if tool in installed else None

    def version_fn(path: Path) -> str | None:
        for _tool, (p, ver) in installed.items():
            if Path(p) == path:
                return ver
        return None

    return which_fn, version_fn


def test_hic_ai_cli_yoksa_cokmeden_bos_yetenekle_calisir(tmp_path: Path) -> None:
    which_fn, version_fn = _make_fake({"git": ("/bin/git", "2.47.0")})
    cap = aa.refresh_capabilities(tmp_path, which_fn=which_fn, version_fn=version_fn)

    assert cap["mode"] == "none"
    assert cap["degraded"] is True
    assert cap["installed_ai_clis"] == []
    assert cap["installed_tools"] == ["git"]
    assert cap["recommended_optional_skills"] == []
    for role in aa.ABSTRACT_ROLES:
        assert cap["roles"][role]["tool"] is None
        assert cap["roles"][role]["available"] is False
        assert cap["roles"][role]["fallback"] is True
    assert cap["roles"]["bulk-e0"]["max_sensitivity"] == "E1"
    assert cap["policies"]["git_policy"] == "local_commit_confirm_push"
    assert cap["policies"]["autonomy_mode"] == "semi_autonomous"

    saved = aa.read_capabilities(tmp_path)
    assert saved == cap
    assert aa.capabilities_file(tmp_path).is_file()


@pytest.mark.parametrize("sole_tool", ["claude", "codex", "agy", "gemini", "ollama"])
def test_tek_cli_kurulu_ortamda_tum_soyut_roller_o_araca_duser(sole_tool: str) -> None:
    which_fn, version_fn = _make_fake({sole_tool: (f"/bin/{sole_tool}", "1.2.3")})
    cap = aa.detect_capabilities(which_fn=which_fn, version_fn=version_fn)

    assert cap["mode"] == "single"
    assert cap["degraded"] is True
    for role in aa.ABSTRACT_ROLES:
        assert cap["roles"][role]["tool"] == sole_tool
        assert cap["roles"][role]["available"] is True
        assert cap["roles"][role]["fallback"] is True
    assert cap["roles"]["reviewer"]["independent_reviewer"] is False
    if sole_tool == "agy":
        assert cap["recommended_optional_skills"] == ["antigravity-fleet"]
    elif sole_tool == "codex":
        assert cap["recommended_optional_skills"] == ["codex-fleet"]
    else:
        assert cap["recommended_optional_skills"] == []


def test_coklu_cli_ortaminda_bagimsiz_reviewer_ve_yerel_bulk_e0() -> None:
    which_fn, version_fn = _make_fake({
        "claude": ("/bin/claude", "2.1.0"),
        "codex": ("/bin/codex", "0.50.0"),
        "agy": ("/bin/agy", "1.0.0"),
        "ollama": ("/bin/ollama", "0.6.0"),
        "git": ("/bin/git", "2.47.0"),
        "gh": ("/bin/gh", "2.60.0"),
    })
    cap = aa.detect_capabilities(which_fn=which_fn, version_fn=version_fn)

    assert cap["mode"] == "multi"
    assert cap["degraded"] is False
    assert cap["roles"]["builder"]["tool"] == "claude"
    assert cap["roles"]["reviewer"]["tool"] != cap["roles"]["builder"]["tool"]
    assert cap["roles"]["reviewer"]["independent_reviewer"] is True
    assert cap["roles"]["scout"]["tool"] == "agy"
    assert cap["roles"]["bulk-e0"]["tool"] == "ollama"
    assert cap["roles"]["bulk-e0"]["max_sensitivity"] == "E1"
    assert cap["recommended_optional_skills"] == ["antigravity-fleet", "codex-fleet"]


def test_surum_okunamayan_arac_yine_kurulu_sayilir() -> None:
    which_fn, version_fn = _make_fake({"claude": ("/bin/claude", None)})
    info = aa.detect_tool("claude", which_fn=which_fn, version_fn=version_fn)
    assert info["installed"] is True and info["version"] is None and info["path"] == str(Path("/bin/claude"))


def test_sir_ve_ortam_anahtari_capabilities_dosyasina_sizmaz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_secret = "sk-ant-" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ012345"
    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_secret)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "zYxWvUtSrQpOnMlKjIhGfEdCbA987654")
    which_fn, version_fn = _make_fake({"claude": ("/bin/claude", "2.1.0")})
    aa.refresh_capabilities(tmp_path, which_fn=which_fn, version_fn=version_fn)
    raw = aa.capabilities_file(tmp_path).read_text(encoding="utf-8")
    assert fake_secret not in raw and "OPENAI_API_KEY" not in raw and "ANTHROPIC_API_KEY" not in raw


def test_bozuk_veya_eksik_capabilities_json_none_doner(tmp_path: Path) -> None:
    assert aa.read_capabilities(tmp_path) is None
    p = aa.capabilities_file(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text("{bozuk", encoding="utf-8")
    assert aa.read_capabilities(tmp_path) is None
    p.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
    assert aa.read_capabilities(tmp_path) is None


def test_orkestrasyon_sablonu_iki_dilli_guvenli_varsayilan_ve_kapilardan_gecer() -> None:
    tools_dir = str(REPO / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import iz_kapisi as ik  # noqa: E402
    import yayin_hazirla as yh  # noqa: E402

    ork = REPO / "kurulum" / "vault-sablon" / "sistem" / "ORKESTRASYON.md"
    assert ork.is_file()
    text = ork.read_text(encoding="utf-8")
    assert "## TR —" in text and "## EN —" in text
    for role in aa.ABSTRACT_ROLES:
        assert f"`{role}`" in text
    assert "local_commit_confirm_push" in text
    assert "Yerel commit + kullanıcı onaylı push" in text
    assert "Local commit + approval-gated push" in text
    assert "sensitivity: E0" in text

    sahte = ik.Kimlik(adlar=("Işıl Çelik",), kullanicilar=("isilcelik99",), vault_adlari=("kasa-vault",), kaynak="test")
    iz, sirlar = yh.agac_kapi_denetle(REPO / "kurulum", kimlik=sahte, izin=None, lisans_istisnasi=False)
    assert iz.engelleyici == [] and sirlar == []
