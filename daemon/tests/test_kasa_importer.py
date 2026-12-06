"""Kasa çoklu format içe aktarma testleri: Bitwarden parolalı şifreli JSON (PBKDF2 + Argon2id),
1Password .1pux + CSV, Chrome/Edge CSV, TOTP/çoklu URL/özel alan/klasör eşlemesi, güvenli silme.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

from masa_daemon import protocol as p
from masa_daemon.kasa import importer as imp
from masa_daemon.kasa.service import KasaService
from masa_daemon.ws_control import ControlError

FAST = {"t": 1, "m_kib": 8192, "p": 1}
ANA_PAROLA = "sahte-kasa-ana-parola-test-42!"
EXPORT_PW = "disa-aktarim-parola-test-99!"
SITE_SIFRE = "test-site-sifre-Aa1!"


class FakeClip:
    def __init__(self) -> None:
        self.text: str | None = None

    def copy(self, text: str) -> None:
        self.text = text

    def clear_if(self, expected: str) -> bool:
        if self.text == expected:
            self.text = None
            return True
        return False


def _G(svc: KasaService, action: str, target: str = "") -> str:
    return svc.grants.issue(action, target)


@pytest.fixture
def svc(tmp_path: Path) -> KasaService:
    clip = FakeClip()
    s = KasaService(
        tmp_path,
        clipboard=lambda: clip,
        kdf=FAST,
        protect=lambda b: b"P" + b,
        unprotect=lambda b: b[1:],
    )
    s.setup(p.KasaSetupParams(password=ANA_PAROLA, grant=_G(s, "setup")))
    return s


def _build_bw_encrypted(payload: dict, password: str, *, kdf_type: int = 0) -> dict:
    """Test için geçerli Bitwarden parola korumalı dışa aktarım JSON'ı üretir."""
    salt_str = "bw-test-salt-0123456789abcdef"
    salt_bytes = salt_str.encode("utf-8")
    if kdf_type == 0:
        iterations = 1000
        master_key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, iterations, dklen=32)
        extra = {"kdfIterations": iterations}
    else:
        salt_hash = hashlib.sha256(salt_bytes).digest()
        master_key = Argon2id(
            salt=salt_hash, length=32, iterations=2, lanes=1, memory_cost=16 * 1024,
        ).derive(password.encode("utf-8"))
        extra = {"kdfIterations": 2, "kdfMemory": 16, "kdfParallelism": 1}

    enc_key = HKDFExpand(algorithm=hashes.SHA256(), length=32, info=b"enc").derive(master_key)
    mac_key = HKDFExpand(algorithm=hashes.SHA256(), length=32, info=b"mac").derive(master_key)

    def _enc_type2(plain: bytes) -> str:
        iv = b"\x11" * 16
        padder = sym_padding.PKCS7(128).padder()
        padded = padder.update(plain) + padder.finalize()
        enc = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).encryptor()
        ct = enc.update(padded) + enc.finalize()
        mac = hmac.new(mac_key, iv + ct, hashlib.sha256).digest()
        return (
            "2."
            + base64.b64encode(iv).decode("ascii")
            + "|"
            + base64.b64encode(ct).decode("ascii")
            + "|"
            + base64.b64encode(mac).decode("ascii")
        )

    return {
        "encrypted": True,
        "passwordProtected": True,
        "salt": salt_str,
        "kdfType": kdf_type,
        **extra,
        "encKeyValidation_DO_NOT_EDIT": _enc_type2(b"validation-ok"),
        "data": _enc_type2(json.dumps(payload).encode("utf-8")),
    }


def _sample_bw_payload() -> dict:
    return {
        "folders": [{"id": "f1", "name": "Geliştirme"}],
        "items": [
            {
                "type": 1,
                "name": "Örnek Portal",
                "folderId": "f1",
                "notes": "İki URL ve özel alan var",
                "fields": [
                    {"name": "Müşteri No", "value": "M-1234", "type": 0},
                    {"name": "PIN", "value": "9876", "type": 1},
                ],
                "login": {
                    "uris": [
                        {"uri": "https://portal.example.com/login"},
                        {"uri": "https://alt.example.org/auth"},
                        {"uri": "androidapp://com.example.app"},
                    ],
                    "username": "kullanici-ornek",
                    "password": SITE_SIFRE,
                    "totp": "jbsw y3dp ehpk 3pxp",
                },
            },
            {"type": 2, "name": "Güvenli Not", "notes": "atlanmalı"},
        ],
    }


