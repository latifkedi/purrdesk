"""Masa kurulum durum günlüğü (K2): `data/kurulum/durum.json` şeması + idempotent adım çalıştırıcı.

Yalnız standart kütüphane kullanır: kurulum anında gömülü `runtime\\python\\python.exe -I` ile koşar
(henüz .venv yok). K4 (ilk açılış ekranı) aynı şemayı içe aktarır.

Şema (sürüm 1):
    {
      "surum": 1,
      "guncelleme": "2026-11-18T10:00:00+00:00",
      "adimlar": {
        "<adım adı>": {
          "durum": "bekliyor" | "suruyor" | "tamam" | "hata" | "atlandi",
          "parmak_izi": str | null,   # adımın neyle tamamlandığı (sürüm, wheel listesi özeti...)
          "zaman": ISO-8601 | null,   # son durum değişikliği
          "hata": str | null,         # hata ya da atlanma nedeni (ör. "ag-yok")
          "olusturulanlar": [str],    # adımın yarattığı yollar (geri alma/temizlik için)
          "pid": int | null           # 'suruyor' iken koşan süreç
        }
      }
    }

Kurallar:
- Yazım atomiktir (aynı klasörde geçici dosya + os.replace); bozuk dosya `.bozuk` olarak saklanıp sıfırdan başlanır.
- 'tamam' + aynı parmak izi + (varsa) `zaten_tamam()` doğrulaması → adım atlanır (tekrar çalıştırma ucuz).
- 'suruyor' kalmış (süreci ölmüş) ya da 'hata' adımı yarım sayılır: önce `temizle(olusturulanlar)`, sonra baştan.
- 'suruyor' ve süreci hâlâ yaşıyorsa ikinci çalıştırıcı reddedilir (AdimMesgul).

CLI (NSIS POSTINSTALL gizli çağırır):
    runtime\\python\\python.exe -I tools\\kurulum_adim.py kur --hedef <kurulum klasörü> [--surum 0.1.0]
    python tools\\kurulum_adim.py durum --hedef <klasör>
Çıkış: 0 hepsi tamam, 2 bir adım hata verdi (durum.json'da yazılı), 3 başka kurulum sürüyor (kurulum.kilit).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

SEMA_SURUMU = 1

# Sıra önemlidir: ilk açılış ekranı bu sırayla gösterir.
ADIMLAR: tuple[str, ...] = (
    "dosyalar",
    "runtime",
    "venv",
    "bagimliliklar",
    "yapilandirma",
    "kisayollar",
    "claude",
    "agy",
    "skills",
    "hooklar",
    "statusline",
    "gorev",
)
# NSIS'in (çevrimdışı) yaptığı adımlar; geri kalanı ilk açılış ekranının (K4).
KURULUM_ADIMLARI: tuple[str, ...] = ("dosyalar", "runtime", "venv", "bagimliliklar")
# U3: 6 adımlı kurulum sihirbazı adımları (`durum.json` içindeki isteğe bağlı `sihirbaz` bölümünde izlenir).
SIHIRBAZ_ADIMLARI: tuple[str, ...] = ("dil", "hitap", "vault", "kod", "araclar", "profil", "tamam")

BEKLIYOR = "bekliyor"
SURUYOR = "suruyor"
TAMAM = "tamam"
HATA = "hata"
ATLANDI = "atlandi"
DURUMLAR: tuple[str, ...] = (BEKLIYOR, SURUYOR, TAMAM, HATA, ATLANDI)

ISARET_DOSYASI = ".masa-kurulum"
VENV_ISARETI = ".masa-venv"  # Masa'nın oluşturduğu .venv içine yazılır; kaldir yalnız işaretli .venv'i siler
DURUM_GORELI = Path("data") / "kurulum" / "durum.json"
# Süreci yaşıyor görünse bile bu kadar eski 'suruyor' kaydı yarım sayılır (PID yeniden kullanımı).
SURUYOR_ZAMAN_ASIMI_SN = 2 * 60 * 60
CREATE_NO_WINDOW = 0x08000000


class AdimAtlandi(Exception):
    """Adım bilerek atlandı (ör. ağ yok); durum 'atlandi', neden 'hata' alanına yazılır."""


class AdimMesgul(RuntimeError):
    """Aynı adım başka bir canlı süreçte sürüyor."""


def simdi() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def bos_adim() -> dict:
    return {"durum": BEKLIYOR, "parmak_izi": None, "zaman": None, "hata": None, "olusturulanlar": [], "pid": None}


def bos_durum() -> dict:
    return {"surum": SEMA_SURUMU, "guncelleme": None, "adimlar": {ad: bos_adim() for ad in ADIMLAR}}


def durum_yolu(hedef: Path) -> Path:
    return Path(hedef) / DURUM_GORELI


def _normalle(veri: object) -> dict:
    """Eksik/yanlış alanları onarır; bilinmeyen adımları korur (ileri uyum)."""
    if not isinstance(veri, dict) or not isinstance(veri.get("adimlar"), dict):
        raise ValueError("şema dışı durum dosyası")
    sonuc = bos_durum()
    sonuc["guncelleme"] = veri.get("guncelleme")
    for ad, kayit in veri["adimlar"].items():
        if not isinstance(kayit, dict):
            continue
        adim = bos_adim()
        adim.update({k: kayit[k] for k in adim if k in kayit})
        if adim["durum"] not in DURUMLAR:
            adim["durum"] = BEKLIYOR
        if not isinstance(adim["olusturulanlar"], list):
            adim["olusturulanlar"] = []
        sonuc["adimlar"][ad] = adim
    if isinstance(veri.get("sihirbaz"), dict):
        sonuc["sihirbaz"] = dict(veri["sihirbaz"])
    return sonuc


def sihirbaz_oku(yol: Path) -> dict | None:
    """`durum.json` içindeki kayıtlı sihirbaz durumunu döner; yoksa None."""
    veri = oku(yol)
    sih = veri.get("sihirbaz")
    return dict(sih) if isinstance(sih, dict) else None


def sihirbaz_yaz(
    yol: Path,
    durum: dict,
    *,
    olusturulanlar: list[str] | None = None,
    tamamlandi: bool = False,
) -> dict:
    """Sihirbaz durumunu atomik kaydeder; `yapilandirma` adımının `olusturulanlar` ve tamamlanma kaydını günceller."""
    veri = oku(yol)
    veri["sihirbaz"] = dict(durum)
    yap = veri["adimlar"]["yapilandirma"]
    if olusturulanlar:
        mevcut = list(yap.get("olusturulanlar") or [])
        for p in olusturulanlar:
            if str(p) not in mevcut:
                mevcut.append(str(p))
        yap["olusturulanlar"] = mevcut
    if tamamlandi:
        yap["durum"] = TAMAM
        yap["zaman"] = simdi()
        yap["hata"] = None
        yap["pid"] = None
        yap["parmak_izi"] = str(durum.get("vault_root") or "sihirbaz")
    atomik_yaz(yol, veri)
    return veri


def oku(yol: Path) -> dict:
    """Durum dosyasını okur; yoksa boş şema. Bozuksa `<ad>.bozuk` olarak saklar ve boş döner."""
    yol = Path(yol)
    try:
        ham = yol.read_text(encoding="utf-8")
    except FileNotFoundError:
        return bos_durum()
    try:
        return _normalle(json.loads(ham))
    except (ValueError, TypeError):
        with contextlib.suppress(OSError):
            os.replace(yol, yol.with_name(yol.name + ".bozuk"))
        return bos_durum()


def atomik_yaz(yol: Path, veri: dict) -> None:
    """Geçici dosyaya yazar, diske zorlar, sonra yerine koyar: yarıda kesilme eski ya da yeni dosyayı bırakır."""
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(f"{yol.name}.{os.getpid()}.tmp")
    veri = dict(veri, guncelleme=simdi())
    try:
        with open(gecici, "w", encoding="utf-8", newline="\n") as f:
            json.dump(veri, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        for deneme in range(20):  # Windows: okuyan biri dosyayı tutuyorsa replace kısa süre PermissionError verir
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


def surec_yasiyor(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes  # os.kill(pid, 0) Windows'ta süreci SONLANDIRIR; yalnız sorgu yapılır

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5  # erişim reddi = süreç var
    try:
        kod = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(kod)):
            return False
        return kod.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _yarim_mi(kayit: dict) -> bool:
    if kayit["durum"] == HATA:
        return True
    if kayit["durum"] != SURUYOR:
        return False
    if not surec_yasiyor(kayit.get("pid")):
        return True
    try:
        yas = (datetime.now(UTC) - datetime.fromisoformat(kayit["zaman"])).total_seconds()
    except (TypeError, ValueError):
        return True
    return yas > SURUYOR_ZAMAN_ASIMI_SN


class Baglam:
    """Çalışan adıma verilir: yaratılan her yolu iş yapmadan ÖNCE kaydettirir (çökmede temizlenebilsin)."""

    def __init__(self, yol: Path, ad: str):
        self.yol = yol
        self.ad = ad

    def olusturuldu(self, hedef: str | Path) -> None:
        veri = oku(self.yol)
        liste = veri["adimlar"][self.ad]["olusturulanlar"]
        if str(hedef) not in liste:
            liste.append(str(hedef))
            atomik_yaz(self.yol, veri)


def adim_calistir(
    yol: Path,
    ad: str,
    parmak_izi: str | None,
    is_: Callable[[Baglam], None],
    *,
    temizle: Callable[[list[str]], None] | None = None,
    zaten_tamam: Callable[[], bool] | None = None,
) -> str:
    """Tek adımı idempotent koşar; son durumu döndürür ('tamam' | 'hata' | 'atlandi').

    Hata yutulmaz kaydedilir: durum 'hata', metin 'hata' alanında; çağıran dönen değere bakar.
    """
    if ad not in ADIMLAR:
        raise ValueError(f"bilinmeyen adım: {ad}")
    yol = Path(yol)
    veri = oku(yol)
    kayit = veri["adimlar"][ad]
    if kayit["durum"] == SURUYOR and not _yarim_mi(kayit):
        raise AdimMesgul(f"'{ad}' adımı başka bir süreçte sürüyor (pid {kayit.get('pid')})")
    if kayit["durum"] == TAMAM and kayit["parmak_izi"] == parmak_izi and (zaten_tamam is None or zaten_tamam()):
        return TAMAM
    if _yarim_mi(kayit) and temizle is not None and kayit["olusturulanlar"]:
        temizle(list(kayit["olusturulanlar"]))
        kayit["olusturulanlar"] = []
    kayit.update(durum=SURUYOR, zaman=simdi(), hata=None, pid=os.getpid())
    atomik_yaz(yol, veri)

    son, metin = TAMAM, None
    try:
        is_(Baglam(yol, ad))
    except AdimAtlandi as exc:
        son, metin = ATLANDI, str(exc) or "atlandi"
    except Exception as exc:  # noqa: BLE001 - her hata kayda geçmeli, kurulum çökmemeli
        son, metin = HATA, f"{type(exc).__name__}: {exc}"[:2000]
    veri = oku(yol)  # adım çalışırken olusturuldu() dosyayı güncelledi
    veri["adimlar"][ad].update(
        durum=son, zaman=simdi(), hata=metin, pid=None, parmak_izi=parmak_izi if son == TAMAM else None
    )
    atomik_yaz(yol, veri)
    return son


def _python_ortami_mi(ad: str) -> bool:
    u = ad.upper()
    return u.startswith(("PYTHON", "PIP_")) or u in ("VIRTUAL_ENV", "__PYVENV_LAUNCHER__")


def _kos(komut: list[str], zaman_asimi: int = 900, **ek_env: str) -> None:
    """Pencere açmadan koşar; başarısızsa son çıktı satırlarıyla hata fırlatır."""
    # Allowlist: kullanıcının hiçbir PYTHON*/PIP_*/VIRTUAL_ENV değişkeni (PYTHONWARNINGS, PYTHONHASHSEED, PIP_USER...)
    # geçmez; yalnız aşağıdakiler ve ek_env (PYTHONPATH gibi bilerek verilenler) ayarlanır. PYTHONSAFEPATH + güvenli cwd:
    # kurulumcunun çalıştığı klasördeki (Downloads vb.) pip.py/yaml.py gölge modülleri içe aktarılmaz.
    env = {k: v for k, v in os.environ.items() if not _python_ortami_mi(k)}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONNOUSERSITE="1", PYTHONSAFEPATH="1", **ek_env)
    sonuc = subprocess.run(
        komut,
        cwd=Path(komut[0]).parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=zaman_asimi,
        env=env,
        creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    if sonuc.returncode != 0:
        kuyruk = "\n".join((sonuc.stdout + "\n" + sonuc.stderr).strip().splitlines()[-8:])
        raise RuntimeError(f"{Path(komut[0]).name} çıkış {sonuc.returncode}: {kuyruk}")


def _dosya_ozeti(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for parca in iter(lambda: f.read(1 << 20), b""):
            h.update(parca)
    return h.hexdigest()


def _kokun_icinde(yol: Path, kok: Path) -> bool:
    """yol, kok'un KESİN alt öğesi mi (kökün kendisi, üstü ya da dışı değil)."""
    try:
        return yol.relative_to(kok) != Path(".")
    except ValueError:
        return False


