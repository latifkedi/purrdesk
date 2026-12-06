"""U2 Dilim 3 testleri: yarıda kesilme kütüğü (guncelleme.json), --onar rollforward/rollback, idempotentlik."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import guncelle  # noqa: E402
import guncelle_kutuk as gk  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def _paket_hazirla(kok: Path, surum: str, dosyalar: dict[str, str | bytes]) -> dict:
    for rel, icerik in dosyalar.items():
        _yaz(kok, rel, icerik)
    m = mf.manifest_uret(kok, surum=surum)
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)
    _yaz(kok, ".masa-kurulum", f"masa {surum}\n")  # kurulum işareti (guncelle.py işaretsiz hedefi reddeder)
    return m


def _sqlite_olustur(db_yolu: Path) -> None:
    db_yolu.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(db_yolu))
    c.execute("CREATE TABLE notlar (id INTEGER PRIMARY KEY, metin TEXT)")
    c.execute("INSERT INTO notlar VALUES (1, 'kesintide korunacak')")
    c.commit()
    c.close()


def test_kabul_yarida_yapay_hata_ile_kesilen_guncelleme_onar_ile_tamamlanir(tmp_path: Path):
    """Kabul ölçütü: güncelleme ortasında yapay hata ile kesilir → --onar veri kaybı olmadan tamamlar ve idempotenttir."""
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "paket_v2"

    _paket_hazirla(
        hedef,
        "0.1.0",
        {
            "daemon/src/a.py": "v1_a\n",
            "daemon/src/b.py": "v1_b\n",
            "daemon/src/c.py": "v1_c\n",
            "daemon/src/artik.py": "silinmeli\n",
        },
    )
    _sqlite_olustur(hedef / "data" / "masa.db")
    _yaz(hedef, "masa.local.toml", 'vault_root = "D:/V"\n')
    _yaz(hedef, "tools/benim.py", "# ozel\n")

    korunan = {
        rel: mf.sha256_dosya(hedef / rel)
        for rel in ("data/masa.db", "masa.local.toml", "tools/benim.py")
    }

    m2 = _paket_hazirla(
        v2,
        "0.2.0",
        {
            "daemon/src/a.py": "v2_a\n",
            "daemon/src/b.py": "v2_b\n",
            "daemon/src/c.py": "v2_c\n",
            "daemon/src/d.py": "v2_d\n",
        },
    )

    sayac = {"n": 0}

    def kes(_rel: str) -> None:
        sayac["n"] += 1
        if sayac["n"] == 2:
            raise RuntimeError("yapay elektrik kesintisi")

    with pytest.raises(RuntimeError, match="yapay elektrik kesintisi"):
        guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0, dosya_kancasi=kes)

    # Kesinti kütüğü yarım durumda kaydedilmiş, artık dosya henüz silinmemiş olmalı
    kutuk = gk.kutuk_oku(hedef)
    assert kutuk is not None and gk.yarim_kalmis_mi(kutuk)
    assert kutuk["durum"] == gk.ASAMA_HATA
    assert (hedef / "daemon/src/artik.py").exists()
    # Artık geçici .yeni_ dosyası simüle et
    _yaz(hedef, "daemon/src/b.py.yeni_20260101T000000Z_abcdef12", "yarim")

    # --onar ile tamamla (CLI üzerinden)
    assert guncelle.main(["--hedef", str(hedef), "--onar", "--zorla"]) == 0

    # Tüm v2 dosyaları doğru SHA'da, yetim silinmiş, geçici dosya temiz, kullanıcı verisi sağlam
    for rel, meta in m2["files"].items():
        assert mf.sha256_dosya(hedef / rel) == meta["sha256"], rel
    assert not (hedef / "daemon/src/artik.py").exists()
    assert not (hedef / "daemon/src/b.py.yeni_20260101T000000Z_abcdef12").exists()
    for rel, sha in korunan.items():
        assert mf.sha256_dosya(hedef / rel) == sha
    # Yarım dosyalar yanlışlıkla kullanıcı değişikliği (.yedek) sayılmamalı
    assert not list((hedef / "daemon/src").glob("*.yedek"))
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_TAMAM
    assert ka.oku(ka.durum_yolu(hedef))["adimlar"]["dosyalar"]["parmak_izi"] == "0.2.0"

    # İdempotent: --onar ikinci kez çağrıldığında hata vermez, hiçbir şeyi bozmaz
    s2 = guncelle.onar(hedef, zorla=True, ek_bos_alan=0)
    assert s2.onarildi is False
    assert guncelle.main(["--hedef", str(hedef), "--onar", "--zorla"]) == 0


def test_gercek_surec_os_exit_9_sonrasi_onarim_tamamlar(tmp_path: Path):
    """Plan §6.4: dosya takası ortasında os._exit(9) ile sert çökme → --onar ile tutarlı v2."""
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/1.py": "v1", "daemon/src/2.py": "v1", "daemon/src/3.py": "v1"})
    m2 = _paket_hazirla(v2, "0.2.0", {"daemon/src/1.py": "v2", "daemon/src/2.py": "v2", "daemon/src/3.py": "v2"})

    betik = (
        "import os, sys; sys.path.insert(0, sys.argv[1]); import guncelle\n"
        "from pathlib import Path\n"
        "def cok(_r): os._exit(9)\n"
        "guncelle.guncelle(Path(sys.argv[2]), Path(sys.argv[3]), zorla=True, ek_bos_alan=0, dosya_kancasi=cok)\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", betik, str(Path(guncelle.__file__).parent), str(hedef), str(v2)],
        timeout=60,
    )
    assert r.returncode == 9
    # Kilit sahibi öldü (bayat), kütük dosyalar_tasiniyor aşamasında kaldı
    kutuk = gk.kutuk_oku(hedef)
    assert kutuk is not None and kutuk["durum"] == gk.ASAMA_TASIYOR

    sonuc = guncelle.onar(hedef, zorla=True, ek_bos_alan=0)
    assert sonuc.onarildi is True and not sonuc.geri_alindi
    for rel, meta in m2["files"].items():
        assert mf.sha256_dosya(hedef / rel) == meta["sha256"]
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_TAMAM


def test_kaynak_yoksa_onar_kaybolan_dosyayi_geri_getirir_manifesti_cekmez(tmp_path: Path):
    hedef = tmp_path / "Masa"
    m1 = _paket_hazirla(hedef, "0.1.0", {"masa.exe": b"V1", "daemon/src/b.py": "b1"})
    gk.eski_manifest_sakla(hedef, m1)
    # Takas sonrası ikinci replace düşmüş: masa.exe kayıp, .eski_ kopyası duruyor; kaynak paket silinmiş
    eski_kopya = hedef / "masa.exe.eski_20260101T000000Z_abcdef12"
    eski_kopya.write_bytes(b"V1")
    (hedef / "masa.exe").unlink()
    kutuk = gk.yeni_kutuk(islem_id="t1", eski_surum="0.1.0", yeni_surum="0.2.0", kaynak=tmp_path / "silinmis_v2")
    kutuk["durum"] = gk.ASAMA_TASIYOR
    kutuk["eski_dosyalar"] = [{"yol": str(hedef / "masa.exe"), "eski": str(eski_kopya)}]
    gk.kutuk_yaz(hedef, kutuk)
    manifest_once = (hedef / mf.MANIFEST_DOSYASI).read_bytes()

    sonuc = guncelle.onar(hedef, zorla=True, ek_bos_alan=0)
    assert sonuc.geri_alindi is False
    assert (hedef / "masa.exe").read_bytes() == b"V1"
    assert (hedef / mf.MANIFEST_DOSYASI).read_bytes() == manifest_once
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_HATA


def test_bozuk_kutuk_yedeklenip_sifirdan_onarilir(tmp_path: Path):
    hedef = tmp_path / "Masa"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1"})
    ky = gk.kutuk_yolu(hedef)
    ky.parent.mkdir(parents=True, exist_ok=True)
    ky.write_text("{bozuk json", encoding="utf-8")

    sonuc = guncelle.onar(hedef, zorla=True, ek_bos_alan=0)
    assert sonuc.onarildi is False
    assert ky.with_name("guncelleme.json.bozuk").is_file()


def test_nsis_hazirla_ve_yerinde_yetimleri_temizler(tmp_path: Path):
    """NSIS PREINSTALL (--hazirla) + dosya çıkarımı + POSTINSTALL (--yerinde) akışı."""
    hedef = tmp_path / "Masa"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1", "daemon/src/artik.py": "sil"})
    _sqlite_olustur(hedef / "data" / "masa.db")
    _yaz(hedef, "masa.local.toml", "k = 1\n")
    _yaz(hedef, "tools/benim.py", "benim\n")

    assert guncelle.main(["--hedef", str(hedef), "--hazirla"]) == 0
    assert gk.eski_manifest_yolu(hedef).is_file()
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_YEDEK

    # NSIS yeni dosyaları çıkarıp manifest.json'u günceller
    (hedef / "daemon/src/a.py").write_text("v2", encoding="utf-8")
    _yaz(hedef, "daemon/src/yeni.py", "ek")
    m2 = mf.manifest_uret(
        hedef,
        surum="0.2.0",
    ) if False else {
        "$schema": mf.SCHEMA_ID,
        "version": "0.2.0",
        "files": {
            "daemon/src/a.py": {"sha256": mf.sha256_dosya(hedef / "daemon/src/a.py"), "size": 2},
            "daemon/src/yeni.py": {"sha256": mf.sha256_dosya(hedef / "daemon/src/yeni.py"), "size": 2},
        },
        "protected_paths": list(mf.VARSAYILAN_KORUNAN),
        "managed_directories": list(mf.VARSAYILAN_YONETILEN),
    }
    mf.manifest_yaz(hedef / mf.MANIFEST_DOSYASI, m2)

    assert guncelle.main(["--hedef", str(hedef), "--yerinde", "--surum", "0.2.0"]) == 0
    assert not (hedef / "daemon/src/artik.py").exists()
    assert (hedef / "tools/benim.py").read_text(encoding="utf-8") == "benim\n"
    assert (hedef / "masa.local.toml").read_text(encoding="utf-8") == "k = 1\n"
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_TAMAM
    assert not gk.eski_manifest_yolu(hedef).exists()
