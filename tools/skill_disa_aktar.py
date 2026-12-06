"""U5 skill dışa aktarım hattı: vault skill kütüphanesini SALT OKUR, kurulum paketine girebilecek skill'leri süzer.

  .venv\\Scripts\\python.exe tools\\skill_disa_aktar.py --kaynak <vault>\\skills --hedef <klasör> [--politika <toml>]

Yol sabit değildir: --kaynak, MASA_SKILLS_KAYNAK ya da masa.toml/masa.local.toml paths.vault_root + "skills".
Lisans skill'in (ya da üst klasörünün) LICENSE dosyasından + SOURCES.yaml'dan çıkarılır; belirlenemezse skill dışarıda kalır.
Kendi skill'lerimiz yalnız dışa aktarım anında, bellekte nötrleştirilir (vault dosyalarına dokunulmaz).
Çıktı: <hedef>/kendi/<ad>, <hedef>/ucuncu/<ad>, katalog.json, IHRACAT.json. Önce <hedef>.tmp_* altında hazırlanır,
U1 iz kapısından (iz_kapisi.tara) temiz geçerse yer değiştirilir; aksi halde eski çıktı olduğu gibi kalır.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tomllib
import time
import unicodedata
import urllib.parse
import uuid
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import iz_kapisi  # noqa: E402
import manifest as manifest_mod  # noqa: E402
import yayin_hazirla  # noqa: E402

VARSAYILAN_POLITIKA = Path(__file__).resolve().parent / "skill_politika.toml"
YEREL_POLITIKA = Path(__file__).resolve().parent / "skill_politika.local.toml"
YEREL_ORTAM = "MASA_SKILL_POLITIKA_YEREL"  # yalnız test: sentetik yerel politika dosyasının yolu (gerçek dosyanın yerine)
TEST_ORTAM = "MASA_SKILL_POLITIKA_TEST"  # YEREL_ORTAM'ın kabulü için açık ikinci bayrak (=1) ya da pytest
YEREL_ORNEK = "tools/skill_politika.local.toml.ornek"
SINIFLAR = ("paket", "opsiyonel", "istege", "kisisel", "yok")
IZINLI_DURUM = frozenset({"approved", "reviewed"})
MAKS_DOSYA = 2 * 1024 * 1024
MAKS_SKILL = 8 * 1024 * 1024
MAKS_DOSYA_SAYISI = 500
MAKS_DERINLIK = 12
TMP_YASI_S = 3600  # bundan genç .tmp_*/.eski_* başka sürece ait sayılır, silinmez
ATLANAN_AD = frozenset({".git", "__pycache__", "node_modules", ".ds_store", "thumbs.db", "desktop.ini"})
ATLANAN_SON_EK = (".pyc", ".pyo", ".key", ".pem", ".pfx")
YASAK_KOKLER = frozenset({"quarantine", "deprecated", "projects"})
AD_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LISANS_DOSYA_RE = re.compile(r"^(licen[sc]e|copying)(\.[a-z]+)?$", re.IGNORECASE)
METIN_UZANTILARI = frozenset({".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".py", ".sh", ".ps1", ".js", ".ts", ".html", ".css", ".csv", ""})
# Metin olarak çözülemese de pakete girebilen ikili türler (görsel/font). Diğer çözülemeyen ikililer dışarıda kalır.
IKILI_IZINLI = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".woff", ".woff2", ".ttf", ".otf"})
# Arşivlerin içi terim taramasına görünmez: skill'de arşiv varsa skill paketlenmez (uzantı ya da imza).
ARSIV_UZANTILARI = frozenset({".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".zst", ".lz", ".lzma",
                              ".cab", ".whl", ".jar", ".war", ".ear", ".nupkg", ".apk", ".epub"})
ARSIV_IMZALARI = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x1f\x8b", b"BZh",
                  b"\xfd7zXZ\x00", b"MSCF", b"\x28\xb5\x2f\xfd")
# Office/ODF belgeleri (zip): sınırlı açılır, XML metni taranır; makro/iç içe arşiv/yol kaçışı reddedilir.
OOXML_UZANTILARI = frozenset({".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"})
OOXML_MAKS_UYE = 200
ACILMIS_MAKS = 16 * 1024 * 1024  # OOXML üyeleri / PDF akışları toplam açılmış boyut (sıkıştırma bombası)
_OOXML_METIN = (".xml", ".rels", ".txt", ".vml")
_AYIRICI = re.compile(r"[\s._-]+")  # katlanmış görünümde boşluk/satır sonu/nokta/alt çizgi/tire (tire türleri ve özel boşluklar zaten buna iner)
_JSON_KACIS = re.compile(r"\\u([0-9a-fA-F]{4})")
_XML_ETIKET = re.compile(r"<[^>]{0,2000}>")
_PDF_AKIS = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.DOTALL)
_PDF_SUZGEC = re.compile(rb"/Filter\s*(\[[^\]]*\]|/\w+)")
_PDF_GORSEL = frozenset({b"DCTDecode", b"JPXDecode", b"CCITTFaxDecode", b"JBIG2Decode"})
CEVRIMDISI = 0x1000 | 0x40000 | 0x400000  # OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS (OneDrive yalnız-çevrimiçi)
REPARSE = 0x400
NOTR = {"kimlik-ad": "Kullanıcı", "kimlik-eposta": "<e-posta>", "kimlik-kullanici": "kullanici",
        "kimlik-vault": "${VAULT_ROOT}", "kimlik-yol": "${USER_HOME}"}
BILINEN_SPDX = {k.lower(): k for k in ("MIT", "ISC", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-SA-4.0", "GPL-3.0", "MPL-2.0", "Unlicense")}
EPOSTA_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")  # paketle.py YASAKLI_DESENLER ile aynı
# Kendi skill'lerde kullanıcının vault'unda bulunmayan eski klasör adı: dışa aktarımda genel yola çevrilir (uzun önek önce).
ASILI_YOLLAR = (
    ("`jarvis-skills/POLICIES.md`, `AGENTS.md`", "`AGENTS.md`"),
    ("`jarvis-skills/POLICIES.md`", "`AGENTS.md`"),
    ("jarvis-skills", "skills"),
    ("jarvis-tools/codex", "codex"),
    ("jarvis-tools", "tools"),
    ("http://127.0.0.1:3001", "<local-provider-endpoint>"),
)
_ESIT_YER_TUTUCU = re.compile(r"(\$\{VAULT_ROOT\}`?\s*=\s*)\$\{VAULT_ROOT\}")
_KULLANICI_YOLU = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"'`)\]]+", re.IGNORECASE)
MIT_METNI = """MIT License

Copyright (c) 2026 Masa contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""


class Disarida(Exception):
    """Skill dışarıda kalır (fail-closed); argüman nedeni."""


class SkillHatasi(RuntimeError):
    """Dışa aktarım bütünüyle durdu (iz kapısı vb.); eski çıktı bozulmadı."""


