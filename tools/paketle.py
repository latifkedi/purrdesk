"""Masa paylaşılabilir kurulum paketi üreticisi (P18).

Dağıtım klasörü + zip üretir, kullanıcıya özgü yolları/bilgileri dışlar ve
üretilen paketi yasaklı desenlere (e-posta, kişisel ad/vault, token) karşı tarar.

Kullanım:
    python tools/paketle.py
    python tools/paketle.py --exe yol\\masa.exe --cikti dist\\masa-kurulum
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import iz_kapisi  # noqa: E402

HARIC_KLASORLER = frozenset({
    "data",
    ".venv",
    "node_modules",
    ".git",
    "legacy",
    ".omc",
    ".claude",
    "__pycache__",
    ".pytest_cache",
    "tests",
})
HARIC_DOSYALAR = frozenset({"masa.local.toml"})
# Veritabanı ve yedekleri (notlar, ayarlar = kişisel veri) hangi klasörde olursa olsun pakete girmez.
HARIC_UZANTILAR = frozenset({".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".bak",
                             ".masakasa", ".yedek", ".dpapi"})  # W2-H: kasa ve yedeği

YASAKLI_DESENLER: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("e-posta adresi", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("API anahtarı benzeri (sk-)", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("GitHub token benzeri", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("Google API anahtarı benzeri", re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b")),
    ("Slack token benzeri", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("özel anahtar başlığı", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

TEMIZ_MASA_TOML = """\
# Masa ayarları. Makineye özgü yollar kurulum sırasında masa.local.toml dosyasına yazılır.

[paths]
vault_root = "vault"
code_root = "code"
data_dir = "data"

[daemon]
host = "127.0.0.1"
# port yazılmaz: her Windows kullanıcısına kendi portu otomatik verilir (gerçek port data/runtime/daemon.json'da).
# Sabitlemek için masa.local.toml'a [daemon] port = N yazılabilir (doluysa yine kullanıcı portuna geçilir).

[terminal]
# Aynı anda en çok terminal. Aşılırsa limit_reached döner.
max_terminals = 16
# Çıkmış terminallerin listede tutulma sayısı.
max_exited = 8

[seal]
# P27 "Mühürle ve kapat": terminale yazılan devir istemi (tek satır) ve ajanın bitirmesi için süre (sn, 10-3600).
prompt = "Devir notunu güncelle ve bitince tek satır MÜHÜRLENDİ yaz."
timeout_s = 300

[profiles.pwsh]
command = "pwsh"
args = ["-NoLogo"]

[profiles.claude]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "claude"]

[profiles.claude-devam]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "claude -c"]

