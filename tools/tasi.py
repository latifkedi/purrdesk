"""Masa taşınabilir klasör (madde 18): başka bilgisayara internetsiz taşıma paketi üretir ve geri yükler.

  python tools\\tasi.py plan     --hedef E:\\ [seçim]            (kuru çalışma: boyut, yer, gizli sayısı; yazmaz)
  python tools\\tasi.py paketle  --hedef E:\\ [seçim] [--parola-ortam AD] [--parca-mb N]
  python tools\\tasi.py dogrula  <paket> [--parola-ortam AD]
  python tools\\tasi.py geri-yukle <paket> [--ev <yeni ev klasörü>] [--kuru] [--zorla] [--kur] [--masa-kurulum DIZIN]
Seçim: --kod DIZIN... --vault DIZIN --masa DIZIN --sohbet claude|codex|agy... --sohbet-yol DIZIN... --ajan-kimlik
       --ek-gizli YOL... --kurulum EXE --webview2 EXE

Paket tek klasördür: kurulum/ (Masa setup + isteğe bağlı WebView2), arac/ (bu betik), veri/acik.tar.NNN (şifresiz)
ve veri/gizli.masakrp.NNN (tek parolalı şifreli: Argon2id + AES-256-GCM). Gizli kısım: ozel/, .depolar/, .env,
anahtarlar, ajan kimlikleri, Masa kasası, içeriğinde sır bulunan dosyalar, Credential Manager ADLARI (parolalar
dışa aktarılmaz). Paketleme sonunda şifresiz kısım baştan okunup sır taranır; bulgu varsa paket silinir.
Yarım kalan paketleme `.masa-tasi-yarim-*` klasöründe kalır ve sonraki çalıştırmada temizlenir (tam paket yerine
asla geçmez). FAT32/exFAT hedefte parçalar 4 GB sınırının altında bölünür. Çıkış: 0 tamam, 1 hata, 2 kullanım.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ARAC_DIR = Path(__file__).resolve().parent
ROOT = ARAC_DIR.parent
sys.path.insert(0, str(ARAC_DIR))
sys.path.insert(0, str(ROOT / "daemon" / "src"))
import tasi_tara as tt  # noqa: E402

try:
    from masa_daemon import parola_kripto as pk  # noqa: E402
except ImportError:  # paket içindeki arac/ kopyası
    import parola_kripto as pk  # type: ignore[no-redef]  # noqa: E402

SURUM = 1
ISARET = ".masa-tasi"
YARIM_ONEK = ".masa-tasi-yarim-"
PAKET_ONEK = "Masa-Tasi-"
FAT_SINIR = 4000 * 1024 * 1024  # FAT32 tek dosya < 4 GiB; pay bırakılır
FAT_TURLERI = frozenset({"FAT", "FAT32", "EXFAT"})  # exFAT'ta sınır yok ama bazı sürücü/araçlar 4 GB'de takılıyor
PAROLA_EN_AZ = 8
MASA_HARIC = (".venv", "runtime", "data/runtime", "data/logs", "data/paket", "data/paket-target",
              "data/kurulum-kaynak", "data/kurulum-onbellek", "data/daemon.json", "daemon.json", "node_modules",
              "data/kasa/kasa.dpapi")  # DPAPI: bu makineye/kullanıcıya bağlı, başka PC'de işe yaramaz
ARAC_DOSYALARI = ("tasi.py", "tasi_tara.py")


class TasiHatasi(RuntimeError):
    pass


# ------------------------------------------------------------------ parçalı dosya
class ParcaliYazici(io.RawIOBase):
    def __init__(self, klasor: Path, ad: str, sinir: int | None) -> None:
        super().__init__()
        self.klasor, self.ad, self.sinir = klasor, ad, sinir
        self.parcalar: list[dict] = []
        self._f = None
        self._h = None
        self._n = 0

    def writable(self) -> bool:
        return True

    def _yeni(self) -> None:
        self._kapat_parca()
        ad = f"{self.ad}.{len(self.parcalar) + 1:03d}"
        self._f, self._h, self._n = open(self.klasor / ad, "xb"), hashlib.sha256(), 0
        self.parcalar.append({"ad": ad, "boyut": 0, "sha256": ""})

    def _kapat_parca(self) -> None:
        if self._f is not None:
            self._f.close()
            self.parcalar[-1].update(boyut=self._n, sha256=self._h.hexdigest())
            self._f = None

    def write(self, b) -> int:  # type: ignore[override]
        mv = memoryview(b).cast("B")
        i = 0
        while i < len(mv):
            if self._f is None or (self.sinir and self._n >= self.sinir):
                self._yeni()
            n = len(mv) - i if not self.sinir else min(len(mv) - i, self.sinir - self._n)
            self._f.write(mv[i:i + n])
            self._h.update(mv[i:i + n])
            self._n += n
            i += n
        return len(mv)

    def close(self) -> None:
        if not self.closed:
            if self._f is None and not self.parcalar:
                self._yeni()
            self._kapat_parca()
        super().close()


class ParcaliOkuyucu(io.RawIOBase):
    def __init__(self, yollar: list[Path]) -> None:
        super().__init__()
        self._yollar, self._i, self._f = list(yollar), 0, None

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:  # type: ignore[override]
        while self._i < len(self._yollar):
            if self._f is None:
                self._f = open(self._yollar[self._i], "rb")
            n = self._f.readinto(b)
            if n:
                return n
            self._f.close()
            self._f, self._i = None, self._i + 1
        return 0

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
        super().close()


# ------------------------------------------------------------------ yardımcılar
def dosya_sistemi(yol: Path) -> str:
    if sys.platform != "win32":
        return ""
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kok = ctypes.create_unicode_buffer(300)
    if not k32.GetVolumePathNameW(str(_var_olan_ata(yol)), kok, 300):
        return ""
    fs = ctypes.create_unicode_buffer(64)
    if not k32.GetVolumeInformationW(kok, None, 0, None, None, None, fs, 64):
        return ""
    return fs.value.upper()


def _var_olan_ata(yol: Path) -> Path:
    yol = Path(os.path.abspath(yol))
    while not yol.exists() and yol.parent != yol:
        yol = yol.parent
    return yol


def bos_yer(yol: Path) -> int:
    return shutil.disk_usage(_var_olan_ata(yol)).free


def _sha_dosya(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


def _tar_boyut(boyut: int) -> int:
    return 1536 + (boyut + 511) // 512 * 512  # PAX başlığı + üstbilgi + dolgu (ihtiyatlı)


def parola_al(ortam: str | None, iki_kez: bool) -> str:
    if ortam:
        p = os.environ.get(ortam, "")
        if not p:
            raise TasiHatasi(f"{ortam} ortam değişkeni boş")
        return p
    p = getpass.getpass("Gizli arşiv parolası: ")
    if iki_kez and getpass.getpass("Parola (tekrar): ") != p:
        raise TasiHatasi("parolalar eşleşmedi")
    return p


def _gerekli(secim: dict) -> list[tt.Kok]:
    ev = Path(secim.get("ev") or Path.home())
    kokler: list[tt.Kok] = []

    def ekle(tur: str, yol: Path, **kw) -> None:
        yol = Path(os.path.abspath(yol))
        rel = os.path.relpath(yol, ev).replace("\\", "/") if tt.icinde(yol, ev) else None
        kokler.append(tt.Kok(f"{tur}-{len(kokler) + 1}", tur, yol, rel, **kw))

    for d in secim.get("kod") or []:
        ekle("kod", Path(d))
    if secim.get("vault"):
        ekle("vault", Path(secim["vault"]))
    if secim.get("masa"):
        ekle("masa", Path(secim["masa"]))
    # Sohbet dökümleri ajanın okuduğu her şeyi (ozel/ dahil), yapıştırılan parolaları taşır: tamamı şifreli kısma
    for arac, d in tt.sohbet_kokleri(ev, list(secim.get("sohbet") or [])):
        ekle("sohbet", d, arac=arac, hep_gizli=True)
    for d in secim.get("sohbet_yol") or []:
        ekle("sohbet", Path(d), hep_gizli=True)
    if secim.get("ajan_kimlik"):
        for f in tt.kimlik_dosyalari(ev):
            ekle("gizli", f, hep_gizli=True)
    for d in secim.get("ek_gizli") or []:
        ekle("gizli", Path(d), hep_gizli=True)
    for i, a in enumerate(kokler):  # iç içe kök: aynı dosya iki kez girmesin
        for b in kokler[i + 1:]:
            if tt.icinde(a.yol, b.yol) or tt.icinde(b.yol, a.yol):
                raise TasiHatasi(f"iç içe seçim: {a.id} ve {b.id} (birini çıkarın)")
    return kokler


def _haric(hedef: Path, kokler: list[tt.Kok]) -> list[Path]:
    haric = [hedef / ISARET]
    if hedef.is_dir():
        haric += [p for p in hedef.iterdir() if p.name.startswith((YARIM_ONEK, PAKET_ONEK))]
    for k in kokler:
        if k.tur == "masa":
            haric += [k.yol / Path(h) for h in MASA_HARIC]
    return haric


def _yarimlari_temizle(hedef: Path) -> list[str]:
    silinen = []
    if hedef.is_dir():
        for p in hedef.iterdir():
            if p.name.startswith(YARIM_ONEK) and (p / ISARET).is_file():
                shutil.rmtree(tt.uzun(p), ignore_errors=True)
                silinen.append(p.name)
    return silinen


# ------------------------------------------------------------------ plan + paketleme
def plan(secim: dict, hedef: Path, *, parca_mb: int | None = None, icerik_tara: bool = True) -> dict:
    hedef = Path(os.path.abspath(hedef))
    if tt.icinde(hedef, ROOT):
        raise TasiHatasi("hedef Purrdesk deposunun/kurulumunun içinde olamaz (kişisel veri setup paketine sızmasın)")
    kokler = _gerekli(secim)
    if not kokler:
        raise TasiHatasi("hiçbir şey seçilmedi")
    tar = tt.Tarayici(_haric(hedef, kokler), icerik_tara=icerik_tara)
    for k in kokler:
        tar.kok_tara(k)
    t = tar.t
    acik = sum(_tar_boyut(k.boyut) for k in t.kayitlar if not k.gizli) + 10240
    gizli_n = sum(1 for k in t.kayitlar if k.gizli)
    gizli = sum(_tar_boyut(k.boyut) for k in t.kayitlar if k.gizli) + (1 << 16)
    gizli += gizli // (1 << 20) * 16
    ek = [Path(p) for p in (secim.get("kurulum"), secim.get("webview2")) if p]
    for p in ek:
        if not p.is_file():
            raise TasiHatasi(f"dosya yok: {p.name}")
    ek_boyut = sum(p.stat().st_size for p in ek) + sum((ARAC_DIR / a).stat().st_size for a in ARAC_DOSYALARI) + (1 << 20)
    gerek = int((acik + gizli + ek_boyut) * 1.02) + (32 << 20)
    fs = dosya_sistemi(hedef)
    sinir = parca_mb * 1024 * 1024 if parca_mb else (FAT_SINIR if fs in FAT_TURLERI else None)
    if sinir is None and ek and fs in FAT_TURLERI:
        sinir = FAT_SINIR
    for p in ek:
        if fs in FAT_TURLERI and p.stat().st_size >= 4 << 30:
            raise TasiHatasi(f"{p.name} 4 GB'tan büyük, {fs} hedefe sığmaz")
    return {"hedef": str(hedef), "kokler": kokler, "tarama": t, "acik_tahmin": acik, "gizli_tahmin": gizli,
            "gizli_sayisi": gizli_n, "gerekli": gerek, "bos": bos_yer(hedef), "dosya_sistemi": fs, "parca": sinir,
            "ek": ek}


def plan_ozeti(p: dict) -> dict:
    t: tt.Tarama = p["tarama"]
    nedenler: dict[str, int] = {}
    for k in t.kayitlar:
        if k.gizli:
            ana = k.neden.split(":")[0]
            nedenler[ana] = nedenler.get(ana, 0) + 1
    return {"hedef": p["hedef"], "kokler": [{"id": k.id, "tur": k.tur, "arac": k.arac} for k in p["kokler"]],
            "dosya": len(t.kayitlar), "gizli_dosya": p["gizli_sayisi"], "gizli_nedenleri": nedenler,
            "bag": len(t.baglar), "acik_tahmin_mb": p["acik_tahmin"] >> 20, "gizli_tahmin_mb": p["gizli_tahmin"] >> 20,
            "gerekli_mb": p["gerekli"] >> 20, "bos_mb": p["bos"] >> 20, "yer_yeter": p["bos"] >= p["gerekli"],
            "dosya_sistemi": p["dosya_sistemi"], "parca_mb": (p["parca"] or 0) >> 20, "uyarilar": t.uyarilar}


def _ekle_tar(tf: tarfile.TarFile, ad: str, k: tt.Kayit) -> None:
    if k.sqlite:
        veri = tt.sqlite_kopya(k.yol)
        ti = tarfile.TarInfo(ad)
        ti.size, ti.mtime = len(veri), int(time.time())
        tf.addfile(ti, io.BytesIO(veri))
        return
    with open(k.yol, "rb") as f:
        st = os.fstat(f.fileno())
        ti = tarfile.TarInfo(ad)
        ti.size, ti.mtime, ti.mode = st.st_size, int(st.st_mtime), 0o644
        tf.addfile(ti, f)


def _ekle_bos_dizinler(tf: tarfile.TarFile, t: tt.Tarama, *, gizli: bool) -> None:
    for kok, rel, g in t.bos_dizinler:
        if g == gizli:
            ti = tarfile.TarInfo(f"{kok}/{rel}")
            ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
            tf.addfile(ti)


def _uye_adi(k: tt.Kayit) -> str:
    return f"{k.kok}/{k.rel}" if k.rel else k.kok


def _acik_dogrula(klasor: Path, parcalar: list[dict]) -> list[str]:
    """Şifresiz kısmı baştan okur; sır deseni taşıyan üye adları (değer değil)."""
    bulgu: list[str] = []
    with ParcaliOkuyucu([klasor / p["ad"] for p in parcalar]) as r, tarfile.open(fileobj=r, mode="r|") as tf:
        for u in tf:
            if u.isfile() and "/.git/objects/" not in f"/{u.name}":
                f = tf.extractfile(u)
                if f is not None and tt.sir_tara_akis(f):
                    bulgu.append(u.name)
    return bulgu


def paketle(secim: dict, hedef: Path, parola: str | None, *, parca_mb: int | None = None,
            credential: list[str] | None = None) -> dict:
    hedef = Path(os.path.abspath(hedef))
    silinen = _yarimlari_temizle(hedef)
    p = plan(secim, hedef, parca_mb=parca_mb)
    if p["bos"] < p["gerekli"]:
        raise TasiHatasi(f"hedefte yer yetmiyor: gerekli {p['gerekli'] >> 20} MB, boş {p['bos'] >> 20} MB")
    t: tt.Tarama = p["tarama"]
    cred = credential if credential is not None else tt.credential_listesi()
    gizli_var = any(k.gizli for k in t.kayitlar) or bool(cred)
    if gizli_var and (not parola or len(parola) < PAROLA_EN_AZ):
        raise TasiHatasi(f"gizli kısım var: en az {PAROLA_EN_AZ} karakterlik parola gerekli")
    hedef.mkdir(parents=True, exist_ok=True)
    damga = time.strftime("%Y%m%d-%H%M%S")
    calisma = hedef / f"{YARIM_ONEK}{damga}-{os.getpid()}"
    calisma.mkdir()
    try:
        (calisma / ISARET).write_text(json.dumps({"durum": "yarim"}), encoding="utf-8")
        veri, kurulum, arac = calisma / "veri", calisma / "kurulum", calisma / "arac"
        for d in (veri, kurulum, arac):
            d.mkdir()
        kurulum_sha: dict[str, str] = {}
        for e in p["ek"]:
            shutil.copy2(e, kurulum / e.name)
            kurulum_sha[e.name] = _sha_dosya(kurulum / e.name)
        for a in ARAC_DOSYALARI:
            shutil.copy2(ARAC_DIR / a, arac / a)
        shutil.copy2(pk.__file__, arac / "parola_kripto.py")
        acik_w = ParcaliYazici(veri, "acik.tar", p["parca"])
        with acik_w, tarfile.open(fileobj=acik_w, mode="w|", format=tarfile.PAX_FORMAT) as tf:
            for k in t.kayitlar:
                if not k.gizli:
                    _ekle_tar(tf, _uye_adi(k), k)
            _ekle_bos_dizinler(tf, t, gizli=False)
        ev = Path(secim.get("ev") or Path.home())
        cekirdek = {
            "kaynak_ev": str(ev),
            "kokler": [{"id": k.id, "tur": k.tur, "yol": str(k.yol), "ev_goreli": k.ev_goreli, "arac": k.arac,
                        "dosya": k.yol.is_file()} for k in p["kokler"]],
            "baglar": [{"kok": b.kok, "rel": b.rel, "hedef": b.hedef, "dizin": b.dizin} for b in t.baglar],
            "yol_yaz": [list(x) for x in t.yol_yaz],
            "kurulum": [e.name for e in p["ek"]],
            "kurulum_sha": kurulum_sha,
        }
        gizli_parcalar: list[dict] = []
        if gizli_var:
            gw = ParcaliYazici(veri, "gizli.masakrp", p["parca"])
            with gw:
                sw = pk.SifreliYazici(gw, parola, meta={"tur": "masa-tasi", "surum": SURUM})
                with sw, tarfile.open(fileobj=sw, mode="w|", format=tarfile.PAX_FORMAT) as tf:
                    liste = [{"uye": _uye_adi(k), "neden": k.neden} for k in t.kayitlar if k.gizli]
                    # Bütünlük çapası: manifest şifresizdir ve imzasızdır; açık kısmın parça özetleri, bağlar, yol
                    # yazımları ve kurulum exe özetleri parolayla doğrulanan akışa da yazılır (geri yüklemede karşılaştırılır)
                    butunluk = {**cekirdek, "acik": acik_w.parcalar}
                    for ad, icerik in (("__masa__/butunluk.json", json.dumps(butunluk, ensure_ascii=False)),
                                       ("__masa__/gizli-liste.json", json.dumps(liste, ensure_ascii=False, indent=1)),
                                       ("__masa__/credential-manager.txt", "\n".join(cred))):
                        b = icerik.encode("utf-8")
                        ti = tarfile.TarInfo(ad)
                        ti.size, ti.mtime = len(b), int(time.time())
                        tf.addfile(ti, io.BytesIO(b))
                    for k in t.kayitlar:
                        if k.gizli:
                            _ekle_tar(tf, _uye_adi(k), k)
                    _ekle_bos_dizinler(tf, t, gizli=True)
            gizli_parcalar = gw.parcalar
        bulgu = _acik_dogrula(veri, acik_w.parcalar)
        if bulgu:
            raise TasiHatasi(f"şifresiz kısımda sır izi: {len(bulgu)} dosya (ilk: {bulgu[0]}); paket silindi")
        manifest = {
            "surum": SURUM, "olusturma": time.strftime("%Y-%m-%dT%H:%M:%S"), **cekirdek,
            "acik": {"parcalar": acik_w.parcalar, "dosya": sum(not k.gizli for k in t.kayitlar),
                     "boyut": sum(k.boyut for k in t.kayitlar if not k.gizli)},
            "gizli": {"parcalar": gizli_parcalar, "dosya": sum(k.gizli for k in t.kayitlar),
                      "boyut": sum(k.boyut for k in t.kayitlar if k.gizli), "credential_sayisi": len(cred)},
            "uyarilar": t.uyarilar,
        }
        (calisma / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        (calisma / "BENIOKU.txt").write_text(_benioku(manifest), encoding="utf-8")
        son = hedef / f"{PAKET_ONEK}{damga}"
        n = 2
        while son.exists():
            son, n = hedef / f"{PAKET_ONEK}{damga}-{n}", n + 1
        (calisma / ISARET).write_text(json.dumps({"durum": "tamam"}), encoding="utf-8")
        os.replace(calisma, son)
    except BaseException:
        shutil.rmtree(tt.uzun(calisma), ignore_errors=True)
        raise
    return {"paket": str(son), "temizlenen_yarim": silinen, **plan_ozeti(p)}


def _benioku(m: dict) -> str:
    return (
        "Purrdesk taşınabilir paketi\n\n"
        "1) kurulum\\ içindeki Purrdesk-Setup exe'sini çalıştırın (internet gerekmez; Python ve paketler gömülü).\n"
        "   WebView2: Windows 11'de yüklüdür. Windows 10'da yoksa kurulum\\ içine çevrimdışı WebView2 kurucusu\n"
        "   (MicrosoftEdgeWebView2RuntimeInstallerX64.exe) koyun; geri yükleme --kur ile onu da çalıştırır.\n"
        "2) Geri yükleme (önce --kuru ile deneyin; <Purrdesk> kurulum klasörü, <paket> bu klasör):\n"
        "   <Purrdesk>\\.venv\\Scripts\\python.exe <Purrdesk>\\tools\\tasi.py geri-yukle <paket> --kuru\n"
        "   <Purrdesk>\\.venv\\Scripts\\python.exe <Purrdesk>\\tools\\tasi.py geri-yukle <paket>\n"
        "   (arac\\tasi.py de aynı komutla çalışır; talimat/skill yolları kurulu Purrdesk'ten güncellenir.)\n"
        "   Yollar yeni kullanıcı klasörüne göre güncellenir, junction'lar yeniden kurulur.\n"
        f"Şifresiz dosya: {m['acik']['dosya']} · şifreli dosya: {m['gizli']['dosya']} · "
        f"Credential Manager kaydı (yalnız ad, şifreli kısımda): {m['gizli']['credential_sayisi']}\n"
        "Credential Manager parolaları taşınmaz: yeni bilgisayarda yeniden girilir.\n"
    )


# ------------------------------------------------------------------ doğrulama + geri yükleme
def _manifest(paket: Path) -> dict:
    try:
        m = json.loads((paket / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise TasiHatasi("manifest.json okunamadı (paket klasörü mü?)") from None
    if m.get("surum") != SURUM:
        raise TasiHatasi("bilinmeyen paket sürümü")
    if not (paket / ISARET).is_file() or json.loads((paket / ISARET).read_text(encoding="utf-8")).get("durum") != "tamam":
        raise TasiHatasi("paket yarım (tamamlanmamış paketleme)")
    _manifest_denetle(m)
    return m


_GUVENSIZ = re.compile(r'[:\\<>"|?*\x00-\x1f]')
_AYGIT = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))})
_KOK_ID = re.compile(r"^[a-z]+-[0-9]{1,6}$")
_PARCA_AD = re.compile(r"^(?:acik\.tar|gizli\.masakrp)\.[0-9]{3,6}$")


def _ad_gecerli(x: str) -> bool:
    """Tek yol parçası: boş/./.. değil, Windows'ta yasak karakter, sonda nokta/boşluk ya da aygıt adı (CON, NUL...) yok."""
    return bool(x) and x not in (".", "..") and not _GUVENSIZ.search(x) and x.rstrip(" .") == x \
        and x.split(".")[0].upper() not in _AYGIT


