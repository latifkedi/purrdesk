"""U5 Dilim 5: derle.kurulum_kaynagi_hazirla skill dışa aktarımı, paket.toml izin/bölge, manifest uyumu."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import derle  # noqa: E402
import iz_kapisi  # noqa: E402
import manifest as manifest_mod  # noqa: E402
import skill_disa_aktar as sda  # noqa: E402

SAHTE = iz_kapisi.Kimlik(adlar=("Işıl Çelik",), kullanicilar=("isilcelik99",), vault_adlari=("kasa-vault",), kaynak="test")
KIRLI = (
    "---\nname: capture-idea\ndescription: \"Fikri kaydeder (Işıl Çelik)\"\nlicense: private\n"
    "metadata:\n  sensitivity: E2\n---\n# capture-idea\n"
    "Kök: D:\\Us" + "ers\\isilcelik99\\kasa-vault\\inbox.md ve kimse" + "@firma.com\n"
)


@pytest.fixture(autouse=True)
def _sentetik_yerel_politika(tmp_path: Path, monkeypatch):
    """Gerçek git-dışı yerel politikaya bağımlılık yok: sentetik terimli politika ortamla verilir."""
    yol = tmp_path / "sentetik.local.toml"
    yol.write_text('[notr_degistir]\n"Sentetik Terim" = "terim-x"\n', encoding="utf-8")
    monkeypatch.setenv(sda.YEREL_ORTAM, str(yol))


def _depo(tmp_path: Path) -> Path:
    kok = tmp_path / "depo"
    for rel in derle.KURULUM_KLASORLERI:
        (kok / rel).mkdir(parents=True)
    (kok / "daemon" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (kok / "tools").mkdir()
    for ad in ("kurulum_adim.py", "masa_hook.py"):
        (kok / "tools" / ad).write_text("x = 1\n", encoding="utf-8")
    return kok


def _skills(tmp_path: Path) -> Path:
    s = tmp_path / "Kasa Dizini" / "skills"
    (s / "personal" / "capture-idea").mkdir(parents=True)
    (s / "personal" / "capture-idea" / "SKILL.md").write_text(KIRLI, encoding="utf-8", newline="\n")
    (s / "LOCK.json").write_text(json.dumps({"skills": {"capture-idea": {"source": "personal", "review_status": "approved"}}}), encoding="utf-8")
    return s


def test_skill_paketi_uygulamaya_girer_manifest_ve_iz_kapisi_temiz(tmp_path: Path):
    kok = _depo(tmp_path)
    uyg = derle.kurulum_kaynagi_hazirla(kok, tmp_path / "kaynak", kimlik=SAHTE, skills_kaynak=_skills(tmp_path))
    md = uyg / "paket" / "skills" / "kendi" / "capture-idea" / "SKILL.md"
    metin = md.read_text(encoding="utf-8")
    assert "isilcelik99" not in metin and "firma.com" not in metin and "sensitivity: E0" in metin
    assert (md.parent / "LICENSE").is_file() and (md.parent / "KAYNAK.md").is_file()
    assert [p.name for p in (uyg / "paket").iterdir()] == ["skills"]  # .tmp_/.eski_ artığı yok
    m = manifest_mod.manifest_oku(uyg / "manifest.json")
    assert "paket/skills/kendi/capture-idea/SKILL.md" in m["files"] and "paket" in m["managed_directories"]
    rapor = iz_kapisi.tara([uyg], kimlik=SAHTE, izin=iz_kapisi.izin_yukle(), istisnalar=iz_kapisi.istisna_yukle())
    assert rapor.engelleyici == []


def test_skill_kaynagi_yapilandirilmamissa_atlanir(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("MASA_SKILLS_KAYNAK", raising=False)
    uyg = derle.kurulum_kaynagi_hazirla(_depo(tmp_path), tmp_path / "kaynak", kimlik=SAHTE)
    assert not (uyg / "paket").exists()


def test_skill_kaynagi_verilmis_ama_yoksa_hata(tmp_path: Path):
    with pytest.raises(RuntimeError, match="skills kaynağı"):
        derle.kurulum_kaynagi_hazirla(_depo(tmp_path), tmp_path / "kaynak", kimlik=SAHTE, skills_kaynak=tmp_path / "yok")


def test_ortam_degiskeni_kaynagi_secer(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MASA_SKILLS_KAYNAK", str(_skills(tmp_path)))
    uyg = derle.kurulum_kaynagi_hazirla(_depo(tmp_path), tmp_path / "kaynak", kimlik=SAHTE)
    assert (uyg / "paket" / "skills" / "kendi" / "capture-idea" / "SKILL.md").is_file()


def test_dis_aktarim_hatasi_derlemeyi_durdurur(tmp_path: Path, monkeypatch):
    def patla(*a, **k):
        raise sda.SkillHatasi("iz kapısı engelledi")
    monkeypatch.setattr(sda, "disa_aktar", patla)
    with pytest.raises(RuntimeError, match="skill dışa aktarımı başarısız"):
        derle.kurulum_kaynagi_hazirla(_depo(tmp_path), tmp_path / "kaynak", kimlik=SAHTE, skills_kaynak=_skills(tmp_path))


def test_paket_toml_izin_ve_bolge_bildirimi():
    assert "paket/skills/*" in iz_kapisi.izin_yukle()
    assert "paket/skills/ucuncu/*" in iz_kapisi.bolge_yukle()
    assert "kendi" not in "".join(iz_kapisi.bolge_yukle())  # kendi skill'lerimiz sıkı bölgede kalır


def test_ucuncu_taraf_yazar_eposta_bilgi_duzeyine_iner_kimlik_engeller(tmp_path: Path):
    uyg = tmp_path / "uyg"
    (uyg / "paket" / "skills" / "ucuncu" / "x").mkdir(parents=True)
    (uyg / "paket" / "skills" / "kendi" / "y").mkdir(parents=True)
    (uyg / "paket" / "skills" / "ucuncu" / "x" / "LICENSE").write_text("Copyright yazar" + "@firma.com\n", encoding="utf-8")
    (uyg / "paket" / "skills" / "kendi" / "y" / "LICENSE").write_text("Copyright yazar" + "@firma.com\n", encoding="utf-8")
    r = iz_kapisi.tara([uyg], kimlik=SAHTE, izin=iz_kapisi.izin_yukle(), istisnalar=[])
    assert [b.dosya for b in r.engelleyici] == ["paket/skills/kendi/y/LICENSE"] and len(r.bilgiler) == 1
    (uyg / "paket" / "skills" / "ucuncu" / "x" / "LICENSE").write_text("Işıl Çelik\n", encoding="utf-8")
    assert any(b.dosya.endswith("ucuncu/x/LICENSE") for b in iz_kapisi.tara([uyg], kimlik=SAHTE, izin=iz_kapisi.izin_yukle()).engelleyici)


def test_v04_p2_paketlenen_tum_dosyalar_iz_ve_yayin_kapisindan_gecer(tmp_path: Path):
    """P2 kabul kanıtı: gerçek şablonlar + 15 MIT + 2 opsiyonel CLI skill + kısıtlı katalog iz_kapisi + yayin_hazirla temiz."""
    import yayin_hazirla as yh

    kimlik = iz_kapisi.Kimlik(adlar=("Zeynep Aksu",), kullanicilar=("zeynepaksu99",), vault_adlari=("kasa-vault",), kaynak="test")
    gercek_kok = Path(__file__).resolve().parents[2]
    s = tmp_path / "Sahte Vault" / "skills"
    pol = sda.politika_yukle(sda.VARSAYILAN_POLITIKA)
    lock: dict = {}
    for ad, sinif in pol["ad_sinif"].items():
        if sinif in ("paket", "opsiyonel"):
            d = s / "personal" / ad
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(
                f"---\nname: {ad}\ndescription: \"Zeynep Aksu için {ad}\"\nlicense: private\nmetadata:\n  sensitivity: E2\n---\n# {ad}\n",
                encoding="utf-8",
                newline="\n",
            )
            lock[ad] = {"source": "personal", "path": f"personal/{ad}", "review_status": "approved"}
    # Listede olmayan kişisel sınav skill'i + yasak kökler + kısıtlı 3. taraf
    for ad, yol, src, lic, durum in (
        ("ornek-calisma", "personal/ornek-calisma", "personal", None, "approved"),
        ("gizli-proje", "projects/X/gizli-proje", "personal", None, "approved"),
        ("karantina-s", "quarantine/karantina-s", "vendor", "MIT License\nPermission is hereby granted, free of charge\n", "approved"),
        ("engelli-s", "vendor/a/engelli-s", "vendor", "MIT License\nPermission is hereby granted, free of charge\n", "blocked"),
        ("kisitli-s", "vendor/a/kisitli-s", "vendor", "Unity Companion License (UCL)\n", "reviewed"),
        ("mit-ucuncu", "vendor/a/mit-ucuncu", "vendor", "MIT License\nPermission is hereby granted, free of charge\n", "reviewed"),
    ):
        d = s / yol
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {ad}\ndescription: {ad}\n---\n# {ad}\n", encoding="utf-8", newline="\n")
        if lic:
            (d / "LICENSE").write_text(lic, encoding="utf-8", newline="\n")
        lock[ad] = {"source": src, "path": yol, "review_status": durum}
    (s / "LOCK.json").write_text(json.dumps({"version": "1.0.0", "skills": lock}), encoding="utf-8")
    (s / "SOURCES.yaml").write_text(
        "sources:\n  - {id: personal, repository: local, trust: owner-authored}\n"
        "  - {id: vendor, repository: https://example.org/vendor, commit: deadbeef, trust: community}\n",
        encoding="utf-8",
    )

    uyg = derle.kurulum_kaynagi_hazirla(gercek_kok, tmp_path / "kaynak", kimlik=kimlik, skills_kaynak=s)
    assert (uyg / "kurulum" / "vault-sablon" / "sistem" / "ORKESTRASYON.md").is_file()
    assert (uyg / "daemon" / "src" / "masa_daemon" / "setup" / "arac_algi.py").is_file()
    ihracat = json.loads((uyg / "paket" / "skills" / "IHRACAT.json").read_text(encoding="utf-8"))
    katalog = json.loads((uyg / "paket" / "skills" / "katalog.json").read_text(encoding="utf-8"))
    assert ihracat["skills_count"] == 18  # 15 MIT genel + 2 opsiyonel CLI + 1 üçüncü taraf MIT
    assert set(katalog["skills"]) == {"kisitli-s"}
    for yasak in ("ornek-calisma", "gizli-proje", "karantina-s", "engelli-s"):
        assert yasak not in ihracat["skills"] and yasak not in katalog["skills"]

    iz, sirlar = yh.agac_kapi_denetle(
        uyg,
        kimlik=kimlik,
        izin=iz_kapisi.izin_yukle(),
        bolgeler=iz_kapisi.bolge_yukle(),
        lisans_istisnasi=False,
    )
    assert iz.engelleyici == [], iz.metin()
    assert sirlar == [], sirlar



def test_sertlestir_prod_derlemede_sentetik_politika_ortami_hata(tmp_path: Path, monkeypatch):
    """Bulgu 1: test bağlamı dışında (pytest/ikinci bayrak yok) MASA_SKILL_POLITIKA_YEREL kalıntısı derlemeyi durdurur."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv(sda.TEST_ORTAM, raising=False)
    with pytest.raises(RuntimeError, match=sda.YEREL_ORTAM):
        derle.kurulum_kaynagi_hazirla(_depo(tmp_path), tmp_path / "kaynak", kimlik=SAHTE, skills_kaynak=_skills(tmp_path))
    monkeypatch.setenv(sda.TEST_ORTAM, "1")  # açık ikinci bayrakla kabul
    uyg = derle.kurulum_kaynagi_hazirla(_depo(tmp_path / "b"), tmp_path / "kaynak2", kimlik=SAHTE, skills_kaynak=_skills(tmp_path / "b"))
    assert (uyg / "paket" / "skills" / "kendi" / "capture-idea" / "SKILL.md").is_file()
