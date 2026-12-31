"""P49: Dahili tarayıcı gezinme kaydı, hariç tutma listesi, FTS5 arama ve 15 dk TTL'li RAM sayfa paylaşımı.

Güvenlik kuralları (şartname §0, §3.1, §5 G3/G8/G9/G10/G11):
- Yalnız http/https şemaları kabul edilir; userinfo (user:pass@) reddedilir.
- Gezinme kaydında ?query ve #fragment tamamen soyulur; yalnız scheme://host[:port]/path saklanır.
- Kimlik doğrulama yolları (/oauth, /callback, /auth, /login, /signin, /sso, /saml, /reset-password, /magic-link) kaydedilmez.
- Hariç tutma eşleşmesi IDNA/UTS-46 + ASCII küçük harf + tam etiket sınırında çalışır; ham IP'ler varsayılan hariçtir;
  ayar veya liste bozuksa fail-closed davranılır.
- Kayıtsız sekme (incognito=True) DB, RAM ve loga 0 bayt yazar.
- Yerel dosya yolu (file:, C:\\, \\\\), vault kökü, ozel/, özel/ ve .depolar/ içeren girdiler forbidden_path ile reddedilir.
"""

import asyncio
from collections import deque
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
import ipaddress
import json
import logging
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from . import protocol as p
from .db.store import Database, SafeModeError
from .history.ingest import clean as clean_utf8, fold, strip_marks
from .history.service import fts_query, snippet, terms_of
from .sohbet.redact import mask_secrets
from .ws_control import ControlError

LOG = logging.getLogger("masa.browser")

EXCLUSIONS_KEY = "browser_exclusions"
AGENT_CONTROL_KEY = "browser_agent_control_enabled"
AGENT_RATE_LIMIT_PER_MIN = 240  # hızlı ajan dakikada 60'a takılıp bekliyordu
AGENT_EXEC_TIMEOUT_S = 15.0
AGENT_BATCH_TIMEOUT_S = 40.0
AGENT_ASK_TIMEOUT_S = 90.0  # arayüz kullanıcıya 60 sn sorar, sonra işlemi bitirir
AGENT_PAGE_TTL_S = 600.0
AGENT_PAUSED_MSG = "kullanıcı ajanı tarayıcıda durdurdu; Purrdesk'te Devam et demeden yeniden deneme, kullanıcıya sor"
AGENT_MASKED_LINE = "[yerel yol geçen satır gizlendi]"
PNG_B64_PREFIX = "iVBORw0KGgo"
TITLE_MAX_CHARS = 160
TEXT_MAX_CHARS = p.BROWSER_TEXT_MAX  # 12_288 (12 KB)
SHARE_TTL_MS = 15 * 60 * 1000  # 15 dakika
RATE_LIMIT_PER_MIN = 20
RATE_WINDOW_S = 60.0

# Varsayılan (silinemez) hariç tutma kalıpları (kamu/e-devlet/sağlık, banka/ödeme, kimlik/kasa, yerel ağ).
# Not: *.gov.tr genel jokeri `not-turkiye.gov.tr` yanlış pozitifini önlemek için (şartname §5 G9.3, §6.2.3)
# kullanılmaz; kamu/sağlık alan adları açıkça listelenir.
DEFAULT_EXCLUSIONS: tuple[str, ...] = (
    "turkiye.gov.tr",
    "xn--trkiye-3ya.gov.tr",
    "enabiz.gov.tr",
    "mhrs.gov.tr",
    "gib.gov.tr",
    "sgk.gov.tr",
    "osym.gov.tr",
    "garantibbva.com.tr",
    "ziraatbank.com.tr",
    "isbank.com.tr",
    "akbank.com",
    "yapikredi.com.tr",
    "vakifbank.com.tr",
    "halkbank.com.tr",
    "kuveytturk.com.tr",
    "denizbank.com",
    "qnb.com.tr",
    "teb.com.tr",
    "ing.com.tr",
    "enpara.com",
    "papara.com",
    "iyzico.com",
    "paypal.com",
    "stripe.com",
    "accounts.google.com",
    "login.microsoftonline.com",
    "1password.com",
    "bitwarden.com",
    "localhost",
    "*.localhost",
    "*.local",
)

AUTH_PATH_SEGMENTS: frozenset[str] = frozenset({
    "oauth",
    "oauth2",
    "callback",
    "auth",
    "login",
    "signin",
    "sign-in",
    "sso",
    "saml",
    "reset-password",
    "magic-link",
})

# İki parçalı ülke TLD ikincil etiketleri (*bank* gibi orta jokerlerde ana alan adı etiketini bulmak için, G9.3)
_SECOND_LEVEL_TLDS: frozenset[str] = frozenset({
    "com", "gov", "org", "net", "edu", "bel", "pol", "k12", "av", "dr", "mil", "gen", "nom", "co", "ac",
})

_BIDI_AND_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_CTRL_ALL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CTRL_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_UNICODE_DOTS_RE = re.compile(r"[\u3002\uff0e\uff61]")
_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$|^[a-z0-9]$")
_PAT_LABEL_RE = re.compile(r"^[a-z0-9*](?:[a-z0-9-*]{0,61}[a-z0-9*])?$")
_DRIVE_PATH_RE = re.compile(r"(?i)(?:^|[\s\"'=/\\(:])([a-z]:[\\/])")
# Kod ve liste ayraçlarının ( ` [ { < , ; ) ardındaki sürücü yolu. Aynı yerde LaTeX ({x:\alpha}) ve
# düzenli ifade ([a:/re/]) de geçer: yalnız ikinci bir ayraç, uzantı ya da bilinen kök klasör varsa yol sayılır.
_DRIVE_IN_CODE_RE = re.compile(
    r"(?i)[`\[{,;<>|\u2018-\u201f\u00ab]([a-z]:(?:\\[^\\/:*?\"<>|{}\[\]`\s]{2,}(?:\\|\.[a-z0-9])"
    r"|[\\/](?:users|windows|program files|programdata|documents and settings)\b))")
_FILE_SCHEME_RE = re.compile(r"(?i)(?:^|[\s\"'=(:])file:(?://|\\)")
_E4_FREE_RE = re.compile(r"(?i)(?:^|[^a-z0-9_])(ozel|özel|\.depolar)[. ]*[/\\]")
_E4_URL_SEG_RE = re.compile(r"(?i)[/\\](ozel|özel|\.depolar)[. ]*(?:[/\\?#\s\"')]|$)")


class BrowserError(ControlError):
    """Protokol ErrorCode değerini korur ve alt nedeni (`detail`) mesajda + öznitelikte taşır."""

    def __init__(self, code: p.ErrorCode, message: str, *, detail: str = "") -> None:
        full = f"{detail}: {message}" if detail and not message.startswith(f"{detail}:") else message
        super().__init__(code, full)
        self.detail = detail or code


class SanitizedUrl(str):
    """Hem `str` (geçerliyse temiz URL, değilse `""`) hem de `.ok`, `.url`, `.host`, `.reason` taşıyıcısı."""

    ok: bool
    url: str | None
    host: str | None
    reason: p.BrowserVisitReason

    def __new__(cls, url: str | None, host: str | None = None,
                reason: p.BrowserVisitReason = "ok") -> "SanitizedUrl":
        ok = bool(url and host and reason == "ok")
        obj = super().__new__(cls, url if ok and url else "")
        obj.ok = ok
        obj.url = url if ok else None
        obj.host = host if ok else None
        obj.reason = reason
        return obj


def _now() -> int:
    return int(time.time() * 1000)


def _ascii_lower_tr(text: str) -> str:
    """Türkçe büyük İ/I harflerini ASCII 'i' yaparak küçük harfe çevirir (G9.2: I -> ı hatasını önler)."""
    return text.replace("İ", "i").replace("I", "i").lower()