@pytest.mark.parametrize("kdf_type", [0, 1])
def test_bitwarden_parolali_sifreli_json_cozme_ve_esleme(tmp_path: Path, svc: KasaService, kdf_type: int):
    enc_doc = _build_bw_encrypted(_sample_bw_payload(), EXPORT_PW, kdf_type=kdf_type)
    src = tmp_path / f"bw-enc-{kdf_type}.json"
    src.write_text(json.dumps(enc_doc), encoding="utf-8")

    # Yanlış parola: net hata, parola sızmaz.
    with pytest.raises(ControlError) as bad:
        svc.import_file(p.KasaImportParams(
            path=str(src), export_password="yanlis-parola-gizli", grant=_G(svc, "import", str(src)),
        ))
    assert bad.value.code == "bad_request"
    assert "yanlis-parola-gizli" not in bad.value.message

    # Doğru parola: çoklu URL, TOTP normalize, özel alan, klasör eşlemesi ve güvenli silme önerisi.
    res = svc.import_file(p.KasaImportParams(
        path=str(src), export_password=EXPORT_PW, grant=_G(svc, "import", str(src)),
    ))
    assert (res.added, res.skipped_non_login, res.total) == (1, 1, 2)
    assert res.detected_format == "bitwarden_encrypted_json"
    assert res.can_delete_source is True
    assert "güvenli sil" in res.secure_delete_hint.lower()

    entries = svc.list(p.KasaListParams(grant=_G(svc, "list"))).entries
    assert len(entries) == 1
    e = entries[0]
    assert (e.name, e.host, e.folder, e.has_totp, e.has_notes) == (
        "Örnek Portal", "portal.example.com", "Geliştirme", True, True,
    )
    assert e.url_count == 3 and e.custom_field_count == 2

    # İkincil URL alan adı da lookup ve fill_candidates ile eşleşmeli.
    lk = svc.lookup(p.KasaLookupParams(host="alt.example.org"))
    assert lk.exists is True and "Örnek Portal" in lk.names
    cands = svc.fill_candidates(p.KasaFillCandidatesParams(url="https://alt.example.org/signin"))
    assert cands.has_entry is True and len(cands.candidates) == 1
    # Ayrıştırıcının doğrudan döndürdüğü kayıtta normalize TOTP, çoklu URL ve özel alanlar eksiksizdir.
    parsed = imp.parse_file(src, fmt="auto", export_password=EXPORT_PW)
    raw_entry = parsed.entries[0]
    assert raw_entry["totp"] == "JBSWY3DPEHPK3PXP"
    assert raw_entry["urls"] == [
        "https://portal.example.com/login",
        "https://alt.example.org/auth",
        "androidapp://com.example.app",
    ]
    assert len(raw_entry["custom_fields"]) == 2


def test_bitwarden_hesap_sifreli_reddedilir(tmp_path: Path):
    src = tmp_path / "bw-account.json"
    src.write_text(json.dumps({
        "encrypted": True,
        "encKeyValidation_DO_NOT_EDIT": "2.iv|ct|mac",
        "items": [],
    }), encoding="utf-8")
    with pytest.raises(imp.ImportError_) as err:
        imp.parse_file(src, fmt="auto")
    assert "hesap-şifreli" in str(err.value)
    assert "Parola korumalı" in str(err.value)


def _write_1pux(path: Path, data: dict) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("export.data", json.dumps(data).encode("utf-8"))
    path.write_bytes(buf.getvalue())


def test_1password_1pux_ice_aktarma(tmp_path: Path, svc: KasaService):
    data = {
        "accounts": [{
            "vaults": [{
                "attrs": {"name": "Kişisel Kasa"},
                "items": [
                    {
                        "categoryUuid": "001",
                        "overview": {
                            "title": "Bulut Hesabı",
                            "url": "https://app.example.com",
                            "urls": [
                                {"label": "ana", "url": "https://app.example.com/login"},
                                {"label": "yedek", "url": "https://eu.example.net"},
                                {"label": "mobil", "url": "androidapp://com.example.cloud"},
                            ],
                            "tags": ["Üretim"],
                        },
                        "details": {
                            "notesPlain": "Not satırı",
                            "loginFields": [
                                {"designation": "username", "value": "kullanici-1p"},
                                {"designation": "password", "value": SITE_SIFRE},
                            ],
                            "sections": [{
                                "title": "Ek",
                                "fields": [
                                    {"title": "Tek kullanımlık", "value": {"totp": "otpauth://totp/Ex?secret=JBSWY3DPEHPK3PXP"}},
                                    {"title": "Yedek Kod", "value": {"concealed": "ABCD-1234"}},
                                    {"title": "Bölge", "value": {"string": "eu-west"}},
                                ],
                            }],
                        },
                    },
                    {"categoryUuid": "003", "overview": {"title": "Güvenli Not"}, "details": {}},
                ],
            }],
        }],
    }
    src = tmp_path / "export.1pux"
    _write_1pux(src, data)

    res = svc.import_file(p.KasaImportParams(path=str(src), grant=_G(svc, "import", str(src))))
    assert (res.added, res.skipped_non_login, res.total) == (1, 1, 2)
    assert res.detected_format == "1password_1pux"

    e = svc.list(p.KasaListParams(grant=_G(svc, "list"))).entries[0]
    assert (e.name, e.host, e.username, e.has_totp, e.url_count, e.custom_field_count) == (
        "Bulut Hesabı", "app.example.com", "kullanici-1p", True, 4, 2,
    )
    assert e.folder == "Kişisel Kasa"
    assert svc.lookup(p.KasaLookupParams(host="eu.example.net")).exists is True