def _rel_gecerli(rel) -> bool:
    return isinstance(rel, str) and all(_ad_gecerli(x) for x in rel.split("/"))


def _manifest_denetle(m: dict) -> None:
    """Manifest imzasızdır: bağ/yol-yazım/kök alanları kök klasörlerin DIŞINA işaret edemesin, eksik alan çökertmesin."""
    try:
        ids = set()
        for k in m["kokler"]:
            if not (isinstance(k["id"], str) and _KOK_ID.match(k["id"]) and isinstance(k["yol"], str) and k["yol"]):
                raise ValueError("kök")
            if k["ev_goreli"] is not None and not _rel_gecerli(k["ev_goreli"]):
                raise ValueError(f"kök ev yolu: {k['id']}")
            ids.add(k["id"])
        for b in m["baglar"]:
            if b["kok"] not in ids or not _rel_gecerli(b["rel"]) or not isinstance(b["hedef"], str):
                raise ValueError("bağ")
        for kok, rel in m["yol_yaz"]:
            if kok not in ids or not (rel == "" or _rel_gecerli(rel)):
                raise ValueError("yol yazımı")
        for kisim in ("acik", "gizli"):
            for prc in m[kisim]["parcalar"]:
                if not (isinstance(prc["ad"], str) and _PARCA_AD.match(prc["ad"]) and isinstance(prc["sha256"], str)):
                    raise ValueError("parça adı")
        for ad in m.get("kurulum") or []:
            if not _ad_gecerli(ad) or "/" in ad:
                raise ValueError("kurulum adı")
        if not isinstance(m["kaynak_ev"], str):
            raise ValueError("kaynak ev")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise TasiHatasi(f"manifest geçersiz ya da değiştirilmiş ({exc.__class__.__name__}: {str(exc)[:60]})") from None