def strip_bidi_and_controls(text: str, *, keep_newlines: bool = False) -> str:
    """BiDi, sıfır genişlikli ve kontrol karakterlerini temizler (G8d, G10.3)."""
    cleaned = clean_utf8(text)
    cleaned = _BIDI_AND_ZW_RE.sub("", cleaned)
    if keep_newlines:
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
        return _CTRL_TEXT_RE.sub("", cleaned)
    return _CTRL_ALL_RE.sub(" ", cleaned)


def sanitize_title(title: str) -> str:
    """Başlığı kontrol/BiDi karakterlerinden arındırır ve 160 karakterle sınırlar (G8d)."""
    if not isinstance(title, str) or not title:
        return ""
    cleaned = " ".join(strip_bidi_and_controls(title, keep_newlines=False).split())
    return cleaned[:TITLE_MAX_CHARS]


def clean_shared_text(text: str) -> str:
    """Paylaşılan sayfa metninden BiDi/kontrol karakterlerini temizler ve 12.288 karakterle keser (G10.3)."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = strip_bidi_and_controls(text, keep_newlines=True).strip()
    return cleaned[:TEXT_MAX_CHARS]


def _iter_decoded_candidates(values: Iterable[str | None]) -> Iterable[str]:
    for raw in values:
        if not isinstance(raw, str) or not raw:
            continue
        candidates = {raw}
        with_unquote = unquote(raw)
        candidates.add(with_unquote)
        candidates.add(unquote(with_unquote))
        yield from candidates


def _norm_vault_root(vault_root: Path | str | None) -> str:
    if not vault_root:
        return ""
    v_str = str(vault_root).strip()
    if v_str and v_str not in (".", "/", "\\"):
        return fold(v_str.replace("\\", "/").rstrip("/"))
    return ""


def has_local_or_vault_path(*values: str | None, vault_root: Path | str | None = None, body: bool = False) -> bool:
    """G11: file:, C:\\, UNC (\\\\), ters bölü veya vault kök yolu içeriyor mu.

    `body=True` sayfa gövdesi ve yazılan metin içindir: adreste anlamı olmayan tek ters bölü düz metinde
    (`\\n`, düzenli ifade, LaTeX) sıradandır, yol sayılmaz; sürücü yolu, file:, UNC ve vault kökü yine yakalanır.
    """
    vault_norm = _norm_vault_root(vault_root)
    for text in _iter_decoded_candidates(values):
        low = text.lstrip().lower()
        if low.startswith(("file:", "c:\\", "c:/", "\\\\")):
            return True
        if ("\\\\" if body else "\\") in text or _FILE_SCHEME_RE.search(text) or _DRIVE_PATH_RE.search(text) \
                or _DRIVE_IN_CODE_RE.search(text):
            return True
        folded = fold(unicodedata.normalize("NFKC", text).replace("\\", "/"))
        if vault_norm and len(vault_norm) > 2 and vault_norm in folded:
            return True
    return False


def has_e4_or_local_path(*values: str | None, vault_root: Path | str | None = None, body: bool = False) -> bool:
    """G11: URL, başlık veya metin içinde file:, C:\\, UNC (\\\\), vault kökü, ozel/, özel/ veya .depolar/ var mı."""
    if has_local_or_vault_path(*values, vault_root=vault_root, body=body):
        return True
    for text in _iter_decoded_candidates(values):
        text = _BIDI_AND_ZW_RE.sub("", text).replace("­", "")  # görünmez karakterle bölünmüş "ö​zel/" kaçışı
        folded = fold(unicodedata.normalize("NFKC", text).replace("\\", "/"))
        if (
            _E4_FREE_RE.search(text)
            or _E4_FREE_RE.search(folded)
            or _E4_URL_SEG_RE.search(text)
            or _E4_URL_SEG_RE.search(folded)
        ):
            return True
    return False


def ensure_no_e4_or_local_path(*values: str | None, vault_root: Path | str | None = None, body: bool = False) -> None:
    if has_e4_or_local_path(*values, vault_root=vault_root, body=body):
        raise BrowserError(
            "forbidden_path",
            "forbidden_url: yerel dosya yolu veya özel/E4 yolu reddedildi",
            detail="forbidden_url",
        )


def _unrecorded(reason: p.BrowserVisitReason) -> p.BrowserVisitRecordResult:
    return p.BrowserVisitRecordResult(recorded=False, visit=None, reason=reason)


def _strip_host_port(raw_host: str) -> str | None:
    """Host dizgesinden köşeli parantez, `:port` ve sondaki noktaları (`.`) soyar."""
    if not isinstance(raw_host, str):
        return None
    s = raw_host.strip()
    if not s or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in s):
        return None
    if "://" in s:
        try:
            parts = urlsplit(s)
        except ValueError:
            return None
        if "@" in parts.netloc or not parts.hostname:
            return None
        s = parts.hostname
    elif "/" in s or "?" in s or "#" in s or "@" in s or "\\" in s:
        return None

    s = _UNICODE_DOTS_RE.sub(".", s)
    if s.startswith("["):
        end = s.find("]")
        if end == -1:
            return None
        rest = s[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
            if not 1 <= port <= 65535:
                return None
        return s[1:end].rstrip(".")
    if s.count(":") == 1:
        host_part, port_part = s.rsplit(":", 1)
        if not port_part.isdigit():
            return None
        port = int(port_part)
        if not 1 <= port <= 65535:
            return None
        s = host_part
    return s.rstrip(".")


def is_ip_host(host: str) -> bool:
    """Tam sayı, hex, sekizlik, kısaltılmış IPv4 veya IPv6 ham IP adreslerini tespit eder (G9.1)."""
    if not host:
        return False
    candidate = host.strip("[]")
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        pass
    if ":" in candidate:
        return True  # IPv6 benzeri veya geçersiz iki nokta
    labels = candidate.split(".")
    for lbl in labels:
        if not lbl:
            return True
        if lbl.isdigit():
            continue
        try:
            val = int(lbl, 8 if (lbl.startswith("0") and not lbl.lower().startswith(("0x", "0o", "0b"))) else 0)
            if val < 0:
                return True
        except ValueError:
            return False
    return True


def _idna_label(label: str) -> str | None:
    """Tek bir alan adı etiketini IDNA/Punycode ASCII küçük harfe çevirir."""
    if not label:
        return None
    low = _ascii_lower_tr(unicodedata.normalize("NFC", label))
    if low == "*":
        return "*"
    if "*" in low:
        # Orta jokerli kalıp (*bank* gibi)
        folded = strip_marks(fold(low))
        return folded if _PAT_LABEL_RE.match(folded) else None
    try:
        ascii_lbl = low.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    if not ascii_lbl or len(ascii_lbl) > 63 or not _HOST_LABEL_RE.match(ascii_lbl):
        return None
    # Punycode etiketinin geçerli Unicode'a çözülebildiğini doğrula
    if ascii_lbl.startswith("xn--"):
        try:
            ascii_lbl.encode("ascii").decode("idna")
        except UnicodeError:
            return None
    return ascii_lbl


def _fold_label(ascii_label: str) -> str:
    """IDNA ASCII etiketini Unicode'a çözüp diakritiksiz ASCII'ye (`xn--trkiye-3ya` -> `turkiye`) katlar."""
    try:
        uni = ascii_label.encode("ascii").decode("idna") if ascii_label.startswith("xn--") else ascii_label
    except UnicodeError:
        uni = ascii_label
    return strip_marks(fold(uni))


def normalize_host(raw_host: str) -> str | None:
    """Alan adını UTS-46/IDNA ASCII küçük harfe çevirir, son noktayı ve portu soyar (G9.2)."""
    stripped = _strip_host_port(raw_host)
    if not stripped or stripped.startswith(".") or ".." in stripped:
        return None
    if is_ip_host(stripped):
        return _ascii_lower_tr(stripped)
    labels: list[str] = []
    for raw_lbl in stripped.split("."):
        if "*" in raw_lbl:
            return None  # gerçek host joker içeremez
        ascii_lbl = _idna_label(raw_lbl)
        if not ascii_lbl:
            return None
        labels.append(ascii_lbl)
    out = ".".join(labels)
    return out if len(out) <= p.BROWSER_HOST_MAX else None


def normalize_exclusion_pattern(raw_pattern: str) -> str | None:
    """Hariç tutma kalıbını doğrular ve normalize eder (`turkiye.gov.tr`, `*.ornek.net`, `*bank*`)."""
    if not isinstance(raw_pattern, str):
        return None
    s = raw_pattern.strip()
    if not s or len(s) > p.BROWSER_HOST_MAX:
        return None
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in s):
        return None
    if any(ch in s for ch in ("/", "\\", "?", "#", "@")):
        return None
    s = _UNICODE_DOTS_RE.sub(".", s)
    if s.count(":") == 1 and not s.startswith("["):
        host_part, port_part = s.rsplit(":", 1)
        if not port_part.isdigit():
            return None
        s = host_part
    s = s.rstrip(".")
    if not s or s.startswith(".") or ".." in s:
        return None
    prefix = ""
    body = s
    if body.startswith("*."):
        prefix = "*."
        body = body[2:]
        if not body:
            return None
    labels: list[str] = []
    for raw_lbl in body.split("."):
        ascii_lbl = _idna_label(raw_lbl)
        if not ascii_lbl:
            return None
        labels.append(ascii_lbl)
    return prefix + ".".join(labels)


def _main_domain_index(labels: list[str]) -> int:
    """Ana alan adı etiketinin dizinini döner (ör. `sub.garantibbva.com.tr` -> `garantibbva` = 1)."""
    n = len(labels)
    if n <= 1:
        return 0
    if n >= 3 and labels[-2] in _SECOND_LEVEL_TLDS and len(labels[-1]) == 2:
        return n - 3
    return n - 2


def _extract_pattern_list(exclusions: Any) -> list[str] | None:
    """Hariç tutma girdisini doğrular; bozuksa None döner (G9.5 fail-closed)."""
    if exclusions is None or isinstance(exclusions, (str, bytes, int, float, bool)):
        return None
    if isinstance(exclusions, p.BrowserExclusions):
        if not exclusions.defaults:
            return None
        raw_items: list[Any] = [*exclusions.defaults, *exclusions.custom]
    elif isinstance(exclusions, (list, tuple, set, frozenset)):
        raw_items = list(exclusions)
    else:
        return None

    normalized: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            return None
        pat = normalize_exclusion_pattern(item)
        if pat is None:
            return None
        normalized.append(pat)
    for d in DEFAULT_EXCLUSIONS:
        dp = normalize_exclusion_pattern(d)
        if dp and dp not in normalized:
            normalized.append(dp)
    return normalized


def is_excluded_host(raw_host: str, exclusions: Any = DEFAULT_EXCLUSIONS) -> bool:
    """G9: Alan adının veya IP'nin hariç tutma listesiyle eşleşip eşleşmediğini denetler (fail-closed)."""
    patterns = _extract_pattern_list(exclusions)
    if patterns is None:
        return True  # G9.5: liste/ayar bozuksa fail-closed

    norm = normalize_host(raw_host)
    if not norm:
        return True  # G9.5: ayrıştırılamayan host fail-closed

    if is_ip_host(norm):
        return True  # G9.1: tüm ham IP adresleri (IPv4/IPv6/int/hex/octal) varsayılan hariç

    h_ascii = norm.split(".")
    h_fold = [_fold_label(lbl) for lbl in h_ascii]
    main_idx = _main_domain_index(h_ascii)
    main_ascii = h_ascii[main_idx]
    main_fold = h_fold[main_idx]

    for pat in patterns:
        base = pat[2:] if pat.startswith("*.") else pat
        if "*" in base:
            # G9.3: *bank* gibi orta jokerli kalıplar yalnızca ana alan adı etiketinde denetlenir
            p_labels = base.split(".")
            if len(p_labels) == 1:
                w = p_labels[0]
                if fnmatchcase(main_ascii, w) or fnmatchcase(main_fold, w):
                    return True
            else:
                tail_ascii = h_ascii[main_idx:]
                tail_fold = h_fold[main_idx:]
                if len(tail_ascii) == len(p_labels) and all(
                    fnmatchcase(a, w) or fnmatchcase(f, w)
                    for a, f, w in zip(tail_ascii, tail_fold, p_labels, strict=True)
                ):
                    return True
            continue

        p_ascii = base.split(".")
        p_fold = [_fold_label(lbl) for lbl in p_ascii]
        plen = len(p_ascii)
        if len(h_ascii) < plen:
            continue
        # G9.3: Tam etiket sınırında sonek eşleşmesi (turkiye.gov.tr ve giris.turkiye.gov.tr eşleşir;
        # not-turkiye.gov.tr eşleşmez).
        if h_ascii[-plen:] == p_ascii or h_fold[-plen:] == p_fold:
            return True

    return False


