"""U4: global ajan talimat dosyalarına Masa'nın işaretli bloğunu ekler, günceller ve bayt bayt geri alır.

Yalnız standart kütüphane (kurulum anında gömülü `python -I` ile de koşar). Hedefler: `~/.claude/CLAUDE.md`,
`~/.claude-*/CLAUDE.md` (çoklu hesap), `~/.gemini/GEMINI.md` (agy), `~/.codex/AGENTS.md`,
`~/.config/opencode/AGENTS.md` ve `~/.opencode-*/config/opencode/AGENTS.md` (OpenCode).

Blok:
    <!-- masa:basla v1 sha256:<64 hex> ek:<0|1|2> arac:<claude|agy|codex>[ yeni:1] -->
    ...gövde (LF'e çevrilmiş baytların sha256'sı)...
    <!-- masa:bitir -->
`ek` bloktan önce eklenen satır sonu sayısı, `yeni` dosyanın bizim yarattığımızı gösterir: kaldırınca özgün bayt
dizisi (BOM, CRLF, son satır sonu dahil) geri gelir. Blok içi elle değişmişse (sha uyuşmaz) ezilmez, raporlanır.

CLI: python tools/talimat.py {kesfet|ekle|kaldir|yol-guncelle} [--ev <klasör>] [--vault <yol>] [--arac ...] [--kuru]
Çıkış: 0 tamam, 2 en az bir hedefte hata/değiştirilmiş blok.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import re
import secrets
import sys
import time
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

SURUM = 1
BASLA_RE = re.compile(
    r"<!-- masa:basla v(\d+) sha256:([0-9a-f]{64}) ek:([012]) arac:(claude|agy|codex|opencode)( yeni:1)? -->"
)
BITIR = "<!-- masa:bitir -->"
ARACLAR = ("claude", "agy", "codex", "opencode")
SABLON = Path(__file__).resolve().parents[1] / "kurulum" / "ajan-sablon" / "talimat-blok.md"
RISKLI_YOL_RE = re.compile(r"[^\x21-\x7e]|[()\[\]]")  # boşluk, ASCII dışı, markdown ayraçları
FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_RECALL = 0x400000  # OneDrive "yalnız bulutta" yer tutucusu
KILIT_ZAMAN_ASIMI_SN = 15.0
KILIT_ESKI_SN = 60.0


class TalimatHata(Exception):
    """Bir hedefte işlem yapılamadı (neden metinde)."""


@dataclass
class Sonuc:
    arac: str
    yol: str
    durum: str  # eklendi|guncel|guncellendi|zaten_bagli|kaldirildi|silindi|blok_yok|degistirilmis|arac_yok|hata|kuru
    ayrinti: str = ""

    @property
    def sorunlu(self) -> bool:
        return self.durum in ("degistirilmis", "hata")


@dataclass
class Hedef:
    arac: str
    yol: Path


@dataclass
class Blok:
    bas: int  # etiket satırının başı
    son: int  # bitir etiketi + satır sonu sonrası
    govde: str  # LF'e çevrilmiş
    sha_tamam: bool
    ek: int
    arac: str
    yeni: bool
    nl: str  # bloğu yazarken kullanılan satır sonu


# ---------------------------------------------------------------- yardımcılar
def ev_klasoru() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _satir_sonu(metin: str) -> str:
    crlf = metin.count("\r\n")
    return "\r\n" if crlf > metin.count("\n") - crlf else "\n"


def _sha(govde_lf: str) -> str:
    return hashlib.sha256(govde_lf.encode("utf-8")).hexdigest()


def _kisa_yol(yol: str) -> str | None:
    if os.name != "nt":
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(yol, buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except (OSError, AttributeError):
        pass
    return None


def import_yolu_dosya(vault: Path, goreli: str) -> tuple[str, str | None]:
    """(@ yolu, None) temiz yolda; riskli (boşluk/Türkçe) yolda 8.3 -> (kısa yol, '8.3'); olmazsa ('', 'inline')."""
    dosya = Path(vault).joinpath(*goreli.split("/"))
    duz = os.path.abspath(dosya).replace("\\", "/")
    if not RISKLI_YOL_RE.search(duz):
        return duz, None
    kisa = _kisa_yol(str(dosya)) if dosya.is_file() else None
    if kisa:
        kisa = os.path.abspath(kisa).replace("\\", "/")
        if not RISKLI_YOL_RE.search(kisa):
            return kisa, "8.3"
    return "", "inline"


def import_yolu(vault: Path) -> tuple[str, str | None]:
    """(@ yolu, None) temiz yolda; riskli (boşluk/Türkçe) yolda 8.3 -> (kısa yol, '8.3'); olmazsa ('', 'inline')."""
    return import_yolu_dosya(vault, "sistem/AJAN-TALIMATI.md")


def _satir_uret(vault: Path, goreli: str, arac: str, etiket: str, *, zorunlu: bool) -> str:
    dosya = Path(vault).joinpath(*goreli.split("/"))
    if not zorunlu and not dosya.is_file():
        return ""
    yol, ozel = import_yolu_dosya(vault, goreli)
    if ozel == "inline":
        try:
            return dosya.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip("\n")
        except OSError as exc:
            raise TalimatHata(f"yol içe aktarmaya uygun değil ve {dosya} okunamadı: {exc}") from exc
    if arac == "agy":
        return f"@[{etiket}]({yol})"
    return f"@{yol}"


def govde_uret(vault: Path, arac: str, *, ad: str = "", dil: str = "tr", kod: str = "") -> str:
    """Bloğun gövdesi (LF). Şablon: kurulum/ajan-sablon/talimat-blok.md ({{VAULT}} {{AD}} {{DIL}} {{KOD}} {{IMPORT}} {{ORKESTRASYON_IMPORT}})."""
    if arac not in ARACLAR:
        raise TalimatHata(f"bilinmeyen araç: {arac}")
    satir = _satir_uret(vault, "sistem/AJAN-TALIMATI.md", arac, "Ajan talimatı", zorunlu=True)
    ork_satir = _satir_uret(vault, "sistem/ORKESTRASYON.md", arac, "Orkestrasyon", zorunlu=False)
    try:
        govde = SABLON.read_text(encoding="utf-8").replace("\r\n", "\n")
    except OSError as exc:
        raise TalimatHata(f"şablon okunamadı: {SABLON}") from exc
    vault_yazi = os.path.abspath(vault).replace("\\", "/")
    for anahtar, deger in (("{{VAULT}}", vault_yazi), ("{{AD}}", ad), ("{{DIL}}", dil), ("{{KOD}}", kod)):
        govde = govde.replace(anahtar, deger)
    govde = govde.replace("{{IMPORT}}", satir)
    govde = govde.replace("{{ORKESTRASYON_IMPORT}}", ork_satir)
    # İsteğe bağlı orkestrasyon satırı boşsa gereksiz son boş satırı temizle
    govde = govde.rstrip("\n") + "\n"
    if BITIR in govde or "<!-- masa:basla" in govde:
        raise TalimatHata("gövde blok işaretçisi içeremez")
    return govde


def blok_metni(govde: str, arac: str, *, ek: int, yeni: bool, nl: str) -> str:
    etiket = f"<!-- masa:basla v{SURUM} sha256:{_sha(govde)} ek:{ek} arac:{arac}{' yeni:1' if yeni else ''} -->"
    return (etiket + "\n" + govde + BITIR + "\n").replace("\n", nl)


def incele(metin: str) -> Blok | None:
    m = BASLA_RE.search(metin)
    if not m:
        return None
    ic = m.end()
    bnl = "\n"
    for nl in ("\r\n", "\n"):
        if metin.startswith(nl, ic):
            ic += len(nl)
            bnl = nl
            break
    b = metin.find(BITIR, ic)
    if b < 0:
        return None
    son = b + len(BITIR)
    for nl in ("\r\n", "\n"):
        if metin.startswith(nl, son):
            son += len(nl)
            break
    govde = metin[ic:b].replace("\r\n", "\n")
    return Blok(m.start(), son, govde, _sha(govde) == m.group(2), int(m.group(3)), m.group(4), bool(m.group(5)), bnl)


def zaten_bagli(metin: str) -> bool:
    """Masa bloğu dışında bir satır AJAN-TALIMATI.md'yi `@` ile içe aktarıyor mu (kullanıcının mevcut kurulumu)."""
    blok = incele(metin)
    dis = metin if blok is None else metin[: blok.bas] + metin[blok.son :]
    return any(s.lstrip().startswith("@") and "AJAN-TALIMATI.md" in s for s in dis.splitlines())