@dataclass
class Rapor:
    paket: list[str] = field(default_factory=list)
    opsiyonel: list[str] = field(default_factory=list)
    katalog: list[str] = field(default_factory=list)
    disarida: dict[str, str] = field(default_factory=dict)

    def ozet(self) -> str:
        nedenler: dict[str, int] = {}
        for n in self.disarida.values():
            nedenler[n.split(":")[0]] = nedenler.get(n.split(":")[0], 0) + 1
        ek = f" opsiyonel={len(self.opsiyonel)}" if self.opsiyonel else ""
        return (f"paket={len(self.paket)}{ek} katalog(istege)={len(self.katalog)} disarida={len(self.disarida)} "
                f"nedenler={dict(sorted(nedenler.items(), key=lambda x: -x[1]))}")


def _rmtree(yol: Path) -> None:
    def duzelt(fn, p, _exc):  # salt-okunur dosya: yaz izni verip yeniden dene
        os.chmod(p, stat.S_IWRITE)
        fn(p)
    if yol.exists():
        shutil.rmtree(yol, onexc=duzelt)


def _bag_mi(p: Path) -> bool:
    try:
        return p.is_symlink() or p.is_junction() or bool(os.lstat(p).st_file_attributes & REPARSE)
    except (OSError, AttributeError):
        return True  # belirlenemeyen bağ muhafazakârca bağ sayılır


# ---------------------------------------------------------------- politika ve kaynak üstverisi

def _test_baglami() -> bool:
    return os.environ.get(TEST_ORTAM) == "1" or "PYTEST_CURRENT_TEST" in os.environ


def politika_yukle(yol: Path | None = None, *, yerel_yol: Path | None = None, yerel_katman: bool = True) -> dict:
    """Ana politika (+ git-dışı yerel katman). `yol` verilse de yerel katman uygulanır; yalnız `yerel_katman=False`
    (testlerde salt ana politika ayrıştırması) atlar. Yerel dosya yoksa `yerel_eksik` -> disa_aktar paketlemez."""
    kaynak = yol or VARSAYILAN_POLITIKA
    ham = tomllib.loads(kaynak.read_text(encoding="utf-8"))
    p = {
        "izinli": set(ham.get("lisans", {}).get("izinli", [])),
        "kisitli": set(ham.get("lisans", {}).get("kisitli", [])),
        "sahip_kaynaklar": {s.casefold() for s in ham.get("sahip", {}).get("kaynaklar", [])},
        "sahip_lisans": ham.get("sahip", {}).get("lisans", ""),
        "varsayilan": ham.get("dagitim", {}).get("varsayilan", "yok"),
        "ad_sinif": {},
        "kaynak_sinif": {k.casefold(): v for k, v in ham.get("kaynak_varsayilan", {}).items()},
        "yol_kaynagi": {k.casefold().strip("/"): v.casefold() for k, v in ham.get("yol_kaynagi", {}).items()},
        "degistir": dict(ham.get("notr_degistir", {})),
        "opsiyonel_arac": {k.casefold(): str(v).strip().lower() for k, v in ham.get("opsiyonel_arac", {}).items()},
        "profiller": {
            k.casefold(): [str(s).casefold() for s in v]
            for k, v in ham.get("profiller", {}).items()
            if isinstance(v, list)
        },
    }
    for sinif in SINIFLAR:
        for ad in ham.get("dagitim", {}).get(sinif, []):
            if p["ad_sinif"].setdefault(ad.casefold(), sinif) != sinif:
                raise ValueError(f"skill birden çok sınıfta: {ad}")
    for s in [p["varsayilan"], *p["kaynak_sinif"].values()]:
        if s not in SINIFLAR:
            raise ValueError(f"geçersiz dağıtım sınıfı: {s}")
    if p["izinli"] & p["kisitli"]:
        raise ValueError("lisans hem izinli hem kısıtlı")
    for ad, arac in p["opsiyonel_arac"].items():
        if not ad or not arac:
            raise ValueError(f"geçersiz opsiyonel_arac eşlemesi: {ad!r} -> {arac!r}")
    yerel = yerel_yol
    if yerel is None and yerel_katman:
        if os.environ.get(YEREL_ORTAM):
            if not _test_baglami():  # prod derlemede kalıntı ortam değişkeni gerçek yerel politikayı sessizce ezmesin
                raise ValueError(f"{YEREL_ORTAM} yalnız test bağlamında kabul edilir ({TEST_ORTAM}=1 ya da pytest); "
                                 "prod derlemede ortamdan kaldırın")
            yerel = Path(os.environ[YEREL_ORTAM])
        elif YEREL_POLITIKA.is_file():
            yerel = YEREL_POLITIKA
        else:
            p["yerel_eksik"] = True  # fail-closed: disa_aktar bu durumda paketlemez
    if yerel is not None:
        if Path(yerel).name.casefold().endswith(".ornek"):
            raise ValueError(f"örnek politika dosyası ({Path(yerel).name}) yerel politika olarak kullanılamaz")
        yerel_ham = tomllib.loads(Path(yerel).read_text(encoding="utf-8"))
        for eski, yeni in yerel_ham.get("notr_degistir", {}).items():
            p["degistir"][str(eski)] = str(yeni)
        for ad in yerel_ham.get("dagitim", {}).get("kisisel", []):
            p["ad_sinif"][str(ad).casefold()] = "kisisel"
    for n, eski in enumerate(p["degistir"], 1):
        if not _sikistir(_terim_katla(str(eski))):
            raise ValueError(f"[notr_degistir] #{n}: boş/görünmez ya da yalnız ayırıcıdan oluşan anahtar")
    return p


def _terim_katla(metin: str) -> str:
    return iz_kapisi.katla(iz_kapisi.temizle_haritali(metin)[0])


def _sikistir(katli: str) -> str:
    """Ayırıcısız görünüm (yalnız anahtar doğrulaması): boş kalan anahtar görünmez/yalnız ayırıcıdır."""
    return _AYIRICI.sub("", katli)


def _terim_deseni(terim: str) -> re.Pattern[str] | None:
    """Katlanmış görünümde kelime sınırlı terim deseni. Ayırıcı serbestliği yalnız terimin kendi parçaları ARASINDA:
    'Proje Gizli' -> proje-gizli / proje_gizli / proje\\ngizli / ProjeGizli eşleşir; kısa tek parçalı 'Ada' ise
    metadata/adapter içinde eşleşmez."""
    parcalar = [p for p in _AYIRICI.split(_terim_katla(str(terim))) if p]
    if not parcalar:
        return None
    return re.compile(r"(?<![^\W_])" + r"[\s._-]*".join(map(re.escape, parcalar)) + r"(?![^\W_])")


def _terim_desenleri(terimler) -> dict[str, re.Pattern[str]]:
    return {t: d for t in terimler if (d := _terim_deseni(t)) is not None}


