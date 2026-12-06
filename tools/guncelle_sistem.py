"""Masa güncelleyici sistem yardımcıları (U2): disk alanı, süreç/terminal, SQLite yedek, atomik takas.

Yalnız standart kütüphane (+ varsa isteğe bağlı psutil) kullanır.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

try:
    import psutil
except ImportError:  # pragma: no cover - gömülü runtime'da psutil olmadan da çalışsın
    psutil = None  # type: ignore[assignment]

MOVEFILE_DELAY_UNTIL_REBOOT = 4
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
VARSAYILAN_EK_BOS_ALAN = 50 * 1024 * 1024  # 50 MB
TUTULAN_YEDEK = 5  # data/yedek altında saklanan en yeni SQLite yedeği sayısı
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
# Güncelleyicinin ürettiği geçici ad: `<ad>.yeni_<etiket>` / `<ad>.eski_<etiket>`; üretim ve temizlik aynı deseni kullanır.
ETIKET_DESENI = r"\d{8}T\d{6}Z_[0-9a-f]{8}"
YENI_GECICI_RE = re.compile(r"\.yeni_" + ETIKET_DESENI + r"$")
ESKI_GECICI_RE = re.compile(r"\.eski_" + ETIKET_DESENI + r"$")
# sqlite_yedekle'nin ürettiği tam ad: masa.db.v<sürüm>_<etiket>[_<sıra>].bak
OTOMATIK_YEDEK_RE = re.compile(r"^masa\.db\.v.+_" + ETIKET_DESENI + r"(?:_\d+)?\.bak$")
SUREC_ADLARI = frozenset({"masa.exe", "python.exe", "pythonw.exe"})
TERMINAL_ADLARI = frozenset({
    "conhost.exe",
    "openconsole.exe",
    "pwsh.exe",
    "powershell.exe",
    "cmd.exe",
    "claude.exe",
    "bash.exe",
    "sh.exe",
})


class GuncellemeHatasi(RuntimeError):
    """Genel güncelleme hatası."""


class YetersizAlanHatasi(GuncellemeHatasi):
    """Hedef diskte yeterli boş alan yok."""


class AcikTerminalHatasi(GuncellemeHatasi):
    """Açık terminal oturumları varken zorlama/onay olmadan güncelleme reddedildi."""


def yeni_gecici_adi(ad: str, etiket: str) -> str:
    return f"{ad}.yeni_{etiket}"


def eski_gecici_adi(ad: str, etiket: str) -> str:
    return f"{ad}.eski_{etiket}"


def bag_mi(yol: str | Path) -> bool:
    """Symlink veya junction/reparse point (os.lstat; izlemez)."""
    try:
        st = os.lstat(yol)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def benzersiz_etiket() -> str:
    """Saat geri gitse bile çakışmayan benzersiz zaman+rastgele etiketi."""
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}_{uuid.uuid4().hex[:8]}"


def _uzun_yol(yol: str) -> str:
    if os.name != "nt":
        return yol
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(yol, buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except (OSError, AttributeError):
        pass
    return yol


def yol_icinde(yol: str | Path, kok: str | Path) -> bool:
    """yol, kok'un kendisi ya da altında mı (uzun yol + casefold)."""
    y = _uzun_yol(os.path.abspath(str(yol))).replace("\\", "/").rstrip("/").casefold()
    k = _uzun_yol(os.path.abspath(str(kok))).replace("\\", "/").rstrip("/").casefold()
    return y == k or y.startswith(k + "/")


def salt_okunur_kaldir(yol: Path) -> None:
    """Salt okunur dosyada yazma izni açar (Windows PermissionError önlemi)."""
    with contextlib.suppress(OSError):
        os.chmod(yol, stat.S_IWRITE | stat.S_IREAD)


