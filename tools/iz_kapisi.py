"""U1 kişisel iz kapısı: paketlenen içerikte kişisel izi arar; bulursa paketlemeyi durdurur (fail-closed).

Kontroller:
  1. İzin listesi (tools/paket.toml): listede olmayan dosya pakete giremez.
  2. Desenler: kimlik (ad, e-posta, kullanıcı adı, vault adı, yol), C:\\Users\\<kullanıcı> ve /c/Users/<kullanıcı>,
     OneDrive/Belgeler yolları, e-posta, telefon. Harf duyarsız; İ/ı ve aksansız yazım katlanır.
  3. Markdown frontmatter `sensitivity` E2+ ve dağıtım işareti yoksa paket dışı.
  4. İkili dosyalar (exe, dll, pyc, zip içeriği): ASCII + UTF-16LE + UTF-8 dizge taraması, akışla (bellek sınırlı).
  5. pyc içinde mutlak yol (co_filename) denetimi.
  6. İstisna (tools/paket-istisna.toml): dosya yolu + SHA-256; içerik değişirse istisna düşer. Kimlik (kimlik-*)
     bulguları istisnayla susturulamaz; yalnız genel desenler istisna alabilir.
Kimlik listesi depoda DEĞİLDİR: MASA_PAKET_KIMLIK ortam değişkeni, `paket-kimlik.local.toml` (git dışı) ya da
`data/paket-kimlik.toml`; yoksa git user.name/user.email, kullanıcı klasörü ve masa.local.toml yollarından türetilir.
Rapor kimlik değerini YAZMAZ (ilk harf + uzunluk).

  python tools/iz_kapisi.py <dizin|dosya|zip>... [--izin tools/paket.toml] [--nsis] [--rapor dosya]
Çıkış: 0 temiz, 1 ihlal var.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import io
import json
import marshal
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unicodedata
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, IO

ROOT_DIR = Path(__file__).resolve().parent.parent
VARSAYILAN_IZIN = ROOT_DIR / "tools" / "paket.toml"
VARSAYILAN_ISTISNA = ROOT_DIR / "tools" / "paket-istisna.toml"

_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # arka planda konsol penceresi açma (K1)
PARCA = 4 * 1024 * 1024
ORTUSME = 512
DESEN_BASINA_SINIR = 5
ARSIV_UZANTILARI = (".zip", ".whl", ".jar", ".nupkg", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp")  # Office/ODF de zip: üyeler taranır
KASA_ADLARI = (".masakasa", ".masakasa.yedek", "kasa.dpapi")
# denetim 1 D5: yarım kalmış atomik yazım (.kasa.masakasa.XXXX.tmp / .yedek.tmp) ve kasa yan dosyaları da
KASA_YAN_ADLARI = frozenset({"kasa.kilit", "kasa.nesil", "kasa.pano", "kasa.denemeler"})


def _kasa_dosyasi(ad: str) -> bool:
    son = ad.replace("\\", "/").rsplit("/", 1)[-1].casefold().rstrip(". ")
    return son.endswith(KASA_ADLARI) or ".masakasa." in son or son in KASA_YAN_ADLARI or son.startswith(".kasa.dpapi.")


IKILI_UZANTILAR = frozenset({".exe", ".dll", ".pyd", ".pyc", ".pyo", ".so", ".node", ".bin", ".msi", ".lib", ".obj"})
IZINLI_KULLANICILAR = frozenset({
    "public", "default", "default user", "all users", "defaultuser0", "kullanici", "user", "username",
    "runner", "runneradmin", "administrator", "vagrant", "example", "test", "you", "name", "yourname", "appdata",
})
IZINLI_EPOSTA_ALANLARI = ("example.com", "example.org", "example.net", "localhost", "invalid", "test")

_KATLA = str.maketrans({
    "İ": "i", "I": "i", "ı": "i", "Ç": "c", "ç": "c", "Ğ": "g", "ğ": "g", "Ş": "s", "ş": "s",
    "Ö": "o", "ö": "o", "Ü": "u", "ü": "u", "\\": "/",
})


def katla(metin: str) -> str:
    """Uzunluğu koruyan katlama: İ/I/ı→i, Türkçe harfler→ASCII, küçük harf, ters eğik çizgi→/."""
    return metin.translate(_KATLA).lower()


_BENZER = {  # Kiril/Yunan Latin benzerleri (küçük harf anahtar)
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c", "т": "t", "у": "y",
    "х": "x", "і": "i", "ѕ": "s", "ј": "j", "ԁ": "d", "ԛ": "q",
    "α": "a", "β": "b", "ε": "e", "ι": "i", "κ": "k", "μ": "m", "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "y", "χ": "x",
}


def temizle_haritali(metin: str) -> tuple[str, list[int]]:
    """Atlatma karşıtı arındırma (uzunluk KORUNMAZ): her karakter NFKD'ye açılır, birleştirici/görünmez karakterler atılır
    (önce aksan atılır: 'l'+U+0301 kaçmaz), sonra NFKC; tire türleri '-', Kiril/Yunan Latin benzerleri Latin olur.
    Dönüş: (arınmış metin, her arınmış karakterin kaynak metindeki indeksi). Eşleşme yalnız arınmış görünümde aranır,
    değiştirme kaynak metinde yapılır (meşru Unicode bozulmasın)."""
    cikti: list[str] = []
    harita: list[int] = []
    for i, ham in enumerate(metin):
        parca = []
        for c in unicodedata.normalize("NFKD", ham):
            kat = unicodedata.category(c)
            if kat in ("Cf", "Mn", "Me") or (kat == "Cc" and c not in "\n\r\t"):
                continue
            if kat == "Pd" or c == "−":
                c = "-"
            parca.append(_BENZER.get(c.lower(), c))
        for c in unicodedata.normalize("NFKC", "".join(parca)):
            cikti.append(c)
            harita.append(i)
    return "".join(cikti), harita


def temizle(metin: str) -> str:
    """temizle_haritali()nın yalnız metni; katla() ile birlikte ek tarama için kullanılır."""
    return temizle_haritali(metin)[0]


def maskele(deger: str) -> str:
    return f"{deger[:1]}***({len(deger)})" if deger else "***"


@dataclass(frozen=True)
class Kimlik:
    adlar: tuple[str, ...] = ()
    epostalar: tuple[str, ...] = ()
    kullanicilar: tuple[str, ...] = ()
    vault_adlari: tuple[str, ...] = ()
    yollar: tuple[str, ...] = ()
    kaynak: str = "bos"
    uyarilar: tuple[str, ...] = ()


@dataclass(frozen=True)
class Bulgu:
    dosya: str
    desen: str
    konum: str
    deger: str
    bilgi: bool = False  # üçüncü taraf bölgede genel desen: sayılır, derlemeyi durdurmaz


# Kimlik eşleşmeleri her yerde engelleyicidir; yalnız bu GENEL desenler üçüncü taraf bölgede bilgi düzeyine iner.
GENEL_ETIKETLER = frozenset({"kullanici-yolu", "eposta", "pyc-mutlak-yol", "onedrive-yolu", "belgeler-yolu", "telefon"})


@dataclass
class Rapor:
    bulgular: list[Bulgu] = field(default_factory=list)
    taranan: int = 0
    istisna_uygulanan: int = 0
    uyarilar: list[str] = field(default_factory=list)

    @property
    def engelleyici(self) -> list[Bulgu]:
        return [b for b in self.bulgular if not b.bilgi]

    @property
    def bilgiler(self) -> list[Bulgu]:
        return [b for b in self.bulgular if b.bilgi]

    @property
    def temiz(self) -> bool:
        return not self.engelleyici

    def metin(self, sinir: int = 200) -> str:
        satirlar = [f"Iz kapisi: {self.taranan} dosya tarandi, {len(self.engelleyici)} ENGELLEYICI, {len(self.bilgiler)} bilgi, "
                    f"{self.istisna_uygulanan} istisna uygulandi."]
        ozet: dict[str, int] = {}
        for b in self.bulgular:
            anahtar = b.desen + (" [bilgi]" if b.bilgi else "")
            ozet[anahtar] = ozet.get(anahtar, 0) + 1
        if ozet:
            satirlar.append("  Ozet: " + ", ".join(f"{d}={n}" for d, n in sorted(ozet.items())))
        for b in self.engelleyici[:sinir]:
            satirlar.append(f"  [{b.desen}] {b.dosya} @ {b.konum} -> {b.deger}")
        if len(self.engelleyici) > sinir:
            satirlar.append(f"  ... {len(self.engelleyici) - sinir} engelleyici bulgu daha")
        satirlar += [f"  UYARI: {u}" for u in self.uyarilar]
        satirlar.append(f"  (bilgi duzeyi {len(self.bilgiler)} bulgu rapora yalniz sayi olarak girer)")
        return "\n".join(satirlar)


# ---------------------------------------------------------------- kimlik

def _git(root: Path, anahtar: str) -> str:
    try:
        cikti = subprocess.run(["git", "config", anahtar], cwd=root, capture_output=True, text=True, creationflags=_NOWIN,
                               encoding="utf-8", timeout=10, check=False)
        return cikti.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


class KimlikHatasi(RuntimeError):
    """Kimlik kaynağı yok, bozuk ya da boş: kapı kimliksiz çalışmaz (fail-closed)."""


_KIMLIK_ANAHTARLARI = frozenset({"adlar", "epostalar", "kullanici_adlari", "vault_adlari", "vault_adi", "yollar"})
VAULT_UYARISI = "vault korumasi kapali: vault adi kimlik dosyasindan, masa.local.toml'dan ya da masa.toml (mutlak yol) tanimlanmadi"


def _kimlik_dosyasindan(yol: Path) -> Kimlik:
    try:
        ham = tomllib.loads(yol.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise KimlikHatasi(f"kimlik dosyasi UTF-8 olmali ({yol.name})") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise KimlikHatasi(f"kimlik dosyasi okunamadi ({yol.name}): {type(exc).__name__}") from exc
    if set(ham) - {"kimlik"}:
        raise KimlikHatasi(f"kimlik dosyasinda bilinmeyen bolum ({yol.name}); yalniz [kimlik] gecerli")
    veri = ham.get("kimlik", {})
    bilinmeyen = set(veri) - _KIMLIK_ANAHTARLARI
    if bilinmeyen:
        raise KimlikHatasi(f"kimlik dosyasinda bilinmeyen anahtar {sorted(bilinmeyen)} ({yol.name}); gecerli: {sorted(_KIMLIK_ANAHTARLARI)}")

    def ls(k: str) -> tuple[str, ...]:
        deger = veri.get(k, [])
        if isinstance(deger, str):
            deger = [deger]
        return tuple(str(x) for x in deger if str(x).strip())

    if not (ls("adlar") or ls("kullanici_adlari") or ls("epostalar")):
        raise KimlikHatasi(f"kimlik dosyasinda hic ad, kullanici adi ya da e-posta yok ({yol.name})")
    vault = ls("vault_adlari") + ls("vault_adi")
    return Kimlik(ls("adlar"), ls("epostalar"), ls("kullanici_adlari"), vault, ls("yollar"), f"dosya:{yol.name}")


# Şablon/varsayılan adlar kimlik sayılmaz (paketteki masa.toml "vault" yazar; her yerde eşleşirdi).
GENEL_VAULT_ADLARI = frozenset({"vault", "code", "data", "notlar", "notes"})


def _metin_yapitasi(blok: object):
    """İç içe TOML tablolarındaki tüm metin değerlerini sırayla üretir (liste/sayı/bool yollar değildir)."""
    if isinstance(blok, dict):
        for deger in blok.values():
            yield from _metin_yapitasi(deger)
    elif isinstance(blok, str):
        yield blok


def _araclar_yollari(kok: Path) -> list[str]:
    """masa.local.toml `[araclar]` altındaki TÜM metin yolları (anahtar adı sabit değil): tırnağı soy,
    `%VAR%`/`~` genişlet; yalnız genişlemiş hali mutlak olan değerleri (ham + genişlemiş) kimlik yolu yap.
    Göreli/çıplak adlar (`araclar`, `fastsh.exe`) YP üretmez."""
    dosya = kok / "masa.local.toml"
    if not dosya.is_file():
        return []
    try:
        veri = tomllib.loads(dosya.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    araclar = veri.get("araclar", {})
    if not isinstance(araclar, dict):
        return []
    yollar: list[str] = []
    for v in _metin_yapitasi(araclar):
        ham = v.strip().strip("\"'").strip()
        if not ham:
            continue
        genis = os.path.expandvars(os.path.expanduser(ham))
        if not os.path.isabs(genis):
            continue
        for y in (ham, genis):
            if y and y not in yollar:
                yollar.append(y)
    return yollar


def _vault_turet(kok: Path) -> tuple[list[str], list[str]]:
    """Daemon'un config.load_config mantığı: masa.toml + masa.local.toml birleşir (yerel kazanır), vault_root
    kökten çözülür. (vault adları, kimlik yolları). Çözülen yolun son klasör adı vault adıdır."""
    paths: dict = {}
    yerel_yollar: list[str] = []
    for ad in ("masa.toml", "masa.local.toml"):
        dosya = kok / ad
        if not dosya.is_file():
            continue
        try:
            veri = tomllib.loads(dosya.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        bolum = veri.get("paths", {})
        if not isinstance(bolum, dict):
            bolum = {}
        paths.update({k: v for k, v in bolum.items() if isinstance(v, str) and v.strip()})
        if ad == "masa.local.toml":
            yerel_yollar += [v for v in bolum.values() if isinstance(v, str) and v.strip()]
            yerel_yollar += _araclar_yollari(kok)  # [araclar] yerel araç yolları da kimlik yoludur
    vault: list[str] = []
    yollar = list(yerel_yollar)
    ham = paths.get("vault_root")
    if ham:
        cozulen = Path(os.path.expandvars(os.path.expanduser(ham)))
        cozulen = (cozulen if cozulen.is_absolute() else kok / cozulen).resolve()
        if cozulen.name and cozulen.name.lower() not in GENEL_VAULT_ADLARI:
            vault.append(cozulen.name)
            yollar.append(str(cozulen))
    return vault, yollar


def kimlik_yukle(root: Path | None = None, *, turet: bool = True) -> Kimlik:
    """Git dışı kimlik dosyasını okur; yoksa (turet=True) git/USERPROFILE/masa.local.toml'dan türetir.

    Dosya verilmiş ama yok/bozuk/boşsa ya da türetme tamamen boşsa KimlikHatasi (sessiz geçiş yok)."""
    kok = (root or ROOT_DIR)
    acik = os.environ.get("MASA_PAKET_KIMLIK", "")
    if acik:
        if not Path(acik).is_file():
            raise KimlikHatasi("MASA_PAKET_KIMLIK gosterilen dosya bulunamadi")
        k = _kimlik_dosyasindan(Path(acik))
    else:
        k = None
        for aday in (kok / "paket-kimlik.local.toml", kok / "data" / "paket-kimlik.toml"):
            if aday.is_file():
                k = _kimlik_dosyasindan(aday)
                break
    if k is None:
        if not turet:
            return Kimlik()
        adlar = tuple(x for x in (_git(kok, "user.name"),) if x)
        epostalar = tuple(x for x in (_git(kok, "user.email"),) if x)
        kullanicilar = tuple(x for x in {Path.home().name, os.environ.get("USERNAME", ""), os.environ.get("USER", "")} if x and x not in ("/", "\\"))
        if not (adlar or epostalar or kullanicilar):
            raise KimlikHatasi("kimlik turetilemedi (git user.name/email ve kullanici adi bos); paket-kimlik.local.toml yazin")
        k = Kimlik(adlar, epostalar, kullanicilar, (), (str(Path.home()),), "turetilmis")
    vault, yollar = _vault_turet(kok)
    if not k.vault_adlari and vault:
        k = replace(k, vault_adlari=tuple(vault))
    ek = yollar if k.kaynak == "turetilmis" else _araclar_yollari(kok)  # B7: [araclar] yolları her kaynakta katılır
    if ek:
        k = replace(k, yollar=tuple(dict.fromkeys(k.yollar + tuple(ek))))
    if not k.vault_adlari:
        k = replace(k, uyarilar=(VAULT_UYARISI,))
    return k


# ---------------------------------------------------------------- desenler

def _aralikli(f: str) -> str:
    """Harfler arasında boşluk/nokta/tire/alt çizgi serbest desen (A L I V E L I, ali-veli)."""
    return r"[\s._-]*".join(re.escape(c) for c in f if c not in " ._-")


def _kimlik_desenleri(k: Kimlik) -> list[tuple[str, re.Pattern[str]]]:
    desenler: list[tuple[str, re.Pattern[str]]] = []
    sinir_once, sinir_sonra = r"(?<![a-z0-9])", r"(?![a-z0-9])"
    for ad in k.adlar:
        parcalar = [p for p in re.split(r"[\s._-]+", katla(ad)) if p]
        if len(parcalar) > 1:
            desenler.append(("kimlik-ad", re.compile(sinir_once + r"[\s._-]*".join(map(re.escape, parcalar)) + sinir_sonra)))
        for p in parcalar:
            if len(p) >= 6:
                desenler.append(("kimlik-ad", re.compile(sinir_once + _aralikli(p) + sinir_sonra)))
            elif len(p) >= 4:
                desenler.append(("kimlik-ad", re.compile(sinir_once + re.escape(p) + sinir_sonra)))
    for e in k.epostalar:
        desenler.append(("kimlik-eposta", re.compile(re.escape(katla(e)))))
        yerel = katla(e).split("@")[0]
        if len(yerel) >= 6:
            desenler.append(("kimlik-eposta", re.compile(re.escape(yerel))))
    for u in k.kullanicilar:
        f = katla(u)
        if len(f) >= 3:
            desenler.append(("kimlik-kullanici", re.compile(_aralikli(f) if len(f) >= 6 else sinir_once + re.escape(f) + sinir_sonra)))
    for v in k.vault_adlari:
        if len(v) >= 3:
            fv = katla(v)
            desenler.append(("kimlik-vault", re.compile(_aralikli(fv) if len(fv) >= 6 else re.escape(fv))))
    for y in k.yollar:
        f = re.sub(r"/+", "/", katla(y)).rstrip("/")
        if len(f) >= 6:
            desenler.append(("kimlik-yol", re.compile(re.escape(f).replace("/", "/+"))))
    return desenler


_KULLANICI_YOLU = re.compile(
    r"(?:(?<![a-z0-9])[a-z]:/+|/(?:mnt/)?[a-z]/)users/+(?:([a-z0-9._~\- ]+)/|([a-z0-9._~\-]+))")
GENEL_DESENLER: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("onedrive-yolu", re.compile(r"/onedrive[a-z0-9 ._-]*/")),
    ("belgeler-yolu", re.compile(r"/belgeler(?:im)?/")),
)
_EPOSTA = re.compile(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})")
_RETINA_ALAN = re.compile(r"^\d+x\.(?:png|jpe?g|webp|ico|svg)$")
_TELEFON = re.compile(r"(?<![a-zA-Z0-9+])(?:\+90|0090|0)[\s.-]?\(?5\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}(?![a-zA-Z0-9])")


def _eslesmeler(kd: list[tuple[str, re.Pattern[str]]], f: str, metin_modu: bool):
    """Katlanmış metinde (etiket, başlangıç, maskeli değer, bitiş) üretir."""
    for etiket, desen in kd:
        for m in desen.finditer(f):
            yield etiket, m.start(), maskele(m.group(0)), m.end()
    for m in _KULLANICI_YOLU.finditer(f):
        ad = (m.group(1) or m.group(2) or "").strip()
        if ad and ad not in IZINLI_KULLANICILAR:
            yield "kullanici-yolu", m.start(), "users/" + maskele(ad), m.end()
    for etiket, desen in GENEL_DESENLER:
        for m in desen.finditer(f):
            yield etiket, m.start(), maskele(m.group(0).strip("/")), m.end()
    if metin_modu:
        for m in _EPOSTA.finditer(f):
            alan = m.group(1)
            if _RETINA_ALAN.fullmatch(alan):
                continue
            if not any(alan == a or alan.endswith("." + a) for a in IZINLI_EPOSTA_ALANLARI):
                yield "eposta", m.start(), maskele(m.group(0)), m.end()


_DENETIM_KARAKTERI = re.compile(rb"[\x00-\x08\x0b\x0e-\x1a\x1c-\x1f]")  # sekme, satır sonu, form feed ve ESC metinde olur


# ---------------------------------------------------------------- tarama çekirdeği

class _Tarayici:
    def __init__(self, kimlik: Kimlik, izin: list[str] | None, istisnalar: list[dict], rapor: Rapor,
                 bolgeler: list[str] | None = None) -> None:
        self.bolgeler = bolgeler or []
        self.kd = _kimlik_desenleri(kimlik)
        self.izin = izin
        self.istisnalar = istisnalar
        self.rapor = rapor

    # -- yardımcılar
    def _ekle(self, sayac: dict[str, int], dosya: str, desen: str, konum: str, deger: str, out: list[Bulgu]) -> None:
        sayac[desen] = sayac.get(desen, 0) + 1
        if sayac[desen] <= DESEN_BASINA_SINIR:
            out.append(Bulgu(dosya, desen, konum, deger))
        elif sayac[desen] == DESEN_BASINA_SINIR + 1:
            out.append(Bulgu(dosya, desen, "...", "(devami var, daha fazla eslesme)"))

    def _istisna(self, dosya: str, acici: Callable[[], IO[bytes]], adaylar: tuple[str, ...]) -> tuple[dict | None, list[Bulgu]]:
        eslesen = [ist for ist in self.istisnalar if ist.get("yol") in (dosya, *adaylar)]
        if not eslesen:
            return None, []
        ozet: str | None = None
        for ist in eslesen:  # aynı yol için birden çok kayıt olabilir: dosya bir kez okunur, eşleşen SHA uygulanır
            if ozet is None:
                h = hashlib.sha256()
                with acici() as f:
                    for blok in iter(lambda: f.read(1 << 20), b""):
                        h.update(blok)
                ozet = h.hexdigest().lower()
            if ozet == str(ist.get("sha256", "")).lower():
                return ist, []
        return None, [Bulgu(dosya, "istisna-gecersiz", "-", "icerik degisti, SHA-256 uyusmuyor")]

    # -- tek dosya (yol veya arşiv üyesi)
    def dosya(self, ad: str, acici: Callable[[], IO[bytes]], *, izin_denetle: bool, derinlik: int = 0,
              istisna_adaylari: tuple[str, ...] = ()) -> None:
        self.rapor.taranan += 1
        ist, ist_bulgu = self._istisna(ad, acici, istisna_adaylari)
        bulgular: list[Bulgu] = list(ist_bulgu)
        sayac: dict[str, int] = {}
        if izin_denetle and self.izin is not None and not any(fnmatch.fnmatchcase(ad, p) for p in self.izin):
            bulgular.append(Bulgu(ad, "izin-listesinde-yok", "-", "dosya paket.toml izin listesinde degil"))
        if _kasa_dosyasi(ad):  # W2-H: şifreli kasa/yedek/DPAPI kilidi hiçbir pakete giremez (istisnayla susturulamaz)
            bulgular.append(Bulgu(ad, "kimlik-kasa-dosyasi", "-", "Masa kasa dosyasi pakette"))
        ad_norm = ad.replace("\\", "/").casefold()
        if ad_norm.startswith("paket/skills/"):
            parcalar = ad_norm.split("/")
            if len(parcalar) >= 3 and parcalar[2] in ("quarantine", "projects", "deprecated"):
                bulgular.append(Bulgu(ad, "skill-yasak-kok", "-", f"yasakli skill koku ({parcalar[2]}) pakette"))
        for etiket, bas, deger, _ in _eslesmeler(self.kd, katla(ad), True):
            self._ekle(sayac, ad, etiket + "(dosya-adi)", f"ad:{bas}", deger, bulgular)
        uzanti = Path(ad).suffix.lower()
        if uzanti in ARSIV_UZANTILARI and derinlik < 3:
            self._arsiv(ad, acici, bulgular, derinlik)
        else:
            if Path(ad).name.casefold() == "manifest.json":
                self._manifest(ad, acici, bulgular)
            self._icerik(ad, acici, uzanti, bulgular, sayac)
        if self.bolgeler and _ucuncu_taraf(ad, self.bolgeler):
            bulgular = [replace(b, bilgi=True) if b.desen.split("(")[0] in GENEL_ETIKETLER else b for b in bulgular]
        if ist is not None:
            # Kimlik (ad/e-posta/kullanıcı/vault/yol) bulguları istisnayla SUSTURULAMAZ: kişisel iz dosyadan temizlenir.
            kalan = [b for b in bulgular if b.desen.split("(")[0].startswith("kimlik-") or (ist.get("desen") and b.desen != ist["desen"])]
            if len(kalan) != len(bulgular):
                self.rapor.istisna_uygulanan += 1
            bulgular = kalan
        self.rapor.bulgular.extend(bulgular)

    @staticmethod
    def _manifest(ad: str, acici: Callable[[], IO[bytes]], bulgular: list[Bulgu]) -> None:
        """U2 kuralı: manifest.json içinde data/, masa.local.toml, .env veya kaçan/mutlak yol yasak."""
        tools_dir = str(Path(__file__).resolve().parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import manifest as manifest_mod

        try:
            with acici() as f:
                veri = json.loads(f.read().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            bulgular.append(Bulgu(ad, "manifest-gecersiz", "-", f"manifest okunamadi: {type(exc).__name__}"))
            return
        if not isinstance(veri, dict) or not isinstance(veri.get("files"), dict):
            bulgular.append(Bulgu(ad, "manifest-gecersiz", "-", "manifest files alani eksik veya sozluk degil"))
            return
        for ham_yol in veri["files"]:
            try:
                rel = manifest_mod.yol_dogrula(ham_yol)
                if "\\" in ham_yol:
                    raise manifest_mod.ManifestHatasi("ters egik cizgi yasak")
            except manifest_mod.ManifestHatasi as exc:
                bulgular.append(Bulgu(ad, "manifest-yasak-yol", str(ham_yol), str(exc)))
                continue
            if manifest_mod.korunan_yol_mu(rel):
                bulgular.append(Bulgu(ad, "manifest-yasak-yol", rel, "korunan dosya manifest icine giremez"))
        try:  # tam sema: managed_directories, protected_paths, casefold cakismasi, sha256/size
            manifest_mod.manifest_dogrula(veri)
        except manifest_mod.ManifestHatasi as exc:
            bulgular.append(Bulgu(ad, "manifest-gecersiz", "-", str(exc)))

    def _arsiv(self, ad: str, acici: Callable[[], IO[bytes]], bulgular: list[Bulgu], derinlik: int) -> None:
        try:
            with acici() as ham, zipfile.ZipFile(ham) as zf:
                for bilgi in zf.infolist():
                    if bilgi.is_dir():
                        continue
                    uye = f"{ad}!/{bilgi.filename}"
                    alt = Rapor()
                    t = _Tarayici.__new__(_Tarayici)
                    t.kd, t.izin, t.istisnalar, t.rapor, t.bolgeler = self.kd, None, self.istisnalar, alt, self.bolgeler
                    ic_ad = bilgi.filename
                    adaylar = (ic_ad, ic_ad.split("/", 1)[-1])  # paket kök klasörü öneki olmadan da eşleşir
                    t.dosya(uye, lambda b=bilgi, z=zf: z.open(b), izin_denetle=False, derinlik=derinlik + 1,
                            istisna_adaylari=adaylar)
                    self.rapor.taranan += alt.taranan
                    bulgular.extend(alt.bulgular)
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            bulgular.append(Bulgu(ad, "arsiv-okunamadi", "-", type(exc).__name__))

    def _icerik(self, ad: str, acici: Callable[[], IO[bytes]], uzanti: str, bulgular: list[Bulgu], sayac: dict[str, int]) -> None:
        try:
            with acici() as f:
                bas = f.read(8192)
            utf16 = bas[:2] in (b"\xff\xfe", b"\xfe\xff") and uzanti not in IKILI_UZANTILAR  # PowerShell 5 `>` çıktısı
            ikili = not utf16 and (b"\x00" in bas or uzanti in IKILI_UZANTILAR)
            if uzanti in (".pyc", ".pyo"):
                self._pyc(ad, acici, bulgular, sayac)
            if not ikili:
                try:
                    self._metin(ad, acici, uzanti, bulgular, sayac, "utf-16" if utf16 else "utf-8-sig")
                    return
                except UnicodeError:
                    bulgular[:] = [b for b in bulgular if not b.konum.startswith(("satir", "frontmatter"))]
                    sayac.clear()
                # ANSI/OEM Türkçe metin (`Set-Content`, cmd `>`): ı/ş/ğ ancak kendi kod sayfasında okunur; frontmatter
                # hassasiyeti, e-posta ve telefon denetimi de atlanmaz. Denetim karakteri taşıyan dosya ikili sayılır.
                if not utf16 and not _DENETIM_KARAKTERI.search(bas):
                    for kodlama in ("cp1254", "cp857"):
                        self._metin(ad, acici, uzanti, bulgular, sayac, kodlama, "replace")
                    bulgular[:] = dict.fromkeys(bulgular)  # ASCII eşleşmeler iki kod sayfasında da aynı yerde bulunur
            self._ikili(ad, acici, bulgular, sayac)
        except OSError as exc:
            bulgular.append(Bulgu(ad, "okunamadi", "-", type(exc).__name__))

    def _metin(self, ad: str, acici: Callable[[], IO[bytes]], uzanti: str, bulgular: list[Bulgu], sayac: dict[str, int],
               kodlama: str = "utf-8-sig", hatalar: str = "strict") -> None:
        with acici() as ham:
            f = io.TextIOWrapper(ham, encoding=kodlama, errors=hatalar, newline=None)
            fm: list[str] = []
            fm_acik = None
            for no, satir in enumerate(f, 1):
                if uzanti in (".md", ".markdown", ".mdx"):
                    if no == 1:
                        fm_acik = satir.strip() == "---"
                    elif fm_acik:
                        if satir.strip() == "---":
                            fm_acik = False
                            self._frontmatter(ad, fm, bulgular)
                        else:
                            fm.append(satir)
                kat = katla(unicodedata.normalize("NFC", satir))
                adaylar = [kat]
                if (tk := katla(temizle(satir))) != kat:
                    adaylar.append(tk)  # gizli karakter/benzer harf atlatması: arındırılmış görünüm de taranır
                for kv in adaylar:
                    for etiket, bas, deger, _ in _eslesmeler(self.kd, kv, True):
                        self._ekle(sayac, ad, etiket, f"satir {no}:{bas + 1}", deger, bulgular)
                tel = _TELEFON.search(satir)
                if tel:
                    self._ekle(sayac, ad, "telefon", f"satir {no}:{tel.start() + 1}", maskele(tel.group(0)), bulgular)
            if uzanti in (".md", ".markdown", ".mdx") and fm_acik:
                self._frontmatter(ad, fm, bulgular)  # kapanmamış frontmatter da değerlendirilir

    @staticmethod
    def _frontmatter(ad: str, satirlar: list[str], bulgular: list[Bulgu]) -> None:
        anahtarlar = {}
        for s in satirlar:
            if ":" in s:
                k, _, v = s.partition(":")
                anahtarlar[k.strip().lower()] = v.strip().strip("\"'").lower()
        ad_cf = ad.replace("\\", "/").casefold()
        m = re.search(r"e?(\d)", anahtarlar.get("sensitivity", anahtarlar.get("hassasiyet", "")))
        if m and int(m.group(1)) >= 4:
            sahte_fikstur = "/tests/fixtures/" in f"/{ad_cf}" and anahtarlar.get("dagitim") in ("true", "evet", "yes")
            if not sahte_fikstur:
                bulgular.append(Bulgu(ad, "hassasiyet", "frontmatter", "E4 not hicbir kosulda pakete giremez"))
        elif m and int(m.group(1)) >= 2:
            izinli = anahtarlar.get("allow_external_ai") in ("true", "evet", "yes") or anahtarlar.get("dagitim") in ("true", "evet", "yes")
            if not izinli:
                bulgular.append(Bulgu(ad, "hassasiyet", "frontmatter", f"E{m.group(1)} not, dagitim/allow_external_ai izni yok"))
        if ad_cf.endswith("/skill.md") or ad_cf == "skill.md":
            lic = anahtarlar.get("license", "")
            if lic in ("private", "proprietary", "all rights reserved"):
                bulgular.append(Bulgu(ad, "skill-lisans-ozel", "frontmatter", f"kapali lisansli ({lic}) skill pakete giremez"))

    def _ikili(self, ad: str, acici: Callable[[], IO[bytes]], bulgular: list[Bulgu], sayac: dict[str, int]) -> None:
        goruldu: set[tuple] = set()
        with acici() as f:
            taban = 0
            kuyruk = b""
            while True:
                yeni = f.read(PARCA)
                if not yeni:
                    break
                blok = kuyruk + yeni
                blok_taban = taban - len(kuyruk)
                gorunumler = [("ascii", blok.decode("latin-1"), 1, 0)]
                for hiza in (0, 1):
                    gorunumler.append(("utf16", blok[hiza:].decode("utf-16-le", errors="ignore"), 2, hiza))
                gorunumler.append(("utf8", blok.decode("utf-8", errors="ignore"), 0, 0))
                for tur, metin, olcek, hiza in gorunumler:
                    for etiket, bas, deger, son in _eslesmeler(self.kd, katla(metin), False):
                        if tur == "utf8" and all(ord(c) < 128 for c in metin[bas:son]):
                            continue  # ASCII eşleşmeyi ascii görünümü zaten bildirdi
                        if olcek:
                            ofset = blok_taban + bas * olcek + hiza
                        else:
                            ofset = blok_taban + len(metin[:bas].encode("utf-8", errors="ignore"))
                        anahtar = (etiket, tur, ofset)
                        if anahtar in goruldu:
                            continue
                        goruldu.add(anahtar)
                        self._ekle(sayac, ad, etiket + f"({tur})", f"ofset 0x{ofset:x}" + ("~" if tur == "utf8" else ""), deger, bulgular)
                kuyruk = blok[-ORTUSME:]
                taban += len(yeni)

    def _pyc(self, ad: str, acici: Callable[[], IO[bytes]], bulgular: list[Bulgu], sayac: dict[str, int]) -> None:
        with acici() as f:
            veri = f.read(8 * 1024 * 1024)
        if veri[:4] != importlib.util.MAGIC_NUMBER or len(veri) < 20:
            return  # başka Python sürümü: dizge taraması yine de çalışır
        try:
            kod = marshal.loads(veri[16:])
        except (ValueError, EOFError, TypeError):
            return
        bekle = [kod]
        while bekle:
            k = bekle.pop()
            yol = k.co_filename.replace("\\", "/")
            if re.match(r"^(?:[A-Za-z]:/|/)", yol):
                self._ekle(sayac, ad, "pyc-mutlak-yol", "co_filename", maskele(Path(yol).name) + " (mutlak yol)", bulgular)
                return
            bekle.extend(c for c in k.co_consts if hasattr(c, "co_filename"))


# ---------------------------------------------------------------- genel API

def _ucuncu_taraf(ad: str, bolgeler: list[str]) -> bool:
    """Yol (paket köküne göre, arşiv üyeleri `x.whl!/...` ile) açıkça listelenmiş bir bölgeye düşüyor mu."""
    pozitif = [b for b in bolgeler if not b.startswith("!")]
    haric = [b[1:].lower() for b in bolgeler if b.startswith("!")]
    if any(fnmatch.fnmatchcase(ad.lower(), h) for h in haric):
        return False  # kendi paketlerimiz (ör. masa_* wheel) bölgeye girmez
    return any(fnmatch.fnmatchcase(ad, b) for b in pozitif)


def bolge_yukle(yol: Path | None = None) -> list[str]:
    """paket.toml [ucuncu_taraf].bolgeler. Dar kalsın: her desen jokersiz bir klasör adıyla başlamalı."""
    yol = yol or VARSAYILAN_IZIN
    if not yol.is_file():
        return []
    desenler = [str(p) for p in tomllib.loads(yol.read_text(encoding="utf-8")).get("ucuncu_taraf", {}).get("bolgeler", [])]
    for d in (x[1:] if x.startswith("!") else x for x in desenler):
        ilk = d.split("/", 1)[0]
        if len(ilk) < 3 or any(c in ilk for c in "*?[") or "/" not in d:
            raise ValueError(f"ucuncu_taraf bolgesi cok genis (jokersiz klasorle baslamali): {d!r}")
    return desenler


def izin_yukle(yol: Path | None = None) -> list[str] | None:
    yol = yol or VARSAYILAN_IZIN
    if not yol.is_file():
        return None
    return [str(p) for p in tomllib.loads(yol.read_text(encoding="utf-8")).get("izin", {}).get("desenler", [])]


_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def istisna_yukle(yol: Path | None = None) -> list[dict]:
    """[[istisna]] kayıtlarını doğrular: yol + 64 haneli SHA-256 zorunlu; isteğe bağlı desen/neden metin.
    Bozuk kayıt sessizce yok sayılmaz (fail-closed): ValueError."""
    yol = yol or VARSAYILAN_ISTISNA
    if not yol.is_file():
        return []
    veri = tomllib.loads(yol.read_text(encoding="utf-8"))
    ham = veri.get("istisna", [])
    if not isinstance(ham, list):
        raise ValueError("paket-istisna.toml: istisna bir tablo listesi olmali")
    out: list[dict] = []
    for no, kayit in enumerate(ham, 1):
        if not isinstance(kayit, dict):
            raise ValueError(f"paket-istisna.toml: {no}. istisna tablo degil")
        yol_degeri = kayit.get("yol")
        if not isinstance(yol_degeri, str) or not yol_degeri.strip():
            raise ValueError(f"paket-istisna.toml: {no}. istisnada yol eksik")
        sha = kayit.get("sha256")
        if not isinstance(sha, str) or not _HEX64.fullmatch(sha.strip().lower()):
            raise ValueError(f"paket-istisna.toml: {no}. istisnada gecerli 64 haneli sha256 yok")
        for anahtar in ("desen", "neden"):
            if anahtar in kayit and not isinstance(kayit[anahtar], str):
                raise ValueError(f"paket-istisna.toml: {no}. istisnada {anahtar} metin olmali")
        out.append({**kayit, "yol": yol_degeri.strip().replace("\\", "/"), "sha256": sha.strip().lower()})
    return out


def tara(yollar: list[Path], *, kimlik: Kimlik | None = None, izin: list[str] | None = None,
         istisnalar: list[dict] | None = None, izin_denetle: bool = True, bolgeler: list[str] | None = None) -> Rapor:
    """Dizin/dosya/zip'leri tarar. `izin` verilirse dizin altındaki her dosya listede olmalıdır."""
    rapor = Rapor()
    rapor.uyarilar = list((kimlik if kimlik is not None else Kimlik()).uyarilar) if kimlik is not None else []
    t = _Tarayici(kimlik if kimlik is not None else kimlik_yukle(), izin, istisnalar or [], rapor,
                  bolge_yukle() if bolgeler is None else bolgeler)
    for yol in yollar:
        yol = Path(yol)
        if yol.is_dir():
            for dosya in sorted(p for p in yol.rglob("*") if p.is_file()):
                rel = dosya.relative_to(yol).as_posix()
                t.dosya(rel, lambda p=dosya: open(p, "rb"), izin_denetle=izin_denetle)
        elif yol.is_file():
            t.dosya(yol.name, lambda p=yol: open(p, "rb"), izin_denetle=False)
        else:
            rapor.bulgular.append(Bulgu(str(yol.name), "yol-yok", "-", "taranacak yol bulunamadi"))
    return rapor