def _is_auth_path(path: str) -> bool:
    """G8c: /oauth, /callback, /auth, /login, /signin, /sso, /saml, /reset-password, /magic-link kontrolü."""
    if not path:
        return False
    decoded = _ascii_lower_tr(unquote(path))
    for raw_seg in decoded.split("/"):
        seg = raw_seg.strip()
        if not seg:
            continue
        base_seg = seg.split(";", 1)[0].split(".", 1)[0]
        if seg in AUTH_PATH_SEGMENTS or base_seg in AUTH_PATH_SEGMENTS:
            return True
    return False


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host  # IPv6 adreste köşeli parantez şart


def is_local_page(url: str, *, own_port: int | None = None) -> bool:
    """localhost, 127.0.0.1 ya da [::1] üstündeki sayfa mı? Purrdesk'in kendi servisi sayılmaz."""
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError:
        return False
    return (parts.scheme.lower() in ("http", "https") and "@" not in parts.netloc
            and (parts.hostname or "") in ("localhost", "127.0.0.1", "::1") and port not in (8770, own_port))


def strip_url_for_tab(url: str) -> tuple[str, str, bool] | None:
    """Açık sekme RAM durumu için URL'yi temizler (?query/#fragment soyulur; /login yolları korunur)."""
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw or len(raw) > p.BROWSER_URL_MAX:
        return None
    if any(c.isspace() or ord(c) < 32 or 127 <= ord(c) <= 159 for c in raw) or _BIDI_AND_ZW_RE.search(raw):
        return None
    if has_e4_or_local_path(raw):
        return None
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return None
    host = normalize_host(parts.hostname)
    if not host:
        return None
    default_port = 80 if scheme == "http" else 443
    port_suffix = f":{port}" if (port is not None and port != default_port) else ""
    clean_path = _strip_path_params(parts.path)
    return f"{scheme}://{_url_host(host)}{port_suffix}{clean_path}", host, scheme == "https"


def _strip_path_params(path: str) -> str:
    """Yol parametrelerini (`;jsessionid=...`, percent-encoded `%3b...`) sorgu gibi atar."""
    return re.sub(r"(?:;|%3[bB])[^/]*", "", clean_utf8(path))


def _video_query(host: str, path: str, query: str) -> str:
    """YouTube videosunun kimliği adresin sorgusundadır; yalnız o (v=) geçmişte saklanır (Cebrail kararı, 30.12.2026)."""
    if path != "/watch" or host not in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        return ""
    m = re.search(r"(?:^|&)v=([A-Za-z0-9_-]{11})(?:&|$)", query)
    return f"?v={m.group(1)}" if m else ""


