"""Yarım güncelleme onarımı: kilitli tek dosya, kaybolmuş diğer dosyaların geri gelmesini engellememeli."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import guncelle_kutuk as gk  # noqa: E402
import guncelle_sistem as gs  # noqa: E402


def test_kilitli_dosya_digerlerinin_geri_gelmesini_engellemez(tmp_path, monkeypatch):
    hedef = tmp_path / "Program Klasörü" / "Purrdesk"
    (hedef / "daemon").mkdir(parents=True)
    etiket = gs.benzersiz_etiket()
    kayitlar = []
    for ad in ("a.py", "kilitli.dll", "c.py"):
        yol = hedef / "daemon" / ad
        eski = yol.with_name(gs.eski_gecici_adi(ad, etiket))
        eski.write_text(ad, encoding="utf-8")
        kayitlar.append({"yol": str(yol), "eski": str(eski)})
    asil = os.replace

    def replace(kaynak, hedef_):
        if "kilitli.dll" in str(kaynak):
            raise PermissionError(13, "başka süreç kullanıyor", str(kaynak))
        return asil(kaynak, hedef_)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(gs.time, "sleep", lambda _sn: None)
    geri = gk.eski_dosyalari_geri_al(hedef, kayitlar, yalniz_eksik=True)
    assert sorted(geri) == ["daemon/a.py", "daemon/c.py"]
    assert (hedef / "daemon" / "a.py").read_text(encoding="utf-8") == "a.py"
    assert Path(kayitlar[1]["eski"]).is_file()  # kilitli olan kaybolmaz: sonraki --onar yeniden dener
