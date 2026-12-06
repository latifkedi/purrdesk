"""U6 entegrasyon: kaldir.adim_skills + kurulum_adim.skills_adimi. Yalnız sahte ev dizini (test_kaldir.ortam)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import kaldir  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import skill_bagla as sb  # noqa: E402
from test_kaldir import ortam  # noqa: E402,F401  (fixture)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junction yalnız Windows")


def _skill(kok: Path, alt: str, ad: str) -> Path:
    d = kok / "paket" / "skills" / alt / ad
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {ad}\n---\n", encoding="utf-8")
    return d


def _hazirla(o):
    ev, kok = o["ev"], o["kok"]
    a = _skill(kok, "kendi", "capture-idea")
    b = _skill(kok, "ucuncu", "harici")
    (ev / ".agents").mkdir()
    (ev / ".claude").mkdir()
    ben = ev / ".claude" / "skills" / "benim"
    ben.mkdir(parents=True)
    (ben / "SKILL.md").write_text("k", encoding="utf-8")
    return a, b, ben


def test_skills_adimi_durum_kaydi_ve_baglar(ortam):
    o = ortam
    _hazirla(o)
    yol = ka.durum_yolu(o["kok"])
    assert ka.skills_adimi(yol, o["kok"], "0.1.0", o["ev"]) == "tamam"
    assert ka.oku(yol)["adimlar"]["skills"]["durum"] == "tamam"
    for h in (o["ev"] / ".claude", o["ev"] / ".claude-hesap2", o["ev"] / ".agents"):
        assert (h / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert ka.skills_adimi(yol, o["kok"], "0.1.0", o["ev"]) == "tamam"  # tekrar/güncelleme


def test_kaldir_adim_skills_yalniz_masa_baglarini_siler(ortam):
    o = ortam
    a, b, ben = _hazirla(o)
    sb.bagla_tum(o["kok"], o["ev"])
    c = kaldir.Baglam(o["kok"], False, True, False)
    kaldir.adim_skills(c)
    assert c.uyari == 0
    assert (a / "SKILL.md").is_file() and (b / "SKILL.md").is_file()  # junction hedefi sağlam
    assert (ben / "SKILL.md").read_text(encoding="utf-8") == "k"
    assert (o["ev"] / ".claude" / "skills").is_dir() and (o["ev"] / ".agents" / "skills").is_dir()
    for h in (".claude", ".claude-hesap2", ".agents"):
        assert not (o["ev"] / h / "skills" / "capture-idea").exists()


def test_kaldir_kuru_denemede_hicbir_sey_silinmez(ortam):
    o = ortam
    _hazirla(o)
    sb.bagla_tum(o["kok"], o["ev"])
    c = kaldir.Baglam(o["kok"], True, True, False)
    kaldir.adim_skills(c)
    assert (o["ev"] / ".claude" / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert any("skill bağı kaldır" in s for s in c.satirlar)


def test_kaldir_tam_akis_kopya_modunda(ortam, monkeypatch):
    o = ortam
    _, _, ben = _hazirla(o)

    def _fat(*_a):
        raise OSError("FAT32")

    monkeypatch.setattr(sb, "_junction_olustur", _fat)
    sb.bagla_tum(o["kok"], o["ev"])
    assert (o["ev"] / ".agents" / "skills" / "harici" / sb.ISARET).is_file()
    assert kaldir.calistir(o["kok"], sessiz=True) in (0, 3)
    assert not (o["ev"] / ".agents" / "skills" / "harici").exists()
    assert (ben / "SKILL.md").is_file()
