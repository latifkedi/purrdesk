"""Gerçek Setup duman sınaması: eski yayından yükseltme (sessiz / sihirbaz) ve Türkçe-boşluklu yola temiz kurulum.

YALNIZ GitHub Actions'ın tek kullanımlık Windows makinesinde çalışır (`GITHUB_ACTIONS=true` yoksa reddeder): kullanıcı
klasörüne kurar, ~/.claude dosyaları ve zamanlanmış görev yazar, güvenlik günlüğünü temizler, sonunda ürünü kaldırır.

  python tools/ci/kurulum_duman.py --senaryo sessiz|sihirbaz --eski <0.6.11 setup> --yeni <setup> --yeni-surum X.Y.Z
  python tools/ci/kurulum_duman.py --senaryo temiz --yeni <setup> --yeni-surum X.Y.Z

Çıkış: 0 bütün denetimler geçti, 1 en az biri kaldı (özet sonda), 2 kullanım hatası.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ESKI_SHA256 = "c056dacb91e2805a80b42209299d20e8c47e3a4d2689fd71ad66d2642d3995b0"
ESKI_SURUM = "0.6.11"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SIHIRBAZ = Path(__file__).with_name("sihirbaz.ps1")
URUN_KAYDI = r"Software\Purrdesk\Purrdesk"
KALDIR_KAYDI = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Purrdesk"
GOREV = "Masa_DailyBrief"
ORNEK_SKILL = Path("paket") / "skills" / "kendi" / "duman-skill"
ISARET = "duman-verisi-ığüşöç"
YABANCI_AYAR = {
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo baska-arac"}]}]},
    "statusLine": {"type": "command", "command": "echo baska-durum"},
}
YABANCI_MCP = {"mcpServers": {"baska": {"type": "stdio", "command": "baska.exe", "args": []}}}


# ---------------------------------------------------------------- saf yardımcılar (tools/tests/test_kurulum_duman.py)
def sha256(yol: Path) -> str:
    with open(yol, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def json_oku(yol: Path) -> dict:
    return json.loads(yol.read_text(encoding="utf-8-sig")) if yol.is_file() else {}


def dosyalar(kok: Path) -> set[str]:
    """Göreli POSIX dosya yolları; junction ve symlink izlenmez."""
    out: set[str] = set()
    for dizin, altlar, adlar in os.walk(kok):
        altlar[:] = [a for a in altlar if not os.path.isjunction(os.path.join(dizin, a))]
        out.update((Path(dizin) / ad).relative_to(kok).as_posix() for ad in adlar)
    return out


def guncel_pyc_mi(pyc: Path) -> bool:
    """`__pycache__/<ad>.<etiket>.pyc`, yanındaki <ad>.py'nin şimdiki hâlinden mi üretildi (başlıktaki zaman ve boyut)?"""
    kaynak = pyc.parent.parent / (pyc.name.split(".")[0] + ".py")
    if pyc.parent.name != "__pycache__" or not kaynak.is_file():
        return False
    bas, st = pyc.read_bytes()[:16], kaynak.stat()
    return bas[4:8] == bytes(4) and bas[8:16] == b"".join((n & 0xFFFFFFFF).to_bytes(4, "little") for n in (int(st.st_mtime), st.st_size))