def dogrula(paket: Path, parola: str | None = None) -> dict:
    m = _manifest(paket)
    hatalar = []
    for kisim in ("acik", "gizli"):
        for prc in m[kisim]["parcalar"]:
            yol = paket / "veri" / prc["ad"]
            if not yol.is_file():
                hatalar.append(f"eksik parça: {prc['ad']}")
                continue
            h = hashlib.sha256()
            with open(yol, "rb") as f:
                for blok in iter(lambda: f.read(1 << 20), b""):
                    h.update(blok)
            if h.hexdigest() != prc["sha256"]:
                hatalar.append(f"bozuk parça: {prc['ad']}")
    if hatalar:
        raise TasiHatasi("; ".join(hatalar))
    if parola is not None and m["gizli"]["parcalar"]:
        _butunluk_denetle(paket, m, _gizli_denetle(paket, m, parola))
    return m


def _bosalt(akis) -> None:
    """Akışı sonuna kadar okur: şifreli akışta SON parçanın etiketi de doğrulanır (kesik arşiv sessiz geçmesin)."""
    while akis.read(1 << 20):
        pass


def _gizli_denetle(paket: Path, m: dict, parola: str) -> dict:
    """Şifreli kısmın TAMAMI çözülüp doğrulanır (diske yazmadan); bütünlük çapası döner.
    Yanlış parola ilk parçada, bozuk/kesik/kurcalanmış parça burada yakalanır: hiçbir dosya yazılmadan önce."""
    butunluk = None
    with ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["gizli"]["parcalar"]]) as r:
        okuyucu = pk.SifreliOkuyucu(r, parola)
        with tarfile.open(fileobj=okuyucu, mode="r|") as tf:
            for u in tf:
                if u.name == "__masa__/butunluk.json" and u.isfile():
                    f = tf.extractfile(u)
                    butunluk = json.loads(f.read().decode("utf-8")) if f else None
        _bosalt(okuyucu)
    if not isinstance(butunluk, dict):
        raise TasiHatasi("şifreli kısımda bütünlük kaydı yok (eski ya da değiştirilmiş paket)")
    return butunluk


