"""Masa korumalı güncelleyici (U2): manifest farkı, SQLite online backup, atomik takas, kesinti kütüğü ve --onar.

Kullanım:
  python tools/guncelle.py --hedef <kurulum> --kaynak <yeni_paket> [--zorla] [--kuru]
  python tools/guncelle.py --hedef <kurulum> --onar [--kaynak <yeni_paket>] [--zorla]
  python tools/guncelle.py --hedef <kurulum> --hazirla [--zorla]       # NSIS PREINSTALL
  python tools/guncelle.py --hedef <kurulum> --yerinde [--surum 0.2.0] # NSIS POSTINSTALL

Çıkış kodları: 0 tamam, 1 beklenmeyen hata, 2 doğrulama/disk hatası, 3 kilit meşgul, 4 açık terminal.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import guncelle_kutuk as gk  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402


@dataclass
class GuncellemeSonucu:
    eski_surum: str | None
    yeni_surum: str | None
    eklenen: list[str] = field(default_factory=list)
    guncellenen: list[str] = field(default_factory=list)
    silinen: list[str] = field(default_factory=list)
    degismeyen: list[str] = field(default_factory=list)
    kullanici_yedekleri: list[dict[str, str]] = field(default_factory=list)
    yedek_db: str | None = None
    yeniden_baslat_sil: list[str] = field(default_factory=list)
    uyarilar: list[str] = field(default_factory=list)
    kuru: bool = False
    onarildi: bool = False
    geri_alindi: bool = False


def _hedef_denetle(hedef: Path) -> Path:
    if os.path.abspath(str(hedef)).startswith(("\\\\", "//")):
        raise gs.GuncellemeHatasi(f"UNC/ağ yolu desteklenmez: {hedef}")
    if not hedef.is_dir():
        raise gs.GuncellemeHatasi(f"hedef kurulum klasörü yok: {hedef}")
    if hedef.is_symlink() or (hasattr(hedef, "is_junction") and hedef.is_junction()):
        raise gs.GuncellemeHatasi(f"hedef bir symlink/junction olamaz: {hedef}")
    if (hedef / ".git").exists():
        raise gs.GuncellemeHatasi(f"geliştirme deposu (.git) üzerine güncelleme yapılamaz: {hedef}")
    if not (hedef / ka.ISARET_DOSYASI).is_file():
        # NSIS ilk kurulumda güncelleyiciyi çağırmaz (yalnız $UpdateMode == 1); mevcut kurulum her zaman işaretlidir
        raise gs.GuncellemeHatasi(
            f"{ka.ISARET_DOSYASI} işaret dosyası yok; bu bir Purrdesk kurulumu gibi görünmüyor: {hedef}"
        )
    return Path(os.path.abspath(hedef))


def _kaynak_butunluk_denetle(kaynak: Path, yeni_manifest: dict) -> int:
    toplam = 0
    for rel, meta in yeni_manifest["files"].items():
        p = mf.hedef_yol_coz(kaynak, rel)
        if not p.is_file():
            raise mf.ManifestHatasi(f"paket dosyası eksik: {rel}")
        gercek_sha = mf.sha256_dosya(p)
        if gercek_sha.casefold() != meta["sha256"].casefold():
            raise mf.ManifestHatasi(f"paket dosyası bütünlük hatası ({rel}): SHA-256 uyuşmuyor")
        toplam += p.stat().st_size
    return toplam


ESKI_VARSAYILAN_PORT = 8770
PORT_TASINDI_ISARETI = "# masa: eski varsayılan port = 8770 kullanıcı başına otomatik porta taşındı"
_PORT_SATIRI = re.compile(r"^(\s*)port\s*=\s*(\d+)\s*(#.*)?$")
_BOLUM_SATIRI = re.compile(r"^\s*\[([^\]]+)\]\s*(#.*)?$")


def _cok_satirli_dizge(govde: str, acik: str | None) -> str | None:
    """Satır sonunda hâlâ açık kalan çok satırlı TOML dizgesinin sınırlayıcısı (\"\"\" ya da '''), yoksa None.
    Dizge içindeki `[bölüm]` ya da `port = 8770` satırları ayar sayılmasın diye."""
    i = 0
    while i < len(govde):
        if acik:
            j = govde.find(acik, i)
            if j < 0:
                return acik
            i, acik = j + 3, None
            continue
        adaylar = [(j, d) for d in ('"""', "'''") if (j := govde.find(d, i)) >= 0]
        if not adaylar:
            return None
        j, d = min(adaylar)
        yorum = govde.find("#", i)
        if 0 <= yorum < j:
            return None
        i, acik = j + 3, d
    return acik


def eski_port_satirini_tasi(hedef: Path) -> bool:
    """Yükseltme: eski kurulumların masa.local.toml'a yazdığı varsayılan `[daemon] port = 8770` satırı yorum yapılır;
    daemon kullanıcı başına otomatik port seçer (aynı PC'de iki kullanıcı çakışmaz). Yalnız tam olarak eski varsayılan
    değer: kullanıcı başka port yazdıysa dokunulmaz. Bir kez yapılır (işaret satırı): kullanıcı sonradan 8770'i bilerek
    geri yazarsa bir daha değiştirilmez. Dönüş: dosya değişti."""
    yol = hedef / "masa.local.toml"
    try:
        ham = yol.read_bytes()
    except OSError:
        return False
    try:
        metin = ham.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    if PORT_TASINDI_ISARETI in metin:
        return False
    satirlar = metin.splitlines(keepends=True)
    bolum, degisti, dizge = None, False, None
    for i, satir in enumerate(satirlar):
        govde = satir.rstrip("\r\n")
        if dizge is not None:  # çok satırlı dizgenin içi: bölüm/anahtar değil
            dizge = _cok_satirli_dizge(govde, dizge)
            continue
        dizge = _cok_satirli_dizge(govde, None)
        if m := _BOLUM_SATIRI.match(govde):
            bolum = m.group(1).strip()
            continue
        m = _PORT_SATIRI.match(govde)
        if bolum == "daemon" and m and int(m.group(2)) == ESKI_VARSAYILAN_PORT:
            son = satir[len(govde):] or "\n"
            satirlar[i] = f"{m.group(1)}{PORT_TASINDI_ISARETI}{son}{m.group(1)}# {govde.strip()}{son}"
            degisti = True
    if not degisti:
        return False
    gecici = yol.with_name(f"{yol.name}.{os.getpid()}.tmp")
    try:
        on_ek = b"\xef\xbb\xbf" if ham.startswith(b"\xef\xbb\xbf") else b""
        gecici.write_bytes(on_ek + "".join(satirlar).encode("utf-8"))
        os.replace(gecici, yol)
    finally:
        with contextlib.suppress(OSError):
            gecici.unlink()
    return True


def _isaret_ve_durum_muhurle(hedef: Path, yeni_surum: str) -> None:
    isaret = hedef / ka.ISARET_DOSYASI
    gecici = isaret.with_name(f"{isaret.name}.{os.getpid()}.tmp")
    try:
        gecici.write_text(f"masa {yeni_surum}\n", encoding="utf-8")
        os.replace(gecici, isaret)
    finally:
        with contextlib.suppress(OSError):
            gecici.unlink()
    durum_y = ka.durum_yolu(hedef)
    veri = ka.oku(durum_y)
    veri["adimlar"]["dosyalar"].update(
        durum=ka.TAMAM, parmak_izi=yeni_surum, zaman=ka.simdi(), hata=None, pid=None
    )
    ka.atomik_yaz(durum_y, veri)


def _eski_gecicileri_temizle(eski_kayit: list[dict[str, str]], yeniden_baslat: list[str], hedef: Path) -> None:
    for kayit in eski_kayit:
        p = Path(kayit["eski"])
        # Kütük elle bozulmuş olabilir: yalnız hedef içinde ve güncelleyicinin `.eski_<etiket>` desenindekiler silinir
        if not gs.ESKI_GECICI_RE.search(p.name) or not gs.yol_icinde(p, hedef) or gs.bag_mi(p) or not p.exists():
            continue
        gs.salt_okunur_kaldir(p)
        try:
            p.unlink()
        except OSError:
            if gs.yeniden_baslatta_sil(p) and str(p) not in yeniden_baslat:
                yeniden_baslat.append(str(p))


def _eski_harita_kur(eski_manifest: dict | None) -> dict[str, tuple[str, dict]]:
    if eski_manifest is None:
        return {}
    return {mf.yol_anahtari(yol): (yol, meta) for yol, meta in eski_manifest["files"].items()}


def _dosya_uygula(
    *,
    hedef: Path,
    kaynak: Path,
    yeni_manifest: dict,
    eski_harita: dict[str, tuple[str, dict]],
    hedef_yollar: tuple[str, ...],
    etiket: str,
    kutuk: dict,
    sonuc: GuncellemeSonucu,
    eklenen_kume: set[str],
    dosya_kancasi: Callable[[str], None] | None,
) -> dict:
    eski_kayit: list[dict[str, str]] = kutuk["eski_dosyalar"]
    for rel in hedef_yollar:
        meta = yeni_manifest["files"][rel]
        yeni_sha = meta["sha256"].casefold()
        hedef_dosya = mf.hedef_yol_coz(hedef, rel)
        kaynak_dosya = mf.hedef_yol_coz(kaynak, rel)
        anahtar = mf.yol_anahtari(rel)

        if hedef_dosya.is_file():
            disk_sha = mf.sha256_dosya(hedef_dosya).casefold()
            if disk_sha == yeni_sha:
                sonuc.degismeyen.append(rel)
                if rel not in kutuk["tamamlanan_dosyalar"]:
                    kutuk["tamamlanan_dosyalar"].append(rel)
                continue
            eski_bilgi = eski_harita.get(anahtar)
            # Eski manifest yoksa (U2 öncesi kurulum) diskteki farklı dosya kullanıcı değişikliği sayılır
            if eski_bilgi is None or disk_sha != eski_bilgi[1]["sha256"].casefold():
                yedek = gs.kullanici_yedek_al(hedef_dosya, etiket=etiket)
                kay = {"yol": rel, "yedek": yedek.relative_to(hedef).as_posix()}
                sonuc.kullanici_yedekleri.append(kay)
                kutuk["kullanici_yedekleri"].append(kay)
                sonuc.uyarilar.append(f"kullanıcı değişikliği yedeklendi: {rel} -> {yedek.name}")

        gs.atomik_yerlestir(
            kaynak_dosya, hedef_dosya, etiket=etiket, eski_kayit=eski_kayit, beklenen_sha256=yeni_sha
        )
        if rel in eklenen_kume:
            sonuc.eklenen.append(rel)
        else:
            sonuc.guncellenen.append(rel)
        if rel not in kutuk["tamamlanan_dosyalar"]:
            kutuk["tamamlanan_dosyalar"].append(rel)
        kutuk = gk.kutuk_yaz(hedef, kutuk)
        if dosya_kancasi is not None:
            dosya_kancasi(rel)
    return kutuk


def _klasore_donusen_yetimler(silinecek: tuple[str, ...], yeni_yollar: list[str]) -> tuple[str, ...]:
    """Silinecek eski dosyalardan, yeni bir dosyanın üst klasör yolunu tutanlar."""
    ustler: set[str] = set()
    for rel in yeni_yollar:
        parcalar = rel.split("/")
        for i in range(1, len(parcalar)):
            ustler.add(mf.yol_anahtari("/".join(parcalar[:i])))
    return tuple(rel for rel in silinecek if mf.yol_anahtari(rel) in ustler)


def _yetimleri_temizle(
    *,
    hedef: Path,
    silinecek: tuple[str, ...],
    eski_harita: dict[str, tuple[str, dict]],
    etiket: str,
    eski_kayit: list[dict[str, str]],
    sonuc: GuncellemeSonucu,
) -> None:
    for rel in silinecek:
        # Dosya bazlı hata güncellemeyi durdurmaz (manifest yeni sürüme yazıldı; takılırsa --onar da takılırdı)
        try:
            hedef_dosya = mf.hedef_yol_coz(hedef, rel)
            if not os.path.lexists(hedef_dosya):
                continue
            if hedef_dosya.is_dir() and not os.path.islink(hedef_dosya):
                continue  # eski dosya yolu yeni sürümde klasör oldu (içi yeni dosyalar): yetim değil
            eski_bilgi = eski_harita.get(mf.yol_anahtari(rel))
            if hedef_dosya.is_file() and eski_bilgi is not None and not gs.turev_mi(rel):
                if mf.sha256_dosya(hedef_dosya).casefold() != eski_bilgi[1]["sha256"].casefold():
                    yedek = gs.kullanici_yedek_al(hedef_dosya, etiket=etiket)
                    sonuc.kullanici_yedekleri.append({"yol": rel, "yedek": yedek.relative_to(hedef).as_posix()})
                    sonuc.uyarilar.append(f"yetim dosyadaki kullanıcı değişikliği yedeklendi: {rel} -> {yedek.name}")
            if gs.dosya_sil_guvenli(
                hedef_dosya, etiket=etiket, yeniden_baslat=sonuc.yeniden_baslat_sil, eski_kayit=eski_kayit
            ):
                sonuc.silinen.append(rel)
        except (mf.ManifestHatasi, OSError) as exc:
            sonuc.uyarilar.append(f"yetim dosya silinemedi, atlandı: {rel} ({exc})")


def _guncelle_kilit_icinde(
    hedef: Path,
    kaynak: Path,
    *,
    zorla: bool,
    kuru: bool,
    ek_bos_alan: int,
    onay_sor: Callable[[list[str]], bool] | None,
    dosya_kancasi: Callable[[str], None] | None,
    onarim_modu: bool,
) -> GuncellemeSonucu:
    yeni_manifest = mf.manifest_oku(kaynak / mf.MANIFEST_DOSYASI)
    paket_boyutu = _kaynak_butunluk_denetle(kaynak, yeni_manifest)

    onceki_kutuk = gk.kutuk_oku(hedef)
    yarim = gk.yarim_kalmis_mi(onceki_kutuk)
    uyarilar: list[str] = []

    eski_manifest: dict | None = None
    if yarim:
        eski_manifest = gk.eski_manifest_yukle(hedef)
    if eski_manifest is None and (hedef / mf.MANIFEST_DOSYASI).is_file():
        eski_manifest = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)
    if eski_manifest is None:
        uyarilar.append("mevcut kurulumda manifest.json yok (eski sürüm); yetim silme atlandı")

    fark = mf.manifest_farki(eski_manifest, yeni_manifest)
    eski_surum = eski_manifest["version"] if eski_manifest else (onceki_kutuk.get("eski_surum") if yarim else None)
    sonuc = GuncellemeSonucu(
        eski_surum=eski_surum,
        yeni_surum=yeni_manifest["version"],
        degismeyen=list(fark.degismeyen),
        uyarilar=uyarilar,
        kuru=kuru,
        onarildi=onarim_modu or yarim,
    )
    od_uyari = gs.onedrive_uyarisi(hedef)
    if od_uyari:
        sonuc.uyarilar.append(od_uyari)
    gs.bos_alan_denetle(hedef, paket_boyutu, ek_bayt=ek_bos_alan)

    if kuru:
        sonuc.eklenen = list(fark.eklenecek)
        sonuc.guncellenen = list(fark.guncellenecek)
        sonuc.silinen = list(fark.silinecek)
        return sonuc

    gk.gecici_dosyalari_temizle(hedef)
    sonuc.uyarilar.extend(gs.surecleri_durdur(hedef, zorla=zorla, onay_sor=onay_sor))

    etiket = gs.benzersiz_etiket()
    if yarim and onceki_kutuk is not None:
        kutuk = dict(onceki_kutuk)
        kutuk["kaynak"] = str(kaynak)
        kutuk["yeni_surum"] = yeni_manifest["version"]
        kutuk["hata"] = None
    else:
        kutuk = gk.yeni_kutuk(
            islem_id=etiket, eski_surum=eski_surum, yeni_surum=yeni_manifest["version"], kaynak=kaynak
        )
        gk.eski_manifest_sakla(hedef, eski_manifest)
    kutuk = gk.kutuk_yaz(hedef, kutuk)

    try:
        # Yedek zaten bu yarım işlemde alındıysa tekrar alma (idempotent onarım)
        mevcut_yedek = kutuk.get("yedek_db")
        if mevcut_yedek and (hedef / mevcut_yedek).is_file():
            sonuc.yedek_db = mevcut_yedek
        else:
            yedek_db = gs.sqlite_yedekle(hedef, eski_surum or "eski", etiket=etiket)
            if yedek_db is not None:
                sonuc.yedek_db = yedek_db.relative_to(hedef).as_posix()
                kutuk["yedek_db"] = sonuc.yedek_db
        kutuk["durum"] = gk.ASAMA_YEDEK
        kutuk = gk.kutuk_yaz(hedef, kutuk)

        eski_harita = _eski_harita_kur(eski_manifest)
        eklenen_kume = set(fark.eklenecek)
        yazilacak = list(fark.eklenecek) + list(fark.guncellenecek)
        for rel in list(sonuc.degismeyen):
            p = mf.hedef_yol_coz(hedef, rel)
            if not p.is_file() or mf.sha256_dosya(p).casefold() != yeni_manifest["files"][rel]["sha256"].casefold():
                sonuc.degismeyen.remove(rel)
                yazilacak.append(rel)

        kutuk["durum"] = gk.ASAMA_TASIYOR
        kutuk = gk.kutuk_yaz(hedef, kutuk)
        # Eski sürümde dosya olan yol yenide klasör olduysa (tools/foo -> tools/foo/bar.py) yerleştirme mkdir'de
        # FileExistsError ile düşüyor, kurulum yarım kalıyor ve --onar da aynı yerde takılıyordu: bu yetimler önce.
        engel = _klasore_donusen_yetimler(fark.silinecek, yazilacak)
        if engel and eski_manifest is not None:
            _yetimleri_temizle(hedef=hedef, silinecek=engel, eski_harita=eski_harita, etiket=etiket,
                               eski_kayit=kutuk["eski_dosyalar"], sonuc=sonuc)
        kutuk = _dosya_uygula(
            hedef=hedef,
            kaynak=kaynak,
            yeni_manifest=yeni_manifest,
            eski_harita=eski_harita,
            hedef_yollar=tuple(yazilacak),
            etiket=etiket,
            kutuk=kutuk,
            sonuc=sonuc,
            eklenen_kume=eklenen_kume,
            dosya_kancasi=dosya_kancasi,
        )

        for eski_rel, yeni_rel in fark.ad_degisen.items():
            try:
                ep = mf.hedef_yol_coz(hedef, eski_rel)
                yp = mf.hedef_yol_coz(hedef, yeni_rel)
                if ep.is_file():
                    os.replace(ep, yp)
            except (mf.ManifestHatasi, OSError) as exc:
                sonuc.uyarilar.append(f"ad değişikliği uygulanamadı, atlandı: {eski_rel} ({exc})")

        mf.manifest_yaz(hedef / mf.MANIFEST_DOSYASI, yeni_manifest)

        kutuk["durum"] = gk.ASAMA_YETIM
        kutuk = gk.kutuk_yaz(hedef, kutuk)
        if eski_manifest is not None:
            _yetimleri_temizle(
                hedef=hedef,
                silinecek=fark.silinecek,
                eski_harita=eski_harita,
                etiket=etiket,
                eski_kayit=kutuk["eski_dosyalar"],
                sonuc=sonuc,
            )
            kutuk["silinen_yetimler"] = list(sonuc.silinen)

        _eski_gecicileri_temizle(kutuk["eski_dosyalar"], sonuc.yeniden_baslat_sil, hedef)
        gs.bos_dizinleri_temizle(hedef, yeni_manifest.get("managed_directories", mf.VARSAYILAN_YONETILEN))
        with contextlib.suppress(OSError):
            if eski_port_satirini_tasi(hedef):
                sonuc.uyarilar.append("masa.local.toml: eski varsayılan port 8770 kullanıcı başına otomatik porta taşındı")
        _isaret_ve_durum_muhurle(hedef, yeni_manifest["version"])
        gk.eski_manifest_temizle(hedef)
        kutuk["durum"] = gk.ASAMA_TAMAM
        kutuk["hata"] = None
        gk.kutuk_yaz(hedef, kutuk)
        return sonuc
    except Exception as exc:
        kutuk["durum"] = gk.ASAMA_HATA
        kutuk["hata"] = f"{type(exc).__name__}: {exc}"[:1000]
        with contextlib.suppress(OSError):
            gk.kutuk_yaz(hedef, kutuk)
        raise


