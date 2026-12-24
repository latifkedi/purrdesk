"""Masa kaldırma aracı (K3). stdlib + psutil.

Kullanım:
  python tools/kaldir.py --hedef <kurulum klasörü> [--kuru] [--sessiz] [--veri-sil]

Çıkış kodları:
  0  tamam
  1  beklenmeyen hata
  2  güvenlik kilidi: hiçbir şey yapılmadı (işaret dosyası yok, .git var, yasak hedef...)
  3  bitti ama uyarı var (süreç kapanmadı, adım hata verdi ya da dosya yeniden başlatmada silinecek)

Güvenlik: hedefte `.masa-kurulum` yoksa hiçbir şey yapılmaz. Vault, code_root ve ~/.claude-* asla silinmez;
silme junction/symlink izlemez (bağın kendisi kalkar, hedefine dokunulmaz).
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable

try:
    import psutil
except ImportError:  # ad_gecisi.py gömülü Python'da (.venv'siz) yalnız lnk_hedefi/_norm için yükler
    psutil = None  # type: ignore[assignment]

ISARET = ".masa-kurulum"
GOREV_ADI = "Masa_DailyBrief"
# 0.4.2: kısayol adı Purrdesk; eski Masa.lnk (zip kurulumu ya da yarım ad geçişi) de bu kurulumu gösteriyorsa silinir.
KISAYOL_ADLARI = ("Purrdesk.lnk", "Masa.lnk")
MCP_ADI = "masa"
CREATE_NO_WINDOW = 0x08000000
MOVEFILE_DELAY_UNTIL_REBOOT = 4
REPARSE = 0x400
# NSIS'in kendi dosyalarını silmesiyle çakışmaz: silinmiş olanlar sessizce atlanır. masa.exe ve uninstall.exe NSIS'in.
SIL_DIZIN = (".venv", "runtime", "daemon", "migrations", "protocol", "tools", "panels", "kurulum")
SIL_DOSYA = ("BENIOKU.txt", "README.en.txt", "kur.cmd", "durum.json")
# Ayar ve işaret dosyaları EN SON silinir (kilitler bunlara bakar); uyarı varsa kalır, kaldırma yeniden çalıştırılabilir.
SON_DOSYA = ("masa.toml", "masa.local.toml", ISARET)
SUREC_AD = ("masa.exe", "python.exe", "pythonw.exe")


class Reddedildi(Exception):
    """Güvenlik kilidi: hiçbir şey yapılmaz."""


# ---------------------------------------------------------------- yol yardımcıları
def _uzun(yol: str) -> str:
    """8.3 kısa yazımı uzuna çevirir (yalnız Windows); karşılaştırma için."""
    if os.name != "nt":
        return yol
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(yol, buf, len(buf))
        if 0 < n < len(buf):  # n >= tampon boyutu: gereken boyut döner, buf geçersiz
            return buf.value
    except (OSError, AttributeError):
        pass
    return yol


def _norm(yol: str | Path) -> str:
    return os.path.normcase(_uzun(os.path.abspath(str(yol)))).rstrip("\\/")


def _icinde(yol: str | Path, kok: str | Path) -> bool:
    """yol, kok'un kendisi ya da altında mı."""
    y, k = _norm(yol), _norm(kok)
    return y == k or y.startswith(k + os.sep)


def _bag_mi(yol: str | Path) -> bool:
    """Symlink ya da junction (reparse point)."""
    try:
        st = os.lstat(yol)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE)


def _ev() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _genislet(deger: str) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(deger)))