_BUTUNLUK_ALANLARI = ("kaynak_ev", "kokler", "baglar", "yol_yaz", "kurulum", "kurulum_sha")


def _butunluk_denetle(paket: Path, m: dict, b: dict) -> None:
    farkli = [a for a in _BUTUNLUK_ALANLARI
              if json.dumps(m.get(a), sort_keys=True) != json.dumps(b.get(a), sort_keys=True)]
    acik_m = [(p["ad"], p["sha256"]) for p in m["acik"]["parcalar"]]
    acik_b = [(p.get("ad"), p.get("sha256")) for p in b.get("acik") or []]
    if acik_m != acik_b:
        farkli.append("acik")
    for ad, sha in (b.get("kurulum_sha") or {}).items():
        yol = paket / "kurulum" / ad
        if not yol.is_file() or _sha_dosya(yol) != sha:
            farkli.append(f"kurulum/{ad}")
    if farkli:
        raise TasiHatasi(f"paket değiştirilmiş: manifest/dosyalar parolalı kayıtla uyuşmuyor ({', '.join(farkli)})")


def _esleyici(m: dict, ev_yeni: Path, kok_esle: dict[str, str]):
    ev_eski = m["kaynak_ev"]
    yeni: dict[str, Path] = {}
    for k in m["kokler"]:
        if k["id"] in kok_esle:
            yeni[k["id"]] = Path(kok_esle[k["id"]])
        elif k["ev_goreli"] is not None:
            yeni[k["id"]] = ev_yeni / Path(k["ev_goreli"])
        else:
            yeni[k["id"]] = Path(k["yol"])

    def yol_esle(eski: str) -> str:
        for k in m["kokler"]:
            if tt.icinde(eski, k["yol"]):
                rel = os.path.relpath(tt.kisa(eski), k["yol"])
                return str(yeni[k["id"]] / rel) if rel != "." else str(yeni[k["id"]])
        if tt.icinde(eski, ev_eski):
            return str(ev_yeni / os.path.relpath(tt.kisa(eski), ev_eski))
        return eski

    return yeni, yol_esle