def guncelle(
    hedef: Path,
    kaynak: Path,
    *,
    zorla: bool = False,
    kuru: bool = False,
    ek_bos_alan: int = gs.VARSAYILAN_EK_BOS_ALAN,
    onay_sor: Callable[[list[str]], bool] | None = None,
    dosya_kancasi: Callable[[str], None] | None = None,
) -> GuncellemeSonucu:
    """Kurulum klasörünü `kaynak` paketindeki manifest.json'a göre korumalı biçimde günceller."""
    hedef = _hedef_denetle(Path(hedef))
    kaynak = Path(os.path.abspath(kaynak))
    if not kaynak.is_dir():
        raise gs.GuncellemeHatasi(f"kaynak paket klasörü yok: {kaynak}")
    with ka.kurulum_kilidi(hedef):
        return _guncelle_kilit_icinde(
            hedef, kaynak, zorla=zorla, kuru=kuru, ek_bos_alan=ek_bos_alan,
            onay_sor=onay_sor, dosya_kancasi=dosya_kancasi, onarim_modu=False,
        )


def onar(
    hedef: Path,
    kaynak: Path | None = None,
    *,
    zorla: bool = False,
    ek_bos_alan: int = gs.VARSAYILAN_EK_BOS_ALAN,
    onay_sor: Callable[[list[str]], bool] | None = None,
) -> GuncellemeSonucu:
    """Yarıda kesilen güncellemeyi idempotent olarak tamamlar (rollforward) veya kaynak yoksa geri alır (rollback)."""
    hedef = _hedef_denetle(Path(hedef))
    with ka.kurulum_kilidi(hedef):
        gk.gecici_dosyalari_temizle(hedef)
        kutuk = gk.kutuk_oku(hedef)
        if not gk.yarim_kalmis_mi(kutuk):
            if kaynak is not None:
                return _guncelle_kilit_icinde(
                    hedef, Path(os.path.abspath(kaynak)), zorla=zorla, kuru=False,
                    ek_bos_alan=ek_bos_alan, onay_sor=onay_sor, dosya_kancasi=None, onarim_modu=True,
                )
            mevcut = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI) if (hedef / mf.MANIFEST_DOSYASI).is_file() else None
            surum = mevcut["version"] if mevcut else None
            return GuncellemeSonucu(eski_surum=surum, yeni_surum=surum, onarildi=False)

        assert kutuk is not None
        kaynak_aday = kaynak or (Path(kutuk["kaynak"]) if kutuk.get("kaynak") else None)
        if kaynak_aday is not None and (Path(kaynak_aday) / mf.MANIFEST_DOSYASI).is_file():
            return _guncelle_kilit_icinde(
                hedef, Path(os.path.abspath(kaynak_aday)), zorla=zorla, kuru=False,
                ek_bos_alan=ek_bos_alan, onay_sor=onay_sor, dosya_kancasi=None, onarim_modu=True,
            )

        # Kaynak paket yok: manifest.json'ı GERİ ÇEKME (NSIS yeni dosyaları çıkarmış olabilir); kütüğü tutarlı kıl,
        # diskin gerçek durumunu doğrula. Tamamlama kurulumun --yerinde adımına ya da tam paketli --onar'a kalır.
        uyarilar = _kaynaksiz_dogrula(hedef, kutuk)
        kutuk["durum"] = gk.ASAMA_HATA
        kutuk["hata"] = "kaynak paket yok; manifest değiştirilmedi, disk doğrulandı (tamamlamak için paketle --onar)"
        gk.kutuk_yaz(hedef, kutuk)
        return GuncellemeSonucu(
            eski_surum=kutuk.get("eski_surum"),
            yeni_surum=kutuk.get("yeni_surum") or kutuk.get("eski_surum"),
            uyarilar=["kaynak paket bulunamadı; manifest.json korundu", *uyarilar],
            onarildi=False,
        )


