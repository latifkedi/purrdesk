"""P14b daemon Günlük Bakış okuyucusu testleri (eksik dosya, bozuk JSON, şema dışı, bayat, snapshot)."""

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any

import pytest
from starlette.testclient import TestClient

from masa_daemon.app import create_app
from masa_daemon.config import Config
from masa_daemon.vault.daily_brief import MAX_BYTES, DailyBriefReader, read_daily_brief

VAULT_FIXTURE = Path(__file__).parent / "fixtures" / "vault"
T0_MS = int(datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc).timestamp() * 1000)
EXP_MS = int(datetime(2026, 11, 14, 16, 0, tzinfo=timezone.utc).timestamp() * 1000)


def _valid_payload() -> dict[str, Any]:
    return {
        "generated_at": "2026-11-14T08:00:00+00:00",
        "expires_at": "2026-11-14T16:00:00+00:00",
        "news": [
            {
                "title": "Nöromorfik algılayıcılarda yeni mimari",
                "source": "Ahbar",
                "url": "https://example.org/haber/1",
                "published_at": "2026-11-14T07:30:00+00:00",
            },
            {
                "title": "Merkez Bankası faiz kararını açıkladı",
                "source": "TRT Haber",
                "url": "https://www.trthaber.com/haber/ekonomi/1",
                "published_at": "2026-11-14T07:45:00+00:00",
            },
            {
                "title": "Açık kaynak derleyici araç zinciri güncellendi",
                "source": "Hacker News",
                "url": "https://news.ycombinator.com/item?id=1",
                "published_at": "2026-11-14T07:50:00+00:00",
            },
        ],
        "markets": [
            {"key": "XU100", "label": "BIST 100", "value": 9850.25, "change_pct": 1.42, "as_of": "2026-11-14T08:00:00+00:00", "stale": False},
            {"key": "USDTRY", "label": "USD/TRY", "value": 34.52, "change_pct": 0.15, "as_of": "2026-11-14T08:00:00+00:00", "stale": False},
            {"key": "GAUTRY", "label": "Gram Altın", "value": 3025.8, "change_pct": -0.35, "as_of": "2026-11-14T08:00:00+00:00", "stale": False},
            {"key": "BTCUSD", "label": "BTC/USD", "value": 89400.0, "change_pct": 3.1, "as_of": "2026-11-14T08:00:00+00:00", "stale": False},
        ],
    }


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_eksik_dosya_none_doner(tmp_path: Path) -> None:
    missing = tmp_path / "daily-brief.json"
    assert read_daily_brief(missing, now_ms=T0_MS) is None
    assert DailyBriefReader(missing).read(now_ms=T0_MS) is None


@pytest.mark.parametrize(
    "raw_bytes",
    [
        b"",
        b"{bozuk json",
        b"null",
        b"[]",
        b"\xff\xfe\x00\x00",
        b'{"generated_at":"2026-11-14T08:00:00+00:00","expires_at":"2026-11-14T16:00:00+00:00","news":[],"markets":[{"key":"XU100","label":"BIST","value":NaN,"change_pct":0.0,"as_of":"2026-11-14","stale":false},{"key":"USDTRY","label":"USD","value":1.0,"change_pct":0.0,"as_of":"2026-11-14","stale":false},{"key":"GAUTRY","label":"GAU","value":1.0,"change_pct":0.0,"as_of":"2026-11-14","stale":false},{"key":"BTCUSD","label":"BTC","value":1.0,"change_pct":0.0,"as_of":"2026-11-14","stale":false}]}',
    ],
)
def test_bozuk_json_ve_gecersiz_icerik_none_doner(tmp_path: Path, raw_bytes: bytes) -> None:
    f = tmp_path / "daily-brief.json"
    f.write_bytes(raw_bytes)
    assert read_daily_brief(f, now_ms=T0_MS) is None


def test_asiri_buyuk_dosya_reddedilir(tmp_path: Path) -> None:
    f = tmp_path / "daily-brief.json"
    f.write_bytes(b" " * (MAX_BYTES + 10))
    assert read_daily_brief(f, now_ms=T0_MS) is None


def test_semaya_uymayan_veriler_reddedilir(tmp_path: Path) -> None:
    f = tmp_path / "daily-brief.json"

    # 1. Fazladan üst seviye alan (additionalProperties: false)
    d = _valid_payload()
    d["extra"] = 1
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 2. Eksik üst seviye alan
    d = _valid_payload()
    del d["markets"]
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 3. Geçersiz ISO tarih
    d = _valid_payload()
    d["expires_at"] = "yarın"
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 4. 3'ten fazla haber
    d = _valid_payload()
    d["news"].append(copy.deepcopy(d["news"][0]))
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 5. Haberde eksik/boş alan veya fazladan alan
    d = _valid_payload()
    d["news"][0]["title"] = ""
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None
    d = _valid_payload()
    d["news"][0]["extra_field"] = "yasak"
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 6. Piyasada 4 yerine 3 öğe
    d = _valid_payload()
    d["markets"] = d["markets"][:3]
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None

    # 7. Piyasada bool veya str değer
    d = _valid_payload()
    d["markets"][0]["value"] = True
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None
    d = _valid_payload()
    d["markets"][0]["change_pct"] = "1.2"
    assert read_daily_brief(_write_json(f, d), now_ms=T0_MS) is None