def yediz_bul() -> str | None:
    adaylar = [shutil.which("7z"), r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"]
    return next((a for a in adaylar if a and Path(a).is_file()), None)


def tara_nsis(exe: Path, **kw) -> Rapor:
    """NSIS kurulum exe'si sıkıştırılmıştır; 7-Zip ile geçici klasöre açıp içeriği tarar (varsa)."""
    sevenz = yediz_bul()
    rapor = tara([exe], **kw)
    if not sevenz:
        rapor.bulgular.append(Bulgu(exe.name, "nsis-acilamadi", "-", "7-Zip bulunamadi; sikistirilmis icerik taranamadi"))
        return rapor
    with tempfile.TemporaryDirectory(prefix="masa-nsis-") as gecici:
        sonuc = subprocess.run([sevenz, "x", "-y", f"-o{gecici}", str(exe)], capture_output=True, check=False,
                               creationflags=_NOWIN)
        if sonuc.returncode not in (0, 1):
            rapor.bulgular.append(Bulgu(exe.name, "nsis-acilamadi", "-", f"7z cikis {sonuc.returncode}"))
            return rapor
        ic = tara([Path(gecici)], izin_denetle=False, **{k: v for k, v in kw.items() if k != "izin"})
    rapor.taranan += ic.taranan
    rapor.istisna_uygulanan += ic.istisna_uygulanan
    rapor.bulgular.extend(Bulgu(f"{exe.name}!/{b.dosya}", b.desen, b.konum, b.deger, b.bilgi) for b in ic.bulgular)
    return rapor


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa kisisel iz kapisi")
    ap.add_argument("yollar", nargs="+", type=Path)
    ap.add_argument("--izin", type=Path, default=None, help="izin listesi (paket.toml); verilmezse izin denetimi yok")
    ap.add_argument("--istisna", type=Path, default=None)
    ap.add_argument("--kimlik-kok", type=Path, default=None, help="kimlik dosyasi/git yapilandirmasi icin depo koku")
    ap.add_argument("--nsis", action="store_true", help="exe'yi 7-Zip ile acip icerigini de tara")
    ap.add_argument("--rapor", type=Path, default=None)
    a = ap.parse_args(argv)
    try:
        kimlik = kimlik_yukle(a.kimlik_kok)
    except KimlikHatasi as exc:
        sys.stderr.write(f"HATA: {exc}\n")
        return 2
    kw = dict(kimlik=kimlik, izin=izin_yukle(a.izin) if a.izin else None, istisnalar=istisna_yukle(a.istisna))
    if a.nsis:
        rapor = Rapor()
        for y in a.yollar:
            r = tara_nsis(y, **kw)
            rapor.bulgular += r.bulgular
            rapor.taranan += r.taranan
            rapor.istisna_uygulanan += r.istisna_uygulanan
    else:
        rapor = tara(a.yollar, **kw)
    metin = rapor.metin()
    if a.rapor:
        a.rapor.write_text(metin + "\n", encoding="utf-8")
    sys.stdout.buffer.write((metin + "\n").encode("utf-8", errors="replace"))
    return 0 if rapor.temiz else 1


if __name__ == "__main__":
    raise SystemExit(main())
