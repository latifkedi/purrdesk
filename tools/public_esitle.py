"""Public depo kopyasında, temiz dışa aktarımda artık olmayan (kaynakta silinmiş) dosyaları bulur.

YAYIN.md Adım 4'te temiz ağaç public kopyanın üstüne kopyalanır; kopyalama silmez. Bu yüzden özel
depoda silinen dosyalar public'te kalır (0.6.3'te 110 dosya kaldı ve protokol sözleşme testini
kırdı). Bu araç public kopyada git'in izlediği her dosyayı dışa aktarılan ağaçla karşılaştırır:
dışa aktarımda olmayan ve yalnız public'e ait listede de olmayan dosyaları listeler; `--uygula`
ile `git rm` eder. Varsayılan yalnız listeler, hiçbir şeyi silmez.

Kullanım:
  python tools/public_esitle.py --kaynak C:\\Temp\\masa-public --public C:\\kod\\purrdesk [--uygula]

Çıkış: 0 eski dosya yok ya da silindi, 1 eski dosya var (yalnız listelendi), 2 kullanım hatası.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

# Yalnız public depoda yaşayan dosyalar (topluluk dosyaları ve GitHub Pages sitesi).
# Kalıplarda `*` alt klasörleri de kapsar (fnmatch).
PUBLIC_YALNIZ: tuple[str, ...] = (
    ".github/ISSUE_TEMPLATE/*",
    ".github/pull_request_template.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "DEVELOPMENT.md",
    "GELISTIRME.md",
    "SECURITY.md",
    "docs/.nojekyll",
    "docs/adr/README.md",
    "docs/404.html",
    "docs/index.html",
    "docs/favicon.ico",
    "docs/robots.txt",
    "docs/sitemap.xml",
    "docs/assets/*",
    "docs/tr/*",
)

# Public'te bir daha bulunmaması gereken eski dosyalar (0.6.4: eski Türkçe README ve geliştirici notları).
# PUBLIC_YALNIZ kalıbına uysa bile her eşitlemede silinecekler listesine girer.
PUBLIC_KALDIR: tuple[str, ...] = (
    "README.tr.md",
    "docs/gelistirici/*",
)

_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows'ta konsol penceresi açılmasın (test_gizli_surec)


def _izlenen_dosyalar(public: Path) -> list[str]:
    cikti = subprocess.run(
        ["git", "-C", str(public), "ls-files", "-z"],
        check=True, capture_output=True, creationflags=_NOWIN,
    ).stdout
    return [p for p in cikti.decode("utf-8").split("\0") if p]


def public_yalniz_mi(yol: str, kaliplar: tuple[str, ...] = PUBLIC_YALNIZ) -> bool:
    return any(fnmatch.fnmatchcase(yol, k) for k in kaliplar)


def eski_dosyalar(kaynak: Path, public: Path, kaliplar: tuple[str, ...] = PUBLIC_YALNIZ) -> list[str]:
    """public'te izlenen, kaynakta olmayan ve public'e özgü sayılmayan dosyalar (sıralı)."""
    return sorted(
        yol for yol in _izlenen_dosyalar(public)
        if public_yalniz_mi(yol, PUBLIC_KALDIR)
        or (not (kaynak / yol).exists() and not public_yalniz_mi(yol, kaliplar))
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kaynak", required=True, type=Path, help="yayin_hazirla.py --hedef ile üretilen temiz ağaç")
    ap.add_argument("--public", required=True, type=Path, help="public deponun yerel git kopyası")
    ap.add_argument("--uygula", action="store_true", help="listelenen dosyaları git rm ile kaldır")
    ns = ap.parse_args(argv)
    if not ns.kaynak.is_dir() or not (ns.public / ".git").exists():
        print("HATA: --kaynak bir klasör, --public bir git kopyası olmalı", file=sys.stderr)
        return 2
    if ns.kaynak.resolve() == ns.public.resolve():
        print("HATA: --kaynak ile --public aynı klasör olamaz", file=sys.stderr)
        return 2
    eski = eski_dosyalar(ns.kaynak, ns.public)
    if not eski:
        print("Eski dosya yok.")
        return 0
    for yol in eski:
        print(yol)
    if not ns.uygula:
        print(f"{len(eski)} eski dosya bulundu (silinmedi; kaldırmak için --uygula).", file=sys.stderr)
        return 1
    subprocess.run(["git", "-C", str(ns.public), "rm", "-q", "--pathspec-from-file=-"],
                   input="\n".join(eski).encode("utf-8"), check=True, creationflags=_NOWIN)
    print(f"{len(eski)} eski dosya git rm ile kaldırıldı; commit'lemeyi unutmayın.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