def sanitize_visit_url(url: str, *, allow_auth_path: bool = False, keep_video: bool = False) -> SanitizedUrl:
    """G3 + G8: URL'yi doğrular, userinfo'yu reddeder, ?query ve #fragment'ı tamamen soyar, auth yollarını eler.

    `allow_auth_path=True` yalnız sayfa paylaşımı içindir (SSO/giriş sayfası paylaşılabilir; sorgu/fragment yine atılır).
    Ziyaret geçmişi kaydı varsayılan `False` ile auth yollarını kaydetmez.
    """
    if not isinstance(url, str):
        return SanitizedUrl(None, None, "invalid_url")
    raw = url.strip()
    if not raw or len(raw) > p.BROWSER_URL_MAX:
        return SanitizedUrl(None, None, "invalid_url")
    if any(c.isspace() or ord(c) < 32 or 127 <= ord(c) <= 159 for c in raw) or _BIDI_AND_ZW_RE.search(raw):
        return SanitizedUrl(None, None, "invalid_url")
    if has_e4_or_local_path(raw):
        return SanitizedUrl(None, None, "invalid_url")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return SanitizedUrl(None, None, "invalid_url")

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return SanitizedUrl(None, None, "invalid_url")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return SanitizedUrl(None, None, "invalid_url")

    host = normalize_host(parts.hostname)
    if not host:
        return SanitizedUrl(None, None, "invalid_url")

    if not allow_auth_path and _is_auth_path(parts.path):
        return SanitizedUrl(None, host, "auth_path")

    default_port = 80 if scheme == "http" else 443
    port_suffix = f":{port}" if (port is not None and port != default_port) else ""
    clean_path = _strip_path_params(parts.path)  # ;jsessionid=... / %3b... yol parametreleri de sorgu gibi atılır
    clean_url = f"{scheme}://{_url_host(host)}{port_suffix}{clean_path}{_video_query(host, clean_path, parts.query) if keep_video else ''}"
    return SanitizedUrl(clean_url, host, "ok")


# Adresin sırrı taşıyan bölümleri (giriş kodu, anahtar, oturum): ajanın gideceği adrese yazılmaz.
_SECRET_PARAM_RE = re.compile(r"(?:^|[_.\-\[])(?:code|token|jwt|key|apikey|sig|signature|secret|pass|passwd|password|pwd|parola|sifre|"
                              r"otp|pin|auth|session|sessionid|\w*sessid|sid|ticket|saml\w*|relaystate|credential|assertion)(?:$|[_.\-\]])", re.I)


def _agent_url_tail(raw: str) -> str:
    """Ajanın açacağı adresin ?sorgu ve #parça bölümü: arama, süzgeç, sayfa numarası ve uygulama yolu (#/…) kalır.
    Giriş sayfasında ya da sır taşıyan tek bir alan varsa hiçbiri kalmaz."""
    parts = urlsplit(raw.strip())
    if _is_auth_path(parts.path):
        return ""
    for piece in (parts.query, parts.fragment.partition("?")[2] or parts.fragment):
        for name, value in parse_qsl(piece, keep_blank_values=True):
            plain = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
            if _SECRET_PARAM_RE.search(plain) or mask_secrets(f"{name}={value}") != f"{name}={value}":
                return ""
    return (f"?{parts.query}" if parts.query else "") + (f"#{parts.fragment}" if parts.fragment else "")


def _row_to_visit(row: tuple[Any, ...]) -> p.BrowserVisit:
    return p.BrowserVisit(
        id=int(row[0]),
        url=str(row[1]),
        host=str(row[2]),
        title=str(row[3]),
        visited_at=int(row[4]),
        duration_ms=int(row[5]),
    )


def _norm_visit(url: str, host: str, title: str) -> str:
    return fold(f"{title} {host} {url}".strip())


