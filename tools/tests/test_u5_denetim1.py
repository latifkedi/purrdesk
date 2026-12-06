"""U5 bağımsız denetim 1 düzeltmeleri (O1, O2, DÜŞÜK-1/2/3/4) için regresyon testleri. Yalnız SAHTE kimlik ve tmp_path."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import derle  # noqa: E402
import iz_kapisi as ik  # noqa: E402
import skill_disa_aktar as sda  # noqa: E402

SAHTE = ik.Kimlik(adlar=("Işıl Çelik",), epostalar=("isil.celik" + "@ornekposta.org",), kullanicilar=("isilcelik99",),
                  vault_adlari=("kasa-vault",), yollar=("D:/Calisma/Kasa",), kaynak="test")
MIT = "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy of this software.\n"
APACHE = "                                 Apache License\n                           Version 2.0, January 2004\n"
UNITY = "Unity Companion License (UCL)\n"
Z = "2026-11-26T00:00:00Z"
POLITIKA = """
[lisans]
izinli = ["MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"]
kisitli = ["Unity-Companion", "CC-BY-SA-4.0"]
[sahip]
kaynaklar = ["personal"]
lisans = "MIT"
[dagitim]
varsayilan = "yok"
[kaynak_varsayilan]
vendor = "paket"
[notr_degistir]
"Sentetik Terim" = "terim-x"
"""


def _yaz(yol: Path, veri: str) -> Path:
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text(veri, encoding="utf-8", newline="\n")
    return yol


def _kurgu(tmp_path: Path, skilller: dict[str, str | None]) -> Path:
    skills = tmp_path / "vault" / "skills"
    lock = {}
    for ad, lisans in skilller.items():
        _yaz(skills / "vendor" / "x" / ad / "SKILL.md", f"---\nname: {ad}\ndescription: {ad}\n---\n# {ad}\n")
        if lisans:
            _yaz(skills / "vendor" / "x" / ad / "LICENSE", lisans)
        lock[ad] = {"version": "1", "source": "vendor", "path": f"vendor/x/{ad}", "sha256": "0" * 64, "review_status": "reviewed"}
    _yaz(skills / "LOCK.json", json.dumps({"version": "1.0.0", "skills": lock}))
    _yaz(skills / "SOURCES.yaml", "sources:\n  - {id: vendor, repository: https://example.org/r, commit: abc123, trust: community}\n")
    return skills


def _pol(tmp_path: Path, metin: str = POLITIKA) -> dict:
    return sda.politika_yukle(_yaz(tmp_path / "pol.toml", metin), yerel_katman=False)


# ------------------------------------------------------------------ O1

def test_o1_varsayilan_politika_ucuncu_tarafi_pakete_alir():
    p = sda.politika_yukle()
    assert p["kaynak_sinif"]["vendor"] == "paket" and p["kaynak_sinif"]["curated"] == "paket"


def test_o1_izinli_ucuncu_paket_kisitli_katalog_belirsiz_disarida(tmp_path):
    skills = _kurgu(tmp_path, {"mit-s": MIT, "apache-s": APACHE, "unity-s": UNITY, "lisanssiz": None})
    hedef = tmp_path / "cikti" / "skills"
    r = sda.disa_aktar(skills, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert sorted(r.paket) == ["apache-s", "mit-s"] and r.katalog == ["unity-s"]
    assert r.disarida == {"lisanssiz": "lisans-yok"}
    for ad in ("mit-s", "apache-s"):
        for dosya in ("LICENSE", "KAYNAK.md", "SKILL.md"):
            assert (hedef / "ucuncu" / ad / dosya).is_file()
    assert not (hedef / "ucuncu" / "unity-s").exists()
    kapi = ik.tara([hedef], kimlik=SAHTE, izin=None, istisnalar=[], izin_denetle=False, bolgeler=["ucuncu/*"])
    assert kapi.temiz


def test_o1_kisitli_metinli_mit_pakete_girmez(tmp_path):
    kotu = MIT.replace("a copy of this software.", "a copy of this software for NON-COMMERCIAL USE ONLY.")
    skills = _kurgu(tmp_path, {"kotu": kotu, "iyi": MIT})
    r = sda.disa_aktar(skills, tmp_path / "o" / "skills", kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert r.paket == ["iyi"] and r.disarida == {"kotu": "lisans-belirsiz"}


# ------------------------------------------------------------------ O2

@pytest.mark.parametrize("metin", [
    MIT + "Redistribution prohibited.\n",
    MIT.replace("to any person", "only to employees of ACME, to any person") + "All rights reserved.\n",
    MIT.replace("to any person obtaining", "to any person (no redistribution) obtaining"),
    MIT + "NOT be redistributed or sold.\n",
    APACHE + "Commons Clause License Condition v1.0\n",
    "Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International\n",
    MIT + "Licensed under MIT or GPL-3.0, at your option.\n",
    MIT + "SPDX-License-Identifier: MIT OR GPL-3.0-only\n",
    "SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception\n",
    "Server Side Public License\nVersion 1, October 16, 2018\n",
    "Business Source License 1.1\n" + MIT,
    "Elastic License 2.0\n",
])
def test_o2_kisitli_ya_da_cift_lisans_izinli_sayilmaz(metin):
    assert sda.lisans_tani(metin) is None


@pytest.mark.parametrize("metin, beklenen", [
    (MIT, "MIT"), (APACHE, "Apache-2.0"), (UNITY, "Unity-Companion"),
    ("// SPDX-License-Identifier: MIT\n", "MIT"),
    ("SPDX-License-Identifier: MIT OR Apache-2.0\n", "Apache-2.0"),
    ("# SPDX-License-Identifier: (MIT AND ISC)\n", "ISC"),
])
def test_o2_standart_lisanslar_taninir(metin, beklenen):
    assert sda.lisans_tani(metin) == beklenen


def test_o2_spdx_ifadeleri():
    assert sda.spdx_coz("mit") == "MIT"
    assert sda.spdx_coz("MIT OR GPL-3.0-only") is None
    assert sda.spdx_coz("Apache-2.0 WITH LLVM-exception") is None
    assert sda.spdx_coz("(MIT OR Apache-2.0)") == "Apache-2.0"
    assert sda.spdx_coz("") is None


def test_o2_sources_yaml_lisansi_da_ifade_denetlenir(tmp_path):
    skills = _kurgu(tmp_path, {"s": None})
    _yaz(skills / "SOURCES.yaml", "sources:\n  - {id: vendor, repository: https://example.org/r, license: MIT OR GPL-3.0-only}\n")
    r = sda.disa_aktar(skills, tmp_path / "o" / "skills", kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert r.disarida == {"s": "lisans-belirsiz"}


# ------------------------------------------------------------------ DÜŞÜK-1 nötrleştirme atlatma

@pytest.mark.parametrize("metin", [
    "kullanıcı isil\u200bcelik99 burada",           # sıfır genişlikli
    "kullanıcı \u0456silcelik99 burada",           # Kiril і
    "yol kasa\u2011vault\\x",                       # U+2011
    "ad isil celik 99 ve I S I L C E L I K 9 9",    # aralıklı
    "ad isil-celik-99",
    "ad Işıl\u200dÇelik",
])
def test_dusuk1_gizli_karakter_ve_aralikli_ad_notrlenir(metin):
    m = sda.notrlestir(metin, SAHTE)
    kalan = ik.katla(ik.temizle(m)).replace(" ", "")
    assert "isilcelik" not in kalan and "kasa-vault" not in kalan


def test_dusuk1_iz_kapisi_gizli_karakteri_yakalar(tmp_path):
    for i, icerik in enumerate(("isil\u200bcelik99", "\u0456silcelik99", "kasa\u2011vault", "i s i l c e l i k 9 9")):
        d = tmp_path / f"k{i}"
        _yaz(d / "a.md", f"merhaba {icerik} dünya\n")
        assert ik.tara([d], kimlik=SAHTE, izin=None, istisnalar=[], izin_denetle=False).engelleyici, icerik


def test_dusuk1_masum_metin_yanlis_pozitif_vermez(tmp_path):
    _yaz(tmp_path / "a.md", "Merhaba dünya, kasa ve vault ayrı sözcükler; sağlam bir kapı, gun isigi.\n")
    assert ik.tara([tmp_path], kimlik=SAHTE, izin=None, istisnalar=[], izin_denetle=False).temiz


# ------------------------------------------------------------------ DÜŞÜK-2 derle uyarısı

def _depo(tmp_path: Path) -> Path:
    kok = tmp_path / "depo"
    for rel in derle.KURULUM_KLASORLERI:
        (kok / rel).mkdir(parents=True)
    (kok / "daemon" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (kok / "tools").mkdir()
    for ad in ("kurulum_adim.py", "masa_hook.py"):
        (kok / "tools" / ad).write_text("x = 1\n", encoding="utf-8")
    return kok


def test_dusuk2_kurulumda_skills_kaynagi_yoksa_hata(tmp_path, monkeypatch):
    monkeypatch.delenv("MASA_SKILLS_KAYNAK", raising=False)
    kok = _depo(tmp_path)
    with pytest.raises(RuntimeError, match="--skills-yok"):
        derle.kurulum_kaynagi_hazirla(kok, tmp_path / "kaynak", kimlik=SAHTE, skills_zorunlu=True)


def test_dusuk2_skills_yok_ve_varsayilan_uyarir(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MASA_SKILLS_KAYNAK", raising=False)
    kok = _depo(tmp_path)
    derle.kurulum_kaynagi_hazirla(kok, tmp_path / "kaynak", kimlik=SAHTE)
    assert "UYARI" in capsys.readouterr().err


# ------------------------------------------------------------------ DÜŞÜK-3 tmp kilidi

def test_dusuk3_genc_tmp_silinmez_eski_tmp_silinir(tmp_path):
    hedef = tmp_path / "cikti" / "skills"
    hedef.mkdir(parents=True)
    genc, eski = hedef.parent / "skills.tmp_aaaa0000", hedef.parent / "skills.tmp_bbbb0000"
    genc.mkdir()
    eski.mkdir()
    gecmis = time.time() - sda.TMP_YASI_S - 60
    os.utime(eski, (gecmis, gecmis))
    sda._yarida_kalanlari_topla(hedef)
    assert genc.exists() and not eski.exists()


# ------------------------------------------------------------------ DÜŞÜK-4 asılı yollar

def test_dusuk4_jarvis_skills_yollari_notrlenir():
    m = sda.notrlestir("Kök. Kurallar: `jarvis-skills/POLICIES.md`, `AGENTS.md`.\n"
                       "python \"${VAULT_ROOT}/jarvis-skills/scripts/link_project_skills.py\" --bagla x\n", SAHTE)
    assert "jarvis" not in m and "POLICIES" not in m
    assert "Kurallar: `AGENTS.md`." in m and "${VAULT_ROOT}/skills/scripts/link_project_skills.py" in m
