"""Masa paket manifesti (U2): üretim, doğrulama ve fark motoru.

Yalnız standart kütüphane kullanır: gömülü `runtime\\python\\python.exe -I` altında da çalışır.
Kural: dosya yolları küçük harfe çevrilip saklanmaz; özgün yazım korunur, karşılaştırmalar `casefold()` ile yapılır.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

SCHEMA_ID = "masa-manifest-v1"
MANIFEST_DOSYASI = "manifest.json"
VARSAYILAN_KORUNAN: tuple[str, ...] = (
    "data/**",
    "masa.local.toml",
    ".masa-kurulum",
    "data/kurulum/**",
)
VARSAYILAN_YONETILEN: tuple[str, ...] = (
    "daemon",
    "migrations",
    "protocol",
    # 0.7.0-A'da paneller paketten çıktı (561eca6) ama eski kurulumlarda klasör (ve __pycache__) kalıyor.
    # Burada kalması yalnız "boşsa sil / türevini sil" demek: güncelleme ve kaldırma artığı temizler.
    "panels",
    "tools",
    "runtime",
    "wheels",
    "kurulum",
    "paket",
)
CALISTIRILABILIR_UZANTILAR = frozenset({".exe", ".dll", ".pyd", ".cmd", ".bat"})
# Windows ayrılmış aygıt adları: uzantılı halleri de aynı aygıta düşer (CON.txt == CON); ¹²³ üst simgeli COM/LPT de.
AYRILMIS_ADLAR = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"com{n}" for n in "123456789¹²³"}
    | {f"lpt{n}" for n in "123456789¹²³"}
)
# NTFS bileşen sınırı 255; `.yeni_<etiket>` (31) ve `.kullanici_<etiket>_N.yedek` (~45) ekleri için pay bırakılır
MAKS_PARCA_UZUNLUGU = 200
_KISA_AD_RE = re.compile(r"~\d")
_JOKER_RE = re.compile(r'[<>"|?*]')
YASAKLI_KOK_DIZINLER = frozenset({"data", ".git", ".venv"})
YASAKLI_DOSYALAR = frozenset({"masa.local.toml", ".masa-kurulum", "manifest.json"})
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ManifestHatasi(ValueError):
    """Manifest şeması, yolu veya korumalı alan kuralı ihlali."""


@dataclass(frozen=True)
class ManifestFarki:
    """İki manifest arasındaki 3'lü küme farkı (+ Windows büyük/küçük harf ad değişikliği)."""

    eklenecek: tuple[str, ...] = field(default_factory=tuple)
    guncellenecek: tuple[str, ...] = field(default_factory=tuple)
    silinecek: tuple[str, ...] = field(default_factory=tuple)
    degismeyen: tuple[str, ...] = field(default_factory=tuple)
    ad_degisen: dict[str, str] = field(default_factory=dict)


def sha256_dosya(yol: Path) -> str:
    """Dosyanın SHA-256 özetini akışla hesaplar."""
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for parca in iter(lambda: f.read(1 << 20), b""):
            h.update(parca)
    return h.hexdigest()


def yol_anahtari(yol: str) -> str:
    """Karşılaştırma anahtarı: ileri eğik çizgi + casefold (saklama için kullanılmaz)."""
    return yol.replace("\\", "/").casefold()