# P26: limit dolunca başka hesapta sürdürme. Daemon oturum dosyasını hedef hesaba kopyalayıp MASA_RESUME_ID verir;
# kopyalanamazsa MASA_FIRST_PROMPT (sabit devir mesajı) ile yeni oturum açılır.
[profiles.claude-surdur]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_RESUME_ID) { claude --resume $env:MASA_RESUME_ID } elseif ($env:MASA_FIRST_PROMPT) { $cl = Get-Command claude.exe -ErrorAction SilentlyContinue; if (-not $cl) { $cl = Get-Command claude.ps1 -ErrorAction SilentlyContinue }; $s = '--'; if ($cl) { & $cl.Source $s $env:MASA_FIRST_PROMPT } else { Write-Error 'Claude exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { claude -c }"]

# P34: başlatma şablonları için: MASA_FIRST_PROMPT varsa ilk mesaj olarak verilir, yoksa düz yeni oturum.
# Güvenli argüman geçişi: .cmd/.bat shim kullanılmaz (yalnız claude.exe/ps1); `--` istemi bayrak/alt-komut saymaktan korur.
[profiles.claude-ilk]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_FIRST_PROMPT) { $cl = Get-Command claude.exe -ErrorAction SilentlyContinue; if (-not $cl) { $cl = Get-Command claude.ps1 -ErrorAction SilentlyContinue }; $s = '--'; if ($cl) { & $cl.Source $s $env:MASA_FIRST_PROMPT } else { Write-Error 'Claude exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { claude }"]
requires = "claude"

# Dosya düzenlemeyi sormadan yapan oturum (`--permission-mode acceptEdits`): penceresiz ajan rutini soru soramadığı için
# düz profille hiçbir dosyayı değiştiremez. Klasör içinde silme ve taşımayı (rm, mv) da kapsar; öteki komutlara izin vermez.
[profiles.claude-duzenle-ilk]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_FIRST_PROMPT) { $cl = Get-Command claude.exe -ErrorAction SilentlyContinue; if (-not $cl) { $cl = Get-Command claude.ps1 -ErrorAction SilentlyContinue }; $s = '--'; if ($cl) { & $cl.Source --permission-mode acceptEdits $s $env:MASA_FIRST_PROMPT } else { Write-Error 'Claude exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { claude --permission-mode acceptEdits }"]
requires = "claude"

# 0.5.0 rol profili: plan modu (salt-okunur). Bayrak `claude --help` ile doğrulandı: --permission-mode plan.
# İlk mesaj MASA_FIRST_PROMPT'tan gelir; .cmd shim reddedilir, `--` sonrası bayrak/alt-komut olamaz.
[profiles.claude-plan-ilk]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_FIRST_PROMPT) { $cl = Get-Command claude.exe -ErrorAction SilentlyContinue; if (-not $cl) { $cl = Get-Command claude.ps1 -ErrorAction SilentlyContinue }; $s = '--'; if ($cl) { & $cl.Source --permission-mode plan $s $env:MASA_FIRST_PROMPT } else { Write-Error 'Claude exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { claude --permission-mode plan }"]
requires = "claude"

# 0.5.0: plan modundaki Claude oturumunu sürdürür (limit/hesap geçişi ve geri yükleme plan modunu kaybetmez).
[profiles.claude-plan-surdur]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_RESUME_ID) { claude --permission-mode plan --resume $env:MASA_RESUME_ID } elseif ($env:MASA_FIRST_PROMPT) { $cl = Get-Command claude.exe -ErrorAction SilentlyContinue; if (-not $cl) { $cl = Get-Command claude.ps1 -ErrorAction SilentlyContinue }; $s = '--'; if ($cl) { & $cl.Source --permission-mode plan $s $env:MASA_FIRST_PROMPT } else { Write-Error 'Claude exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { claude --permission-mode plan }"]
requires = "claude"

[profiles.agy]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "agy"]

# 0.5.0 rol profili: plan modu. Bayraklar `agy --help` ile doğrulandı: --mode plan; ilk mesaj --prompt-interactive.
# .cmd/.bat shim kullanılmaz (yalnız agy.exe/ps1); çift tırnak daemon tarafından reddedilir.
[profiles.agy-plan-ilk]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_FIRST_PROMPT) { $ag = Get-Command agy.exe -ErrorAction SilentlyContinue; if (-not $ag) { $ag = Get-Command agy.ps1 -ErrorAction SilentlyContinue }; if ($ag) { & $ag.Source --mode plan --prompt-interactive $env:MASA_FIRST_PROMPT } else { Write-Error 'Antigravity exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { agy --mode plan }"]
requires = "agy"

# Codex: hesabın CODEX_HOME'u hesap ortamından gelir. `requires` PATH'te yoksa arayüzde düğme pasif.
[profiles.codex]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "codex"]
requires = "codex"

# Geçmiş Codex oturumunu sürdürür. Kimlik daemon'da doğrulanmış UUID'dir (codex çoğu kurulumda .cmd shim'idir).
[profiles.codex-surdur]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_RESUME_ID) { codex resume $env:MASA_RESUME_ID } else { codex }"]
requires = "codex"

[profiles.codex-giris]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "codex login"]
requires = "codex"

# OpenCode CLI: hesabın XDG_* değişkenleri hesap ortamından gelir. `requires` PATH'te yoksa arayüzde düğme pasif.
[profiles.opencode]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "opencode --standalone"]
requires = "opencode"

[profiles.opencode-giris]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "opencode auth login --standalone"]
requires = "opencode"

# P34: başlatma şablonları için: MASA_FIRST_PROMPT varsa ilk mesaj olarak verilir, yoksa düz yeni oturum.
# Güvenli argüman geçişi (B2): .cmd shim'i cmd.exe'den geçtiği için kullanılmaz; yalnız opencode.exe ya da opencode.ps1.
[profiles.opencode-ilk]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "if ($env:MASA_FIRST_PROMPT) { $oc = Get-Command opencode.exe -ErrorAction SilentlyContinue; if (-not $oc) { $oc = Get-Command opencode.ps1 -ErrorAction SilentlyContinue }; if ($oc) { & $oc.Source --standalone --prompt $env:MASA_FIRST_PROMPT } else { Write-Error 'OpenCode exe/ps1 bulunamadi; batch shim kullanilmaz' } } else { opencode --standalone }"]
requires = "opencode"

