"""Masa skill bağlama (U6): paket/skills altındaki skill'leri ajan araçlarının skill klasörlerine bağlar.

Yalnız standart kütüphane; hiç pencere açmaz (`mklink`/cmd yok, `_winapi.CreateJunction` doğrudan çağrılır).

Hedefler (ev dizini `ev`): Claude `~/.claude/skills` + her `~/.claude-*/skills` + masa.toml `[[accounts]]`
CLAUDE_CONFIG_DIR; Antigravity/Codex ortak `~/.agents/skills` (Codex `$CODEX_HOME/skills`); yedek
`~/.gemini/config/skills` (yalnız varsa).

Kurallar:
- Önce junction; olmazsa (FAT32, izin, antivirüs) kopya + `.masa-kopya` işareti.
- Aynı adlı kullanıcı klasörü/bağı ASLA ezilmez: atlanır, `data/kurulum/skill-baglar.json` içine `cakismalar` yazılır.
- Aidiyet kanıtı: junction/symlink hedefi `<kurulum>/paket/skills` içinde VEYA klasörde bu kuruluma ait `.masa-kopya`.
- Kaldırma yalnız aidiyeti kanıtlı olanı siler; junction'da yalnız bağ (hedef içeriğine dokunulmaz).

Proje kapsamı (`proje`): seçilen skill'ler yalnız bir kod deposunun `.claude/skills` ve `.agents/skills` klasörlerine
bağlanır (vault kartındaki `skill_profilleri` ile aynı profil adları). Kayıt `proje_baglar` altında tutulur; `kaldir` siler.

CLI: python skill_bagla.py bagla|kaldir|durum --hedef <kurulum> [--ev <ev dizini>]
     python skill_bagla.py proje --hedef <kurulum> --proje <kod deposu> [--profil <ad>]
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import stat
import sys
import time
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path

ISARET = ".masa-kopya"
KAYIT_GORELI = Path("data") / "kurulum" / "skill-baglar.json"
KAYNAK_GORELI = Path("paket") / "skills"
ARACLAR = ("claude", "agy", "codex", "gemini")
VARSAYILAN_PROFILLER: dict[str, tuple[str, ...]] = {
    "minimal": ("start-project-session", "close-project-session", "project-handoff", "capture-idea", "skill-bul"),
}
_TMP_ONEK = ".tmp_skill_"
_ESKI_ONEK = ".old_skill_"


def _simdi() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _norm(yol: str | Path) -> str:
    s = os.path.abspath(str(yol))
    if s.startswith("\\\\?\\"):
        s = s[4:]
    return os.path.normcase(os.path.normpath(s))


def _icinde(yol: str | Path, kok: str | Path) -> bool:
    y, k = _norm(yol), _norm(kok)
    return y == k or y.startswith(k + os.sep)


def _bag_mi(yol: str | Path) -> bool:
    """Symlink ya da junction (reparse point)."""
    try:
        st = os.lstat(yol)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _bag_hedefi(yol: str | Path) -> str | None:
    try:
        return os.readlink(yol)
    except OSError:
        return None


def _bag_sil(yol: str | Path) -> None:
    """Yalnız bağın kendisini kaldırır; hedef içeriği asla izlenmez (rmtree çağrılmaz)."""
    try:
        os.rmdir(yol)
    except OSError:
        os.unlink(yol)


def _yazilabilir_yap(yol: str | Path) -> None:
    with contextlib.suppress(OSError):
        os.chmod(yol, stat.S_IWRITE | stat.S_IREAD)


def _guvenli_rmtree(yol: Path) -> None:
    """Kopya ağacını siler: iç bağlar yalnız bağ olarak kalkar, salt okunur dosyalar yazılabilir yapılır."""
    if _bag_mi(yol):
        _bag_sil(yol)
        return
    with os.scandir(yol) as it:
        alt = [e.path for e in it]
    for a in alt:
        if _bag_mi(a):
            _bag_sil(a)
        elif os.path.isdir(a):
            _guvenli_rmtree(Path(a))
        else:
            try:
                os.unlink(a)
            except PermissionError:
                _yazilabilir_yap(a)
                os.unlink(a)
    try:
        os.rmdir(yol)
    except PermissionError:
        _yazilabilir_yap(yol)
        os.rmdir(yol)


# ------------------------------------------------------------------ kaynak ve hedef keşfi
def kaynaklar(kurulum: Path) -> dict[str, Path]:
    """paket/skills altında SKILL.md içeren klasörler (en çok 2 düzey: kendi/, ucuncu/); ad -> yol. Aynı adda ilk bulunan kazanır."""
    kok = Path(kurulum) / KAYNAK_GORELI
    out: dict[str, Path] = {}
    if not kok.is_dir():
        return out

    def tara(klasor: Path, derin: int) -> None:
        try:
            alt = sorted(p for p in klasor.iterdir() if p.is_dir() and not _bag_mi(p) and not p.name.startswith("."))
        except OSError:
            return
        for p in alt:
            if (p / "SKILL.md").is_file():
                out.setdefault(p.name.lower(), p)
            elif derin < 2:
                tara(p, derin + 1)

    tara(kok, 1)
    return {p.name: p for p in out.values()}


def _toml(yol: Path) -> dict:
    try:
        return tomllib.loads(yol.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # ValueError: TOML hatası ya da UTF-8 olmayan (ANSI) dosya
        return {}


def _hesaplar(kurulum: Path) -> list[Path]:
    kayit: list[str] = []
    for ad in ("masa.toml", "masa.local.toml"):
        for h in _toml(Path(kurulum) / ad).get("accounts", []) or []:
            env = h.get("env") if isinstance(h, dict) else None
            if isinstance(env, dict) and env.get("CLAUDE_CONFIG_DIR"):
                kayit.append(str(env["CLAUDE_CONFIG_DIR"]))
    return [Path(os.path.expanduser(os.path.expandvars(k))) for k in kayit]


def hedefler(kurulum: Path, ev: Path, araclar: tuple[str, ...] | None = None) -> list[tuple[str, Path]]:
    """(araç, skills klasörü) listesi, tekrarsız. araclar None: yalnız yapılandırma klasörü zaten var olanlar."""
    ev = Path(ev)
    secili = set(araclar) if araclar is not None else None
    out: list[tuple[str, Path]] = []
    gorulen: set[str] = set()

    def ekle(arac: str, skills: Path, *, varsa: bool) -> None:
        if secili is not None and arac not in secili:
            return
        if (varsa or secili is None) and not skills.parent.is_dir():
            return
        n = _norm(skills)
        if n not in gorulen:
            gorulen.add(n)
            out.append((arac, skills))

    claude = [ev / ".claude"] + _hesaplar(kurulum)
    with contextlib.suppress(OSError):
        claude += sorted(p for p in ev.glob(".claude-*") if p.is_dir())
    for k in claude:
        ekle("claude", k / "skills", varsa=True)  # hesap klasörü yoksa Claude kurulu değil: oluşturma
    codex = os.environ.get("CODEX_HOME")
    if codex:
        ekle("codex", Path(codex) / "skills", varsa=True)
    ortak = ev / ".agents" / "skills"
    if secili is not None:
        ekle("agy", ortak, varsa=False)
        if "codex" in secili and not codex:
            ekle("codex", ortak, varsa=False)
    elif any((ev / d).is_dir() for d in (".agents", ".codex", ".gemini")):
        ekle("agy", ortak, varsa=False)
    ekle("gemini", ev / ".gemini" / "config" / "skills", varsa=True)  # yedek: yalnız zaten varsa
    return out


# ------------------------------------------------------------------ bağ/kopya
def _junction_olustur(kaynak: Path, hedef: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(kaynak), str(hedef))
    else:
        os.symlink(kaynak, hedef, target_is_directory=True)


def _agac_ozeti(kok: Path) -> str:
    h = hashlib.sha256()
    for yol in sorted(p for p in kok.rglob("*") if p.is_file() and p.name != ISARET):
        h.update(yol.relative_to(kok).as_posix().encode())
        with open(yol, "rb") as f:
            for parca in iter(lambda: f.read(1 << 20), b""):
                h.update(parca)
    return h.hexdigest()


def _isaret_oku(klasor: Path) -> dict | None:
    try:
        veri = json.loads((klasor / ISARET).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return veri if isinstance(veri, dict) else None


def _bizim_mi(yol: Path, kurulum: Path) -> str | None:
    """'junction' | 'kopya' (bu kuruluma ait) ya da None (kullanıcının; dokunulmaz)."""
    if _bag_mi(yol):
        h = _bag_hedefi(yol)
        return "junction" if h and _icinde(h, Path(kurulum) / KAYNAK_GORELI) else None
    if yol.is_dir():
        isaret = _isaret_oku(yol)
        if isaret and _norm(isaret.get("kurulum_yolu") or "") == _norm(kurulum):
            # İşaret, kullanıcı kopyayı başka ada kopyalayıp düzenlediğinde de onunla gelir: yalnız işaret yetmez.
            # Klasör adı işaretteki skill'le aynı olmalı ve içerik Masa'nın yazdığı hâlden değişmemiş olmalı;
            # değilse klasör kullanıcınındır (silinmez, yenilenmez, çakışma olarak raporlanır).
            ad = isaret.get("skill")
            if isinstance(ad, str) and ad and ad.casefold() != yol.name.casefold():
                return None
            beklenen = isaret.get("kaynak_sha256")
            try:
                if not isinstance(beklenen, str) or _agac_ozeti(yol) != beklenen:
                    return None
            except OSError:
                return None
            return "kopya"
    return None


def _kopya_yap(kaynak: Path, hedef: Path, kurulum: Path, surum: str) -> None:
    """Geçici klasörde tamamla, sonra yerine koy: yarıda kesilme hedefte yarım skill bırakmaz."""
    tmp = hedef.parent / f"{_TMP_ONEK}{uuid.uuid4().hex}"
    try:
        shutil.copytree(kaynak, tmp, symlinks=True)
        (tmp / ISARET).write_text(json.dumps({
            "masa_surum": surum, "kaynak_sha256": _agac_ozeti(kaynak), "olusturma": _simdi(),
            "kurulum_yolu": str(Path(kurulum)), "skill": hedef.name,
        }, ensure_ascii=False), encoding="utf-8")
        os.rename(tmp, hedef)  # hedef varsa FileExistsError: kullanıcı araya girdiyse ezilmez
    except BaseException:
        if tmp.exists():
            with contextlib.suppress(OSError):
                _guvenli_rmtree(tmp)
        raise


def _bayat_tmp_temizle(klasor: Path) -> None:
    """Önceki yarıda kalmış kopya denemeleri (1 saatten eski); eşzamanlı çalışana dokunmaz."""
    try:
        for p in klasor.iterdir():
            if p.name.startswith((_TMP_ONEK, _ESKI_ONEK)) and not _bag_mi(p) and p.is_dir() \
                    and datetime.now().timestamp() - p.stat().st_mtime > 3600:
                with contextlib.suppress(OSError):
                    _guvenli_rmtree(p)
    except OSError:
        pass


def _bagla_bir(ad: str, kaynak: Path, skills: Path, kurulum: Path, surum: str) -> tuple[str, str | None]:
    """('junction'|'kopya'|'zaten'|'cakisma'|'hata', neden)."""
    hedef = skills / ad
    var = os.path.lexists(hedef)
    if var:
        sahip = _bizim_mi(hedef, kurulum)
        if sahip is None:
            return "cakisma", "mevcut kullanıcı klasörü/bağı korundu"
        if sahip == "junction" and _norm(_bag_hedefi(hedef) or "") == _norm(kaynak) and kaynak.is_dir():
            return "zaten", None
        if sahip == "kopya":
            isaret = _isaret_oku(hedef) or {}
            if isaret.get("kaynak_sha256") == _agac_ozeti(kaynak):
                return "zaten", None
        # eski/başka Masa bağı ya da bayat kopya: yenile
        eski = skills / f"{_ESKI_ONEK}{uuid.uuid4().hex}"
        try:
            os.rename(hedef, eski)
        except OSError as exc:
            return "hata", f"güncellenemedi: {exc}"
        try:
            _bag_sil(eski) if _bag_mi(eski) else _guvenli_rmtree(eski)
        except OSError:
            pass  # .old_skill_* bayat temizlikte kalkar
    try:
        _junction_olustur(kaynak, hedef)
        return "junction", None
    except FileExistsError:
        return "cakisma", "eşzamanlı olarak oluşturuldu; korundu"
    except OSError:
        pass
    try:
        _kopya_yap(kaynak, hedef, kurulum, surum)
        return "kopya", None
    except FileExistsError:
        return "cakisma", "eşzamanlı olarak oluşturuldu; korundu"
    except OSError as exc:
        return "hata", f"yazılamadı: {exc}"


def _ihracat_oku(kurulum: Path) -> dict:
    yol = Path(kurulum) / KAYNAK_GORELI / "IHRACAT.json"
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        return veri if isinstance(veri, dict) else {}
    except (OSError, ValueError):
        return {}


def _algilanan_ev_araclari(ev: Path) -> set[str]:
    bulunan: set[str] = set()
    if (ev / ".claude").is_dir() or any(ev.glob(".claude-*")):
        bulunan.add("claude")
    if os.environ.get("CODEX_HOME") or (ev / ".codex").is_dir():
        bulunan.add("codex")
    if (ev / ".gemini").is_dir() or (ev / ".agents").is_dir():
        bulunan.add("agy")
    if (ev / ".gemini" / "config").is_dir():
        bulunan.add("gemini")
    if (ev / ".config" / "opencode").is_dir() or (ev / ".opencode").is_dir():
        bulunan.add("opencode")
    return bulunan


def _skill_suz(
    kurulum: Path,
    kay: dict[str, Path],
    *,
    profil: str | None,
    etkin_araclar: set[str],
) -> tuple[dict[str, Path], list[dict]]:
    """Profil ve opsiyonel CLI aracına göre bağlanacak skill'leri seçer (fail-closed: gerekli CLI yoksa opsiyonel atlanır)."""
    ihracat = _ihracat_oku(kurulum)
    skills_meta = ihracat.get("skills") if isinstance(ihracat.get("skills"), dict) else {}
    ops_arac = {
        str(k).casefold(): str(v).casefold()
        for k, v in (ihracat.get("opsiyonel_arac") or {}).items()
        if isinstance(k, str) and isinstance(v, str)
    }
    profiller = {
        str(k).casefold(): {str(x).casefold() for x in v}
        for k, v in (ihracat.get("profiller") or {}).items()
        if isinstance(k, str) and isinstance(v, list)
    }
    for k, v in VARSAYILAN_PROFILLER.items():
        profiller.setdefault(k, set(v))

    profil_cf = profil.casefold() if profil else None
    izinli_kendi = profiller.get(profil_cf) if profil_cf else None

    secilen: dict[str, Path] = {}
    atlanan: list[dict] = []
    for ad, kaynak in sorted(kay.items()):
        cf = ad.casefold()
        alt = kaynak.parent.name.casefold()
        meta = skills_meta.get(cf) if isinstance(skills_meta.get(cf), dict) else {}
        opsiyonel_mi = alt == "opsiyonel" or bool(meta.get("opsiyonel")) or cf in ops_arac
        if opsiyonel_mi:
            gerekli = str(meta.get("gerekli_arac") or ops_arac.get(cf) or "").casefold()
            if not gerekli or gerekli not in etkin_araclar:
                atlanan.append({"skill": ad, "gerekli_arac": gerekli or None, "neden": "gerekli CLI algılanmadı/seçilmedi"})
                continue
        elif izinli_kendi is not None and alt == "kendi" and cf not in izinli_kendi:
            continue
        secilen[ad] = kaynak
    return secilen, atlanan