def paket_sorunlari(hedef: Path, eski: dict, yeni: dict) -> dict[str, list[str]]:
    """Yükseltme sonrası paket: eski sürümden kalan yetim, manifest dışı fazlalık, eksik ya da içeriği farklı dosya."""
    diskte = dosyalar(hedef)
    kucuk = {y.casefold() for y in yeni["files"]}
    # Eski manifestteki bir .pyc yolu yeni Python tarafından yeniden üretilmiş olabilir; kaynağı güncel olmayan her .pyc artıktır.
    pyc = {d for d in diskte if d.split("/")[0] in yeni["managed_directories"] and d.endswith((".pyc", ".pyo"))}
    yetim = sorted({d for d in eski.get("files", {}) if d.casefold() not in kucuk and (hedef / d).is_file() and d not in pyc}
                   | {d for d in pyc if not guncel_pyc_mi(hedef / d)})
    ornek = ORNEK_SKILL.as_posix() + "/"
    fazla = sorted(
        d for d in diskte
        if d.split("/")[0] in yeni["managed_directories"] and d.casefold() not in kucuk
        and not d.endswith((".pyc", ".pyo")) and not d.startswith(ornek)
    )
    bozuk = sorted(d for d, m in yeni["files"].items()
                   if not (hedef / d).is_file() or sha256(hedef / d).casefold() != m["sha256"].casefold())
    # .pyc paketlenmez: Python kurulumda üretir; manifest'e girerse her güncellemede kullanıcı değişikliği sanılır.
    return {"yetim": yetim, "fazla": fazla, "eksik/farklı": bozuk,
            "pakette .pyc": sorted(d for d in yeni["files"] if d.endswith((".pyc", ".pyo")))}


def kaldirici_cagrilari(olaylar: str) -> list[str]:
    """4688 (süreç oluşturma) olay dökümünde Purrdesk kaldırıcısı ya da kaldir.py çalıştıran satırlar."""
    out = []
    for olay in re.findall(r"<Event .*?</Event>", olaylar, re.S):
        alan = dict(re.findall(r"<Data Name=['\"](\w+)['\"]>(.*?)</Data>", olay, re.S))
        exe, komut = alan.get("NewProcessName", ""), alan.get("CommandLine", "")
        if re.search(r"\\(?:uninstall|Un(?:_[A-Z])?)\.exe$", exe, re.I) or "kaldir.py" in komut:
            out.append(f"{exe} | {komut}")
    return out


def kaldirma_kalanlari(hedef: Path, bekleyen: set[str]) -> list[str]:
    """Kaldırmadan sonra kurala göre kalmaması gereken dosyalar.

    Kalır: data/, masa.local.toml, vault/, code/, kullanıcının eklediği skill, .masa-kurulum (yeniden kurulum işareti)
    ve Windows'un yeniden başlatmada sileceği kilitli dosyalar (`bekleyen`: küçük harf tam yollar).
    """
    izinli = ("data/", "vault/", "code/", ORNEK_SKILL.as_posix() + "/")
    return sorted(d for d in dosyalar(hedef)
                  if d not in ("masa.local.toml", ".masa-kurulum") and not d.startswith(izinli)
                  and str(hedef / d).casefold() not in bekleyen)


def bag_durumu(ev: Path, hedef: Path) -> dict[str, bool]:
    """Ürünün ev klasöründeki bağları: kayıt bu kurulumu gösteriyor ve gösterdiği dosyalar diskte var mı."""
    tools = hedef / "tools"

    def gosterir(komut: object, betik: str) -> bool:
        return str(tools / betik).casefold() in str(komut).replace("\\\\", "\\").replace("/", "\\").casefold() \
            and (tools / betik).is_file()

    ayar = json_oku(ev / ".claude" / "settings.json")
    hook_komutlari = [h.get("command") for g in ayar.get("hooks", {}).values() for k in g for h in k.get("hooks", [])]
    mcp = json_oku(ev / ".claude.json").get("mcpServers", {}).get("masa") or {}
    return {
        "hook": any(gosterir(k, "masa_hook.py") for k in hook_komutlari),
        "statusline": gosterir(ayar.get("statusLine", {}).get("command"), "masa_statusline.py"),
        "agy hook": gosterir(json.dumps(json_oku(ev / ".gemini" / "config" / "hooks.json"), ensure_ascii=False), "masa_hook.py"),
        "mcp": Path(mcp.get("command", "yok")).is_file() and any(gosterir(a, "masa_mcp.py") for a in mcp.get("args", [])),
        "skill": (ev / ".claude" / "skills" / ORNEK_SKILL.name / "SKILL.md").is_file(),
    }