def test_taze_ve_bayat_durumlar(tmp_path: Path) -> None:
    f = _write_json(tmp_path / "daily-brief.json", _valid_payload())

    # Taze: expires_at öncesinde ve piyasalar taze
    fresh = read_daily_brief(f, now_ms=T0_MS)
    assert fresh is not None
    assert fresh.stale is False
    assert len(fresh.news) == 3
    assert len(fresh.markets) == 4
    assert fresh.markets[0].key == "XU100"

    # Bayat 1: expires_at geçmiş veya eşit
    stale_by_time = read_daily_brief(f, now_ms=EXP_MS)
    assert stale_by_time is not None
    assert stale_by_time.stale is True

    # Bayat 2: expires_at geçmemiş ama tüm piyasalar stale=True
    d = _valid_payload()
    for m in d["markets"]:
        m["stale"] = True
    _write_json(f, d)
    stale_by_markets = read_daily_brief(f, now_ms=T0_MS)
    assert stale_by_markets is not None
    assert stale_by_markets.stale is True


def test_ws_snapshot_entegrasyonu(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    shutil.copytree(VAULT_FIXTURE, vault_dir)
    data_dir = tmp_path / "data"
    cfg = Config(
        root=tmp_path,
        host="127.0.0.1",
        port=8770,
        vault_root=vault_dir,
        code_root=tmp_path,
        data_dir=data_dir,
        max_terminals=4,
        profiles={},
    )
    app = create_app(cfg, token="test-token")
    headers = {"host": "127.0.0.1:8770"}

    with TestClient(app) as client:
        with client.websocket_connect("/ws/control", headers=headers) as ws:
            ws.send_json({"v": 1, "id": "h1", "cmd": "hello", "data": {"token": "test-token", "protocol_version": 1}})
            assert ws.receive_json()["ok"] is True

            # 1. Dosya yokken daily_brief None döner
            ws.send_json({"v": 1, "id": "s1", "cmd": "snapshot", "data": {}})
            snap1 = ws.receive_json()
            assert snap1["ok"] is True
            assert snap1["data"]["daily_brief"] is None

            # 2. Geçerli dosya yazılınca snapshot içinde gelir
            payload = _valid_payload()
            payload["expires_at"] = "2099-01-01T00:00:00+00:00"
            _write_json(data_dir / "daily-brief.json", payload)
            ws.send_json({"v": 1, "id": "s2", "cmd": "snapshot", "data": {}})
            snap2 = ws.receive_json()
            assert snap2["ok"] is True
            brief = snap2["data"]["daily_brief"]
            assert brief is not None
            assert brief["stale"] is False
            assert len(brief["news"]) == 3
            assert len(brief["markets"]) == 4

            # 3. Dosya yazım sırasında yarım/bozuk olursa son iyi değer korunur (kart kaybolmaz)
            (data_dir / "daily-brief.json").write_text("{bozuk", encoding="utf-8")
            ws.send_json({"v": 1, "id": "s3", "cmd": "snapshot", "data": {}})
            snap3 = ws.receive_json()
            assert snap3["ok"] is True
            assert snap3["data"]["daily_brief"] == brief

            # 4. Dosya tamamen silinirse None döner
            (data_dir / "daily-brief.json").unlink()
            ws.send_json({"v": 1, "id": "s4", "cmd": "snapshot", "data": {}})
            snap4 = ws.receive_json()
            assert snap4["ok"] is True
            assert snap4["data"]["daily_brief"] is None


def test_symlink_ve_dizin_okunmaz(tmp_path: Path) -> None:
    real = _write_json(tmp_path / "gercek.json", _valid_payload())
    link = tmp_path / "daily-brief.json"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("sembolik bağlantı oluşturulamıyor")
    assert read_daily_brief(real, now_ms=T0_MS) is not None
    assert read_daily_brief(link, now_ms=T0_MS) is None
    assert read_daily_brief(tmp_path, now_ms=T0_MS) is None


def test_yarim_dosyada_son_iyi_deger_korunur_ve_bayatlar(tmp_path: Path) -> None:
    f = _write_json(tmp_path / "daily-brief.json", _valid_payload())
    reader = DailyBriefReader(f)
    first = reader.read(now_ms=T0_MS)
    assert first is not None and first.stale is False

    # Yarım kalmış JSON yazımı kartı düşürmemeli
    f.write_text('{"generated_at": "2026-11-14T08:00:00+00:00"', encoding="utf-8")
    kept = reader.read(now_ms=T0_MS + 1000)
    assert kept is not None and kept.stale is False
    assert [m.key for m in kept.markets] == [m.key for m in first.markets]

    # Süre aşımında korunan değer stale=True olarak güncellenmeli
    expired = reader.read(now_ms=EXP_MS)
    assert expired is not None and expired.stale is True
