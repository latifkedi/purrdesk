"""İçe aktarma: UTC yazılmış saat kullanıcının kendi gününe düşer (CI geliştirme saat dilimiyle, UTC+3, koşar)."""

import datetime

from masa_daemon.importer.ayristiricilar import _parse_iso_day


def test_utc_saat_yerel_gune_cevrilir():
    for saat in (0, 23):  # UTC'nin iki yanındaki dilimlerde de günün bir ucu kayar
        yerel = datetime.datetime(2026, 3, 2, saat, 30)
        utc = yerel.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.123Z")
        assert _parse_iso_day(utc) == "2026-03-02", utc
    assert _parse_iso_day("2026-03-01T23:30:00") == "2026-03-01"  # dilimsiz saat (Telegram) zaten yereldir
    assert _parse_iso_day("2026-03-01") == "2026-03-01"
    assert _parse_iso_day("2026-13-01T00:00:00Z") is None
