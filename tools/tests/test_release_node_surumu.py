"""Release iş akışının Node sürümü, ui bağımlılıklarının istediği Node sürümüyle uyuşmalı.

0.6.4'te `release.yml` Node 20 kullanıyordu; jsdom 31 (undici 8 üzerinden) ve vitest 5 Node 22 istiyor.
Sonuç: Windows'ta jsdom kullanan iki ayar testi için vitest işçisi açılamadı ("reading 'bind'"),
757 test geçtiği hâlde kapı düştü ve kurulum işi atlandı. Bu test aynı uyuşmazlığı yerelde yakalar.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

KOK = Path(__file__).resolve().parents[2]
WORKFLOW = KOK / ".github" / "workflows" / "release.yml"
KILIT = KOK / "ui" / "package-lock.json"
PAKET = KOK / "ui" / "package.json"

_ALT = re.compile(r"^\s*(\^|>=|>|~)?\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*$")


def _ci_node_surumleri() -> list[int]:
    metin = WORKFLOW.read_text(encoding="utf-8")
    bulunan = re.findall(r'node-version:\s*["\']?(\d+)', metin)
    return [int(x) for x in bulunan]


def ana_surum_karsilar(aralik: str, ana: int) -> bool | None:
    """`ana` sürümün en yeni yaması bu engines aralığını karşılıyor mu?

    setup-node'a yalnız ana sürüm ("22") verildiği için o çizginin en yenisi kurulur; bu yüzden
    alt sürüm sınırları (^22.22.2 gibi) ana sürüm düzeyinde değerlendirilir. Çözülemeyen aralıkta None.
    """
    for parca in aralik.split("||"):
        m = _ALT.match(parca)
        if not m:
            return None
        op, x = m.group(1), int(m.group(2))
        if op in (">=", ">"):
            if x < ana or (op == ">=" and x == ana):
                return True
            if op == ">" and x == ana and (m.group(3) or m.group(4)):
                return True
        elif op in ("^", "~", None):
            if x == ana:
                return True
    return False


def test_ana_surum_karsilar_ornekleri():
    assert ana_surum_karsilar("^22.22.2 || ^24.15.0 || >=26.0.0", 22) is True
    assert ana_surum_karsilar("^22.22.2 || ^24.15.0 || >=26.0.0", 20) is False
    assert ana_surum_karsilar(">=22.19.0", 20) is False
    assert ana_surum_karsilar(">=22.19.0", 24) is True
    assert ana_surum_karsilar("20 || >=22", 22) is True
    assert ana_surum_karsilar("^20.19.0 || >=22.12.0", 22) is True
    assert ana_surum_karsilar(">=v12.22.7", 22) is True
    assert ana_surum_karsilar("garip aralik", 22) is None


def test_release_tek_node_ana_surumu_kullanir():
    surumler = _ci_node_surumleri()
    assert surumler, "release.yml içinde node-version bulunamadı"
    assert len(set(surumler)) == 1, f"release.yml işleri farklı Node sürümleri kullanıyor: {surumler}"


def test_release_node_surumu_ui_bagimliliklarini_karsilar():
    ana = _ci_node_surumleri()[0]
    kilit = json.loads(KILIT.read_text(encoding="utf-8"))
    uymayan = []
    for yol, bilgi in kilit.get("packages", {}).items():
        engines = bilgi.get("engines")
        if not isinstance(engines, dict) or "node" not in engines:
            continue
        if bilgi.get("optional"):
            continue  # yalnız belirli platformda kurulan ikililer (fsevents vb.)
        if ana_surum_karsilar(engines["node"], ana) is False:
            uymayan.append(f"{yol or 'ui'}: {engines['node']}")
    assert not uymayan, f"release.yml Node {ana} şu paketlerin istediğini karşılamıyor: {uymayan}"


def test_ui_engines_alani_ci_surumunu_kapsar():
    paket = json.loads(PAKET.read_text(encoding="utf-8"))
    aralik = paket.get("engines", {}).get("node")
    assert aralik, "ui/package.json engines.node alanı yok; yerelde yanlış Node ile koşu fark edilmez"
    assert ana_surum_karsilar(aralik, _ci_node_surumleri()[0]) is True