def _parca_dogrula(p: str, ham: str, *, joker_izin: bool = False) -> None:
    """Tek yol parçasını Windows kurallarına göre doğrular (sonda nokta/boşluk, 8.3, ayrılmış ad, ':' ve denetim)."""
    if p in ("", ".", ".."):
        raise ManifestHatasi(f"geçersiz yol parçası ({p!r}): {ham!r}")
    if ":" in p:
        raise ManifestHatasi(f"geçersiz iki nokta karakteri: {ham!r}")
    if any(ord(c) < 32 or ord(c) == 127 for c in p):
        raise ManifestHatasi(f"denetim karakteri içeren yol: {ham!r}")
    if len(p) > MAKS_PARCA_UZUNLUGU:
        raise ManifestHatasi(f"yol parçası {MAKS_PARCA_UZUNLUGU} karakterden uzun (geçici ek NTFS sınırını aşar): {ham!r}")
    if p[-1] in (".", " "):
        raise ManifestHatasi(f"yol parçası '.' veya boşlukla bitemez (Windows bunu siler): {ham!r}")
    if _KISA_AD_RE.search(p):
        raise ManifestHatasi(f"8.3 kısa ad deseni (~N) reddedildi: {ham!r}")
    if p.split(".", 1)[0].rstrip(" ").casefold() in AYRILMIS_ADLAR:
        raise ManifestHatasi(f"Windows ayrılmış aygıt adı reddedildi: {ham!r}")
    if not joker_izin and _JOKER_RE.search(p):
        raise ManifestHatasi(f"yolda joker/yasak karakter: {ham!r}")


def yol_dogrula(ham: str, *, joker_izin: bool = False) -> str:
    """Göreli POSIX yolunu doğrular; özgün harf yazımını korur.

    Mutlak yol, sürücü harfi, UNC, '..' / '.' parçaları, denetim karakterleri, ':' , sonda nokta/boşluk,
    8.3 '~N' deseni ve Windows ayrılmış adları (CON, NUL, COM1...) reddedilir. `joker_izin` yalnız
    protected_paths desenleri içindir ('*' ve '?').
    """
    if not isinstance(ham, str) or not ham:
        raise ManifestHatasi("boş manifest yolu")
    if any(ord(c) < 32 for c in ham):
        raise ManifestHatasi(f"denetim karakteri içeren yol: {ham!r}")
    if ham.startswith(("/", "\\")):
        raise ManifestHatasi(f"mutlak veya UNC yol reddedildi: {ham!r}")
    if len(ham) >= 2 and ham[1] == ":" and ham[0].isalpha():
        raise ManifestHatasi(f"sürücü harfli mutlak yol reddedildi: {ham!r}")
    if PureWindowsPath(ham).is_absolute() or PurePosixPath(ham).is_absolute() or PureWindowsPath(ham).drive:
        raise ManifestHatasi(f"mutlak yol reddedildi: {ham!r}")
    parcalar = re.split(r"[/\\]", ham)
    for p in parcalar:
        _parca_dogrula(p, ham, joker_izin=joker_izin)
    return "/".join(parcalar)


def koruma_deseni_dogrula(desen: str) -> str:
    """protected_paths girişini aynı kurallarla doğrular ('/**' soneki ve '*'/'?' jokerlerine izin verir)."""
    govde = desen[:-3] if desen.endswith("/**") else desen
    yol_dogrula(govde, joker_izin=True)
    return desen


def _parca_norm(p: str) -> str:
    """Koruma karşılaştırması için parça: NFC + casefold + sondaki nokta/boşluk atılır (Windows'un yaptığı gibi)."""
    return unicodedata.normalize("NFC", p).casefold().rstrip(". ")


def korunan_yol_mu(rel: str, korunan: Sequence[str] = VARSAYILAN_KORUNAN) -> bool:
    """Yol korunan/yasaklı kullanıcı alanına düşüyor mu (normalize + casefold; sonda nokta/boşluk atlatılamaz)."""
    ham_parcalar = [p for p in rel.replace("\\", "/").split("/") if p]
    if not ham_parcalar:
        return True
    if any(_KISA_AD_RE.search(p) for p in ham_parcalar):
        return True  # 8.3 kısa ad gerçekte korunan bir dosyaya çözülebilir: muhafazakâr davran
    parcalar = [_parca_norm(p) for p in ham_parcalar]
    cf = "/".join(parcalar)
    if parcalar[0] in YASAKLI_KOK_DIZINLER:
        return True
    if cf in YASAKLI_DOSYALAR:
        return True
    for p in parcalar:
        if p == ".env" or p.startswith(".env."):
            return True
    for desen in korunan:
        d = "/".join(_parca_norm(x) for x in desen.replace("\\", "/").split("/") if x)
        if d.endswith("/**"):
            onek = d[:-3].rstrip("/")
            if cf == onek or cf.startswith(onek + "/"):
                return True
        elif fnmatch.fnmatchcase(cf, d):
            return True
    return False


