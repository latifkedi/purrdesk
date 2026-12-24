"""Taşınabilir paket (madde 18) kaynak taraması: hangi dosya pakete girer, hangisi şifreli (gizli) kısma gider.

- Bağ (symlink/junction) İZLENMEZ: listeye `bag` olarak yazılır, geri yüklemede yeniden kurulur (döngü olamaz).
- Kod kökü git deposuysa `git ls-files` (.gitignore'a uyan) + `.git` klasörünün tamamı; yok sayılan dosyalardan
  yalnız gizli adlılar (.env, anahtar) alınır, o da şifreli kısma.
- Gizli sınıflama: yol (ozel/, .depolar/, .env, anahtar uzantıları, ajan kimlik dosyaları, Masa kasası) ve içerik
  (sır desenleri; şifresiz kısma sır girmesin diye eşleşen dosya şifreli kısma taşınır).
- SQLite dosyaları çalışan süreç tutarken de tutarlı kopyalanır (sqlite3 backup API, bellekte).
"""

from __future__ import annotations

import fnmatch
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HARIC_KLASORLER = frozenset({
    "node_modules", ".venv", "venv", "build", "dist", "target", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".gradle", ".next", ".turbo", ".parcel-cache",
})
GIZLI_KLASORLER = frozenset({"ozel", ".depolar"})
GIZLI_ADLAR = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx", "*.keystore", "*.jks", "id_rsa*", "id_ed25519*",
    "id_ecdsa*", ".credentials.json", "credentials*.json", "auth.json", "oauth_creds.json", "secrets.*", ".netrc",
    ".git-credentials", ".npmrc", ".pypirc", "kasa*.masakasa*", "daemon.json", "*.ppk", "*.gpg", "*.ovpn", "*.kdb",
    ".pgpass",
)
ORNEK_ADLAR = (".env.example", ".env.ornek", ".env.sample", ".env.template")
SIR_DESENLERI: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    ("sk-anahtar", re.compile(rb"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}")),
    ("github-token", re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("google-api", re.compile(rb"\bAIza[A-Za-z0-9_-]{30,}")),
    ("slack-token", re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("aws-anahtar", re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("ozel-anahtar", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
_GIT_NESNE = re.compile(r"(?:^|/)(\.git(?:/modules/.+?)?)/objects/")
_PARCA = 4 * 1024 * 1024
_ORTUSME = 256
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Kok:
    id: str
    tur: str  # kod | vault | masa | sohbet | gizli | kurulum
    yol: Path
    ev_goreli: str | None = None
    arac: str = ""
    hep_gizli: bool = False


@dataclass
class Kayit:
    kok: str
    rel: str  # POSIX, kökten göreli ("" = kökün kendisi bir dosya)
    yol: str  # okunacak tam yol (uzun yol önekli olabilir)
    boyut: int
    gizli: bool = False
    neden: str = ""
    sqlite: bool = False


@dataclass
class Bag:
    kok: str
    rel: str
    hedef: str
    dizin: bool


@dataclass
class Tarama:
    kayitlar: list[Kayit] = field(default_factory=list)
    baglar: list[Bag] = field(default_factory=list)
    uyarilar: list[str] = field(default_factory=list)
    yol_yaz: list[tuple[str, str]] = field(default_factory=list)  # (kök, rel): geri yüklemede yolu güncellenecek
    # (kök, rel, gizli): boş klasörler de taşınır; git `refs/` (gc sonrası boş refs/heads) olmadan depo açılmaz
    bos_dizinler: list[tuple[str, str, bool]] = field(default_factory=list)


def uzun(yol: str | Path) -> str:
    s = os.path.abspath(str(yol))
    if sys.platform != "win32" or s.startswith("\\\\?\\"):
        return s
    return "\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s


def kisa(yol: str) -> str:
    if yol.startswith("\\\\?\\UNC\\"):
        return "\\\\" + yol[8:]
    return yol[4:] if yol.startswith("\\\\?\\") else yol


def _norm(yol: str | Path) -> str:
    return os.path.normcase(os.path.abspath(kisa(str(yol)))).rstrip("\\/")


def icinde(yol: str | Path, kok: str | Path) -> bool:
    a, b = _norm(yol), _norm(kok)
    return a == b or a.startswith(b + os.sep)


def ad_gizli_mi(rel: str) -> str:
    """Yoldan gizli sınıflama nedeni ('' = gizli değil)."""
    parcalar = [p for p in rel.split("/") if p]
    if any(p.lower() in GIZLI_KLASORLER for p in parcalar[:-1]) or (parcalar and parcalar[-1].lower() in GIZLI_KLASORLER):
        return "gizli-klasor"
    ad = parcalar[-1].lower() if parcalar else ""
    if ad in ORNEK_ADLAR:
        return ""
    return "gizli-ad" if any(fnmatch.fnmatchcase(ad, d) for d in GIZLI_ADLAR) else ""


def sir_tara_akis(f, sinir: int | None = None) -> list[str]:
    """Açık dosya nesnesinde sır desenleri; bulunan desen adları (değer DÖNMEZ)."""
    bulunan: list[str] = []
    onceki = b""
    okunan = 0
    while True:
        parca = f.read(_PARCA)
        if not parca:
            break
        okunan += len(parca)
        blok = onceki + parca
        # UTF-16 metin (PowerShell 5 `>`/Out-File, .reg dışa aktarımı) ASCII karakterlerin arasına NUL koyar;
        # NUL'suz kopya da taranır ki sır şifresiz kısma kaçmasın (yanlış pozitif yalnız dosyayı şifreli kısma alır).
        bloklar = (blok, blok.replace(b"\x00", b"")) if b"\x00" in blok else (blok,)
        for ad, d in SIR_DESENLERI:
            if ad not in bulunan and any(d.search(b) for b in bloklar):
                bulunan.append(ad)
        onceki = blok[-_ORTUSME:]
        if sinir is not None and okunan >= sinir:
            break
    return bulunan


def sir_tara(yol: str) -> list[str]:
    try:
        with open(yol, "rb") as f:
            return sir_tara_akis(f)
    except OSError:
        return []


def git_nesne_dizini(rel: str) -> str | None:
    """`rel` bir git nesnesi (sıkıştırılmış, düz taranamaz) ise git dizininin kökten göreli yolu, değilse None."""
    m = _GIT_NESNE.search(rel)
    return rel[: m.end(1)] if m else None


def git_gecmis_tara(git_dizini: str) -> list[str] | None:
    """Deponun TÜM nesnelerinin (paketler dahil, açılmış) içeriğinde sır deseni. Git yok / başarısız: None.

    Geçmişte bir kez commit edilip silinmiş `.env` çalışma ağacında görünmez ama `.git/objects` içinde durur."""
    try:
        p = subprocess.Popen(["git", "--git-dir", kisa(git_dizini), "cat-file", "--batch-all-objects", "--batch",
                              "--unordered"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, creationflags=_NOWIN)
    except OSError:
        return None
    try:
        bulunan = sir_tara_akis(p.stdout)
    finally:
        p.stdout.close()
        rc = p.wait()
    return bulunan if rc == 0 else None


def sqlite_mi(yol: str) -> bool:
    if not yol.lower().endswith((".db", ".sqlite", ".sqlite3")):
        return False
    try:
        with open(yol, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _sqlite_yan_dosyasi_mi(yol: str) -> bool:
    """`x.db-wal|-shm|-journal`: x.db anlık görüntüyle (WAL dahil) taşınır; başka anda okunan ham yan dosya geri
    yüklemede görüntünün üstüne oynatılıp veritabanını bozardı."""
    ana, tire, ek = yol.rpartition("-")
    return bool(tire) and ek.lower() in ("wal", "shm", "journal") and sqlite_mi(ana)


def sqlite_kopya(yol: str) -> bytes:
    """Çalışan yazıcı varken bile tutarlı anlık görüntü (online backup); diske düz kopya bırakmaz."""
    uri = Path(kisa(yol)).as_uri() + "?mode=ro"
    kaynak = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        hedef = sqlite3.connect(":memory:")
        try:
            kaynak.backup(hedef)
            return hedef.serialize()
        finally:
            hedef.close()
    finally:
        kaynak.close()


def _bag_mi(girdi: os.DirEntry) -> bool:
    try:
        return girdi.is_symlink() or getattr(girdi, "is_junction", lambda: False)()
    except OSError:
        return True


def _git_listesi(kok: Path) -> tuple[list[str], list[str]] | None:
    """(izlenen + yok sayılmayan dosyalar, yok sayılan dosya/klasörler) ya da git yoksa None."""
    if not (kok / ".git").exists():
        return None
    taban = ["git", "-c", "core.quotepath=off", "-C", str(kok), "ls-files", "-z", "--exclude-standard"]
    try:
        a = subprocess.run([*taban, "-co"], capture_output=True, timeout=300, creationflags=_NOWIN)
        b = subprocess.run([*taban, "-o", "-i", "--directory"], capture_output=True, timeout=300, creationflags=_NOWIN)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if a.returncode or b.returncode:
        return None
    ayir = lambda ham: [s for s in ham.decode("utf-8", "surrogateescape").split("\0") if s]  # noqa: E731
    # İzlenmeyen iç içe depo `ic/depo/` biçiminde gelir: eğik çizgi kalırsa üye adı `ic/depo//x` olur, geri yükleme reddeder
    return [s.rstrip("/") for s in ayir(a.stdout)], [s.rstrip("/") for s in ayir(b.stdout)]


class Tarayici:
    def __init__(self, haric_yollar: list[Path], icerik_tara: bool = True) -> None:
        self.haric = [Path(p) for p in haric_yollar]
        self.icerik_tara = icerik_tara
        self.t = Tarama()

    def _haric_mi(self, yol: str) -> bool:
        return any(icinde(yol, h) for h in self.haric)

    def _ekle(self, kok: Kok, rel: str, yol: str, boyut: int, zorla_gizli: str = "") -> None:
        if _sqlite_yan_dosyasi_mi(yol):
            return
        neden = zorla_gizli or ("hep-gizli" if kok.hep_gizli else "") or ad_gizli_mi(rel)
        sql = sqlite_mi(yol)
        if not neden and self.icerik_tara and git_nesne_dizini(rel) is None:
            # SQLite de taranır (ham dosya + WAL): yoksa sırlı veritabanı son doğrulamada tüm paketi düşürür
            bulunan = sir_tara(yol) or (sir_tara(yol + "-wal") if sql else [])
            if bulunan:
                neden = "icerik:" + ",".join(bulunan)
        self.t.kayitlar.append(Kayit(kok.id, rel, yol, boyut, bool(neden), neden, sql))
        ad = rel.rsplit("/", 1)[-1]
        if ad in (".git", "gitdir", "masa.local.toml") and boyut < 1 << 20:
            self.t.yol_yaz.append((kok.id, rel))

    def _yuru(self, kok: Kok, taban: str, rel0: str, *, haric_klasor: bool, yalniz_gizli: bool = False) -> None:
        yigin = [(taban, rel0)]
        while yigin:
            dizin, rel = yigin.pop()
            try:
                girdiler = list(os.scandir(dizin))
            except OSError as exc:
                self.t.uyarilar.append(f"okunamadı: {kok.id}/{rel} ({exc.__class__.__name__})")
                continue
            if not girdiler and rel and not yalniz_gizli:
                self.t.bos_dizinler.append((kok.id, rel, kok.hep_gizli or bool(ad_gizli_mi(rel))))
            for g in girdiler:
                r = f"{rel}/{g.name}" if rel else g.name
                if self._haric_mi(g.path):
                    continue
                if _bag_mi(g):
                    try:
                        hedef = kisa(os.readlink(g.path))
                    except OSError:
                        hedef = ""
                    self.t.baglar.append(Bag(kok.id, r, hedef, g.is_dir(follow_symlinks=False) or _dizin_bag(g)))
                    continue
                if g.is_dir(follow_symlinks=False):
                    # `.git` içinde `refs/heads/build/` derleme çıktısı değil dal klasörüdür: atlanırsa dal kaybolur
                    if haric_klasor and g.name in HARIC_KLASORLER and ".git" not in rel.split("/"):
                        continue
                    yigin.append((g.path, r))
                elif g.is_file(follow_symlinks=False):
                    if yalniz_gizli and not ad_gizli_mi(r):
                        continue
                    self._ekle(kok, r, g.path, g.stat(follow_symlinks=False).st_size)

    def _git_gecmisleri(self, kok: Kok, ilk: int) -> None:
        """Kökte bulunan her git dizininin geçmişi taranır; sır varsa ya da taranamazsa nesneleri şifreli kısma."""
        if not self.icerik_tara:
            return
        gruplar: dict[str, list[Kayit]] = {}
        for k in self.t.kayitlar[ilk:]:
            d = git_nesne_dizini(k.rel)
            if d is not None and not k.gizli:
                gruplar.setdefault(d, []).append(k)
        for d, kayitlar in gruplar.items():
            bulunan = git_gecmis_tara(os.path.join(uzun(kok.yol), d.replace("/", os.sep)))
            neden = "git-taranamadi" if bulunan is None else ("git-gecmis:" + ",".join(bulunan) if bulunan else "")
            for k in kayitlar if neden else ():
                k.gizli, k.neden = True, neden

    def kok_tara(self, kok: Kok) -> None:
        ilk = len(self.t.kayitlar)
        try:
            self._kok_tara(kok)
        finally:
            self._git_gecmisleri(kok, ilk)

    def _kok_tara(self, kok: Kok) -> None:
        taban = uzun(kok.yol)
        if os.path.isfile(taban):
            self._ekle(kok, "", taban, os.path.getsize(taban))
            return
        if not os.path.isdir(taban):
            self.t.uyarilar.append(f"kök yok: {kok.id}")
            return
        liste = _git_listesi(kok.yol) if kok.tur == "kod" else None
        if liste is None:
            self._yuru(kok, taban, "", haric_klasor=kok.tur == "kod")
            return
        dosyalar, yok_sayilan = liste
        for rel in dosyalar:
            yol = os.path.join(taban, rel.replace("/", os.sep))
            if self._haric_mi(yol):
                continue
            try:
                st = os.stat(yol, follow_symlinks=False)
            except OSError:
                continue  # silinmiş ama indekste
            if os.path.islink(yol) or getattr(os.path, "isjunction", lambda p: False)(yol):
                self.t.baglar.append(Bag(kok.id, rel, kisa(os.readlink(yol)), os.path.isdir(yol)))
            elif os.path.isdir(yol):  # alt modül / iç içe depo
                self._yuru(kok, yol, rel, haric_klasor=True)
            else:
                self._ekle(kok, rel, yol, st.st_size)
        git = os.path.join(taban, ".git")
        if os.path.isdir(git):
            self._yuru(kok, git, ".git", haric_klasor=False)
        elif os.path.isfile(git):
            self._ekle(kok, ".git", git, os.path.getsize(git))
        for rel in yok_sayilan:  # yok sayılanlardan yalnız gizli adlılar (şifreli kısma)
            yol = os.path.join(taban, rel.replace("/", os.sep))
            if rel.split("/")[-1] in HARIC_KLASORLER or self._haric_mi(yol):
                continue
            if os.path.isdir(yol) and not os.path.islink(yol):
                self._yuru(kok, yol, rel, haric_klasor=True, yalniz_gizli=True)
            elif os.path.isfile(yol) and ad_gizli_mi(rel):
                self._ekle(kok, rel, yol, os.path.getsize(yol))


def _dizin_bag(g: os.DirEntry) -> bool:
    try:
        return os.path.isdir(g.path)
    except OSError:
        return False


def credential_listesi() -> list[str]:
    """Windows Credential Manager hedef ADLARI (parola okunmaz, dışa aktarılmaz). Windows dışında boş."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    sayi = wintypes.DWORD()
    dizi = ctypes.POINTER(ctypes.POINTER(CREDENTIALW))()
    if not adv.CredEnumerateW(None, 0, ctypes.byref(sayi), ctypes.byref(dizi)):
        return []
    try:
        return sorted({dizi[i].contents.TargetName or "" for i in range(sayi.value)} - {""})
    finally:
        adv.CredFree(dizi)


def sohbet_kokleri(ev: Path, araclar: list[str]) -> list[tuple[str, Path]]:
    """(araç, klasör): Claude hesaplarının projects/, Codex sessions/, Antigravity conversations/."""
    out: list[tuple[str, Path]] = []
    if "claude" in araclar:
        hesaplar = [ev / ".claude", *sorted(p for p in ev.glob(".claude-*") if p.is_dir())]
        out += [("claude", h / "projects") for h in hesaplar if (h / "projects").is_dir()]
    if "codex" in araclar:
        out += [("codex", ev / ".codex" / a) for a in ("sessions", "archived_sessions") if (ev / ".codex" / a).is_dir()]
    if "agy" in araclar:
        d = ev / ".gemini" / "antigravity" / "conversations"
        out += [("agy", d)] if d.is_dir() else []
    return out


def kimlik_dosyalari(ev: Path) -> list[Path]:
    """Ajan oturum kimlikleri (yalnız şifreli kısma)."""
    adaylar = [ev / ".codex" / "auth.json", ev / ".gemini" / "oauth_creds.json"]
    adaylar += [h / ".credentials.json" for h in [ev / ".claude", *ev.glob(".claude-*")]]
    return [p for p in adaylar if p.is_file()]
