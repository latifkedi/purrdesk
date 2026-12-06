"""U2 denetim 2 / tur 2: kaldır türev dosyalar, NSIS hazırla idempotensi, takas geri alma, yedek budama, şema."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import guncelle  # noqa: E402
import guncelle_kutuk as gk  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
import iz_kapisi  # noqa: E402
import kaldir  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402
import paketle  # noqa: E402

ETIKET = "20260101T000000Z_abcdef12"


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def _paket(kok: Path, surum: str, dosyalar: dict[str, str]) -> dict:
    for rel, icerik in dosyalar.items():
        _yaz(kok, rel, icerik)
    m = mf.manifest_uret(kok, surum=surum)
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)
    return m


def _kurulum(tmp: Path, dosyalar: dict[str, str], surum: str = "0.1.0", *, manifest: bool = True) -> Path:
    hedef = tmp / "Çağrı Öz" / "Masa"
    _paket(hedef, surum, dosyalar)
    if not manifest:
        (hedef / mf.MANIFEST_DOSYASI).unlink()
    _yaz(hedef, ka.ISARET_DOSYASI, f"masa {surum}\n")
    return hedef


@pytest.fixture(autouse=True)
def _sahte_surecler(monkeypatch):
    monkeypatch.setattr(gs, "surecleri_tara", lambda _h: ([], []))


@pytest.fixture()
def sahte_ev(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", "yok"))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])
    return ev


# ---------------------------------------------------------------- YÜKSEK-1
def test_kaldir_manifestli_kurulumda_venv_ve_pycache_silinir(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"daemon/src/app.py": "a\n", "tools/arac.py": "b\n"})
    _yaz(hedef, ".venv/pyvenv.cfg", "home = x\n")
    _yaz(hedef, f".venv/{ka.VENV_ISARETI}", "masa\n")
    _yaz(hedef, ".venv/Scripts/python.exe", "MZ")
    _yaz(hedef, "daemon/src/__pycache__/app.cpython-314.pyc", "c")
    _yaz(hedef, "tools/__pycache__/arac.cpython-314.pyc", "c")
    _yaz(hedef, "tools/artik.pyc", "c")
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert not (hedef / ".venv").exists()
    assert not (hedef / "daemon").exists()
    assert not (hedef / "tools").exists()


def test_kaldir_pyvenv_cfg_yoksa_venv_kullanici_klasoru_korunur(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    _yaz(hedef, ".venv/benim.txt", "kullanici")
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert (hedef / ".venv" / "benim.txt").is_file()


def test_kaldir_managed_dizindeki_kullanici_dosyasi_silinmez(tmp_path: Path, sahte_ev, capsys):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    _yaz(hedef, "tools/benim_notum.txt", "kullanici")
    _yaz(hedef, "tools/__pycache__/arac.cpython-314.pyc", "c")
    _yaz(hedef, "tools/__pycache__/benim.txt", "kullanici pycache icinde")
    kaldir.calistir(hedef, sessiz=False, veri_sil=False)
    assert (hedef / "tools" / "benim_notum.txt").read_text(encoding="utf-8") == "kullanici"
    assert (hedef / "tools" / "__pycache__" / "benim.txt").is_file()
    assert not (hedef / "tools" / "__pycache__" / "arac.cpython-314.pyc").exists()
    assert "tools" in capsys.readouterr().out  # boş kalmayan klasör raporlanır


def test_bos_dizinleri_temizle_yalniz_pyc_kalan_klasoru_siler(tmp_path: Path):
    hedef = tmp_path / "Masa"
    _yaz(hedef, "daemon/eski_mod/__pycache__/x.cpython-314.pyc", "c")
    _yaz(hedef, "daemon/kullanici/__pycache__/y.txt", "k")
    gs.bos_dizinleri_temizle(hedef, ["daemon"])
    assert not (hedef / "daemon" / "eski_mod").exists()
    assert (hedef / "daemon" / "kullanici" / "__pycache__" / "y.txt").is_file()


# ---------------------------------------------------------------- YÜKSEK-2
def _nsis_kesintisi(tmp_path: Path) -> Path:
    """v1 kurulum → hazirla → NSIS v2 dosyalarını + manifestini çıkarır → kesinti."""
    hedef = _kurulum(tmp_path, {"daemon/src/a.py": "v1\n", "daemon/src/eski.py": "yetim\n"})
    guncelle.hazirla(hedef, hedef_surum="0.2.0")
    v2 = tmp_path / "v2"
    _paket(v2, "0.2.0", {"daemon/src/a.py": "v2\n"})  # NSIS çıkarımı: v2 dosyası + manifest (yetim v1 dosyası kalır)
    _yaz(hedef, "daemon/src/a.py", "v2\n")
    (hedef / mf.MANIFEST_DOSYASI).write_bytes((v2 / mf.MANIFEST_DOSYASI).read_bytes())
    return hedef


def test_hazirla_ayni_surum_icin_kaldigi_yerden_devam_eder(tmp_path: Path):
    hedef = _nsis_kesintisi(tmp_path)
    saklı_once = gk.eski_manifest_yolu(hedef).read_bytes()
    sonuc = guncelle.hazirla(hedef, hedef_surum="0.2.0")  # kurulum tekrar çalıştırıldı: kilitlenmemeli
    assert gk.eski_manifest_yolu(hedef).read_bytes() == saklı_once
    assert sonuc.kullanici_yedekleri == []
    assert not list(hedef.rglob("*.yedek"))
    # tamamlanınca yetim v1 dosyası silinir
    guncelle.yerinde_tamamla(hedef, surum="0.2.0")
    assert not (hedef / "daemon/src/eski.py").exists()
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_TAMAM


def test_hazirla_farkli_surum_icin_once_onarir_ve_saklı_manifesti_korur(tmp_path: Path):
    hedef = _nsis_kesintisi(tmp_path)
    saklı_once = gk.eski_manifest_yolu(hedef).read_bytes()
    sonuc = guncelle.hazirla(hedef, hedef_surum="0.3.0")
    assert gk.eski_manifest_yolu(hedef).read_bytes() == saklı_once
    assert gk.kutuk_oku(hedef)["yeni_surum"] == "0.3.0"
    assert not list(hedef.rglob("*.yedek"))
    assert sonuc.eski_surum == "0.1.0"


def test_hazirla_surumsuz_cagri_da_kilitlenmez(tmp_path: Path):
    hedef = _nsis_kesintisi(tmp_path)
    guncelle.hazirla(hedef)
    assert not list(hedef.rglob("*.yedek"))


def test_kaynaksiz_onar_manifesti_geri_cekmez_sahte_yedek_uretmez(tmp_path: Path):
    hedef = _nsis_kesintisi(tmp_path)
    sonuc = guncelle.onar(hedef)
    assert mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)["version"] == "0.2.0"
    assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v2\n"
    assert not list(hedef.rglob("*.yedek"))
    assert sonuc.geri_alindi is False
    # ardından hazirla hâlâ v2 dosyalarını kullanıcı değişikliği sanmaz
    guncelle.hazirla(hedef, hedef_surum="0.2.0")
    assert not list(hedef.rglob("*.yedek"))


def test_kaynaksiz_onar_diskte_uyusmayan_dosyayi_raporlar(tmp_path: Path):
    hedef = _nsis_kesintisi(tmp_path)
    (hedef / "daemon/src/a.py").write_text("yarim yazilmis", encoding="utf-8")
    sonuc = guncelle.onar(hedef)
    assert any("a.py" in u for u in sonuc.uyarilar)


# ---------------------------------------------------------------- ORTA-1 (şablon SHA)
def _norm_sha(metin: str) -> str:
    return hashlib.sha256(metin.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def test_bilinen_sablon_sha_guncel_sablonu_kapsar():
    assert _norm_sha(paketle.TEMIZ_MASA_TOML) in guncelle.BILINEN_SABLON_SHA256["masa.toml"]


def test_manifestsiz_masa_toml_sablondan_farkliysa_mtime_eski_olsa_da_yedeklenir(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"daemon/src/a.py": "v1\n"}, manifest=False)
    (hedef / "masa.toml").write_text("[paths]\nvault_root = 'D:/benim'\n", encoding="utf-8")
    simdi = time.time()
    os.utime(hedef / "masa.toml", (simdi - 5000, simdi - 5000))
    os.utime(hedef / ka.ISARET_DOSYASI, (simdi - 100, simdi - 100))
    os.utime(hedef / "daemon/src/a.py", (simdi - 5000, simdi - 5000))
    sonuc = guncelle.hazirla(hedef)
    assert {k["yol"] for k in sonuc.kullanici_yedekleri} == {"masa.toml"}
    assert "D:/benim" in (hedef / sonuc.kullanici_yedekleri[0]["yedek"]).read_text(encoding="utf-8")


def test_manifestsiz_sablon_masa_toml_yedeklenmez(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"daemon/src/a.py": "v1\n"}, manifest=False)
    (hedef / "masa.toml").write_text(paketle.TEMIZ_MASA_TOML, encoding="utf-8")  # Windows'ta CRLF yazar
    simdi = time.time()
    os.utime(hedef / ka.ISARET_DOSYASI, (simdi - 100, simdi - 100))
    os.utime(hedef / "daemon/src/a.py", (simdi - 5000, simdi - 5000))
    sonuc = guncelle.hazirla(hedef)
    assert sonuc.kullanici_yedekleri == []


# ---------------------------------------------------------------- ORTA-2
def test_ikinci_replace_hata_verirse_eski_dosya_geri_konur(tmp_path: Path, monkeypatch):
    hedef_dosya = _yaz(tmp_path, "masa.exe", "V1")
    kaynak = _yaz(tmp_path / "src", "masa.exe", "V2")
    gercek = os.replace
    sayac = {"n": 0}

    def sahte(a, b, *args, **kw):
        a_s, b_s = str(a), str(b)
        if ".yeni_" in a_s and b_s.endswith("masa.exe"):
            sayac["n"] += 1
            raise PermissionError("kilitli")  # ilk deneme + takas sonrası ikinci replace hep düşer
        return gercek(a, b, *args, **kw)

    monkeypatch.setattr(os, "replace", sahte)
    monkeypatch.setattr(gs.time, "sleep", lambda _s: None)
    kayit: list[dict[str, str]] = []
    with pytest.raises(PermissionError):
        gs.atomik_yerlestir(kaynak, hedef_dosya, etiket=ETIKET, eski_kayit=kayit, deneme=2)
    assert hedef_dosya.read_text(encoding="utf-8") == "V1"
    assert not list(tmp_path.glob("masa.exe.eski_*"))
    assert kayit == []


def test_geri_koyma_da_basarisizsa_kayit_kalir_ve_onar_geri_getirir(tmp_path: Path, monkeypatch):
    hedef_dosya = _yaz(tmp_path, "masa.exe", "V1")
    kaynak = _yaz(tmp_path / "src", "masa.exe", "V2")
    gercek = os.replace

    def sahte(a, b, *args, **kw):
        a_s, b_s = str(a), str(b)
        if b_s.endswith("masa.exe") and (".yeni_" in a_s or ".eski_" in a_s):
            raise PermissionError("kilitli")
        return gercek(a, b, *args, **kw)

    monkeypatch.setattr(os, "replace", sahte)
    monkeypatch.setattr(gs.time, "sleep", lambda _s: None)
    kayit: list[dict[str, str]] = []
    with pytest.raises(PermissionError):
        gs.atomik_yerlestir(kaynak, hedef_dosya, etiket=ETIKET, eski_kayit=kayit, deneme=2)
    assert not hedef_dosya.exists()
    assert len(kayit) == 1 and Path(kayit[0]["eski"]).is_file()
    monkeypatch.setattr(os, "replace", gercek)
    geri = gk.eski_dosyalari_geri_al(tmp_path, kayit)
    assert geri == ["masa.exe"]
    assert hedef_dosya.read_text(encoding="utf-8") == "V1"


# ---------------------------------------------------------------- DÜŞÜK
def test_yedek_budama_elle_konan_yedeklere_dokunmaz(tmp_path: Path):
    import sqlite3

    hedef = tmp_path / "Masa"
    (hedef / "data").mkdir(parents=True)
    c = sqlite3.connect(str(hedef / "data" / "masa.db"))
    c.execute("CREATE TABLE t (a)")
    c.commit()
    c.close()
    yedek_dir = hedef / "data" / "yedek"
    yedek_dir.mkdir()
    simdi = time.time()
    elle = yedek_dir / "masa.db.v1_benim_elle_aldigim.bak"
    elle.write_bytes(b"benim")
    os.utime(elle, (simdi - 9000, simdi - 9000))
    for i in range(7):
        p = yedek_dir / f"masa.db.v0.{i}_2026010{i}T000000Z_abcdef0{i}.bak"
        p.write_bytes(b"x")
        os.utime(p, (simdi - 1000 + i, simdi - 1000 + i))
    gs.sqlite_yedekle(hedef, "0.9.0", etiket=ETIKET)
    assert elle.is_file()
    otomatik = [p for p in yedek_dir.glob("masa.db.v*.bak") if p != elle]
    assert len(otomatik) == gs.TUTULAN_YEDEK


def test_iz_kapisi_manifest_tam_sema_dogrulamasi(tmp_path: Path):
    paket = tmp_path / "paket"
    _yaz(paket, "masa.toml", "[paths]\n")
    kotu = {
        "$schema": "masa-manifest-v1",
        "version": "0.1.0",
        "files": {"tools/a.py": {"sha256": "a" * 64, "size": 1}, "tools/A.py": {"sha256": "b" * 64, "size": 1}},
        "managed_directories": ["../disari", "CON"],
        "protected_paths": ["../kacis/**"],
    }
    _yaz(paket, "manifest.json", json.dumps(kotu))
    rapor = iz_kapisi.tara([paket], kimlik=iz_kapisi.Kimlik(kullanicilar=("sahtekisi42",), vault_adlari=("sahte-kasa",), kaynak="test"),
                           izin=iz_kapisi.izin_yukle())
    assert any(b.desen == "manifest-gecersiz" for b in rapor.engelleyici)


def test_uzun_bilesen_adi_reddedilir():
    with pytest.raises(mf.ManifestHatasi):
        mf.yol_dogrula("tools/" + "x" * 201 + ".py")
    assert mf.yol_dogrula("tools/" + "x" * 200)


def test_kaldir_uzun_yol_tampon_yetmezse_orijinali_dondurur(monkeypatch):
    class _K32:
        @staticmethod
        def GetLongPathNameW(yol, buf, n):  # noqa: N802
            return 40000  # gereken boyut tampondan büyük: buf boş kalır

    class _W:
        kernel32 = _K32()

    monkeypatch.setattr(ctypes, "windll", _W(), raising=False)
    yol = "C:\\" + "a" * 1500
    assert kaldir._uzun(yol) == yol