# ---------------------------------------------------------------- yapılandırma
def _toml(yol: Path) -> dict:
    try:
        return tomllib.loads(yol.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # ValueError: TOML hatası ya da UTF-8 olmayan (ANSI) dosya
        return {}


def _okunamayan_ayarlar(hedef: Path) -> list[str]:
    """Var olan ama çözülemeyen ayar dosyaları: vault/code yolu bilinmez, korunan klasör listesi eksik olabilir."""
    out = []
    for ad in ("masa.toml", "masa.local.toml"):
        if (hedef / ad).is_file():
            try:
                tomllib.loads((hedef / ad).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                out.append(ad)
    return out


def _ayar(hedef: Path) -> dict:
    """masa.toml + masa.local.toml (yüzeysel birleştirme: bölüm düzeyinde)."""
    out: dict = {}
    for ad in ("masa.toml", "masa.local.toml"):
        for k, v in _toml(hedef / ad).items():
            out[k] = {**out.get(k, {}), **v} if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _kok_yollari(hedef: Path) -> dict[str, Path]:
    p = _ayar(hedef).get("paths", {})
    out: dict[str, Path] = {}
    for ad, vars_ in (("vault_root", "../../" + "hayat" + "-vault"), ("code_root", "..")):
        ham = p.get(ad, vars_) if isinstance(p, dict) else vars_
        yol = _genislet(str(ham))
        out[ad] = yol if yol.is_absolute() else Path(os.path.abspath(hedef / yol))
    return out


def _hesap_klasorleri(hedef: Path) -> list[Path]:
    """Kayıtlı hesapların CLAUDE_CONFIG_DIR klasörleri + varsayılan ~/.claude (tekrarsız, sıralı)."""
    ayar = _ayar(hedef)
    kayit: list[str] = []
    for hesap in ayar.get("accounts", []) or []:
        env = hesap.get("env") if isinstance(hesap, dict) else None
        if isinstance(env, dict) and env.get("CLAUDE_CONFIG_DIR"):
            kayit.append(str(env["CLAUDE_CONFIG_DIR"]))
    for prof in (ayar.get("profiles", {}) or {}).values():
        env = prof.get("env") if isinstance(prof, dict) else None
        if isinstance(env, dict) and env.get("CLAUDE_CONFIG_DIR"):
            kayit.append(str(env["CLAUDE_CONFIG_DIR"]))
    ev = _ev()
    adaylar = [ev / ".claude"] + [_genislet(k) for k in kayit]
    try:
        adaylar += sorted(p for p in ev.glob(".claude-*") if p.is_dir())
    except OSError:
        pass
    gorulen: set[str] = set()
    out: list[Path] = []
    for a in adaylar:
        n = _norm(a)
        if n not in gorulen:
            gorulen.add(n)
            out.append(a)
    return out


def _opencode_config_klasorleri(hedef: Path) -> list[Path]:
    """Kayıtlı OpenCode hesaplarının (özel --target dahil) XDG_CONFIG_HOME kökleri (tekrarsız, sıralı)."""
    ayar = _ayar(hedef)
    kayit: list[str] = []
    for hesap in ayar.get("accounts", []) or []:
        if not isinstance(hesap, dict) or hesap.get("tool") != "opencode":
            continue
        env = hesap.get("env")
        if isinstance(env, dict):
            for k, v in env.items():
                if str(k).upper() == "XDG_CONFIG_HOME" and v:
                    kayit.append(str(v))
    for prof in (ayar.get("profiles", {}) or {}).values():
        env = prof.get("env") if isinstance(prof, dict) else None
        if isinstance(env, dict):
            for k, v in env.items():
                if str(k).upper() == "XDG_CONFIG_HOME" and v:
                    kayit.append(str(v))
    gorulen: set[str] = set()
    out: list[Path] = []
    for k in kayit:
        a = _genislet(k)
        n = _norm(a)
        if n not in gorulen:
            gorulen.add(n)
            out.append(a)
    return out


# ---------------------------------------------------------------- güvenlik kilitleri
def guvenlik(hedef: Path) -> None:
    if os.path.abspath(str(hedef)).startswith(("\\\\", "//")):
        raise Reddedildi(f"UNC/ağ yolu desteklenmez: {hedef}")
    if not hedef.is_dir():
        raise Reddedildi(f"hedef klasör yok: {hedef}")
    if _bag_mi(hedef):
        raise Reddedildi(f"hedef bir junction/symlink: {hedef}")
    if not (hedef / ISARET).is_file():
        raise Reddedildi(f"{ISARET} işaret dosyası yok; bu bir Purrdesk kurulumu gibi görünmüyor: {hedef}")
    if (hedef / ".git").exists():
        raise Reddedildi(f"hedefte .git var (geliştirme deposu): {hedef}")
    sabit = {"sürücü kökü": Path(os.path.abspath(hedef).split(os.sep)[0] + os.sep)}
    sabit["USERPROFILE"] = _ev()
    sabit.update({ad: yol for ad, yol in _kok_yollari(hedef).items()})
    for ad, yol in sabit.items():
        if _norm(hedef) == _norm(yol):
            raise Reddedildi(f"hedef {ad} olamaz: {yol}")
        # vault_root/code_root hedefin İÇİNDE olabilir (paket varsayılanı: Masa\vault, Masa\code): reddedilmez, ama
        # silme listesinden kesin dışlanır (Baglam.korunan). Sürücü kökü ve USERPROFILE'ı içeren hedef reddedilir.
        if ad in ("sürücü kökü", "USERPROFILE") and _icinde(yol, hedef):
            raise Reddedildi(f"hedef {ad} klasörünü içeriyor ({yol}); silme reddedildi")
        # iki yönlü: hedef vault/code altında bir alt klasörse de reddet. İstisna: varsayılan düzende
        # (code_root = hedefin hemen üstü) hedef zaten code_root altındadır; yalnız adı geçen öğeler silinir.
        if ad in ("vault_root", "code_root") and _icinde(hedef, yol) \
                and (ad == "vault_root" or _norm(yol) != _norm(hedef.parent)):
            raise Reddedildi(f"hedef {ad} ({yol}) altında bir alt klasör; silme reddedildi")
    # hedefin içindeki bir bağ vault/code'a işaret ediyorsa silme zaten bağı izlemez; yine de uyar.


# ---------------------------------------------------------------- dış komut (testlerde değiştirilir)
def _calistir(cmd: list[str], *, zaman_asimi: float = 60) -> subprocess.CompletedProcess:
    bayrak = CREATE_NO_WINDOW if os.name == "nt" else 0
    return subprocess.run(cmd, capture_output=True, text=True, timeout=zaman_asimi, creationflags=bayrak,
                          cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- bağlam
class Baglam:
    def __init__(self, hedef: Path, kuru: bool, sessiz: bool, veri_sil: bool) -> None:
        self.hedef, self.kuru, self.sessiz, self.veri_sil = hedef, kuru, sessiz, veri_sil
        self.uyari = 0
        self.yeniden_baslat: list[str] = []
        self.satirlar: list[str] = []
        self.kokler = _kok_yollari(hedef)  # ayar dosyaları silinmeden önce okunur
        self.korunan = [_norm(y) for y in self.kokler.values() if _icinde(y, hedef)]  # vault/code: hiçbir koşulda silinmez
        self.hesaplar = _hesap_klasorleri(hedef)
        self.opencode_cfg = _opencode_config_klasorleri(hedef)

    def yaz(self, metin: str, *, onem: bool = False) -> None:
        self.satirlar.append(metin)
        if onem or not self.sessiz:
            print(metin, flush=True)

    def uyar(self, metin: str) -> None:
        self.uyari += 1
        self.yaz("UYARI: " + metin, onem=True)

    def eylem(self, metin: str) -> None:
        self.yaz(("[kuru] " if self.kuru else "") + metin)


# ---------------------------------------------------------------- (1) süreçler
def _benim_agacim() -> set[int]:
    """Kendimiz, atalarımız (venv başlatıcısı) ve çocuklarımız: bunlar öldürülmez."""
    me = psutil.Process()
    ids = {me.pid}
    try:
        ids.update(p.pid for p in me.parents())
        ids.update(p.pid for p in me.children(recursive=True))
    except psutil.Error:
        pass
    return ids


def surecleri_bul(hedef: Path) -> list[psutil.Process]:
    korunan = _benim_agacim()
    bulunan: dict[int, psutil.Process] = {}
    for p in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
        try:
            if p.pid in korunan or (p.info["name"] or "").lower() not in SUREC_AD:
                continue
            exe = p.info["exe"] or ""
            cmd = p.info["cmdline"] or []
            if _bizim_mi(exe, cmd, hedef):
                bulunan[p.pid] = p
        except (psutil.Error, OSError):
            continue
    # ağaç çocukları (daemon'un başlattıkları)
    for p in list(bulunan.values()):
        try:
            for c in p.children(recursive=True):
                if c.pid not in korunan:
                    bulunan.setdefault(c.pid, c)
        except psutil.Error:
            continue
    return list(bulunan.values())


def _bizim_mi(exe: str, cmd: list[str], hedef: Path) -> bool:
    """exe, argv[0] ya da betik yolu (ilk seçenek-dışı argüman) hedef altında. Rastgele parametre sayılmaz."""
    if exe and _icinde(exe, hedef):
        return True
    if cmd and _yol_gibi(cmd[0]) and _icinde(cmd[0], hedef):
        return True
    betik = next((a for a in cmd[1:] if a and not a.startswith("-")), "")
    return bool(betik and _yol_gibi(betik) and _icinde(betik, hedef))


def _yol_gibi(arg: str) -> bool:
    return len(arg) > 2 and (":" in arg or arg.startswith(("\\\\", "/")) or os.sep in arg)


def adim_surecler(c: Baglam) -> None:
    if psutil is None:  # .venv silinmiş/bozuk; NSIS kaldırıcısı süreçleri bu betikten önce zaten kapatır
        c.yaz("süreç adımı atlandı (psutil yok): açık Purrdesk varsa kilitli dosyalar yeniden başlatmada silinir", onem=True)
        return
    sureclar = surecleri_bul(c.hedef)
    if not sureclar:
        c.eylem("süreç: çalışan Purrdesk süreci yok")
        return
    for p in sureclar:
        try:
            ad = p.name()
        except psutil.Error:
            ad = "?"
        c.eylem(f"süreç kapat: PID {p.pid} ({ad})")
    if c.kuru:
        return
    for p in sureclar:  # nazik: Windows'ta terminate = TerminateProcess; önce bekleme sonra kill
        try:
            p.terminate()
        except psutil.Error:
            pass
    _, canli = psutil.wait_procs(sureclar, timeout=3)
    for p in canli:
        try:
            p.kill()
        except psutil.Error:
            pass
    _, canli = psutil.wait_procs(canli, timeout=3)
    for p in canli:
        c.uyar(f"süreç kapanmadı: PID {p.pid}")


# ---------------------------------------------------------------- (2) hook'lar ve statusline
def _cli(c: Baglam, betik: Path, *args: str) -> bool:
    if not betik.is_file():
        c.uyar(f"{betik.name} bulunamadı; adım atlandı")
        return False
    try:
        r = _calistir([sys.executable, str(betik), *args])
    except (OSError, subprocess.SubprocessError) as exc:
        c.uyar(f"{betik.name} çalışmadı: {exc}")
        return False
    if r.returncode != 0:
        c.uyar(f"{betik.name} {' '.join(args[:1])} hata verdi (kod {r.returncode}): {r.stderr.strip()[:200]}")
        return False
    return True


def adim_hooklar(c: Baglam) -> None:
    hook = c.hedef / "tools" / "masa_hook.py"
    sl = c.hedef / "tools" / "masa_statusline.py"
    for klasor in c.hesaplar:
        ayar = klasor / "settings.json"
        if not ayar.is_file():
            continue
        c.eylem(f"Claude hook + statusLine geri al: {ayar}")
        if not c.kuru:
            _cli(c, hook, "--uninstall", "--settings", str(ayar))
            _cli(c, sl, "--uninstall", "--settings", str(ayar))
    agy = _ev() / ".gemini" / "config" / "hooks.json"
    if agy.is_file():
        c.eylem(f"Antigravity hook (yalnız masa grubu) geri al: {agy}")
        if not c.kuru:
            _cli(c, hook, "--uninstall-agy", "--hooks", str(agy))


# ---------------------------------------------------------------- (2b) global talimat blokları (U4)
def _talimat_modulu(hedef: Path):
    """tools/talimat.py: önce kurulumun kendisi, yoksa bu betiğin yanındaki kopya."""
    for yol in (hedef / "tools" / "talimat.py", Path(__file__).resolve().with_name("talimat.py")):
        if not yol.is_file():
            continue
        spec = importlib.util.spec_from_file_location("masa_talimat_kaldir", yol)
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # dataclass'lar modülü sys.modules'ta arar
        spec.loader.exec_module(mod)
        return mod
    return None


def adim_talimatlar(c: Baglam) -> None:
    """Tüm hesaplardaki (~/.claude*, kayıtlı CLAUDE_CONFIG_DIR) ve agy/codex/opencode talimat dosyalarından Masa bloklarını çıkarır.

    Dosya bayt bayt eski hâline döner; Masa'nın yarattığı dosya silinir; elle değiştirilmiş blok bırakılır (uyarı)."""
    try:
        mod = _talimat_modulu(c.hedef)
    except (OSError, SyntaxError, ImportError) as exc:
        c.uyar(f"talimat aracı yüklenemedi, global talimat blokları elle temizlenmeli: {exc}")
        return
    if mod is None:
        c.uyar("talimat.py bulunamadı; ~/.claude*/CLAUDE.md, ~/.gemini/GEMINI.md, ~/.config/opencode/AGENTS.md içindeki masa:basla..masa:bitir blokları elle silinmeli")
        return
    try:
        hedefler = mod.kesfet(_ev(), tuple(mod.ARACLAR), tuple(c.hesaplar), ekstra_opencode=tuple(c.opencode_cfg))
    except TypeError:  # kurulu eski talimat.py ekstra_opencode parametresini bilmiyor olabilir
        hedefler = mod.kesfet(_ev(), tuple(mod.ARACLAR), tuple(c.hesaplar))
    for h in hedefler:
        s = mod.kaldir(h, kuru=c.kuru)
        if s.durum in ("kaldirildi", "silindi") or (s.durum == "kuru" and s.ayrinti in ("kaldirildi", "silindi")):
            c.eylem(f"talimat bloğu kaldır ({s.ayrinti if s.durum == 'kuru' else s.durum}): {s.yol}")
        elif s.durum == "degistirilmis":
            c.uyar(f"{s.yol}: Purrdesk bloğu elle değiştirilmiş, kaldırılmadı ({s.ayrinti})")
        elif s.durum == "hata":
            c.uyar(f"{s.yol}: talimat bloğu kaldırılamadı: {s.ayrinti}")


# ---------------------------------------------------------------- (2c) ajan yalıtımı deny blokları (W2 madde 19)
def adim_yalitim(c: Baglam) -> None:
    """Claude settings.json'lardaki Masa deny kurallarını geri alır (bizim yazdığımız haldeyse özgün baytlar)."""
    yol = next((y for y in (c.hedef / "tools" / "ajan_yalitim.py", Path(__file__).resolve().with_name("ajan_yalitim.py"))
                if y.is_file()), None)
    if yol is None:
        return  # bu sürümde yalıtım aracı yoktu: geri alınacak blok da yok
    try:
        spec = importlib.util.spec_from_file_location("masa_yalitim_kaldir", yol)
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        sys.modules[spec.name] = mod  # type: ignore[union-attr]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
    except (OSError, SyntaxError, ImportError, AttributeError) as exc:
        c.uyar(f"yalıtım aracı yüklenemedi; ~/.claude*/settings.json içindeki Purrdesk deny kuralları elle silinmeli: {exc}")
        return
    for s in mod.hedefler(_ev(), tuple(c.hesaplar)):
        try:
            durum = mod.kaldir(s, kuru=c.kuru)
        except Exception as exc:  # noqa: BLE001 - kaldırma sürmeli; rapora yazılır
            c.uyar(f"{s}: yalıtım bloğu kaldırılamadı: {exc}")
            continue
        if durum != "yok":
            c.eylem(f"yalıtım deny bloğu kaldır ({durum}): {s}")


# ---------------------------------------------------------------- (3) zamanlanmış görev
def _gorev_eylemleri() -> list[str] | None:
    """Görevin eylemleri ('Execute|Arguments|WorkingDirectory' satırları); görev yoksa None. Gizli PowerShell."""
    komut = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
             f"(Get-ScheduledTask -TaskName '{GOREV_ADI}' -ErrorAction Stop).Actions | "
             "ForEach-Object { $_.Execute + '|' + $_.Arguments + '|' + $_.WorkingDirectory }")
    try:
        r = _calistir(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", komut])
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def _uzun_yol_adaylari(metin: str) -> list[str]:
    """Metindeki sürücü yollarını (8.3 kısa olabilir) uzun biçime çevirip adaylara ekler; çevrilemezse olduğu gibi."""
    adaylar = [metin]
    for parca in re.findall(r"[A-Za-z]:[\\/][^\"|<>*?]*", metin):
        sozcuk = parca.split(" ")
        for k in range(len(sozcuk), 0, -1):  # boşluklu yolda en uzun çevrilebilir önek
            aday = " ".join(sozcuk[:k]).rstrip()
            uzun = _uzun(aday)
            if uzun != aday or os.path.exists(aday):
                adaylar.append(uzun + parca[len(aday):])
                break
    return adaylar


def _metin_hedefte_mi(metin: str, hedef: Path) -> bool:
    """Metin hedef klasörün altındaki bir yol içeriyor mu (büyük/küçük harf, eğik çizgi ve 8.3 farksız)."""
    onek = os.path.normcase(_uzun(str(hedef))).rstrip("\\") + "\\"
    return any(onek in os.path.normcase(a.replace("/", "\\")) for a in _uzun_yol_adaylari(metin))


def adim_gorev(c: Baglam) -> None:
    if os.name != "nt":
        return
    eylemler = _gorev_eylemleri()
    if eylemler is None:
        c.eylem(f"görev: {GOREV_ADI} yok")
        return
    if not any(_metin_hedefte_mi(e, c.hedef) for e in eylemler):
        c.eylem(f"görev {GOREV_ADI} bu kurulumu göstermiyor; dokunulmadı")
        return
    c.eylem(f"zamanlanmış görev sil: {GOREV_ADI}")
    if c.kuru:
        return
    try:
        r = _calistir(["schtasks", "/Delete", "/TN", GOREV_ADI, "/F"])
        if r.returncode != 0:
            c.uyar(f"{GOREV_ADI} silinemedi: {r.stderr.strip()[:200]}")
    except (OSError, subprocess.SubprocessError) as exc:
        c.uyar(f"{GOREV_ADI} silinemedi: {exc}")


# ---------------------------------------------------------------- (4) ~/.claude.json mcpServers
def _mcp_hedefi_mi(girdi: object, hedef: Path) -> bool:
    if not isinstance(girdi, dict):
        return False
    parcalar = [girdi.get("command", "")] + [a for a in girdi.get("args", []) if isinstance(a, str)] \
        if isinstance(girdi.get("args", []), list) else [girdi.get("command", "")]
    return any(isinstance(s, str) and s and _icinde(s, hedef) for s in parcalar)


def _mcp_temizle(veri: dict, hedef: Path) -> list[str]:
    silinen: list[str] = []
    kutular = [("", veri.get("mcpServers"))]
    kutular += [(f"projects[{k}].", v.get("mcpServers")) for k, v in (veri.get("projects") or {}).items()
                if isinstance(v, dict)]
    for onek, kutu in kutular:
        if not isinstance(kutu, dict):
            continue
        for ad in [a for a, g in kutu.items() if a.lower().startswith(MCP_ADI) and _mcp_hedefi_mi(g, hedef)]:
            del kutu[ad]
            silinen.append(f"{onek}mcpServers.{ad}")
    return silinen


def adim_mcp(c: Baglam) -> None:
    dosyalar = [_ev() / ".claude.json"] + [k / ".claude.json" for k in c.hesaplar]
    for d in dosyalar:
        if not d.is_file():
            continue
        gercek = Path(os.path.realpath(d))
        try:
            veri = json.loads(gercek.read_text(encoding="utf-8"))
            if not isinstance(veri, dict):
                raise ValueError("kök nesne değil")
        except (OSError, ValueError) as exc:
            c.uyar(f"{d} okunamadı, dokunulmadı: {exc}")
            continue
        silinen = _mcp_temizle(veri, c.hedef)
        if not silinen:
            continue
        c.eylem(f"MCP girdisi sil ({d}): {', '.join(silinen)}")
        if c.kuru:
            continue
        tmp = gercek.with_name(gercek.name + ".masa-tmp")
        try:
            tmp.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, gercek)
        except OSError as exc:
            c.uyar(f"{d} yazılamadı: {exc}")
            try:
                tmp.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- (4b) skill bağları (U6)
def adim_skills(c: Baglam) -> None:
    """Masa'nın ajan skill klasörlerine koyduğu junction/kopyaları kaldırır; hedef içeriği ve kullanıcı skill'leri kalır."""
    ekledi = False
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        ekledi = True
        import skill_bagla
    except ImportError as exc:
        c.uyar(f"skill_bagla yok, skill bağları atlandı: {exc}")
        return
    finally:
        if ekledi:
            sys.path.pop(0)
    try:
        silinen = skill_bagla.kaldir_tum(c.hedef, _ev(), kuru=c.kuru)
    except Exception as exc:  # noqa: BLE001 - skill temizliği kaldırmayı durdurmamalı
        c.uyar(f"skill bağları kaldırılamadı: {exc}")
        return
    for y in silinen:
        c.eylem(f"skill bağı kaldır: {y}")
    if not silinen:
        c.eylem("skill bağı: Purrdesk'e ait bağ yok")


# ---------------------------------------------------------------- kısayollar
def lnk_hedefi(yol: Path) -> str | None:
    """.lnk dosyasının hedef yolu (MS-SHLLINK LinkInfo; COM/PowerShell yok, pencere açmaz).

    Kesik/bozuk dosyada tüm uzunluk ve ofsetler doğrulanır; döngü yok, okunamazsa None.
    """
    try:
        d = yol.read_bytes()
        n = len(d)
        if n < 0x4C or int.from_bytes(d[:4], "little") != 0x4C:
            return None
        bayrak = int.from_bytes(d[0x14:0x18], "little")
        pos = 0x4C
        if bayrak & 1:  # LinkTargetIDList
            pos += 2 + int.from_bytes(d[pos:pos + 2], "little")
        if not bayrak & 2 or pos + 0x1C > n:  # LinkInfo yok / kesik
            return None
        u32 = lambda o: int.from_bytes(d[pos + o:pos + o + 4], "little")  # noqa: E731
        boyut, baslik = u32(0), u32(4)
        if baslik < 0x1C or boyut < baslik or pos + boyut > n or not u32(8) & 1:
            return None
        if baslik >= 0x24 and baslik > 0x24 + 8:  # bilinmeyen başlık biçimi
            return None
        son_sinir = pos + boyut

        def dize(ofs: int, unicode: bool) -> str:
            if not ofs:
                return ""
            bas = pos + ofs
            if ofs < baslik or bas >= son_sinir:
                raise ValueError("ofset aralık dışı")
            if unicode:
                for k in range(bas, son_sinir - 1, 2):
                    if d[k:k + 2] == b"\x00\x00":
                        return d[bas:k].decode("utf-16-le")
                raise ValueError("dize sonlanmıyor")
            k = d.find(b"\x00", bas, son_sinir)
            if k < 0:
                raise ValueError("dize sonlanmıyor")
            return d[bas:k].decode("mbcs", errors="replace")

        if baslik >= 0x24:
            return dize(u32(28), True) + dize(u32(32), True)
        return dize(u32(16), False) + dize(u32(24), False)
    except (OSError, ValueError, IndexError, UnicodeError):
        return None


def adim_kisayol(c: Baglam) -> None:
    ev = _ev()
    appdata = Path(os.environ.get("APPDATA") or ev / "AppData" / "Roaming")
    klasorler = (ev / "Desktop", appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    for lnk in (k / ad for k in klasorler for ad in KISAYOL_ADLARI):
        if lnk.is_file():
            hedefi = lnk_hedefi(lnk)
            if not hedefi or not _metin_hedefte_mi(hedefi, c.hedef):
                c.eylem(f"kısayol bu kurulumu göstermiyor; dokunulmadı: {lnk} -> {hedefi}")
                continue
            c.eylem(f"kısayol sil: {lnk}")
            if not c.kuru:
                try:
                    lnk.unlink()
                except OSError as exc:
                    c.uyar(f"{lnk} silinemedi: {exc}")


# ---------------------------------------------------------------- (5) dosyalar
def _yeniden_baslatta_sil(yol: str) -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.kernel32.MoveFileExW(yol, None, MOVEFILE_DELAY_UNTIL_REBOOT))
    except (OSError, AttributeError):
        return False


def _sil_dosya(c: Baglam, yol: str, silici: Callable[[str], None]) -> None:
    try:
        silici(yol)
        return
    except FileNotFoundError:
        return
    except PermissionError:
        try:
            os.chmod(yol, stat.S_IWRITE)
            silici(yol)
            return
        except OSError:
            pass
    except OSError:
        pass
    if _yeniden_baslatta_sil(yol):
        c.yeniden_baslat.append(yol)
    else:
        c.uyar(f"silinemedi: {yol}")


def agac_sil(c: Baglam, yol: str) -> None:
    """Junction/symlink izlemeden siler; bağın kendisi kalkar. Kilitli → yeniden başlatmada silinecekler."""
    if any(_icinde(yol, k) for k in c.korunan):
        c.yaz(f"korunuyor (vault/code): {yol}")
        return
    if _bag_mi(yol):
        def _bag(p: str) -> None:
            try:
                os.rmdir(p)
            except OSError:
                os.unlink(p)
        _sil_dosya(c, yol, _bag)
        return
    if os.path.isdir(yol):
        try:
            with os.scandir(yol) as it:
                ad_listesi = [e.path for e in it]
        except OSError as exc:
            c.uyar(f"okunamadı: {yol}: {exc}")
            return
        for alt in ad_listesi:
            agac_sil(c, alt)
        if not any(_icinde(k, yol) for k in c.korunan):  # içinde korunan klasör varsa bu dizin kalır
            _sil_dosya(c, yol, os.rmdir)
    else:
        _sil_dosya(c, yol, os.unlink)


def _pycache_bul(kok: Path, korunan: list[str]) -> list[str]:
    """Hedef altındaki __pycache__ klasörleri (bağ ve korunan klasörler izlenmez)."""
    out: list[str] = []
    for dizin, altlar, _ in os.walk(kok, followlinks=False):
        altlar[:] = [a for a in altlar if not _bag_mi(os.path.join(dizin, a))
                     and not any(_icinde(os.path.join(dizin, a), k) for k in korunan)]
        out += [os.path.join(dizin, a) for a in altlar if a == "__pycache__"]
    return out


VENV_ISARETI = ".masa-venv"  # kurulum_adim.VENV_ISARETI ile aynı: Masa'nın kendi oluşturduğu .venv'in içindeki işaret


def _masa_venv_mi(venv: Path, hedef: Path) -> bool:
    """Kesin kanıt: `.venv/.masa-venv` işareti ya da pyvenv.cfg `home`'unun kurulumun gömülü runtime/python klasörü olması."""
    if (venv / VENV_ISARETI).is_file() and not _bag_mi(venv / VENV_ISARETI):
        return True
    try:
        for satir in (venv / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace").splitlines():
            anahtar, _, deger = satir.partition("=")
            if anahtar.strip().lower() == "home" and deger.strip():
                return os.path.normcase(os.path.realpath(deger.strip())) == os.path.normcase(
                    os.path.realpath(hedef / "runtime" / "python"))
    except OSError:
        pass
    return False


def _venv_sil(c: Baglam) -> None:
    """Yalnız Masa'nın kurduğu `.venv` kökünü siler (işaret dosyası ya da gömülü runtime'a bağlı `home`); kullanıcının
    kendi `.venv`'i (yalnız pyvenv.cfg olan) korunur ve raporlanır. Bağ/junction asla izlenmez."""
    venv = c.hedef / ".venv"
    if not os.path.lexists(venv):
        return
    if _bag_mi(venv) or not venv.is_dir() or not (venv / "pyvenv.cfg").is_file():
        c.eylem(f"korunuyor (Purrdesk'in oluşturduğu .venv değil: pyvenv.cfg yok ya da bağ): {venv}")
        return
    if not _masa_venv_mi(venv, c.hedef):
        c.uyar(f"korunuyor (kullanıcının kendi .venv'i: Purrdesk işareti yok, home gömülü runtime'a bağlı değil): {venv}")
        return
    c.eylem(f"sil (.venv): {venv}")
    if not c.kuru:
        agac_sil(c, str(venv))


# guncelle_sistem.TUREV_YEDEK_RE ile aynı: eski güncelleyicinin yeniden üretilmiş .pyc'lerden bıraktığı yedekler
TUREV_YEDEK_RE = re.compile(r"\.py[co]\.kullanici_\d{8}T\d{6}Z_[0-9a-f]{8}(?:_\d+)?\.yedek$", re.IGNORECASE)


def _turev_sil(c: Baglam, kok: Path) -> None:
    """Uygulamanın ürettiği türev dosyaları (*.pyc, *.pyo ve güncelleyicinin bunlardan aldığı yedekler) siler; boşalan __pycache__ klasörünü boş-dizin adımı kaldırır.

    Manifest dışı başka her dosya (kullanıcının koyduğu) yerinde kalır; bağlar izlenmez.
    """
    turev = (".pyc", ".pyo")
    for cur, altlar, adlar in os.walk(kok, followlinks=False):
        altlar[:] = [a for a in altlar if not _bag_mi(os.path.join(cur, a))
                     and not any(_icinde(os.path.join(cur, a), k) for k in c.korunan)]
        for ad in adlar:
            if ad.casefold().endswith(turev) or TUREV_YEDEK_RE.search(ad):
                yol = os.path.join(cur, ad)
                if _bag_mi(yol):
                    continue
                c.eylem(f"sil (türev): {yol}")
                if not c.kuru:
                    _sil_dosya(c, yol, os.unlink)


def _adim_dosyalar_manifest(c: Baglam, manifest_yolu: Path) -> None:
    """U2: yalnız manifest.json'daki dosyaları siler; kullanıcı dosyalarına dokunmaz; boş yönetilen dizinleri kaldırır."""
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import manifest as mf

    hedef = c.hedef
    try:
        m = mf.manifest_oku(manifest_yolu)
    except mf.ManifestHatasi as exc:
        c.uyar(f"manifest.json geçersiz, dosya silme atlandı (fail-closed): {exc}")
        return

    for k in c.kokler.values():
        if _icinde(k, hedef):
            c.eylem(f"korunuyor (kurulum klasörü içinde, silinmez): {k}")

    for rel in sorted(m["files"], key=lambda x: (mf.yol_anahtari(x), x)):
        try:
            yol = mf.hedef_yol_coz(hedef, rel)
        except mf.ManifestHatasi as exc:
            c.uyar(f"manifest yolu reddedildi: {rel} ({exc})")
            continue
        if any(_icinde(yol, k) for k in c.korunan):
            c.yaz(f"korunuyor (vault/code): {yol}")
            continue
        if not os.path.lexists(yol):
            continue
        c.eylem(f"sil{' (bağ: yalnız bağ kalkar)' if _bag_mi(yol) else ''}: {yol}")
        if not c.kuru:
            if _bag_mi(yol):
                def _bag(p: str) -> None:
                    try:
                        os.rmdir(p)
                    except OSError:
                        os.unlink(p)
                _sil_dosya(c, str(yol), _bag)
            else:
                _sil_dosya(c, str(yol), os.unlink)

    _venv_sil(c)

    # Yönetilen dizinler alttan üste taranır; yalnız tamamen boşsa rmdir ile silinir (kullanıcı dosyası varsa kalır)
    for ad in m.get("managed_directories", mf.VARSAYILAN_YONETILEN):
        kok = hedef / ad
        if not kok.is_dir() or _bag_mi(kok):
            continue
        if any(_icinde(kok, k) for k in c.korunan):
            continue
        _turev_sil(c, kok)
        dizinler: list[str] = []
        for cur, altlar, _ in os.walk(kok, followlinks=False):
            # Windows'ta os.walk junction'ı dizin sayıp izleyebilir: bağları ağaçtan çıkar
            altlar[:] = [a for a in altlar if not _bag_mi(os.path.join(cur, a))]
            dizinler.append(cur)
        for cur in reversed(dizinler):  # alttan üste
            if _bag_mi(cur) or any(_icinde(cur, k) or _icinde(k, cur) for k in c.korunan):
                continue
            try:
                if not any(os.scandir(cur)):
                    c.eylem(f"sil (boş dizin): {cur}")
                    if not c.kuru:
                        _sil_dosya(c, cur, os.rmdir)
                elif os.path.normcase(cur) == os.path.normcase(str(kok)):
                    c.eylem(f"korunuyor (manifest dışı kullanıcı dosyası var): {cur}")
            except OSError:
                pass

    if c.veri_sil:
        data_yol = hedef / "data"
        if os.path.lexists(data_yol):
            c.eylem(f"sil{' (bağ: yalnız bağ kalkar)' if _bag_mi(data_yol) else ''}: {data_yol}")
            if not c.kuru:
                agac_sil(c, str(data_yol))
        yerel_ayar = hedef / "masa.local.toml"
        if yerel_ayar.is_file() or _bag_mi(yerel_ayar):
            c.eylem(f"sil: {yerel_ayar}")
            if not c.kuru:
                _sil_dosya(c, str(yerel_ayar), os.unlink)
    else:
        if (hedef / "data").exists():
            c.eylem(f"korunuyor (--veri-sil yok): {hedef / 'data'}")
        if (hedef / "masa.local.toml").exists():
            c.eylem(f"korunuyor (--veri-sil yok): {hedef / 'masa.local.toml'}")

    son_list = (mf.MANIFEST_DOSYASI, ISARET)
    if c.kuru:
        c.eylem(f"sil (en son): {', '.join(son_list)}")
    elif not c.uyari and not c.yeniden_baslat:
        for ad in son_list:
            if (hedef / ad).is_file():
                _sil_dosya(c, str(hedef / ad), os.unlink)


def adim_dosyalar(c: Baglam) -> None:
    hedef = c.hedef
    manifest_yolu = hedef / "manifest.json"
    if manifest_yolu.is_file():
        _adim_dosyalar_manifest(c, manifest_yolu)
        return
    liste: list[str] = []
    if c.veri_sil:
        liste.append("data")
    liste += [d for d in SIL_DIZIN]
    for k in c.kokler.values():
        if _icinde(k, hedef):
            c.eylem(f"korunuyor (kurulum klasörü içinde, silinmez): {k}")
    for ad in liste:
        yol = hedef / ad
        if os.path.lexists(yol):
            c.eylem(f"sil{' (bağ: yalnız bağ kalkar)' if _bag_mi(yol) else ''}: {yol}")
            if not c.kuru:
                agac_sil(c, str(yol))
    for ad in SIL_DOSYA:
        yol = hedef / ad
        if yol.is_file() or _bag_mi(yol):
            c.eylem(f"sil: {yol}")
            if not c.kuru:
                _sil_dosya(c, str(yol), os.unlink)
    if not c.veri_sil and (hedef / "data").exists():
        c.eylem(f"korunuyor (--veri-sil yok): {hedef / 'data'}")
    for pc in _pycache_bul(hedef, c.korunan):
        if os.path.exists(pc):
            c.eylem(f"sil: {pc}")
            if not c.kuru:
                agac_sil(c, pc)
    if c.kuru:
        c.eylem(f"sil (en son): {', '.join(SON_DOSYA)}")
    elif not c.uyari and not c.yeniden_baslat:
        for ad in SON_DOSYA:
            if (hedef / ad).is_file():
                _sil_dosya(c, str(hedef / ad), os.unlink)


# ---------------------------------------------------------------- özet
def elle_listesi(c: Baglam) -> None:
    kokler = c.kokler
    c.yaz("", onem=False)
    c.yaz("Elle silebilirsin (otomatik SİLİNMEZ):", onem=True)
    c.yaz(f"  vault klasörü : {kokler['vault_root']}", onem=True)
    c.yaz(f"  kod klasörü   : {kokler['code_root']}", onem=True)
    for k in c.hesaplar:
        if k.name.lower().startswith(".claude-") and k.exists():
            c.yaz(f"  hesap klasörü : {k} (giriş bilgisi içerir; içindeki bağlar ~/.claude'a gider)", onem=True)
    if not c.veri_sil and (c.hedef / "data").exists():
        c.yaz(f"  veri          : {c.hedef / 'data'}", onem=True)


def calistir(hedef: Path, *, kuru: bool = False, sessiz: bool = False, veri_sil: bool = False) -> int:
    hedef = Path(os.path.abspath(hedef))
    try:
        guvenlik(hedef)
    except Reddedildi as exc:
        print(f"REDDEDİLDİ: {exc}", file=sys.stderr, flush=True)
        return 2
    c = Baglam(hedef, kuru, sessiz, veri_sil)
    if bozuk := _okunamayan_ayarlar(hedef):
        c.uyar(f"{', '.join(bozuk)} okunamadı: kayıtlı vault/kod klasörü ve ek hesaplar bilinmiyor"
               + ("; veriler (data/) silinmedi" if veri_sil else ""))
        c.veri_sil = False
    for adim in (adim_surecler, adim_hooklar, adim_talimatlar, adim_yalitim, adim_gorev, adim_mcp, adim_skills, adim_kisayol,
                 adim_dosyalar):
        try:
            adim(c)
        except Exception as exc:  # bir adım patlasa da kalanlar (hook, görev, bağlar) temizlenir
            c.uyar(f"{adim.__name__} tamamlanamadı: {type(exc).__name__}: {exc}")
    if c.yeniden_baslat:
        c.uyar(f"{len(c.yeniden_baslat)} kilitli öğe bilgisayar yeniden başlatılınca silinecek")
    elle_listesi(c)
    c.yaz("Kaldırma " + ("denemesi (kuru) bitti." if kuru else "bitti."), onem=False)
    if not kuru:
        try:
            Path(tempfile.gettempdir(), "masa-kaldir.log").write_text("\n".join(c.satirlar) + "\n", encoding="utf-8")
        except OSError:
            pass
    return 3 if c.uyari else 0


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="Masa kaldırma aracı (çıkış kodları: 0 tamam, 1 hata, 2 kilit reddi, 3 uyarılı)")
    ap.add_argument("--hedef", type=Path, required=True, help="kurulum klasörü (.masa-kurulum işaretli)")
    ap.add_argument("--kuru", action="store_true", help="yalnız ne yapılacağını listele, hiçbir şeyi değiştirme")
    ap.add_argument("--sessiz", action="store_true", help="yalnız uyarı/hata ve 'elle silebilirsin' listesini yaz")
    ap.add_argument("--veri-sil", action="store_true", help="data/ (veritabanı, günlükler) de silinsin")
    a = ap.parse_args(argv)
    return calistir(a.hedef, kuru=a.kuru, sessiz=a.sessiz, veri_sil=a.veri_sil)


if __name__ == "__main__":
    raise SystemExit(main())
