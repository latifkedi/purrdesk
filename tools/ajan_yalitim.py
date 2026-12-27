"""Ajan yalıtımı (madde 19): Claude hesaplarının settings.json'una gizli yollar için `permissions.deny` kuralları.

JSON yorum taşımadığı için "işaretli blok" yan dosyadır: `settings.json.masa-yalitim` (eklediğimiz kurallar, yazdığımız
içeriğin SHA-256'sı, ilk dokunuştan önceki baytların varlığı) + `settings.json.masa-yalitim.yedek` (özgün baytlar).
- Kaldırırken dosya bizim yazdığımız haldeyse özgün baytlar AYNEN geri yazılır (ya da dosya hiç yoksa silinir).
- Kullanıcı sonradan dosyayı değiştirdiyse yalnız bizim eklediğimiz kurallar çıkarılır (cerrahi); onun kuralları kalır.
- Kullanıcının zaten yazdığı kural bizim sayılmaz (kaldırmada silinmez). Geçersiz JSON'a dokunulmaz.
Codex ve Antigravity'de yol bazlı okuma yasağı yok: `durum` bunu "desteklenmiyor" diye raporlar.

TAM YALITIM DEĞİLDİR (bkz. UYARI): deny yalnız Claude'un dosya araçlarını bağlar; Bash/PowerShell (`cat`, `type`,
`Get-Content`), Python ya da başka bir program aynı Windows kullanıcısıyla aynı dosyayı okuyabilir. İşletim sistemi
düzeyinde sınır için ayrı düşük yetkili Windows kullanıcısı + ACL (önerilen "kısıtlı mod") gerekir.

  python tools\\ajan_yalitim.py uygula --vault <dizin> [--masa <dizin>] [--ev <dizin>] [--kuru]
  python tools\\ajan_yalitim.py kaldir [--ev <dizin>] [--kuru]
  python tools\\ajan_yalitim.py durum  [--ev <dizin>]
Çıkış: 0 tamam, 1 en az bir dosyada hata.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import talimat  # noqa: E402

YAN = ".masa-yalitim"
SURUM = 1
ARACLAR = ("Read", "Edit")
UYARI = ("Tam yalıtım değil: deny kuralları yalnız Claude'un Read/Edit (ve Grep/Glob) araçlarını bağlar; ajan "
         "Bash/PowerShell ile (cat, type, Get-Content) ya da bir betikle aynı dosyayı yine okuyabilir. Gerçek sınır "
         "için ayrı düşük yetkili Windows kullanıcısı + klasör izinleri (ACL) gerekir.")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def kural_yolu(yol: Path, ev: Path) -> str:
    """Claude izin yolu: ev altındaysa `~/...`, değilse `//c/...` (dosya sisteminin kökünden mutlak)."""
    yol = Path(os.path.abspath(yol))
    try:
        rel = yol.relative_to(Path(os.path.abspath(ev)))
        return "~/" + rel.as_posix() if str(rel) != "." else "~"
    except ValueError:
        s = yol.as_posix()
        return "//" + s[0].lower() + s[2:] if len(s) > 1 and s[1] == ":" else "/" + s


def kurallar(vault: Path | None, masa: Path | None, ev: Path) -> list[str]:
    desenler = ["**/.env", "**/.env.*", "~/.ssh/**", "**/*.pem", "**/*.key"]
    if vault is not None:
        v = kural_yolu(vault, ev)
        desenler += [f"{v}/ozel/**", f"{v}/.depolar/**"]
    if masa is not None:
        m = kural_yolu(masa, ev)
        # daemon.json (yazma token'ı) asıl data/runtime/ altında; eski konum da kalır. kasa/ klasörü tümüyle.
        desenler += [f"{m}/data/runtime/daemon.json", f"{m}/data/daemon.json", f"{m}/data/kasa/**",
                     f"{m}/data/kasa*", f"{m}/data/kasa*/**"]
    return [f"{a}({d})" for d in desenler for a in ARACLAR]


def hedefler(ev: Path, ekstra: tuple[Path, ...] = ()) -> list[Path]:
    """Claude hesap klasörleri (~/.claude, ~/.claude-*, kayıtlı CLAUDE_CONFIG_DIR'ler) içindeki settings.json."""
    return [h.yol.parent / "settings.json" for h in talimat.kesfet(ev, ("claude",), tuple(ekstra))]


def _yan(yol: Path) -> tuple[Path, Path]:
    return yol.with_name(yol.name + YAN), yol.with_name(yol.name + YAN + ".yedek")


def _coz(ham: bytes) -> dict:
    try:
        veri = json.loads(ham.decode("utf-8-sig")) if ham.strip() else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise talimat.TalimatHata(f"geçersiz JSON, dokunulmadı ({exc.__class__.__name__})") from None
    if not isinstance(veri, dict) or not isinstance(veri.get("permissions", {}), dict) \
            or not isinstance(veri.get("permissions", {}).get("deny", []), list):
        raise talimat.TalimatHata("beklenmeyen settings.json yapısı, dokunulmadı")
    return veri


def _yaz_bicimi(ham: bytes, veri: dict) -> bytes:
    metin = ham.decode("utf-8-sig", "replace")
    girinti = 2
    for satir in metin.splitlines()[1:]:
        bosluk = len(satir) - len(satir.lstrip(" "))
        if satir.strip() and bosluk:
            girinti = bosluk
            break
    nl = "\r\n" if "\r\n" in metin else "\n"
    cikti = json.dumps(veri, ensure_ascii=False, indent=girinti).replace("\n", nl) + nl
    bom = b"\xef\xbb\xbf" if ham.startswith(b"\xef\xbb\xbf") else b""
    return bom + cikti.encode("utf-8")


def _cikar(veri: dict, bizim: list[str], olusturulan: list[str]) -> None:
    izin = veri.get("permissions")
    if not isinstance(izin, dict):
        return
    deny = [k for k in izin.get("deny", []) if k not in set(bizim)]
    if deny or "deny" not in olusturulan:
        izin["deny"] = deny
    else:
        izin.pop("deny", None)
    if not izin and "permissions" in olusturulan:
        veri.pop("permissions", None)


def uygula(yol: Path, yeni_kurallar: list[str], *, kuru: bool = False) -> str:
    yol = talimat._gercek(yol)
    yan, yedek = _yan(yol)
    with talimat._kilit(yol):
        ham = yol.read_bytes() if yol.exists() else b""
        veri = _coz(ham)
        kayit = json.loads(yan.read_text(encoding="utf-8")) if yan.is_file() else None
        if kayit is not None:
            if set(kayit["kurallar"]) <= set(veri.get("permissions", {}).get("deny", [])) \
                    and kayit["istenen"] == yeni_kurallar:
                return "zaten"
            _cikar(veri, kayit["kurallar"], kayit["olusturulan"])
            olusturulan = list(kayit["olusturulan"])
        else:
            olusturulan = [a for a, var in (("permissions", "permissions" in veri),
                                            ("deny", "deny" in veri.get("permissions", {}))) if not var]
        izin = veri.setdefault("permissions", {})
        deny = izin.setdefault("deny", [])
        eklenen = [k for k in yeni_kurallar if k not in deny]
        deny.extend(eklenen)
        if kuru:
            return f"kuru: {len(eklenen)} kural eklenecek"
        cikti = _yaz_bicimi(ham or b"{}\n", veri)
        if kayit is None:
            ozgun_var = yol.exists()
            if ozgun_var:
                yedek.write_bytes(ham)
            bayt_geri = True
        else:  # yeniden uygulama: araya kullanıcı düzenlemesi girdiyse kaldırma artık cerrahi olur
            ozgun_var = kayit["ozgun_var"]
            bayt_geri = kayit.get("bayt_geri", True) and _sha(ham) == kayit["sonra_sha"]
        talimat._atomik_yaz(yol, cikti)
        talimat._atomik_yaz(yan, json.dumps({"surum": SURUM, "kurallar": eklenen, "istenen": yeni_kurallar,
                                   "olusturulan": olusturulan, "ozgun_var": ozgun_var, "bayt_geri": bayt_geri,
                                   "sonra_sha": _sha(cikti)}, ensure_ascii=False, indent=1).encode("utf-8"))
    return "eklendi"


def kaldir(yol: Path, *, kuru: bool = False) -> str:
    yol = talimat._gercek(yol)
    yan, yedek = _yan(yol)
    if not yan.is_file():
        return "yok"
    kayit = json.loads(yan.read_text(encoding="utf-8"))
    with talimat._kilit(yol):
        ham = yol.read_bytes() if yol.exists() else b""
        if ham and _sha(ham) == kayit["sonra_sha"] and kayit.get("bayt_geri", True):
            if kuru:
                return "kuru: özgün bayt geri yüklenecek"
            if kayit["ozgun_var"] and yedek.is_file():
                talimat._atomik_yaz(yol, yedek.read_bytes())
            elif not kayit["ozgun_var"]:
                yol.unlink()
            else:
                raise talimat.TalimatHata("özgün yedek kayıp; dosyaya dokunulmadı")
            durum = "geri_alindi"
        elif ham:
            veri = _coz(ham)
            _cikar(veri, kayit["kurallar"], kayit["olusturulan"])
            if kuru:
                return "kuru: yalnız Masa kuralları çıkarılacak"
            talimat._atomik_yaz(yol, _yaz_bicimi(ham, veri))
            durum = "cerrahi"
        else:
            durum = "dosya_yok"
        yan.unlink()
        if yedek.is_file():
            yedek.unlink()
    return durum


def durum(ev: Path) -> list[dict]:
    out = [{"arac": "claude", "yol": str(y), "durum": "uygulandi" if _yan(y)[0].is_file() else "yok"}
           for y in hedefler(ev)]
    out += [{"arac": a, "durum": "desteklenmiyor (yol bazlı okuma yasağı yok; ortam ayıklama + cwd sınırı geçerli)"}
            for a in ("codex", "agy", "opencode")]
    out.append({"uyari": UYARI})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ajan yalıtımı: Claude permissions.deny bloğu")
    ap.add_argument("komut", choices=("uygula", "kaldir", "durum"))
    ap.add_argument("--vault", type=Path)
    ap.add_argument("--masa", type=Path)
    ap.add_argument("--ev", type=Path)
    ap.add_argument("--kuru", action="store_true")
    a = ap.parse_args(argv)
    ev = Path(a.ev) if a.ev else talimat.ev_klasoru()
    if a.komut == "durum":
        print(json.dumps(durum(ev), ensure_ascii=False, indent=1))
        return 0
    hata = 0
    k = kurallar(a.vault, a.masa, ev)
    for y in hedefler(ev):
        try:
            s = uygula(y, k, kuru=a.kuru) if a.komut == "uygula" else kaldir(y, kuru=a.kuru)
        except (talimat.TalimatHata, OSError, KeyError, json.JSONDecodeError) as exc:
            s, hata = f"hata: {exc}", 1
        print(f"{y}: {s}")
    if a.komut == "uygula":
        print(f"UYARI: {UYARI}")
    return hata


if __name__ == "__main__":
    raise SystemExit(main())
