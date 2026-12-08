"""W2-H kasa dosya biçimi: ana parola → Argon2id → AES-256-GCM; taşınabilir tek dosya (makineye bağlı değil).

Biçim (UTF-8 JSON): {"format", "version", "kdf": {alg, salt, t, m_kib, p}, "settings": {...}, "nonce", "ciphertext"}.
Başlık (format/version/kdf/settings) AES-GCM ek verisi (AAD) olarak doğrulanır: başlığa dokunmak çözmeyi bozar.
Her yazımda yeni rastgele 12 baytlık nonce; tuz kasa ömrü boyunca sabit (parola değişince yenilenir).
Yazım atomik: geçici dosya + fsync + os.replace; önceki sağlam sürüm `.yedek` olarak kalır.

Hata metinleri hiçbir zaman parola ya da içerik taşımaz.

Kripto tek kaynak (W2-P ile ortaklama): Argon2id, NFC parola ve AES-256-GCM `masa_daemon.parola_kripto`dadır
(taşınabilir arşivle aynı ilkeller). Bu modül yalnız kasanın JSON zarfını (alan adları, base64, başlık AAD), kasaya
özgü sıkı KDF sınırlarını (KDF_BOUNDS, parola_kripto'nunkinden dar) ve atomik yazımı tutar. Bayt düzeyinde biçim
ortaklamadan önceki sürümle aynıdır (geri uyumluluk testi: tests/fixtures/kasa/kasa_v1_eski_bicim.json).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from masa_daemon import parola_kripto as pk

FORMAT = "masa-kasa"
VERSION = 1
KEY_LEN = 32
NONCE_LEN = 12
SALT_LEN = 16
MAX_FILE_BYTES = 64 * 1024 * 1024
# RFC 9106 §4 ikinci öneri (64 MiB, t=3, p=4): ~0,1-0,3 sn
DEFAULT_KDF = {"t": 3, "m_kib": 64 * 1024, "p": 4}
# Değiştirilmiş başlıkla bellek/zaman tüketme (DoS) saldırısına karşı sınırlar (denetim 1 D3: üst sınır
# 1 GiB/t10/p16'dan 256 MiB/t8/p8'e indi; tek açma denemesi zayıf makinede de birkaç saniyeyi geçmesin)
KDF_BOUNDS = {"t": (1, 8), "m_kib": (8 * 1024, 256 * 1024), "p": (1, 8)}
PASSWORD_MIN = 8
PASSWORD_MAX = 1024


class KasaFormatError(Exception):
    """Dosya kasa biçiminde değil, kesik ya da bozuk (parola sınanmadan anlaşılır)."""


class KasaAuthError(Exception):
    """Doğrulama etiketi tutmadı: yanlış parola ya da içerik bozulmuş (ayırt edilemez)."""


def normalize_password(password: str) -> bytes:
    """NFC: aynı Türkçe/emoji parola farklı klavye/IME ile farklı kod noktası dizisi üretse de aynı anahtar."""
    return pk.parola_bayt(password, en_az=PASSWORD_MIN, en_cok=PASSWORD_MAX)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: Any, *, length: int | None = None) -> bytes:
    if not isinstance(text, str):
        raise KasaFormatError("alan metin değil")
    try:
        raw = base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError):
        raise KasaFormatError("base64 bozuk") from None
    if length is not None and len(raw) != length:
        raise KasaFormatError("alan uzunluğu yanlış")
    return raw


@dataclass(frozen=True)
class KdfParams:
    salt: bytes
    t: int = DEFAULT_KDF["t"]
    m_kib: int = DEFAULT_KDF["m_kib"]
    p: int = DEFAULT_KDF["p"]

    @staticmethod
    def new(t: int | None = None, m_kib: int | None = None, p: int | None = None) -> KdfParams:
        return KdfParams(secrets.token_bytes(SALT_LEN), t or DEFAULT_KDF["t"], m_kib or DEFAULT_KDF["m_kib"],
                         p or DEFAULT_KDF["p"])

    def weaker_than(self, t: int, m_kib: int, p: int) -> bool:
        """Denetim 1 D3: başlıktaki parametre hedeften zayıfsa açılışta yeni parametreyle yeniden şifrelenir."""
        return self.t < t or self.m_kib < m_kib or self.p < p

    def to_json(self) -> dict[str, Any]:
        return {"alg": "argon2id", "salt": _b64(self.salt), "t": self.t, "m_kib": self.m_kib, "p": self.p}

    @staticmethod
    def from_json(obj: Any) -> KdfParams:
        if not isinstance(obj, dict) or obj.get("alg") != "argon2id":
            raise KasaFormatError("kdf desteklenmiyor")
        vals: dict[str, int] = {}
        for key, (lo, hi) in KDF_BOUNDS.items():
            v = obj.get(key)
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise KasaFormatError(f"kdf parametresi sınır dışı: {key}")
            vals[key] = v
        if vals["m_kib"] < 8 * vals["p"]:
            raise KasaFormatError("kdf parametresi sınır dışı: m_kib")
        return KdfParams(_unb64(obj.get("salt"), length=SALT_LEN), **vals)

    def ortak(self) -> dict[str, Any]:
        """parola_kripto KDF sözlüğü (aynı Argon2id parametreleri, yalnız alan adları farklı)."""
        return {"ad": "argon2id", "bellek_kib": self.m_kib, "tur": self.t, "serit": self.p}


def derive_key(password: str, kdf: KdfParams) -> bytearray:
    try:
        key = pk.anahtar_turet(password, kdf.salt, kdf.ortak(), en_az=PASSWORD_MIN, en_cok=PASSWORD_MAX)
    except pk.BicimHatasi as exc:  # KDF_BOUNDS dar olduğundan normalde buraya gelinmez
        raise KasaFormatError(str(exc)) from None
    return bytearray(key)


def wipe(buf: bytearray | None) -> None:
    """Anahtar tamponunu yerinde sıfırlar (Python'da kopyaların tümü silinemez; elden gelen bu)."""
    if buf is not None:
        for i in range(len(buf)):
            buf[i] = 0


def _aad(header: dict[str, Any]) -> bytes:
    return json.dumps({k: header[k] for k in ("format", "version", "kdf", "settings")},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


@dataclass
class Envelope:
    kdf: KdfParams
    settings: dict[str, Any]
    nonce: bytes
    ciphertext: bytes

    def header(self) -> dict[str, Any]:
        return {"format": FORMAT, "version": VERSION, "kdf": self.kdf.to_json(), "settings": self.settings}


def parse(raw: bytes) -> Envelope:
    if len(raw) > MAX_FILE_BYTES:
        raise KasaFormatError("kasa dosyası çok büyük")
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise KasaFormatError("kasa dosyası okunamadı (kesik ya da bozuk)") from None
    if not isinstance(obj, dict) or obj.get("format") != FORMAT:
        raise KasaFormatError("Purrdesk kasa dosyası değil")
    version = obj.get("version")
    if type(version) is not int or version != VERSION:  # denetim 1 D5: true == 1 kabul edilmesin
        raise KasaFormatError("kasa sürümü desteklenmiyor")
    settings = obj.get("settings")
    if not isinstance(settings, dict):
        raise KasaFormatError("ayar bölümü bozuk")
    ct = _unb64(obj.get("ciphertext"))
    if len(ct) < 16:
        raise KasaFormatError("şifreli içerik kesik")
    return Envelope(KdfParams.from_json(obj.get("kdf")), settings, _unb64(obj.get("nonce"), length=NONCE_LEN), ct)


def decrypt(env: Envelope, key: bytearray) -> dict[str, Any]:
    try:
        plain = pk.ac(bytes(key), env.nonce + env.ciphertext, _aad(env.header()))
    except pk.ParolaHatasi:
        raise KasaAuthError("parola yanlış ya da kasa bozuk") from None
    except pk.BicimHatasi:
        raise KasaFormatError("şifreli içerik kesik") from None
    try:
        data = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise KasaFormatError("çözülen içerik bozuk") from None
    finally:
        del plain
    if not isinstance(data, dict):
        raise KasaFormatError("çözülen içerik bozuk")
    return data


def encrypt(payload: dict[str, Any], key: bytearray, kdf: KdfParams, settings: dict[str, Any]) -> bytes:
    env = Envelope(kdf, settings, b"", b"")
    plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    blob = pk.muhurle(bytes(key), plain, _aad(env.header()))  # nonce(12) + şifreli metin + etiket
    del plain
    nonce, ct = blob[:NONCE_LEN], blob[NONCE_LEN:]
    out = {**env.header(), "nonce": _b64(nonce), "ciphertext": _b64(ct)}
    return json.dumps(out, ensure_ascii=True, indent=1).encode("ascii")


def backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".yedek")


def atomic_write(path: Path, data: bytes, *, backup_current: bool = True) -> None:
    """Geçici dosya + fsync + os.replace. `backup_current`: var olan dosya (çözülebildiği sınanmış sürüm) önce
    `.yedek` olur; ana dosya bozuksa çağıran False verir ki sağlam yedeğin üstüne bozuk kopya yazılmasın."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    bak_tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.yedek.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if backup_current and path.exists():
            with open(path, "rb") as src, open(bak_tmp, "wb") as dst:
                dst.write(src.read())
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(bak_tmp, backup_path(path))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
        bak_tmp.unlink(missing_ok=True)
