"""Kasa veri kaybı ve yanlış eşleşme denetimi: geçici okunamayan dosya, saat geri alınması, içe aktarımda aynı
girişin ek bilgisi, paylaşımlı barındırma alan adları. Tüm parolalar açıkça sahtedir."""

import errno
import json
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.kasa import crypto
from masa_daemon.kasa.alan_adi import registrable
from masa_daemon.kasa.service import KasaService, verify_fill_origin
from masa_daemon.ws_control import ControlError

FAST = {"t": 1, "m_kib": 8192, "p": 1}
ANA = "sahte-ana-parola-1"
SIFRE = "sahte-site-sifresi"


class SahtePano:
    def set_text(self, text: str) -> int:
        return 1

    def clear_if(self, seq: int) -> bool:
        return True


def yeni(tmp_path: Path) -> KasaService:
    return KasaService(tmp_path, clipboard=SahtePano, kdf=FAST, protect=lambda b: b"P" + b, unprotect=lambda b: b[1:])


@pytest.fixture
def svc(tmp_path):
    s = yeni(tmp_path)
    s.setup(p.KasaSetupParams(password=ANA, grant=s.grants.issue("setup", "")))
    yield s
    s.lock()


def giris(ad: str, adresler: list[str], kullanici: str = "kisi", *, notlar=None, totp=None, alanlar=None) -> dict:
    return {"type": 1, "name": ad, "notes": notlar, "fields": alanlar or [],
            "login": {"username": kullanici, "password": SIFRE, "totp": totp, "uris": [{"uri": u} for u in adresler]}}


def aktar(svc: KasaService, tmp_path: Path, kayitlar: list[dict]) -> p.KasaImportResult:
    src = tmp_path / "indir" / "bw.json"
    src.parent.mkdir(exist_ok=True)
    src.write_text(json.dumps({"encrypted": False, "folders": [], "items": kayitlar}), encoding="utf-8")
    return svc.import_file(p.KasaImportParams(path=str(src), grant=svc.grants.issue("import", str(src))))


def kayitlar(svc: KasaService) -> list[dict]:
    return svc._read()["entries"]


# ---------------------------------------------------------------- geçici okunamayan dosya

def _okunamaz(monkeypatch, yol: Path, hata: OSError | None = None) -> None:
    asil = Path.read_bytes

    def oku(self):
        if self == yol:
            raise hata or PermissionError(errno.EACCES, "dosya başka süreçte açık")
        return asil(self)
    monkeypatch.setattr(Path, "read_bytes", oku)


def test_ana_dosya_gecici_okunamazsa_eski_yedek_ustune_yazilmaz(tmp_path, svc, monkeypatch):
    aktar(svc, tmp_path, [giris("A", ["https://a.example"])])
    aktar(svc, tmp_path, [giris("B", ["https://b.example"])])  # yedekte yalnız A var
    svc.lock()
    once = svc.path.read_bytes()
    with monkeypatch.context() as m:
        _okunamaz(m, svc.path)
        with pytest.raises(ControlError) as e:
            svc.unlock(p.KasaUnlockParams(password=ANA))
        assert e.value.code == "busy"
    assert svc.path.read_bytes() == once
    svc.unlock(p.KasaUnlockParams(password=ANA))
    assert {k["name"] for k in kayitlar(svc)} == {"A", "B"}


def test_gecici_okunamayan_dosya_hatirlanan_kilidi_silmez(svc, monkeypatch):
    svc.lock()
    svc.unlock(p.KasaUnlockParams(password=ANA, remember=True))
    svc.lock()
    for yol in (svc.path, svc.remember_path):
        with monkeypatch.context() as m:
            _okunamaz(m, yol)
            with pytest.raises(ControlError) as e:
                svc.unlock_remembered(p.KasaGrantParams(grant=svc.grants.issue("unlock_remembered", "")))
            assert e.value.code == "busy"
        assert svc.remember_path.exists()
    assert svc.unlock_remembered(p.KasaGrantParams(grant=svc.grants.issue("unlock_remembered", ""))).unlocked


def test_yedek_okunamazken_yanlis_parola_yine_deneme_sayilir(svc, monkeypatch):
    svc.lock()
    with monkeypatch.context() as m:
        _okunamaz(m, crypto.backup_path(svc.path))
        with pytest.raises(ControlError) as e:
            svc.unlock(p.KasaUnlockParams(password="yanlis-parola"))
    assert e.value.code == "unauthorized" and svc._attempts()[0] == 1


def test_disk_hasarinda_yedekten_acma_surer(tmp_path, svc, monkeypatch):
    aktar(svc, tmp_path, [giris("A", ["https://a.example"])])
    aktar(svc, tmp_path, [giris("B", ["https://b.example"])])
    svc.lock()
    with monkeypatch.context() as m:
        _okunamaz(m, svc.path, OSError(errno.EIO, "bozuk sektör"))
        assert svc.unlock(p.KasaUnlockParams(password=ANA)).recovered
    assert {k["name"] for k in kayitlar(svc)} == {"A"}