# Bilinen varsayılan şablon dosyalarının SHA-256'sı (satır sonu normalize edilmiş: CRLF -> LF). U2 öncesi kurulumda
# eski manifest olmadığından "kullanıcı değiştirdi mi" sorusu buna karşı cevaplanır; mtime'a güvenilmez.
# Şablon değişirse eski sha KALIR, yenisi eklenir (test_u2_denetim2 güncel şablonu kontrol eder).
BILINEN_SABLON_SHA256: dict[str, frozenset[str]] = {
    "masa.toml": frozenset({
        "174bdaec025cbe55cf7d172b4043d20de1adc066b16cc1f7f8dd190a644e4910",  # 0.4.1 ve öncesi (port = 8770)
        "dac8fb9578a8a80a798b580cd9fb55ed215f1ce812a2bbe42dc6c34fb4bdc31f",  # kullanıcı başına otomatik port (port satırı yok)
        "eea9b1e29ff4c6b681b467efa3a608fc28ae0758d0679ad1b06c43ef67ef3655",  # 0.4.5+ ([seal], [notes], opencode/codex/claude-* profilleri, [[templates]])
        "0d2fe79da072064fdbce7517501e5886f016d5ee3a0776a690573369253cdaf1",  # 0.5.0 rol profilleri (plan/uygula/incele, [[templates]])
        "d2161489a1970c8ff3e1b25970c0c6a2ffbb1155fe4c925cbb4776a3e86bcb1f",  # 0.7.0-A sadeleştirme ([daily_brief] ve [notes] kaldırıldı)
        "1d7e3a57f0f3907930cb92feb1a926d30b220cf2085dae260b64ef6223c87744",  # 0.7.0 iki dilli başlatma şablonları (label_en, prompt_en)
        "807690b8813d47a9dc07f91077da832037d57e29f9ab48933f53bc23e07f087b",  # 0.7.1 codex-surdur profili
        "32328ce9d8a6b3b0874669f548274df4afb9949022f2965f2a1a3fc4055f7c8d",  # 0.7.5 claude-duzenle-ilk profili
    }),
}