def _yonetilen_dizin_dogrula(ad: str) -> str:
    yol = yol_dogrula(ad)
    if "/" in yol:
        raise ManifestHatasi(f"managed_directories tek klasör adı olmalı: {ad!r}")
    if yol.casefold() in YASAKLI_KOK_DIZINLER:
        raise ManifestHatasi(f"yasaklı managed_directories girişi: {ad!r}")
    return yol


def _bag_mi(yol: Path) -> bool:
    try:
        return yol.is_symlink() or (hasattr(yol, "is_junction") and yol.is_junction())
    except OSError:
        return False


def hedef_yol_coz(hedef: Path, rel: str, *, korunan_izin: bool = False) -> Path:
    """Göreli manifest yolunu hedef kurulum klasörüne güvenle çözer (kaçış ve bağ kontrolü)."""
    temiz = yol_dogrula(rel)
    if not korunan_izin and korunan_yol_mu(temiz):
        raise ManifestHatasi(f"korunan yol işlenemez: {temiz}")
    kok = Path(os.path.abspath(hedef))
    aday = Path(os.path.abspath(kok / temiz))
    try:
        gorel = aday.relative_to(kok)
    except ValueError as exc:
        raise ManifestHatasi(f"yol kurulum dışına kaçıyor: {temiz}") from exc
    if gorel == Path("."):
        raise ManifestHatasi(f"yol kurulum köküne işaret edemez: {temiz}")
    # Mevcut ara dizinlerde symlink/junction üzerinden dışarı kaçışı engelle
    cur = kok
    for parca in gorel.parts[:-1]:
        cur = cur / parca
        if cur.exists() and _bag_mi(cur):
            raise ManifestHatasi(f"ara dizin symlink/junction olamaz: {cur}")
    sonuc = kok / Path(*temiz.split("/"))
    if not korunan_izin:
        # Savunma derinliği: gerçek (8.3/bağ çözülmüş) konum korunan alana düşüyorsa reddet
        gercek_kok = Path(os.path.realpath(kok))
        try:
            gercek_rel = Path(os.path.realpath(sonuc)).relative_to(gercek_kok)
        except ValueError as exc:
            raise ManifestHatasi(f"yol gerçekte kurulum dışına çözülüyor: {temiz}") from exc
        if gercek_rel.parts and korunan_yol_mu(gercek_rel.as_posix()):
            raise ManifestHatasi(f"yol gerçekte korunan alana çözülüyor: {temiz}")
    return sonuc


def _dosya_girdisi(dosya: Path, rel: str) -> dict:
    girdi: dict[str, object] = {
        "sha256": sha256_dosya(dosya),
        "size": dosya.stat().st_size,
    }
    if dosya.suffix.casefold() in CALISTIRILABILIR_UZANTILAR:
        girdi["executable"] = True
    return girdi