def yeniden_baslatta_sil(yol: Path) -> bool:
    """Kilitli dosyayı Windows yeniden başlatma temizliğine yazar."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.kernel32.MoveFileExW(str(yol), None, MOVEFILE_DELAY_UNTIL_REBOOT))
    except (OSError, AttributeError):
        return False


def onedrive_uyarisi(hedef: Path) -> str | None:
    """OneDrive klasörü veya bulut-istek özniteliği varsa uyarı döndürür."""
    uzun = _uzun_yol(os.path.abspath(str(hedef)))
    if "onedrive" in uzun.casefold():
        return f"kurulum yolu OneDrive altında ({hedef}); eşitleme dosya kilitlerine yol açabilir"
    if os.name == "nt":
        for aday in (hedef, hedef / "data"):
            if aday.exists():
                with contextlib.suppress(OSError):
                    st = os.lstat(aday)
                    if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS:
                        return f"bulut-istek (OneDrive) özniteliği tespit edildi: {aday}"
    return None


def bos_alan_denetle(hedef: Path, paket_boyutu: int, ek_bayt: int = VARSAYILAN_EK_BOS_ALAN) -> int:
    """Gereken boş alan: paket_boyutu * 2 + ek_bayt. Yetersizse YetersizAlanHatasi."""
    gereken = max(0, paket_boyutu) * 2 + max(0, ek_bayt)
    kok = hedef
    while not kok.exists() and kok.parent != kok:
        kok = kok.parent
    kullanim = shutil.disk_usage(kok)
    if kullanim.free < gereken:
        raise YetersizAlanHatasi(
            f"yetersiz disk alanı: gereken {gereken:,} B, mevcut {kullanim.free:,} B ({kok})"
        )
    return kullanim.free


def _benim_agacim() -> set[int]:
    if psutil is None:
        return {os.getpid()}
    me = psutil.Process()
    ids = {me.pid}
    try:
        ids.update(p.pid for p in me.parents())
        ids.update(p.pid for p in me.children(recursive=True))
    except psutil.Error:
        pass
    return ids


def _yol_gibi(arg: str) -> bool:
    return len(arg) > 2 and (":" in arg or arg.startswith(("\\\\", "/")) or os.sep in arg)


def _surec_bizim_mi(exe: str, cmd: list[str], hedef: Path) -> bool:
    if exe and yol_icinde(exe, hedef):
        return True
    if cmd and _yol_gibi(cmd[0]) and yol_icinde(cmd[0], hedef):
        return True
    betik = next((a for a in cmd[1:] if a and not a.startswith("-")), "")
    return bool(betik and _yol_gibi(betik) and yol_icinde(betik, hedef))


def surecleri_tara(hedef: Path) -> tuple[list, list]:
    """(masa_surecleri, acik_terminaller) döndürür; kendini ve atalarını hariç tutar."""
    if psutil is None:
        return [], []
    korunan = _benim_agacim()
    ana: dict[int, object] = {}
    terminaller: dict[int, object] = {}
    for p in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            if p.pid in korunan or (p.info["name"] or "").casefold() not in SUREC_ADLARI:
                continue
            exe = p.info["exe"] or ""
            cmd = p.info["cmdline"] or []
            if _surec_bizim_mi(exe, cmd, hedef):
                ana[p.pid] = p
        except (psutil.Error, OSError):
            continue
    for p in list(ana.values()):
        try:
            for c in p.children(recursive=True):
                if c.pid in korunan:
                    continue
                ad = (c.name() or "").casefold()
                if ad in TERMINAL_ADLARI:
                    terminaller[c.pid] = c
                ana.setdefault(c.pid, c)
        except psutil.Error:
            continue
    return list(ana.values()), list(terminaller.values())


def surecleri_durdur(
    hedef: Path,
    *,
    zorla: bool = False,
    onay_sor: Callable[[list[str]], bool] | None = None,
    bekleme_sn: float = 3.0,
) -> list[str]:
    """Açık terminalleri denetler, ardından Masa süreçlerini nazikçe (terminate→kill) durdurur."""
    uyarilar: list[str] = []
    surecler, terminaller = surecleri_tara(hedef)
    if terminaller and not zorla:
        adlar: list[str] = []
        for t in terminaller:
            try:
                adlar.append(f"{t.name()}({t.pid})")
            except Exception:  # noqa: BLE001
                adlar.append(f"pid:{getattr(t, 'pid', '?')}")
        onaylandi = bool(onay_sor(adlar)) if onay_sor is not None else False
        if not onaylandi:
            raise AcikTerminalHatasi(
                "açık terminal oturumları var, güncelleme durduruldu (kapatın veya --zorla kullanın): "
                + ", ".join(adlar)
            )
    if not surecler or psutil is None:
        return uyarilar
    for p in surecler:
        with contextlib.suppress(psutil.Error):
            p.terminate()
    _, canli = psutil.wait_procs(surecler, timeout=bekleme_sn)
    for p in canli:
        with contextlib.suppress(psutil.Error):
            p.kill()
    _, canli = psutil.wait_procs(canli, timeout=bekleme_sn)
    for p in canli:
        uyarilar.append(f"süreç kapanmadı: PID {p.pid}")
    return uyarilar


def sqlite_yedekle(hedef: Path, eski_surum: str, *, etiket: str | None = None) -> Path | None:
    """data/masa.db varsa PRAGMA wal_checkpoint(TRUNCATE) + sqlite3.Connection.backup ile canlı yedek alır."""
    db_yolu = hedef / "data" / "masa.db"
    if not db_yolu.is_file():
        return None
    yedek_dir = hedef / "data" / "yedek"
    yedek_dir.mkdir(parents=True, exist_ok=True)
    temiz_surum = re.sub(r"[^A-Za-z0-9._-]+", "_", eski_surum or "bilinmiyor").strip("_") or "bilinmiyor"
    tag = etiket or benzersiz_etiket()
    sira = 0
    while True:
        ek = f"_{sira}" if sira else ""
        hedef_bak = yedek_dir / f"masa.db.v{temiz_surum}_{tag}{ek}.bak"
        if not hedef_bak.exists():
            break
        sira += 1
    gecici_bak = hedef_bak.with_name(hedef_bak.name + ".tmp")
    kaynak_conn: sqlite3.Connection | None = None
    hedef_conn: sqlite3.Connection | None = None
    try:
        kaynak_conn = sqlite3.connect(str(db_yolu), timeout=30.0)
        kaynak_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        hedef_conn = sqlite3.connect(str(gecici_bak), timeout=30.0)
        kaynak_conn.backup(hedef_conn)
        hedef_conn.commit()
        kontrol = hedef_conn.execute("PRAGMA quick_check").fetchone()
        if not kontrol or kontrol[0] != "ok":
            raise GuncellemeHatasi(f"SQLite yedek bütünlük kontrolü başarısız: {kontrol}")
    except Exception:
        if hedef_conn is not None:
            with contextlib.suppress(sqlite3.Error):
                hedef_conn.close()
            hedef_conn = None
        with contextlib.suppress(OSError):
            gecici_bak.unlink()
        raise
    finally:
        if hedef_conn is not None:
            with contextlib.suppress(sqlite3.Error):
                hedef_conn.close()
        if kaynak_conn is not None:
            with contextlib.suppress(sqlite3.Error):
                kaynak_conn.close()
    os.replace(gecici_bak, hedef_bak)
    yedekleri_buda(yedek_dir, koru=hedef_bak)
    return hedef_bak


def yedekleri_buda(yedek_dir: Path, *, koru: Path, tut: int = TUTULAN_YEDEK) -> None:
    """masa.db.v*.bak yedeklerinden en yeni `tut` tanesini bırakır (yeni alınan her zaman korunur)."""
    adaylar = []
    for p in yedek_dir.glob("masa.db.v*.bak"):
        if not OTOMATIK_YEDEK_RE.match(p.name):  # elle konan yedeklere dokunma
            continue
        with contextlib.suppress(OSError):
            adaylar.append((p.stat().st_mtime, p.name, p))
    adaylar.sort(reverse=True)
    kalan = {p for _, _, p in adaylar[: max(1, tut)]} | {koru}
    for _, _, p in adaylar:
        if p not in kalan:
            with contextlib.suppress(OSError):
                p.unlink()


def kullanici_yedek_al(hedef_dosya: Path, *, etiket: str) -> Path:
    """Kullanıcının değiştirdiği uygulama dosyasını üzerine yazmadan önce .yedek dosyasına kopyalar."""
    sira = 0
    while True:
        ek = f"_{sira}" if sira else ""
        yedek = hedef_dosya.with_name(f"{hedef_dosya.name}.kullanici_{etiket}{ek}.yedek")
        if not yedek.exists():
            break
        sira += 1
    gecici = yedek.with_name(yedek.name + ".tmp")
    try:
        with open(hedef_dosya, "rb") as src, open(gecici, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1 << 20)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(gecici, yedek)
    finally:
        with contextlib.suppress(OSError):
            gecici.unlink()
    return yedek


def _dosya_yaz_gecici(kaynak: Path, gecici: Path) -> None:
    gecici.parent.mkdir(parents=True, exist_ok=True)
    with open(kaynak, "rb") as src, open(gecici, "wb") as dst:
        shutil.copyfileobj(src, dst, length=1 << 20)
        dst.flush()
        os.fsync(dst.fileno())


def _sha256(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for parca in iter(lambda: f.read(1 << 20), b""):
            h.update(parca)
    return h.hexdigest()


def _replace_dene(kaynak: Path, hedef: Path, *, deneme: int = 20, bekle_sn: float = 0.05) -> None:
    for i in range(deneme):
        try:
            os.replace(kaynak, hedef)
            return
        except PermissionError:
            if hedef.exists():
                salt_okunur_kaldir(hedef)
            if i == deneme - 1:
                raise
            time.sleep(bekle_sn)


def atomik_yerlestir(
    kaynak: Path,
    hedef_dosya: Path,
    *,
    etiket: str,
    eski_kayit: list[dict[str, str]] | None = None,
    deneme: int = 20,
    bekle_sn: float = 0.02,
    beklenen_sha256: str | None = None,
) -> Path | None:
    """Staging (.yeni_) + fsync + os.replace; Windows kilidinde hedefi .eski_ yapıp takas eder."""
    hedef_dosya.parent.mkdir(parents=True, exist_ok=True)
    gecici = hedef_dosya.with_name(yeni_gecici_adi(hedef_dosya.name, etiket))
    eski_yol: Path | None = None
    try:
        _dosya_yaz_gecici(kaynak, gecici)
        if beklenen_sha256 is not None and _sha256(gecici) != beklenen_sha256.casefold():
            raise GuncellemeHatasi(f"kopya sonrası SHA-256 uyuşmuyor, dosya yerleştirilmedi: {hedef_dosya.name}")
        if hedef_dosya.exists():
            salt_okunur_kaldir(hedef_dosya)
        try:
            _replace_dene(gecici, hedef_dosya, deneme=deneme, bekle_sn=bekle_sn)
            return None
        except PermissionError:
            if not hedef_dosya.exists():
                raise
            # Windows'ta açık exe/dll silinemez ama aynı diskte yeniden adlandırılabilir
            eski_yol = hedef_dosya.with_name(eski_gecici_adi(hedef_dosya.name, etiket))
            os.replace(hedef_dosya, eski_yol)
            kayit = {"yol": str(hedef_dosya), "eski": str(eski_yol)}
            if eski_kayit is not None:
                eski_kayit.append(kayit)  # kütüğe girer: geri koyma da düşerse --onar buradan geri getirir
            try:
                os.replace(gecici, hedef_dosya)
            except OSError:
                try:
                    os.replace(eski_yol, hedef_dosya)  # özgün dosyayı geri koy
                except OSError:
                    raise  # kayıt kütükte kalır; --onar .eski_ dosyasını özgün yerine döndürür
                if eski_kayit is not None and kayit in eski_kayit:
                    eski_kayit.remove(kayit)
                raise
            return eski_yol
    finally:
        with contextlib.suppress(OSError):
            if gecici.exists():
                salt_okunur_kaldir(gecici)
                gecici.unlink()


def dosya_sil_guvenli(yol: Path, *, etiket: str, yeniden_baslat: list[str], eski_kayit: list[dict[str, str]] | None = None) -> bool:
    """Dosyayı siler (salt-okunur iznini açar); kilitliyse .eski_ yapıp reboot silmesine yazar."""
    if not os.path.lexists(yol):
        return False
    if yol.is_symlink() or (hasattr(yol, "is_junction") and yol.is_junction()):
        with contextlib.suppress(OSError):
            yol.unlink()
            return True
    salt_okunur_kaldir(yol)
    try:
        yol.unlink()
        return True
    except FileNotFoundError:
        return False
    except PermissionError:
        eski = yol.with_name(eski_gecici_adi(yol.name, etiket))
        try:
            os.replace(yol, eski)
            if eski_kayit is not None:
                eski_kayit.append({"yol": str(yol), "eski": str(eski)})
            if yeniden_baslatta_sil(eski):
                yeniden_baslat.append(str(eski))
            return True
        except OSError:
            if yeniden_baslatta_sil(yol):
                yeniden_baslat.append(str(yol))
                return True
            raise


TUREV_UZANTILAR = frozenset({".pyc", ".pyo"})


def pyc_temizle(pycache: Path) -> int:
    """__pycache__ içindeki yalnız *.pyc/*.pyo dosyalarını siler (başka dosyaya dokunmaz); silinen sayısı."""
    n = 0
    with contextlib.suppress(OSError):
        for e in os.scandir(pycache):
            if e.is_file(follow_symlinks=False) and os.path.splitext(e.name)[1].casefold() in TUREV_UZANTILAR:
                salt_okunur_kaldir(Path(e.path))
                with contextlib.suppress(OSError):
                    os.unlink(e.path)
                    n += 1
    return n


def bos_dizinleri_temizle(hedef: Path, yonetilen: Sequence[str]) -> list[str]:
    """managed_directories altındaki yalnızca tamamen boş klasörleri alttan üste siler."""
    silinen: list[str] = []
    for ad in yonetilen:
        kok = hedef / ad
        if not kok.is_dir() or bag_mi(kok):
            continue
        dizinler: list[str] = []
        for cur, altlar, _ in os.walk(kok, followlinks=False):
            # Windows'ta os.walk junction'ı dizin sayıp izleyebilir: bağları ağaçtan çıkar
            altlar[:] = [a for a in altlar if not bag_mi(os.path.join(cur, a))]
            dizinler.append(cur)
        for cur in reversed(dizinler):  # alttan üste
            p = Path(cur)
            if p.name == "__pycache__":
                pyc_temizle(p)  # yalnız türev .pyc/.pyo kaldıysa klasör boşalır ve silinir
            try:
                os.rmdir(p)
                silinen.append(p.relative_to(hedef).as_posix())
            except OSError:
                pass
    return silinen
