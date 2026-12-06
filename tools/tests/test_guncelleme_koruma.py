"""U2 Dilim 2 kabul ölçütü ve uç nokta testleri: veri koruması, Türkçe yol, salt-okunur, .yedek, kilit, saat, enjeksiyon."""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import guncelle  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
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
    c.execute("CREATE TABLE kayit (id INTEGER PRIMARY KEY, deger TEXT)")
    c.execute("INSERT INTO kayit VALUES (1, 'korunmali veri')")
    c.commit()
    c.close()


def test_kabul_olcutu_v1_to_v2_kullanici_verisi_ve_sha_korunur(tmp_path: Path):
    """Kabul ölçütü: data/, masa.local.toml ve elle eklenen tools/benim.py SHA-256 aynı; v1 yetimi silinmiş; v2 SHA doğru."""
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "paket_v2"

    _paket_hazirla(
        hedef,
        "0.1.0",
        {
            "masa.toml": "[paths]\nvault_root = 'vault'\n",
            "BENIOKU.txt": "Surum 1\n",
            "daemon/src/ana.py": "SURUM = 1\n",
            "daemon/src/eski_artik.py": "silinmeli\n",
            "daemon/src/ortak.py": "ayni\n",
            "tools/yardim.py": "v1_yardim\n",
        },
    )
    # Korunan kullanıcı verileri
    _sqlite_olustur(hedef / "data" / "masa.db")
    _yaz(hedef, "data/notlar.txt", "kullanıcı notu\n")
    _yaz(hedef, "masa.local.toml", '[paths]\nvault_root = "D:/BenimVault"\n')
    _yaz(hedef, "tools/benim.py", "# kullanıcı aracı\nprint('benim')\n")

    korunan_shalar = {
        rel: mf.sha256_dosya(hedef / rel)
        for rel in ("data/masa.db", "data/notlar.txt", "masa.local.toml", "tools/benim.py")
    }

    m2 = _paket_hazirla(
        v2,
        "0.2.0",
        {
            "masa.toml": "[paths]\nvault_root = 'vault'\n",
            "BENIOKU.txt": "Surum 2\n",
            "daemon/src/ana.py": "SURUM = 2\n",
            "daemon/src/ortak.py": "ayni\n",
            "daemon/src/yeni_modul.py": "YENI = True\n",
            "tools/yardim.py": "v2_yardim\n",
        },
    )

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)

    assert sonuc.eski_surum == "0.1.0"
    assert sonuc.yeni_surum == "0.2.0"
    assert sonuc.yedek_db is not None and (hedef / sonuc.yedek_db).is_file()
    # 1. Korunan tüm dosyaların SHA-256 özetleri birebir aynı
    for rel, onceki_sha in korunan_shalar.items():
        assert (hedef / rel).is_file(), f"korunan dosya kayboldu: {rel}"
        assert mf.sha256_dosya(hedef / rel) == onceki_sha, f"SHA değişti: {rel}"
    # 2. v1'de olup v2'de olmayan uygulama dosyası silinmiş
    assert not (hedef / "daemon/src/eski_artik.py").exists()
    assert "daemon/src/eski_artik.py" in sonuc.silinen
    # 3. v2 dosyalarının hepsi doğru SHA'da
    for rel, meta in m2["files"].items():
        assert mf.sha256_dosya(hedef / rel) == meta["sha256"], rel
    # 4. manifest.json, .masa-kurulum ve durum.json v2'ye mühürlenmiş
    assert mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)["version"] == "0.2.0"
    assert (hedef / ka.ISARET_DOSYASI).read_text(encoding="utf-8").strip() == "masa 0.2.0"
    durum = ka.oku(ka.durum_yolu(hedef))
    assert durum["adimlar"]["dosyalar"]["durum"] == ka.TAMAM
    assert durum["adimlar"]["dosyalar"]["parmak_izi"] == "0.2.0"


def test_uc_turkce_ve_bosluklu_kurulum_yolu(tmp_path: Path):
    hedef = tmp_path / "Çağrı Öz" / "Masa Kurulum İşi"
    v2 = tmp_path / "Paket Yeni Şı"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/mod.py": "v1", "tools/eski.py": "sil"})
    _yaz(hedef, "masa.local.toml", "x = 1\n")
    _sqlite_olustur(hedef / "data" / "masa.db")
    _paket_hazirla(v2, "0.2.0", {"daemon/src/mod.py": "v2", "tools/yeni.py": "ek"})

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert sonuc.yeni_surum == "0.2.0"
    assert (hedef / "daemon/src/mod.py").read_text(encoding="utf-8") == "v2"
    assert (hedef / "tools/yeni.py").read_text(encoding="utf-8") == "ek"
    assert not (hedef / "tools/eski.py").exists()
    assert (hedef / "masa.local.toml").read_text(encoding="utf-8") == "x = 1\n"


