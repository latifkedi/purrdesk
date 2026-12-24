"""Masa güncelleme yarıda kesilme kütüğü (U2): `data/kurulum/guncelleme.json` + geçici dosya temizliği.

Yalnız standart kütüphane kullanır. Yazımlar `kurulum_adim.atomik_yaz` ile atomiktir; sıra numarası (`sira`)
monotonik arttığı için saat geri gitmesi kütüğü yanıltmaz.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import guncelle_sistem as gs  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402

KUTUK_SEMA = 1
KUTUK_GORELI = Path("data") / "kurulum" / "guncelleme.json"
ESKI_MANIFEST_GORELI = Path("data") / "kurulum" / "guncelleme-eski-manifest.json"

ASAMA_BASLADI = "basladi"
ASAMA_YEDEK = "yedek_alindi"
ASAMA_TASIYOR = "dosyalar_tasiniyor"
ASAMA_YETIM = "yetimler_temizleniyor"
ASAMA_TAMAM = "tamamlandi"
ASAMA_GERI = "geri_alindi"
ASAMA_HATA = "hata"
BITMIS_ASAMALAR = frozenset({ASAMA_TAMAM, ASAMA_GERI})


def kutuk_yolu(hedef: Path) -> Path:
    return Path(hedef) / KUTUK_GORELI


def eski_manifest_yolu(hedef: Path) -> Path:
    return Path(hedef) / ESKI_MANIFEST_GORELI


def kutuk_oku(hedef: Path) -> dict | None:
    """Kütüğü okur; yoksa None. Bozuksa `.bozuk` olarak saklar ve None döner."""
    yol = kutuk_yolu(hedef)
    if not yol.is_file():
        return None
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict) or not isinstance(veri.get("durum"), str):
            raise ValueError("şema dışı güncelleme kütüğü")
        return veri
    except (OSError, ValueError):
        with contextlib.suppress(OSError):
            os.replace(yol, yol.with_name(yol.name + ".bozuk"))
        return None


def kutuk_yaz(hedef: Path, kayit: dict) -> dict:
    """Sıra numarasını artırıp kütüğü atomik yazar."""
    guncel = dict(kayit)
    guncel["surum"] = KUTUK_SEMA
    guncel["sira"] = int(guncel.get("sira") or 0) + 1
    guncel["zaman"] = ka.simdi()
    ka.atomik_yaz(kutuk_yolu(hedef), guncel)
    return guncel


def yeni_kutuk(
    *,
    islem_id: str,
    eski_surum: str | None,
    yeni_surum: str | None,
    kaynak: Path | None,
) -> dict:
    return {
        "surum": KUTUK_SEMA,
        "islem_id": islem_id,
        "sira": 0,
        "durum": ASAMA_BASLADI,
        "eski_surum": eski_surum,
        "yeni_surum": yeni_surum,
        "kaynak": str(kaynak) if kaynak is not None else None,
        "yedek_db": None,
        "tamamlanan_dosyalar": [],
        "kullanici_yedekleri": [],
        "eski_dosyalar": [],
        "silinen_yetimler": [],
        "hata": None,
        "zaman": ka.simdi(),
    }


def kutuk_yarim_veya_bozuk_mu(hedef: Path) -> bool:
    """Kütük dosyası varsa ve yarımsa ya da okunamıyorsa True (dosyayı taşımaz/değiştirmez)."""
    yol = kutuk_yolu(hedef)
    if not yol.exists():
        return False
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if not isinstance(veri, dict) or not isinstance(veri.get("durum"), str):
        return True
    return yarim_kalmis_mi(veri)


def yarim_kalmis_mi(kayit: dict | None) -> bool:
    return kayit is not None and kayit.get("durum") not in BITMIS_ASAMALAR


def eski_manifest_sakla(hedef: Path, eski_manifest: dict | None) -> None:
    yol = eski_manifest_yolu(hedef)
    if eski_manifest is None:
        with contextlib.suppress(OSError):
            yol.unlink()
        return
    mf.manifest_yaz(yol, eski_manifest)


def eski_manifest_yukle(hedef: Path) -> dict | None:
    yol = eski_manifest_yolu(hedef)
    if not yol.is_file():
        return None
    try:
        return mf.manifest_oku(yol)
    except mf.ManifestHatasi:
        return None


def eski_manifest_temizle(hedef: Path) -> None:
    with contextlib.suppress(OSError):
        eski_manifest_yolu(hedef).unlink()


def gecici_dosyalari_temizle(hedef: Path) -> list[str]:
    """Yarım kalmış `.yeni_<etiket>` staging dosyalarını (tam desen) temizler; `data/` ve `.git/` dışlanır, bağ izlenmez."""
    temizlenen: list[str] = []
    hedef = Path(os.path.abspath(hedef))
    for cur, altlar, adlar in os.walk(hedef, followlinks=False):
        cur_p = Path(cur)
        altlar[:] = [
            a
            for a in altlar
            if a.casefold() not in ("data", ".git", ".venv")
            and not gs.bag_mi(cur_p / a)
        ]
        for ad in adlar:
            if not gs.YENI_GECICI_RE.search(ad):  # yalnız güncelleyicinin ürettiği tam desen
                continue
            p = cur_p / ad
            if gs.bag_mi(p):
                continue
            gs.salt_okunur_kaldir(p)
            with contextlib.suppress(OSError):
                p.unlink()
                temizlenen.append(p.relative_to(hedef).as_posix())
    return temizlenen


def eski_dosyalari_geri_al(
    hedef: Path, eski_dosyalar: list[dict[str, str]], *, yalniz_eksik: bool = False
) -> list[str]:
    """Rollback: `.eski_*` olarak taşınmış dosyaları özgün yerlerine geri koyar.

    `yalniz_eksik`: özgün yolda dosya varsa (yeni sürüm yerleşmiş) dokunmaz; yalnız kaybolmuşları geri getirir.
    """
    geri_alinan: list[str] = []
    kok = Path(os.path.abspath(hedef))
    for kayit in reversed(eski_dosyalar):
        eski_str = kayit.get("eski")
        yol_str = kayit.get("yol")
        if not eski_str or not yol_str:
            continue
        eski_p = Path(os.path.abspath(eski_str))
        hedef_p = Path(os.path.abspath(yol_str))
        if not (gs.yol_icinde(eski_p, kok) and gs.yol_icinde(hedef_p, kok)):
            continue
        if not eski_p.is_file():
            continue
        if yalniz_eksik and hedef_p.exists():
            continue
        if hedef_p.exists():
            gs.salt_okunur_kaldir(hedef_p)
        try:
            gs._replace_dene(eski_p, hedef_p)
        except OSError:
            continue  # kilitli dosya `.eski_` adıyla durur; geri kalanlar yine geri gelir, çağıran manifestle doğrular
        geri_alinan.append(hedef_p.relative_to(kok).as_posix())
    return geri_alinan