# ---------------------------------------------------------------- Windows yardımcıları
class Rapor:
    def __init__(self) -> None:
        self.kalan: list[str] = []

    def bak(self, ad: str, tamam: object, ayrinti: object = "") -> None:
        print(f"[{'GEÇTİ' if tamam else 'KALDI'}] {ad}{f': {ayrinti}' if ayrinti not in ('', None) else ''}", flush=True)
        if not tamam:
            self.kalan.append(ad)
            print(f"::error::{ad}: {str(ayrinti)[:500]}", flush=True)


def kos(komut: list[str] | str, sure: int = 120, tamam: tuple[int, ...] | None = (0,)) -> subprocess.CompletedProcess:
    print(f"$ {komut}", flush=True)
    r = subprocess.run(komut, capture_output=True, timeout=sure, creationflags=NOWIN, stdin=subprocess.DEVNULL)
    r.stdout, r.stderr = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    print((r.stdout + r.stderr)[-8000:], flush=True)
    if tamam is not None and r.returncode not in tamam:
        raise RuntimeError(f"komut {r.returncode} ile bitti: {komut}")
    return r


def ps(*args: str, sure: int = 120, tamam: tuple[int, ...] | None = (0,)) -> subprocess.CompletedProcess:
    return kos(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *args], sure, tamam)


def kayit(anahtar: str, ad: str) -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, anahtar) as h:
            return str(winreg.QueryValueEx(h, ad)[0])
    except OSError:
        return None


def yeniden_baslatmada_silinecekler() -> set[str]:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager") as h:
            # Girdi biçimi: `\??\C:\...`, yeni Windows sürümlerinde `*1\??\C:\...`
            return {s.rpartition("\\??\\")[2].casefold() for s in winreg.QueryValueEx(h, "PendingFileRenameOperations")[0] if s}
    except OSError:
        return set()


def masa_pencereleri(exe: Path) -> list[tuple[int, str]]:
    """`exe` sürecinin görünür üst düzey pencereleri: (pid, başlık)."""
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    out: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def her(h: int, _: int) -> bool:
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(pid))
        surec = k.OpenProcess(0x1000, False, pid.value)
        if surec:
            yol, n = ctypes.create_unicode_buffer(32768), ctypes.c_ulong(32768)
            k.QueryFullProcessImageNameW(ctypes.c_void_p(surec), 0, yol, ctypes.byref(n))
            k.CloseHandle(ctypes.c_void_p(surec))
            if yol.value.casefold() == str(exe).casefold() and u.IsWindowVisible(ctypes.c_void_p(h)):
                baslik = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(ctypes.c_void_p(h), baslik, 256)
                out.append((pid.value, baslik.value))
        return True

    u.EnumWindows(her, None)
    return out


def bekle(kosul, sure: float):
    """`kosul` doğru değer dönene dek bekler; süre dolarsa son değeri döner."""
    bitis = time.monotonic() + sure
    while not (deger := kosul()) and time.monotonic() < bitis:
        time.sleep(1)
    return deger


