"""U5 skill dışa aktarım testleri. Fikstürde yalnız SAHTE kimlik ve tmp_path kullanılır; gerçek vault'a dokunulmaz."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import iz_kapisi as ik  # noqa: E402
import skill_disa_aktar as sda  # noqa: E402

SAHTE = ik.Kimlik(adlar=("Işıl Çelik",), epostalar=("isil.celik" + "@ornekposta.org",), kullanicilar=("isilcelik99",),
                  vault_adlari=("kasa-vault",), yollar=("D:/Calisma/Kasa",), kaynak="test")
MIT = "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy of this software.\n"
APACHE = "                                 Apache License\n                           Version 2.0, January 2004\n"
CCSA = "Creative Commons Attribution-ShareAlike 4.0 International Public License\n"
Z = "2026-11-26T00:00:00Z"
POLITIKA = """
[lisans]
izinli = ["MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"]
kisitli = ["CC-BY-SA-4.0", "Unity-Companion"]
[sahip]
kaynaklar = ["personal"]
lisans = "MIT"
[dagitim]
varsayilan = "yok"
paket = ["kendi-skill", "mit-skill", "apache-skill", "ccsa-skill", "lisanssiz", "karantinali", "engelli", "bekleyen", "Foo", "foo", "kacak", "bagli", "buyuk"]
istege = ["katalog-skill"]
kisisel = ["gizli-skill"]
[notr_degistir]
"Proje Gizli" = "proje-a"
"""
KENDI_MD = (
    "---\nname: kendi-skill\ndescription: \"Işıl Çelik için; Proje Gizli oturumu\"\nlicense: private\n"
    "metadata:\n  author: Işıl Çelik\n  sensitivity: E2\n---\n# kendi-skill\n"
    "Kök: C:\\Us" + "ers\\isilcelik99\\Documents\\kasa-vault\\x ve D:/Calisma/Kasa/a. İletişim: isil.celik" + "@ornekposta.org\n"
)


def _yaz(yol: Path, veri: str | bytes) -> Path:
    yol.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(veri, str):
        yol.write_text(veri, encoding="utf-8", newline="\n")
    else:
        yol.write_bytes(veri)
    return yol


def _kayit(source: str, path: str | None, durum: str = "reviewed") -> dict:
    d = {"version": "1", "source": source, "sha256": "0" * 64, "review_status": durum}
    if path:
        d["path"] = path
    return d


def _skill(skills: Path, rel: str, ad: str, lisans: str | None = None, ek: dict | None = None) -> None:
    _yaz(skills / rel / "SKILL.md", f"---\nname: {ad}\ndescription: {ad} açıklaması\n---\n# {ad}\n")
    if lisans:
        _yaz(skills / rel / "LICENSE", lisans)
    for ad2, veri in (ek or {}).items():
        _yaz(skills / rel / ad2, veri)


@pytest.fixture
def vault(tmp_path: Path):
    """Türkçe + boşluklu yolda sahte skills kütüphanesi."""
    skills = tmp_path / "Çalışma Alanı" / "kasa vault" / "skills"
    lock: dict = {}
    _yaz(skills / "personal" / "kendi-skill" / "SKILL.md", KENDI_MD)
    _yaz(skills / "personal" / "kendi-skill" / "notlar.md", "Ek not: Işıl Çelik kasa-vault\n")
    lock["kendi-skill"] = _kayit("personal", None, "approved")
    _skill(skills, "vendor/x/mit-skill", "mit-skill", MIT)
    lock["mit-skill"] = _kayit("vendor", "vendor/x/mit-skill")
    _skill(skills, "vendor/x/apache-skill", "apache-skill", APACHE, {"NOTICE": "bildirim\n"})
    lock["apache-skill"] = _kayit("vendor", "skills/vendor/x/apache-skill")  # LOCK yolu "skills/" önekli de olabilir
    _skill(skills, "vendor/x/ccsa-skill", "ccsa-skill", CCSA)
    lock["ccsa-skill"] = _kayit("vendor", "vendor/x/ccsa-skill")
    _skill(skills, "vendor/x/katalog-skill", "katalog-skill", MIT)
    lock["katalog-skill"] = _kayit("vendor", "vendor/x/katalog-skill")
    _skill(skills, "vendor/x/lisanssiz", "lisanssiz")
    lock["lisanssiz"] = _kayit("vendor", "vendor/x/lisanssiz")
    _skill(skills, "quarantine/karantinali", "karantinali", MIT)
    lock["karantinali"] = _kayit("quarantine", "quarantine/karantinali")
    _skill(skills, "vendor/x/engelli", "engelli", MIT)
    lock["engelli"] = _kayit("vendor", "vendor/x/engelli", "blocked")
    _skill(skills, "vendor/x/bekleyen", "bekleyen", MIT)
    lock["bekleyen"] = _kayit("vendor", "vendor/x/bekleyen", "review-required")
    _skill(skills, "vendor/x/gizli-skill", "gizli-skill", MIT)
    lock["gizli-skill"] = _kayit("vendor", "vendor/x/gizli-skill")
    _yaz(skills / "LOCK.json", json.dumps({"version": "1.0.0", "skills": lock}))
    _yaz(skills / "SOURCES.yaml", "sources:\n  - {id: personal, repository: local, trust: owner-authored}\n"
         "  - {id: vendor, repository: https://example.org/vendor-repo, commit: abc123, trust: community, status: vendor (a, b)}\n")
    return skills


def _pol(tmp_path: Path, metin: str = POLITIKA) -> dict:
    return sda.politika_yukle(_yaz(tmp_path / "pol.toml", metin), yerel_katman=False)


def _calistir(vault: Path, tmp_path: Path, **kw):
    hedef = tmp_path / "cikti" / "skills"
    return hedef, sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z, **kw)


def _agac(kok: Path) -> dict[str, str]:
    return {p.relative_to(kok).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(kok.rglob("*")) if p.is_file()}


def test_lisans_kapisi_paket_katalog_ve_lisanssiz(vault, tmp_path):
    hedef, r = _calistir(vault, tmp_path)
    assert sorted(r.paket) == ["apache-skill", "kendi-skill", "mit-skill"]
    assert sorted(r.katalog) == ["ccsa-skill", "katalog-skill"]  # kısıtlı lisans + istege: yalnız bağlantı
    assert r.disarida["lisanssiz"] == "lisans-yok"
    assert not (hedef / "ucuncu" / "ccsa-skill").exists() and not (hedef / "ucuncu" / "katalog-skill").exists()
    assert (hedef / "ucuncu" / "apache-skill" / "NOTICE").is_file()


def test_guvensiz_durum_ve_siniflar_sifir(vault, tmp_path):
    hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["karantinali"].startswith("yol-yasak-kok")
    assert r.disarida["engelli"] == "durum:blocked" and r.disarida["bekleyen"] == "durum:review-required"
    assert r.disarida["gizli-skill"] == "dagitim:kisisel"
    cikti = {p.name.casefold() for p in hedef.rglob("*") if p.is_dir()}
    assert not cikti & {"karantinali", "engelli", "bekleyen", "gizli-skill", "lisanssiz"}


def test_karantina_yolu_durumu_onaylasa_da_reddedilir(vault, tmp_path):
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["karantinali"]["review_status"] = "approved"
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    _, r = _calistir(vault, tmp_path)
    assert "karantinali" not in r.paket and r.disarida["karantinali"].startswith("yol-yasak-kok")


def test_kisisel_skill_notrlestirme(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    md = (hedef / "kendi" / "kendi-skill" / "SKILL.md").read_text(encoding="utf-8")
    ek = (hedef / "kendi" / "kendi-skill" / "notlar.md").read_text(encoding="utf-8")
    for iz in ("Işıl", "Çelik", "isilcelik99", "kasa-vault", "ornekposta", "Calisma/Kasa", "Proje Gizli"):
        assert iz.lower() not in (md + ek).lower()
    assert "sensitivity: E0" in md and "license: MIT" in md and "license: private" not in md
    assert "${USER_HOME}" in md and "${VAULT_ROOT}" in md and "proje-a" in md and "<e-posta>" in md
    assert "Kullanıcı" in md and "Kullanıcı" in ek


def test_kaynak_vault_degismez(vault, tmp_path):
    once = _agac(vault)
    mtimes = {p: p.stat().st_mtime_ns for p in vault.rglob("*")}
    _calistir(vault, tmp_path)
    assert _agac(vault) == once
    assert {p: p.stat().st_mtime_ns for p in vault.rglob("*")} == mtimes
    assert "isilcelik99" in (vault / "personal" / "kendi-skill" / "SKILL.md").read_text(encoding="utf-8")


def test_u1_iz_kapisi_temiz_gecis(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    rapor = ik.tara([hedef], kimlik=SAHTE, izin=None, istisnalar=[], izin_denetle=False, bolgeler=["ucuncu/*"])
    assert rapor.engelleyici == [] and rapor.taranan > 5


def test_u1_iz_kapisi_fail_closed_eski_cikti_korunur(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    once = _agac(hedef)
    _yaz(vault / "vendor" / "x" / "mit-skill" / "ek.md", "yazar: Işıl Çelik\n")  # üçüncü taraf: nötrleştirilmez
    with pytest.raises(sda.SkillHatasi, match="iz kapısı"):
        sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert _agac(hedef) == once
    assert [p.name for p in hedef.parent.iterdir()] == ["skills"]  # .tmp_ / .eski_ artığı yok


def test_belge_tamamlama_license_ve_kaynak(vault, tmp_path):
    hedef, r = _calistir(vault, tmp_path)
    ihracat = json.loads((hedef / "IHRACAT.json").read_text(encoding="utf-8"))
    assert ihracat["skills_count"] == 3
    for ad in r.paket:
        klasor = hedef / ihracat["skills"][ad]["dizin"]
        assert (klasor / "LICENSE").read_text(encoding="utf-8").strip()
        kaynak = (klasor / "KAYNAK.md").read_text(encoding="utf-8")
        assert f"- Skill: {ad}" in kaynak and "- Lisans:" in kaynak and ihracat["skills"][ad]["sha256"] in kaynak
    assert "https://example.org/vendor-repo" in (hedef / "ucuncu" / "mit-skill" / "KAYNAK.md").read_text(encoding="utf-8")
    assert "Commit: abc123" in (hedef / "ucuncu" / "mit-skill" / "KAYNAK.md").read_text(encoding="utf-8")
    assert "MIT License" in (hedef / "kendi" / "kendi-skill" / "LICENSE").read_text(encoding="utf-8")


def test_katalog_json_butunlugu(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    kat = json.loads((hedef / "katalog.json").read_text(encoding="utf-8"))
    assert set(kat["skills"]) == {"ccsa-skill", "katalog-skill"}
    for g in kat["skills"].values():
        assert g["repository"] == "https://example.org/vendor-repo" and g["commit"] == "abc123"
        assert g["license"] and g["dagitim"] == "istege" and g["review_status"] in sda.IZINLI_DURUM
    assert kat["skills"]["ccsa-skill"]["license"] == "CC-BY-SA-4.0"


def test_atomik_kesinti_eski_paket_bozulmaz(vault, tmp_path, monkeypatch):
    hedef, _ = _calistir(vault, tmp_path)
    once = _agac(hedef)
    for p in hedef.rglob("*"):
        if p.is_file():
            os.chmod(p, stat.S_IREAD)  # salt-okunur eski çıktı
    gercek = sda._kopyala
    sayac = {"n": 0}

    def kesinti(*a, **k):
        sayac["n"] += 1
        if sayac["n"] == 2:
            raise KeyboardInterrupt("elektrik kesildi")
        return gercek(*a, **k)

    monkeypatch.setattr(sda, "_kopyala", kesinti)
    with pytest.raises(KeyboardInterrupt):
        sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert _agac(hedef) == once
    assert [p.name for p in hedef.parent.iterdir()] == ["skills"]
    monkeypatch.setattr(sda, "_kopyala", gercek)
    sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)  # salt-okunur eski çıktı yeniden aktarımda silinebilir
    assert _agac(hedef) == once


def test_yarida_kalan_eski_geri_konur(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    once = _agac(hedef)
    hedef.rename(hedef.parent / "skills.eski_deadbeef")  # yayın ortasında kesinti: hedef yok, eski duruyor
    eski_tmp = hedef.parent / "skills.tmp_cafe0000"
    eski_tmp.mkdir()
    gecmis = time.time() - sda.TMP_YASI_S - 60
    os.utime(eski_tmp, (gecmis, gecmis))  # yalnız eski tmp silinir (canlı süreç kilidi, DÜŞÜK-3)
    sda._yarida_kalanlari_topla(hedef)
    assert _agac(hedef) == once and [p.name for p in hedef.parent.iterdir()] == ["skills"]


def _baglanti(yol: Path, hedef: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(yol), str(hedef)], check=True, capture_output=True)


def test_junction_icerde_izlenmez_ve_kacis_reddedilir(vault, tmp_path):
    dis = tmp_path / "dis-gizli"
    _yaz(dis / "sir.txt", "izlenmemeli\n")
    _baglanti(vault / "vendor" / "x" / "mit-skill" / "kacis", dis)  # skill içindeki junction
    _skill(vault, "vendor/x/kacak", "kacak", MIT)
    _baglanti(vault / "vendor" / "y", dis)  # skill yolu üstünde junction: vault dışı
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["kacak"] = _kayit("vendor", "vendor/y")
    lock["skills"]["bagli"] = _kayit("vendor", "vendor/y/sir.txt/..")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    hedef, r = _calistir(vault, tmp_path)
    assert not (hedef / "ucuncu" / "mit-skill" / "kacis").exists() and "izlenmemeli" not in "".join(
        p.read_text(encoding="utf-8", errors="ignore") for p in hedef.rglob("*") if p.is_file())
    assert r.disarida["kacak"] == "bag-veya-kacis" and r.disarida["bagli"] in ("yol-gecersiz", "bag-veya-kacis")
    assert (dis / "sir.txt").is_file()  # junction'ın ucuna dokunulmadı


def test_ayni_ad_buyuk_kucuk_cakisma_ikisi_de_disarida(vault, tmp_path):
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    _skill(vault, "vendor/x/Foo", "Foo", MIT)
    _skill(vault, "vendor/x/foo2", "foo", MIT)
    lock["skills"]["Foo"] = _kayit("vendor", "vendor/x/Foo")
    lock["skills"]["foo"] = _kayit("vendor", "vendor/x/foo2")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["Foo"] == r.disarida["foo"] == "ayni-ad-cakismasi" and not (hedef / "ucuncu" / "foo").exists()


def test_gecersiz_skill_adi_yol_kacisi_reddedilir(vault, tmp_path):
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["..\\kacis"] = _kayit("vendor", "vendor/x/mit-skill")
    lock["skills"]["a/b"] = _kayit("vendor", "vendor/x/mit-skill")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["..\\kacis"] == r.disarida["a/b"] == "gecersiz-kayit-veya-ad"
    assert not (hedef.parent / "kacis").exists()


def test_devasa_dosya_ve_cevrimdisi_dosya(vault, tmp_path, monkeypatch):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "dev.bin", b"0" * (sda.MAKS_DOSYA + 1))
    _, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == "buyuk-dosya" and "mit-skill" not in r.paket
    (vault / "vendor" / "x" / "mit-skill" / "dev.bin").unlink()
    monkeypatch.setattr(sda, "CEVRIMDISI", stat.FILE_ATTRIBUTE_ARCHIVE)  # her dosya "yalnız çevrimiçi" görünür
    _, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == "cevrimdisi-dosya" and not r.paket


def test_gecersiz_dosya_adi_manifest_kuralina_takilir(vault, tmp_path):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "COM1.md", "x\n")  # Windows aygıt adı: manifest.yol_dogrula reddeder
    _, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"].startswith("gecersiz-dosya-yolu")


def test_lisans_tani_ornekleri():
    assert sda.lisans_tani(MIT) == "MIT" and sda.lisans_tani(APACHE) == "Apache-2.0"
    assert sda.lisans_tani("SPDX-License-Identifier: apache-2.0\n" + APACHE) == "Apache-2.0"
    assert sda.lisans_tani(CCSA) == "CC-BY-SA-4.0"
    assert sda.lisans_tani("Copyright (c) X. All rights reserved.") is None
    assert sda.lisans_tani(MIT + APACHE) is None  # çift lisans: belirsiz, fail-closed
    bsd = "Redistribution and use in source and binary forms, with or without modification, are permitted. Neither the name of X"
    assert sda.lisans_tani(bsd) == "BSD-3-Clause"


def test_ust_klasor_lisansi_kullanilir_ve_belirsiz_reddedilir(vault, tmp_path):
    _skill(vault, "vendor/y/alt-skill", "alt-skill")
    _yaz(vault / "vendor" / "y" / "LICENSE", MIT)
    _skill(vault, "vendor/z/cift", "cift", MIT + APACHE)
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["alt-skill"] = _kayit("vendor", "vendor/y/alt-skill")
    lock["skills"]["cift"] = _kayit("vendor", "vendor/z/cift")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    pol = POLITIKA.replace('istege = ["katalog-skill"]', 'istege = ["katalog-skill", "alt-skill", "cift"]')
    hedef = tmp_path / "c" / "skills"
    r = sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path, pol))
    assert "alt-skill" in r.katalog and r.disarida["cift"] == "lisans-belirsiz"


def test_politika_dogrulama(tmp_path):
    with pytest.raises(ValueError, match="birden çok sınıf"):
        _pol(tmp_path, '[dagitim]\npaket = ["a"]\nistege = ["A"]\n')
    with pytest.raises(ValueError, match="geçersiz dağıtım"):
        _pol(tmp_path, '[dagitim]\nvarsayilan = "hepsi"\n')
    assert sda.politika_yukle()["ad_sinif"]["start-project-session"] == "paket"  # depodaki gerçek politika yüklenir


def test_kaynak_coz_oncelik(tmp_path, monkeypatch):
    monkeypatch.delenv("MASA_SKILLS_KAYNAK", raising=False)
    assert sda.kaynak_coz(tmp_path) is None
    _yaz(tmp_path / "masa.toml", '[paths]\nvault_root = "kasa"\n')
    assert sda.kaynak_coz(tmp_path) == (tmp_path / "kasa").resolve() / "skills"
    monkeypatch.setenv("MASA_SKILLS_KAYNAK", str(tmp_path / "env"))
    assert sda.kaynak_coz(tmp_path) == tmp_path / "env"
    assert sda.kaynak_coz(tmp_path, tmp_path / "acik") == tmp_path / "acik"


def test_cli_ve_kaynak_yoksa_hata(vault, tmp_path, capsys, monkeypatch):
    pol = _yaz(tmp_path / "pol.toml", POLITIKA)
    monkeypatch.setenv(sda.YEREL_ORTAM, str(_yaz(tmp_path / "y.local.toml", '[notr_degistir]\n"Sentetik Terim" = "terim-x"\n')))
    hedef = tmp_path / "cli-cikti"
    assert sda.main(["--kaynak", str(vault), "--hedef", str(hedef), "--politika", str(pol)]) == 0
    assert sda.main(["--kaynak", str(tmp_path / "yok"), "--hedef", str(hedef)]) == 1


def test_notrlestir_kimlikte_olmayan_eposta_telefon_ve_yol():
    bos = ik.Kimlik(adlar=("Işıl Çelik",), kaynak="test")
    m = sda.notrlestir(
        "yaz: baska.kisi" + "@firma.com.tr, ok: ornek@example.org, tel 0532" + " 123 45 67, D:\\Us" + "ers\\Birisi\\x ve işıl çelik",
        bos,
    )
    assert "firma.com.tr" not in m and "ornek@example.org" not in m and "0532" not in m and "Birisi" not in m
    assert m.endswith(r"${USER_HOME}\x ve Kullanıcı") and "<e-posta>" in m


def test_ucuncu_taraf_eposta_iceren_skill_dislanir(vault, tmp_path):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "ek.md", "yazar: biri" + "@firma.com\n")
    _skill(vault, "vendor/x/lic-posta", "lic-posta", MIT + "contact a" + "@b.org\n")
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["lic-posta"] = _kayit("vendor", "vendor/x/lic-posta")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")
    pol = POLITIKA.replace('"buyuk"]', '"buyuk", "lic-posta"]')
    r = sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, politika=_pol(tmp_path, pol), zaman=Z)
    assert r.disarida["mit-skill"] == "eposta-iceriyor" and r.disarida["lic-posta"] == "eposta-iceriyor"


def test_vault_koku_tanimi_anlamli_kalir():
    m = sda.notrlestir("Kök: `${VAULT_ROOT}` = kasa-vault.", SAHTE)
    assert m == "Kök: `${VAULT_ROOT}` = <kasa klasörü>."


def test_v04_varsayilan_politika_15_paket_2_opsiyonel_ve_kisisel_iz_yok():
    p = sda.politika_yukle(sda.VARSAYILAN_POLITIKA, yerel_katman=False)
    paket = sorted(ad for ad, sinif in p["ad_sinif"].items() if sinif == "paket")
    opsiyonel = sorted(ad for ad, sinif in p["ad_sinif"].items() if sinif == "opsiyonel")
    assert len(paket) == 15
    assert opsiyonel == ["antigravity-fleet", "codex-fleet"]
    assert p["opsiyonel_arac"] == {"antigravity-fleet": "agy", "codex-fleet": "codex"}
    assert p["varsayilan"] == "yok"
    assert {"minimal", "yazilim", "web", "oyun"} <= set(p["profiller"])
    assert "ornek-calisma" not in p["ad_sinif"]  # listelenmeyen kişisel skill varsayılan "yok" ile dışarıda kalır
    ham = sda.VARSAYILAN_POLITIKA.read_text(encoding="utf-8").casefold()
    assert "notr_degistir" in ham and p["degistir"] == {}  # kişisel terimler yalnız git-dışı yerel dosyada


def test_v04_opsiyonel_cli_skill_ve_projects_fail_closed(vault, tmp_path):
    import yayin_hazirla as yh

    _yaz(vault / "personal" / "antigravity-fleet" / "SKILL.md",
         "---\nname: antigravity-fleet\ndescription: \"Işıl Çelik için tarama\"\nlicense: private\nmetadata:\n  sensitivity: E2\n---\n# antigravity-fleet\n")
    _yaz(vault / "personal" / "codex-fleet" / "SKILL.md",
         "---\nname: codex-fleet\ndescription: \"Codex çalıştır\"\nlicense: private\n---\nYol: jarvis-tools/codex ve http://127.0.0.1:3001\n")
    _yaz(vault / "personal" / "ornek-calisma" / "SKILL.md",
         "---\nname: ornek-calisma\ndescription: \"Kişisel sınav\"\nlicense: private\n---\n")
    _yaz(vault / "projects" / "P" / "ork" / "SKILL.md",
         "---\nname: ork\ndescription: \"Proje skill\"\nlicense: private\n---\n")
    lock = json.loads((vault / "LOCK.json").read_text(encoding="utf-8"))
    lock["skills"]["antigravity-fleet"] = _kayit("personal", "personal/antigravity-fleet", "approved")
    lock["skills"]["codex-fleet"] = _kayit("personal", "personal/codex-fleet", "approved")
    lock["skills"]["ornek-calisma"] = _kayit("personal", "personal/ornek-calisma", "approved")
    lock["skills"]["ork"] = _kayit("personal", "projects/P/ork", "approved")
    (vault / "LOCK.json").write_text(json.dumps(lock), encoding="utf-8")

    pol_metin = POLITIKA.replace(
        '"buyuk"]',
        '"buyuk", "ork"]',
    ).replace(
        'istege = ["katalog-skill"]',
        'opsiyonel = ["antigravity-fleet", "codex-fleet"]\nistege = ["katalog-skill"]',
    ) + '\n[opsiyonel_arac]\n"antigravity-fleet" = "agy"\n"codex-fleet" = "codex"\n[profiller]\nminimal = ["kendi-skill"]\n'
    hedef = tmp_path / "cikti-v04" / "skills"
    r = sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path, pol_metin), zaman=Z)
    assert sorted(r.opsiyonel) == ["antigravity-fleet", "codex-fleet"]
    assert r.disarida["ornek-calisma"] == "dagitim:yok"
    assert r.disarida["ork"] == "yol-yasak-kok:projects"
    assert (hedef / "opsiyonel" / "antigravity-fleet" / "LICENSE").is_file()
    codex_md = (hedef / "opsiyonel" / "codex-fleet" / "SKILL.md").read_text(encoding="utf-8")
    assert "jarvis-tools" not in codex_md and "127.0.0.1:3001" not in codex_md and "license: MIT" in codex_md
    ihracat = json.loads((hedef / "IHRACAT.json").read_text(encoding="utf-8"))
    assert ihracat["skills"]["antigravity-fleet"]["opsiyonel"] is True
    assert ihracat["skills"]["antigravity-fleet"]["gerekli_arac"] == "agy"
    assert ihracat["opsiyonel_arac"] == {"antigravity-fleet": "agy", "codex-fleet": "codex"}
    assert ihracat["profiller"] == {"minimal": ["kendi-skill"]}
    iz, sirlar = yh.agac_kapi_denetle(hedef, kimlik=SAHTE, bolgeler=["ucuncu/*"], lisans_istisnasi=False)
    assert iz.engelleyici == [] and sirlar == []


def test_v04_bozuk_veya_eksik_lock_ve_sources_fail_closed(vault, tmp_path):
    pol = _pol(tmp_path)
    # 1) Bozuk LOCK.json
    (vault / "LOCK.json").write_text("{bozuk json", encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="LOCK.json bozuk"):
        sda.disa_aktar(vault, tmp_path / "c1", kimlik=SAHTE, politika=pol, zaman=Z)
    (vault / "LOCK.json").write_text(json.dumps(["liste"]), encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="LOCK.json geçersiz"):
        sda.disa_aktar(vault, tmp_path / "c2", kimlik=SAHTE, politika=pol, zaman=Z)
    # 2) Bozuk SOURCES.yaml
    (vault / "LOCK.json").write_text(json.dumps({"skills": {"kendi-skill": _kayit("personal", None, "approved")}}), encoding="utf-8")
    (vault / "SOURCES.yaml").write_text("sources:\n  - {id: broken\n", encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="SOURCES.yaml bozuk"):
        sda.disa_aktar(vault, tmp_path / "c3", kimlik=SAHTE, politika=pol, zaman=Z)
    (vault / "SOURCES.yaml").write_text("rastgele icerik\n", encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="SOURCES.yaml bozuk"):
        sda.disa_aktar(vault, tmp_path / "c4", kimlik=SAHTE, politika=pol, zaman=Z)
    # 3) Eksik SOURCES.yaml: üçüncü taraf skill varsa fail-closed red
    (vault / "SOURCES.yaml").unlink()
    (vault / "LOCK.json").write_text(json.dumps({"skills": {"mit-skill": _kayit("vendor", "vendor/x/mit-skill")}}), encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="SOURCES.yaml eksik"):
        sda.disa_aktar(vault, tmp_path / "c5", kimlik=SAHTE, politika=pol, zaman=Z)
    # 4) Eksik SOURCES.yaml: sources_zorunlu=True iken sahip skill'de de red
    (vault / "LOCK.json").write_text(json.dumps({"skills": {"kendi-skill": _kayit("personal", None, "approved")}}), encoding="utf-8")
    with pytest.raises(sda.SkillHatasi, match="SOURCES.yaml yok"):
        sda.disa_aktar(vault, tmp_path / "c6", kimlik=SAHTE, politika=pol, zaman=Z, sources_zorunlu=True)


def test_v04_sir_iceren_skill_fail_closed_eski_cikti_korunur(vault, tmp_path):
    hedef, _ = _calistir(vault, tmp_path)
    once = _agac(hedef)
    tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    _yaz(vault / "personal" / "kendi-skill" / "ek.md", f"token: {tok}\n")
    with pytest.raises(sda.SkillHatasi, match="sır taraması"):
        sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert _agac(hedef) == once
    assert [p.name for p in hedef.parent.iterdir()] == ["skills"]


def test_v04_yerel_politika_overlay_notr_ve_dislama(tmp_path):
    ana = _yaz(tmp_path / "ana.toml", POLITIKA)
    yerel = _yaz(tmp_path / "yerel.toml", '[notr_degistir]\n"OzelProje" = "proje-x"\n[dagitim]\nkisisel = ["mit-skill"]\n')
    p = sda.politika_yukle(ana, yerel_yol=yerel)
    assert p["degistir"]["OzelProje"] == "proje-x"
    assert p["degistir"]["Proje Gizli"] == "proje-a"
    assert p["ad_sinif"]["mit-skill"] == "kisisel"



# ---------------------------------------------------------------- v04-P2 kapı: yerel politika fail-closed + kalan terim taraması

def test_kapi_yerel_politika_yok_hata(vault, tmp_path, monkeypatch):
    monkeypatch.delenv(sda.YEREL_ORTAM, raising=False)
    monkeypatch.setattr(sda, "YEREL_POLITIKA", tmp_path / "yok.local.toml")
    with pytest.raises(sda.SkillHatasi, match="skill_politika.local.toml"):
        sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, zaman=Z)
    assert not (tmp_path / "o" / "skills").exists()


def test_kapi_bos_tablo_hata(vault, tmp_path):
    bos = _pol(tmp_path, POLITIKA.replace('"Proje Gizli" = "proje-a"', ""))
    assert bos["degistir"] == {}
    with pytest.raises(sda.SkillHatasi, match="nötrleştirmesi yapılmadan"):
        sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, politika=bos, zaman=Z)


def test_kapi_ortamdaki_sentetik_politika_mutlu_yol(vault, tmp_path, monkeypatch):
    yerel = _yaz(tmp_path / "y.local.toml", '[notr_degistir]\n"Proje Gizli" = "proje-a"\n')
    monkeypatch.setenv(sda.YEREL_ORTAM, str(yerel))
    p = sda.politika_yukle()
    assert p["degistir"]["Proje Gizli"] == "proje-a" and not p.get("yerel_eksik")


def test_kapi_kalan_terim_paketi_dusurur(vault, tmp_path):
    # kendi skill'de nötrleştirilemeyen yer (dosya adı) terim taşırsa tüm paket düşer (fail-closed)
    _yaz(vault / "personal" / "kendi-skill" / "proje-gizli.md", "x\n")
    with pytest.raises(sda.SkillHatasi, match="çıktıda kaldı") as e:
        sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    assert "proje gizli" not in str(e.value).casefold() and "proje-gizli" not in str(e.value).casefold()
    assert not (tmp_path / "o" / "skills").exists()


def test_sertlestir_y2_ucuncu_taraf_terim_yalniz_o_skilli_disarida_birakir(vault, tmp_path):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "ek.md", "proje gizli burada\n")
    hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == "kisisel-terim"
    assert "kendi-skill" in r.paket and not (hedef / "ucuncu" / "mit-skill").exists()


def test_kapi_kalan_terim_turkce_ve_aksan_katlama(tmp_path):
    d = tmp_path / "paket"
    d.mkdir()
    (d / "a.md").write_text("Işıl ÇELİK ve PROJE\u0307 Gizli", encoding="utf-8")  # İ/ı + birleştirici nokta
    bulunan = sda.kalan_terimler(d, ["ışıl çelik", "Proje Gizli", "Yok Boyle"])
    assert set(bulunan) == {"ışıl çelik", "Proje Gizli"}
    (d / "a.md").write_text("temiz", encoding="utf-8")
    assert sda.kalan_terimler(d, ["ışıl çelik"]) == {}


# ---------------------------------------------------------------- v04 sertleştirme (Gemini denetim bulguları 1-5)

def test_sertlestir_1_ortam_yalniz_test_baglaminda(tmp_path, monkeypatch):
    yerel = _yaz(tmp_path / "y.local.toml", '[notr_degistir]\n"Proje Gizli" = "proje-a"\n')
    monkeypatch.setenv(sda.YEREL_ORTAM, str(yerel))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv(sda.TEST_ORTAM, raising=False)
    with pytest.raises(ValueError, match="yalnız test bağlamında"):
        sda.politika_yukle()
    monkeypatch.setenv(sda.TEST_ORTAM, "1")
    assert sda.politika_yukle()["degistir"]["Proje Gizli"] == "proje-a"


def test_sertlestir_1_ornek_politika_reddedilir(tmp_path, monkeypatch):
    ornek = _yaz(tmp_path / "skill_politika.local.toml.ORNEK", '[notr_degistir]\n"Proje Gizli" = "proje-a"\n')
    with pytest.raises(ValueError, match="örnek politika"):
        sda.politika_yukle(yerel_yol=ornek)
    monkeypatch.setenv(sda.YEREL_ORTAM, str(sda.VARSAYILAN_POLITIKA.parent / "skill_politika.local.toml.ornek"))
    with pytest.raises(ValueError, match="örnek politika"):
        sda.politika_yukle()


@pytest.mark.parametrize("anahtar", ["   ", "​", "​ ‍", " - _ . ", "́"])
def test_sertlestir_1_bos_gorunmez_anahtar_hata(tmp_path, anahtar):
    yerel = _yaz(tmp_path / "y.local.toml", f'[notr_degistir]\n"{anahtar}" = "x"\n"Proje Gizli" = "proje-a"\n')
    with pytest.raises(ValueError, match="boş/görünmez"):
        sda.politika_yukle(yerel_yol=yerel)


@pytest.mark.parametrize(("metin", "terim"), [
    ("Bu ÖrnekProje notudur.", "ÖrnekProje"),
    ("Bu Işıl notudur.", "Işıl"),
    ("Bu Şirket notudur.", "Şirket"),
    ("Bu İSTANBUL notudur.", "istanbul"),
    ("Bu istanbul notudur.", "İstanbul"),
    ("Bu " + __import__("unicodedata").normalize("NFD", "ÖrnekProje") + " notudur.", "ÖrnekProje"),
    ("Bu ÖRNEKPROJE notudur.", "örnekproje"),
])
def test_sertlestir_2_notrlestir_turkce_ve_aksan(metin, terim):
    k = ik.Kimlik(adlar=(), epostalar=(), kullanicilar=(), vault_adlari=(), yollar=(), kaynak="test")
    assert sda.notrlestir(metin, k, {terim: "notr-x"}) == "Bu notr-x notudur."


def test_sertlestir_2_notrlestir_ayirici_ve_sinir():
    k = ik.Kimlik(adlar=(), epostalar=(), kullanicilar=(), vault_adlari=(), yollar=(), kaynak="test")
    m = sda.notrlestir("a Proje-Gizli b proje_gizli c ProjeGizli d Proje\nGizli e Proje  Gizli.", k, {"Proje Gizli": "p-a"})
    assert m == "a p-a b p-a c p-a d p-a e p-a."
    assert sda.notrlestir("xProjeGizli ve μ x²", k, {"Proje Gizli": "p-a"}) == "xProjeGizli ve μ x²"  # kelime içi değişmez


def test_sertlestir_2_turkce_terimli_kendi_skill_paketlenir(vault, tmp_path):
    _yaz(vault / "personal" / "kendi-skill" / "ek.md", "ÖRNEKPROJE ve örnekproje ve Örnek-Servis burada\n")
    pol = _pol(tmp_path, POLITIKA + '"ÖrnekProje" = "proje-b"\n"Örnek Servis" = "servis-x"\n')
    hedef, _r = _calistir_pol(vault, tmp_path, pol)
    metin = (hedef / "kendi" / "kendi-skill" / "ek.md").read_text(encoding="utf-8")
    assert metin == "proje-b ve proje-b ve servis-x burada\n"


def _calistir_pol(vault, tmp_path, pol):
    hedef = tmp_path / "cikti" / "skills"
    return hedef, sda.disa_aktar(vault, hedef, kimlik=SAHTE, politika=pol, zaman=Z)


@pytest.mark.parametrize(("ad", "veri"), [
    ("url.md", "bkz [x](https://ornek.org/Proje%20Gizli) ve %C3%96rnekProje"),
    ("json.json", '{"a": "\\u00d6rnekProje", "b": "Proje\\u0020Gizli"}'),
    ("satir.md", "Proje\nGizli"),
    ("cift.md", "Proje  Gizli"),
    ("tire.md", "Proje-Gizli"),
    ("alt.md", "proje_gizli"),
    ("nokta.md", "proje.gizli"),
    ("hair.md", "Proje Gizli"),
    ("bitisik.md", "ProjeGizli"),
    ("u16le.dat", "ÖrnekProje".encode("utf-16-le")),
    ("u16be.dat", "Işıl ÖrnekProje".encode("utf-16-be")),
    ("u16bom.txt", "ÖrnekProje".encode("utf-16")),
    ("cp.txt", "Şirket ÖrnekProje".encode("cp1254")),
    ("arsiv.zip", b"PK\x03\x04hepsi"),
    ("imzali.dat", b"\x1f\x8b\x08\x00gz"),
])
def test_sertlestir_3_kalan_terimler_kapsam(tmp_path, ad, veri):
    d = tmp_path / "paket"
    _yaz(d / ad, veri)
    bulunan = sda.kalan_terimler(d, ["Proje Gizli", "ÖrnekProje"])
    assert bulunan, ad
    assert all(v == [ad] for v in bulunan.values())
    _yaz(d / ad, "temiz içerik")
    # arşiv uzantısı içerikten bağımsız her zaman bulunmuş sayılır (içi görülemez)
    assert bool(sda.kalan_terimler(d, ["Proje Gizli", "ÖrnekProje"])) is ad.endswith(".zip")


def test_sertlestir_3_base64_bilinen_sinir(tmp_path):
    d = tmp_path / "paket"
    _yaz(d / "b.md", "UHJvamUgR2l6bGk=")  # 'Proje Gizli' base64: kapsam dışı (docs/gelistirici/YAYIN.md bilinen sınır)
    assert sda.kalan_terimler(d, ["Proje Gizli"]) == {}


@pytest.mark.parametrize(("ad", "veri", "neden"), [
    ("ek.zip", b"PK\x03\x04icerik", "arsiv-dosyasi"),
    ("ek.7z", b"7z\xbc\xaf\x27\x1c", "arsiv-dosyasi"),
    ("ek.tar.gz", b"\x1f\x8b\x08\x00", "arsiv-dosyasi"),
    ("ek.rar", b"Rar!\x1a\x07\x00", "arsiv-dosyasi"),
    ("gizli.dat", b"PK\x03\x04uzantisi-yalan", "arsiv-dosyasi"),
    ("ham.bin", bytes(range(256)) * 4, "ikili-dosya"),
])
def test_sertlestir_3_arsiv_ve_cozulemeyen_ikili_skill_disarida(vault, tmp_path, ad, veri, neden):
    _yaz(vault / "vendor" / "x" / "mit-skill" / ad, veri)
    _hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == neden
    assert "mit-skill" not in r.paket


def test_sertlestir_3_izinli_ikili_ve_utf16_metin_paketlenir(vault, tmp_path):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "logo.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
    _yaz(vault / "vendor" / "x" / "mit-skill" / "not.xsd", "<xs:schema/> Işık".encode("utf-16"))
    hedef, r = _calistir(vault, tmp_path)
    assert "mit-skill" in r.paket
    assert (hedef / "ucuncu" / "mit-skill" / "logo.png").is_file() and (hedef / "ucuncu" / "mit-skill" / "not.xsd").is_file()


def test_sertlestir_4_hata_iletisi_yoldaki_terimi_maskeler(vault, tmp_path):
    _yaz(vault / "personal" / "kendi-skill" / "ProjeGizli-not.md", "zararsız\n")
    _yaz(vault / "personal" / "kendi-skill" / "proje gizli" / "a.md", "zararsız\n")
    _yaz(vault / "personal" / "kendi-skill" / "proje" / "gizli" / "b.md", "zararsız\n")
    with pytest.raises(sda.SkillHatasi, match="çıktıda kaldı") as e:
        sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, politika=_pol(tmp_path), zaman=Z)
    mesaj = str(e.value).casefold()
    assert "projegizli" not in mesaj and "proje gizli" not in mesaj and "proje/gizli" not in mesaj
    assert "kendi/kendi-skill/***" in mesaj


def test_sertlestir_y5_yol_maskele_slash_bolunmus():
    assert sda._yol_maskele("ucuncu/mit-skill/proje/gizli/a.md", ["Proje Gizli"]) == "***"
    assert sda._yol_maskele("ucuncu/mit-skill/a.md", ["Proje Gizli"]) == "ucuncu/mit-skill/a.md"


@pytest.mark.parametrize("terim", ["Ada", "Ege", "Ali", "Can", "Masa", "Bem"])
def test_sertlestir_y2_kisa_terim_yanlis_pozitif_yok(tmp_path, terim):
    d = tmp_path / "paket"
    _yaz(d / "a.md", "metadata adapter integer code generation valid normalize cancel cannot be made schema safety\n")
    assert sda.kalan_terimler(d, [terim]) == {}
    k = ik.Kimlik(adlar=(), epostalar=(), kullanicilar=(), vault_adlari=(), yollar=(), kaynak="test")
    metin = (d / "a.md").read_text(encoding="utf-8")
    assert sda.notrlestir(metin, k, {terim: "x"}) == metin
    _yaz(d / "b.md", f"merhaba {terim.upper()}, nasılsın\n")  # kelime olarak geçerse yakalanır
    assert sda.kalan_terimler(d, [terim]) == {terim: ["b.md"]}


@pytest.mark.parametrize("veri", ["Proje Gizli", "proje-gizli", "ProjeGizli", "PROJE_GIZLI", "proje.gizli"])
def test_sertlestir_y2_cok_parcali_terim_hala_yakalanir(tmp_path, veri):
    d = tmp_path / "paket"
    _yaz(d / "a.md", f"bkz {veri} notu\n")
    assert sda.kalan_terimler(d, ["Proje Gizli"]) == {"Proje Gizli": ["a.md"]}


@pytest.mark.parametrize(("ad", "veri"), [
    ("cift_url.md", "Proje%2520Gizli"),
    ("url_json.json", "Proje%20\\u0047izli"),
    ("slash.md", "bkz Proje/Gizli"),
    ("bzip.txt", b"BZh91AY&SY"),
])
def test_sertlestir_y5_ek_gorunumler(tmp_path, ad, veri):
    d = tmp_path / "paket"
    _yaz(d / ad, veri)
    if ad == "slash.md":  # '/' içerikte ayırıcı sayılmaz (yalnız yol); bilinçli sınır
        assert sda.kalan_terimler(d, ["Proje Gizli"]) == {}
    else:
        assert sda.kalan_terimler(d, ["Proje Gizli"]) == {"Proje Gizli": [ad]}


def _ooxml(uyeler: dict[str, bytes]) -> bytes:
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for ad, veri in uyeler.items():
            z.writestr(ad, veri)
    return b.getvalue()


TEMIZ_DOCX = {"[Content_Types].xml": b"<Types/>", "_rels/.rels": b"<Relationships/>",
              "word/document.xml": b"<w:document><w:t>Merhaba</w:t></w:document>", "word/media/a.png": b"\x89PNG"}


def test_sertlestir_y3_temiz_ooxml_paketlenir_terimli_ooxml_yakalanir(vault, tmp_path):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "sablon.docx", _ooxml(TEMIZ_DOCX))
    hedef, r = _calistir(vault, tmp_path)
    assert "mit-skill" in r.paket and (hedef / "ucuncu" / "mit-skill" / "sablon.docx").is_file()
    d = tmp_path / "p"
    _yaz(d / "s.docx", _ooxml({**TEMIZ_DOCX, "word/document.xml": b"<w:t>Proje</w:t><w:t> Gizli</w:t>"}))
    assert sda.kalan_terimler(d, ["Proje Gizli"]) == {"Proje Gizli": ["s.docx"]}


@pytest.mark.parametrize(("uyeler", "neden"), [
    ({**TEMIZ_DOCX, "word/vbaProject.bin": b"\xd0\xcf\x11\xe0"}, "ooxml-makro-veya-gomulu"),
    ({**TEMIZ_DOCX, "word/embeddings/ic.zip": b"PK\x03\x04"}, "ooxml-makro-veya-gomulu"),
    ({**TEMIZ_DOCX, "word/embeddings/ole.dat": b"\xd0\xcf\x11\xe0xx"}, "ooxml-makro-veya-gomulu"),
    ({**TEMIZ_DOCX, "../kacis.xml": b"<x/>"}, "ooxml-yol"),
    ({**TEMIZ_DOCX, **{f"d/{i}.xml": b"<x/>" for i in range(200)}}, "ooxml-cok-uye"),
    ({**TEMIZ_DOCX, "word/bomba.xml": b"<" + b"a" * (17 * 1024 * 1024) + b">"}, "ooxml-buyuk"),
])
def test_sertlestir_y3_ooxml_ihlali_skill_disarida(vault, tmp_path, uyeler, neden):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "sablon.docx", _ooxml(uyeler))
    _hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == neden


def _pdf(akis: bytes, suzgec: str = "/FlateDecode") -> bytes:
    return (b"%PDF-1.4\n1 0 obj\n<< /Length " + str(len(akis)).encode() + b" /Filter " + suzgec.encode()
            + b" >>\nstream\n" + akis + b"\nendstream\nendobj\n%%EOF\n")


def test_sertlestir_y3_pdf_flate_taranir_ve_paketlenir(vault, tmp_path):
    import zlib
    _yaz(vault / "vendor" / "x" / "mit-skill" / "vitrin.pdf", _pdf(zlib.compress(b"BT (Merhaba) Tj ET")))
    hedef, r = _calistir(vault, tmp_path)
    assert "mit-skill" in r.paket and (hedef / "ucuncu" / "mit-skill" / "vitrin.pdf").is_file()
    d = tmp_path / "p"
    _yaz(d / "a.pdf", _pdf(zlib.compress(b"BT (Proje Gizli) Tj ET")))
    assert sda.kalan_terimler(d, ["Proje Gizli"]) == {"Proje Gizli": ["a.pdf"]}


@pytest.mark.parametrize(("veri", "neden"), [
    (_pdf(b"bozuk-zlib-degil"), "pdf-akis-cozulemedi"),
    (_pdf(b"<414243>", "/ASCIIHexDecode"), "pdf-suzgec"),
])
def test_sertlestir_y3_pdf_cozulemezse_skill_disarida(vault, tmp_path, veri, neden):
    _yaz(vault / "vendor" / "x" / "mit-skill" / "vitrin.pdf", veri)
    _hedef, r = _calistir(vault, tmp_path)
    assert r.disarida["mit-skill"] == neden


def test_sertlestir_5_politika_verilince_de_yerel_katman_ve_eksik_denetimi(vault, tmp_path, monkeypatch):
    monkeypatch.delenv(sda.YEREL_ORTAM, raising=False)
    monkeypatch.setattr(sda, "YEREL_POLITIKA", tmp_path / "yok.local.toml")
    ana = _yaz(tmp_path / "ozel.toml", POLITIKA)
    p = sda.politika_yukle(ana)
    assert p.get("yerel_eksik") is True
    with pytest.raises(sda.SkillHatasi, match="skill_politika.local.toml"):
        sda.disa_aktar(vault, tmp_path / "o" / "skills", kimlik=SAHTE, politika=p, zaman=Z)
    yerel = _yaz(tmp_path / "gercek.local.toml", '[notr_degistir]\n"OzelTerim" = "terim-z"\n')
    monkeypatch.setattr(sda, "YEREL_POLITIKA", yerel)
    p2 = sda.politika_yukle(ana)
    assert not p2.get("yerel_eksik") and p2["degistir"]["OzelTerim"] == "terim-z" and p2["degistir"]["Proje Gizli"] == "proje-a"
    # CLI --politika yolu da aynı katmanı uygular
    monkeypatch.setattr(sda, "YEREL_POLITIKA", tmp_path / "yok.local.toml")
    assert sda.main(["--kaynak", str(vault), "--hedef", str(tmp_path / "cli" / "skills"), "--politika", str(ana)]) == 1
    assert not (tmp_path / "cli" / "skills").exists()