def test_uc_salt_okunur_dosya_guncellenir_ve_yetim_silinir(tmp_path: Path):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/ro.py": "v1", "daemon/src/ro_yetim.py": "sil"})
    _paket_hazirla(v2, "0.2.0", {"daemon/src/ro.py": "v2"})

    os.chmod(hedef / "daemon/src/ro.py", stat.S_IREAD)
    os.chmod(hedef / "daemon/src/ro_yetim.py", stat.S_IREAD)

    try:
        sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
        assert (hedef / "daemon/src/ro.py").read_text(encoding="utf-8") == "v2"
        assert not (hedef / "daemon/src/ro_yetim.py").exists()
        assert "daemon/src/ro_yetim.py" in sonuc.silinen
    finally:
        for p in (hedef / "daemon/src/ro.py", hedef / "daemon/src/ro_yetim.py"):
            if p.exists():
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)


def test_uc_kullanici_degistirdigi_uygulama_dosyasi_yedeklenir(tmp_path: Path):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"tools/duzenlenen.py": "orijinal v1\n"})
    _paket_hazirla(v2, "0.2.0", {"tools/duzenlenen.py": "yeni v2\n"})

    # Kullanıcı uygulama dosyasını elle değiştirdi
    (hedef / "tools/duzenlenen.py").write_text("kullanici yamasi\n", encoding="utf-8")

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert (hedef / "tools/duzenlenen.py").read_text(encoding="utf-8") == "yeni v2\n"
    assert len(sonuc.kullanici_yedekleri) == 1
    yedek_rel = sonuc.kullanici_yedekleri[0]["yedek"]
    assert yedek_rel.endswith(".yedek")
    assert (hedef / yedek_rel).read_text(encoding="utf-8") == "kullanici yamasi\n"
    assert any("yedeklendi" in u for u in sonuc.uyarilar)


def test_uc_eksik_manifest_eski_surumden_guvenli_yukseltme(tmp_path: Path):
    hedef = tmp_path / "EskiMasa"
    v2 = tmp_path / "v2"
    _yaz(hedef, "daemon/src/ana.py", "eski v1\n")
    _yaz(hedef, "tools/elle_eklenen.py", "kalmali\n")
    _yaz(hedef, "masa.local.toml", "yerel = true\n")
    _yaz(hedef, "data/not.txt", "veri\n")
    _yaz(hedef, ".masa-kurulum", "masa 0.1.0\n")  # U2 öncesi kurulumlar da işaret dosyası yazar
    assert not (hedef / mf.MANIFEST_DOSYASI).exists()

    _paket_hazirla(v2, "0.2.0", {"daemon/src/ana.py": "yeni v2\n", "daemon/src/yeni.py": "ek\n"})

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert sonuc.eski_surum is None
    assert any("manifest.json yok" in u for u in sonuc.uyarilar)
    assert (hedef / "daemon/src/ana.py").read_text(encoding="utf-8") == "yeni v2\n"
    assert (hedef / "daemon/src/yeni.py").read_text(encoding="utf-8") == "ek\n"
    assert (hedef / "tools/elle_eklenen.py").read_text(encoding="utf-8") == "kalmali\n"
    assert (hedef / "masa.local.toml").read_text(encoding="utf-8") == "yerel = true\n"
    assert (hedef / "data/not.txt").read_text(encoding="utf-8") == "veri\n"
    assert mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)["version"] == "0.2.0"


def test_uc_disk_dolu_enospc_yarim_dosya_birakmaz(tmp_path: Path, monkeypatch):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/buyuk.py": "eski_saglam_icerik"})
    _paket_hazirla(v2, "0.2.0", {"daemon/src/buyuk.py": "yeni_icerik_uzun"})

    def patla_enospc(_src, dst, length=1 << 20):
        dst.write(b"yarim")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gs.shutil, "copyfileobj", patla_enospc)
    with pytest.raises(OSError) as exc:
        guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert exc.value.errno == errno.ENOSPC
    # Eski dosya sağlam ve .yeni_ geçici dosyası temizlenmiş olmalı
    assert (hedef / "daemon/src/buyuk.py").read_text(encoding="utf-8") == "eski_saglam_icerik"
    kalan = [p.name for p in (hedef / "daemon/src").iterdir()]
    assert kalan == ["buyuk.py"]