def _dizin_guvenli(dizin: Path, kok: Path, onbellek: set[str]) -> bool:
    """`dizin`e yazmak kökün DIŞINA çıkarmıyor mu? Hedefte önceden duran junction/symlink (ör. --zorla ile dolu
    klasör) izlenip başka yere yazılmasın. Var olan en derin ata gerçek yoluyla kökün gerçek yolu içinde olmalı."""
    anahtar = os.path.normcase(str(dizin))
    if anahtar in onbellek:
        return True
    ata = Path(dizin)
    while not os.path.lexists(tt.uzun(ata)) and ata != kok and ata.parent != ata and tt.icinde(ata, kok):
        ata = ata.parent
    if os.path.lexists(tt.uzun(ata)) and tt.icinde(ata, kok):
        kok_gercek = os.path.realpath(tt.uzun(kok))
        tamam = tt.icinde(os.path.realpath(tt.uzun(ata)), kok_gercek)
    else:
        tamam = True  # kök henüz yok: yeni gerçek klasörler oluşturulacak
    if tamam:
        onbellek.add(anahtar)
    return tamam


def _bag_mi(yol: str) -> bool:
    return os.path.islink(yol) or getattr(os.path, "isjunction", lambda _p: False)(yol)


def _bayat_yan_dosyalari_sil(gecici: str, uz: str, hedef: str, yazilan: list[str]) -> None:
    """--zorla: ezilen SQLite dosyasının hedefte kalan `-wal`/`-journal`'ı yeni veritabanına uygulanmasın.

    Bu geri yüklemenin yazdığı yan dosya (ham kopyalanan, uzantısı farklı veritabanı) kalır."""
    with open(gecici, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            return
    for ek in ("-wal", "-shm", "-journal"):
        if os.path.lexists(uz + ek) and hedef + ek not in yazilan:
            os.remove(uz + ek)


def _cikar(akis, yeni: dict[str, Path], dosya_kok: set[str], yazilan: list[str],
           uyarilar: list[str] | None = None) -> None:
    uyarilar = uyarilar if uyarilar is not None else []
    guvenli: set[str] = set()
    with tarfile.open(fileobj=akis, mode="r|") as tf:
        for u in tf:
            parca = u.name.split("/")
            if parca[0] == "__masa__":
                continue
            if parca[0] not in yeni or not all(_ad_gecerli(x) for x in parca[1:]):
                raise TasiHatasi(f"geçersiz arşiv üyesi: {u.name[:80]}")
            if not (u.isfile() or u.isdir()):
                raise TasiHatasi(f"izin verilmeyen üye türü: {u.name[:80]}")
            kok = yeni[parca[0]]
            hedef = kok if parca[0] in dosya_kok else kok.joinpath(*parca[1:])
            dizin = hedef if u.isdir() else hedef.parent
            if parca[0] not in dosya_kok and not _dizin_guvenli(dizin, kok, guvenli):
                uyarilar.append(f"bağ üzerinden kök dışına yazma atlandı: {u.name[:80]}")
                continue
            uz = tt.uzun(hedef)
            if u.isdir():
                os.makedirs(uz, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(uz), exist_ok=True)
            if _bag_mi(uz):
                uyarilar.append(f"hedefteki bağın üzerine yazılmadı: {u.name[:80]}")
                continue
            kaynak = tf.extractfile(u)
            gecici = uz + ".masa-tasi-gecici"
            try:
                with open(gecici, "wb") as f:
                    shutil.copyfileobj(kaynak, f, 1 << 20)
                _bayat_yan_dosyalari_sil(gecici, uz, str(hedef), yazilan)
                if os.path.exists(uz):  # --zorla: salt okunur (git nesneleri) dosyanın üstüne yazılabilsin
                    os.chmod(uz, 0o666)
                os.replace(gecici, uz)
            except BaseException:
                if os.path.lexists(gecici):
                    os.remove(gecici)
                raise
            os.utime(uz, (u.mtime, u.mtime))
            yazilan.append(str(hedef))
    _bosalt(akis)


def _eski_ev_deseni(ev_eski: str) -> re.Pattern[str]:
    ters = ev_eski.replace("/", "\\")
    secenekler = {re.escape(ters), re.escape(ters.replace("\\", "/")), re.escape(ters.replace("\\", "\\\\"))}
    return re.compile("(?:" + "|".join(sorted(secenekler, key=len, reverse=True)) + r")(?![^\\/\"'\s,;\]\)}])",
                      re.IGNORECASE)


def _yol_yaz(dosya: Path, ev_eski: str, ev_yeni: Path) -> bool:
    return _yol_yaz_esle(dosya, [(ev_eski, ev_yeni)])


def _yol_ciftleri(m: dict, yeni: dict[str, Path], ev_eski: str, ev_yeni: Path) -> list[tuple[str, Path]]:
    """Değişen her kökün (eski mutlak yol -> yeni yol) çifti ve ev klasörü; en uzun eski yol önce.

    Önce yalnız ev klasörü değişince ve yalnız ev için yazılıyordu: `--kok-esle` ya da ev dışındaki kök
    (ör. D:\\notlar-vault -> E:\\notlar-vault) masa.local.toml ve .git/gitdir içinde eski yolda kalıyordu."""
    ciftler: dict[str, tuple[str, Path]] = {}
    for k in m["kokler"]:
        eski = k.get("yol")
        if not isinstance(eski, str) or not eski or k["id"] not in yeni:
            continue
        if os.path.normcase(os.path.normpath(eski)) != os.path.normcase(os.path.normpath(str(yeni[k["id"]]))):
            ciftler[os.path.normcase(eski)] = (eski, yeni[k["id"]])
    if os.path.normcase(ev_eski) != os.path.normcase(str(ev_yeni)):
        ciftler.setdefault(os.path.normcase(ev_eski), (ev_eski, ev_yeni))
    return sorted(ciftler.values(), key=lambda c: len(c[0]), reverse=True)


def _yol_yaz_esle(dosya: Path, ciftler: list[tuple[str, Path]]) -> bool:
    """Tek geçişte her eski yolu kendi yeni yoluna çevirir (yeni yol başka bir eski yolu içerse de iki kez
    değiştirilmez). Ayırıcı biçimi (\\, \\\\, /) eşleşmeden korunur."""
    if not ciftler:
        return False
    try:
        ham = dosya.read_bytes()
        metin = ham.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    parcalar = []
    for i, (eski, _yeni) in enumerate(ciftler):
        ters = eski.replace("/", "\\")
        secenekler = {re.escape(ters), re.escape(ters.replace("\\", "/")), re.escape(ters.replace("\\", "\\\\"))}
        parcalar.append(f"(?P<g{i}>" + "|".join(sorted(secenekler, key=len, reverse=True)) + ")")
    desen = re.compile("(?:" + "|".join(parcalar) + r")(?![^\\/\"'\s,;\]\)}])", re.IGNORECASE)

    def degis(e: re.Match) -> str:
        i = next(int(ad[1:]) for ad, deger in e.groupdict().items() if deger is not None)
        hedef = str(ciftler[i][1])
        s = e.group(0)
        if "\\\\" in s:
            return hedef.replace("\\", "\\\\")
        return hedef.replace("\\", "/") if "/" in s else hedef

    yeni_metin = desen.sub(degis, metin)
    if yeni_metin == metin:
        return False
    dosya.write_bytes(yeni_metin.encode("utf-8"))
    return True


def _claude_kod(yol: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", yol)


def _claude_projeleri(klasor: Path, ev_eski: str, ev_yeni: Path) -> tuple[int, list[str]]:
    """Claude projects/ altındaki klasör adları cwd yolunu kodlar: yeni kullanıcı yoluna çevrilir."""
    eski, yeni = _claude_kod(ev_eski), _claude_kod(str(ev_yeni))
    n, uyari = 0, []
    if eski == yeni or not klasor.is_dir():
        return 0, []
    for d in klasor.iterdir():
        if d.is_dir() and (d.name == eski or d.name.startswith(eski + "-")):
            hedef = klasor / (yeni + d.name[len(eski):])
            if hedef.exists():
                uyari.append(f"claude projesi zaten var, birleştirilmedi: {hedef.name}")
                continue
            d.rename(hedef)
            n += 1
    return n, uyari


def webview2_durumu() -> str:
    if sys.platform != "win32":
        return "bilinmiyor"
    import winreg

    anahtar = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for kok, a in ((winreg.HKEY_LOCAL_MACHINE, anahtar), (winreg.HKEY_CURRENT_USER, anahtar.replace("WOW6432Node\\", ""))):
        try:
            with winreg.OpenKey(kok, a) as k:
                surum = winreg.QueryValueEx(k, "pv")[0]
                if surum and surum != "0.0.0.0":
                    return f"var ({surum})"
        except OSError:
            continue
    return "yok"


def _bag_kur(yol: Path, hedef: Path, dizin: bool) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    if dizin and sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(hedef), str(yol))
    else:
        os.symlink(hedef, yol, target_is_directory=dizin)


def geri_yukle(paket: Path, *, ev: Path | None = None, parola: str | None = None, kuru: bool = False,
               zorla: bool = False, kur: bool = False, masa_kurulum: Path | None = None,
               kok_esle: dict[str, str] | None = None) -> dict:
    paket = Path(os.path.abspath(paket))
    m = dogrula(paket)
    if masa_kurulum is None and (ROOT / ".masa-kurulum").is_file():
        masa_kurulum = ROOT  # kurulu Masa'nın tools/tasi.py'si: skill junction'ları da yeniden kurulsun
    ev_yeni = Path(os.path.abspath(ev or Path.home()))
    yeni, yol_esle = _esleyici(m, ev_yeni, kok_esle or {})
    gizli_var = bool(m["gizli"]["parcalar"])
    uyarilar: list[str] = []
    if gizli_var:
        if not parola:
            raise TasiHatasi("şifreli kısım var: parola gerekli")
        # yanlış parola, kurcalanmış manifest/açık parça/kurulum exe'si: hiçbir şey yazılmadan (ve kurulmadan) durur
        _butunluk_denetle(paket, m, _gizli_denetle(paket, m, parola))
    else:
        uyarilar.append("parolasız paket: açık kısmın bütünlüğü yalnız manifest özetleriyle denetlendi (imzasız)")
    dolu = [i for i, y in yeni.items() if y.exists() and (y.is_file() or any(y.iterdir()))]
    if dolu and not zorla:
        raise TasiHatasi(f"hedefte dolu klasör/dosya var: {', '.join(dolu)} (üzerine yazmak için --zorla)")
    gerek = int((m["acik"]["boyut"] + m["gizli"]["boyut"]) * 1.05) + (16 << 20)
    for anc in sorted({Path(y).anchor or "/" for y in yeni.values()}):  # sürücü başına ihtiyatlı: toplamın tamamı
        if bos_yer(Path(anc)) < gerek:
            raise TasiHatasi(f"{anc} sürücüsünde yer yetmiyor: gerekli {gerek >> 20} MB")
    ozet = {"ev": str(ev_yeni), "kokler": {i: str(y) for i, y in yeni.items()}, "dolu": dolu,
            "webview2": webview2_durumu(), "acik_dosya": m["acik"]["dosya"], "gizli_dosya": m["gizli"]["dosya"],
            "bag": len(m["baglar"])}
    if kuru:
        return {"kuru": True, **ozet, "uyarilar": uyarilar}
    if kur:
        ozet["kurulum"] = _kur(paket, m, ozet["webview2"])
    dosya_kok = {k["id"] for k in m["kokler"] if k.get("dosya")}
    yazilan: list[str] = []
    with ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["acik"]["parcalar"]]) as r:
        _cikar(r, yeni, dosya_kok, yazilan, uyarilar)
    if gizli_var:
        with ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["gizli"]["parcalar"]]) as r:
            _cikar(pk.SifreliOkuyucu(r, parola), yeni, dosya_kok, yazilan, uyarilar)
    bag_n = 0
    for b in m["baglar"]:
        yol = yeni[b["kok"]].joinpath(*b["rel"].split("/"))
        hedef = Path(yol_esle(b["hedef"])) if b["hedef"] else None
        if hedef is None or os.path.lexists(yol):
            uyarilar.append(f"bağ atlandı: {b['kok']}/{b['rel']}")
            continue
        if not _dizin_guvenli(yol.parent, yeni[b["kok"]], set()):
            uyarilar.append(f"bağ atlandı (hedefteki bağ üzerinden kök dışı): {b['kok']}/{b['rel']}")
            continue
        try:
            _bag_kur(yol, hedef, b["dizin"])
            bag_n += 1
        except OSError as exc:
            uyarilar.append(f"bağ kurulamadı: {b['kok']}/{b['rel']} ({exc.__class__.__name__})")
    ev_eski = m["kaynak_ev"]
    yaz_n = 0
    ciftler = _yol_ciftleri(m, yeni, ev_eski, ev_yeni)
    if ciftler:
        for kok, rel in m["yol_yaz"]:
            f = yeni[kok] if kok in dosya_kok else yeni[kok].joinpath(*rel.split("/"))
            if kok not in dosya_kok and f.is_file() and not tt.icinde(os.path.realpath(f), os.path.realpath(yeni[kok])):
                uyarilar.append(f"yol yazımı atlandı (bağ üzerinden kök dışı): {kok}/{rel}")
                continue
            yaz_n += _yol_yaz_esle(f, ciftler) if f.is_file() else 0
    if os.path.normcase(ev_eski) != os.path.normcase(str(ev_yeni)):
        for k in m["kokler"]:
            if k["tur"] == "sohbet" and k["arac"] == "claude":
                n, u = _claude_projeleri(yeni[k["id"]], ev_eski, ev_yeni)
                yaz_n += n
                uyarilar += u
    ozet.update(yazilan=len(yazilan), bag_kuruldu=bag_n, yol_guncellendi=yaz_n, uyarilar=uyarilar,
                ajan=_ajan_yollari(m, yeni, ev_yeni, masa_kurulum))
    return ozet


