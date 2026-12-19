"""İmza anahtarı (TAURI_SIGNING_PRIVATE_KEY) yokken release iş akışı düşmemeli, imzasız önizleme üretmeli.

0.6.3 ve 0.6.4'te `build-windows` işi anahtar yoksa `exit 1` ile kırmızı kalıyordu; yerel `tools/derle.py`
ise aynı durumda `createUpdaterArtifacts=false` ile imzasız kurulum üretir. İş akışı artık aynı yolu izler.
"""
from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"


def _adimlar() -> list[dict]:
    veri = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return veri["jobs"]["build-windows"]["steps"]


def _adim(adimlar: list[dict], parca: str) -> dict:
    bulunan = [a for a in adimlar if parca in a.get("name", "")]
    assert len(bulunan) == 1, f"'{parca}' adlı tek adım beklenirdi: {[a.get('name') for a in bulunan]}"
    return bulunan[0]


def test_imza_denetimi_isi_dusurmez_ve_cikti_verir():
    adim = _adim(_adimlar(), "Check signing secret")
    assert adim.get("id") == "imza"
    betik = adim["run"]
    assert "exit 1" not in betik and "Write-Error" not in betik
    assert "imzali=false" in betik and "imzali=true" in betik
    assert "createUpdaterArtifacts\":false" in betik.replace(" ", "")


def test_imzali_ve_imzasiz_derleme_birbirini_disliyor():
    adimlar = _adimlar()
    imzali = _adim(adimlar, "Build signed")
    imzasiz = _adim(adimlar, "Build unsigned")
    assert imzali["if"].replace(" ", "") == "steps.imza.outputs.imzali=='true'"
    assert imzasiz["if"].replace(" ", "") == "steps.imza.outputs.imzali!='true'"
    assert "TAURI_SIGNING_PRIVATE_KEY" in imzali["env"]
    assert "TAURI_SIGNING_PRIVATE_KEY" not in imzasiz.get("env", {})
    assert imzali["with"]["includeUpdaterJson"] is True
    assert imzasiz["with"]["includeUpdaterJson"] is False
    assert imzasiz["with"]["releaseDraft"] is True
    assert "data/tauri-imzasiz.json" in imzasiz["with"]["args"]
    assert "data/tauri-release-overlay.json" in imzasiz["with"]["args"]


def test_imza_denetimi_derlemeden_once():
    adlar = [a.get("name", "") for a in _adimlar()]
    denetim = next(i for i, ad in enumerate(adlar) if "Check signing secret" in ad)
    derleme = next(i for i, ad in enumerate(adlar) if "Build signed" in ad)
    assert denetim < derleme
