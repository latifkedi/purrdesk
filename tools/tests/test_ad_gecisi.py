"""tools/ad_gecisi.py (0.4.2 Masa -> Purrdesk): kayıt defteri yalnız HKCU altındaki geçici bir sınama anahtarında,
kısayollar tmp_path'te. Gerçek Uninstall\\Masa ya da Software\\Masa kayıtlarına dokunulmaz."""

from __future__ import annotations

import subprocess
import sys
import uuid
import winreg
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ad_gecisi  # noqa: E402
from test_kaldir import _lnk_bytes  # noqa: E402

HKCU = winreg.HKEY_CURRENT_USER


def _yaz(anahtar: str, degerler: dict[str, str]) -> None:
    with winreg.CreateKey(HKCU, anahtar) as h:
        for ad, deger in degerler.items():
            winreg.SetValueEx(h, ad, 0, winreg.REG_SZ, deger)


def _var(anahtar: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(HKCU, anahtar))
        return True
    except FileNotFoundError:
        return False


def _agac_sil(anahtar: str) -> None:
    try:
        with winreg.OpenKey(HKCU, anahtar) as h:
            altlar = []
            i = 0
            while True:
                try:
                    altlar.append(winreg.EnumKey(h, i))
                except OSError:
                    break
                i += 1
    except FileNotFoundError:
        return
    for alt in altlar:
        _agac_sil(anahtar + "\\" + alt)
    winreg.DeleteKey(HKCU, anahtar)


@pytest.fixture()
def ortam(tmp_path):
    kok = rf"Software\PurrdeskSinama-{uuid.uuid4().hex}"
    anahtarlar = {"uninst": kok + r"\Uninstall\Masa", "urun": kok + r"\Masa\Masa", "uretici": kok + r"\Masa"}
    hedef = tmp_path / "Çalışma Ö" / "Masa"  # Türkçe + boşluklu yol: eski varsayılan klasör adı
    hedef.mkdir(parents=True)
    (hedef / ".masa-kurulum").write_text("masa 0.4.1\n", encoding="utf-8")
    (hedef / "uninstall.exe").write_bytes(b"MZ")
    (hedef / "masa.exe").write_bytes(b"MZ")
    masaustu, programlar = tmp_path / "Masaüstü", tmp_path / "Programlar"
    masaustu.mkdir()
    programlar.mkdir()
    try:
        yield {"kok": kok, "a": anahtarlar, "hedef": hedef, "masaustu": masaustu, "programlar": programlar,
               "tmp": tmp_path}
    finally:
        _agac_sil(kok)
    assert not _var(kok)


def _eski_masa_kur(o, yer: Path) -> None:
    """Tauri NSIS'in yazdığı biçim: InstallLocation ve UninstallString tırnaklı."""
    _yaz(o["a"]["uninst"], {"DisplayName": "Masa", "Publisher": "Masa", "DisplayVersion": "0.4.1",
                            "InstallLocation": f'"{yer}"', "UninstallString": f'"{yer}\\uninstall.exe"'})
    _yaz(o["a"]["urun"], {"": str(yer), "Installer Language": "1055"})


def _kos(o, **kw):
    return ad_gecisi.calistir(o["hedef"], klasorler=[o["masaustu"], o["programlar"]], kok=HKCU, **o["a"], **kw)


def test_yerinde_yukseltme_eski_kayit_ve_kisayollar_temizlenir(ortam):
    o = ortam
    _eski_masa_kur(o, o["hedef"])
    exe = str(o["hedef"] / "masa.exe")
    eski = [o["masaustu"] / "Masa.lnk", o["programlar"] / "Masa.lnk"]
    for lnk in eski:
        lnk.write_bytes(_lnk_bytes(exe, unicode=True))
    yeni = o["programlar"] / "Purrdesk.lnk"
    yeni.write_bytes(_lnk_bytes(exe, unicode=True))
    adlandirilmis = o["masaustu"] / "Benim masam.lnk"  # kullanıcının yeniden adlandırdığı: masa.exe'yi göstermeye devam
    adlandirilmis.write_bytes(_lnk_bytes(exe, unicode=True))

    g = _kos(o)

    assert g.uyarilar == []
    assert not _var(o["a"]["uninst"]) and not _var(o["a"]["urun"]) and not _var(o["a"]["uretici"])
    assert not any(p.exists() for p in eski)
    assert yeni.exists() and adlandirilmis.exists()
    # veri ve kurulum dosyalarına dokunulmaz
    assert sorted(p.name for p in o["hedef"].iterdir()) == [".masa-kurulum", "masa.exe", "uninstall.exe"]


def test_idempotent_ikinci_calisma_is_yapmaz(ortam):
    o = ortam
    _eski_masa_kur(o, o["hedef"])
    (o["masaustu"] / "Masa.lnk").write_bytes(_lnk_bytes(str(o["hedef"] / "masa.exe"), unicode=True))
    assert _kos(o).uyarilar == []
    g2 = _kos(o)
    assert g2.uyarilar == [] and g2.eylemler == []


