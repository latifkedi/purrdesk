"""U2 denetim 1 / tur 1: güncelleyici ve kaldırıcı uç nokta testleri (YÜKSEK-1/2, ORTA-1/2/3, DÜŞÜK)."""

from __future__ import annotations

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
import kaldir  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="junction testleri Windows'a özgü")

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
    m = _paket(hedef, surum, dosyalar)
    if not manifest:
        (hedef / mf.MANIFEST_DOSYASI).unlink()
    _yaz(hedef, ka.ISARET_DOSYASI, f"masa {surum}\n")
    return hedef


def _junction(link: Path, hedef: Path) -> None:
    import _winapi

    link.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(hedef), str(link))


@pytest.fixture(autouse=True)
def _sahte_surecler(monkeypatch):
    monkeypatch.setattr(gs, "surecleri_tara", lambda _h: ([], []))


# ---------------------------------------------------------------- KRİTİK-1 (uçtan uca)
def test_bozuk_yolu_olan_paket_reddedilir_kullanici_notu_ezilmez(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n"})
    _yaz(hedef, "data/notlar.txt", "kullanici notu")
    _yaz(hedef, "masa.local.toml", "yerel")
    paket = tmp_path / "v2"
    _yaz(paket, "tools/a.py", "v2\n")
    sha = mf.sha256_dosya(paket / "tools/a.py")
    for kotu in ("data./notlar.txt", "masa.local.toml."):
        (paket / mf.MANIFEST_DOSYASI).write_text(
            json.dumps({
                "$schema": mf.SCHEMA_ID, "version": "0.2.0",
                "files": {kotu: {"sha256": sha, "size": 3}},
            }),
            encoding="utf-8",
        )
        with pytest.raises(mf.ManifestHatasi):
            guncelle.guncelle(hedef, paket)
    assert (hedef / "data/notlar.txt").read_text(encoding="utf-8") == "kullanici notu"
    assert (hedef / "masa.local.toml").read_text(encoding="utf-8") == "yerel"


def test_kaldir_bozuk_manifest_girisiyle_veri_silmez(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", "yok"))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])
    hedef = tmp_path / "Çağrı Öz" / "Masa"
    _yaz(hedef, "masa.toml", "[paths]\n")
    _yaz(hedef, ".masa-kurulum", "masa 0.1.0\n")
    _yaz(hedef, "data/notlar.txt", "kullanici notu")
    sha = mf.sha256_dosya(hedef / "masa.toml")
    (hedef / "manifest.json").write_text(
        json.dumps({"$schema": mf.SCHEMA_ID, "version": "0.1.0",
                    "files": {"data./notlar.txt": {"sha256": sha, "size": 1}}}),
        encoding="utf-8",
    )
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert (hedef / "data/notlar.txt").read_text(encoding="utf-8") == "kullanici notu"


# ---------------------------------------------------------------- YÜKSEK-1
def test_kullanici_yeni_adli_dosyalari_guncellemede_silinmez(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n"})
    _yaz(hedef, "tools/plan.yeni_fikirler.md", "benim")
    _yaz(hedef, "benim.yeni_liste.txt", "benim")
    _yaz(hedef, "tools/x.py.yeni_yarim", "benim")
    artik = _yaz(hedef, f"tools/a.py.yeni_{ETIKET}", "artik")
    paket = tmp_path / "v2"
    _paket(paket, "0.2.0", {"tools/a.py": "v2\n"})
    guncelle.guncelle(hedef, paket)
    assert (hedef / "tools/plan.yeni_fikirler.md").is_file()
    assert (hedef / "benim.yeni_liste.txt").is_file()
    assert (hedef / "tools/x.py.yeni_yarim").is_file()
    assert not artik.exists()


def test_kutuk_temizligi_uretimle_ayni_deseni_kullanir(tmp_path: Path):
    ad = gs.yeni_gecici_adi("a.py", ETIKET)
    assert gs.YENI_GECICI_RE.search(ad)
    assert gs.ESKI_GECICI_RE.search(gs.eski_gecici_adi("a.py", ETIKET))
    assert not gs.YENI_GECICI_RE.search("a.py.yeni_yarim")
    assert not gs.ESKI_GECICI_RE.search("a.py.eski_test")


def test_eski_gecicileri_yalniz_desene_uyanlari_siler(tmp_path: Path):
    hedef = tmp_path / "k"
    gercek = _yaz(hedef, f"masa.exe.eski_{ETIKET}", "e")
    kullanici = _yaz(hedef, "benim.eski_notlar.txt", "k")
    sonuc: list[str] = []
    guncelle._eski_gecicileri_temizle(
        [{"yol": str(hedef / "masa.exe"), "eski": str(gercek)},
         {"yol": str(hedef / "benim.txt"), "eski": str(kullanici)}],
        sonuc, hedef,
    )
    assert not gercek.exists()
    assert kullanici.is_file()


# ---------------------------------------------------------------- YÜKSEK-2
def test_eski_manifest_yokken_degismis_dosya_yedeklenir(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"masa.toml": "varsayilan\n"}, manifest=False)
    _yaz(hedef, "masa.toml", "kullanicinin duzenledigi\n")
    paket = tmp_path / "v2"
    _paket(paket, "0.2.0", {"masa.toml": "yeni varsayilan\n"})
    sonuc = guncelle.guncelle(hedef, paket)
    assert (hedef / "masa.toml").read_text(encoding="utf-8") == "yeni varsayilan\n"
    assert len(sonuc.kullanici_yedekleri) == 1
    yedek = hedef / sonuc.kullanici_yedekleri[0]["yedek"]
    assert yedek.read_text(encoding="utf-8") == "kullanicinin duzenledigi\n"


def test_hazirla_manifestsiz_kurulumda_sonradan_duzenlenen_dosyayi_yedekler(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"masa.toml": "a\n", "tools/dokunulmadi.py": "b\n", "tools/duzenlendi.py": "c\n"},
                     manifest=False)
    simdi = time.time()
    os.utime(hedef / ka.ISARET_DOSYASI, (simdi - 1000, simdi - 1000))
    for rel in ("masa.toml", "tools/dokunulmadi.py"):
        os.utime(hedef / rel, (simdi - 2000, simdi - 2000))
    _yaz(hedef, "tools/duzenlendi.py", "kullanici duzenledi\n")
    sonuc = guncelle.hazirla(hedef)
    yedekler = {k["yol"] for k in sonuc.kullanici_yedekleri}
    assert yedekler == {"tools/duzenlendi.py", "masa.toml"}  # masa.toml şablondan farklı ("a")
    yedek_dosya = hedef / next(k["yedek"] for k in sonuc.kullanici_yedekleri if k["yol"] == "tools/duzenlendi.py")
    assert yedek_dosya.read_text(encoding="utf-8") == "kullanici duzenledi\n"


# ---------------------------------------------------------------- ORTA-1
def test_bos_dizinleri_temizle_junction_izlemez(tmp_path: Path):
    hedef = tmp_path / "Masa"
    (hedef / "tools").mkdir(parents=True)
    dis = tmp_path / "dis"
    (dis / "bos_alt").mkdir(parents=True)
    _junction(hedef / "tools" / "lnk", dis)
    (hedef / "tools" / "gercek_bos").mkdir()
    gs.bos_dizinleri_temizle(hedef, ["tools"])
    assert (dis / "bos_alt").is_dir()
    assert dis.is_dir()
    assert not (hedef / "tools" / "gercek_bos").exists()


def test_kaldir_bos_dizin_taramasi_junction_izlemez(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", "yok"))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])
    hedef = _kurulum(tmp_path, {"tools/arac.py": "x\n"})
    dis = tmp_path / "dis"
    (dis / "bos_alt").mkdir(parents=True)
    _junction(hedef / "tools" / "lnk", dis)
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert (dis / "bos_alt").is_dir()
    assert dis.is_dir()


# ---------------------------------------------------------------- ORTA-2
def test_isaretsiz_hedef_reddedilir_hicbir_sey_yazilmaz(tmp_path: Path):
    hedef = tmp_path / "Belgelerim"
    _yaz(hedef, "rapor.docx", "onemli")
    paket = tmp_path / "v2"
    _paket(paket, "0.2.0", {"tools/a.py": "v2\n"})
    with pytest.raises(gs.GuncellemeHatasi):
        guncelle.guncelle(hedef, paket)
    assert sorted(p.name for p in hedef.iterdir()) == ["rapor.docx"]
    for islem in (guncelle.hazirla, guncelle.yerinde_tamamla, guncelle.onar):
        with pytest.raises(gs.GuncellemeHatasi):
            islem(hedef)
    assert sorted(p.name for p in hedef.iterdir()) == ["rapor.docx"]


# ---------------------------------------------------------------- ORTA-3
def test_yetim_ara_dizin_junction_uyariya_donusur_ve_muhurlenir(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n", "tools/alt/yetim.py": "y\n"})
    dis = tmp_path / "dis"
    _yaz(dis, "yetim.py", "disarida")
    # tools/alt gerçek dizini junction ile değiştir (manifest hâlâ tools/alt/yetim.py'yi biliyor)
    (hedef / "tools/alt/yetim.py").unlink()
    (hedef / "tools/alt").rmdir()
    _junction(hedef / "tools" / "alt", dis)
    paket = tmp_path / "v2"
    _paket(paket, "0.2.0", {"tools/a.py": "v2\n"})
    sonuc = guncelle.guncelle(hedef, paket)
    assert (dis / "yetim.py").read_text(encoding="utf-8") == "disarida"
    assert any("yetim" in u for u in sonuc.uyarilar)
    assert (hedef / ka.ISARET_DOSYASI).read_text(encoding="utf-8").strip() == "masa 0.2.0"
    assert gk.kutuk_oku(hedef)["durum"] == gk.ASAMA_TAMAM
    # --onar takılmaz
    s2 = guncelle.onar(hedef)
    assert s2.onarildi is False


# ---------------------------------------------------------------- DÜŞÜK
def test_kopya_sonrasi_sha_dogrulanir_bozuk_kopya_yerlestirilmez(tmp_path: Path, monkeypatch):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n"})
    paket = tmp_path / "v2"
    _paket(paket, "0.2.0", {"tools/a.py": "v2\n"})
    gercek = gs._dosya_yaz_gecici

    def bozan(kaynak: Path, gecici: Path) -> None:
        gercek(kaynak, gecici)
        gecici.write_bytes(b"BOZUK")

    monkeypatch.setattr(gs, "_dosya_yaz_gecici", bozan)
    with pytest.raises((gs.GuncellemeHatasi, mf.ManifestHatasi)):
        guncelle.guncelle(hedef, paket)
    assert (hedef / "tools/a.py").read_text(encoding="utf-8") == "v1\n"
    assert not [p for p in (hedef / "tools").iterdir() if ".yeni_" in p.name]


def test_sqlite_yedekleri_son_bes_tutulur(tmp_path: Path):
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
    for i in range(8):
        p = yedek_dir / f"masa.db.v0.{i}_2026010{i}T000000Z_abcdef0{i}.bak"
        p.write_bytes(b"x")
        os.utime(p, (simdi - 1000 + i, simdi - 1000 + i))
    yeni = gs.sqlite_yedekle(hedef, "0.9.0", etiket=ETIKET)
    kalan = sorted(p.name for p in yedek_dir.glob("masa.db.v*.bak"))
    assert len(kalan) == gs.TUTULAN_YEDEK == 5
    assert yeni.name in kalan
    assert "masa.db.v0.0_20260100T000000Z_abcdef00.bak" not in kalan
    assert "masa.db.v0.7_20260107T000000Z_abcdef07.bak" in kalan