def _sil(yollar: list[str], kok: Path) -> None:
    """Yalnız kurulum klasörünün içindeki yolları siler; kökün kendisine, üstüne, dışına dokunmaz; junction izlemez."""
    kok = Path(kok).resolve()
    for y in yollar:
        p = Path(y)
        if not _kokun_icinde(Path(os.path.abspath(p)), kok):
            continue  # kurulum dışı, kökün kendisi ya da '..' ile kaçan yol
        if p.is_junction() or p.is_symlink():
            p.unlink()  # bağın kendisi silinir, hedefi izlenmez
        elif p.is_dir():
            if _kokun_icinde(p.resolve(), kok):
                shutil.rmtree(p)
        elif p.exists():
            p.unlink()


KILIT_GORELI = Path("data") / "kurulum" / "kurulum.kilit"


class KurulumSuruyor(RuntimeError):
    """Aynı klasörde başka bir kurulum süreci çalışıyor."""


def surec_kimligi(pid: int) -> tuple[int, str] | None:
    """(oluşturma zamanı, exe adı); süreç yoksa ya da sorgulanamıyorsa None. PID yeniden kullanımını ayırt eder."""
    if sys.platform != "win32" or not pid or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        zamanlar = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(ctypes.c_void_p(h), *(ctypes.byref(z) for z in zamanlar)):
            return None
        olusturma = (zamanlar[0].dwHighDateTime << 32) | zamanlar[0].dwLowDateTime
        tampon = ctypes.create_unicode_buffer(32768)
        boyut = wintypes.DWORD(len(tampon))
        ad = ""
        if k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, tampon, ctypes.byref(boyut)):
            ad = Path(tampon.value).name.lower()
        return olusturma, ad
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _kilit_icerigi() -> str:
    kimlik = surec_kimligi(os.getpid())
    return json.dumps({"pid": os.getpid(), "olusturma": kimlik[0] if kimlik else None,
                       "exe": kimlik[1] if kimlik else None, "zaman": time.time()})


