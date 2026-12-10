"""Masa sürüm aracı: depo kökündeki `VERSION` dosyası TEK KAYNAKTIR; kalan kopyalar buradan eşitlenir.

  python tools/surum.py --check                  # tüm kopyalar VERSION ile aynı mı (değilse çıkış 1)
  python tools/surum.py --set 0.3.0              # VERSION + tüm kopyalar
  python tools/surum.py --bump patch|minor|major # VERSION + tüm kopyalar (ön sürümde reddedilir; --set kullanın)

Biçim: semver X.Y.Z veya X.Y.Z-onsurum (örn. 0.2.0-beta.1). Derleme meta verisi (+x) ve geçersiz biçim reddedilir.
Dosya satır sonları (CRLF/LF) ve diğer içerik bayt bayt korunur; yalnız sürüm değeri değişir. Cargo.lock'ta yalnız
`masa-shell` paketi güncellenir. Protokol şema sürümü (protocol_version) AYRIDIR ve burada değişmez; protocol/fixtures
ve e2e sahte `daemon_version` değerleri sabit test verisidir, eşitlenmez.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_SAYI = r"(?:0|[1-9]\d*)"
_ONS = rf"(?:{_SAYI}|\d*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(rf"^({_SAYI})\.({_SAYI})\.({_SAYI})(?:-({_ONS}(?:\.{_ONS})*))?$")

V = r'([^"' + "\\r\\n" + r']*)'
# (göreli yol, desen: grup1 önek, grup2 değer, grup3 sonek). Her desen dosyada tam bir kez (ilk eşleşme) uygulanır.
HEDEFLER: list[tuple[str, str]] = [
    ("shell/src-tauri/tauri.conf.json", rf'^(\s*"version":\s*"){V}(")'),
    ("shell/src-tauri/Cargo.toml", rf'^(version = "){V}(")'),
    ("shell/src-tauri/Cargo.lock", rf'(name = "masa-shell"\r?\nversion = "){V}(")'),
    ("daemon/pyproject.toml", rf'^(version = "){V}(")'),
    ("daemon/src/masa_daemon/__init__.py", rf'^(DAEMON_VERSION = "){V}(")'),
    ("tools/masa_mcp.py", rf'^(SERVER_VERSION = "){V}(")'),
    ("ui/package.json", rf'^(  "version": "){V}(")'),
    ("shell/package.json", rf'^(  "version": "){V}(")'),
    ("ui/package-lock.json", rf'^(  "version": "){V}(")'),
    ("ui/package-lock.json", rf'("packages": \{{\r?\n    "": \{{[^}}]*?"version": "){V}(")'),
]


class SurumHatasi(Exception):
    pass


def gecerli(s: str) -> bool:
    return bool(SEMVER.fullmatch(s))


def ayristir(s: str) -> tuple[int, int, int, str | None]:
    m = SEMVER.fullmatch(s)
    if not m:
        raise SurumHatasi(f"geçersiz sürüm: {s!r} (semver X.Y.Z[-onsurum] beklenir; +meta desteklenmez)")
    return int(m[1]), int(m[2]), int(m[3]), m[4]


def artir(s: str, tur: str) -> str:
    a, b, c, ons = ayristir(s)
    if ons:
        raise SurumHatasi(f"ön sürüm ({s}) otomatik artırılmaz; --set ile açıkça belirleyin")
    if tur == "patch":
        return f"{a}.{b}.{c + 1}"
    if tur == "minor":
        return f"{a}.{b + 1}.0"
    if tur == "major":
        return f"{a + 1}.0.0"
    raise SurumHatasi(f"bilinmeyen artırma türü: {tur!r}")


def oku(root: Path = ROOT) -> str:
    f = root / "VERSION"
    if not f.is_file():
        raise SurumHatasi(f"VERSION dosyası yok: {f}")
    s = f.read_text(encoding="utf-8-sig").strip()  # Not Defteri BOM'u sürümü bozmasın
    ayristir(s)
    return s


NSIS_UST = 65535  # Windows sürüm kaynağı (VIProductVersion) her parçayı 16 bit tutar


def nsis_uygun(s: str) -> None:
    """Kurulum (NSIS) için: ön sürüm etiketi yok ve her parça 0..65535."""
    a, b, c, ons = ayristir(s)
    if ons:
        raise SurumHatasi(f"kurulum (NSIS) ön sürüm etiketi taşıyamaz: {s}; --set ile X.Y.Z yapın")
    if max(a, b, c) > NSIS_UST:
        raise SurumHatasi(f"kurulum (NSIS) sürüm parçası en çok {NSIS_UST} olabilir: {s}")


KILIT_ESKI_S = 600  # bu kadar eski kilit, çökmüş bir süreçten kalmış sayılır


@contextlib.contextmanager
def kilit(root: Path = ROOT):
    """Sürüm oku-artır-yaz adımını tek sürece verir (eşzamanlı iki derleme aynı numarayı almasın)."""
    yol = root / "VERSION.lock"
    try:
        if time.time() - yol.stat().st_mtime > KILIT_ESKI_S:
            yol.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        fd = os.open(yol, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SurumHatasi(f"başka bir sürüm işlemi sürüyor ({yol.name} var); bitince yeniden deneyin") from None
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        yol.unlink(missing_ok=True)


def _metin(p: Path) -> str:
    return p.read_bytes().decode("utf-8")  # newline dönüşümü yok: CRLF korunur


def kopyalar(root: Path = ROOT) -> list[tuple[str, str | None]]:
    """[(yol, değer)]: dosyadaki sürüm (desen eşleşmezse None)."""
    sonuc = []
    for rel, desen in HEDEFLER:
        p = root / rel
        m = re.search(desen, _metin(p), re.M) if p.is_file() else None
        sonuc.append((rel, m[2] if m else None))
    return sonuc


def kontrol(root: Path = ROOT) -> list[str]:
    """Sorun listesi (boşsa tutarlı)."""
    try:
        hedef = oku(root)
    except SurumHatasi as e:
        return [str(e)]
    sorun = []
    for rel, deger in kopyalar(root):
        if deger is None:
            sorun.append(f"{rel}: sürüm satırı bulunamadı")
        elif deger != hedef:
            sorun.append(f"{rel}: {deger} (VERSION {hedef})")
    return sorun


def ata(yeni: str, root: Path = ROOT) -> list[str]:
    """VERSION ve tüm kopyaları yazar; önce hepsi bellekte hazırlanır (biri bulunamazsa hiçbir şey yazılmaz)."""
    ayristir(yeni)
    yazilacak: dict[Path, str] = {}
    for rel, desen in HEDEFLER:
        p = root / rel
        if not p.is_file():
            raise SurumHatasi(f"{rel}: dosya yok")
        metin = yazilacak.get(p) or _metin(p)
        yeni_metin, n = re.subn(desen, lambda m: m[1] + yeni + m[3], metin, count=1, flags=re.M)
        if n != 1:
            raise SurumHatasi(f"{rel}: sürüm satırı bulunamadı")
        yazilacak[p] = yeni_metin
    for p, metin in yazilacak.items():
        p.write_bytes(metin.encode("utf-8"))
    (root / "VERSION").write_bytes((yeni + "\n").encode("utf-8"))
    return sorted({h[0] for h in HEDEFLER} | {"VERSION"})


def _utf8_stdio() -> None:
    """Windows CI (cp1252/cp1254) konsolunda Türkçe karakterler UnicodeEncodeError vermesin."""
    for akis in (sys.stdout, sys.stderr):
        ayar = getattr(akis, "reconfigure", None)
        if ayar is not None:
            try:
                ayar(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="Masa sürüm aracı (tek kaynak: VERSION)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="tüm kopyalar VERSION ile aynı mı")
    g.add_argument("--set", metavar="X.Y.Z", help="sürümü ata")
    g.add_argument("--bump", choices=["patch", "minor", "major"], help="sürümü artır")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        if a.check:
            sorun = kontrol(a.root)
            if sorun:
                print("[surum] TUTARSIZ:\n  " + "\n  ".join(sorun), file=sys.stderr)
                return 1
            print(f"[surum] tutarlı: {oku(a.root)}")
            return 0
        with kilit(a.root):
            eski = oku(a.root)
            yeni = a.set if a.set else artir(eski, a.bump)
            ata(yeni, a.root)
        print(f"[surum] sürüm {eski} → {yeni}")
        return 0
    except SurumHatasi as e:
        print(f"[surum] HATA: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