def _ajan_yollari(m: dict, yeni: dict[str, Path], ev: Path, masa_kurulum: Path | None) -> list[str]:
    """Var olan yol güncelleme mekanizmaları: talimat blokları (vault yolu) ve skill junction'ları."""
    out: list[str] = []
    vault = next((yeni[k["id"]] for k in m["kokler"] if k["tur"] == "vault"), None)
    try:
        import talimat

        if vault is not None:
            for h in talimat.kesfet(ev):
                s = talimat.yol_guncelle(h, vault)
                out.append(f"talimat {h.arac}: {s.durum}")
    except Exception as exc:  # noqa: BLE001 - geri yükleme sürmeli; rapora yazılır
        out.append(f"talimat atlandı ({exc.__class__.__name__})")
    if masa_kurulum is not None:
        try:
            import skill_bagla

            sonuc = skill_bagla.bagla_tum(Path(masa_kurulum), ev)
            out.append(f"skill_bagla: {len(sonuc) if hasattr(sonuc, '__len__') else 'tamam'}")
        except Exception as exc:  # noqa: BLE001
            out.append(f"skill_bagla atlandı ({exc.__class__.__name__})")
    return out


def _kur(paket: Path, m: dict, webview2: str) -> list[str]:
    out = []
    for ad in m.get("kurulum") or []:
        exe = paket / "kurulum" / ad
        webv = "webview2" in ad.lower()
        if webv and webview2.startswith("var"):
            out.append(f"{ad}: atlandı (WebView2 yüklü)")
            continue
        args = [str(exe), "/silent", "/install"] if webv else [str(exe), "/S"]
        r = subprocess.run(args, timeout=1800, creationflags=tt._NOWIN)  # kurulumlar sessiz: konsol penceresi açılmaz
        out.append(f"{ad}: çıkış {r.returncode}")
        if r.returncode:
            raise TasiHatasi(f"kurulum başarısız: {ad}")
    return out


