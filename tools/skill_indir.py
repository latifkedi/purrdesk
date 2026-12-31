"""Purrdesk üçüncü taraf skill indirici (yalnız standart kütüphane).

Kurulum paketine girmeyen (lisansı belirsiz, lisanssız ya da kısıtlı) skill'ler bu katalogdan
kullanıcının kendi bilgisayarına indirilir. Ağ'a yalnız `--skill` ile ve kullanıcı onayından
sonra çıkılır; onaysız (etkileşimsiz) indirme reddedilir.

  python tools/skill_indir.py --liste
  python tools/skill_indir.py --skill unslop --hedef <skills klasörü> [--evet] [--uzerine-yaz]

Güvenlik:
- Yalnız katalogdaki skill adları indirilir; karantina/engelli adlar ve katalog dışı adlar reddedilir.
- Depo arşivindeki TÜM yollar doğrulanır: mutlak yol, sürücü harfi, `..`, ters bölü kaçışı ve
  sembolik bağlantı içeren arşiv tümüyle reddedilir (zip-slip).
- Arşivden yalnız katalogdaki skill alt klasörü çıkarılır; hedef dışına yazılamaz.
- Var olan klasörün üzerine `--uzerine-yaz` olmadan yazılmaz.
- Lisans durumu indirmeden önce ve indirdikten sonra uyarı olarak yazılır.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import stat
import sys
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath

MAKS_INDIRME = 64 * 1024 * 1024  # sıkıştırılmış arşiv üst sınırı
MAKS_ACILMIS = 32 * 1024 * 1024  # açılmış toplam üst sınırı
MAKS_DOSYA = 1000
AD_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
ZAMAN_ASIMI = 30
SURUM = "0.8.10"  # tools/surum.py eşitler (User-Agent)

# Karantinada/engelli bilinen adlar: katalogda olsalar bile asla indirilmez.
YASAK_ADLAR = frozenset({
    "agent-reach",
    "api-anything",
    "reverse-engineer-anything",
    "ruflo",
    "android--android-cli",
    "android--android-profiler",
    "unity--new-unity-project",
    "unity--unity-cli",
    "unity--unity-package-management",
    "scenario--scenario-godot-expert",
    "scenario--scenario-roblox-data",
    "scenario--scenario-unity-pipeline-automation",
})

_ANTHROPIC = "https://github.com/anthropics/skills"
_ANTHROPIC_COMMIT = "ca45fc496a3436251f191354091d557da31c15b5"
_UNITY = "https://github.com/Unity-Technologies/skills"
_UNITY_COMMIT = "ba28c24fc7e569fa0fd5b6bf16ab2bb0acef0594"
_UNITY_LISANS = "Unity-Companion (yalnız Unity projelerinde kullanım; yeniden dağıtılamaz)"
_MATTPOCOCK = "https://github.com/mattpocock/skills"
_PONYTAIL = "https://github.com/dietrichgebert/ponytail"
_PONYTAIL_COMMIT = "96608e078b2d5ea607c5c3b8b5a54d1c1fba6846"
_LISANSSIZ = "lisans belirtilmemiş (kullanım koşulları depo sahibine aittir)"

# Statik katalog: ad -> depo, sabitlenmiş commit (varsa), isteğe bağlı alt klasör, lisans notu.
# `yol` boşsa arşivde `<ad>/SKILL.md` içeren en kısa klasör otomatik bulunur.
KATALOG: dict[str, dict[str, str]] = {
    # Unity-Technologies/skills — 9 skill (Unity Companion License)
    **{
        ad: {"repo": _UNITY, "commit": _UNITY_COMMIT, "yol": "", "lisans": _UNITY_LISANS}
        for ad in (
            "build-live-game",
            "implement-in-app-purchases",
            "levelplay-unity-integration",
            "optimize-audio",
            "optimize-text-mesh-pro",
            "optimize-web",
            "ui-imgui",
            "ui-ugui",
            "ui-uitk",
        )
    },
    # mattpocock/skills — 5 skill (lisans dosyası yok)
    "diagnosing-bugs": {"repo": _MATTPOCOCK, "commit": "", "yol": "skills/engineering/diagnosing-bugs", "lisans": _LISANSSIZ},
    "domain-modeling": {"repo": _MATTPOCOCK, "commit": "", "yol": "skills/engineering/domain-modeling", "lisans": _LISANSSIZ},
    "improve-codebase-architecture": {
        "repo": _MATTPOCOCK, "commit": "", "yol": "skills/engineering/improve-codebase-architecture", "lisans": _LISANSSIZ,
    },
    "tdd": {"repo": _MATTPOCOCK, "commit": "", "yol": "skills/engineering/tdd", "lisans": _LISANSSIZ},
    "writing-for-agents": {"repo": _MATTPOCOCK, "commit": "", "yol": "skills/productivity/writing-for-agents", "lisans": _LISANSSIZ},
    # ponytail — 6 skill (lisans dosyası yok)
    **{
        ad: {"repo": _PONYTAIL, "commit": _PONYTAIL_COMMIT, "yol": "", "lisans": _LISANSSIZ}
        for ad in ("ponytail", "ponytail-audit", "ponytail-debt", "ponytail-gain", "ponytail-help", "ponytail-review")
    },
    "i-have-adhd": {
        "repo": "https://github.com/ayghri/i-have-adhd",
        "commit": "1ecea1993b7fce257ffbd686c070948b5e07eda6",
        "yol": "",
        "lisans": _LISANSSIZ,
    },
    "andrej-karpathy-skills": {
        "repo": "https://github.com/multica-ai/andrej-karpathy-skills",
        "commit": "2c606141936f1eeef17fa3043a72095b4765b9c2",
        "yol": "",
        "lisans": "Unspecified / Open Community (açık lisans yok)",
    },
    "doc-coauthoring": {
        "repo": _ANTHROPIC,
        "commit": _ANTHROPIC_COMMIT,
        "yol": "doc-coauthoring",
        "lisans": "lisans dosyası yok (depo geneli Apache-2.0; bu skill klasöründe LICENSE yok)",
    },
}


class IndirmeHatasi(RuntimeError):
    """İndirme/güvenlik kuralı ihlali; skill hedefe yazılmaz."""


def _depo_url(repo: str, commit: str) -> str:
    """GitHub deposu + commit (ya da HEAD) -> codeload zip adresi (yalnız https)."""
    u = urllib.parse.urlparse(repo.strip())
    if u.scheme != "https" or u.netloc.casefold() not in ("github.com", "www.github.com"):
        raise IndirmeHatasi(f"desteklenmeyen depo adresi: {repo!r}")
    parcalar = [p for p in u.path.split("/") if p]
    if len(parcalar) < 2:
        raise IndirmeHatasi(f"geçersiz GitHub deposu: {repo!r}")
    owner, ad = parcalar[0], parcalar[1].removesuffix(".git")
    ref = commit.strip() or "HEAD"
    return f"https://codeload.github.com/{owner}/{ad}/zip/{ref}"


def _indir(url: str) -> bytes:
    istek = urllib.request.Request(url, headers={"User-Agent": f"purrdesk-skill-indir/{SURUM}"})
    with urllib.request.urlopen(istek, timeout=ZAMAN_ASIMI) as yanit:
        son = yanit.geturl() if hasattr(yanit, "geturl") else url
        if son and not str(son).startswith("https://"):
            raise IndirmeHatasi("indirme https dışına yönlendirildi")
        veri = yanit.read(MAKS_INDIRME + 1)
    if len(veri) > MAKS_INDIRME:
        raise IndirmeHatasi("arşiv çok büyük")
    return veri


def _guvenli_parca(ad: str) -> PurePosixPath:
    """Arşiv üyesi adını doğrular; kaçış/abs/sürücü/`..` varsa reddeder."""
    if not isinstance(ad, str) or not ad or "\x00" in ad:
        raise IndirmeHatasi("arşivde geçersiz üye adı")
    norm = ad.replace("\\", "/")
    if norm.startswith("/") or ":" in norm:
        raise IndirmeHatasi(f"arşivde mutlak/sürücülü yol: {ad!r}")
    parcalar = [p for p in norm.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parcalar):
        raise IndirmeHatasi(f"arşivde yol kaçışı (..): {ad!r}")
    if not parcalar:
        raise IndirmeHatasi(f"arşivde boş yol: {ad!r}")
    return PurePosixPath(*parcalar)


def _uyeleri_dogrula(zf: zipfile.ZipFile) -> dict[PurePosixPath, zipfile.ZipInfo]:
    """TÜM arşiv üyelerini doğrular: zip-slip, mutlak yol, sembolik bağlantı, şifreli üye reddi."""
    uyeler: dict[PurePosixPath, zipfile.ZipInfo] = {}
    toplam = 0
    for info in zf.infolist():
        if info.flag_bits & 0x1:
            raise IndirmeHatasi("arşivde şifreli üye var")
        yol = _guvenli_parca(info.filename)
        mod = (info.external_attr >> 16) & 0o170000
        if mod == stat.S_IFLNK:
            raise IndirmeHatasi(f"arşivde sembolik bağlantı: {info.filename!r}")
        if mod not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise IndirmeHatasi(f"arşivde olağan dışı dosya türü: {info.filename!r}")
        if info.is_dir() or info.filename.replace("\\", "/").endswith("/"):
            continue
        toplam += info.file_size
        if toplam > MAKS_ACILMIS:
            raise IndirmeHatasi("arşiv açılmış boyutu çok büyük")
        if len(uyeler) >= MAKS_DOSYA:
            raise IndirmeHatasi("arşivde çok fazla dosya")
        if yol in uyeler:
            raise IndirmeHatasi(f"arşivde yinelenen üye: {info.filename!r}")
        uyeler[yol] = info
    if not uyeler:
        raise IndirmeHatasi("arşiv boş")
    return uyeler


def _skill_oneki(uyeler: dict[PurePosixPath, zipfile.ZipInfo], ad: str, yol: str) -> PurePosixPath:
    """Arşivde skill alt klasörünün önekini bulur (kök klasör + katalogdaki/otomatik yol)."""
    kokler = {p.parts[0] for p in uyeler}
    if len(kokler) != 1:
        raise IndirmeHatasi("arşivde tek kök klasör bekleniyordu")
    kok = next(iter(kokler))
    if yol.strip():
        parca = [p for p in yol.replace("\\", "/").split("/") if p not in ("", ".")]
        if not parca or ".." in parca:
            raise IndirmeHatasi(f"katalogdaki skill yolu geçersiz: {yol!r}")
        onek = PurePosixPath(kok, *parca)
        if not any(p == onek / "SKILL.md" for p in uyeler):
            raise IndirmeHatasi(f"arşivde skill klasörü bulunamadı: {'/'.join(parca)}")
        return onek
    adaylar = [p.parent for p in uyeler if p.name.casefold() == "skill.md" and p.parent.name.casefold() == ad.casefold()]
    if not adaylar:
        raise IndirmeHatasi(f"arşivde '{ad}' skill klasörü (SKILL.md) bulunamadı")
    return sorted(adaylar, key=lambda p: (len(p.parts), p.as_posix()))[0]


def _cikar(veri: bytes, ad: str, yol: str, hedef: Path) -> Path:
    """Arşivi doğrular ve yalnız skill alt klasörünü geçici klasöre çıkarır; hedefe taşır."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(veri))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError) as exc:
        raise IndirmeHatasi(f"arşiv okunamadı: {type(exc).__name__}") from None
    with zf:
        uyeler = _uyeleri_dogrula(zf)
        onek = _skill_oneki(uyeler, ad, yol)
        secili = [(y, i) for y, i in uyeler.items() if onek in y.parents or y == onek / "SKILL.md"]
        if not secili:
            raise IndirmeHatasi("skill klasöründe dosya yok")
        hedef.mkdir(parents=True, exist_ok=True)
        gecici = hedef / f".{ad}.indir_tmp_{uuid.uuid4().hex[:8]}"
        gecici.mkdir()
        try:
            for y, info in secili:
                rel = y.relative_to(onek)
                cikis = (gecici / Path(*rel.parts)).resolve()
                kok = gecici.resolve()
                if cikis != kok and kok not in cikis.parents:
                    raise IndirmeHatasi(f"hedef dışına yazma denemesi: {y.as_posix()!r}")
                cikis.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as f:
                    parca = f.read(MAKS_ACILMIS + 1)
                if len(parca) > MAKS_ACILMIS:
                    raise IndirmeHatasi("açılmış dosya çok büyük")
                cikis.write_bytes(parca)
            son = hedef / ad
            if son.exists():
                shutil.rmtree(son)
            gecici.rename(son)
            return son
        except Exception:
            shutil.rmtree(gecici, ignore_errors=True)
            raise