def _gorunumler(metin: str) -> list[str]:
    """Bir metnin taranan katlanmış görünümleri: düz, URL çözümlü (%xx, iki kat), JSON \\uXXXX çözümlü (URL ile zincirli),
    XML etiketsiz (Office belgesi)."""
    adaylar = {metin}
    for _ in range(2):
        adaylar |= {urllib.parse.unquote(a, errors="ignore") for a in adaylar if "%" in a}
    adaylar |= {_JSON_KACIS.sub(lambda m: chr(int(m.group(1), 16)), a) for a in adaylar if "\\u" in a}
    if "<" in metin:
        adaylar.add(_XML_ETIKET.sub("", metin))
    return [_terim_katla(a) for a in adaylar]


def _metin_coz(ham: bytes) -> str | None:
    """Metin dosyasını çöz (UTF-8, BOM'lu/BOM'suz UTF-16LE/BE, cp1254); hiçbiri metin gibi görünmüyorsa None (ikili)."""
    def metin_gibi(s: str) -> bool:
        return bool(s) and sum(1 for c in s if (ord(c) < 32 and c not in "\t\n\r\f") or c == "�") <= len(s) // 100
    if not ham:
        return ""
    adaylar = ["utf-8-sig"]
    if ham[:2] in (b"\xff\xfe", b"\xfe\xff"):
        adaylar.insert(0, "utf-16")
    elif b"\x00" in ham:  # BOM'suz UTF-16: ASCII ağırlıklı metinde sıfırlar LE'de tek, BE'de çift konumda
        adaylar += ["utf-16-le", "utf-16-be"] if ham[1::2].count(0) >= ham[0::2].count(0) else ["utf-16-be", "utf-16-le"]
    adaylar.append("cp1254")
    for kod in adaylar:
        try:
            s = ham.decode(kod)
        except UnicodeDecodeError:
            continue
        if metin_gibi(s):
            return s
    return None


def _arsiv_mi(f: Path, ham: bytes) -> bool:
    if f.suffix.casefold() in OOXML_UZANTILARI:
        return False  # _ooxml_metinleri ayrıca doğrular
    return f.suffix.casefold() in ARSIV_UZANTILARI or ham.startswith(ARSIV_IMZALARI) or ham[257:262] == b"ustar"


def _ooxml_metinleri(ham: bytes) -> list[str]:
    """Office/ODF belgesinin üye adları + metin üyeleri. Üye > 200, açılmış toplam > 16 MiB, '..'/mutlak yol,
    makro (vbaProject.bin ve .bin), iç içe arşiv/belge ya da bozuk zip -> Disarida (yalnız o skill dışarıda)."""
    try:
        with zipfile.ZipFile(io.BytesIO(ham)) as zf:
            uyeler = zf.infolist()
            if len(uyeler) > OOXML_MAKS_UYE:
                raise Disarida("ooxml-cok-uye")
            metinler, toplam = [], 0
            for u in uyeler:
                ad = u.filename.replace("\\", "/")
                parca = [p for p in ad.split("/") if p]
                if ad.startswith("/") or ":" in ad or ".." in parca:
                    raise Disarida("ooxml-yol")
                metinler.append(ad)
                if u.is_dir():
                    continue
                uzanti = Path(ad).suffix.casefold()
                if uzanti == ".bin" or uzanti in ARSIV_UZANTILARI or uzanti in OOXML_UZANTILARI:
                    raise Disarida("ooxml-makro-veya-gomulu")
                with zf.open(u) as f:
                    veri = f.read(ACILMIS_MAKS - toplam + 1)
                toplam += len(veri)
                if toplam > ACILMIS_MAKS:
                    raise Disarida("ooxml-buyuk")
                if veri.startswith(ARSIV_IMZALARI) or veri.startswith(b"\xd0\xcf\x11\xe0"):  # iç içe arşiv / OLE
                    raise Disarida("ooxml-makro-veya-gomulu")
                if uzanti in _OOXML_METIN or ad == "mimetype":
                    metinler.append(veri.decode("utf-8", errors="ignore"))
            return metinler
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error, OSError):
        raise Disarida("ooxml-okunamadi") from None


def _pdf_metinleri(ham: bytes) -> list[str]:
    """PDF'in ham metni + FlateDecode akışlarının (toplam ≤16 MiB) açılmış metni. Görsel süzgeçler atlanır; başka süzgeç
    ya da çözülemeyen akış -> Disarida. Sınır: glif/hex kodlu yazı tipi metni düz terim olarak görünmeyebilir."""
    metinler, toplam = [ham.decode("latin-1")], 0
    for m in _PDF_AKIS.finditer(ham):
        sozluk = ham[max(0, m.start() - 1024):m.start()]
        sozluk = sozluk[sozluk.rfind(b"<<"):] if b"<<" in sozluk else sozluk
        s = _PDF_SUZGEC.search(sozluk)
        suzgecler = re.findall(rb"/(\w+)", s.group(1)) if s else []
        if not suzgecler:
            continue  # sıkıştırılmamış akış ham metinde zaten taranır
        if set(suzgecler) <= _PDF_GORSEL:
            continue
        if suzgecler != [b"FlateDecode"]:
            raise Disarida("pdf-suzgec")
        try:
            d = zlib.decompressobj()
            veri = d.decompress(m.group(1), ACILMIS_MAKS - toplam + 1)
        except zlib.error:
            raise Disarida("pdf-akis-cozulemedi") from None
        toplam += len(veri)
        if toplam > ACILMIS_MAKS:
            raise Disarida("pdf-buyuk")
        metinler.append(veri.decode("latin-1"))
    return metinler


def _ic_metinler(f: Path, ham: bytes) -> list[str] | None:
    """Belge türleri için taranacak iç metinler (OOXML/PDF); diğerleri None."""
    uzanti = f.suffix.casefold()
    if uzanti in OOXML_UZANTILARI:
        return _ooxml_metinleri(ham)
    if uzanti == ".pdf":
        return _pdf_metinleri(ham)
    return None