def manifest_uret(
    kok: Path,
    *,
    surum: str,
    ek_dizinler: dict[str, Path] | None = None,
    ek_dosyalar: dict[str, Path] | None = None,
    uretici: str = "tools/derle.py",
    zaman: str | None = None,
) -> dict:
    """Uygulama klasörü (ve isteğe bağlı ek dizin/dosyalar) için manifest sözlüğü üretir."""
    kok = Path(kok)
    if not kok.is_dir():
        raise ManifestHatasi(f"manifest kaynağı klasör değil: {kok}")
    if not isinstance(surum, str) or not surum.strip():
        raise ManifestHatasi("sürüm boş olamaz")

    dosyalar: dict[str, dict] = {}
    gorulen: dict[str, str] = {}

    def _ekle(ham_rel: str, dosya: Path) -> None:
        rel = yol_dogrula(ham_rel)
        anahtar = yol_anahtari(rel)
        if anahtar == MANIFEST_DOSYASI:
            return
        if korunan_yol_mu(rel):
            raise ManifestHatasi(f"korunan/yasaklı dosya manifest'e giremez: {rel}")
        if anahtar in gorulen:
            raise ManifestHatasi(f"büyük/küçük harf yol çakışması: {gorulen[anahtar]!r} <-> {rel!r}")
        if _bag_mi(dosya):
            raise ManifestHatasi(f"symlink/junction manifest'e giremez: {rel}")
        gorulen[anahtar] = rel
        dosyalar[rel] = _dosya_girdisi(dosya, rel)

    def _tara(dizin: Path, onek: str = "") -> None:
        for cur, altlar, adlar in os.walk(dizin, followlinks=False):
            cur_p = Path(cur)
            altlar[:] = sorted(a for a in altlar if not _bag_mi(cur_p / a))
            for ad in sorted(adlar):
                p = cur_p / ad
                rel = p.relative_to(dizin).as_posix()
                tam = f"{onek}/{rel}" if onek else rel
                _ekle(tam, p)

    _tara(kok)
    for onek, dizin in sorted((ek_dizinler or {}).items()):
        if Path(dizin).is_dir():
            _tara(Path(dizin), yol_dogrula(onek))
    for rel, dosya in sorted((ek_dosyalar or {}).items()):
        p = Path(dosya)
        if not p.is_file():
            raise ManifestHatasi(f"ek dosya yok: {p}")
        _ekle(rel, p)

    sirali = {k: dosyalar[k] for k in sorted(dosyalar, key=lambda x: (yol_anahtari(x), x))}
    return {
        "$schema": SCHEMA_ID,
        "version": surum.strip(),
        "build_time": zaman or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": uretici,
        "files": sirali,
        "protected_paths": list(VARSAYILAN_KORUNAN),
        "managed_directories": list(VARSAYILAN_YONETILEN),
    }


def manifest_dogrula(veri: object) -> dict:
    """Manifest sözlüğünü şema, yol güvenliği, casefold çakışma ve korunan alan yönünden doğrular."""
    if not isinstance(veri, dict):
        raise ManifestHatasi("manifest kök nesnesi sözlük olmalı")
    if veri.get("$schema") != SCHEMA_ID:
        raise ManifestHatasi(f"beklenmeyen şema: {veri.get('$schema')!r}")
    surum = veri.get("version")
    if not isinstance(surum, str) or not surum.strip():
        raise ManifestHatasi("manifest version alanı eksik veya boş")
    ham_dosyalar = veri.get("files")
    if not isinstance(ham_dosyalar, dict):
        raise ManifestHatasi("manifest files alanı sözlük olmalı")

    korunan_ham = veri.get("protected_paths", list(VARSAYILAN_KORUNAN))
    if not isinstance(korunan_ham, list) or not all(isinstance(x, str) and x.strip() for x in korunan_ham):
        raise ManifestHatasi("protected_paths geçersiz")
    korunan = [koruma_deseni_dogrula(x) for x in korunan_ham]

    yonetilen_ham = veri.get("managed_directories", list(VARSAYILAN_YONETILEN))
    if not isinstance(yonetilen_ham, list):
        raise ManifestHatasi("managed_directories liste olmalı")
    yonetilen = [_yonetilen_dizin_dogrula(x) for x in yonetilen_ham]

    temiz_dosyalar: dict[str, dict] = {}
    gorulen: dict[str, str] = {}
    for ham_yol, meta in ham_dosyalar.items():
        rel = yol_dogrula(ham_yol)
        if "\\" in ham_yol:
            raise ManifestHatasi(f"manifest yolunda ters eğik çizgi yasak: {ham_yol!r}")
        if korunan_yol_mu(rel, korunan):
            raise ManifestHatasi(f"korunan/yasaklı yol manifest içinde olamaz: {rel!r}")
        anahtar = yol_anahtari(rel)
        if anahtar in gorulen:
            raise ManifestHatasi(f"büyük/küçük harf yol çakışması: {gorulen[anahtar]!r} <-> {rel!r}")
        if not isinstance(meta, dict):
            raise ManifestHatasi(f"dosya meta verisi sözlük olmalı: {rel!r}")
        sha = meta.get("sha256")
        boyut = meta.get("size")
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            raise ManifestHatasi(f"geçersiz sha256 ({rel!r}): {sha!r}")
        if isinstance(boyut, bool) or not isinstance(boyut, int) or boyut < 0:
            raise ManifestHatasi(f"geçersiz size ({rel!r}): {boyut!r}")
        gorulen[anahtar] = rel
        girdi = dict(meta)
        girdi["sha256"] = sha.lower()
        temiz_dosyalar[rel] = girdi

    return {
        "$schema": SCHEMA_ID,
        "version": surum.strip(),
        "build_time": str(veri.get("build_time") or ""),
        "generator": str(veri.get("generator") or ""),
        "files": temiz_dosyalar,
        "protected_paths": korunan,
        "managed_directories": yonetilen,
    }


