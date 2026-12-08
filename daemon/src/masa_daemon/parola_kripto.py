"""Parolayla şifreleme ilkelleri (madde 14 kasa + madde 18 taşınabilir arşiv ortak): Argon2id + AES-256-GCM.

Bağımsız modül: yalnız `cryptography`ye bağlıdır, masa_daemon'dan hiçbir şey içe aktarmaz (tools/ de kullanır;
`tools/tasi.py` bu dosyayı pakete tek başına kopyalar). Argon2id/AES-GCM'in TEK kaynağı burasıdır: kasa
(`kasa/crypto.py`) yalnız kendi JSON zarf biçimini tutar, ilkelleri buradan alır.

- `anahtar_turet`: Argon2id (RFC 9106). Başlıktan gelen parametreler sınırlanır (kötü niyetli başlık bellek/zaman
  tüketemesin).
- `muhurle` / `ac`: tek kayıtlık şifreleme (nonce 12 bayt + şifreli metin + etiket), kasa kayıtları için.
- `SifreliYazici` / `SifreliOkuyucu`: büyük veri için akış (STREAM yapısı). Parça nonce'u = 7 bayt rastgele önek +
  4 bayt sayaç + 1 bayt son-parça bayrağı; AAD = başlığın SHA-256'sı. Parça sırası değişirse, parça silinirse ya
  da akış kesilirse etiket tutmaz. Yanlış parola ilk parçada (`SifreliOkuyucu` kurulurken) yakalanır.

Biçim: MAGIC(8) | başlık uzunluğu (4, BE) | başlık JSON | parça... (son parça hariç her parça tam `parca`+16 bayt).
Parola hiçbir yere yazılmaz; anahtar yalnız bellekte tutulur.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import struct
import unicodedata
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MAGIC = b"MASAKRP1"
SURUM = 1
ETIKET = 16
VARSAYILAN_KDF = {"ad": "argon2id", "bellek_kib": 65536, "tur": 3, "serit": 4}
VARSAYILAN_PARCA = 1 << 20
_BASLIK_SINIR = 64 * 1024
_SAYAC_SINIR = (1 << 32) - 1


class ParolaHatasi(ValueError):
    """Yanlış parola ya da veri bozulmuş/değiştirilmiş (AES-GCM etiketi tutmadı)."""


class BicimHatasi(ValueError):
    """Dosya Masa şifreli biçiminde değil, sürümü bilinmiyor ya da kesik."""


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def parola_bayt(parola: str, *, en_az: int = 1, en_cok: int | None = None) -> bytes:
    """NFC + UTF-8: aynı Türkçe/emoji parola farklı klavye/IME ile farklı kod noktası dizisi üretse de aynı anahtar.

    `en_az`/`en_cok` NFC sonrası karakter sayısı sınırı (kasa 8-1024 ister; arşiv yalnız boş olmamayı).
    Eşlenmemiş vekil (surrogate) karakter `ValueError` verir; hata metni parolayı taşımaz.
    """
    if not isinstance(parola, str):
        raise ValueError("parola metin olmalı")
    norm = unicodedata.normalize("NFC", parola)
    if not norm:
        raise ValueError("parola boş olamaz")
    if len(norm) < en_az or (en_cok is not None and len(norm) > en_cok):
        raise ValueError(f"parola {en_az}-{en_cok} karakter olmalı" if en_cok else f"parola en az {en_az} karakter olmalı")
    try:
        return norm.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("parola geçersiz karakter içeriyor") from None


def _kdf_denetle(kdf: dict) -> tuple[int, int, int]:
    if kdf.get("ad") != "argon2id":
        raise BicimHatasi("bilinmeyen anahtar türetme yöntemi")
    try:
        bellek, tur, serit = int(kdf["bellek_kib"]), int(kdf["tur"]), int(kdf["serit"])
    except (KeyError, TypeError, ValueError):
        raise BicimHatasi("anahtar türetme parametreleri eksik") from None
    # Üst sınırlar W2-H kasa ile aynı (1 GiB, 10 tur): değiştirilmiş başlık bellek/zaman tüketemesin
    if not (1 <= serit <= 16 and 8 * serit <= bellek <= (1 << 20) and 1 <= tur <= 10):
        raise BicimHatasi("anahtar türetme parametreleri izinli aralığın dışında")
    return bellek, tur, serit


def anahtar_turet(parola: str, tuz: bytes, kdf: dict | None = None, *, en_az: int = 1,
                  en_cok: int | None = None) -> bytes:
    """32 baytlık AES anahtarı. `tuz` en az 16 bayt. `en_az`/`en_cok`: bkz. `parola_bayt`."""
    if len(tuz) < 16:
        raise ValueError("tuz en az 16 bayt olmalı")
    bellek, tur, serit = _kdf_denetle(kdf or VARSAYILAN_KDF)
    ham = parola_bayt(parola, en_az=en_az, en_cok=en_cok)
    return Argon2id(salt=tuz, length=32, iterations=tur, lanes=serit, memory_cost=bellek).derive(ham)


def muhurle(anahtar: bytes, veri: bytes, aad: bytes = b"") -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(anahtar).encrypt(nonce, veri, aad)


def ac(anahtar: bytes, blob: bytes, aad: bytes = b"") -> bytes:
    if len(blob) < 12 + ETIKET:
        raise BicimHatasi("şifreli kayıt kısa")
    try:
        return AESGCM(anahtar).decrypt(blob[:12], blob[12:], aad)
    except InvalidTag:
        raise ParolaHatasi("parola yanlış ya da veri bozuk") from None


def _nonce(onek: bytes, sayac: int, son: bool) -> bytes:
    if sayac > _SAYAC_SINIR:
        raise OverflowError("akış çok uzun")
    return onek + struct.pack(">I", sayac) + (b"\x01" if son else b"\x00")


class SifreliYazici(io.RawIOBase):
    """Yazılan düz veriyi parça parça şifreleyip `cikis`a yazar. `close()` son parçayı yazar (cikis'ı kapatmaz)."""

    def __init__(self, cikis: BinaryIO, parola: str, *, kdf: dict | None = None, parca: int = VARSAYILAN_PARCA,
                 meta: dict | None = None) -> None:
        super().__init__()
        if not 4096 <= parca <= (1 << 26):
            raise ValueError("parça boyutu 4 KiB - 64 MiB arasında olmalı")
        kdf = dict(kdf or VARSAYILAN_KDF)
        tuz, onek = os.urandom(16), os.urandom(7)
        self._anahtar = AESGCM(anahtar_turet(parola, tuz, kdf))
        baslik = json.dumps({"surum": SURUM, "kdf": {**kdf, "tuz": _b64(tuz)}, "onek": _b64(onek), "parca": parca,
                             "meta": meta or {}}, ensure_ascii=True, sort_keys=True).encode("ascii")
        on = MAGIC + struct.pack(">I", len(baslik)) + baslik
        self._aad = hashlib.sha256(on).digest()
        self._cikis, self._onek, self._parca = cikis, onek, parca
        self._tampon = bytearray()
        self._sayac = 0
        self._iptal = False
        cikis.write(on)

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:  # type: ignore[override]
        if self.closed:
            raise ValueError("kapalı akışa yazılamaz")
        mv = memoryview(b).cast("B")
        self._tampon += mv
        while len(self._tampon) > self._parca:  # son parça close()'da: en az 0, en çok `parca` bayt
            self._yaz(bytes(self._tampon[: self._parca]), son=False)
            del self._tampon[: self._parca]
        return len(mv)

    def _yaz(self, veri: bytes, son: bool) -> None:
        self._cikis.write(self._anahtar.encrypt(_nonce(self._onek, self._sayac, son), veri, self._aad))
        self._sayac += 1

    def iptal(self) -> None:
        """Son parçayı YAZMADAN kapatır: yarım akış hiçbir zaman geçerli (kimliği doğrulanmış) arşiv olmaz."""
        self._iptal = True
        self._tampon.clear()
        super().close()

    def __exit__(self, tur, deger, iz):  # type: ignore[override]
        if tur is not None:  # with gövdesi patladı: kesik veri "tamam" diye mühürlenmesin
            self.iptal()
            return None
        return super().__exit__(tur, deger, iz)

    def __del__(self) -> None:  # çöp toplayıcı close() çağırıp son parçayı yazmasın
        try:
            if not self.closed:
                self._iptal = True
                io.RawIOBase.close(self)
        except Exception:  # noqa: BLE001 - yarım kurulmuş nesne; sonlandırıcıda hata yükseltilmez
            pass

    def close(self) -> None:
        if not self.closed and not self._iptal:
            self._yaz(bytes(self._tampon), son=True)
            self._tampon.clear()
        super().close()


def _tam_oku(giris: BinaryIO, n: int) -> bytes:
    """Ham akışlar (parçalı dosya, boru) kısa okuma döndürebilir: n bayt ya da EOF'a kadar okur."""
    parcalar, kalan = [], n
    while kalan > 0:
        b = giris.read(kalan)
        if not b:
            break
        parcalar.append(b)
        kalan -= len(b)
    return b"".join(parcalar)


def baslik_oku(giris: BinaryIO) -> tuple[dict, bytes]:
    """(başlık sözlüğü, AAD). Parola gerektirmez."""
    on = _tam_oku(giris, 12)
    if len(on) < 12 or on[:8] != MAGIC:
        raise BicimHatasi("Purrdesk şifreli arşivi değil")
    (uz,) = struct.unpack(">I", on[8:])
    if not 2 <= uz <= _BASLIK_SINIR:
        raise BicimHatasi("başlık boyutu geçersiz")
    ham = _tam_oku(giris, uz)
    if len(ham) != uz:
        raise BicimHatasi("başlık kesik")
    try:
        baslik = json.loads(ham.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BicimHatasi("başlık okunamadı") from None
    if not isinstance(baslik, dict) or baslik.get("surum") != SURUM:
        raise BicimHatasi("bilinmeyen arşiv sürümü")
    return baslik, hashlib.sha256(on + ham).digest()


class SifreliOkuyucu(io.RawIOBase):
    """`SifreliYazici` çıktısını açar. Kurulurken ilk parçayı çözer: yanlış parola hemen `ParolaHatasi` verir."""

    def __init__(self, giris: BinaryIO, parola: str) -> None:
        super().__init__()
        baslik, self._aad = baslik_oku(giris)
        try:
            kdf = dict(baslik["kdf"])
            tuz = base64.b64decode(kdf.pop("tuz"), validate=True)
            self._onek = base64.b64decode(baslik["onek"], validate=True)
            self._parca = int(baslik["parca"])
        except (KeyError, TypeError, ValueError):
            raise BicimHatasi("başlık alanları eksik") from None
        if len(self._onek) != 7 or not 4096 <= self._parca <= (1 << 26):
            raise BicimHatasi("başlık alanları geçersiz")
        self.meta = baslik.get("meta") or {}
        self._anahtar = AESGCM(anahtar_turet(parola, tuz, kdf))
        self._giris = giris
        self._sayac = 0
        self._bitti = False
        self._ileri = b""
        self._tampon = b""
        self._konum = 0
        self._doldur()

    def readable(self) -> bool:
        return True

    def _doldur(self) -> None:
        tam = self._parca + ETIKET
        ham = self._ileri + _tam_oku(self._giris, tam - len(self._ileri))
        self._ileri = _tam_oku(self._giris, 1) if len(ham) == tam else b""
        son = not self._ileri
        if len(ham) < ETIKET:
            raise BicimHatasi("arşiv kesik")
        try:
            self._tampon = self._anahtar.decrypt(_nonce(self._onek, self._sayac, son), ham, self._aad)
        except InvalidTag:
            if self._sayac == 0:
                raise ParolaHatasi("parola yanlış ya da arşiv bozuk") from None
            raise ParolaHatasi("arşiv bozuk, kesik ya da değiştirilmiş") from None
        self._konum, self._sayac, self._bitti = 0, self._sayac + 1, son

    def readinto(self, b) -> int:  # type: ignore[override]
        mv = memoryview(b).cast("B")
        while self._konum >= len(self._tampon):
            if self._bitti:
                return 0
            self._doldur()
        n = min(len(mv), len(self._tampon) - self._konum)
        mv[:n] = self._tampon[self._konum: self._konum + n]
        self._konum += n
        return n
