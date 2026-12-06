"""Paket 4.3: günlük bakış kaynak arızaları stderr'e (kaynak adı + hata türü) yazılır; JSON çıktısı değişmez."""

import json
import pathlib
import sys
from unittest.mock import patch

TOOLS_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import daily_brief as db  # noqa: E402


def test_piyasa_kalemi_hatasi_kaynak_ve_turle_loglanir_cikti_ayni(capsys):
    def fetcher():
        raise ValueError("gizli-url-ayrintisi")

    item = db._collect_market_item("usd", "USD/TRY", fetcher, {}, "2026-01-01T00:00:00Z")
    err = capsys.readouterr().err
    assert "kaynak=piyasa:usd" in err and "hata=ValueError" in err
    assert "gizli-url-ayrintisi" not in err  # yalnız tür, ayrıntı/URL yok
    assert item["stale"] is True and item["value"] == 0.0
    json.dumps(item)


def test_piyasa_hata_onceki_degeri_korur_ve_loglar(capsys):
    prev = {"usd": {"key": "usd", "label": "USD/TRY", "value": 30.0, "change_pct": 0.1, "as_of": "x", "stale": False}}

    def fetcher():
        raise OSError("ag yok")

    item = db._collect_market_item("usd", "USD/TRY", fetcher, prev, "now")
    assert item["value"] == 30.0 and item["stale"] is True
    assert "hata=OSError" in capsys.readouterr().err


def test_rss_kaynak_hatasi_kaynak_adiyla_loglanir(capsys):
    with patch.object(db, "http_get", side_effect=TimeoutError("zaman")):
        assert db.fetch_news_from_rss(max_items=3) == []
    err = capsys.readouterr().err
    for name in ("TRT Haber", "AA", "NTV"):
        assert f"kaynak=haber-rss:{name}" in err
    assert "hata=TimeoutError" in err


def test_collect_news_rss_ve_ahbar_arizalari_loglanir(capsys):
    with patch.object(db, "fetch_news_from_rss", side_effect=RuntimeError("x")), \
            patch.object(db, "fetch_news_from_ahbar", side_effect=KeyError("y")):
        assert db.collect_news("yok.json", [], "now") == []
    err = capsys.readouterr().err
    assert "kaynak=haber-rss hata=RuntimeError" in err
    assert "kaynak=haber-ahbar hata=KeyError" in err
