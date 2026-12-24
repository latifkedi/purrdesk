"""Kasa içe aktarıcı: Bitwarden (düz JSON, parola korumalı şifreli JSON, CSV), 1Password (.1pux, CSV) ve Chrome/Edge CSV.

Yalnız giriş (login) türü alınır; kart/kimlik/güvenli not sayılıp atlanır. Bitwarden hesap-şifreli dışa aktarımı
üçüncü parti uygulamada açılamaz: açıklayıcı hata döner. Tüm ayrıştırma ve şifre çözme yalnız bellekte yapılır,
diske geçici dosya yazılmaz; hata metinleri satır içeriği veya parola taşımaz.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import hmac
import io
import json
import logging
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

from ..browser import normalize_host

LOG = logging.getLogger("masa.kasa")
MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_ITEMS = 50_000
MAX_URLS_PER_ITEM = 20
MAX_CUSTOM_FIELDS = 50
LIMITS = {
    "name": 512,
    "url": 2048,
    "username": 1024,
    "password": 4096,
    "notes": 65_536,
    "totp": 1024,
    "folder": 256,
}
CSV_FIELD_MAX = 1024 * 1024
_BASE32_RE = re.compile(r"^[A-Z2-7]+=*$")

ACCOUNT_ENCRYPTED_MSG = (
    "Bitwarden hesap-şifreli dışa aktarımı desteklenmiyor: bu dosya yalnızca aynı Bitwarden hesabında açılabilir. "
    "Bitwarden'da Dışa aktar > 'Parola korumalı (.json)' ya da şifresiz 'JSON'/'CSV' seçin."
)
PASSWORD_REQUIRED_MSG = "Bu Bitwarden dosyası parola korumalıdır; dışa aktarım parolasını girin."
SECURE_DELETE_HINT = (
    "İçe aktarma tamamlandı. Dışa aktarım dosyası diskte kalmamalı: 'Dosyayı güvenli sil' düğmesiyle "
    "üzerine sıfır yazıp silebilirsiniz."
)
# Eski test/referans uyumu
ENCRYPTED_MSG = ACCOUNT_ENCRYPTED_MSG


class ImportError_(Exception):  # noqa: N801 - yerleşik ImportError ile karışmasın
    """İçe aktarım dosyası okunamadı ya da desteklenmiyor (mesaj kullanıcıya gösterilir, içerik taşımaz)."""


@dataclass
class Parsed:
    entries: list[dict[str, Any]] = field(default_factory=list)
    skipped_non_login: int = 0
    skipped_invalid: int = 0
    total: int = 0
    detected_format: str = ""
    source_label: str = "bitwarden"


def host_of(url: str) -> str:
    u = url.strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    elif not u.lower().startswith(("http://", "https://")):
        return ""  # androidapp://, iosapp:// vb. ikincil URL olarak saklanır
    return normalize_host(u) or ""


def normalize_totp(raw: Any) -> str:
    """otpauth://, steam:// veya ham Base32 TOTP değerini normalize eder."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    low = s.lower()
    if low.startswith(("otpauth://", "steam://")):
        return s
    compact = re.sub(r"[\s-]+", "", s).upper()
    if _BASE32_RE.match(compact):
        return compact
    return s


