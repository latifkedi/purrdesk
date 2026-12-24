"""Yapılandırılmış günlük ve sır maskeleme: insan okunur daemon.log yanında JSONL (`events.jsonl`).

Gizlilik: loglara şifre, token, anahtar, çerez, e-posta gövdesi, not/vault içeriği ve `ozel/` yolları yazılmaz.
`maskele()` tüm günlük kayıtlarının (daemon.log, events.jsonl, diag tablosu, diag export) ortak süzgecidir.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# İstek bağlamı: aynı istek içinde basılan günlük satırları JSONL'de request_id taşır.
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("masa_request_id", default=None)

# Kayıt ek alanları (logging `extra=`): category, diag_name, duration_ms, ok, error_class, detail, diag_recorded
_EXTRA_ATTRS = ("category", "diag_name", "duration_ms", "ok", "error_class", "detail", "diag_recorded")

# yayin_hazirla.py SIR_DESENLERI ile uyumlu desenler
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "***"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "***"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "***"),
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}\b"), "***"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "***"),
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "***"),
    (re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{16,}\b"), "***"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "***"),
    (re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]*?(?:-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|$)"), "***"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "***"),
)

_SECRET_KEYS = (
    r"password|passwd|pwd|passcode|passphrase|parola|[sş]ifre|secret|secret_key|client_secret|"
    r"token|access_token|refresh_token|id_token|api_key|apikey|api-key|export_password|new_password|old_password|"
    r"authorization|proxy-authorization"
)
# Anahtar çevresinde düz/kaçışlı tırnak (JSON `"password": "..."`, `{\"token\": \"...\"}`, `{'password': '...'}`).
# Değer dalı tırnak türüne göre ayrılır: `\"...\"`, `\'...\'`, `"..."`, `'...'`, tırnaksız. Böylece
# `"my'SecretPass123"` içindeki tek tırnak erken kapanış sayılmaz.
_KEY_VALUE_RE = re.compile(
    r"""(?i)(?P<pre>\\?["']?)(?<![A-Za-z0-9_])(?P<key>""" + _SECRET_KEYS + r""")(?![A-Za-z0-9_])(?P<post>\\?["']?)"""
    r"""(?P<sep>\s*[:=]\s*)"""
    r"""(?P<val>\\"(?:\\(?!").|[^\\"])*\\"|\\'(?:\\(?!').|[^\\'])*\\'|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\\["'][^\r\n]*|["'][^\r\n]*|[^\s,;\"'{}]+)"""
)
# Authorization başlığı: şema (Bearer/Basic/Token/Digest/ApiKey/Negotiate) + kimlik bilgisi; JSON/kaçışlı tırnak dahil.
# Tırnaklı değer kendi kapanış tırnağında biter (JSON'da diğer alanlar korunur); tırnaksız değer Digest'in
# tırnaklı alanları ve şemadan sonraki tırnaklı token dahil satır sonuna kadar maskelenir.
_AUTH_HEADER_RE = re.compile(
    r"""(?i)\b(?P<key>Authorization|Proxy-Authorization)(?P<kq>\\?["']?)(?P<sep>\s*[:=]\s*)"""
    r"""(?:(?P<q1>\\["'])(?:(?!(?<!\\)(?P=q1)(?=\s*(?:[}\]]|$|,\s*(?:\\?["'{}\]]|$)))).)*|(?P<q2>["'])(?:\\.|(?!(?P=q2)).)*|(?:(?:Bearer|Basic|Token|Digest|ApiKey|Negotiate)\s+)?[^\r\n]*)"""
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{4,}")
_COOKIE_RE = re.compile(r"(?i)\b(Cookie|Set-Cookie)\s*:\s*[^\r\n]+")
# URL sorgu parametrelerinde sır taşıyanlar (state/code/sig dahil)
_QUERY_RE = re.compile(r"(?i)([?&](?:token|access_token|id_token|key|api_key|apikey|sig|signature|code|password|secret|state|auth)=)[^&\s#\"']+")
# URL-kodlu sorgu (`%3Ftoken%3D...` / `%26auth%3D...`)
_ENCODED_QUERY_RE = re.compile(
    r"(?i)(%3f|%26)(?:token|access_token|id_token|key|api_key|apikey|sig|signature|code|password|secret|state|auth)(%3d)[^\s#\"']+"
)
# `ozel/`, `özel/` ve `.depolar/` altındaki yollar (boşluklu dosya adı dahil) içerik sızdırmasın
_OZEL_PATH_RE = re.compile(
    r"(?i)(?:[A-Za-z]:)?(?:[^\s\"'<>|,;:()\[\]{}]*[\\/])?"
    r"(?:[öo][\u200b-\u200f\u2060\ufeff]*\u0308?[\u200b-\u200f\u2060\ufeff]*z[\u200b-\u200f\u2060\ufeff]*e[\u200b-\u200f\u2060\ufeff]*l|\.depolar)"
    r"[\\/][^\r\n\"'<>|,;:()\[\]{}]*"
)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Önekli sır adları (`DB_PASSWORD=...`, `"cloud-access-key": "..."`): ortak süzgeç yalnız öneksiz anahtarı tanır.
_PREFIXED_SECRET_RE = re.compile(
    r"""(?i)(?<![A-Za-z0-9_-])((?:[A-Za-z0-9]+[_-])+(?:password|passwd|pwd|passphrase|secret|token|"""
    r"""api[_-]?key|access[_-]?key|private[_-]?key)(?:\\?["'])?\s*[:=]\s*)"""
    r"""(?:(?P<q>\\?["'])(?:(?!(?P=q))(?:\\.|[^\\\r\n]|\\))*|[^\s,;"'{}]+)""")
# Terminal kontrol karakterleri (log enjeksiyonu) temizlenir; satır sonu ve sekme korunur
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def kes_utf8(text: str, limit_bytes: int) -> str:
    """Metni UTF-8 bayt sınırına göre baştan keser (çok baytlı karakteri bölmez)."""
    if limit_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= limit_bytes:
        return text
    return raw[:limit_bytes].decode("utf-8", errors="ignore")


def kes_utf8_son(text: str, limit_bytes: int) -> str:
    """Metnin SON kısmını UTF-8 bayt sınırına göre korur (traceback/stack alt satırları kalsın)."""
    if limit_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= limit_bytes:
        return text
    return raw[-limit_bytes:].decode("utf-8", errors="ignore")


def _mask_kv(m: re.Match[str]) -> str:
    val = m.group("val")
    opener = val[:2] if val[:1] == "\\" and len(val) >= 2 and val[1] in "\"'" else (val[:1] if val[:1] in "\"'" else "")
    if opener and val.endswith(opener) and len(val) >= len(opener) * 2:
        new_val = opener + "***" + opener
    else:
        new_val = "***"
    return m.group("pre") + m.group("key") + m.group("post") + m.group("sep") + new_val


def _mask_auth(m: re.Match[str]) -> str:
    # Kapanış tırnağı eşleşmede tüketilmez; açılış tırnağı korunur (`"Authorization": "***"`).
    q = m.group("q1") or m.group("q2") or ""
    return m.group("key") + m.group("kq") + m.group("sep") + q + "***"


def maskele_onekli(text: str) -> str:
    """Günlük ve tanılama raporu için ek süzgeç; sohbet ve geçmiş metni gösterimine uygulanmaz."""
    return _PREFIXED_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group('q') or ''}***", text)


def maskele(text: str, *, secrets: Iterable[str] = (), vault_root: Path | str | None = None) -> str:
    """Metindeki açık sırları ve yaygın sır desenlerini `***` yapar. Idempotenttir (iki kez çağrılabilir)."""
    if not isinstance(text, str):
        text = str(text)
    for s in secrets:
        if s and isinstance(s, str) and len(s) >= 3:
            text = text.replace(s, "***")
    if vault_root:
        vr = str(vault_root)
        ters = vr.replace("/", "\\")
        # OSError iletisi yolu repr ile basar: Windows'ta ters bölüler çifttir ("C:\\\\Users\\\\...")
        for variant in sorted({vr, vr.replace("\\", "/"), ters, ters.replace("\\", "\\\\")}, key=len, reverse=True):
            if variant and variant != ".":
                text = re.sub(re.escape(variant), "<vault>", text, flags=re.IGNORECASE)
    for rx, rep in _SECRET_PATTERNS:
        text = rx.sub(rep, text)
    # Authorization başlığı önce: "Token/Digest ..." şeması ve kimlik bilgisi birlikte maskelenir.
    text = _AUTH_HEADER_RE.sub(_mask_auth, text)
    text = _KEY_VALUE_RE.sub(_mask_kv, text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)} ***", text)
    text = _COOKIE_RE.sub(lambda m: f"{m.group(1)}: ***", text)
    text = _QUERY_RE.sub(r"\1***", text)
    text = _ENCODED_QUERY_RE.sub(r"\1***", text)
    text = _OZEL_PATH_RE.sub("***", text)
    text = _EMAIL_RE.sub("***@***", text)
    return _CTRL_RE.sub("", text)


