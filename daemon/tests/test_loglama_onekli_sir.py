"""daemon.log süzgeci: önekli sır adları ve repr ile basılmış (çift ters bölülü) vault yolu."""

import json
import logging

from masa_daemon.loglama import JsonlFormatter, _Redact, maskele


def _kayit(msg: str) -> logging.LogRecord:
    return logging.LogRecord("masa.deneme", logging.WARNING, __file__, 1, msg, None, None)


def test_onekli_sirlar_gunluge_gecmez():
    kayit = _kayit("DB_PASSWORD=sahte-deger1 \"cloud-access-key\": \"sahte-deger2\" yol=/tmp/a")
    _Redact("").filter(kayit)
    assert "sahte-deger" not in kayit.getMessage()
    assert "yol=/tmp/a" in kayit.getMessage()
    satir = json.loads(JsonlFormatter().format(_kayit("SERVIS_API_KEY=sahte-deger3")))
    assert "sahte-deger" not in satir["msg"]


def test_repr_ile_basilan_vault_yolu_maskelenir():
    kok = "C:\\Kullanicilar\\kisi\\defter"
    hata = f"{OSError(13, 'izin yok', kok + chr(92) + 'not.md')}"
    assert "kisi" in hata and "kisi" not in maskele(hata, vault_root=kok)