class BrowserService:
    """P49 gezinme kaydı (SQLite) ve açık sayfa paylaşımı (yalnız RAM, 15 dk TTL) servisi."""

    def __init__(self, db: Database, *, vault_root: Path | str | None = None,
                 clock: Callable[[], int] = _now) -> None:
        self.db = db
        self.vault_root = vault_root
        self.clock = clock
        self._lock = threading.RLock()
        self._shared: dict[str, p.BrowserSharedPage] = {}
        self._open_tabs: list[dict[str, Any]] = []
        self._rate_times: deque[float] = deque()
        self._agent_rate: deque[float] = deque()
        # Ajanın son işlem yaptığı sekme: kimlik vermeden tıklar/yazarsa kullanıcı o arada başka sekmeye geçmiş olsa da oraya gider.
        self._agent_page: tuple[str, float] | None = None
        self._agent_deadline: dict[str, float] = {}
        self._agent_paused = False
        self.own_port: int | None = None
        self._agent_pending: dict[str, asyncio.Future[p.BrowserAgentReplyParams]] = {}
        self.publish: Callable[[str, Any], None] | None = None

    def _check_rate_limit(self) -> bool:
        now_m = time.monotonic()
        with self._lock:
            while self._rate_times and now_m - self._rate_times[0] >= RATE_WINDOW_S:
                self._rate_times.popleft()
            if len(self._rate_times) >= RATE_LIMIT_PER_MIN:
                return False
            self._rate_times.append(now_m)
            return True

    def _load_custom_exclusions(self, conn: sqlite3.Connection) -> list[str] | None:
        """Veritabanından kullanıcı tanımlı hariç tutma listesini okur; bozuksa None döner (fail-closed)."""
        if self.db.safe_mode:
            return None
        try:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (EXCLUSIONS_KEY,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return []
        try:
            val = json.loads(row[0])
        except (ValueError, TypeError):
            return None
        if not isinstance(val, list):
            return None
        out: list[str] = []
        for item in val:
            if not isinstance(item, str):
                return None
            pat = normalize_exclusion_pattern(item)
            if pat is None:
                return None
            if pat not in out:
                out.append(pat)
        return out

    def _load_exclusions(self, conn: sqlite3.Connection) -> p.BrowserExclusions | None:
        custom = self._load_custom_exclusions(conn)
        if custom is None:
            return None
        return p.BrowserExclusions(defaults=list(DEFAULT_EXCLUSIONS), custom=custom)

    def _invalidate_shared_on_navigation(self, new_url: str | None, page_id: str | None = None) -> None:
        """G10.2: Sekmede URL veya origin değiştiğinde açık paylaşımı otomatik sıfırlar.

        `page_id` verilirse yalnız o sekmenin paylaşımı düşer (DÜŞÜK-2: B sekmesi gezinince A'nın paylaşımı
        UI'da açık kalırken daemon'da sessizce bitmesin). Verilmezse (eski istemci) güvenli yönde hepsi düşer.
        """
        with self._lock:
            if not self._shared:
                return
            for pid, page in list(self._shared.items()):
                if page_id is not None and pid != page_id:
                    continue
                if not new_url or page.url != new_url:
                    self._shared.pop(pid, None)

    def on_navigation(self, page_id: str, new_url: str) -> None:
        """Belirli bir sekmede URL/origin değiştiğinde paylaşımı kapatır."""
        san = sanitize_visit_url(new_url, allow_auth_path=True)
        with self._lock:
            cur = self._shared.get(page_id)
            if cur is not None and (not san.ok or cur.url != san.url or cur.host != san.host):
                self._shared.pop(page_id, None)

    def visit_record(self, params: p.BrowserVisitRecordParams) -> p.BrowserVisitRecordResult:
        # Serbest metin (title) içinde ozel/, özel/, .depolar/, file:, C:\, \\ veya vault yolu varsa reddet
        ensure_no_e4_or_local_path(params.title, vault_root=self.vault_root)
        # URL veya redirect_chain içinde yerel dosya yolu (file:, C:\, \) veya vault kökü varsa reddet
        if has_local_or_vault_path(params.url, *params.redirect_chain, vault_root=self.vault_root):
            raise BrowserError(
                "forbidden_path",
                "forbidden_url: yerel dosya yolu veya özel/E4 yolu reddedildi",
                detail="forbidden_url",
            )
        # http(s) URL yolunda /ozel/, /özel/, /.depolar/ geçmesi yerel yol değildir: hata fırlatma, sessizce kaydetme
        if has_e4_or_local_path(params.url, *params.redirect_chain, vault_root=self.vault_root):
            self._invalidate_shared_on_navigation(None, params.page_id)
            return _unrecorded("path_policy")

        # G10.2: Kayıt (yeni ya da visit_id'li güncelleme) paylaşılan URL'den farklıysa paylaşımı düşür.
        # Paylaşım auth_path sayfalarını da kabul ettiğinden kıyaslama allow_auth_path=True ile yapılır;
        # visit_record'un kendi kaydı aşağıda varsayılan allow_auth_path=False ile auth_path'i yine atlar.
        cand = sanitize_visit_url(params.url, allow_auth_path=True)
        self._invalidate_shared_on_navigation(cand.url if cand.ok else None, params.page_id)

        if params.incognito:
            return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="incognito")

        def _op(conn: sqlite3.Connection) -> p.BrowserVisitRecordResult:
            exclusions = self._load_exclusions(conn)
            if exclusions is None:
                # G9.5: ayarlar bozuksa veya güvenli kipteyse fail-closed
                return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="excluded")

            # G9.4: redirect_chain içindeki herhangi bir ara adres hariç tutulmuşsa kaydetme
            for hop in params.redirect_chain:
                hop_san = sanitize_visit_url(hop)
                if not hop_san.ok:
                    return p.BrowserVisitRecordResult(recorded=False, visit=None, reason=hop_san.reason)
                if is_excluded_host(hop_san.host, exclusions):
                    return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="excluded")

            san = sanitize_visit_url(params.url, keep_video=True)
            if not san.ok or not san.url or not san.host:
                return p.BrowserVisitRecordResult(recorded=False, visit=None, reason=san.reason)
            if is_excluded_host(san.host, exclusions):
                return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="excluded")

            title = sanitize_title(params.title)
            duration_ms = max(0, int(params.duration_ms))

            if params.visit_id is not None:
                existing = conn.execute(
                    "SELECT id, url, host, title, visited_at, duration_ms FROM browser_visits WHERE id = ?",
                    (params.visit_id,),
                ).fetchone()
                # Kayıt silinmişse güncelleme onu geri getirmez; silinen kimlik başka sayfaya verilmişse (adres farklı)
                # o sayfanın başlığı ve süresi ezilmez.
                if existing is None or str(existing[1]) != san.url:
                    return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="ok")
                new_title = title if title else str(existing[3])
                norm = _norm_visit(str(existing[1]), str(existing[2]), new_title)
                row = conn.execute(
                    "UPDATE browser_visits SET title = ?, duration_ms = ?, norm = ? "
                    "WHERE id = ? RETURNING id, url, host, title, visited_at, duration_ms",
                    (new_title, duration_ms, norm, params.visit_id),
                ).fetchone()
                return p.BrowserVisitRecordResult(recorded=True, visit=_row_to_visit(row), reason="ok")

            if not self._check_rate_limit():
                return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="rate_limited")

            visited_at = int(params.visited_at) if params.visited_at is not None else self.clock()
            norm = _norm_visit(san.url, san.host, title)
            row = conn.execute(
                "INSERT INTO browser_visits (url, host, title, visited_at, duration_ms, norm) "
                "VALUES (?, ?, ?, ?, ?, ?) RETURNING id, url, host, title, visited_at, duration_ms",
                (san.url, san.host, title, visited_at, duration_ms, norm),
            ).fetchone()
            return p.BrowserVisitRecordResult(recorded=True, visit=_row_to_visit(row), reason="ok")

        try:
            return self.db.with_conn(_op, write=False)
        except SafeModeError:
            return p.BrowserVisitRecordResult(recorded=False, visit=None, reason="excluded")

    def visit_recent(self, params: p.BrowserVisitRecentParams) -> p.BrowserVisitList:
        host_filter: str | None = None
        if params.host is not None:
            host_filter = normalize_host(params.host)
            if not host_filter:
                raise BrowserError("bad_request", "geçersiz alan adı süzgeci")

        def _op(conn: sqlite3.Connection) -> list[p.BrowserVisit]:
            if host_filter:
                rows = conn.execute(
                    "SELECT id, url, host, title, visited_at, duration_ms FROM browser_visits "
                    "WHERE host = ? OR host LIKE ? ORDER BY visited_at DESC, id DESC LIMIT ?",
                    (host_filter, f"%.{host_filter}", params.limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, url, host, title, visited_at, duration_ms FROM browser_visits "
                    "ORDER BY visited_at DESC, id DESC LIMIT ?",
                    (params.limit,),
                ).fetchall()
            return [_row_to_visit(r) for r in rows]

        return p.BrowserVisitList(visits=self.db.with_conn(_op, write=False))

    def visit_search(self, params: p.BrowserVisitSearchParams) -> p.BrowserVisitSearchResult:
        terms = terms_of(params.query)
        if not terms:
            return p.BrowserVisitSearchResult(hits=[])

        host_filter: str | None = None
        if params.host is not None:
            host_filter = normalize_host(params.host)
            if not host_filter:
                raise BrowserError("bad_request", "geçersiz alan adı süzgeci")

        where = ["browser_visits_fts MATCH ?"]
        args: list[Any] = [fts_query(terms)]
        if host_filter:
            where.append("(v.host = ? OR v.host LIKE ?)")
            args.extend([host_filter, f"%.{host_filter}"])
        if params.since is not None:
            where.append("v.visited_at >= ?")
            args.append(params.since)
        if params.until is not None:
            where.append("v.visited_at <= ?")
            args.append(params.until)

        sql = (
            "SELECT v.id, v.url, v.host, v.title, v.visited_at, v.duration_ms "
            "FROM browser_visits_fts JOIN browser_visits v ON v.id = browser_visits_fts.rowid "
            "WHERE " + " AND ".join(where) + " ORDER BY bm25(browser_visits_fts), v.visited_at DESC, v.id DESC LIMIT ?"
        )
        args.append(params.limit)

        def _op(conn: sqlite3.Connection) -> list[p.BrowserVisitHit]:
            rows = conn.execute(sql, tuple(args)).fetchall()
            hits: list[p.BrowserVisitHit] = []
            for r in rows:
                visit = _row_to_visit(r)
                source = visit.title if (visit.title and any(
                    t in strip_marks(fold(visit.title)) for t in terms
                )) else (f"{visit.title} {visit.url}".strip() or visit.url)
                hits.append(p.BrowserVisitHit(visit=visit, snippet=snippet(source, terms)))
            return hits

        return p.BrowserVisitSearchResult(hits=self.db.with_conn(_op, write=False))

    def visit_clear(self, params: p.BrowserVisitClearParams) -> p.Empty:
        if not params.all and params.visit_id is None and not params.host:
            raise BrowserError("bad_request", "silme için visit_id, host veya all=True belirtilmeli")

        host_filter: str | None = None
        if params.host is not None:
            host_filter = normalize_host(params.host)
            if not host_filter:
                raise BrowserError("bad_request", "geçersiz alan adı")

        def _op(conn: sqlite3.Connection) -> None:
            if params.all:
                conn.execute("DELETE FROM browser_visits")
            elif params.visit_id is not None:
                conn.execute("DELETE FROM browser_visits WHERE id = ?", (params.visit_id,))
            elif host_filter is not None:
                conn.execute(
                    "DELETE FROM browser_visits WHERE host = ? OR host LIKE ?",
                    (host_filter, f"%.{host_filter}"),
                )

        try:
            self.db.with_conn(_op, write=True)
        except SafeModeError:
            raise BrowserError("internal", "veritabanı güvenli kipte") from None
        return p.Empty()

    def exclusions_get(self, _params: p.Empty | None = None) -> p.BrowserExclusions:
        def _op(conn: sqlite3.Connection) -> p.BrowserExclusions:
            custom = self._load_custom_exclusions(conn)
            if custom is None:
                raise BrowserError(
                    "bad_request",
                    "exclusions_corrupt: hariç tutma ayarı bozuk veya okunamadı",
                    detail="exclusions_corrupt",
                )
            return p.BrowserExclusions(defaults=list(DEFAULT_EXCLUSIONS), custom=custom)

        return self.db.with_conn(_op, write=False)

    def exclusions_set(self, params: p.BrowserExclusionsSetParams) -> p.BrowserExclusions:
        normalized_custom: list[str] = []
        for raw in params.custom:
            ensure_no_e4_or_local_path(raw, vault_root=self.vault_root)
            pat = normalize_exclusion_pattern(raw)
            if pat is None:
                raise BrowserError("bad_request", f"geçersiz hariç tutma kalıbı: {raw[:80]}")
            if pat not in normalized_custom:
                normalized_custom.append(pat)

        exclusions = p.BrowserExclusions(defaults=list(DEFAULT_EXCLUSIONS), custom=normalized_custom)

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO settings (key, value_json) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                    (EXCLUSIONS_KEY, json.dumps(normalized_custom, allow_nan=False)),
                )
                # G9.6: Yeni kalıpla eşleşen mevcut geçmiş satırlarını derhal sil (FTS5 tetikleyicisiyle dizinden de kalkar)
                rows = conn.execute("SELECT id, host FROM browser_visits").fetchall()
                to_delete = [int(vid) for vid, host in rows if is_excluded_host(str(host), exclusions)]
                if to_delete:
                    placeholders = ",".join("?" for _ in to_delete)
                    conn.execute(f"DELETE FROM browser_visits WHERE id IN ({placeholders})", tuple(to_delete))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

        try:
            self.db.with_conn(_op, write=True)
        except SafeModeError:
            raise BrowserError("internal", "veritabanı güvenli kipte") from None

        # RAM'deki paylaşılan sayfalardan yeni hariç tutma listesine girenleri de düşür
        with self._lock:
            for pid, shared in list(self._shared.items()):
                if is_excluded_host(shared.host, exclusions):
                    self._shared.pop(pid, None)

        return exclusions

    def page_share(self, params: p.BrowserPageShareParams) -> p.Empty:
        ensure_no_e4_or_local_path(params.url, params.title, vault_root=self.vault_root)
        ensure_no_e4_or_local_path(params.text, vault_root=self.vault_root, body=True)

        if params.incognito:
            with self._lock:
                self._shared.pop(params.page_id, None)
            if params.shared:
                raise BrowserError(
                    "forbidden_path",
                    "incognito: kayıtsız sekme ajanla paylaşılamaz",
                    detail="incognito",
                )
            return p.Empty()

        # Şifre alanı içeren sayfa (SSO giriş formu dahil) ajanla paylaşılabilir; şifre DEĞERİ shell
        # çıkarımında okunmaz/maskelenir (EXTRACT_JS input'ları atlar, AGENT_SNAPSHOT_JS password alanını maskeler).
        if not params.shared:
            with self._lock:
                self._shared.pop(params.page_id, None)
            LOG.info("tarayıcı sayfa paylaşımı kaldırıldı", extra={"category": "browser", "diag_name": "page_share"})
            return p.Empty()

        if not params.url:
            with self._lock:
                self._shared.pop(params.page_id, None)
            raise BrowserError("bad_request", "paylaşım için geçerli url gerekli")

        # SSO/giriş yolları (auth_path) paylaşılabilir; ?query/#fragment yine tamamen soyulur (token/code sızmaz).
        san = sanitize_visit_url(params.url, allow_auth_path=True)
        if not san.ok or not san.url or not san.host:
            with self._lock:
                self._shared.pop(params.page_id, None)
            raise BrowserError(
                "forbidden_path",
                f"forbidden_url: bu adres ajanla paylaşılamaz ({san.reason})",
                detail="forbidden_url",
            )

        exclusions = self.db.with_conn(self._load_exclusions, write=False)
        if exclusions is None or is_excluded_host(san.host, exclusions):
            with self._lock:
                self._shared.pop(params.page_id, None)
            raise BrowserError(
                "forbidden_path",
                "excluded: hariç tutulan alan adı ajanla paylaşılamaz",
                detail="excluded",
            )

        now = self.clock()
        shared_page = p.BrowserSharedPage(
            page_id=params.page_id,
            url=san.url,
            host=san.host,
            title=sanitize_title(params.title),
            shared_at=now,
            expires_at=now + SHARE_TTL_MS,
            text=clean_shared_text(params.text),
        )
        with self._lock:
            self._shared[params.page_id] = shared_page
        # Yalnız ad/host ve boyut; sayfa metni, başlık, sorgu dizesi ve şifre loglanmaz.
        LOG.info("tarayıcı sayfası ajanla paylaşıldı: host=%s metin=%d", san.host, len(shared_page.text),
                 extra={"category": "browser", "diag_name": "page_share", "ok": True})
        return p.Empty()

    def page_shared(self, _params: p.Empty | None = None) -> p.BrowserSharedList:
        self._ensure_not_paused()  # Durdur paylaşılan sayfa metnini de kapatır
        now = self.clock()
        exclusions = self.db.with_conn(self._load_exclusions, write=False)
        with self._lock:
            if exclusions is None:
                self._shared.clear()
                return p.BrowserSharedList(pages=[])
            alive: list[p.BrowserSharedPage] = []
            for pid, page in list(self._shared.items()):
                if now >= page.expires_at or is_excluded_host(page.host, exclusions):
                    self._shared.pop(pid, None)
                else:
                    alive.append(page)
            return p.BrowserSharedList(pages=alive)

    def tabs_sync(self, params: p.BrowserTabsSyncParams) -> p.Empty:
        """Açık (kayıtsız olmayan) sekmelerin RAM özetini günceller; DB'ye ve loga yazmaz."""
        tabs: list[dict[str, Any]] = []
        seen: set[str] = set()
        for t in params.tabs:
            if t.page_id in seen:
                continue
            seen.add(t.page_id)
            parsed = strip_url_for_tab(t.url) if t.url else None
            if parsed is None:
                tabs.append({
                    "page_id": t.page_id,
                    "url": "",
                    "host": "",
                    "https": False,
                    "title": sanitize_title(t.title),
                    "active": bool(t.active),
                    "has_password_field": bool(t.has_password_field),
                })
                continue
            clean_url, host, is_https = parsed
            tabs.append({
                "page_id": t.page_id,
                "url": clean_url,
                "host": host,
                "https": is_https,
                "title": sanitize_title(t.title),
                "active": bool(t.active),
                "has_password_field": bool(t.has_password_field),
            })
        with self._lock:
            self._open_tabs = tabs
        return p.Empty()

    def list_open_tabs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(t) for t in self._open_tabs]

    def get_open_tab(self, page_id: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            if page_id is not None:
                for t in self._open_tabs:
                    if t["page_id"] == page_id:
                        return dict(t)
                return None
            for t in self._open_tabs:
                if t.get("active"):
                    return dict(t)
            return dict(self._open_tabs[0]) if self._open_tabs else None

    # --- v0.3 (6): Ajan tarayıcı işlem izni (varsayılan KAPALI) ve hızlı kontrol köprüsü ---

    def _load_agent_control_enabled(self, conn: sqlite3.Connection) -> bool:
        if self.db.safe_mode:
            return False
        try:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (AGENT_CONTROL_KEY,)).fetchone()
        except sqlite3.Error:
            return False
        if not row or row[0] is None:
            return False
        try:
            return json.loads(row[0]) is True
        except (ValueError, TypeError):
            return False

    def agent_control_enabled(self) -> bool:
        """Ayarlar > Tarayıcı'daki 'Ajan tarayıcıda işlem yapabilir' izni (fail-closed: varsayılan False)."""
        try:
            return bool(self.db.with_conn(self._load_agent_control_enabled, write=False))
        except Exception:
            return False

    def _agent_target(self, params: p.BrowserAgentExecParams) -> dict[str, Any] | None:
        """Hedef sekme: verilen kimlik; yoksa numaralı öğe/kaydırma işlerinde ajanın son sekmesi, okurken etkin sekme."""
        if params.page_id is None and params.action not in ("snapshot", "screenshot") and self._agent_page:
            page_id, at = self._agent_page
            if time.monotonic() - at < AGENT_PAGE_TTL_S:
                tab = self.get_open_tab(page_id)
                if tab is not None:
                    return tab
                if params.action in ("click", "type"):
                    raise BrowserError("not_found", "çalıştığın sekme kapandı; masa_tarayici_sekmeler ile bakıp yeniden özetle")
        return self.get_open_tab(params.page_id)

    def _mask_local_lines(self, text: str) -> str:
        """Yerel dosya yolu geçen satır gizlenir, gerisi okunur (Cebrail kararı, 30.12.2026). ozel/ ve .depolar/ geçen sayfa
        yine tümüyle reddedilir (çağıran denetler)."""
        if not text or not has_local_or_vault_path(text, vault_root=self.vault_root, body=True):
            return text
        return "\n".join(AGENT_MASKED_LINE if has_local_or_vault_path(ln, vault_root=self.vault_root, body=True) else ln
                         for ln in text.split("\n"))

    def _check_agent_rate(self) -> bool:
        now_m = time.monotonic()
        with self._lock:
            while self._agent_rate and now_m - self._agent_rate[0] >= RATE_WINDOW_S:
                self._agent_rate.popleft()
            if len(self._agent_rate) >= AGENT_RATE_LIMIT_PER_MIN:
                return False
            self._agent_rate.append(now_m)
            return True

    def _host_blocked_for_agent(self, host: str, exclusions: p.BrowserExclusions | None, url: str = "") -> bool:
        if not host:
            return False
        # Bu bilgisayardaki geliştirme sayfası: geçmişe ve paylaşıma girmez ama ajan orada işlem yapabilir (kullanıcı listeye kendisi eklemediyse).
        if exclusions is not None and is_local_page(url, own_port=self.own_port):
            norm = normalize_host(host)
            return any(normalize_exclusion_pattern(x) == norm for x in exclusions.custom)
        return exclusions is None or is_excluded_host(host, exclusions)

    @staticmethod
    def _settle_future(fut: asyncio.Future, *, result: Any = None, exc: BaseException | None = None) -> None:
        """Geleceği sahibi olduğu olay döngüsünde güvenle sonlandırır (komut iş parçacığından çağrılabilir)."""
        def _apply() -> None:
            if fut.done():
                return
            if exc is not None:
                fut.set_exception(exc)
            else:
                fut.set_result(result)
        try:
            fut.get_loop().call_soon_threadsafe(_apply)
        except RuntimeError:  # döngü kapanmış
            pass

    def _cancel_all_agent_pending(self, reason: str, code: p.ErrorCode = "bad_request") -> None:
        with self._lock:
            pending = list(self._agent_pending.items())
            self._agent_pending.clear()
        for _rid, fut in pending:
            if not fut.done():
                self._settle_future(fut, exc=BrowserError(code, reason))

    def agent_stop(self, params: p.BrowserAgentStopParams) -> p.Empty:
        """Kullanıcı Esc ile veya ayarı kapatarak süren tüm ajan tarayıcı işlemlerini anında iptal eder."""
        if params.paused is not None:
            self._agent_paused = params.paused
        if params.paused is False:
            return p.Empty()
        reason = sanitize_title(params.reason) or "kullanıcı durdurdu (Esc)"
        self._cancel_all_agent_pending(reason, code="bad_request")
        return p.Empty()

    def agent_reply(self, params: p.BrowserAgentReplyParams) -> p.Empty:
        """Arayüzün yürüttüğü ajan tarayıcı işleminin sonucunu bekleyen isteğe iletir."""
        if params.pending:
            with self._lock:
                if params.request_id in self._agent_pending:
                    self._agent_deadline[params.request_id] = time.monotonic() + AGENT_ASK_TIMEOUT_S
            return p.Empty()
        with self._lock:
            fut = self._agent_pending.pop(params.request_id, None)
        if fut is not None and not fut.done():
            self._settle_future(fut, result=params)
        return p.Empty()

    async def agent_exec(self, params: p.BrowserAgentExecParams) -> p.BrowserAgentExecResult:
        """İzin açıksa ajan tarayıcı eylemini güvenlik kapılarından geçirip arayüze iletir."""
        t0 = time.monotonic()
        result = await self._agent_exec_inner(params)
        dur = int((time.monotonic() - t0) * 1000)
        # Yalnız eylem adı, hedef host (varsa) ve süre; sayfa metni, url sorgusu, yazılan metin ve görüntü yok.
        LOG.info("ajan tarayıcı eylemi: %s host=%s ok=%s %d ms", params.action, result.host or "-",
                 result.ok, dur, extra={"category": "browser", "diag_name": "agent_exec",
                                        "duration_ms": dur, "ok": bool(result.ok),
                                        "detail": {"action": params.action, "host": result.host or ""}})
        return result

    def _ensure_not_paused(self) -> None:
        if self._agent_paused:
            raise BrowserError("forbidden_path", AGENT_PAUSED_MSG, detail="agent_paused")

    async def _agent_exec_inner(self, params: p.BrowserAgentExecParams) -> p.BrowserAgentExecResult:
        if not self.agent_control_enabled():
            raise BrowserError(
                "forbidden_path",
                "ajan tarayıcı işlemi ayarlardan kapalı (Ayarlar > Genel, Tarayıcı bölümü: Ajan tarayıcıda işlem yapabilir)",
                detail="agent_control_disabled",
            )
        self._ensure_not_paused()
        if not self._check_agent_rate():
            raise BrowserError("limit_reached", "çok fazla ajan tarayıcı isteği; kısa süre sonra tekrar deneyin")

        exclusions = self.db.with_conn(self._load_exclusions, write=False)
        if exclusions is None:
            raise BrowserError("forbidden_path", "hariç tutma listesi okunamadı (fail-closed)")

        if params.action == "tabs":
            safe_tabs: list[p.BrowserOpenTab] = []
            for t in self.list_open_tabs():
                host = str(t.get("host") or "")
                url = str(t.get("url") or "")
                if url and (has_e4_or_local_path(url, vault_root=self.vault_root) or self._host_blocked_for_agent(host, exclusions, url)):
                    continue
                safe_tabs.append(p.BrowserOpenTab(
                    page_id=str(t["page_id"]),
                    url=url,
                    title=sanitize_title(str(t.get("title") or "")),
                    active=bool(t.get("active")),
                    has_password_field=bool(t.get("has_password_field")),
                ))
            return p.BrowserAgentExecResult(ok=True, tabs=safe_tabs, message=f"{len(safe_tabs)} açık sekme")

        target_page_id: str | None = params.page_id
        clean_nav_url = ""
        if params.action == "navigate":
            if not params.url:
                raise BrowserError("bad_request", "gezinme için geçerli http(s) adresi gerekli")
            ensure_no_e4_or_local_path(params.url, vault_root=self.vault_root)
            # SSO/giriş yolları dahil: allow_auth_path=True; sır taşıyan query/fragment ve ;param soyulur.
            san = sanitize_visit_url(params.url, allow_auth_path=True)
            if not san.ok or not san.url or not san.host:
                raise BrowserError("forbidden_path", f"bu adrese ajanla gidilemez ({san.reason})")
            if self._host_blocked_for_agent(san.host, exclusions, san.url):
                raise BrowserError("forbidden_path", "hariç tutulan siteye ajanla gidilemez")
            clean_nav_url = san.url + _agent_url_tail(params.url)
            if params.page_id is None and not params.new_tab and self._agent_page:
                # Kimlik verilmeyen gezinme ajanın kendi sekmesinde sürer; kullanıcının baktığı sayfa değişmez.
                last_id, at = self._agent_page
                if time.monotonic() - at < AGENT_PAGE_TTL_S and self.get_open_tab(last_id) is not None:
                    target_page_id = last_id
            if params.page_id is not None and not params.new_tab:
                tab = self.get_open_tab(params.page_id)
                if tab is None:
                    raise BrowserError("not_found", "hedef sekme açık değil veya kayıtsız sekme")
        else:
            if params.action == "batch":
                if not params.steps:
                    raise BrowserError("bad_request", "en az bir adım gerekli")
                for n, step in enumerate(params.steps, 1):
                    if step.action in ("click", "type", "hover") and not step.ref:
                        raise BrowserError("bad_request", f"{n}. adımda öğe ref numarası (ör. e1) gerekli")
                    if step.action == "type":
                        ensure_no_e4_or_local_path(step.text, vault_root=self.vault_root, body=True)
            if params.action in ("click", "type") and not params.ref:
                raise BrowserError("bad_request", f"'{params.action}' için öğe ref numarası (ör. e1) gerekli")
            if params.action == "type":
                ensure_no_e4_or_local_path(params.text, vault_root=self.vault_root, body=True)
            tab = self._agent_target(params)
            if tab is None:
                msg = "hedef sekme açık değil veya kayıtsız sekme" if params.page_id else "açık normal tarayıcı sekmesi yok"
                raise BrowserError("not_found", msg)
            target_page_id = str(tab["page_id"])
            tab_host = str(tab.get("host") or "")
            tab_url = str(tab.get("url") or "")
            if tab_url:
                ensure_no_e4_or_local_path(tab_url, vault_root=self.vault_root)
                san_cur = sanitize_visit_url(tab_url, allow_auth_path=True)
                if not san_cur.ok:
                    raise BrowserError("forbidden_path", f"bu sayfada ajan işlemi yasak ({san_cur.reason})")
            if self._host_blocked_for_agent(tab_host, exclusions, tab_url):
                raise BrowserError("forbidden_path", "hariç tutulan sitede ajan işlemi yasak")
            # B2: şifre alanı içeren (veya kasa doldurması yapılmış) sekmede ekran görüntüsü şifreyi açığa çıkarabilir.
            if params.action == "screenshot" and bool(tab.get("has_password_field")):
                raise BrowserError(
                    "forbidden_path",
                    "şifre alanı içeren sayfada ajan ekran görüntüsü yasak",
                    detail="screenshot_forbidden",
                )

        if self.publish is None:
            raise BrowserError("internal", "tarayıcı olay köprüsü hazır değil")

        loop = asyncio.get_running_loop()
        req_id = secrets.token_hex(8)
        fut: asyncio.Future[p.BrowserAgentReplyParams] = loop.create_future()
        with self._lock:
            self._agent_pending[req_id] = fut
        # İptal edilen isteği artık kimse beklemiyor olabilir; asyncio "never retrieved" diye günlüğe hata yazmasın.
        fut.add_done_callback(lambda f: f.cancelled() or f.exception())

        ev = p.BrowserAgentPrompt(
            request_id=req_id,
            action=params.action,
            page_id=target_page_id,
            url=clean_nav_url,
            new_tab=params.new_tab,
            ref=params.ref,
            text=params.text,
            delta_y=params.delta_y,
            wait_ms=params.wait_ms,
            submit=params.submit,
            snapshot=params.snapshot,
            steps=params.steps,
        )
        self.publish("browser.agent.request", ev)

        timeout_s = AGENT_BATCH_TIMEOUT_S if params.action == "batch" else (
            max(AGENT_EXEC_TIMEOUT_S, (params.wait_ms / 1000.0) + 5.0) if params.action == "wait" else AGENT_EXEC_TIMEOUT_S)
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                if not self.agent_control_enabled():
                    self._cancel_all_agent_pending("ajan tarayıcı izni işlem sırasında kapatıldı", code="forbidden_path")
                    raise BrowserError("forbidden_path", "ajan tarayıcı izni işlem sırasında kapatıldı")
                rem = max(deadline, self._agent_deadline.get(req_id, 0.0)) - time.monotonic()
                if rem <= 0:
                    raise BrowserError("bad_request", "tarayıcı işlemi zaman aşımına uğradı (Purrdesk penceresi açık mı?)")
                done, _ = await asyncio.wait({fut}, timeout=min(0.15, rem))
                if fut in done:
                    reply = fut.result()
                    break
        finally:
            with self._lock:
                self._agent_pending.pop(req_id, None)
                self._agent_deadline.pop(req_id, None)
        if self._agent_paused:
            raise BrowserError("forbidden_path", AGENT_PAUSED_MSG, detail="agent_paused")

        if not self.agent_control_enabled():
            raise BrowserError("forbidden_path", "ajan tarayıcı izni işlem sırasında kapatıldı")
        if not reply.ok:
            err_msg = sanitize_title(reply.message) or "tarayıcı işlemi başarısız"
            code: p.ErrorCode = "forbidden_path" if "yasak" in err_msg.lower() or "kapalı" in err_msg.lower() else "bad_request"
            raise BrowserError(code, err_msg)

        out_url = ""
        out_host = ""
        if reply.url:
            parsed = strip_url_for_tab(reply.url)
            if parsed is not None:
                out_url, out_host, _ = parsed
                if self._host_blocked_for_agent(out_host, exclusions, out_url):
                    raise BrowserError("forbidden_path", "hedef sayfa hariç tutulan alan adında")
        done_page = reply.page_id or target_page_id
        if done_page:
            self._agent_page = (done_page, time.monotonic())
        clean_snap = self._mask_local_lines(clean_shared_text(reply.snapshot))
        if clean_snap and has_e4_or_local_path(clean_snap, vault_root=self.vault_root, body=True):
            raise BrowserError("forbidden_path", "sayfa özetinde yasaklı yerel/E4 yol tespit edildi")
        img = reply.image_b64.strip()
        if img and not img.startswith(PNG_B64_PREFIX):
            raise BrowserError("bad_request", "geçersiz ekran görüntüsü biçimi")
        return p.BrowserAgentExecResult(
            ok=True,
            page_id=reply.page_id or target_page_id,
            url=out_url,
            host=out_host,
            title=sanitize_title(reply.title),
            snapshot=clean_snap,
            image_b64=img,
            message=sanitize_title(reply.message),
        )


