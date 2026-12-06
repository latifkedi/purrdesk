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

[daily_brief]
# İsteğe bağlı özet JSON yolu (kurulumda masa.local.toml ile ayarlanır).
ahbar_path = ""
market_4 = "EUR/TRY"

[profiles.pwsh]
command = "pwsh"
args = ["-NoLogo"]

[profiles.claude]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "claude"]

[profiles.claude-devam]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "claude -c"]

[profiles.agy]
command = "pwsh"
args = ["-NoLogo", "-NoExit", "-Command", "agy"]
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
    panels_dir = depo / "panels"
    if not panels_dir.is_dir():
        raise PaketlemeHatasi(f"panels klasörü bulunamadı: {panels_dir}")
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
