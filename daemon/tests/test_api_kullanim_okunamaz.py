"""API kullanım sayaçları: açılışta okunamayan ya da bozuk `api_usage.json` boş dosyayla ezilmez."""

import errno
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import api_accounts as api

HESAP = SimpleNamespace(id="api-1", provider="openai", base_url="", budget_usd=10.0)
SIMDI = 1_800_000_000_000


@pytest.fixture
def dosya(tmp_path):
    yol = tmp_path / "api_usage.json"
    ay = {api.month_key(SIMDI): {"calls": 5, "in": 1, "out": 1, "cost": 9.0, "unpriced": 0}}
    yol.write_text(json.dumps({"accounts": {"api-1": {"paid_ack": True, "auto_pause": True, "months": ay},
                                             "api-2": {"paid_ack": True}}}),
                   encoding="utf-8")
    return yol


def _okunamaz(m, yol: Path) -> None:
    asil = Path.read_text

    def oku(self, *a, **k):
        if self == yol:
            raise PermissionError(errno.EACCES, "dosya başka süreçte açık")
        return asil(self, *a, **k)
    m.setattr(Path, "read_text", oku)


def test_acilista_okunamayan_sayac_sifirlanmaz(tmp_path, dosya, monkeypatch):
    once = dosya.read_bytes()
    with monkeypatch.context() as m:
        _okunamaz(m, dosya)
        st = api.configure(tmp_path, tmp_path, lambda: SIMDI)
        with pytest.raises(OSError):
            api.set_paused(HESAP, True)
        st.drop("api-2")  # hesap silme düşmez; kaydı dosya okununca silinir
    assert dosya.read_bytes() == once
    api.record_usage(HESAP, "model", 1, 1)
    hesaplar = json.loads(dosya.read_text(encoding="utf-8"))["accounts"]
    assert set(hesaplar) == {"api-1"}
    a = hesaplar["api-1"]
    assert a["auto_pause"] is True and a["months"][api.month_key(SIMDI)] == {
        "calls": 6, "in": 2, "out": 2, "cost": 9.0, "unpriced": 1}


@pytest.mark.parametrize("icerik", ['{"accounts": {"api-1"', "[]"])
def test_bozuk_sayac_dosyasi_kenara_alinir(tmp_path, dosya, icerik):
    dosya.write_text(icerik, encoding="utf-8")
    api.configure(tmp_path, tmp_path, lambda: SIMDI)
    api.set_auto_pause(HESAP, True)
    assert (tmp_path / "api_usage.json.bozuk").read_text(encoding="utf-8") == icerik
    assert json.loads(dosya.read_text(encoding="utf-8"))["accounts"]["api-1"]["auto_pause"] is True