def setup_browser(app: Any) -> BrowserService:
    """Tarayıcı komutlarını ControlHub'a bağlar (`wiring.py` tarafından çağrılır)."""
    st = app.state
    vault_root = getattr(getattr(st, "config", None), "vault_root", None)
    svc = BrowserService(st.db, vault_root=vault_root)
    svc.own_port = getattr(getattr(st, "config", None), "port", None)
    st.browser = svc
    hub = st.hub
    svc.publish = hub.publish
    hub.register("browser.visit.record", svc.visit_record, blocking=True)
    hub.register("browser.visit.recent", svc.visit_recent, blocking=True)
    hub.register("browser.visit.search", svc.visit_search, blocking=True)
    hub.register("browser.visit.clear", svc.visit_clear, blocking=True)
    hub.register("browser.exclusions.get", svc.exclusions_get, blocking=True)
    hub.register("browser.exclusions.set", svc.exclusions_set, blocking=True)
    hub.register("browser.page.share", svc.page_share, blocking=True)
    hub.register("browser.page.shared", svc.page_shared, blocking=True)
    hub.register("browser.tabs.sync", svc.tabs_sync)
    hub.register("browser.agent.exec", svc.agent_exec)
    hub.register("browser.agent.reply", svc.agent_reply)
    hub.register("browser.agent.stop", svc.agent_stop)
    return svc