def _sablon_sha(yol: Path) -> str:
    h = hashlib.sha256()
    h.update(yol.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


_YEDEKLENEN_UZANTILAR = frozenset(
    {".py", ".toml", ".json", ".md", ".txt", ".cmd", ".bat", ".ps1", ".js", ".ts", ".tsx", ".css", ".html",
     ".yaml", ".yml", ".ini", ".cfg"}
)
_YEDEK_ATLANAN_DIZINLER = frozenset({"runtime", "wheels"})
_YEDEK_BOYUT_SINIRI = 2 * 1024 * 1024
_YEDEK_ZAMAN_TOLERANSI_SN = 2.0


def _yedek_adayi_mi(ad: str) -> bool:
    return not (ad.endswith(".yedek") or gs.YENI_GECICI_RE.search(ad) or gs.ESKI_GECICI_RE.search(ad))


def _manifestsiz_adaylar(hedef: Path) -> list[tuple[str, Path]]:
    """U2 öncesi kurulum: işaretten sonra değiştirilmiş küçük metin/ayar dosyaları (SHA referansı yoktur)."""
    try:
        esik = (hedef / ka.ISARET_DOSYASI).stat().st_mtime + _YEDEK_ZAMAN_TOLERANSI_SN
    except OSError:
        return []
    gezilecek: list[tuple[Path, list[str]]] = []
    with contextlib.suppress(OSError):
        gezilecek.append((hedef, [a.name for a in hedef.iterdir() if a.is_file() and not gs.bag_mi(a)]))
    for ad in mf.VARSAYILAN_YONETILEN:
        kok = hedef / ad
        if ad in _YEDEK_ATLANAN_DIZINLER or not kok.is_dir() or gs.bag_mi(kok):
            continue
        for cur, altlar, adlar in os.walk(kok, followlinks=False):
            altlar[:] = [a for a in altlar if not gs.bag_mi(os.path.join(cur, a))]
            gezilecek.append((Path(cur), list(adlar)))
    adaylar: list[tuple[str, Path]] = []
    for cur_p, adlar in gezilecek:
        for ad in adlar:
            p = cur_p / ad
            rel = p.relative_to(hedef).as_posix()
            if rel in BILINEN_SABLON_SHA256:
                # Şablon dosyası: mtime değil içerik karşılaştırılır (şablondan farklıysa kullanıcı düzenlemiştir)
                with contextlib.suppress(OSError):
                    if _sablon_sha(p) not in BILINEN_SABLON_SHA256[rel]:
                        adaylar.append((rel, p))
                continue
            if (
                p.suffix.casefold() not in _YEDEKLENEN_UZANTILAR
                or not _yedek_adayi_mi(ad)
                or rel.casefold() == mf.MANIFEST_DOSYASI
                or mf.korunan_yol_mu(rel)
            ):
                continue
            with contextlib.suppress(OSError):
                st = p.stat()
                if st.st_mtime > esik and st.st_size <= _YEDEK_BOYUT_SINIRI:
                    adaylar.append((rel, p))
    return adaylar


def _kullanici_degisikliklerini_yedekle(hedef: Path, eski_m: dict | None, etiket: str) -> list[dict[str, str]]:
    """Yeni dosyalar çıkarılmadan önce kullanıcı değişikliklerini yedekler (NSIS PREINSTALL).

    Eski manifest varsa: diskteki SHA-256 manifesttekinden farklı olan her dosya. Yoksa: `_manifestsiz_adaylar`.
    """
    adaylar: list[tuple[str, Path]] = []
    if eski_m is not None:
        for rel, meta in eski_m["files"].items():
            if gs.turev_mi(rel):
                continue
            try:
                p = mf.hedef_yol_coz(hedef, rel)
            except mf.ManifestHatasi:
                continue
            if p.is_file() and not gs.bag_mi(p) and mf.sha256_dosya(p).casefold() != meta["sha256"].casefold():
                adaylar.append((rel, p))
    else:
        adaylar = _manifestsiz_adaylar(hedef)
    yedekler: list[dict[str, str]] = []
    for rel, p in adaylar:
        yedek = gs.kullanici_yedek_al(p, etiket=etiket)
        yedekler.append({"yol": rel, "yedek": yedek.relative_to(hedef).as_posix()})
    return yedekler


def _yarim_kullanici_yedekle(hedef: Path, eski_m: dict | None, kutuk: dict, etiket: str) -> list[dict[str, str]]:
    """Yarım kalmış hazırlık yeniden çalışırken araya giren kullanıcı düzenlemelerini yedekler.

    Saklı eski manifestteki dosyalardan, diskteki SHA-256'sı hem eski manifestten hem de diskteki (NSIS'in çıkardığı
    olası yeni) manifestten farklı olanlar yedeklenir: yeni sürümün yarım çıkarılmış dosyaları kullanıcı değişikliği
    sayılmaz. Aynı içerik için önceden yedek alınmışsa tekrarlanmaz.
    """
    if eski_m is None:
        return []
    yeni_dosyalar: dict = {}
    with contextlib.suppress(mf.ManifestHatasi, OSError):
        if (hedef / mf.MANIFEST_DOSYASI).is_file():
            yeni_dosyalar = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)["files"]
    onceki = {k["yol"]: k["yedek"] for k in kutuk.get("kullanici_yedekleri") or []}
    yedekler: list[dict[str, str]] = []
    for rel, meta in eski_m["files"].items():
        if gs.turev_mi(rel):
            continue
        try:
            p = mf.hedef_yol_coz(hedef, rel)
        except mf.ManifestHatasi:
            continue
        if not p.is_file() or gs.bag_mi(p):
            continue
        sha = mf.sha256_dosya(p).casefold()
        if sha == meta["sha256"].casefold() or sha == str(yeni_dosyalar.get(rel, {}).get("sha256", "")).casefold():
            continue
        eski_yedek = onceki.get(rel)
        if eski_yedek and (hedef / eski_yedek).is_file() and mf.sha256_dosya(hedef / eski_yedek).casefold() == sha:
            continue
        yedek = gs.kullanici_yedek_al(p, etiket=etiket)
        yedekler.append({"yol": rel, "yedek": yedek.relative_to(hedef).as_posix()})
    return yedekler