def bagla_tum(
    kurulum: Path,
    ev: Path | None = None,
    *,
    araclar: tuple[str, ...] | None = None,
    surum: str = "0",
    profil: str | None = None,
    algilanan_araclar: tuple[str, ...] | None = None,
) -> dict:
    """Tüm uygun skill'leri hedeflere bağlar (idempotent); kaydı `skill-baglar.json`a yazar ve özeti döner."""
    kurulum = Path(os.path.abspath(kurulum))
    sonuc: dict = {"zaman": _simdi(), "profil": profil, "baglar": [], "cakismalar": [], "atlanan_opsiyonel": [], "hatalar": []}
    if not (kurulum / KAYNAK_GORELI).is_dir():
        return sonuc  # skill paketi yok: ev dizinine hiç dokunma
    if onceki_proje := _kayit_oku(kurulum).get("proje_baglar"):
        sonuc["proje_baglar"] = onceki_proje
    ev = Path(ev) if ev else Path(os.environ.get("USERPROFILE") or Path.home())
    if algilanan_araclar is not None:
        etkin_araclar = {a.casefold() for a in algilanan_araclar}
    elif araclar is not None:
        etkin_araclar = {a.casefold() for a in araclar}
    else:
        etkin_araclar = _algilanan_ev_araclari(ev)
    kay, atlanan = _skill_suz(kurulum, kaynaklar(kurulum), profil=profil, etkin_araclar=etkin_araclar)
    sonuc["atlanan_opsiyonel"] = atlanan
    for arac, skills in hedefler(kurulum, ev, araclar):
        try:
            skills.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            sonuc["hatalar"].append({"arac": arac, "hedef": str(skills), "neden": f"klasör açılamadı: {exc}"})
            continue
        _bayat_tmp_temizle(skills)
        try:
            for girdi in skills.iterdir():  # kaynağı kalmamış eski Masa bağları (skill güncellemede kalktı)
                if girdi.name.lower() not in {a.lower() for a in kay} and _bizim_mi(girdi, kurulum):
                    _kaldir_bir(girdi, kurulum)
        except OSError:
            pass
        for ad, kaynak in sorted(kay.items()):
            tur, neden = _bagla_bir(ad, kaynak, skills, kurulum, surum)
            kayit = {"skill": ad, "arac": arac, "hedef": str(skills / ad), "kaynak": str(kaynak)}
            if tur == "cakisma":
                sonuc["cakismalar"].append({**kayit, "neden": neden})
            elif tur == "hata":
                sonuc["hatalar"].append({**kayit, "neden": neden})
            else:
                sonuc["baglar"].append({**kayit, "tur": "junction" if tur == "zaten" and _bag_mi(skills / ad) else
                                        ("kopya" if tur == "zaten" else tur)})
    _kayit_yaz(kurulum, sonuc)
    return sonuc