def _kilit_bayat_mi(kilit: Path) -> bool:
    """Bayat: bozuk/boş, süresi (SURUYOR_ZAMAN_ASIMI_SN) geçmiş, sahibi ölü ya da PID başka bir sürece geçmiş."""
    try:
        ham = kilit.read_text(encoding="utf-8").strip()
        yas = time.time() - kilit.stat().st_mtime
    except OSError:
        return True
    try:
        veri = json.loads(ham)
        if not isinstance(veri, dict):
            raise ValueError
        pid = int(veri.get("pid") or 0)
        yas = time.time() - float(veri.get("zaman") or 0)
    except (ValueError, TypeError):
        return True
    if yas > SURUYOR_ZAMAN_ASIMI_SN or not surec_yasiyor(pid):
        return True
    beklenen = (veri.get("olusturma"), veri.get("exe"))
    if beklenen == (None, None):
        return False  # kimlik yazılamamış (sorgu izni yok): yalnız yaşam + süreye güvenilir
    simdiki = surec_kimligi(pid)
    return simdiki is not None and simdiki != beklenen


@contextlib.contextmanager
def kurulum_kilidi(hedef: Path):
    """Süreçler arası kilit (O_EXCL kilit dosyası: PID, süreç oluşturma zamanı, exe adı, yazım zamanı).

    Sahibi ölmüşse, PID başka bir sürece geçmişse (oluşturma zamanı/exe tutmuyor) ya da kilit
    SURUYOR_ZAMAN_ASIMI_SN'den eskiyse bayat sayılıp alınır. NSIS kurulumu ve ilk açılış ekranı (K4) kullanır.
    """
    kilit = Path(hedef) / KILIT_GORELI
    kilit.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(kilit, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if not _kilit_bayat_mi(kilit):
                raise KurulumSuruyor("kurulum zaten sürüyor; bitmesini bekleyin") from None
            with contextlib.suppress(FileNotFoundError):
                kilit.unlink()
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_kilit_icerigi())
        break
    else:
        raise KurulumSuruyor("kurulum kilidi alınamadı")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            kilit.unlink()