def _kaynaksiz_dogrula(hedef: Path, kutuk: dict) -> list[str]:
    """Kaynak paket yokken güvenli onarım: manifest.json'a DOKUNMAZ; yalnız kaybolmuş `.eski_` takaslarını geri getirir
    ve diskteki gerçek durumu (manifest.json'a göre) doğrulayıp uyuşmazlıkları raporlar."""
    uyarilar: list[str] = []
    geri = gk.eski_dosyalari_geri_al(hedef, list(kutuk.get("eski_dosyalar") or []), yalniz_eksik=True)
    if geri:
        uyarilar.append(f"kaybolmuş {len(geri)} dosya .eski_ takasından geri getirildi")
    yol = hedef / mf.MANIFEST_DOSYASI
    if yol.is_file():
        try:
            m = mf.manifest_oku(yol)
        except mf.ManifestHatasi as exc:
            return [*uyarilar, f"manifest.json okunamadı, disk doğrulaması atlandı: {exc}"]
        sorunlu: list[str] = []
        for rel, meta in m["files"].items():
            try:
                p = mf.hedef_yol_coz(hedef, rel)
                if not p.is_file() or mf.sha256_dosya(p).casefold() != meta["sha256"].casefold():
                    sorunlu.append(rel)
            except (mf.ManifestHatasi, OSError):
                sorunlu.append(rel)
        if sorunlu:
            uyarilar.append(
                f"diskte manifest (sürüm {m['version']}) ile uyuşmayan {len(sorunlu)} dosya "
                f"(ör. {', '.join(sorunlu[:3])}); tam paketle `--onar --kaynak <paket>` çalıştırın"
            )
    return uyarilar