def saglik(hedef: Path) -> dict:
    with contextlib.suppress(OSError, ValueError, KeyError):
        port = json_oku(hedef / "data" / "runtime" / "daemon.json")["port"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            return json.load(r) if r.status == 200 else {}
    return {}


def olaylari_al() -> str:
    r = subprocess.run(["wevtutil", "qe", "Security", "/q:*[System[(EventID=4688)]]", "/f:xml"], capture_output=True,
                       timeout=120, creationflags=NOWIN)
    return r.stdout.decode("mbcs", "replace")


def surec_denetimini_ac() -> None:
    """Her süreç başlangıcı (komut satırıyla) Güvenlik günlüğüne düşer: eski kaldırıcının çağrılmadığının kanıtı."""
    kos(["auditpol", "/set", "/subcategory:{0CCE922B-69AE-11D9-BED3-505054503030}", "/success:enable"])
    kos(["reg", "add", r"HKLM\Software\Microsoft\Windows\CurrentVersion\Policies\System\Audit", "/v",
         "ProcessCreationIncludeCmdLine_Enabled", "/t", "REG_DWORD", "/d", "1", "/f"])
    kos(["wevtutil", "sl", "Security", "/ms:268435456"])


# ---------------------------------------------------------------- senaryo adımları
class Sinama:
    def __init__(self, gunluk: Path) -> None:
        self.r, self.gunluk, self.ev = Rapor(), gunluk, Path(os.environ["USERPROFILE"])
        self.hedef = Path()

    @property
    def exe(self) -> Path:
        return self.hedef / "masa.exe"

    def ekran(self, ad: str) -> None:
        ps("-File", str(SIHIRBAZ), "-Kip", "ekran", "-Dosya", str(self.gunluk / f"{ad}.png"), tamam=None)

    def sessiz_kur(self, setup: Path, dizin: str | None = None) -> None:
        # NSIS: /D son argüman olmalı ve tırnaksız yazılmalı; bu yüzden komut satırı düz metindir.
        kod = kos(f'"{setup}" /S' + (f" /D={dizin}" if dizin else ""), sure=900, tamam=None).returncode
        self.r.bak(f"{setup.name} /S çıkış kodu 0", kod == 0, kod)
        self.hedef = Path(kayit(URUN_KAYDI, "") or "")
        if not self.exe.is_file():
            raise RuntimeError(f"kurulum bulunamadı: {self.hedef}")

    def uygulama(self, surum: str, *, baslat: bool = True) -> None:
        if baslat:
            subprocess.Popen([str(self.exe)], creationflags=NOWIN, cwd=self.hedef)
        s = bekle(lambda: (h := saglik(self.hedef)).get("daemon_version") == surum and h, 180) or saglik(self.hedef)
        self.r.bak(f"daemon /health 200 ve sürüm {surum}", s.get("ok") is True and s.get("daemon_version") == surum, s)
        # Tek örnek ve yardımcı pencereler ana pencereden önce açılır: ilk görünen değil, ana pencere beklenir.
        bekle(lambda: any("Purrdesk" in b for _, b in masa_pencereleri(self.exe)), 90)
        p = masa_pencereleri(self.exe)
        self.r.bak("Purrdesk penceresi görünür", any("Purrdesk" in b for _, b in p or []), p)
        self.ekran(f"uygulama-{surum}")

    def cik(self) -> None:
        """Tepsi menüsündeki Quit/Çık; kabuk kapanır, daemon tasarım gereği yaşar."""
        pidler = {p for p, _ in masa_pencereleri(self.exe)}
        kod = ps("-File", str(SIHIRBAZ), "-Kip", "tepsi", "-Hedef", str(self.exe), tamam=None).returncode
        self.r.bak("tepsi menüsünden Quit seçildi", kod == 0, kod)
        kapandi = bekle(lambda: "masa.exe" not in kos(["tasklist", "/FI", "IMAGENAME eq masa.exe"]).stdout, 30)
        self.r.bak("Quit sonrası masa.exe kapandı", kapandi, pidler)

    def baglari_kur(self) -> None:
        """Bağlar kurulu ürünün kendi araçlarıyla; başka araçların kayıtları önceden var (korunmaları denetlenir)."""
        py, tools = self.hedef / ".venv" / "Scripts" / "python.exe", self.hedef / "tools"
        claude = self.ev / ".claude" / "settings.json"
        agy = self.ev / ".gemini" / "config" / "hooks.json"
        for yol, veri in ((claude, YABANCI_AYAR), (self.ev / ".claude.json", YABANCI_MCP)):
            yol.parent.mkdir(parents=True, exist_ok=True)
            yol.write_text(json.dumps(veri), encoding="utf-8")
        kos([str(py), "-X", "utf8", str(tools / "masa_hook.py"), "--install", "--settings", str(claude)])
        kos([str(py), "-X", "utf8", str(tools / "masa_hook.py"), "--install-agy", "--hooks", str(agy)])
        kos([str(py), "-X", "utf8", str(tools / "masa_statusline.py"), "--install", "--settings", str(claude)])
        kos([str(py), "-X", "utf8", "-c",
             "import sys\nsys.path.insert(0, sys.argv.pop(1))\nfrom masa_daemon.araclar import mcp_baglama as m\n"
             "h = next(h for h in m.hedefler() if h.agent == 'claude')\n"
             "m.uygula(m.hesapla(h, 'bagla', sys.argv[1], sys.argv[2]))", str(self.hedef / "daemon" / "src"), str(py), str(tools / "masa_mcp.py")])
        skill = self.hedef / ORNEK_SKILL
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: duman-skill\ndescription: Smoke test skill.\n---\n", encoding="utf-8")
        kos([str(py), "-X", "utf8", str(tools / "skill_bagla.py"), "bagla", "--hedef", str(self.hedef)])
        gorev = tools / "install_daily_brief_task.ps1"
        if gorev.is_file():
            ps("-File", str(gorev))
        else:  # 0.6.11 paketinde görev betiği yok (0.7.0'da eklendi): betiğin kaydettiği eylemin aynısı
            os.environ.update(DUMAN_PY=str(py.with_name("pythonw.exe")), DUMAN_KOK=str(self.hedef))
            ps("-Command", "$a = New-ScheduledTaskAction -Execute $env:DUMAN_PY -WorkingDirectory $env:DUMAN_KOK "
               "-Argument ('\"' + $env:DUMAN_KOK + '\\tools\\daily_brief.py\"'); "
               f"Register-ScheduledTask -TaskName {GOREV} -Action $a -Force -ErrorAction Stop | Out-Null")
        self.baglara_bak("kurulan", True)

    def gorev_var(self) -> bool:
        r = ps("-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               f"(Get-ScheduledTask -TaskName {GOREV} -ErrorAction Stop).Actions.Arguments", tamam=None)
        return r.returncode == 0 and str(self.hedef).casefold() in r.stdout.casefold()

    def baglara_bak(self, ne_zaman: str, var: bool) -> None:
        for ad, durum in {**bag_durumu(self.ev, self.hedef), "görev": self.gorev_var()}.items():
            self.r.bak(f"{ne_zaman}: {ad} bağı {'duruyor' if var else 'yok'}", durum is var)

    def veri_birak(self) -> None:
        db = self.hedef / "data" / "masa.db"
        with contextlib.closing(sqlite3.connect(db, timeout=30)) as c, c:
            c.execute("CREATE TABLE duman_isaret (metin TEXT)")
            c.execute("INSERT INTO duman_isaret VALUES (?)", (ISARET,))
        yerel = self.hedef / "masa.local.toml"
        ek = f"\n# {ISARET}\n" + ("" if yerel.is_file() else "[terminal]\nmax_exited = 7\n")
        with open(yerel, "a", encoding="utf-8", newline="\n") as f:
            f.write(ek)

    def veriye_bak(self, ne_zaman: str) -> None:
        def satir(db: Path) -> object:
            try:
                with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=30)) as c:
                    return c.execute("SELECT metin FROM duman_isaret").fetchone()
            except sqlite3.Error as exc:
                return exc
        db, yerel = self.hedef / "data" / "masa.db", self.hedef / "masa.local.toml"
        self.r.bak(f"{ne_zaman}: masa.db verisi duruyor", satir(db) == (ISARET,), satir(db))
        self.r.bak(f"{ne_zaman}: masa.local.toml duruyor", yerel.is_file() and ISARET in yerel.read_text(encoding="utf-8"))
        if ne_zaman == "yükseltme":
            kutuk = json_oku(self.hedef / "data" / "kurulum" / "guncelleme.json")
            yedek = self.hedef / (kutuk.get("yedek_db") or "yok")
            self.r.bak("yükseltme: güncelleme kütüğü tamamlandı", kutuk.get("durum") == "tamamlandi"
                       and kutuk.get("eski_surum") == ESKI_SURUM, {k: kutuk.get(k) for k in ("durum", "eski_surum", "hata")})
            self.r.bak("yükseltme: veritabanı yedeği alındı ve okunuyor", yedek.is_file() and satir(yedek) == (ISARET,), yedek)

    def yukselt(self, setup: Path, surum: str, sihirbaz: bool) -> None:
        eski_hedef, eski_m = self.hedef, json_oku(self.hedef / "manifest.json")
        ayar, mcp = self.ev / ".claude" / "settings.json", self.ev / ".claude.json"
        onceki = json_oku(ayar), json_oku(mcp)
        surec_denetimini_ac()
        kos(["wevtutil", "cl", "Security"])
        if sihirbaz:
            kod = ps("-File", str(SIHIRBAZ), "-Kip", "kur", "-Hedef", str(setup), "-Dosya", str(self.gunluk),
                     "-Surum", surum, sure=1200, tamam=None).returncode
            self.r.bak("sihirbaz varsayılanlarla sonuna dek ilerledi, çıkış 0", kod == 0, kod)
        else:
            self.sessiz_kur(setup)
        olaylar = olaylari_al()
        self.r.bak("denetim günlüğü Setup'ı gördü", setup.name in olaylar)
        self.r.bak("eski kaldırıcı ve kaldir.py çağrılmadı", not kaldirici_cagrilari(olaylar), kaldirici_cagrilari(olaylar))
        yeni_m = json_oku(self.hedef / "manifest.json")
        self.r.bak("aynı klasörde güncellendi", Path(kayit(URUN_KAYDI, "") or "") == eski_hedef, kayit(URUN_KAYDI, ""))
        for ad, deger in (("Uygulamalar listesi", kayit(KALDIR_KAYDI, "DisplayVersion")), ("manifest", yeni_m.get("version")),
                          (".masa-kurulum", (self.hedef / ".masa-kurulum").read_text(encoding="utf-8").split()[-1])):
            self.r.bak(f"{ad} sürümü {surum}", deger == surum, deger)
        for ad, liste in paket_sorunlari(self.hedef, eski_m, yeni_m).items():
            self.r.bak(f"paket dosyaları: {ad} yok", not liste, f"{len(liste)} {liste[:10]}" if liste else "")
        self.r.bak("settings.json ve .claude.json değişmedi", (json_oku(ayar), json_oku(mcp)) == onceki)
        self.baglara_bak("yükseltme", True)
        self.veriye_bak("yükseltme")

    def kaldir(self) -> None:
        surec_denetimini_ac()
        kos(["wevtutil", "cl", "Security"])
        kaldirici = self.hedef / "uninstall.exe"
        kos([str(kaldirici), "/S"], sure=600, tamam=None)  # kendini TEMP'e kopyalayıp hemen döner
        bitti = bekle(lambda: not kaldirici.exists() and kayit(KALDIR_KAYDI, "DisplayVersion") is None, 300)
        time.sleep(5)
        self.r.bak("kaldırma bitti, Uygulamalar listesi kaydı yok", bitti)
        # Olumlu kontrol: aynı dedektör gerçek kaldırmayı görmeli; görmüyorsa yükseltmedeki "çağrılmadı" kanıt değildir.
        self.r.bak("denetim günlüğü gerçek kaldırmayı görüyor", kaldirici_cagrilari(olaylari_al()))
        self.baglara_bak("kaldırma", False)
        ayar = json_oku(self.ev / ".claude" / "settings.json")
        self.r.bak("başka araçların hook ve statusline kaydı özgün hâlinde", ayar == YABANCI_AYAR, ayar)
        mcp = json_oku(self.ev / ".claude.json").get("mcpServers")
        self.r.bak("başka MCP sunucusu duruyor", mcp == YABANCI_MCP["mcpServers"], mcp)
        kisayol = [k / "Purrdesk.lnk" for k in (self.ev / "Desktop", Path(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs"))]
        self.r.bak("kısayollar silindi", not any(k.exists() for k in kisayol))
        kalan = kaldirma_kalanlari(self.hedef, yeniden_baslatmada_silinecekler())
        self.r.bak("program dosyası kalmadı", not kalan, f"{len(kalan)} {kalan[:10]}" if kalan else "")
        self.veriye_bak("kaldırma")

    def gunluk_topla(self) -> None:
        (self.gunluk / "surec-olaylari.txt").write_text("\n".join(kaldirici_cagrilari(olaylari_al())), encoding="utf-8")
        for kaynak in (self.hedef / "data" / "logs", self.hedef / "data" / "kurulum"):
            if self.hedef.name and kaynak.is_dir():
                shutil.copytree(kaynak, self.gunluk / kaynak.name, dirs_exist_ok=True, ignore_dangling_symlinks=True)
        for yol in (Path(os.environ["TEMP"], "masa-kaldir.log"), self.ev / ".claude" / "settings.json"):
            if yol.is_file():
                shutil.copy2(yol, self.gunluk)
        if self.hedef.name and self.hedef.is_dir():
            (self.gunluk / "dosyalar.txt").write_text("\n".join(sorted(dosyalar(self.hedef))), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Purrdesk Setup duman sınaması (yalnız GitHub Actions)")
    ap.add_argument("--senaryo", choices=("sessiz", "sihirbaz", "temiz"), required=True)
    ap.add_argument("--yeni", type=Path, required=True)
    ap.add_argument("--yeni-surum", required=True)
    ap.add_argument("--eski", type=Path)
    ap.add_argument("--gunluk", type=Path, default=Path("duman-gunluk"))
    a = ap.parse_args(argv)
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("REDDEDİLDİ: bu betik gerçek kurulum yapar; yalnız GitHub Actions'ta çalışır.", file=sys.stderr)
        return 2
    if a.senaryo != "temiz" and (a.eski is None or sha256(a.eski) != ESKI_SHA256):
        print(f"HATA: --eski yok ya da SHA-256 beklenen değil ({ESKI_SHA256}).", file=sys.stderr)
        return 2
    a.gunluk.mkdir(parents=True, exist_ok=True)
    s, yeni = Sinama(a.gunluk.resolve()), a.yeni.resolve()
    try:
        if a.senaryo == "temiz":
            dizin = s.ev / "Çalışma Klasörü ığŞİ" / "Purrdesk Masası"
            s.sessiz_kur(yeni, str(dizin))
            s.r.bak("seçilen Türkçe ve boşluklu klasöre kuruldu", s.hedef == dizin, s.hedef)
            sorun = paket_sorunlari(s.hedef, {}, json_oku(s.hedef / "manifest.json"))
            s.r.bak("paket dosyaları tam", not any(sorun.values()), {k: list(v)[:15] for k, v in sorun.items() if v})
        else:
            s.sessiz_kur(a.eski.resolve())
        s.uygulama(a.yeni_surum if a.senaryo == "temiz" else ESKI_SURUM)
        s.baglari_kur()
        s.veri_birak()
        if a.senaryo != "temiz":  # eski uygulama ve daemon bilerek açık kalır: Setup kendisi kapatmalı
            s.yukselt(yeni, a.yeni_surum, sihirbaz=a.senaryo == "sihirbaz")
            s.uygulama(a.yeni_surum, baslat=a.senaryo == "sessiz")  # sihirbazın son sayfası uygulamayı kendisi açar
        s.cik()
        if a.senaryo == "sessiz":  # kullanıcı uygulama açıkken de kaldırabilir: kaldırıcı süreçleri kendisi kapatmalı
            s.uygulama(a.yeni_surum)
        s.kaldir()
    except Exception as exc:  # noqa: BLE001 - günlükler her durumda toplanır
        s.r.bak("sınama yarıda kesilmedi", False, f"{type(exc).__name__}: {exc}")
        s.ekran("hata")
    finally:
        try:
            s.gunluk_topla()
        except OSError as exc:
            print(f"günlük toplanamadı: {exc}", flush=True)
    print(f"\nSONUÇ ({a.senaryo}): " + ("bütün denetimler geçti" if not s.r.kalan else f"{len(s.r.kalan)} denetim kaldı: {s.r.kalan}"))
    return 1 if s.r.kalan else 0


if __name__ == "__main__":
    raise SystemExit(main())