def kur(hedef: Path, surum: str) -> int:
    """NSIS sonrası çevrimdışı adımlar: dosyalar → runtime → venv → bagimliliklar. Çıkış kodu döndürür."""
    hedef = Path(hedef).resolve()
    yol = durum_yolu(hedef)
    runtime_py = hedef / "runtime" / "python" / "python.exe"
    venv = hedef / ".venv"
    venv_py = venv / "Scripts" / "python.exe"
    wheels = hedef / "wheels"
    gereksinim = wheels / "gereksinimler.txt"

    def dosyalar(_: Baglam) -> None:
        for gerekli in ("masa.exe", "masa.toml", "daemon/src/masa_daemon/__main__.py"):
            if not (hedef / gerekli).exists():
                raise FileNotFoundError(f"kurulum dosyası eksik: {gerekli}")
        # İşaret dosyası: kaldırıcı (K3) yalnız bunu taşıyan klasörde siler. Eski zip kurulumu da böylece benimsenir.
        (hedef / ISARET_DOSYASI).write_text(f"masa {surum}\n", encoding="utf-8")

    def runtime(_: Baglam) -> None:
        if not runtime_py.is_file():
            raise FileNotFoundError(f"gömülü Python yok: {runtime_py}")
        _kos([str(runtime_py), "-I", "-c", "import sys, venv, ensurepip; assert sys.version_info[:2] == (3, 14)"], 120)

    def runtime_izi() -> str:
        return _dosya_ozeti(runtime_py) if runtime_py.is_file() else "yok"

    def venv_saglam() -> bool:
        cfg = venv / "pyvenv.cfg"
        if not (venv_py.is_file() and (venv / "Scripts" / "pythonw.exe").is_file() and cfg.is_file()):
            return False
        # Eski zip kurulumu sistem Python'una bağlı .venv bırakır: gömülü runtime'a bağlı değilse yeniden kurulur.
        for satir in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            anahtar, _, deger = satir.partition("=")
            if anahtar.strip().lower() == "home":
                return Path(deger.strip()).resolve() == runtime_py.parent.resolve()
        return False

    def venv_kur(b: Baglam) -> None:
        if venv.exists():
            shutil.rmtree(venv)  # yarım ya da yabancı .venv: kilitliyse hata kaydedilir, tekrar çalıştırmada denenir
        b.olusturuldu(venv)
        _kos([str(runtime_py), "-I", "-m", "venv", str(venv)], 600)
        if not venv_saglam():
            raise RuntimeError(".venv oluştu ama doğrulanamadı (pythonw.exe ya da pyvenv.cfg eksik)")
        (venv / VENV_ISARETI).write_text("masa\n", encoding="utf-8")

    def bagimlilik_izi() -> str:
        return hashlib.sha256(gereksinim.read_bytes()).hexdigest() if gereksinim.is_file() else "yok"

    def bagimliliklar_import() -> bool:
        try:
            _kos([str(venv_py), "-s", "-P", "-c", "import fastapi, uvicorn, pydantic, websockets, winpty, psutil, yaml, masa_daemon"],
                 120, PYTHONPATH=str(hedef / "daemon" / "src"))
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return False
        return True

    def bagimliliklar(_: Baglam) -> None:
        if not gereksinim.is_file():
            raise FileNotFoundError(f"wheel listesi yok: {gereksinim}")
        _kos([str(venv_py), "-I", "-X", "utf8", "-m", "pip", "install", "--no-index", "--find-links", str(wheels),
              "--isolated", "--no-cache-dir", "--disable-pip-version-check", "--no-warn-script-location", "-r", str(gereksinim)], 900)
        if not bagimliliklar_import():
            raise RuntimeError("bağımlılıklar kuruldu ama masa_daemon içe aktarılamadı")

    def venv_temizle(yollar: list[str]) -> None:
        _sil(yollar, hedef)

    adimlar = (
        ("dosyalar", surum, dosyalar, None, lambda: (hedef / ISARET_DOSYASI).is_file()),
        ("runtime", runtime_izi(), runtime, None, None),
        ("venv", runtime_izi(), venv_kur, venv_temizle, venv_saglam),
        # Yeni .venv kurulduysa bağımlılıklar parmak izi aynı olsa bile import denetimi yeniden kurdurur.
        ("bagimliliklar", bagimlilik_izi(), bagimliliklar, None, bagimliliklar_import),
    )
    try:
        with kurulum_kilidi(hedef):
            kod = _adimlari_kos(yol, adimlar)
            if kod == 0:
                _skills_adimi(yol, hedef, surum)  # U6: kritik değil; hata kurulumu bozmaz
            return kod
    except KurulumSuruyor as exc:
        print(f"[kurulum] {exc}", file=sys.stderr)
        return 3