# İsteğe bağlı profil ortam değişkenleri (%USERPROFILE% ve ~ desteklenir):
# [profiles.claude.env]
# CLAUDE_CONFIG_DIR = "%USERPROFILE%\\.claude"

# Çoklu AI hesapları makineye özgüdür; masa.local.toml içinde tanımlanır (bkz. masa.local.toml.ornek).
# [[accounts]]
# id = "claude-ana"
# label = "Ana"
# tool = "claude"
# order = 1
#
# [[accounts]]
# id = "claude-hesap2"
# label = "Hesap 2"
# tool = "claude"
# order = 2
# [accounts.env]
# CLAUDE_CONFIG_DIR = "%USERPROFILE%\\.claude-hesap2"

# P34: başlatma şablonları (hazır). Kendi şablonların arayüzden eklenir (Yeni menüsü > Şablonlar).
# where = "project": seçili projenin klasöründe · "chief": şef klasöründe. Yer tutucular: {proje} {klasor} {yonetim}.
# Not: masa.local.toml'a [[templates]] yazarsan bu listenin yerine geçer (TOML dizileri birleşmez).
[[templates]]
id = "sef-ac"
label = "Bu projede şef aç"
label_en = "Open chief in this project"
profile = "claude-ilk"
where = "project"
prompt = "Bu oturumda {proje} projesinin şefisin. Önce {yonetim}/CLAUDE.md dosyasını oku ve şef kurallarına uy: işi böl, alt ajanlara dağıt, projenin kodunu kendin düzenleme. Sonra projenin devir notunu oku ve bana durumu kısaca söyle."
prompt_en = "In this session you are the chief for the {proje} project. First read {yonetim}/CLAUDE.md and follow the chief rules: split the work, delegate to subagents, and do not edit the project's code yourself. Then read the project's handoff note and briefly tell me the status."

[[templates]]
id = "temiz-oturum"
label = "Temiz oturum başlat"
label_en = "Start a clean session"
profile = "claude-ilk"
where = "project"
prompt = "/start-project-session"
prompt_en = "/start-project-session"

# 0.5.0 rol şablonları: role = plan (salt-okunur plan modu) | incele (plan modunda inceleme) | uygula (değişiklik).
[[templates]]
id = "projeyi-planla"
label = "Projeyi planla (salt-okunur)"
label_en = "Plan the project (read-only)"
profile = "claude-plan-ilk"
where = "project"
role = "plan"
prompt = "Yalnızca oku ve planla: {proje} projesinin yapısını, açık işlerini ve risklerini incele; hiçbir dosyayı değiştirme ve komut çalıştırma. Uygulanabilir bir adım listesi ve gerekçelerini yaz, sonunda onay bekle."
prompt_en = "Read and plan only: review the structure, open tasks and risks of the {proje} project; do not change any files or run commands. Write a practical step list with reasons, then wait for approval."

[[templates]]
id = "projeyi-incele"
label = "Projeyi incele (plan modu)"
label_en = "Review the project (plan mode)"
profile = "agy-plan-ilk"
where = "project"
role = "incele"
prompt = "{proje} projesini plan modunda incele: önce devir notunu ve klasör yapısını oku, kodda riskli noktaları ve eksik testleri çıkar. Hiçbir dosyayı değiştirme; bulgularını önem sırasına göre kısaca yaz."
prompt_en = "Review the {proje} project in plan mode: first read the handoff note and folder structure, then list risky spots and missing tests in the code. Do not change any files; write your findings briefly in order of importance."