PROJE_HEDEFLERI = (Path(".claude") / "skills", Path(".agents") / "skills")


def proje_bagla(kurulum: Path, proje: Path, *, profil: str | None = None, surum: str = "0", ev: Path | None = None) -> dict:
    """Profildeki skill'leri tek bir kod deposunun `.claude/skills` ve `.agents/skills` klasörlerine bağlar (idempotent).

    Kullanıcının aynı adlı klasörü/bağı ezilmez; opsiyonel CLI skill'i yalnız ilgili araç ev dizininde algılanırsa bağlanır.
    """
    kurulum = Path(os.path.abspath(kurulum))
    proje = Path(os.path.abspath(proje))
    sonuc: dict = {"proje": str(proje), "profil": profil, "baglar": [], "cakismalar": [], "hatalar": []}
    if not (kurulum / KAYNAK_GORELI).is_dir() or not proje.is_dir():
        return sonuc
    ev = Path(ev) if ev else Path(os.environ.get("USERPROFILE") or Path.home())
    kay, _atlanan = _skill_suz(kurulum, kaynaklar(kurulum), profil=profil, etkin_araclar=_algilanan_ev_araclari(ev))
    for goreli in PROJE_HEDEFLERI:
        skills = proje / goreli
        try:
            skills.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            sonuc["hatalar"].append({"hedef": str(skills), "neden": f"klasör açılamadı: {exc}"})
            continue
        for ad, kaynak in sorted(kay.items()):
            tur, neden = _bagla_bir(ad, kaynak, skills, kurulum, surum)
            kayit = {"skill": ad, "hedef": str(skills / ad), "kaynak": str(kaynak)}
            if tur == "cakisma":
                sonuc["cakismalar"].append({**kayit, "neden": neden})
            elif tur == "hata":
                sonuc["hatalar"].append({**kayit, "neden": neden})
            else:
                sonuc["baglar"].append(kayit)
    tum = _kayit_oku(kurulum)
    eski = [b for b in tum.get("proje_baglar", []) if isinstance(b, dict) and b.get("hedef") not in
            {x["hedef"] for x in sonuc["baglar"]}]
    tum["proje_baglar"] = eski + sonuc["baglar"]
    _kayit_yaz(kurulum, tum)
    return sonuc