def skills_adimi(
    yol: Path,
    hedef: Path,
    surum: str,
    ev: Path | None = None,
    araclar: tuple[str, ...] | None = None,
    *,
    profil: str | None = None,
    algilanan_araclar: tuple[str, ...] | None = None,
) -> str:
    """paket/skills -> ajan skill klasörleri (tools/skill_bagla.py). Aidiyet kaydı skill-baglar.json'da; durum.json'da adım 'skills'.

    Skill paketi yoksa ev dizinine dokunmadan 'tamam'. Her çalıştırmada yeniden bağlar (güncellemede eski/kalkan bağlar düzelir).
    """
    # Hazırlık kopyasından (PLUGINSDIR) koşarken yan modül yok: kurulmuş tools\ klasörüne bak.
    for klasor in (Path(__file__).resolve().parent, Path(hedef) / "tools"):
        sys.path.insert(0, str(klasor))
        try:
            import skill_bagla
            break
        except ImportError:
            continue
        finally:
            sys.path.pop(0)
    else:
        raise ImportError("skill_bagla.py bulunamadı")

    def is_(b: Baglam) -> None:
        s = skill_bagla.bagla_tum(
            hedef,
            ev,
            araclar=araclar,
            surum=surum,
            profil=profil,
            algilanan_araclar=algilanan_araclar,
        )
        if s["hatalar"]:
            raise RuntimeError(f"{len(s['hatalar'])} skill bağlanamadı (ilk: {s['hatalar'][0].get('neden')})")

    return adim_calistir(yol, "skills", surum, is_, zaten_tamam=lambda: False)