def test_uc_iki_guncelleyici_ayni_anda_kilitlenir(tmp_path: Path):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1"})
    _paket_hazirla(v2, "0.2.0", {"daemon/src/a.py": "v2"})

    hazir = tmp_path / "hazir"
    betik = (
        "import sys, time; sys.path.insert(0, sys.argv[1]); import kurulum_adim as ka\n"
        "from pathlib import Path\n"
        "with ka.kurulum_kilidi(Path(sys.argv[2])):\n"
        "    Path(sys.argv[3]).write_text('1'); time.sleep(30)\n"
    )
    p = subprocess.Popen([sys.executable, "-c", betik, str(Path(ka.__file__).parent), str(hedef), str(hazir)])
    try:
        for _ in range(200):
            if hazir.exists():
                break
            time.sleep(0.05)
        assert hazir.exists()
        assert guncelle.main(["--hedef", str(hedef), "--kaynak", str(v2), "--zorla"]) == 3
        assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v1"
    finally:
        p.kill()
        p.wait(timeout=5)


def test_uc_saat_geri_gitmesi_mtime_yaniltmaz(tmp_path: Path):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1"})
    _paket_hazirla(v2, "0.2.0", {"daemon/src/a.py": "v2"})

    # Hedef dosyaya gelecek tarih (2099), yeni pakete geçmiş tarih (2000) ver
    os.utime(hedef / "daemon/src/a.py", (4070908800, 4070908800))
    os.utime(v2 / "daemon/src/a.py", (946684800, 946684800))

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert "daemon/src/a.py" in sonuc.guncellenen
    assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v2"


@pytest.mark.parametrize("kotu_yol", ["../kacis.txt", "C:/Windows/evil.txt", "/etc/passwd", "data/masa.db", "masa.local.toml"])
def test_uc_manifest_enjeksiyonu_reddedilir(tmp_path: Path, kotu_yol: str):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1"})
    _yaz(v2, "daemon/src/a.py", "v2")
    kotu = {
        "$schema": "masa-manifest-v1",
        "version": "0.2.0",
        "files": {kotu_yol: {"sha256": "a" * 64, "size": 1}},
    }
    _yaz(v2, mf.MANIFEST_DOSYASI, json.dumps(kotu))

    assert guncelle.main(["--hedef", str(hedef), "--kaynak", str(v2), "--zorla"]) == 2
    assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v1"


def test_uc_windows_buyuk_kucuk_harf_farki_yetim_silmez(tmp_path: Path):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(
        hedef,
        "0.1.0",
        {
            "Tools/Ortak.py": "ayni icerik\n",
            "Tools/Degisen.py": "v1\n",
        },
    )
    _paket_hazirla(
        v2,
        "0.2.0",
        {
            "tools/ortak.py": "ayni icerik\n",
            "tools/degisen.py": "v2\n",
        },
    )

    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert sonuc.silinen == []
    assert (hedef / "tools/ortak.py").read_text(encoding="utf-8") == "ayni icerik\n"
    assert (hedef / "tools/degisen.py").read_text(encoding="utf-8") == "v2\n"
    m_son = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)
    assert "tools/ortak.py" in m_son["files"]
    assert "tools/degisen.py" in m_son["files"]


def test_uc_kilitli_dosya_eski_yeniden_adlandirma_ile_takas_edilir(tmp_path: Path, monkeypatch):
    hedef = tmp_path / "Masa"
    v2 = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"masa.exe": b"MZ_V1"})
    _paket_hazirla(v2, "0.2.0", {"masa.exe": b"MZ_V2"})

    gercek_replace = os.replace
    sayac = {"n": 0}

    def sahte_replace(src, dst):
        # İlk denemelerde masa.exe üzerine doğrudan replace kilitliymiş gibi PermissionError versin
        if Path(dst).name == "masa.exe" and ".yeni_" in Path(src).name and sayac["n"] < 20:
            sayac["n"] += 1
            raise PermissionError("dosya kullanimda")
        return gercek_replace(src, dst)

    monkeypatch.setattr(gs.os, "replace", sahte_replace)
    sonuc = guncelle.guncelle(hedef, v2, zorla=True, ek_bos_alan=0)
    assert sonuc.yeni_surum == "0.2.0"
    assert (hedef / "masa.exe").read_bytes() == b"MZ_V2"
    # .eski_ geçici dosya temizlenmiş olmalı
    assert not any(".eski_" in p.name for p in hedef.iterdir())