# ------------------------------------------------------------------ CLI
def _secim_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--hedef", required=True, type=Path)
    ap.add_argument("--kod", action="append", default=[])
    ap.add_argument("--vault")
    ap.add_argument("--masa")
    ap.add_argument("--sohbet", action="append", default=[], choices=("claude", "codex", "agy"))
    ap.add_argument("--sohbet-yol", action="append", default=[])
    ap.add_argument("--ajan-kimlik", action="store_true")
    ap.add_argument("--ek-gizli", action="append", default=[])
    ap.add_argument("--kurulum")
    ap.add_argument("--webview2")
    ap.add_argument("--ev", help="kaynak ev klasörü (varsayılan: geçerli kullanıcı)")
    ap.add_argument("--parca-mb", type=int)


def _secim(a: argparse.Namespace) -> dict:
    return {k: getattr(a, k) for k in ("kod", "vault", "masa", "sohbet", "sohbet_yol", "ajan_kimlik", "ek_gizli",
                                       "kurulum", "webview2", "ev")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa taşınabilir paket")
    alt = ap.add_subparsers(dest="komut", required=True)
    _secim_args(alt.add_parser("plan"))
    pp = alt.add_parser("paketle")
    _secim_args(pp)
    pp.add_argument("--parola-ortam")
    dp = alt.add_parser("dogrula")
    dp.add_argument("paket", type=Path)
    dp.add_argument("--parola-ortam")
    gp = alt.add_parser("geri-yukle")
    gp.add_argument("paket", type=Path)
    gp.add_argument("--ev", type=Path)
    gp.add_argument("--parola-ortam")
    gp.add_argument("--kuru", action="store_true")
    gp.add_argument("--zorla", action="store_true")
    gp.add_argument("--kur", action="store_true")
    gp.add_argument("--masa-kurulum", type=Path)
    gp.add_argument("--kok-esle", action="append", default=[], help="ID=YOL")
    a = ap.parse_args(argv)
    try:
        if a.komut == "plan":
            sonuc = plan_ozeti(plan(_secim(a), a.hedef, parca_mb=a.parca_mb))
        elif a.komut == "paketle":
            sonuc = paketle(_secim(a), a.hedef, parola_al(a.parola_ortam, True), parca_mb=a.parca_mb)
        elif a.komut == "dogrula":
            m = dogrula(a.paket, parola_al(a.parola_ortam, False) if a.parola_ortam else None)
            sonuc = {"tamam": True, "acik_dosya": m["acik"]["dosya"], "gizli_dosya": m["gizli"]["dosya"]}
        else:
            if any("=" not in x for x in a.kok_esle):
                ap.error("--kok-esle ID=YOL biçiminde olmalı")
            esle = dict(x.split("=", 1) for x in a.kok_esle)
            m = _manifest(a.paket)
            parola = parola_al(a.parola_ortam, False) if m["gizli"]["parcalar"] else None
            sonuc = geri_yukle(a.paket, ev=a.ev, parola=parola, kuru=a.kuru, zorla=a.zorla, kur=a.kur,
                               masa_kurulum=a.masa_kurulum, kok_esle=esle)
    except pk.ParolaHatasi as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    except (TasiHatasi, pk.BicimHatasi, OSError, tarfile.TarError) as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(sonuc, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