# ---------------------------------------------------------------- bekleme süresi ve saat

def test_saat_geri_alininca_kasa_yillarca_kilitli_kalmaz(svc):
    svc.lock()
    simdi = [2_000_000_000.0]  # saat yanlışlıkla ileride
    svc.wall = lambda: simdi[0]
    for _ in range(3):
        with pytest.raises(ControlError):
            svc.unlock(p.KasaUnlockParams(password="yanlis-parola"))
    simdi[0] = 1_800_000_000.0  # saat düzeltildi
    assert svc.status().retry_after_ms <= 2_000
    with pytest.raises(ControlError) as e:  # bekleme atlanmaz, yalnız makul süreye iner
        svc.unlock(p.KasaUnlockParams(password=ANA))
    assert e.value.code == "busy"
    simdi[0] += 3
    assert svc.unlock(p.KasaUnlockParams(password=ANA)).unlocked


# ---------------------------------------------------------------- içe aktarım: aynı giriş, ek bilgi

def test_yinelenen_giriste_ek_bilgi_kaybolmaz(tmp_path, svc):
    aktar(svc, tmp_path, [giris("A", ["https://a.example"])])
    alan = {"name": "kurtarma", "value": "sahte-kod", "type": 1}
    r = aktar(svc, tmp_path, [giris("A", ["https://a.example", "https://b.example"], notlar="sahte not",
                                    totp="JBSWY3DPEHPK3PXP", alanlar=[alan])])
    assert (r.added, r.duplicates) == (0, 1)
    [k] = kayitlar(svc)
    assert k["notes"] == "sahte not" and k["totp"] == "JBSWY3DPEHPK3PXP"
    assert k["hosts"] == ["a.example", "b.example"] and k["urls"] == ["https://a.example", "https://b.example"]
    assert k["custom_fields"] == [{"name": "kurtarma", "value": "sahte-kod", "type": "hidden"}]


def test_celisen_not_ayri_kayit_olur_ve_yeniden_aktarim_cogaltmaz(tmp_path, svc):
    dosya = [giris("Posta", ["https://a.example"], notlar="birinci"), giris("Video", ["https://a.example"], notlar="ikinci")]
    r = aktar(svc, tmp_path, dosya)
    assert (r.added, r.duplicates) == (2, 0)
    assert {k["notes"] for k in kayitlar(svc)} == {"birinci", "ikinci"}
    r = aktar(svc, tmp_path, dosya)
    assert (r.added, r.duplicates) == (0, 2) and len(kayitlar(svc)) == 2


# ---------------------------------------------------------------- site eşleştirme

@pytest.mark.parametrize(("kayit", "sayfa"), [
    ("kisi.blogspot.com.tr", "baskasi.blogspot.com.tr"),
    ("kisi.blogspot.de", "baskasi.blogspot.de"),
    ("kisi.trycloudflare.com", "baskasi.trycloudflare.com"),
    ("kisi.ngrok-free.dev", "baskasi.ngrok-free.dev"),
    ("kisi.s3.eu-central-1.amazonaws.com", "baskasi.s3.eu-central-1.amazonaws.com"),
    ("kisi.blob.core.windows.net", "baskasi.blob.core.windows.net"),
    ("kisi.s3-website-us-east-1.amazonaws.com", "baskasi.s3-website-us-east-1.amazonaws.com"),
    ("kisi.z6.web.core.windows.net", "baskasi.z6.web.core.windows.net"),
    ("kisi-1.a.run.app", "baskasi-1.a.run.app"),
    ("kisi-1.europe-west1.run.app", "baskasi-1.europe-west1.run.app"),
])
def test_paylasimli_barindirmada_baska_kiracinin_sayfasina_sifre_verilmez(kayit, sayfa):
    with pytest.raises(ControlError):
        verify_fill_origin(f"https://{sayfa}/giris", kayit)
    assert verify_fill_origin(f"https://{kayit}/giris", kayit) == (kayit, registrable(kayit))


@pytest.mark.parametrize(("kayit", "sayfa"), [
    ("ornek.com.tr", "giris.ornek.com.tr"), ("ornek.com", "hesap.ornek.com"),
    ("console.aws.amazon.com", "signin.aws.amazon.com"), ("s3foo.s3.amazonaws.com", "s3foo.s3.amazonaws.com"),
])
def test_ayni_sitenin_alt_alani_eslesmeye_devam_eder(kayit, sayfa):
    assert verify_fill_origin(f"https://{sayfa}/giris", kayit)[0] == sayfa