def hazirla(hedef: Path, *, zorla: bool = True, hedef_surum: str | None = None) -> GuncellemeSonucu:
    """NSIS PREINSTALL kancası: süreçleri durdurur, SQLite yedeği alır, manifesti saklar, kullanıcı değişikliklerini yedekler.

    Yarım kalmış önceki hazırlık varsa (kütük yarım ya da saklı eski manifest var) kurulum kilitlenmez: durum EZİLMEDEN
    kaldığı yerden sürer. Aynı hedef sürümse doğrudan devam; farklı/bilinmeyen sürümse önce kaynaksız güvenli onarım
    (disk doğrulaması) yapılır. Saklı eski manifest ve ilk yedekler korunur; yarım çıkarılmış yeni dosyalar
    kullanıcı değişikliği sanılıp yedeklenmez.
    """
    hedef = _hedef_denetle(Path(hedef))
    with ka.kurulum_kilidi(hedef):
        onceki = gk.kutuk_oku(hedef)
        yarim = gk.yarim_kalmis_mi(onceki)
        if yarim or gk.eski_manifest_yolu(hedef).exists():
            uyarilar = gs.surecleri_durdur(hedef, zorla=zorla)
            kutuk = dict(onceki) if yarim and onceki is not None else gk.yeni_kutuk(
                islem_id=gs.benzersiz_etiket(), eski_surum=None, yeni_surum=hedef_surum, kaynak=None
            )
            eski_m = gk.eski_manifest_yukle(hedef)
            if eski_m is not None and not kutuk.get("eski_surum"):
                kutuk["eski_surum"] = eski_m["version"]
            if yarim and (hedef_surum is None or kutuk.get("yeni_surum") != hedef_surum):
                uyarilar.append("yarım kalmış güncelleme farklı/bilinmeyen sürüm için: önce güvenli onarım yapıldı")
                uyarilar.extend(_kaynaksiz_dogrula(hedef, kutuk))
            else:
                uyarilar.append("yarım kalmış güncelleme aynı sürüm için kaldığı yerden sürüyor")
            if hedef_surum:
                kutuk["yeni_surum"] = hedef_surum
            yeni_yedekler = _yarim_kullanici_yedekle(hedef, eski_m, kutuk, gs.benzersiz_etiket())
            kutuk["kullanici_yedekleri"] = [*(kutuk.get("kullanici_yedekleri") or []), *yeni_yedekler]
            uyarilar.extend(f"kullanıcı değişikliği yedeklendi: {k['yol']} -> {k['yedek']}" for k in yeni_yedekler)
            if not (kutuk.get("yedek_db") and (hedef / kutuk["yedek_db"]).is_file()):
                yedek = gs.sqlite_yedekle(hedef, kutuk.get("eski_surum") or "eski", etiket=gs.benzersiz_etiket())
                kutuk["yedek_db"] = yedek.relative_to(hedef).as_posix() if yedek else None
            kutuk["durum"] = gk.ASAMA_YEDEK
            kutuk["hata"] = None
            gk.kutuk_yaz(hedef, kutuk)
            return GuncellemeSonucu(
                eski_surum=kutuk.get("eski_surum"), yeni_surum=hedef_surum, yedek_db=kutuk.get("yedek_db"),
                uyarilar=uyarilar, onarildi=True, kullanici_yedekleri=yeni_yedekler,
            )
        eski_m = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI) if (hedef / mf.MANIFEST_DOSYASI).is_file() else None
        eski_surum = eski_m["version"] if eski_m else None
        uyarilar = gs.surecleri_durdur(hedef, zorla=zorla)
        etiket = gs.benzersiz_etiket()
        yedekler = _kullanici_degisikliklerini_yedekle(hedef, eski_m, etiket)
        gk.eski_manifest_sakla(hedef, eski_m)
        kutuk = gk.yeni_kutuk(islem_id=etiket, eski_surum=eski_surum, yeni_surum=hedef_surum, kaynak=None)
        kutuk["kullanici_yedekleri"] = list(yedekler)
        yedek = gs.sqlite_yedekle(hedef, eski_surum or "eski", etiket=etiket)
        yedek_rel = yedek.relative_to(hedef).as_posix() if yedek else None
        kutuk["yedek_db"] = yedek_rel
        kutuk["durum"] = gk.ASAMA_YEDEK
        gk.kutuk_yaz(hedef, kutuk)
        uyarilar.extend(f"kullanıcı değişikliği yedeklendi: {k['yol']} -> {k['yedek']}" for k in yedekler)
        return GuncellemeSonucu(
            eski_surum=eski_surum, yeni_surum=hedef_surum, yedek_db=yedek_rel, uyarilar=uyarilar,
            kullanici_yedekleri=yedekler,
        )


