"""U5 bağımsız denetim 2 DÜŞÜK bulguları için regresyon testleri. Yalnız SAHTE kimlik."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import iz_kapisi as ik  # noqa: E402
import skill_disa_aktar as sda  # noqa: E402

SAHTE = ik.Kimlik(adlar=("Işıl Çelik",), epostalar=("isil.celik" + "@ornekposta.org",), kullanicilar=("isilcelik99",),
                  vault_adlari=("kasa-vault",), yollar=("D:/Calisma/Kasa",), kaynak="test")
MIT = "Permission is hereby granted, free of charge, to any person obtaining a copy of this software.\n"


def test_birlesik_aksan_kacmaz():
    assert ik.katla(ik.temizle("isilcelik" + "l\u0301")).startswith("isilcelik")  # aksan atılır, harf kalır
    assert ik.temizle("Kasa" + "ĺ") == "Kasal"
    cikti = sda.notrlestir("merhaba isilcelik99\u0301 selam", SAHTE)
    assert "isilcelik99" not in ik.temizle(cikti).lower()


def test_turkce_harfler_bozulmaz():
    for m in ("çğıİöşü ÇĞİÖŞÜ", "İstanbul Ağrı şeker çay", "i\u0307 s\u0327 c\u0327 g\u0306 o\u0308 u\u0308"):
        assert sda.notrlestir(m, SAHTE) == m
    assert ik.katla(ik.temizle("İstanbul Ağrı şeker çay")) == "istanbul agri seker cay"
    assert ik.katla(ik.temizle("i\u0307 s\u0327 c\u0327 g\u0306 o\u0308 u\u0308")) == "i s c g o u"
    # Türkçe yazımlı kimlik hâlâ yakalanır (Işıl Çelik -> isil celik)
    assert "elik" not in sda.notrlestir("yazar: Işıl Çelik burada", SAHTE)


def test_meşru_unicode_korunur_iz_nötrlenir():
    metin = "x² μs ™ ½ — … Привет مُحَمَّد ❤️ isilcelik99 burada"
    cikti = sda.notrlestir(metin, SAHTE)
    assert cikti == metin.replace("isilcelik99", "kullanici")


def test_gizli_karakterli_iz_yalniz_eslesen_yerde_degisir():
    cikti = sda.notrlestir("μs: isil\u200bcelik99 ve x²", SAHTE)
    assert cikti == "μs: kullanici ve x²"


def test_epostada_ve_kullanici_yolunda_unicode_korunur():
    cikti = sda.notrlestir("α C:/Us" + "ers/biri/x β a" + "@b.com γ", SAHTE)
    assert cikti == "α ${USER_HOME}/x β <e-posta> γ"


def test_kisitli_lisans_notlari_fail_closed():
    for ek in ("for personal use only", "for educational purposes only", "for research use only", "Proprietary and confidential",
               "Licensed MIT or GPL-2.0", "MIT or under GPL-2.0 at your option", "forbidden to share", "or GPL"):
        assert sda.lisans_tani(MIT + ek + "\n") is None, ek
        assert sda.lisans_tani("Apache License\nVersion 2.0, January 2004\n" + ek) is None, ek
    assert sda.lisans_tani(MIT) == "MIT"


def test_eski_isc_ve_unlicense_taninir():
    isc = "Permission to use, copy, modify, and distribute this software for any purpose with or without fee is hereby granted."
    assert sda.lisans_tani(isc) == "ISC"
    unl = "This is free and unencumbered software released into the public domain.\nAnyone is free to copy, modify, publish."
    assert sda.lisans_tani(unl) == "Unlicense"
    assert "Unlicense" in sda.politika_yukle()["izinli"]


def test_kaynakta_ornek_ad_sahte():
    kok = Path(__file__).resolve().parents[1]
    assert "ali-veli" in (kok / "iz_kapisi.py").read_text(encoding="utf-8")
    assert "Karar 24.11" in (kok / "skill_politika.toml").read_text(encoding="utf-8")


def test_derle_kullanim_satirinda_skills_yok():
    assert "--skills-yok" in (Path(__file__).resolve().parents[1] / "derle.py").read_text(encoding="utf-8").split('"""')[1]