def _kaldir_bir(yol: Path, kurulum: Path) -> bool:
    """Yalnız aidiyeti kanıtlı girdiyi kaldırır."""
    sahip = _bizim_mi(yol, kurulum)
    try:
        if sahip == "junction":
            _bag_sil(yol)
        elif sahip == "kopya":
            _guvenli_rmtree(yol)
        else:
            return False
    except OSError:
        return False
    return True


def kaldir_tum(kurulum: Path, ev: Path | None = None, *, kuru: bool = False) -> list[str]:
    """Masa'nın bağladığı skill girdilerini kaldırır; kullanıcı skill'lerine ve araç klasörlerine dokunmaz."""
    kurulum = Path(os.path.abspath(kurulum))
    ev = Path(ev) if ev else Path(os.environ.get("USERPROFILE") or Path.home())
    klasorler = [s for _, s in hedefler(kurulum, ev, ARACLAR)]
    kayit = _kayit_oku(kurulum)
    for b in [*kayit.get("baglar", []), *kayit.get("proje_baglar", [])]:
        if isinstance(b, dict) and b.get("hedef"):
            klasorler.append(Path(b["hedef"]).parent)
    silinen: list[str] = []
    gorulen: set[str] = set()
    for skills in klasorler:
        if _norm(skills) in gorulen or not skills.is_dir():
            continue
        gorulen.add(_norm(skills))
        try:
            girdiler = list(skills.iterdir())
        except OSError:
            continue
        for g in girdiler:
            if kuru:
                if _bizim_mi(g, kurulum):
                    silinen.append(str(g))
            elif _kaldir_bir(g, kurulum):
                silinen.append(str(g))
    if not kuru:
        with contextlib.suppress(OSError):
            (kurulum / KAYIT_GORELI).unlink()
    return silinen