def test_yarim_gecis_kalan_parca_tamamlanir(ortam):
    """Önceki koşu Uninstall'ı silip ürün anahtarında kesildiyse (elektrik), tekrar çalıştırma kalanı bitirir."""
    o = ortam
    _yaz(o["a"]["urun"], {"": str(o["hedef"]) + "\\"})  # sonda ters bölü: aynı klasör sayılır
    g = _kos(o)
    assert g.uyarilar == [] and not _var(o["a"]["urun"]) and not _var(o["a"]["uretici"])


def test_ayri_canli_masa_kurulumu_korunur(ortam):
    o = ortam
    baska = o["tmp"] / "Başka kullanıcı kopyası" / "Masa"
    baska.mkdir(parents=True)
    (baska / ".masa-kurulum").write_text("masa 0.4.1\n", encoding="utf-8")
    (baska / "uninstall.exe").write_bytes(b"MZ")
    (baska / "masa.exe").write_bytes(b"MZ")
    _eski_masa_kur(o, baska)
    lnk = o["masaustu"] / "Masa.lnk"
    lnk.write_bytes(_lnk_bytes(str(baska / "masa.exe"), unicode=True))  # Türkçe yol: Unicode LinkInfo

    g = _kos(o)

    assert g.uyarilar == []
    assert _var(o["a"]["uninst"]) and _var(o["a"]["urun"]) and lnk.exists()
    assert any("korunuyor" in e for e in g.eylemler)


def test_bayat_kayit_ve_kirik_kisayol_silinir(ortam):
    o = ortam
    yok = o["tmp"] / "silinmiş" / "Masa"
    _eski_masa_kur(o, yok)
    kirik = o["programlar"] / "Masa.lnk"
    kirik.write_bytes(_lnk_bytes(str(yok / "masa.exe"), unicode=True))
    baska_program = o["masaustu"] / "Masa.lnk"  # aynı adlı ama başka bir uygulamayı gösteren kısayol
    baska_program.write_bytes(_lnk_bytes(r"C:\Program Files\Masa Oyunu\oyun.exe"))

    g = _kos(o)

    assert g.uyarilar == []
    assert not _var(o["a"]["uninst"]) and not _var(o["a"]["urun"])
    assert not kirik.exists() and baska_program.exists()


def test_baska_uygulamanin_masa_girdisi_korunur(ortam):
    o = ortam
    _yaz(o["a"]["uninst"], {"DisplayName": "Masa Tenisi Pro", "InstallLocation": str(o["hedef"])})
    _kos(o)
    assert _var(o["a"]["uninst"])


def test_uretici_anahtarinda_baska_alt_anahtar_varsa_korunur(ortam):
    o = ortam
    _eski_masa_kur(o, o["hedef"])
    _yaz(o["a"]["uretici"] + r"\Baska", {"x": "1"})
    _kos(o)
    assert not _var(o["a"]["urun"]) and _var(o["a"]["uretici"] + r"\Baska")


def test_kuru_calisma_hicbir_seyi_degistirmez(ortam):
    o = ortam
    _eski_masa_kur(o, o["hedef"])
    lnk = o["masaustu"] / "Masa.lnk"
    lnk.write_bytes(_lnk_bytes(str(o["hedef"] / "masa.exe"), unicode=True))
    g = _kos(o, kuru=True)
    assert any("sil" in e for e in g.eylemler)
    assert _var(o["a"]["uninst"]) and _var(o["a"]["urun"]) and lnk.exists()


def test_kisa_ad_ve_buyuk_kucuk_harf_ayni_klasor(ortam):
    import ctypes

    o = ortam
    tampon = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(o["hedef"]), tampon, 1024)
    _eski_masa_kur(o, Path(tampon.value.upper()))
    g = _kos(o)
    assert not _var(o["a"]["uninst"]) and not _var(o["a"]["urun"]), g.eylemler


def test_cli_kurulum_olmayan_klasoru_reddeder_ve_kuru_calisir(ortam, tmp_path):
    bos = tmp_path / "bos"
    bos.mkdir()
    cmd = [sys.executable, "-I", "-X", "utf8", str(REPO / "tools" / "ad_gecisi.py")]
    r = subprocess.run([*cmd, "--hedef", str(bos), "--kuru"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 2 and "Purrdesk kurulumu değil" in r.stderr
    # gerçek HKCU'yu yalnız OKUR (--kuru): hiçbir şey silinmez, çıkış 0
    r = subprocess.run([*cmd, "--hedef", str(ortam["hedef"]), "--kuru", "--masaustu", str(ortam["masaustu"]),
                        "--programlar", str(ortam["programlar"])], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