def manifest_oku(yol: Path) -> dict:
    """Diskten manifest.json okur ve doğrular."""
    yol = Path(yol)
    try:
        ham = yol.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestHatasi(f"manifest okunamadı ({yol}): {exc}") from exc
    try:
        veri = json.loads(ham)
    except ValueError as exc:
        raise ManifestHatasi(f"manifest JSON bozuk ({yol}): {exc}") from exc
    return manifest_dogrula(veri)


def manifest_yaz(yol: Path, veri: dict) -> Path:
    """Manifesti doğrular ve atomik olarak diske yazar."""
    temiz = manifest_dogrula(veri)
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(f"{yol.name}.{os.getpid()}.tmp")
    try:
        with open(gecici, "w", encoding="utf-8", newline="\n") as f:
            json.dump(temiz, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        for deneme in range(20):
            try:
                os.replace(gecici, yol)
                break
            except PermissionError:
                if deneme == 19:
                    raise
                time.sleep(0.05)
    finally:
        with contextlib.suppress(OSError):
            gecici.unlink()
    return yol


def manifest_farki(eski: dict | None, yeni: dict) -> ManifestFarki:
    """M_eski ile M_yeni arasındaki farkı yalnız casefold anahtar ve SHA-256 ile hesaplar (mtime kullanmaz)."""
    yeni_t = manifest_dogrula(yeni)
    eski_t = manifest_dogrula(eski) if eski is not None else None

    eski_harita: dict[str, tuple[str, dict]] = {}
    if eski_t is not None:
        for yol, meta in eski_t["files"].items():
            eski_harita[yol_anahtari(yol)] = (yol, meta)

    yeni_harita: dict[str, tuple[str, dict]] = {}
    for yol, meta in yeni_t["files"].items():
        yeni_harita[yol_anahtari(yol)] = (yol, meta)

    eklenecek: list[str] = []
    guncellenecek: list[str] = []
    degismeyen: list[str] = []
    ad_degisen: dict[str, str] = {}

    for anahtar, (yeni_yol, yeni_meta) in yeni_harita.items():
        if anahtar not in eski_harita:
            eklenecek.append(yeni_yol)
            continue
        eski_yol, eski_meta = eski_harita[anahtar]
        if eski_yol != yeni_yol:
            ad_degisen[eski_yol] = yeni_yol
        if eski_meta["sha256"].casefold() == yeni_meta["sha256"].casefold():
            degismeyen.append(yeni_yol)
        else:
            guncellenecek.append(yeni_yol)

    silinecek = [eski_yol for anahtar, (eski_yol, _) in eski_harita.items() if anahtar not in yeni_harita]
    return ManifestFarki(
        eklenecek=tuple(eklenecek),
        guncellenecek=tuple(guncellenecek),
        silinecek=tuple(silinecek),
        degismeyen=tuple(degismeyen),
        ad_degisen=ad_degisen,
    )