[[templates]]
id = "plani-uygula"
label = "Uygula (onaylı plan)"
label_en = "Apply (approved plan)"
profile = "claude-ilk"
where = "project"
role = "uygula"
prompt = "Onayladığım planı {proje} projesinde uygula: değişiklikleri yap, ilgili testleri çalıştır ve sonucu kısaca özetle. Ortada onaylanmış bir plan yoksa hiçbir dosyayı değiştirme; önce plan iste ve onay bekle."
prompt_en = "Apply the plan I approved in the {proje} project: make the changes, run the relevant tests and briefly summarize the result. If there is no approved plan, do not change any files; ask for a plan first and wait for approval."
"""


class PaketlemeHatasi(RuntimeError):
    """Paketleme veya güvenlik taraması başarısız olduğunda fırlatılır."""


def _maskele(deger: str) -> str:
    if len(deger) <= 6:
        return "***"
    return f"{deger[:3]}***{deger[-2:]}"


# W2-H denetim 1 D5: kasanın yan dosyaları (yarım kalmış atomik yazım .tmp'leri, kilit, sayaç, nesil, pano işareti)
KASA_YAN_DOSYALAR = frozenset({"kasa.kilit", "kasa.nesil", "kasa.pano", "kasa.denemeler"})


def _kasa_yan_dosyasi(name: str) -> bool:
    ad = name.casefold()
    return ".masakasa" in ad or ad in KASA_YAN_DOSYALAR or ad.startswith(".kasa.")


def _haric_mi(rel_parts: tuple[str, ...], name: str, suffix: str) -> bool:
    if name in HARIC_DOSYALAR or suffix.lower() in HARIC_UZANTILAR or _kasa_yan_dosyasi(name):
        return True
    return any(part in HARIC_KLASORLER for part in rel_parts)


def _agac_kopyala(kaynak: Path, hedef: Path) -> None:
    """Haric tutulan klasor/dosyaları atlayarak dizin ağacını kopyalar."""
    if not kaynak.is_dir():
        return
    for dosya in kaynak.rglob("*"):
        if not dosya.is_file():
            continue
        rel = dosya.relative_to(kaynak)
        if _haric_mi(rel.parts, dosya.name, dosya.suffix):
            continue
        hedef_dosya = hedef / rel
        hedef_dosya.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dosya, hedef_dosya)


def tara_yasakli_icerik(kok: Path) -> list[str]:
    """Dizin altındaki tüm metin dosyalarını yasaklı desenlere karşı tarar."""
    ihlaller: list[str] = []
    for dosya in sorted(kok.rglob("*")):
        if not dosya.is_file():
            continue
        try:
            ham = dosya.read_bytes()
        except OSError as exc:
            ihlaller.append(f"{dosya.relative_to(kok)}: okunamadı ({exc})")
            continue
        if b"\x00" in ham[:8192]:
            continue  # ikili dosya (masa.exe, ikon vb.)
        try:
            metin = ham.decode("utf-8")
        except UnicodeDecodeError:
            continue
        rel = dosya.relative_to(kok).as_posix()
        for satir_no, satir in enumerate(metin.splitlines(), 1):
            for ad, desen in YASAKLI_DESENLER:
                eslesme = desen.search(satir)
                if eslesme:
                    ihlaller.append(
                        f"{rel}:{satir_no} [{ad}] -> {_maskele(eslesme.group(0))}"
                    )
    return ihlaller


def _zip_olustur(kaynak_dir: Path, zip_yolu: Path) -> None:
    zip_yolu.parent.mkdir(parents=True, exist_ok=True)
    kok_ad = kaynak_dir.name
    with zipfile.ZipFile(zip_yolu, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dosya in sorted(kaynak_dir.rglob("*")):
            if dosya.is_file():
                arcname = Path(kok_ad) / dosya.relative_to(kaynak_dir)
                zf.write(dosya, arcname.as_posix())


def paketle(
    root: Path | None = None,
    cikti_dir: Path | None = None,
    zip_yolu: Path | None = None,
    exe_yolu: Path | None = None,
    kimlik: iz_kapisi.Kimlik | None = None,
) -> tuple[Path, Path]:
    """Dağıtım klasörü ve zip paketi üretir; yasaklı içerik bulursa hata verir."""
    depo = (root or ROOT_DIR).resolve()
    try:
        kimlik = kimlik if kimlik is not None else iz_kapisi.kimlik_yukle(depo)
    except iz_kapisi.KimlikHatasi as exc:
        raise PaketlemeHatasi(f"Iz kapisi kimligi yuklenemedi, paketleme durdu: {exc}") from exc
    exe = (exe_yolu or (depo / "shell" / "src-tauri" / "target" / "release" / "masa.exe")).resolve()
    if not exe.is_file():
        raise PaketlemeHatasi(
            f"masa.exe bulunamadı: {exe}\n"
            "Önce Tauri release derlemesini alın (cd shell && npm run tauri build) "
            "veya --exe ile masa.exe yolunu verin."
        )

    hedef_dir = (cikti_dir or (depo / "dist" / "masa-kurulum")).resolve()
    hedef_zip = (zip_yolu or (depo / "dist" / "masa-kurulum.zip")).resolve()

    if hedef_dir.exists():
        shutil.rmtree(hedef_dir)
    hedef_dir.mkdir(parents=True, exist_ok=True)

    # 1. masa.exe
    shutil.copy2(exe, hedef_dir / "masa.exe")

    # 2. daemon/ (yalnız kaynak + pyproject.toml; tests ve önbellek hariç)
    daemon_src = depo / "daemon" / "src"
    pyproject = depo / "daemon" / "pyproject.toml"
    if not daemon_src.is_dir() or not pyproject.is_file():
        raise PaketlemeHatasi(f"daemon kaynağı eksik: {depo / 'daemon'}")
    (hedef_dir / "daemon").mkdir(parents=True, exist_ok=True)
    shutil.copy2(pyproject, hedef_dir / "daemon" / "pyproject.toml")
    _agac_kopyala(daemon_src, hedef_dir / "daemon" / "src")

    # 3. migrations/ ve isteğe bağlı protocol/
    migrations_dir = depo / "migrations"
    if not migrations_dir.is_dir():
        raise PaketlemeHatasi(f"migrations klasörü bulunamadı: {migrations_dir}")
    _agac_kopyala(migrations_dir, hedef_dir / "migrations")

    # Yalnız şema (çalışma zamanı); fixtures/ test verisidir ve kişisel yollar içerir.
    schema_dir = depo / "protocol" / "schema"
    if schema_dir.is_dir():
        _agac_kopyala(schema_dir, hedef_dir / "protocol" / "schema")

    # 4. tools/masa_hook.py
    hook_src = depo / "tools" / "masa_hook.py"
    if hook_src.is_file():
        (hedef_dir / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(hook_src, hedef_dir / "tools" / "masa_hook.py")

    # 4b. F3-1 çalışma anı dosyaları: panels/ (toplayıcı panelleri) + Günlük Bakış kaynağı.
    # masa_collectors paketi daemon/src altında olduğundan 2. adımla gelir.
    # 0.7.0-A sadeleştirme panels/ kaldırdı; eski ağaçlarda varsa kopyala.
    panels_dir = depo / "panels"
    if panels_dir.is_dir():
        _agac_kopyala(panels_dir, hedef_dir / "panels")
    brief_src = depo / "tools" / "daily_brief.py"
    if not brief_src.is_file():
        raise PaketlemeHatasi(f"tools/daily_brief.py bulunamadı: {brief_src}")
    (hedef_dir / "tools").mkdir(parents=True, exist_ok=True)
    shutil.copy2(brief_src, hedef_dir / "tools" / "daily_brief.py")
    # Varsa (P33) Claude Code durum satırı köprüsü; kaldir.cmd bunu koşullu geri alır.
    statusline_src = depo / "tools" / "masa_statusline.py"
    if statusline_src.is_file():
        shutil.copy2(statusline_src, hedef_dir / "tools" / "masa_statusline.py")

    # 5. kurulum/ (tests hariç)
    kurulum_dir = depo / "kurulum"
    if not kurulum_dir.is_dir():
        raise PaketlemeHatasi(f"kurulum klasörü bulunamadı: {kurulum_dir}")
    _agac_kopyala(kurulum_dir, hedef_dir / "kurulum")

    # 6. Temiz masa.toml + kökte kolay başlatıcılar
    (hedef_dir / "masa.toml").write_text(TEMIZ_MASA_TOML, encoding="utf-8")
    benioku = hedef_dir / "kurulum" / "BENIOKU.txt"
    if benioku.is_file():
        shutil.copy2(benioku, hedef_dir / "BENIOKU.txt")
    readme_en = hedef_dir / "kurulum" / "README.en.txt"
    if readme_en.is_file():
        shutil.copy2(readme_en, hedef_dir / "README.en.txt")
    (hedef_dir / "kur.cmd").write_text(
        "@echo off\r\ncall \"%~dp0kurulum\\kur.cmd\" %*\r\n",
        encoding="utf-8",
    )

    # 7. Güvenlik / kişisel veri taraması
    ihlaller = tara_yasakli_icerik(hedef_dir)
    # 7b. U1 kişisel iz kapısı: izin listesi + kimlik/yol/telefon/E-düzeyi/ikili dizge taraması (fail-closed).
    kapi = iz_kapisi.tara(
        [hedef_dir], kimlik=kimlik,
        izin=iz_kapisi.izin_yukle(), istisnalar=iz_kapisi.istisna_yukle(),
    )
    ihlaller += [f"{b.dosya} [{b.desen}] {b.konum} -> {b.deger}" for b in kapi.engelleyici]
    for uyari in kapi.uyarilar:
        sys.stderr.write(f"UYARI: {uyari}\n")
    if ihlaller:
        shutil.rmtree(hedef_dir, ignore_errors=True)
        if hedef_zip.exists():
            hedef_zip.unlink()
        ozet = "\n  - ".join(ihlaller[:15])
        raise PaketlemeHatasi(
            f"Yasaklı içerik tespit edildi ({len(ihlaller)} bulgu), paket iptal edildi:\n  - {ozet}"
        )

    # 8. Zip üret
    _zip_olustur(hedef_dir, hedef_zip)
    zip_kapi = iz_kapisi.tara([hedef_zip], kimlik=kimlik,
                              istisnalar=iz_kapisi.istisna_yukle())
    if zip_kapi.engelleyici:
        shutil.rmtree(hedef_dir, ignore_errors=True)
        hedef_zip.unlink(missing_ok=True)
        ozet = "\n  - ".join(f"{b.dosya} [{b.desen}] {b.konum} -> {b.deger}" for b in zip_kapi.engelleyici[:15])
        raise PaketlemeHatasi(f"Zip iz kapısından geçemedi:\n  - {ozet}")
    return hedef_dir, hedef_zip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa paylaşılabilir kurulum paketi üreticisi")
    ap.add_argument("--root", type=Path, default=ROOT_DIR, help="Masa depo kökü")
    ap.add_argument("--exe", type=Path, default=None, help="masa.exe yolu (varsayılan release çıktısı)")
    ap.add_argument("--cikti", type=Path, default=None, help="Dağıtım klasörü yolu")
    ap.add_argument("--zip", dest="zip_yolu", type=Path, default=None, help="Çıktı zip dosyası yolu")
    args = ap.parse_args(argv)

    try:
        hedef_dir, hedef_zip = paketle(
            root=args.root,
            cikti_dir=args.cikti,
            zip_yolu=args.zip_yolu,
            exe_yolu=args.exe,
        )
    except PaketlemeHatasi as exc:
        sys.stderr.write(f"HATA: {exc}\n")
        return 1

    print(f"Paket hazır:\n  Klasör: {hedef_dir}\n  Zip:    {hedef_zip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