def _uyari(ad: str, bilgi: dict[str, str]) -> None:
    print(f"[lisans uyarısı] {ad}: {bilgi['lisans']}")
    print("[lisans uyarısı] Bu skill Purrdesk kurulum paketinde gelmez; lisans ve kullanım koşullarına uymak kullanıcının sorumluluğundadır.")


def _liste() -> int:
    print(f"İndirilebilir üçüncü taraf skill'ler ({len(KATALOG)}):")
    for ad in sorted(KATALOG):
        b = KATALOG[ad]
        kisa = b["commit"][:10] if b["commit"] else "HEAD"
        print(f"  {ad:<32} {kisa:<12} {b['lisans']}")
        print(f"    {b['repo']}")
    print("\nNot: Bu skill'ler açık lisansı olmadığı ya da kısıtlı lisanslı olduğu için kurulum paketine girmez.")
    return 0


def _onay_al(ad: str) -> bool:
    try:
        cevap = input(f"'{ad}' skill'ini indirmek istiyor musunuz? (evet/hayır): ")
    except (EOFError, OSError):
        return False
    return cevap.strip().casefold() in ("evet", "e", "yes", "y")


def indir(ad: str, hedef: Path, *, evet: bool = False, uzerine_yaz: bool = False) -> Path:
    ad = ad.strip()
    if ad in YASAK_ADLAR:
        raise IndirmeHatasi(f"'{ad}' karantina/engelli listede; indirilemez")
    if not AD_RE.match(ad):
        raise IndirmeHatasi(f"geçersiz skill adı: {ad!r}")
    if ad not in KATALOG:
        raise IndirmeHatasi(f"'{ad}' indirici kataloğunda yok (--liste ile bakın)")
    bilgi = KATALOG[ad]
    hedef = Path(hedef)
    son = hedef / ad
    if son.exists() and not uzerine_yaz:
        raise IndirmeHatasi(f"hedefte '{ad}' zaten var: {son} (üzerine yazmak için --uzerine-yaz)")
    _uyari(ad, bilgi)
    if not evet and not _onay_al(ad):
        raise IndirmeHatasi("kullanıcı onayı yok; indirme iptal edildi")
    url = _depo_url(bilgi["repo"], bilgi["commit"])
    print(f"[indir] {url}")
    veri = _indir(url)
    cikti = _cikar(veri, ad, bilgi["yol"], hedef)
    _uyari(ad, bilgi)
    print(f"[tamam] {ad} -> {cikti}")
    return cikti


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Purrdesk üçüncü taraf skill indirici (onaylı, güvenli çıkarma)")
    ap.add_argument("--liste", action="store_true", help="indirilebilir skill kataloğunu listele")
    ap.add_argument("--skill", help="indirilecek skill adı")
    ap.add_argument("--hedef", help="skill'lerin konulacağı skills klasörü")
    ap.add_argument("--evet", action="store_true", help="onay sorusunu sormadan indir (açık onay)")
    ap.add_argument("--uzerine-yaz", action="store_true", help="hedefte var olan skill klasörünün üzerine yaz")
    a = ap.parse_args(argv)
    if a.liste:
        return _liste()
    if not a.skill or not a.hedef:
        ap.error("--skill ve --hedef birlikte verilmeli (ya da --liste)")
    try:
        indir(a.skill, Path(a.hedef), evet=a.evet, uzerine_yaz=a.uzerine_yaz)
    except IndirmeHatasi as exc:
        print(f"[hata] {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"[hata] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
