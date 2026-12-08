"""Masa -> Purrdesk ad geçişi (0.4.2): kurulumdan sonra eski görünür kayıtları temizler. stdlib (+ kaldir.py).

  python tools/ad_gecisi.py --hedef <kurulum klasörü> [--masaustu DIZIN] [--programlar DIZIN] [--kuru]

NSIS (hooks.nsh, NSIS_HOOK_POSTINSTALL) yeni Purrdesk kaydını ve Purrdesk.lnk'yi yazdıktan sonra çağırır. Kurulu Masa
yerinde yükseltildiği için klasör, veri, hook ve görev yolları zaten aynıdır; burada yalnız eski ad kalıntıları silinir:
  - HKCU ...\\Uninstall\\Masa: bu klasörü gösteriyorsa ya da gösterdiği kurulum artık yoksa (bayat) silinir, böylece
    Uygulamalar listesinde iki uygulama görünmez. Hâlâ var olan BAŞKA bir Masa kurulumunun girdisine dokunulmaz.
  - HKCU Software\\Masa\\Masa (eski kurulum yolu + kurucu dili): aynı kuralla silinir; Software\\Masa boş kalırsa o da.
  - Masaüstü ve Başlat menüsündeki Masa.lnk: hedefi bu klasördeyse ya da hedefi masa.exe olup artık yoksa silinir.
    Kullanıcının yeniden adlandırdığı kısayolun adı bilinmez; hedefi masa.exe olduğu için çalışmaya devam eder.
Yalnız HKCU (kurulum currentUser): başka Windows kullanıcısının kaydına dokunulmaz. İdempotent: ikinci çalıştırmada iş
yoktur. Çıkış: 0 tamam, 3 uyarılı (bir kayıt/kısayol silinemedi), 2 kullanım/güvenlik reddi, 1 beklenmeyen hata.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

ARAC_DIR = Path(__file__).resolve().parent
UNINST_MASA = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Masa"
URUN_MASA = r"Software\Masa\Masa"
URETICI_MASA = r"Software\Masa"
ESKI_AD = "Masa"
ESKI_KISAYOL = "Masa.lnk"
ISARET = ".masa-kurulum"


def _kaldir():
    """kaldir.py'nin yol ve .lnk yardımcıları (tek kaynak). runpy/gömülü Python'da sys.path'e bağlı kalmadan yüklenir."""
    spec = importlib.util.spec_from_file_location("_purrdesk_kaldir", ARAC_DIR / "kaldir.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


K = _kaldir()


def _tirnaksiz(deger: str | None) -> str:
    return (deger or "").strip().strip('"').strip()


def _canli_kurulum(yer: str) -> bool:
    """Kayıttaki klasörde hâlâ bir kurulum var mı (kaldırıcı ya da işaret dosyası)."""
    k = Path(yer)
    return (k / "uninstall.exe").is_file() or (k / ISARET).is_file()


class Gecis:
    def __init__(self, hedef: Path, *, kuru: bool, kok=None, uninst: str = UNINST_MASA, urun: str = URUN_MASA,
                 uretici: str = URETICI_MASA) -> None:
        import winreg

        self.wr = winreg
        self.kok = winreg.HKEY_CURRENT_USER if kok is None else kok
        self.hedef = hedef
        self.kuru = kuru
        self.uninst, self.urun, self.uretici = uninst, urun, uretici
        self.eylemler: list[str] = []
        self.uyarilar: list[str] = []

    # ------------------------------------------------------------ kayıt defteri
    def _degerler(self, anahtar: str) -> dict[str, object] | None:
        try:
            with self.wr.OpenKey(self.kok, anahtar) as h:
                sonuc: dict[str, object] = {}
                i = 0
                while True:
                    try:
                        ad, deger, _tur = self.wr.EnumValue(h, i)
                    except OSError:
                        return sonuc
                    sonuc[ad] = deger
                    i += 1
        except FileNotFoundError:
            return None

    def _alt_anahtar_var(self, anahtar: str) -> bool:
        try:
            with self.wr.OpenKey(self.kok, anahtar) as h:
                self.wr.EnumKey(h, 0)
                return True
        except OSError:
            return False

    def _agac_sil(self, anahtar: str) -> None:
        with self.wr.OpenKey(self.kok, anahtar) as h:
            altlar = []
            i = 0
            while True:
                try:
                    altlar.append(self.wr.EnumKey(h, i))
                except OSError:
                    break
                i += 1
        for alt in altlar:
            self._agac_sil(anahtar + "\\" + alt)
        self.wr.DeleteKey(self.kok, anahtar)

    def _karar(self, yer: str, etiket: str) -> bool:
        """Kaydı silmeli mi: bu kurulumu gösteriyor ya da gösterdiği kurulum yok (bayat)."""
        if not yer:
            self.eylemler.append(f"{etiket}: yol yok, bayat sayıldı")
            return True
        if K._norm(yer) == K._norm(self.hedef):
            return True
        if not _canli_kurulum(yer):
            self.eylemler.append(f"{etiket}: gösterdiği kurulum yok (bayat): {yer}")
            return True
        self.eylemler.append(f"{etiket}: ayrı bir Masa kurulumunu gösteriyor, korunuyor: {yer}")
        return False

    def _sil(self, anahtar: str, etiket: str) -> None:
        self.eylemler.append(f"{etiket}: sil")
        if self.kuru:
            return
        try:
            self._agac_sil(anahtar)
        except OSError as exc:
            self.uyarilar.append(f"{etiket} silinemedi: {exc}")

    def kayit_uninstall(self) -> None:
        d = self._degerler(self.uninst)
        if d is None:
            return
        if _tirnaksiz(str(d.get("DisplayName", ""))) != ESKI_AD:
            self.eylemler.append("Uninstall\\Masa: başka bir uygulamaya ait (DisplayName farklı), korunuyor")
            return
        yer = _tirnaksiz(str(d.get("InstallLocation", "")))
        if not yer:
            kaldirici = _tirnaksiz(str(d.get("UninstallString", "")))
            yer = str(Path(kaldirici).parent) if kaldirici else ""
        if self._karar(yer, "Uninstall\\Masa"):
            self._sil(self.uninst, "Uninstall\\Masa")

    def kayit_urun(self) -> None:
        d = self._degerler(self.urun)
        if d is not None and self._karar(_tirnaksiz(str(d.get("", ""))), "Software\\Masa\\Masa"):
            self._sil(self.urun, "Software\\Masa\\Masa")
        if self.kuru:
            return
        bos = self._degerler(self.uretici)
        if bos == {} and not self._alt_anahtar_var(self.uretici):
            self._sil(self.uretici, "Software\\Masa (boş)")

    # ------------------------------------------------------------ kısayollar
    def kisayollar(self, klasorler: list[Path]) -> None:
        exe = self.hedef / "masa.exe"
        for klasor in klasorler:
            lnk = klasor / ESKI_KISAYOL
            if not lnk.is_file():
                continue
            hedefi = K.lnk_hedefi(lnk)
            bu_kurulum = bool(hedefi) and K._metin_hedefte_mi(hedefi, self.hedef)
            bayat = bool(hedefi) and Path(hedefi).name.casefold() == "masa.exe" and not Path(hedefi).is_file()
            if not (bu_kurulum or bayat):
                self.eylemler.append(f"kısayol korunuyor (başka hedef): {lnk} -> {hedefi}")
                continue
            self.eylemler.append(f"kısayol sil ({'bu kurulum' if bu_kurulum else 'bayat'}): {lnk}")
            if self.kuru:
                continue
            try:
                lnk.unlink()
            except OSError as exc:
                self.uyarilar.append(f"{lnk} silinemedi: {exc}")
        if not exe.is_file():
            self.eylemler.append(f"not: {exe} yok (kurulum tamamlanmamış olabilir)")


def _varsayilan_klasorler() -> list[Path]:
    ev = K._ev()
    appdata = Path(os.environ.get("APPDATA") or ev / "AppData" / "Roaming")
    return [ev / "Desktop", appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"]


def calistir(hedef: Path, *, kuru: bool = False, klasorler: list[Path] | None = None, **anahtarlar) -> Gecis:
    g = Gecis(hedef, kuru=kuru, **anahtarlar)
    g.kayit_uninstall()
    g.kayit_urun()
    g.kisayollar(klasorler if klasorler is not None else _varsayilan_klasorler())
    return g


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Purrdesk ad geçişi: eski Masa kayıt ve kısayollarını temizler")
    ap.add_argument("--hedef", type=Path, required=True, help="Purrdesk kurulum klasörü")
    ap.add_argument("--masaustu", type=Path, help="masaüstü klasörü (NSIS $DESKTOP)")
    ap.add_argument("--programlar", type=Path, help="Başlat menüsü Programlar klasörü (NSIS $SMPROGRAMS)")
    ap.add_argument("--kuru", action="store_true", help="yalnız ne yapılacağını yaz")
    a = ap.parse_args(argv)
    if os.name != "nt":
        print("ad_gecisi: yalnız Windows", file=sys.stderr)
        return 2
    hedef = a.hedef
    if not (hedef / ISARET).is_file() and not (hedef / "masa.toml").is_file():
        print(f"ad_gecisi: {hedef} bir Purrdesk kurulumu değil; hiçbir şey yapılmadı", file=sys.stderr)
        return 2
    klasorler = [k for k in (a.masaustu, a.programlar) if k] or None
    try:
        g = calistir(hedef, kuru=a.kuru, klasorler=klasorler)
    except Exception as exc:  # noqa: BLE001 - kurulum adımı: ileti NSIS günlüğüne gider, kurulum sürer
        print(f"ad_gecisi: beklenmeyen hata: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for e in g.eylemler:
        print(f"ad_gecisi: {e}")
    for u in g.uyarilar:
        print(f"ad_gecisi: UYARI: {u}", file=sys.stderr)
    if not g.eylemler:
        print("ad_gecisi: eski Masa kaydı yok")
    return 3 if g.uyarilar else 0


if __name__ == "__main__":
    sys.exit(main())