def yerinde_tamamla(hedef: Path, *, surum: str | None = None, zorla: bool = True) -> GuncellemeSonucu:
    """NSIS POSTINSTALL güncelleme kancası: çıkarılmış yeni manifest ile saklı eski manifest farkından yetimleri temizler."""
    hedef = _hedef_denetle(Path(hedef))
    with ka.kurulum_kilidi(hedef):
        gk.gecici_dosyalari_temizle(hedef)
        yeni_m = mf.manifest_oku(hedef / mf.MANIFEST_DOSYASI)
        eski_m = gk.eski_manifest_yukle(hedef)
        kutuk = gk.kutuk_oku(hedef) or gk.yeni_kutuk(
            islem_id=gs.benzersiz_etiket(), eski_surum=eski_m["version"] if eski_m else None,
            yeni_surum=surum or yeni_m["version"], kaynak=None,
        )
        etiket = gs.benzersiz_etiket()
        sonuc = GuncellemeSonucu(eski_surum=eski_m["version"] if eski_m else None, yeni_surum=surum or yeni_m["version"])
        if not (kutuk.get("yedek_db") and (hedef / kutuk["yedek_db"]).is_file()):
            yedek = gs.sqlite_yedekle(hedef, sonuc.eski_surum or "eski", etiket=etiket)
            if yedek is not None:
                sonuc.yedek_db = yedek.relative_to(hedef).as_posix()
                kutuk["yedek_db"] = sonuc.yedek_db
        if eski_m is not None:
            fark = mf.manifest_farki(eski_m, yeni_m)
            _yetimleri_temizle(
                hedef=hedef, silinecek=fark.silinecek, eski_harita=_eski_harita_kur(eski_m),
                etiket=etiket, eski_kayit=kutuk["eski_dosyalar"], sonuc=sonuc,
            )
        _eski_gecicileri_temizle(kutuk["eski_dosyalar"], sonuc.yeniden_baslat_sil, hedef)
        gs.bos_dizinleri_temizle(hedef, yeni_m.get("managed_directories", mf.VARSAYILAN_YONETILEN))
        with contextlib.suppress(OSError):
            if eski_port_satirini_tasi(hedef):
                sonuc.uyarilar.append("masa.local.toml: eski varsayılan port 8770 kullanıcı başına otomatik porta taşındı")
        _isaret_ve_durum_muhurle(hedef, surum or yeni_m["version"])
        gk.eski_manifest_temizle(hedef)
        kutuk["yeni_surum"] = surum or yeni_m["version"]
        kutuk["silinen_yetimler"] = list(sonuc.silinen)
        kutuk["durum"] = gk.ASAMA_TAMAM
        kutuk["hata"] = None
        gk.kutuk_yaz(hedef, kutuk)
        return sonuc


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, OSError):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Masa korumalı güncelleme aracı (U2)")
    ap.add_argument("--hedef", type=Path, required=True, help="mevcut Masa kurulum klasörü")
    ap.add_argument("--kaynak", type=Path, default=None, help="yeni sürüm paket klasörü (manifest.json içeren)")
    ap.add_argument("--surum", default=None, help="hedef sürüm (NSIS --hazirla ve --yerinde kiplerinde isteğe bağlı)")
    ap.add_argument("--onar", action="store_true", help="yarıda kalan güncellemeyi onar (idempotent)")
    ap.add_argument("--hazirla", action="store_true", help="NSIS PREINSTALL: yedek al ve eski manifesti sakla")
    ap.add_argument("--yerinde", action="store_true", help="NSIS POSTINSTALL: yetim temizliği ve durum mühürü")
    ap.add_argument("--zorla", action="store_true", help="açık terminal oturumları olsa da durdurup güncelle")
    ap.add_argument("--kuru", action="store_true", help="hiçbir şeyi değiştirmeden farkı göster")
    args = ap.parse_args(argv)
    try:
        if args.hazirla:
            sonuc = hazirla(args.hedef, zorla=True, hedef_surum=args.surum)
        elif args.yerinde:
            sonuc = yerinde_tamamla(args.hedef, surum=args.surum, zorla=True)
        elif args.onar:
            sonuc = onar(args.hedef, args.kaynak, zorla=args.zorla)
        else:
            if args.kaynak is None:
                ap.error("--kaynak gerekli (veya --onar / --hazirla / --yerinde kullanın)")
            sonuc = guncelle(args.hedef, args.kaynak, zorla=args.zorla, kuru=args.kuru)
    except ka.KurulumSuruyor as exc:
        print(f"[guncelle] MEŞGUL: {exc}", file=sys.stderr)
        return 3
    except gs.AcikTerminalHatasi as exc:
        print(f"[guncelle] TERMİNAL: {exc}", file=sys.stderr)
        return 4
    except (mf.ManifestHatasi, gs.YetersizAlanHatasi, gs.GuncellemeHatasi) as exc:
        print(f"[guncelle] HATA: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[guncelle] BEKLENMEYEN HATA: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(
        f"[guncelle] {'[kuru] ' if sonuc.kuru else ''}{'onarildi' if sonuc.onarildi else 'tamam'}: "
        f"{sonuc.eski_surum or 'eski'} -> {sonuc.yeni_surum or '-'} "
        f"(+{len(sonuc.eklenen)}, ~{len(sonuc.guncellenen)}, -{len(sonuc.silinen)}, ={len(sonuc.degismeyen)})"
    )
    for u in sonuc.uyarilar:
        print(f"[guncelle] UYARI: {u}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