class _Redact(logging.Filter):
    """Savunma katmanı: token'lar, desenli sırlar ve `ozel/` yolları mesajda ve biçimlenmiş traceback'te
    günlüğe geçmesin. Eski davranış (açık sırların `***` olması) korunur."""

    def __init__(self, secret: str, *extra: str | None, vault_root: Path | str | None = None) -> None:
        super().__init__()
        self.secret = secret
        self.secrets = tuple(s for s in (secret, *extra) if s)
        self.vault_root = vault_root

    def _mask(self, text: str) -> str:
        return maskele_onekli(maskele(text, secrets=self.secrets, vault_root=self.vault_root))

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        masked = self._mask(msg)
        if masked != msg:
            record.msg = masked
            record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self._mask(record.exc_text)
        if record.stack_info:
            record.stack_info = self._mask(record.stack_info)
        return True


def _default_category(record: logging.LogRecord) -> str:
    cat = getattr(record, "category", None)
    if isinstance(cat, str) and cat:
        return cat[:64]
    if record.name.startswith("masa."):
        return record.name[5:].split(".")[0][:64]
    return record.name.split(".")[0][:64]


class JsonlFormatter(logging.Formatter):
    """Tek satır JSON: ts, level, logger, msg + varsa request_id, category, duration_ms, ok, error_class, detail."""

    def __init__(self, secrets: Iterable[str] = (), vault_root: Path | str | None = None) -> None:
        super().__init__()
        self.secrets = tuple(secrets)
        self.vault_root = vault_root

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        exc = record.exc_text or (logging.Formatter().formatException(record.exc_info) if record.exc_info else "")
        if exc:
            msg = f"{msg}\n{exc}" if msg else exc
        msg = maskele_onekli(maskele(msg, secrets=self.secrets, vault_root=self.vault_root))
        out: dict[str, Any] = {
            "ts": int(record.created * 1000),
            "level": record.levelname,
            "logger": record.name,
            "msg": msg[:4000],
        }
        rid = getattr(record, "request_id", None) or request_id_var.get()
        if rid:
            out["request_id"] = maskele(str(rid), secrets=self.secrets, vault_root=self.vault_root)[:120]
        out["category"] = _default_category(record)
        for src, dst in (("duration_ms", "duration_ms"), ("ok", "ok"), ("error_class", "error_class")):
            val = getattr(record, src, None)
            if val is not None:
                out[dst] = val
        if record.exc_info and record.exc_info[0] is not None:
            out.setdefault("error_class", record.exc_info[0].__name__)
        detail = getattr(record, "detail", None)
        if isinstance(detail, dict) and detail:
            clean: dict[str, Any] = {}
            for k, v in list(detail.items())[:12]:
                if isinstance(v, str):
                    clean[str(k)[:40]] = maskele(v, secrets=self.secrets, vault_root=self.vault_root)[:500]
                elif isinstance(v, (int, float, bool)) or v is None:
                    clean[str(k)[:40]] = v
            if clean:
                out["detail"] = clean
        try:
            return json.dumps(out, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            return json.dumps({"ts": out["ts"], "level": out["level"], "logger": out["logger"], "msg": msg[:1000]},
                              ensure_ascii=False, separators=(",", ":"))


def log_ek(*, category: str | None = None, diag_name: str | None = None, duration_ms: int | None = None,
           ok: bool | None = None, error_class: str | None = None, detail: dict[str, Any] | None = None,
           diag_recorded: bool = False) -> dict[str, Any]:
    """`logging` çağrılarında `extra=log_ek(...)` için yardımcı (yalnız dolu alanlar)."""
    out: dict[str, Any] = {}
    if category:
        out["category"] = category
    if diag_name:
        out["diag_name"] = diag_name
    if duration_ms is not None:
        out["duration_ms"] = int(duration_ms)
    if ok is not None:
        out["ok"] = bool(ok)
    if error_class:
        out["error_class"] = error_class
    if detail:
        out["detail"] = detail
    if diag_recorded:
        out["diag_recorded"] = True
    return out


def now_ms() -> int:
    return int(time.time() * 1000)