def test_1password_1pux_zip_bombasi_siniri(tmp_path: Path):
    src = tmp_path / "buyuk.1pux"
    with zipfile.ZipFile(src, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("export.data", b"0" * (imp.MAX_IMPORT_BYTES + 1024))
    with pytest.raises(imp.ImportError_, match="büyük"):
        imp.parse_file(src, fmt="auto")


def test_1password_csv_ve_chrome_csv_ice_aktarma(tmp_path: Path, svc: KasaService):
    # 1Password CSV (BOM + çok satırlı not + TOTP + Tags + özel sütun)
    onep_csv = (
        "Title,Url,Username,Password,OTPAuth,Notes,Tags,Kurtarma\r\n"
        f'"Kod Depo","https://git.example.com","kullanici-git","{SITE_SIFRE}","jbsw y3dp","satır 1\nsatır 2","İş;Önemli","kod-42"\r\n'
    )
    p1 = tmp_path / "1p.csv"
    p1.write_bytes(b"\xef\xbb\xbf" + onep_csv.encode("utf-8"))
    r1 = svc.import_file(p.KasaImportParams(path=str(p1), grant=_G(svc, "import", str(p1))))
    assert r1.added == 1 and r1.detected_format == "1password_csv"

    # Chrome / Edge CSV
    chrome_csv = (
        "name,url,username,password,note\r\n"
        f'"Tarayıcı Site","https://shop.example.org/giris","alici-ornek","{SITE_SIFRE}","Tarayıcı notu"\r\n'
        '"Parolasız","https://bos.example.org","u","",""\r\n'
    )
    p2 = tmp_path / "chrome-passwords.csv"
    p2.write_text(chrome_csv, encoding="utf-8")
    r2 = svc.import_file(p.KasaImportParams(path=str(p2), grant=_G(svc, "import", str(p2))))
    assert (r2.added, r2.skipped_invalid, r2.detected_format) == (1, 1, "chrome_csv")

    entries = svc.list(p.KasaListParams(grant=_G(svc, "list"))).entries
    by_name = {e.name: e for e in entries}
    assert by_name["Kod Depo"].has_totp is True
    assert by_name["Kod Depo"].custom_field_count == 1
    assert by_name["Kod Depo"].folder == "İş;Önemli"
    assert by_name["Tarayıcı Site"].host == "shop.example.org"
    assert by_name["Tarayıcı Site"].has_notes is True


def test_totp_normalizasyonu():
    assert imp.normalize_totp("  jbsw y3dp-ehpk 3pxp ") == "JBSWY3DPEHPK3PXP"
    assert imp.normalize_totp("otpauth://totp/Test?secret=ABC") == "otpauth://totp/Test?secret=ABC"
    assert imp.normalize_totp("steam://JBSWY3DP") == "steam://JBSWY3DP"
    assert imp.normalize_totp("") == ""
    assert imp.normalize_totp(None) == ""


def test_guvenli_silme_uzerine_sifir_yazar_ve_kaldirir(tmp_path: Path, svc: KasaService):
    src = tmp_path / "chrome.csv"
    src.write_text(
        f"name,url,username,password,note\nSite,https://del.example.com,u,{SITE_SIFRE},\n",
        encoding="utf-8",
    )
    res = svc.import_file(p.KasaImportParams(path=str(src), grant=_G(svc, "import", str(src))))
    assert res.added == 1 and res.can_delete_source is True and src.exists()

    # Dosyayı güvenli sil çağrısı dosyayı kaldırır ve source_pending kapanır.
    svc.delete_source(p.KasaPathParams(path=str(src)))
    assert not src.exists()
    assert svc.status().source_pending is False
    # Aynı yol tekrar istenirse artık beklenmiyor hatası.
    with pytest.raises(ControlError):
        svc.delete_source(p.KasaPathParams(path=str(src)))
    assert os.path.exists(src) is False


def test_tek_basina_vekil_karakter_kaydi_gecersiz_sayar_ve_kasa_yazimi_cokmez():
    raw = '{"items":[{"type":1,"name":"a\ud800","login":{"password":"x","uris":[]}},' \
          '{"type":1,"name":"ok","login":{"password":"y","uris":[]}}]}'
    parsed = imp.parse_json(raw)
    assert parsed.skipped_invalid == 1 and len(parsed.entries) == 1