def kalan_terimler(kok: Path, terimler) -> dict[str, list[str]]:
    """Paket çıktısında kalan nötrleştirme kaynak terimleri. {terim: [dosya]}. Eşleşme katlanmış görünümde kelime sınırlı
    (büyük/küçük, Türkçe İ/ı, aksan, gizli karakter farkı gözetilmez; çok parçalı terimde parçalar arası boşluk/tire/alt
    çizgi/nokta/satır sonu serbest ya da yok). İçerik UTF-8, UTF-16LE/BE, cp1254; URL ve JSON \\uXXXX çözümlü; dosya yolu
    ('/' ayırıcı sayılarak); Office XML üyeleri ve PDF Flate akışları taranır. Arşiv her terim için bulunmuş sayılır.
    Kapsam dışı (bilinen sınır): Base64 ve benzeri kodlanmış içerik."""
    desenler = _terim_desenleri(terimler)
    bulunan: dict[str, list[str]] = {}
    for f in sorted(Path(kok).rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(kok).as_posix()
        ham = f.read_bytes()
        try:
            ic = _ic_metinler(f, ham)
        except Disarida:
            ic = None
            arsiv = True
        else:
            arsiv = ic is None and _arsiv_mi(f, ham)
        if arsiv:
            for t in desenler:
                bulunan.setdefault(t, []).append(rel)
            continue
        cozulen = _metin_coz(ham)
        metinler = ic if ic is not None else (
            [cozulen] if cozulen is not None else [ham.decode(k, errors="ignore") for k in ("utf-8", "utf-16-le", "utf-16-be", "cp1254")])
        gorunum = [g for m in [rel, rel.replace("/", " "), *metinler] for g in _gorunumler(m)]
        for t, d in desenler.items():
            if any(d.search(g) for g in gorunum):
                bulunan.setdefault(t, []).append(rel)
    return bulunan


def _yol_maskele(yol: str, terimler) -> str:
    """Hata iletisinde yol: terim içeren her bileşen *** olur; '/' ile bölünmüş terimde yolun tamamı (terim yazılmaz)."""
    desenler = list(_terim_desenleri(terimler).values())
    icerir = lambda m: any(d.search(g) for d in desenler for g in _gorunumler(m))  # noqa: E731
    maskeli = "/".join("***" if icerir(b) else b for b in yol.split("/"))
    return "***" if icerir(maskeli.replace("/", " ")) else maskeli


def _lock_oku(skills: Path) -> dict:
    dosya = skills / "LOCK.json"
    if not dosya.is_file() or _bag_mi(dosya):
        raise SkillHatasi(f"LOCK.json yok veya geçersiz: {skills}")
    try:
        ham = json.loads(dosya.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise SkillHatasi(f"LOCK.json bozuk: {type(exc).__name__}") from exc
    if not isinstance(ham, dict) or not isinstance(ham.get("skills"), dict):
        raise SkillHatasi("LOCK.json geçersiz şema ('skills' sözlüğü gerekli)")
    return ham["skills"]


def kaynaklari_oku(skills: Path) -> dict[str, dict]:
    """SOURCES.yaml'daki `- {id: x, repository: y, commit: z, trust: t}` satırları (fail-closed doğrulama)."""
    dosya = skills / "SOURCES.yaml"
    sonuc: dict[str, dict] = {}
    if not dosya.is_file():
        return sonuc
    if _bag_mi(dosya):
        raise SkillHatasi("SOURCES.yaml bağ/junction olamaz")
    try:
        metin = dosya.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillHatasi(f"SOURCES.yaml okunamadı: {type(exc).__name__}") from exc
    sources_goruldu = False
    bos_liste = False
    oge_sayisi = 0
    for satir in metin.splitlines():
        s = satir.strip()
        if not s or s.startswith("#"):
            continue
        if re.match(r"^sources\s*:\s*\[\s*\]\s*$", s):
            sources_goruldu = True
            bos_liste = True
            continue
        if re.match(r"^sources\s*:\s*$", s):
            sources_goruldu = True
            continue
        if s.startswith("-"):
            m = re.match(r"^-\s*\{(.*)\}\s*$", s)
            if not m:
                raise SkillHatasi(f"SOURCES.yaml bozuk satır: {s[:80]}")
            al = lambda k: (mm.group(1).strip() if (mm := re.search(rf"(?:^|,\s*){k}:\s*([^,}}]+)", m.group(1))) else None)  # noqa: E731
            kid = al("id")
            if not kid:
                raise SkillHatasi(f"SOURCES.yaml kaydında id eksik: {s[:80]}")
            sonuc[kid.casefold()] = {k: al(k) for k in ("repository", "commit", "trust", "license")}
            oge_sayisi += 1
            continue
        # Diğer geçerli üst düzey YAML meta satırları (örn. version: "1.0.0") dışında bozuk satır reddedilir
        if not re.match(r"^[A-Za-z0-9_.-]+\s*:", s):
            raise SkillHatasi(f"SOURCES.yaml bozuk biçim: {s[:80]}")
    if not sources_goruldu or (not bos_liste and oge_sayisi == 0):
        raise SkillHatasi("SOURCES.yaml geçersiz: 'sources:' bölümü veya kayıt bulunamadı")
    return sonuc


def kaynak_bilgisi(yol: Path, skills: Path, ham: str, kaynak_id: str, kaynaklar: dict[str, dict], p: dict) -> dict:
    """SOURCES.yaml kaydı (LOCK source ya da politika yol_kaynagi öneki); depo/commit yoksa en yakın KAYNAK.md (Repo/Commit)."""
    rel = "/".join(x for x in str(ham).replace("\\", "/").split("/") if x).casefold()
    for onek, kid in sorted(p["yol_kaynagi"].items(), key=lambda x: -len(x[0])):
        if rel == onek or rel.startswith(onek + "/"):
            kaynak_id = kid
            break
    bilgi = dict(kaynaklar.get(kaynak_id, {}))
    kok, dizin = Path(os.path.realpath(skills)), yol
    while not bilgi.get("repository") and dizin != kok and kok in dizin.parents:
        km = next((f for f in dizin.iterdir() if f.name.casefold() == "kaynak.md" and f.is_file() and not _bag_mi(f)), None)
        if km is not None and km.stat().st_size < 64 * 1024:
            metin = km.read_text(encoding="utf-8", errors="replace")
            for anahtar, ad in (("Repo", "repository"), ("Commit", "commit")):
                m = re.search(rf"(?mi)^\W*{anahtar}:\s*(\S+)", metin)
                if m and not bilgi.get(ad):
                    bilgi[ad] = m.group(1)
        dizin = dizin.parent
    return bilgi


PERMISIF = frozenset({"MIT", "ISC", "Unlicense", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause"})
# Hangi lisans iddia edilirse edilsin yeniden dağıtımı/ticari kullanımı kısıtlayan ya da kaynağı açık olmayan lisanslar: fail-closed.
_KISITLI_HER_ZAMAN = re.compile(r"non-?\s?commercial|cc[- ]by[- ]nc|commons clause|\bsspl\b|server side public|business source|\bbusl\b|elastic license")
# Yalnız izinli (MIT/Apache/BSD/ISC) olduğu iddia edilen metinde bulunursa lisansın daraltıldığı anlamına gelir.
_KISITLI_IZINLIDE = re.compile(
    r"only\s+to\s+(?:the\s+)?(?:employees|members|staff|customers)|employees\s+only|internal\s+use\s+only|"
    r"(?:no|without)\s+(?:re-?)?distribution|(?:re-?)?distribution\s+(?:is\s+|are\s+)?(?:strictly\s+)?(?:prohibited|forbidden|not\s+(?:permitted|allowed))|"
    r"(?:not|never)\s+(?:be\s+)?(?:re-?)?(?:distribut|sell|sold|shar)|may\s+not\s+(?:be\s+)?(?:re-?)?distribut|"
    r"\bor\s+(?:under\s+)?(?:the\s+)?(?:a|l)?gpl|\bor\s+(?:under\s+)?(?:the\s+)?gnu\b|dual[- ]licen[sc]ed|all\s+rights\s+reserved\.?\s+(?:no|do\s+not|you\s+may\s+not)|"
    r"(?:personal|educational|research|academic|private|evaluation|non-?profit)(?:\s*(?:,|and|or)\s*\w+)*\s+(?:use|purposes?)\s+only|"
    r"only\s+for\s+(?:personal|educational|research|academic|private|evaluation)|"
    r"\bproprietary\b|\bconfidential\b|(?:forbidden|prohibited|not\s+(?:permitted|allowed))\s+to\s+(?:share|redistribute|distribute|copy|sell|publish)")


def spdx_coz(ifade: str) -> str | None:
    """SPDX kimliği ya da ifadesi -> tek kimlik. WITH istisnası, izinli olmayan işlenen içeren AND/OR ifadesi None (fail-closed);
    yalnız izinli lisanslardan oluşan ifade kararlı biçimde ilk (alfabetik) izinli kimliğe iner."""
    jetonlar = [j for j in re.split(r"[()\s]+", ifade.strip()) if j]
    if not jetonlar:
        return None
    if any(j.lower() == "with" for j in jetonlar):
        return None
    isleler = [BILINEN_SPDX.get(j.lower(), j) for j in jetonlar if j.lower() not in ("and", "or")]
    if not isleler:
        return None
    if len(isleler) == 1:
        return isleler[0]
    return sorted(isleler)[0] if all(i in PERMISIF for i in isleler) else None


def lisans_tani(metin: str) -> str | None:
    """Lisans metninden SPDX kimliği; birden çok, tanınmayan ya da kısıtlı/çift lisans None (fail-closed)."""
    t = " ".join(metin.lower().split())
    if _KISITLI_HER_ZAMAN.search(t):
        return None
    bulunan: set[str] = set()
    for ifade in re.findall(r"spdx-license-identifier:[ \t]*([^\r\n*]+)", metin, flags=re.IGNORECASE):
        c = spdx_coz(re.sub(r"(?:-->|\*/).*$", "", ifade))
        if c is None:
            return None
        bulunan.add(c)
    if "apache license" in t and "version 2.0" in t:
        bulunan.add("Apache-2.0")
    if "permission is hereby granted, free of charge" in t:
        bulunan.add("MIT")
    if re.search(r"permission to use, copy, modify,? (?:and/or|and) distribute this software for any purpose with or without fee", t):
        bulunan.add("ISC")
    if "free and unencumbered software released into the public domain" in t:
        bulunan.add("Unlicense")
    if "redistribution and use in source and binary forms" in t:
        bulunan.add("BSD-3-Clause" if "neither the name" in t else "BSD-2-Clause")
        if "advertising materials" in t:
            bulunan.add("BSD-4-Clause")
    if "sharealike 4.0" in t:
        bulunan.add("CC-BY-SA-4.0")
    if "unity companion license" in t:
        bulunan.add("Unity-Companion")
    if "gnu general public license" in t:
        bulunan.add("GPL-3.0" if "version 3" in t else "GPL-2.0")
    if len(bulunan) != 1:
        return None
    sonuc = next(iter(bulunan))
    if sonuc in PERMISIF and _KISITLI_IZINLIDE.search(t):
        return None
    return sonuc


# ---------------------------------------------------------------- skill çözümleme

def skill_yolu(skills: Path, ad: str, kayit: dict) -> Path:
    ham = kayit.get("path") or kayit.get("temsilci_yol")
    if not ham and str(kayit.get("source", "")).casefold() == "personal":
        ham = f"personal/{ad}"
    if not isinstance(ham, str) or not ham.strip():
        raise Disarida("yol-yok")
    parcalar = [p for p in ham.replace("\\", "/").split("/") if p]
    if parcalar and parcalar[0].casefold() == skills.name.casefold() and len(parcalar) > 1:
        parcalar = parcalar[1:]
    if not parcalar or any(p in (".", "..") or ":" in p for p in parcalar):
        raise Disarida("yol-gecersiz")
    if parcalar[0].casefold() in YASAK_KOKLER:
        raise Disarida(f"yol-yasak-kok:{parcalar[0].casefold()}")
    yol = skills.joinpath(*parcalar)
    if os.path.normcase(os.path.realpath(yol)) != os.path.normcase(os.path.join(os.path.realpath(skills), *parcalar)):
        raise Disarida("bag-veya-kacis")  # üstte junction/symlink: vault dışına kaçış izlenmez
    if not yol.is_dir() or not any(f.name.casefold() == "skill.md" and f.is_file() for f in yol.iterdir()):
        raise Disarida("skill-yok")
    return yol


def lisans_bul(yol: Path, skills: Path, kaynak_id: str, kaynak: dict, p: dict) -> tuple[str, Path | None]:
    """(SPDX, kopyalanacak lisans dosyası). Önce skill klasörü, sonra üst klasörler (skills kökü hariç)."""
    if kaynak_id in p["sahip_kaynaklar"]:
        if p["sahip_lisans"] != "MIT":
            raise Disarida("sahip-lisansi-desteklenmiyor")
        return "MIT", None
    kok = Path(os.path.realpath(skills))
    dizin = yol
    while dizin != kok and kok in dizin.parents:
        adaylar = sorted(f for f in dizin.iterdir() if LISANS_DOSYA_RE.match(f.name) and f.is_file() and not _bag_mi(f))
        if adaylar:
            if adaylar[0].stat().st_size > 256 * 1024:
                raise Disarida("lisans-dosyasi-buyuk")
            tanilan = {lisans_tani(f.read_text(encoding="utf-8", errors="replace")) for f in adaylar}
            if len(tanilan) != 1 or None in tanilan:
                raise Disarida("lisans-belirsiz")
            return tanilan.pop(), adaylar[0]
        dizin = dizin.parent
    if kaynak.get("license"):
        c = spdx_coz(kaynak["license"])
        if c is None:
            raise Disarida("lisans-belirsiz")
        return c, None
    raise Disarida("lisans-yok")


def _skill_dosyalari(yol: Path) -> list[Path]:
    dosyalar: list[Path] = []
    toplam = 0

    def gez(d: Path, derin: int) -> None:
        nonlocal toplam
        if derin > MAKS_DERINLIK:
            raise Disarida("cok-derin")
        for e in sorted(d.iterdir(), key=lambda x: x.name):
            if e.name.casefold() in ATLANAN_AD or e.name.casefold().startswith(".env") or e.name.casefold().endswith(ATLANAN_SON_EK):
                continue
            if _bag_mi(e):
                continue  # izlenmez (kaçış yok)
            if e.is_dir():
                gez(e, derin + 1)
            elif e.is_file():
                st = e.stat()
                if getattr(st, "st_file_attributes", 0) & CEVRIMDISI:
                    raise Disarida("cevrimdisi-dosya")
                if st.st_size > MAKS_DOSYA:
                    raise Disarida("buyuk-dosya")
                ham = e.read_bytes()
                if _arsiv_mi(e, ham):
                    raise Disarida("arsiv-dosyasi")  # içi terim/iz taramasına görünmez
                belge = _ic_metinler(e, ham) is not None  # OOXML/PDF: sınırlı açılır, ihlalde Disarida
                if not belge and e.suffix.casefold() not in METIN_UZANTILARI | IKILI_IZINLI and _metin_coz(ham) is None:
                    raise Disarida("ikili-dosya")
                toplam += st.st_size
                dosyalar.append(e)
                if toplam > MAKS_SKILL or len(dosyalar) > MAKS_DOSYA_SAYISI:
                    raise Disarida("buyuk-skill")

    gez(yol, 0)
    return dosyalar


# ---------------------------------------------------------------- nötrleştirme (yalnız bellekte)

def _span_degistir(metin: str, bul: Callable[[str], list[tuple[int, int, str]]]) -> str:
    """Eşleşmeyi arınmış görünümde ara (bul: arınmış metin -> [(bas, son, yeni)]), değiştirmeyi kaynak metinde yap:
    eşleşme dışındaki meşru Unicode (x², μ, ™, Arapça harekeler, Kiril) aynen kalır."""
    temiz, harita = iz_kapisi.temizle_haritali(metin)
    aralik = sorted(bul(temiz), key=lambda a: (a[0], -(a[1] - a[0])))
    cikti, imlec = [], 0
    for bas, son, yeni in aralik:
        if bas >= son:
            continue
        kb, ks = harita[bas], harita[son - 1] + 1  # bir kaynak karakter birden çok arınmış karakter olabilir
        if kb < imlec:
            continue
        cikti += [metin[imlec:kb], yeni]
        imlec = ks
    return "".join(cikti) + metin[imlec:]


def _regex_bul(desen: re.Pattern[str], yeni: Callable[[re.Match[str]], str]) -> Callable[[str], list[tuple[int, int, str]]]:
    return lambda t: [(m.start(), m.end(), yeni(m)) for m in desen.finditer(t)]


def _katla_esit(temiz: str) -> str:
    kat = iz_kapisi.katla(temiz)
    if len(kat) != len(temiz):  # span haritası uzunluk korunmasına dayanır
        raise Disarida("katlama-uzunlugu")
    return kat


def notrlestir(metin: str, kimlik: iz_kapisi.Kimlik, degistir: dict[str, str] | None = None) -> str:
    """Kişisel izi nötrler. Eşleşme arındırılmış görünümde (NFKD/Mn at/NFKC, gizli karakter, Kiril/Yunan benzerleri) aranır;
    çıktı metni yalnız eşleşen parçalarda değişir."""
    for eski, yeni in ASILI_YOLLAR:
        metin = _span_degistir(metin, _regex_bul(re.compile(re.escape(eski)), lambda _m, y=yeni: y))
    for eski, yeni in (degistir or {}).items():
        # kalan_terimler ile aynı desen: katlanmış (Türkçe/aksan/büyük-küçük), kelime sınırlı, parçalar arası ayırıcı serbest
        if (desen := _terim_deseni(eski)) is None:
            continue
        metin = _span_degistir(metin, lambda t, d=desen, y=yeni: [(m.start(), m.end(), y) for m in d.finditer(_katla_esit(t))])
    metin = _span_degistir(metin, _regex_bul(_KULLANICI_YOLU, lambda _m: "${USER_HOME}"))

    def kimlik_bul(temiz: str) -> list[tuple[int, int, str]]:
        kat = iz_kapisi.katla(temiz)
        if len(kat) != len(temiz):
            raise Disarida("katlama-uzunlugu")
        return [(m.start(), m.end(), NOTR.get(e, "")) for e, d in iz_kapisi._kimlik_desenleri(kimlik) for m in d.finditer(kat)]

    metin = _span_degistir(metin, kimlik_bul)
    metin = _span_degistir(metin, _regex_bul(_ESIT_YER_TUTUCU, lambda m: m.expand(r"\1<kasa klasörü>")))  # "${VAULT_ROOT} = ${VAULT_ROOT}" anlamsız kalmasın
    # kimlikte olmayan e-posta/telefon da kişisel iz sayılır; paketle.py örnek alanlı e-postaları da yasaklar: hepsi nötrlenir
    metin = _span_degistir(metin, _regex_bul(EPOSTA_RE, lambda _m: NOTR["kimlik-eposta"]))
    return _span_degistir(metin, _regex_bul(iz_kapisi._TELEFON, lambda _m: "<telefon>"))


def _on_yaz_duzelt(metin: str, lisans: str) -> str:
    """Frontmatter: sensitivity -> E0, license -> SPDX (yoksa eklenir)."""
    m = re.match(r"---\r?\n(.*?)\r?\n---", metin, re.DOTALL)
    if not m:
        return metin
    govde = re.sub(r"(?m)^(\s*)(sensitivity|hassasiyet)\s*:.*$", r"\1\2: E0", m.group(1))
    if re.search(r"(?m)^license\s*:", govde):
        govde = re.sub(r"(?m)^license\s*:.*$", f"license: {lisans}", govde)
    else:
        govde += f"\nlicense: {lisans}"
    return metin[:m.start(1)] + govde + metin[m.end(1):]


def _aciklama(skill_md: str) -> str:
    satirlar = skill_md.splitlines()
    for i, s in enumerate(satirlar):
        m = re.match(r"description\s*:\s*(.*)$", s)
        if not m:
            continue
        deger = m.group(1).strip()
        if deger in (">", "|", ">-", "|-"):  # YAML blok skaler: girintili devam satırları
            devam = []
            for s2 in satirlar[i + 1:]:
                if s2.strip() and not s2[:1].isspace():
                    break
                devam.append(s2.strip())
            deger = " ".join(x for x in devam if x)
        return deger.strip("\"'")[:300]
    return ""


def _sha_dizin(kok: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in kok.rglob("*") if p.is_file() and p.name != "KAYNAK.md"):
        h.update(f.relative_to(kok).as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def _kaynak_md(ad, kaynak_id, repo, commit, trust, lisans, durum, sha, zaman, kendi) -> str:
    depo = "Masa projesi (kendi skill; kişisel ayrıntılar dışa aktarımda nötrleştirildi)" if kendi else (repo or "bilinmiyor")
    return (f"# Kaynak\n- Skill: {ad}\n- Kaynak: {kaynak_id}\n- Depo: {depo}\n- Commit: {commit or '-'}\n- Lisans: {lisans} (LICENSE)\n"
            f"- Güven: {trust or '-'}\n- İnceleme: {durum}\n- İçerik sha256: {sha}\n- Dışa aktarım: {zaman}\n")


def _kopyala(skill: Path, dosyalar: list[Path], hedef: Path, lisans: str, lisans_dosyasi: Path | None, kendi: bool,
             kimlik: iz_kapisi.Kimlik, p: dict) -> None:
    gorulen: set[str] = set()
    hedef.mkdir(parents=True)
    for f in dosyalar:
        rel = f.relative_to(skill).as_posix()
        try:
            manifest_mod.yol_dogrula(rel)
        except manifest_mod.ManifestHatasi as exc:
            raise Disarida(f"gecersiz-dosya-yolu:{exc}") from None
        if unicodedata.normalize("NFC", rel).casefold() in gorulen:
            raise Disarida("dosya-buyuk-kucuk-cakisma")
        gorulen.add(unicodedata.normalize("NFC", rel).casefold())
        cikis = hedef / rel
        cikis.parent.mkdir(parents=True, exist_ok=True)
        if kendi and f.suffix.lower() in METIN_UZANTILARI:
            try:
                metin = notrlestir(f.read_text(encoding="utf-8"), kimlik, p["degistir"])
            except UnicodeDecodeError:
                raise Disarida("metin-utf8-degil") from None
            if f.name.casefold() == "skill.md":
                metin = _on_yaz_duzelt(metin, lisans)
            cikis.write_text(metin, encoding="utf-8", newline="\n")
        else:
            if not kendi and f.suffix.lower() in METIN_UZANTILARI and EPOSTA_RE.search(f.read_text(encoding="utf-8", errors="ignore")):
                raise Disarida("eposta-iceriyor")  # üçüncü taraf metni değiştirmeyiz; paketle.py e-posta içeren paketi reddeder
            shutil.copyfile(f, cikis)  # mod kopyalanmaz: çıktı salt-okunur kalmaz
    if not any(c.name.casefold() == "license" for c in hedef.iterdir()):
        if lisans_dosyasi is not None:
            if not kendi and EPOSTA_RE.search(lisans_dosyasi.read_text(encoding="utf-8", errors="ignore")):
                raise Disarida("eposta-iceriyor")
            shutil.copyfile(lisans_dosyasi, hedef / "LICENSE")
        elif lisans == "MIT":
            (hedef / "LICENSE").write_text(MIT_METNI, encoding="utf-8", newline="\n")
        else:
            raise Disarida("lisans-dosyasi-yok")


# ---------------------------------------------------------------- ana akış

def disa_aktar(skills: Path, hedef: Path, *, kimlik: iz_kapisi.Kimlik | None = None, politika: dict | None = None,
               zaman: str | None = None, sources_zorunlu: bool = False) -> Rapor:
    skills, hedef = Path(skills), Path(hedef)
    lock = _lock_oku(skills)
    kimlik = kimlik if kimlik is not None else iz_kapisi.kimlik_yukle()
    p = politika if politika is not None else politika_yukle()
    if p.get("yerel_eksik") or not p.get("degistir"):
        raise SkillHatasi("skill_politika.local.toml yok ya da [notr_degistir] boş: kişisel terim nötrleştirmesi yapılmadan skill "
                          f"paketlenmez (örnek: {YEREL_ORNEK}; test için {YEREL_ORTAM} ile sentetik politika verilir)")
    zaman = zaman or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    sources_var = (skills / "SOURCES.yaml").is_file()
    if sources_zorunlu and not sources_var:
        raise SkillHatasi(f"SOURCES.yaml yok: {skills}")
    kaynaklar = kaynaklari_oku(skills)
    # Üçüncü taraf (sahip dışı) paket/opsiyonel/istege skill varsa SOURCES.yaml zorunlu (fail-closed)
    if not sources_var:
        for ad, kayit in lock.items():
            if not isinstance(kayit, dict):
                continue
            cf = unicodedata.normalize("NFC", str(ad)).casefold()
            kid = str(kayit.get("source", "")).casefold()
            sinif = p["ad_sinif"].get(cf) or p["kaynak_sinif"].get(kid) or p["varsayilan"]
            if sinif in ("paket", "opsiyonel", "istege") and kid not in p["sahip_kaynaklar"]:
                raise SkillHatasi(f"SOURCES.yaml eksik (üçüncü taraf skill '{ad}' doğrulanamadı)")
    _yarida_kalanlari_topla(hedef)
    gecici = hedef.parent / f"{hedef.name}.tmp_{uuid.uuid4().hex[:8]}"
    gecici.mkdir(parents=True)
    rapor, katalog, manifest = Rapor(), {}, {}
    cakisma: dict[str, list[str]] = {}
    for ad in lock:
        cakisma.setdefault(unicodedata.normalize("NFC", str(ad)).casefold(), []).append(ad)
    try:
        for ad in sorted(lock, key=str):
            kayit = lock[ad]
            cf = unicodedata.normalize("NFC", str(ad)).casefold()
            klasor = None
            try:
                if not isinstance(kayit, dict) or not AD_RE.match(cf):
                    raise Disarida("gecersiz-kayit-veya-ad")
                if len(cakisma[cf]) > 1:
                    raise Disarida("ayni-ad-cakismasi")
                if kayit.get("review_status") not in IZINLI_DURUM:
                    raise Disarida(f"durum:{kayit.get('review_status')}")
                kaynak_id = str(kayit.get("source", "")).casefold()
                sinif = p["ad_sinif"].get(cf) or p["kaynak_sinif"].get(kaynak_id) or p["varsayilan"]
                if sinif not in ("paket", "opsiyonel", "istege"):
                    raise Disarida(f"dagitim:{sinif}")
                yol = skill_yolu(skills, ad, kayit)
                kendi = kaynak_id in p["sahip_kaynaklar"]
                kay = kaynak_bilgisi(yol, skills, kayit.get("path") or kayit.get("temsilci_yol") or "", kaynak_id, kaynaklar, p)
                lisans, lisans_dosyasi = lisans_bul(yol, skills, kaynak_id, kay, p)
                if lisans not in p["izinli"] | p["kisitli"]:
                    raise Disarida(f"lisans-listede-yok:{lisans}")
                repo, commit = kay.get("repository"), kay.get("commit")
                if not kendi and not repo:
                    raise Disarida("kaynak-baglantisi-yok")
                if kendi and sinif == "istege":
                    raise Disarida("kendi-skill-katalog-olamaz")
                skill_md = next(f for f in yol.iterdir() if f.name.casefold() == "skill.md")
                aciklama = _aciklama(skill_md.read_text(encoding="utf-8", errors="replace"))
                girdi = {"name": cf, "license": lisans, "source": kaynak_id, "repository": repo, "commit": commit,
                         "review_status": kayit["review_status"], "description": notrlestir(aciklama, kimlik, p["degistir"]) if kendi else aciklama}
                if sinif in ("paket", "opsiyonel") and lisans in p["izinli"]:
                    dosyalar = _skill_dosyalari(yol)
                    alt_dizin = "opsiyonel" if sinif == "opsiyonel" else ("kendi" if kendi else "ucuncu")
                    klasor = gecici / alt_dizin / cf
                    _kopyala(yol, dosyalar, klasor, lisans, lisans_dosyasi, kendi, kimlik, p)
                    if not kendi and kalan_terimler(klasor, p["degistir"]):
                        raise Disarida("kisisel-terim")  # üçüncü taraf metni değiştirilmez: yalnız bu skill dışarıda
                    sha = _sha_dizin(klasor)
                    (klasor / "KAYNAK.md").write_text(_kaynak_md(cf, kaynak_id, repo, commit, kay.get("trust"), lisans,
                                                                  kayit["review_status"], sha, zaman, kendi), encoding="utf-8", newline="\n")
                    meta = {
                        "license": lisans,
                        "sha256": sha,
                        "source": kaynak_id,
                        "dizin": f"{alt_dizin}/{cf}",
                        "files": sorted(f.relative_to(klasor).as_posix() for f in klasor.rglob("*") if f.is_file()),
                    }
                    if sinif == "opsiyonel":
                        meta["opsiyonel"] = True
                        if arac := p["opsiyonel_arac"].get(cf):
                            meta["gerekli_arac"] = arac
                        rapor.opsiyonel.append(cf)
                    else:
                        rapor.paket.append(cf)
                    manifest[cf] = meta
                else:  # istege ya da kısıtlı lisanslı paket adayı: yalnız kaynak bağlantısı
                    if not kendi and any(d.search(g) for d in _terim_desenleri(p["degistir"]).values()
                                         for g in _gorunumler(json.dumps(girdi, ensure_ascii=False))):
                        raise Disarida("kisisel-terim")
                    katalog[cf] = {**girdi, "dagitim": "istege"}
                    rapor.katalog.append(cf)
            except Disarida as exc:
                if klasor is not None:
                    _rmtree(klasor)
                rapor.disarida[str(ad)] = str(exc)
            except (OSError, UnicodeError) as exc:
                if klasor is not None:
                    _rmtree(klasor)
                rapor.disarida[str(ad)] = f"okuma-hatasi:{type(exc).__name__}"
        for ad in set(manifest) & set(katalog):
            raise SkillHatasi(f"hem paket hem katalog: {ad}")
        (gecici / "katalog.json").write_text(json.dumps({"version": "1.0.0", "generated_at": zaman, "skills": dict(sorted(katalog.items()))},
                                                        ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        ihracat_doc: dict = {
            "version": "1.0.0",
            "exported_at": zaman,
            "skills_count": len(manifest),
            "skills": dict(sorted(manifest.items())),
        }
        if p.get("profiller"):
            ihracat_doc["profiller"] = dict(sorted(p["profiller"].items()))
        if p.get("opsiyonel_arac"):
            ihracat_doc["opsiyonel_arac"] = dict(sorted(p["opsiyonel_arac"].items()))
        (gecici / "IHRACAT.json").write_text(json.dumps(ihracat_doc, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
        kalan = kalan_terimler(gecici, p["degistir"])
        if kalan:
            ozet = "\n".join(f"  {len(d)} dosyada kaldı: {', '.join(_yol_maskele(x, p['degistir']) for x in d[:3])}" + f" (terim #{n})"
                             for n, (_t, d) in enumerate(kalan.items(), 1))
            raise SkillHatasi("nötrleştirme tablosundaki terim(ler) çıktıda kaldı, çıktı yayımlanmadı (terim değeri yazılmaz):\n" + ozet)
        kapi = iz_kapisi.tara([gecici], kimlik=kimlik, izin=None, istisnalar=[], izin_denetle=False, bolgeler=["ucuncu/*"])
        if not kapi.temiz:
            raise SkillHatasi("iz kapısı engelledi, çıktı yayımlanmadı:\n" + kapi.metin(30))
        sirlar = yayin_hazirla.sir_tara(gecici)
        if sirlar:
            ozet = "\n".join(f"  [sir:{b.kural}] {b.dosya} @ {b.konum} -> {b.deger}" for b in sirlar[:20])
            raise SkillHatasi("sır taraması engelledi, çıktı yayımlanmadı:\n" + ozet)
        _yayimla(gecici, hedef)
    except BaseException:
        _rmtree(gecici)
        raise
    return rapor


def _yarida_kalanlari_topla(hedef: Path) -> None:
    """Önceki kesintiden kalanlar: hedef yokken `.eski_*` varsa geri koy; 1 saatten eski `.tmp_*` ve artık `.eski_*` sil."""
    if not hedef.parent.is_dir():
        return
    eskiler = sorted(hedef.parent.glob(hedef.name + ".eski_*"))
    if not hedef.exists() and eskiler:
        os.replace(eskiler.pop(), hedef)
    simdi = time.time()
    for k in [*hedef.parent.glob(hedef.name + ".tmp_*"), *eskiler]:
        try:
            if simdi - k.stat().st_mtime < TMP_YASI_S:
                continue  # başka bir sürecin canlı hazırlık klasörü olabilir
        except OSError:
            continue
        _rmtree(k)


def _yayimla(gecici: Path, hedef: Path) -> None:
    eski = None
    if hedef.exists():
        eski = hedef.parent / f"{hedef.name}.eski_{uuid.uuid4().hex[:8]}"
        os.replace(hedef, eski)
    try:
        os.replace(gecici, hedef)
    except OSError:
        if eski is not None:
            os.replace(eski, hedef)  # yeni konamadı: eskiyi geri koy
        raise
    if eski is not None:
        _rmtree(eski)


def kaynak_coz(root: Path, acik: Path | None = None) -> Path | None:
    """--kaynak > MASA_SKILLS_KAYNAK > masa.toml/masa.local.toml paths.vault_root + 'skills'. Yoksa None."""
    if acik:
        return Path(acik)
    if os.environ.get("MASA_SKILLS_KAYNAK"):
        return Path(os.environ["MASA_SKILLS_KAYNAK"])
    ham = None
    for ad in ("masa.toml", "masa.local.toml"):
        d = root / ad
        if d.is_file():
            try:
                ham = tomllib.loads(d.read_text(encoding="utf-8-sig")).get("paths", {}).get("vault_root") or ham
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                continue
    if not ham:
        return None
    v = Path(os.path.expandvars(os.path.expanduser(ham)))
    return ((v if v.is_absolute() else root / v).resolve()) / "skills"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="U5 skill dışa aktarımı (vault salt okunur)")
    ap.add_argument("--kaynak", type=Path, help="vault skills klasörü (yoksa ortam/yapılandırmadan)")
    ap.add_argument("--hedef", type=Path, required=True, help="çıktı klasörü (paket/skills)")
    ap.add_argument("--politika", type=Path, default=None)
    ap.add_argument("--liste", action="store_true", help="dışarıda kalanları nedenleriyle yaz")
    a = ap.parse_args(argv)
    kaynak = kaynak_coz(iz_kapisi.ROOT_DIR, a.kaynak)
    if kaynak is None or not kaynak.is_dir():
        print("[skill] HATA: skills kaynağı bulunamadı (--kaynak / MASA_SKILLS_KAYNAK / masa.toml vault_root)", file=sys.stderr)
        return 1
    try:
        r = disa_aktar(kaynak, a.hedef, politika=politika_yukle(a.politika))
    except (SkillHatasi, OSError, ValueError) as exc:
        print(f"[skill] HATA: {exc}", file=sys.stderr)
        return 1
    print("[skill] " + r.ozet())
    if a.liste:
        for ad, neden in sorted(r.disarida.items()):
            print(f"  disarida {ad}: {neden}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