# ---------------------------------------------------------------- dosya G/Ç
def _gercek(yol: Path) -> Path:
    return Path(os.path.realpath(yol))  # junction/symlink: bağın kendisi değil, hedefi yazılır


def _oku(yol: Path) -> tuple[bytes, str, bool]:
    """(ham, metin(BOM'suz), bom_var). Dosya yoksa (b'', '', False)."""
    try:
        ham = yol.read_bytes()
    except FileNotFoundError:
        return b"", "", False
    except OSError as exc:
        raise TalimatHata(f"okunamadı: {exc}") from exc
    bom = ham.startswith(b"\xef\xbb\xbf")
    try:
        return ham, (ham[3:] if bom else ham).decode("utf-8"), bom
    except UnicodeDecodeError as exc:
        raise TalimatHata("dosya UTF-8 değil; dokunulmadı") from exc


def _durum_uyari(yol: Path) -> str:
    try:
        nitelik = getattr(os.stat(yol), "st_file_attributes", 0)
    except OSError:
        return ""
    if nitelik & FILE_ATTRIBUTE_RECALL:
        return "OneDrive yer tutucusu (yalnız bulutta); yazma indirmeyi tetikler"
    return ""


def _atomik_yaz(yol: Path, ham: bytes) -> None:
    try:
        nitelik = getattr(os.stat(yol), "st_file_attributes", 0)
    except FileNotFoundError:
        nitelik = 0
    if nitelik & FILE_ATTRIBUTE_READONLY or (yol.exists() and not os.access(yol, os.W_OK)):
        raise TalimatHata("salt okunur; izin ver ya da elle düzenle")
    gecici = yol.with_name(f".masa-tmp-{os.getpid()}-{secrets.token_hex(3)}")
    try:
        with open(gecici, "wb") as f:
            f.write(ham)
            f.flush()
            os.fsync(f.fileno())
        for deneme in range(20):  # başka süreç (OneDrive, antivirüs, ajan) dosyayı tutuyorsa kısa süre PermissionError
            try:
                os.replace(gecici, yol)
                return
            except PermissionError as exc:
                if deneme == 19:
                    raise TalimatHata(f"dosya kilitli: {exc}") from exc
                time.sleep(0.1)
    except OSError as exc:
        raise TalimatHata(f"yazılamadı: {exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            gecici.unlink()


@contextlib.contextmanager
def _kilit(yol: Path):
    """Aynı dosyada iki Masa sürecinin okuma-değiştirme-yazma yarışını engeller (O_EXCL; eski kilit düşer)."""
    kilit = yol.with_name(yol.name + ".masa-kilit")
    bitis = time.monotonic() + KILIT_ZAMAN_ASIMI_SN
    while True:
        try:
            fd = os.open(kilit, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - kilit.stat().st_mtime > KILIT_ESKI_SN:
                    kilit.unlink()
                    continue
            if time.monotonic() > bitis:
                raise TalimatHata("başka bir Masa işlemi bu dosyayı kullanıyor (kilit)") from None
            time.sleep(0.05)
        except PermissionError as exc:
            # Windows: başka işlem kilidi az önce sildi, tutamacı kapanana dek "silinmeyi bekliyor" erişim reddi verir
            if time.monotonic() > bitis:
                raise TalimatHata(f"kilit alınamadı: {exc}") from exc
            time.sleep(0.05)
        except OSError as exc:
            raise TalimatHata(f"kilit alınamadı: {exc}") from exc
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            kilit.unlink()


def _yedekle(yol: Path, ham: bytes) -> None:
    yedek = yol.with_name(yol.name + ".masa-yedek")
    if ham and not yedek.exists():  # ilk özgün hâl korunur
        yedek.write_bytes(ham)


def _degistirilmis_yedek(yol: Path, ham: bytes) -> None:
    with contextlib.suppress(OSError):
        yol.with_name(yol.name + ".masa-degistirilmis.yedek").write_bytes(ham)


# ---------------------------------------------------------------- ekle / güncelle / kaldır
def ekle(hedef: Hedef, vault: Path, *, ad: str = "", dil: str = "tr", kod: str = "", kuru: bool = False,
         zorla: bool = False) -> Sonuc:
    """Bloğu ekler; blok varsa güvenli güncellemeyi dener. AJAN-TALIMATI import'u zaten varsa dokunmaz."""
    yol = _gercek(hedef.yol)
    s = Sonuc(hedef.arac, str(hedef.yol), "hata")
    try:
        if not yol.parent.is_dir():
            s.durum, s.ayrinti = "arac_yok", f"klasör yok: {yol.parent}"
            return s
        govde = govde_uret(vault, hedef.arac, ad=ad, dil=dil, kod=kod)
        with contextlib.nullcontext() if kuru else _kilit(yol):
            ham, metin, bom = _oku(yol)
            blok = incele(metin)
            if blok is None:
                if zaten_bagli(metin):
                    s.durum, s.ayrinti = "zaten_bagli", "AJAN-TALIMATI içe aktarması mevcut; dokunulmadı"
                    return s
                nl = _satir_sonu(metin) if metin else "\n"
                ek = 0 if not metin else (1 if metin.endswith("\n") else 2)
                yeni_metin = metin + nl * ek + blok_metni(govde, hedef.arac, ek=ek, yeni=not yol.exists(), nl=nl)
                s.durum = "eklendi"
            else:
                if not blok.sha_tamam and not zorla:
                    if not kuru:
                        _degistirilmis_yedek(yol, ham)
                    s.durum, s.ayrinti = "degistirilmis", "blok içi elle değiştirilmiş; ezilmedi (.masa-degistirilmis.yedek)"
                    return s
                if blok.sha_tamam and blok.govde == govde and blok.arac == hedef.arac:
                    s.durum = "guncel"
                    return s
                nl = blok.nl
                yeni_blok = blok_metni(govde, hedef.arac, ek=blok.ek, yeni=blok.yeni, nl=nl)
                yeni_metin = metin[: blok.bas] + yeni_blok + metin[blok.son :]
                s.durum = "guncellendi"
            if kuru:
                s.ayrinti, s.durum = s.durum, "kuru"
                return s
            if ham:
                _yedekle(yol, ham)
            _atomik_yaz(yol, (b"\xef\xbb\xbf" if bom else b"") + yeni_metin.encode("utf-8"))
            s.ayrinti = _durum_uyari(yol)
    except TalimatHata as exc:
        s.durum, s.ayrinti = "hata", str(exc)
    return s


def kaldir(hedef: Hedef, *, kuru: bool = False, zorla: bool = False) -> Sonuc:
    """Bloğu ve Masa'nın eklediği satır sonlarını çıkarır; özgün bayt dizisi geri gelir (yeni dosya silinir)."""
    yol = _gercek(hedef.yol)
    s = Sonuc(hedef.arac, str(hedef.yol), "hata")
    try:
        if not yol.is_file():
            s.durum = "blok_yok"
            return s
        with contextlib.nullcontext() if kuru else _kilit(yol):
            ham, metin, bom = _oku(yol)
            blok = incele(metin)
            if blok is None:
                s.durum = "blok_yok"
                return s
            if not blok.sha_tamam and not zorla:
                if not kuru:
                    _degistirilmis_yedek(yol, ham)
                s.durum, s.ayrinti = "degistirilmis", "blok içi elle değiştirilmiş; kaldırılmadı (.masa-degistirilmis.yedek)"
                return s
            once = metin[: blok.bas]
            for _ in range(blok.ek):  # eklediğimiz ayırıcı satır sonları
                once = once[: -len(blok.nl)] if once.endswith(blok.nl) else once
            kalan = once + metin[blok.son :]
            sil = blok.yeni and kalan == "" and not bom
            if kuru:
                s.durum, s.ayrinti = "kuru", "silindi" if sil else "kaldirildi"
                return s
            yeni_ham = b"" if sil else (b"\xef\xbb\xbf" if bom else b"") + kalan.encode("utf-8")
            if sil:
                yol.unlink()
                s.durum = "silindi"
            else:
                _atomik_yaz(yol, yeni_ham)
                s.durum = "kaldirildi"
            yedek = yol.with_name(yol.name + ".masa-yedek")
            with contextlib.suppress(OSError):
                if yedek.is_file() and yedek.read_bytes() == yeni_ham:
                    yedek.unlink()  # geri dönüş özgün yedeğe eşit: yedek artık gereksiz
    except TalimatHata as exc:
        s.durum, s.ayrinti = "hata", str(exc)
    return s


def yol_guncelle(hedef: Hedef, vault: Path, **kw) -> Sonuc:
    """Vault taşındıysa yalnız Masa bloğu olan dosyada yolu/sha'yı yeniler (blok yoksa dokunmaz)."""
    try:
        _, metin, _ = _oku(_gercek(hedef.yol))
    except TalimatHata as exc:
        return Sonuc(hedef.arac, str(hedef.yol), "hata", str(exc))
    if incele(metin) is None:
        return Sonuc(hedef.arac, str(hedef.yol), "blok_yok")
    return ekle(hedef, vault, **kw)


# ---------------------------------------------------------------- keşif
def _hesap_klasoru_mu(d: Path) -> bool:
    ipuclari = ("settings.json", "CLAUDE.md", ".credentials.json", "projects", "sessions", "commands")
    return any((d / ad).exists() for ad in ipuclari)


def kesfet(ev: Path | None = None, araclar: tuple[str, ...] = ARACLAR, ekstra_claude: tuple[Path, ...] = (),
           ekstra_opencode: tuple[Path, ...] = ()) -> list[Hedef]:
    """Var olan araç klasörlerindeki hedef dosyalar (dosya henüz yoksa da). Aynı gerçek dosya bir kez döner."""
    ev = Path(ev) if ev else ev_klasoru()
    adaylar: list[Hedef] = []
    if "claude" in araclar:
        klasorler = [ev / ".claude", *ekstra_claude]
        with contextlib.suppress(OSError):
            klasorler += sorted(p for p in ev.glob(".claude-*") if p.is_dir() and _hesap_klasoru_mu(p))
        adaylar += [Hedef("claude", k / "CLAUDE.md") for k in klasorler if k.is_dir()]
    if "agy" in araclar:
        adaylar.append(Hedef("agy", ev / ".gemini" / "GEMINI.md"))
    if "codex" in araclar:
        adaylar.append(Hedef("codex", ev / ".codex" / "AGENTS.md"))
    if "opencode" in araclar:
        # OpenCode global talimatı: ~/.config/opencode/AGENTS.md (XDG_CONFIG_HOME). Ek hesaplarda XDG_CONFIG_HOME
        # <klasör>\config olduğundan <klasör>\config\opencode\AGENTS.md.
        adaylar.append(Hedef("opencode", ev / ".config" / "opencode" / "AGENTS.md"))
        with contextlib.suppress(OSError):
            for k in sorted(p for p in ev.glob(".opencode-*") if p.is_dir()):
                adaylar.append(Hedef("opencode", k / "config" / "opencode" / "AGENTS.md"))
        # Özel --target ile eklenmiş hesaplar: XDG_CONFIG_HOME kökü -> <kök>/opencode/AGENTS.md
        for k in ekstra_opencode:
            adaylar.append(Hedef("opencode", Path(k) / "opencode" / "AGENTS.md"))
    gorulen: set[str] = set()
    out: list[Hedef] = []
    for h in adaylar:
        if not h.yol.parent.is_dir():
            continue
        anahtar = os.path.normcase(os.path.realpath(h.yol))
        if anahtar not in gorulen:
            gorulen.add(anahtar)
            out.append(h)
    return out


def hepsini_ekle(ev: Path | None, vault: Path, araclar: tuple[str, ...] = ARACLAR, **kw) -> list[Sonuc]:
    return [ekle(h, vault, **kw) for h in kesfet(ev, araclar)]


def hepsini_kaldir(ev: Path | None = None, **kw) -> list[Sonuc]:
    return [kaldir(h, **kw) for h in kesfet(ev)]


# ---------------------------------------------------------------- CLI
def _vault_varsayilan(kok: Path | None = None) -> Path | None:
    kok = kok or Path(__file__).resolve().parents[1]
    for ad in ("masa.local.toml", "masa.toml"):
        try:
            ham = tomllib.loads((kok / ad).read_text(encoding="utf-8-sig")).get("paths", {}).get("vault_root")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError) as exc:
            # Kullanıcının ayarı okunamıyorsa masa.toml'daki varsayılana düşülmez: ajan talimatına yanlış vault yazılırdı
            print(f"HATA: {ad} okunamadı: {type(exc).__name__}", file=sys.stderr)
            return None
        if ham:
            yol = Path(os.path.expanduser(os.path.expandvars(str(ham))))
            return yol if yol.is_absolute() else Path(os.path.abspath(kok / yol))
    return None


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, OSError):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Masa global talimat blokları")
    ap.add_argument("komut", choices=("kesfet", "ekle", "kaldir", "yol-guncelle"))
    ap.add_argument("--ev", type=Path, help="ev klasörü (varsayılan USERPROFILE)")
    ap.add_argument("--vault", type=Path, help="vault klasörü (varsayılan masa.local.toml)")
    ap.add_argument("--arac", action="append", choices=ARACLAR, help="yalnız bu araçlar (tekrarlanabilir)")
    ap.add_argument("--kuru", action="store_true")
    ap.add_argument("--zorla", action="store_true", help="elle değiştirilmiş bloğun üzerine yaz / yine de kaldır")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    araclar = tuple(a.arac) if a.arac else ARACLAR
    if a.komut == "kesfet":
        sonuc = [Sonuc(h.arac, str(h.yol), "var" if h.yol.exists() else "yok") for h in kesfet(a.ev, araclar)]
    elif a.komut == "kaldir":
        sonuc = [kaldir(h, kuru=a.kuru, zorla=a.zorla) for h in kesfet(a.ev, araclar)]
    else:
        vault = a.vault or _vault_varsayilan()
        if vault is None:
            print("HATA: --vault gerekli", file=sys.stderr)
            return 2
        islem = ekle if a.komut == "ekle" else yol_guncelle
        sonuc = [islem(h, vault, kuru=a.kuru, zorla=a.zorla) for h in kesfet(a.ev, araclar)]
    if a.json:
        print(json.dumps([asdict(s) for s in sonuc], ensure_ascii=False))
    else:
        for s in sonuc:
            print(f"{s.durum:14} {s.arac:7} {s.yol}" + (f"  ({s.ayrinti})" if s.ayrinti else ""))
    return 2 if any(s.sorunlu for s in sonuc) else 0


if __name__ == "__main__":
    raise SystemExit(main())