def _skills_adimi(yol: Path, hedef: Path, surum: str) -> None:
    try:
        son = skills_adimi(yol, hedef, surum)
    except Exception as exc:  # noqa: BLE001 - ImportError, AdimMesgul vb.: kurulum sürer
        print(f"[kurulum] skills: atlandi ({type(exc).__name__}: {exc})", file=sys.stderr)
        return
    print(f"[kurulum] skills: {son}")


def _adimlari_kos(yol: Path, adimlar: tuple) -> int:
    for ad, iz, is_, temizle, zaten in adimlar:
        try:
            son = adim_calistir(yol, ad, iz, is_, temizle=temizle, zaten_tamam=zaten)
        except AdimMesgul as exc:
            print(f"[kurulum] {exc}", file=sys.stderr)
            return 3
        print(f"[kurulum] {ad}: {son}")
        if son != TAMAM:
            print(f"[kurulum] {ad} hata: {oku(yol)['adimlar'][ad]['hata']}", file=sys.stderr)
            return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa kurulum adımları")
    alt = ap.add_subparsers(dest="komut", required=True)
    k = alt.add_parser("kur", help="çevrimdışı kurulum adımlarını koş (NSIS POSTINSTALL)")
    k.add_argument("--hedef", type=Path, required=True)
    k.add_argument("--surum", default="0")
    d = alt.add_parser("durum", help="durum.json'u yazdır")
    d.add_argument("--hedef", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.komut == "kur":
        return kur(args.hedef, args.surum)
    print(json.dumps(oku(durum_yolu(args.hedef)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