def _clean_custom_fields(raw_fields: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    if not raw_fields:
        return []
    out: list[dict[str, str]] = []
    for f in raw_fields:
        if len(out) >= MAX_CUSTOM_FIELDS:
            break
        if not isinstance(f, dict):
            continue
        fname = f.get("name")
        fval = f.get("value")
        if fname is None and fval is None:
            continue
        if not isinstance(fname, str):
            fname = "" if fname is None else str(fname)
        if not isinstance(fval, str):
            fval = "" if fval is None else str(fval)
        fname = fname.strip()[:256]
        fval = fval[:4096]
        if not fname and not fval:
            continue
        ftype = f.get("type")
        if ftype not in ("text", "hidden", "bool"):
            ftype = "text"
        out.append({"name": fname, "value": fval, "type": ftype})
    return out


def make_entry(
    name: Any,
    uris: list[Any],
    username: Any,
    password: Any,
    notes: Any = "",
    totp: Any = "",
    folder: Any = "",
    *,
    custom_fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Alanları metne çevirip sınırları uygular; sınır aşan ya da şifresi/adı olmayan kayıt None (geçersiz)."""
    vals = {
        "name": name,
        "username": username,
        "password": password,
        "notes": notes,
        "totp": totp,
        "folder": folder,
    }
    out: dict[str, Any] = {}
    for key, val in vals.items():
        if val is None:
            val = ""
        if not isinstance(val, str):
            return None
        if key == "totp":
            val = normalize_totp(val)
        if len(val) > LIMITS[key]:
            return None
        out[key] = val

    urls: list[str] = []
    seen_urls: set[str] = set()
    for u in uris:
        if not isinstance(u, str):
            continue
        su = u.strip()
        if not su or su in seen_urls or len(su) > LIMITS["url"]:
            continue
        seen_urls.add(su)
        urls.append(su)
        if len(urls) >= MAX_URLS_PER_ITEM:
            break

    hosts: list[str] = []
    for u in urls:
        h = host_of(u)
        if h and h not in hosts:
            hosts.append(h)

    primary_url = next((u for u in urls if host_of(u)), urls[0] if urls else "")
    out["url"] = primary_url
    out["urls"] = urls
    out["host"] = host_of(primary_url)
    out["hosts"] = hosts
    out["custom_fields"] = _clean_custom_fields(custom_fields)
    out["name"] = out["name"].strip() or out["host"]
    if not out["name"] or not out["password"]:
        return None
    try:  # tek başına vekil (lone surrogate) kasa yazımını (UTF-8) çökertirdi: kaydı geçersiz say
        json.dumps(out, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return None
    return out


def _read(path: Path) -> bytes:
    try:
        size = path.stat().st_size
    except OSError:
        raise ImportError_("dosya bulunamadı ya da okunamıyor") from None
    if not path.is_file():
        raise ImportError_("yol bir dosya değil")
    if size > MAX_IMPORT_BYTES:
        raise ImportError_(f"dosya çok büyük (en çok {MAX_IMPORT_BYTES // (1024 * 1024)} MB)")
    try:
        return path.read_bytes()
    except OSError:
        raise ImportError_("dosya okunamadı") from None


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportError_("dosya UTF-8 değil") from None


# ---------------------------------------------------------------- Bitwarden şifreli JSON (parola korumalı)

def _parse_cipherstring_type2(cs: Any) -> tuple[bytes, bytes, bytes]:
    if not isinstance(cs, str) or not cs.startswith("2."):
        raise ImportError_("Bitwarden şifreli veri biçimi desteklenmiyor")
    parts = cs[2:].split("|")
    if len(parts) != 3:
        raise ImportError_("Bitwarden şifreli veri bozuk")
    try:
        iv = base64.b64decode(parts[0], validate=True)
        ct = base64.b64decode(parts[1], validate=True)
        mac = base64.b64decode(parts[2], validate=True)
    except (binascii.Error, ValueError):
        raise ImportError_("Bitwarden şifreli veri base64 bozuk") from None
    if len(iv) != 16 or len(mac) != 32 or not ct or len(ct) % 16 != 0:
        raise ImportError_("Bitwarden şifreli veri boyutları geçersiz")
    return iv, ct, mac


def _decrypt_type2(cs: Any, enc_key: bytes, mac_key: bytes) -> bytes:
    iv, ct, mac = _parse_cipherstring_type2(cs)
    expected = hmac.new(mac_key, iv + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected):
        raise ImportError_("dışa aktarım parolası yanlış ya da dosya bozulmuş")
    dec = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).decryptor()
    padded = dec.update(ct) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    try:
        return unpadder.update(padded) + unpadder.finalize()
    except ValueError:
        raise ImportError_("dışa aktarım parolası yanlış ya da veri bozuk") from None


def decrypt_bitwarden_encrypted(obj: dict[str, Any], export_password: str | None) -> str:
    """Bitwarden parola korumalı JSON dışa aktarımını (PBKDF2-SHA256 / Argon2id + HKDF + AES-256-CBC/HMAC) çözer."""
    if obj.get("passwordProtected") is not True:
        raise ImportError_(ACCOUNT_ENCRYPTED_MSG)
    if not isinstance(export_password, str) or not export_password:
        raise ImportError_(PASSWORD_REQUIRED_MSG)
    salt = obj.get("salt")
    if not isinstance(salt, str) or not salt or len(salt) > 512:
        raise ImportError_("Bitwarden şifreli dosya tuzu eksik")
    kdf_type = obj.get("kdfType")
    iters = obj.get("kdfIterations")
    if isinstance(kdf_type, bool) or not isinstance(kdf_type, int) or isinstance(iters, bool) or not isinstance(iters, int):
        raise ImportError_("Bitwarden şifreli dosya KDF parametreleri bozuk")
    pw_bytes = export_password.encode("utf-8")
    salt_bytes = salt.encode("utf-8")
    if kdf_type == 0:  # PBKDF2-HMAC-SHA256
        if not 1 <= iters <= 2_000_000:
            raise ImportError_("Bitwarden PBKDF2 tur sayısı sınır dışı")
        master = hashlib.pbkdf2_hmac("sha256", pw_bytes, salt_bytes, iters, dklen=32)
    elif kdf_type == 1:  # Argon2id
        mem_mib = obj.get("kdfMemory")
        par = obj.get("kdfParallelism")
        if (
            isinstance(mem_mib, bool) or not isinstance(mem_mib, int)
            or isinstance(par, bool) or not isinstance(par, int)
            or not (1 <= iters <= 10 and 1 <= mem_mib <= 512 and 1 <= par <= 16)
        ):
            raise ImportError_("Bitwarden Argon2id parametreleri sınır dışı")
        argon_salt = hashlib.sha256(salt_bytes).digest()
        master = Argon2id(
            salt=argon_salt, length=32, iterations=iters, lanes=par, memory_cost=mem_mib * 1024,
        ).derive(pw_bytes)
    else:
        raise ImportError_("Bitwarden KDF türü desteklenmiyor")

    enc_key = HKDFExpand(algorithm=hashes.SHA256(), length=32, info=b"enc").derive(master)
    mac_key = HKDFExpand(algorithm=hashes.SHA256(), length=32, info=b"mac").derive(master)

    validation = obj.get("encKeyValidation_DO_NOT_EDIT")
    if validation is not None:
        _decrypt_type2(validation, enc_key, mac_key)
    plain = _decrypt_type2(obj.get("data"), enc_key, mac_key)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        raise ImportError_("çözülen Bitwarden verisi geçerli UTF-8 değil") from None


# ---------------------------------------------------------------- Bitwarden JSON

_BW_FIELD_TYPES = {0: "text", 1: "hidden", 2: "bool"}


def _bw_field_type(raw: Any) -> str:
    """Bitwarden özel alan türü. Bozuk dosyada tür liste/sözlük olabilir; sözlük anahtarı yapılamayan değer
    eskiden TypeError ile içe aktarmayı çökertiyordu. Tanınmayan her değer düz metin sayılır."""
    try:
        return _BW_FIELD_TYPES.get(raw, "text")
    except TypeError:  # liste/sözlük gibi sözlük anahtarı olamayan değer
        return "text"


def parse_json(text: str, *, export_password: str | None = None) -> Parsed:
    try:
        obj = json.loads(text)
    except ValueError:
        raise ImportError_("JSON okunamadı (kesik ya da bozuk)") from None
    except RecursionError:  # denetim 1 D4: aşırı iç içe JSON 'iç hata' + traceback vermesin
        raise ImportError_("JSON çok derin iç içe (Bitwarden dışa aktarımı değil)") from None
    if not isinstance(obj, dict):
        raise ImportError_("Bitwarden JSON dışa aktarımı değil")
    if obj.get("encrypted") is True or "passwordProtected" in obj or "encKeyValidation_DO_NOT_EDIT" in obj:
        plain_text = decrypt_bitwarden_encrypted(obj, export_password)
        parsed = parse_json(plain_text)
        parsed.detected_format = "bitwarden_encrypted_json"
        parsed.source_label = "bitwarden_encrypted"
        return parsed
    items = obj.get("items")
    if not isinstance(items, list):
        raise ImportError_("Bitwarden JSON dışa aktarımı değil ('items' yok)")
    if len(items) > MAX_ITEMS:
        raise ImportError_(f"çok fazla kayıt (en çok {MAX_ITEMS})")
    raw_folders = obj.get("folders")
    folders = {
        f["id"]: f.get("name")
        for f in (raw_folders if isinstance(raw_folders, list) else [])
        if isinstance(f, dict) and isinstance(f.get("id"), str)
    }
    out = Parsed(total=len(items), detected_format="bitwarden_json", source_label="bitwarden")
    for item in items:
        if not isinstance(item, dict):
            out.skipped_invalid += 1
            continue
        if item.get("type") != 1:
            out.skipped_non_login += 1
            continue
        login = item.get("login")
        if not isinstance(login, dict):
            out.skipped_invalid += 1
            continue
        uris = [u.get("uri") for u in login.get("uris") or [] if isinstance(u, dict)]
        fid = item.get("folderId")
        folder = (folders.get(fid) if isinstance(fid, str) else None) or ""
        raw_fields = []
        for f in item.get("fields") or []:
            if isinstance(f, dict):
                raw_fields.append({
                    "name": f.get("name"),
                    "value": f.get("value"),
                    "type": _bw_field_type(f.get("type")),
                })
        entry = make_entry(
            item.get("name"), uris, login.get("username"), login.get("password"),
            item.get("notes"), login.get("totp"), folder if isinstance(folder, str) else "",
            custom_fields=raw_fields,
        )
        if entry is None:
            out.skipped_invalid += 1
        else:
            out.entries.append(entry)
    return out


# ---------------------------------------------------------------- 1Password .1pux (ZIP)

def parse_1pux(raw: bytes) -> Parsed:
    """1Password 8 `.1pux` ZIP arşivini bellekte ayrıştırır (diske çıkarmaz, zip-bomb sınırlı)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise ImportError_("1Password .1pux dosyası geçerli ZIP arşivi değil") from None
    with zf:
        try:
            info = zf.getinfo("export.data")
        except KeyError:
            raise ImportError_("1Password .1pux dosyasında 'export.data' bulunamadı") from None
        if info.file_size > MAX_IMPORT_BYTES:
            raise ImportError_(f"1Password export.data çok büyük (en çok {MAX_IMPORT_BYTES // (1024 * 1024)} MB)")
        with zf.open(info, "r") as fp:
            data_bytes = fp.read(MAX_IMPORT_BYTES + 1)
        if len(data_bytes) > MAX_IMPORT_BYTES:
            raise ImportError_(f"1Password export.data çok büyük (en çok {MAX_IMPORT_BYTES // (1024 * 1024)} MB)")
    try:
        doc = json.loads(data_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ImportError_("1Password export.data JSON okunamadı") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("accounts"), list):
        raise ImportError_("1Password .1pux biçimi tanınmadı ('accounts' yok)")

    out = Parsed(detected_format="1password_1pux", source_label="1password")
    for acc in doc["accounts"]:
        if not isinstance(acc, dict):
            continue
        for vault in acc.get("vaults") or []:
            if not isinstance(vault, dict):
                continue
            attrs = vault.get("attrs") if isinstance(vault.get("attrs"), dict) else {}
            vault_name = attrs.get("name") if isinstance(attrs.get("name"), str) else ""
            for item in vault.get("items") or []:
                out.total += 1
                if out.total > MAX_ITEMS:
                    raise ImportError_(f"çok fazla kayıt (en çok {MAX_ITEMS})")
                if not isinstance(item, dict):
                    out.skipped_invalid += 1
                    continue
                cat_uuid = str(item.get("categoryUuid") or "").strip()
                cat_name = str(item.get("category") or "").strip().upper()
                if cat_uuid != "001" and cat_name != "LOGIN":
                    out.skipped_non_login += 1
                    continue
                overview = item.get("overview") if isinstance(item.get("overview"), dict) else {}
                details = item.get("details") if isinstance(item.get("details"), dict) else {}
                title = overview.get("title") or item.get("title") or ""
                uris: list[Any] = []
                if isinstance(overview.get("url"), str) and overview["url"].strip():
                    uris.append(overview["url"])
                for uobj in overview.get("urls") or item.get("urls") or []:
                    if isinstance(uobj, dict):
                        u = uobj.get("url") or uobj.get("href")
                        if isinstance(u, str) and u.strip():
                            uris.append(u)
                username = ""
                password = ""
                for lf in details.get("loginFields") or []:
                    if not isinstance(lf, dict):
                        continue
                    desig = str(lf.get("designation") or "").lower()
                    ftype = str(lf.get("fieldType") or "").upper()
                    val = lf.get("value")
                    if not isinstance(val, str):
                        continue
                    if desig == "username" or (not username and ftype == "T"):
                        username = val
                    elif desig == "password" or (not password and ftype == "P"):
                        password = val
                totp = ""
                cfields: list[dict[str, Any]] = []
                for sec in details.get("sections") or []:
                    if not isinstance(sec, dict):
                        continue
                    for fld in sec.get("fields") or []:
                        if not isinstance(fld, dict):
                            continue
                        val_obj = fld.get("value") if isinstance(fld.get("value"), dict) else {}
                        if isinstance(val_obj.get("totp"), str) and val_obj["totp"].strip():
                            if not totp:
                                totp = val_obj["totp"]
                            continue
                        fname = fld.get("title") or fld.get("id") or ""
                        if isinstance(val_obj.get("concealed"), str):
                            cfields.append({"name": fname, "value": val_obj["concealed"], "type": "hidden"})
                        else:
                            for k in ("string", "email", "url", "phone", "reference"):
                                v = val_obj.get(k)
                                if isinstance(v, dict):  # 1Password 8: {"email": {"email_address": ..., "provider": ...}}
                                    v = v.get("email_address")
                                if isinstance(v, str) and v:
                                    cfields.append({"name": fname, "value": v, "type": "text"})
                                    break
                tags = overview.get("tags") if isinstance(overview.get("tags"), list) else []
                tag_str = ", ".join(t for t in tags if isinstance(t, str) and t.strip())
                folder = vault_name or tag_str
                notes = details.get("notesPlain") or ""
                entry = make_entry(title, uris, username, password, notes, totp, folder, custom_fields=cfields)
                if entry is None:
                    out.skipped_invalid += 1
                else:
                    out.entries.append(entry)
    return out


# ---------------------------------------------------------------- CSV ayrıştırıcılar (Bitwarden / 1Password / Chrome-Edge)

BW_CSV_REQUIRED = {"name", "login_uri", "login_username", "login_password"}
OP_CSV_REQUIRED = {"title", "password"}
CHROME_CSV_REQUIRED = {"name", "url", "username", "password"}


def _parse_bw_fields_text(raw: str | None) -> list[dict[str, Any]]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    fields: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields.append({"name": k.strip(), "value": v.strip(), "type": "text"})
    return fields


def _run_csv_with_limit(fn):
    old_limit = csv.field_size_limit(CSV_FIELD_MAX)
    try:
        return fn()
    finally:
        csv.field_size_limit(old_limit)


def parse_csv(text: str) -> Parsed:
    """Bitwarden CSV dışa aktarımını ayrıştırır."""
    return _run_csv_with_limit(lambda: _parse_bitwarden_csv(text))


def _parse_bitwarden_csv(text: str) -> Parsed:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = {h.strip() for h in reader.fieldnames or [] if isinstance(h, str)}
    if not BW_CSV_REQUIRED <= header:
        raise ImportError_("Bitwarden CSV dışa aktarımı değil (başlık satırı tanınmadı)")
    out = Parsed(detected_format="bitwarden_csv", source_label="bitwarden")
    try:
        for row in reader:
            out.total += 1
            if out.total > MAX_ITEMS:
                raise ImportError_(f"çok fazla kayıt (en çok {MAX_ITEMS})")
            row = {(k or "").strip(): v for k, v in row.items() if not isinstance(v, list)}
            kind = (row.get("type") or "login").strip().lower()
            if kind != "login":
                out.skipped_non_login += 1
                continue
            uris = (row.get("login_uri") or "").split(",")
            cfields = _parse_bw_fields_text(row.get("fields"))
            entry = make_entry(
                row.get("name"), uris, row.get("login_username"), row.get("login_password"),
                row.get("notes"), row.get("login_totp"), row.get("folder"), custom_fields=cfields,
            )
            if entry is None:
                out.skipped_invalid += 1
            else:
                out.entries.append(entry)
    except csv.Error:
        raise ImportError_(f"CSV {out.total + 1}. kayıtta bozuk") from None
    return out


def parse_1password_csv(text: str) -> Parsed:
    """1Password CSV dışa aktarımını ayrıştırır (Title, URL, Username, Password, OTPAuth/TOTP, Tags, Notes)."""
    return _run_csv_with_limit(lambda: _parse_1password_csv(text))


def _parse_1password_csv(text: str) -> Parsed:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = {h.strip().lower() for h in reader.fieldnames or [] if isinstance(h, str)}
    if not OP_CSV_REQUIRED <= header:
        raise ImportError_("1Password CSV dışa aktarımı değil (başlık satırı tanınmadı)")
    known = {"title", "url", "urls", "username", "password", "notes", "otpauth", "totp", "tags", "type", "favorite", "archived"}
    out = Parsed(detected_format="1password_csv", source_label="1password")
    try:
        for row in reader:
            out.total += 1
            if out.total > MAX_ITEMS:
                raise ImportError_(f"çok fazla kayıt (en çok {MAX_ITEMS})")
            low = {(k or "").strip().lower(): v for k, v in row.items() if not isinstance(v, list)}
            kind = (low.get("type") or "login").strip().lower()
            if kind not in ("login", "password", ""):
                out.skipped_non_login += 1
                continue
            raw_urls = low.get("url") or low.get("urls") or ""
            uris = [u.strip() for u in re.split(r"[\n,;]+", raw_urls) if u.strip()]
            totp = low.get("otpauth") or low.get("totp") or ""
            cfields = [
                {"name": k, "value": v, "type": "text"}
                for k, v in low.items()
                if k and k not in known and isinstance(v, str) and v.strip()
            ]
            entry = make_entry(
                low.get("title"), uris, low.get("username"), low.get("password"),
                low.get("notes"), totp, low.get("tags"), custom_fields=cfields,
            )
            if entry is None:
                out.skipped_invalid += 1
            else:
                out.entries.append(entry)
    except csv.Error:
        raise ImportError_(f"CSV {out.total + 1}. kayıtta bozuk") from None
    return out


def parse_chrome_csv(text: str) -> Parsed:
    """Chrome / Edge CSV dışa aktarımını ayrıştırır (name, url, username, password[, note])."""
    return _run_csv_with_limit(lambda: _parse_chrome_csv(text))


def _parse_chrome_csv(text: str) -> Parsed:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = {h.strip().lower() for h in reader.fieldnames or [] if isinstance(h, str)}
    if not CHROME_CSV_REQUIRED <= header:
        raise ImportError_("Chrome/Edge CSV dışa aktarımı değil (başlık satırı tanınmadı)")
    out = Parsed(detected_format="chrome_csv", source_label="chrome")
    try:
        for row in reader:
            out.total += 1
            if out.total > MAX_ITEMS:
                raise ImportError_(f"çok fazla kayıt (en çok {MAX_ITEMS})")
            low = {(k or "").strip().lower(): v for k, v in row.items() if not isinstance(v, list)}
            entry = make_entry(
                low.get("name"), [low.get("url")], low.get("username"), low.get("password"),
                low.get("note") or low.get("notes") or "",
            )
            if entry is None:
                out.skipped_invalid += 1
            else:
                out.entries.append(entry)
    except csv.Error:
        raise ImportError_(f"CSV {out.total + 1}. kayıtta bozuk") from None
    return out


def _detect_csv_format(text: str) -> str:
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        first = next(reader, None)
    except csv.Error:
        return "bitwarden_csv"
    if not first:
        return "bitwarden_csv"
    header = {h.strip().lower() for h in first if isinstance(h, str)}
    if BW_CSV_REQUIRED <= header:
        return "bitwarden_csv"
    if OP_CSV_REQUIRED <= header and ({"url", "urls", "otpauth", "totp", "tags", "notes"} & header):
        return "1password_csv"
    if CHROME_CSV_REQUIRED <= header:
        return "chrome_csv"
    raise ImportError_("CSV başlık satırı tanınmadı (Bitwarden, 1Password veya Chrome/Edge CSV bekleniyor)")


def _parse_as(fmt: str, raw: bytes, export_password: str | None) -> Parsed:
    if fmt == "1password_1pux":
        return parse_1pux(raw)
    text = _text(raw)
    if fmt in ("bitwarden_json", "bitwarden_encrypted_json"):
        return parse_json(text, export_password=export_password)
    if fmt == "bitwarden_csv":
        return parse_csv(text)
    if fmt == "1password_csv":
        return parse_1password_csv(text)
    if fmt == "chrome_csv":
        return parse_chrome_csv(text)
    raise ImportError_("bilinmeyen biçim")


def parse_file(path: Path, fmt: str = "auto", *, export_password: str | None = None) -> Parsed:
    raw = _read(path)
    if fmt == "auto":
        if raw.startswith(b"PK\x03\x04") or path.suffix.lower() == ".1pux":
            fmt = "1password_1pux"
        else:
            text = _text(raw)
            if text.lstrip().startswith(("{", "[")):
                fmt = "bitwarden_json"
            else:
                fmt = _detect_csv_format(text)
    try:
        parsed = _parse_as(fmt, raw, export_password)
    except (TypeError, AttributeError, KeyError, IndexError):
        # Beklenmeyen yapıdaki dosya (ör. liste yerine sayı) ayrıştırıcıda TypeError ile 'iç hata'ya düşüyordu.
        # İleti içerik taşımaz; özgün hata zinciri de bırakılmaz (kayıt verisi loga/yanıta sızmasın).
        raise ImportError_("dosya yapısı bozuk ya da beklenen dışa aktarım biçiminde değil") from None
    # Yalnız biçim ve sayaçlar; kayıt adı/kullanıcı/şifre/not asla loglanmaz.
    LOG.info("kasa içe aktarma ayrıştırıldı: biçim=%s toplam=%d giriş=%d atlanan=%d geçersiz=%d",
             fmt, parsed.total, len(parsed.entries), parsed.skipped_non_login, parsed.skipped_invalid)
    return parsed


def dedupe_key(entry: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        entry.get("host") or "",
        entry.get("name", "").casefold() if not entry.get("host") else "",
        entry.get("username", ""),
        entry.get("password", ""),
    )


def ek_bilgi(mevcut: dict[str, Any], yeni: dict[str, Any]) -> dict[str, Any] | None:
    """Aynı girişin (`dedupe_key`) yeni kopyasından `mevcut` kayda eklenecek alanlar; eklenecek yoksa boş sözlük.
    Not ya da TOTP çelişiyorsa veya birleşim sınırı aşıyorsa None: yeni kopya ayrı kayıt olarak saklanır."""
    out: dict[str, Any] = {}
    for alan in ("notes", "totp", "folder"):
        eski, gelen = mevcut.get(alan) or "", yeni.get(alan) or ""
        if gelen and not eski:
            out[alan] = gelen
        elif gelen != eski and gelen and alan != "folder":
            return None
    eski_listeler = {
        "urls": mevcut.get("urls") or [u for u in [mevcut.get("url")] if u],
        "hosts": mevcut.get("hosts") or [h for h in [mevcut.get("host")] if h],
        "custom_fields": mevcut.get("custom_fields") or [],
    }
    for alan, eski_liste in eski_listeler.items():
        ek = [x for x in yeni.get(alan) or [] if x not in eski_liste]
        if ek:
            out[alan] = [*eski_liste, *ek]
    if len(out.get("urls", [])) > MAX_URLS_PER_ITEM or len(out.get("custom_fields", [])) > MAX_CUSTOM_FIELDS:
        return None
    return out