def _kayit_oku(kurulum: Path) -> dict:
    try:
        veri = json.loads((Path(kurulum) / KAYIT_GORELI).read_text(encoding="utf-8"))
        return veri if isinstance(veri, dict) else {}
    except (OSError, ValueError):
        return {}


def _kayit_yaz(kurulum: Path, veri: dict) -> None:
    yol = Path(kurulum) / KAYIT_GORELI
    yol.parent.mkdir(parents=True, exist_ok=True)
    tmp = yol.with_name(f"{yol.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
        for deneme in range(40):  # Windows: eşzamanlı yazar/okuyan replace'i kısa süre reddeder
            try:
                os.replace(tmp, yol)
                break
            except PermissionError:
                if deneme == 39:
                    raise
                time.sleep(0.05)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa skill bağlama")
    ap.add_argument("komut", choices=("bagla", "kaldir", "durum", "proje"))
    ap.add_argument("--hedef", type=Path, required=True)
    ap.add_argument("--ev", type=Path, default=None)
    ap.add_argument("--surum", default="0")
    ap.add_argument("--profil", default=None)
    ap.add_argument("--algilanan-arac", action="append", default=None)
    ap.add_argument("--proje", type=Path, default=None, help="proje komutu: skill'lerin bağlanacağı kod deposu")
    a = ap.parse_args(argv)
    if a.komut == "proje":
        if a.proje is None or not a.proje.is_dir():
            print("proje klasörü verilmedi ya da yok (--proje)", file=sys.stderr)
            return 2
        s = proje_bagla(a.hedef, a.proje, profil=a.profil, surum=a.surum, ev=a.ev)
        print(f"baglanan {len(s['baglar'])}, cakisma {len(s['cakismalar'])}, hata {len(s['hatalar'])}")
        return 3 if s["hatalar"] else 0
    if a.komut == "bagla":
        alg = tuple(a.algilanan_arac) if a.algilanan_arac is not None else None
        s = bagla_tum(a.hedef, a.ev, surum=a.surum, profil=a.profil, algilanan_araclar=alg)
        print(f"baglanan {len(s['baglar'])}, cakisma {len(s['cakismalar'])}, hata {len(s['hatalar'])}")
        return 3 if s["hatalar"] else 0
    if a.komut == "kaldir":
        print(f"kaldirilan {len(kaldir_tum(a.hedef, a.ev))}")
        return 0
    print(json.dumps(_kayit_oku(a.hedef), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
