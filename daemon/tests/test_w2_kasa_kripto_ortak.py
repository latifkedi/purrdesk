"""W2 grup 2: kasa kriptosu tek kaynak (parola_kripto) — geri uyumluluk ve biçim eşitliği.

Altın dosya `fixtures/kasa/kasa_v1_eski_bicim.json` ortaklamadan ÖNCEKİ kasa/crypto.py ile üretildi (sahte parola,
hızlı KDF). Yeni modül onu açabilmeli; yeni yazılan dosya da `cryptography` ile bağımsız olarak çözülebilmeli.
"""

import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from masa_daemon import parola_kripto as pk
from masa_daemon.kasa import crypto

ALTIN = Path(__file__).parent / "fixtures" / "kasa" / "kasa_v1_eski_bicim.json"
ESKI_PAROLA = "Sahte-Eski-Parola-ğüşİöç-1"
FAST = {"t": 1, "m_kib": 8192, "p": 1}


def test_eski_bicim_kasa_dosyasi_yeni_ortak_modulle_acilir():
    env = crypto.parse(ALTIN.read_bytes())
    data = crypto.decrypt(env, crypto.derive_key(ESKI_PAROLA, env.kdf))
    e = data["entries"][0]
    assert e["name"] == "Örnek Site" and e["password"] == "sahte-site-sifresi-1"
    with pytest.raises(crypto.KasaAuthError):
        crypto.decrypt(env, crypto.derive_key(ESKI_PAROLA + "x", env.kdf))


def test_eski_dosya_yeniden_yazilip_tekrar_acilir(tmp_path):
    env = crypto.parse(ALTIN.read_bytes())
    key = crypto.derive_key(ESKI_PAROLA, env.kdf)
    yeni = crypto.encrypt(crypto.decrypt(env, key), key, env.kdf, env.settings)
    hedef = tmp_path / "kasa.json"
    crypto.atomic_write(hedef, yeni)
    env2 = crypto.parse(hedef.read_bytes())
    assert env2.nonce != env.nonce  # her yazımda yeni nonce
    assert crypto.decrypt(env2, crypto.derive_key(ESKI_PAROLA, env2.kdf))["entries"][0]["id"] == "e1"


def test_yeni_dosya_cryptography_ile_bagimsiz_cozulur():
    """Bayt biçimi değişmedi: alan adları + base64 + başlık AAD, doğrudan Argon2id/AES-GCM ile çözülür."""
    kdf = crypto.KdfParams.new(**FAST)
    blob = crypto.encrypt({"entries": []}, crypto.derive_key(ESKI_PAROLA, kdf), kdf, {"idle_minutes": 5})
    obj = json.loads(blob)
    k = obj["kdf"]
    anahtar = Argon2id(salt=base64.b64decode(k["salt"]), length=32, iterations=k["t"], lanes=k["p"],
                       memory_cost=k["m_kib"]).derive(ESKI_PAROLA.encode("utf-8"))
    aad = json.dumps({x: obj[x] for x in ("format", "version", "kdf", "settings")}, sort_keys=True,
                     separators=(",", ":"), ensure_ascii=True).encode("ascii")
    duz = AESGCM(anahtar).decrypt(base64.b64decode(obj["nonce"]), base64.b64decode(obj["ciphertext"]), aad)
    assert json.loads(duz) == {"entries": []}


def test_kasa_anahtari_parola_kripto_ile_ayni():
    kdf = crypto.KdfParams.new(**FAST)
    assert bytes(crypto.derive_key(ESKI_PAROLA, kdf)) == pk.anahtar_turet(ESKI_PAROLA, kdf.salt, kdf.ortak())


def test_kasa_siki_kdf_siniri_korunur_ortak_genis_sinir_kasaya_sizmaz():
    """parola_kripto 1 GiB/t10/p16'ya izin verir; kasa başlığında 256 MiB/t8/p8 üstü yine reddedilir."""
    kdf = crypto.KdfParams.new(**FAST)
    obj = json.loads(crypto.encrypt({}, crypto.derive_key(ESKI_PAROLA, kdf), kdf, {}))
    for alan, deger in (("t", 9), ("m_kib", 512 * 1024), ("p", 9)):
        bozuk = json.loads(json.dumps(obj))
        bozuk["kdf"][alan] = deger
        with pytest.raises(crypto.KasaFormatError):
            crypto.parse(json.dumps(bozuk).encode())


def test_parola_uzunluk_kurali_kasada_dar_arsivde_genis():
    kdf = crypto.KdfParams.new(**FAST)
    with pytest.raises(ValueError, match="8-1024"):
        crypto.derive_key("kisa", kdf)
    with pytest.raises(ValueError, match="8-1024"):
        crypto.derive_key("a" * 1025, kdf)
    assert len(pk.anahtar_turet("kisa", kdf.salt, kdf.ortak())) == 32  # arşiv kısa parolayı kabul eder
    with pytest.raises(ValueError):
        pk.anahtar_turet("", kdf.salt, kdf.ortak())
    with pytest.raises(ValueError, match="geçersiz karakter"):
        pk.parola_bayt("abc\ud800defgh")


def test_parola_kripto_masa_daemon_ice_aktarmaz():
    """tools/tasi.py modülü pakete tek başına kopyalar: masa_daemon'a bağımlılık eklenmemeli."""
    kaynak = Path(pk.__file__).read_text(encoding="utf-8")
    assert "masa_daemon" not in "\n".join(s for s in kaynak.splitlines() if s.startswith(("import", "from")))
