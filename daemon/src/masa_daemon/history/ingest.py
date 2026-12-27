"""P29: Claude oturum dökümlerini (projects/<cwd>/<id>.jsonl) yerel SQLite dizinine artımlı işler (K21, K22).

LLM'siz: her tur = kullanıcı istemi → araç adları → dokunulan dosyalar → son yanıtın ilk cümlesi.
- Artımlı: dosya başına (boyut, ofset, mtime) imleci; dosya küçülürse baştan, yarım son satır sonraki tura kalır.
- Bozuk ya da bilinmeyen satır türü sayılır, işi durdurmaz.
- Yapılandırılmış vault klasörünün ozel/.depolar altında çalışmış oturum ve gizli bayraklı oturum HİÇ yazılmaz (yazılmışsa silinir).
- Aynı oturum iki hesapta (P26 kopyası) tek kayıttır: en uzun döküm sahiptir.
Kendi bağlantısını kullanır (WAL): ana veritabanı kilidini uzun süre tutmaz.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

LOG = logging.getLogger("masa.history")
_SESSION_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MAX_LINE = 8 * 1024 * 1024  # bundan uzun satır (gömülü görsel vb.) ayrıştırılmaz, sayılır
MAX_PROMPT = 4000
MAX_HEAD = 240
MAX_ITEMS = 40
TITLE_LEN = 80
FULL_TITLE_LEN = 160
DISPLAY_TITLE_LEN = 40
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")
_FILE_KEYS = ("file_path", "notebook_path", "path")
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x1bc")
_CTRL_BIDI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
# Codex, AGENTS.md metnini ve ortam bilgisini kullanıcı rolüyle response_item olarak yazar; bunlar istem değildir.
CODEX_INJECTED_RE = re.compile(
    r"^\s*(?:<(?:user_instructions|environment_context|turn_aborted)\b"
    r"|# AGENTS\.md instructions for\b|<INSTRUCTIONS>)")
_SYS_BLOCK_RE = re.compile(r"<(system-reminder|local-command-caveat|local-command-stdout|local-command-stderr)>.*?</\1>", re.DOTALL)
_INTERRUPT_RE = re.compile(r"\[Request interrupted by user(?: for tool use)?\]")
_CMD_NAME_RE = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
_CMD_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
_HOUSEKEEPING = frozenset({"/clear", "/compact", "/model", "/config", "/status", "/login", "/logout", "/resume", "/cost", "/context",
                           "/usage", "/help", "/mcp", "/agents", "/permissions", "/plugin", "/effort", "/exit", "/doctor"})
_PATH_TOKEN_RE = re.compile(
    r"(?<![\w])(?:"
    r"[A-Za-z]:[\\/][^\s\"'<>|]+"
    r"|\\\\[^\s\"'<>|]+"
    r"|/(?:Users|home|var|etc|tmp|opt|mnt|root)/[^\s\"'<>|]+"
    r"|(?:\.[\\/])?(?:ozel|\.depolar)(?:[\\/][^\s\"'<>|]*)"
    r")",
    re.IGNORECASE,
)
_ZWJ = "\u200d"
_VAR_SELECTORS = frozenset({"\ufe0e", "\ufe0f"})


def _split_graphemes(text: str) -> list[str]:
    """Basit grafem kümeleme: birleşik işaret, varyasyon seçici, ten rengi, bayrak ve ZWJ emojileri ortadan bölünmez."""
    clusters: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        cur = [ch]
        i += 1
        # Bölgesel gösterge çifti (bayrak emojisi: 2 kod noktası)
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF and i < n and 0x1F1E6 <= ord(text[i]) <= 0x1F1FF:
            cur.append(text[i])
            i += 1
        while i < n:
            nxt = text[i]
            code = ord(nxt)
            if unicodedata.combining(nxt) or nxt in _VAR_SELECTORS or (0x1F3FB <= code <= 0x1F3FF):
                cur.append(nxt)
                i += 1
            elif nxt == _ZWJ and i + 1 < n:
                cur.append(nxt)
                cur.append(text[i + 1])
                i += 2
            else:
                break
        clusters.append("".join(cur))
    return clusters


def truncate_title(text: str, max_len: int = DISPLAY_TITLE_LEN) -> str:
    """Başlığı emoji/birleşik karakterleri bölmeden `max_len` grafeme kırpar (taşarsa '…')."""
    if max_len <= 0:
        return ""
    clusters = _split_graphemes(text)
    if len(clusters) <= max_len:
        return text
    if max_len == 1:
        return "…"
    return "".join(clusters[: max_len - 1]).rstrip() + "…"


def _clean_path_match(m: re.Match[str], vault_name: str) -> str:
    raw = m.group(0)
    trail = ""
    while raw and raw[-1] in ",.:;)]}":
        trail = raw[-1] + trail
        raw = raw[:-1]
    if not raw:
        return trail
    if is_private(raw, vault_name):
        return ""
    parts = [p for p in raw.replace("\\", "/").split("/") if p]
    if any(is_closed_dir_name(p) for p in parts):
        return ""
    base = parts[-1] if parts else ""
    if not base or (len(base) == 2 and base[1] == ":"):
        return trail
    return base + trail


def clean_title(raw: str | None, *, vault_name: str = "", max_len: int = TITLE_LEN) -> str | None:
    """Oturum/terminal başlığını temizler: ANSI, satır sonu, kontrol/bidi ve tam yolları arındırır; E4/özel sızdırmaz."""
    if not isinstance(raw, str) or not raw:
        return None
    text = clean(raw)
    text = _SYS_BLOCK_RE.sub(" ", text)
    if cmd := _CMD_NAME_RE.search(text):  # "/" komutu dökümde etiketlerle yazılır
        args = _CMD_ARGS_RE.search(text)
        rest = args.group(1).strip() if args else ""
        if not rest and cmd.group(1).lower() in _HOUSEKEEPING:
            return None  # /clear ile açılan oturumun adı sonraki istemden gelir
        text = f"{cmd.group(1)} {rest}"
    text = _ANSI_RE.sub("", text)
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = _CTRL_BIDI_RE.sub("", text)
    text = _PATH_TOKEN_RE.sub(lambda m: _clean_path_match(m, vault_name), text)
    text = " ".join(text.split()).strip()
    if not text:
        return None
    if is_private(text, vault_name):
        return None
    return truncate_title(text, max_len) or None


def _extract_custom_title(obj: dict[str, Any]) -> str | None:
    for key in ("customTitle", "custom_title", "title", "name"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


def _extract_summary(obj: dict[str, Any]) -> str | None:
    for key in ("summary", "title", "text"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


def fold(text: str) -> str:
    """Türkçe güvenli katlama: İ/I/ı → i, sonra casefold. Dizin ve sorgu aynı işlevden geçer."""
    return text.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()


def strip_marks(text: str) -> str:
    """FTS5 `remove_diacritics 2` ile aynı yönde: birleşik işaretleri (Mn; varyasyon seçicileri dahil) atar (ş→s, ç→c, ö→o)."""
    return "".join(c for c in unicodedata.normalize("NFD", text)
                   if not unicodedata.combining(c) and unicodedata.category(c) != "Mn")


def _fold_path_part(part: str) -> str:
    """Yol bileşeni için `fs_safety.fold_part` mantığı: NFKC, Cf (görünmez) silme, Türkçe harf
    katlama (ö→o, ç→c, ş→s, ğ→g, ü→u, ı/I/İ→i) ve sondaki nokta/boşluk atma (fail-closed)."""
    t = unicodedata.normalize("NFKC", part)
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    t = t.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
    return t.strip().rstrip(". ")


def _components(path: str) -> list[str]:
    r"""Yolu bileşenlerine ayırır: `.`/`..` çözülür, Windows'un bileşen sonundaki nokta/boşluğu yok saydığı
    gibi atılır, Unicode/Türkçe katlanır (`<vault>\projeler\..\özel.` de özeldir)."""
    out: list[str] = []
    for part in path.replace("\\", "/").split("/"):
        if part == "..":
            if out:
                out.pop()
            continue
        if part == ".":
            continue
        folded = _fold_path_part(part)
        if folded:
            out.append(folded)
    return out


_PRIVATE_DIRS = ("ozel", ".depolar")
_ENCODED_PRIVATE_TARGETS = ("ozel", "depolar")


def _encoded_token_is_private(token: str) -> bool:
    """Claude kodlamasında ASCII dışı/ayraç `-` olur: `özel`→`-zel`, `o\u200bzel`→`o-zel`,
    `.depolar`→`-depolar`. Token'daki art arda tireler eksilen/görünmez harfleri temsil eder;
    kalan harfler hedefin (`ozel`/`depolar`) sıralı bir alt dizisi olmalı, uzunluk hedeften az olamaz."""
    for target in _ENCODED_PRIVATE_TARGETS:
        if len(token) < len(target):
            continue
        j = 0
        for ch in token:
            if ch == "-":
                continue
            while j < len(target) and target[j] != ch:
                j += 1
            if j == len(target):
                break
            j += 1
        else:
            return True
    return False


def _has_encoded_private_at(rest: str) -> bool:
    """`rest` bir tirenin hemen ardından başlar; `-` veya son sınırında biten özel kodlu öneki arar."""
    return any(
        (k == len(rest) or rest[k] == "-") and _encoded_token_is_private(rest[:k])
        for k in range(1, len(rest) + 1)
    )


def _contains_encoded_private(text: str) -> bool:
    return any(ch == "-" and _has_encoded_private_at(text[i + 1:]) for i, ch in enumerate(text))


def is_closed_dir_name(name: str) -> bool:
    """Klasör adı katlandığında `ozel` / `.depolar` mı (görünmez karakter ve Türkçe harf dahil)?"""
    return _fold_path_part(name) in _PRIVATE_DIRS


def _claude_encode(name: str) -> str:
    """Claude Code'un klasör adı kodlaması: ASCII harf/rakam dışındaki her UTF-16 birimi `-` olur
    (küçük harfe çevirme kodlamadan SONRA: `İ`.lower() iki karakterdir)."""
    return "".join(c if c.isascii() and c.isalnum() else "-" * (2 if ord(c) > 0xFFFF else 1) for c in name).lower()


def is_private(path_or_cwd: str, vault_name: str = "") -> bool:
    r"""`ozel` / `.depolar` altında mı: tüm yol bileşenleri `fold_part` (ö→o, NFKC, Cf silme, küçük harf) ve
    `long_path` ile denetlenir. `vault_name` verilmişse vault kökünün herhangi bir derinliğindeki
    `ozel`/`.depolar` (Özel, o\u200bzel varyantları dahil) ve Claude'un kodlanmış vault klasör adları özeldir;
    vault dışındaki `C:\code\ozel` bu işlevde özel sayılmaz (arşiv ayrıca `_path_has_private_component` ile dışlar).
    `vault_name` boşsa güvenli tarafta kalınır (fail-closed): herhangi bir bileşen ozel/.depolar ise özeldir."""
    from ..vault.fs_safety import fold_part, long_path  # yerel içe aktarma: çevrim yok, import yükü küçük
    raw = path_or_cwd or ""
    cands = [raw]
    try:
        lp = str(long_path(Path(raw)))
        if lp != raw:
            cands.append(lp)
    except (OSError, ValueError):
        pass
    name_parts = _components(vault_name.strip())
    name = fold_part(name_parts[-1]) if name_parts else ""
    enc_re = (re.compile(rf"{re.escape(_claude_encode(vault_name.strip().rstrip(' .')))}-(?:.*-)?(?:-depolar|ozel)(?:-|$)")
              if vault_name.strip() else None)
    generic_enc = re.compile(r"(?:^|-)(?:depolar|ozel)(?:-|$)")
    marker = f"{_claude_encode(vault_name.strip().rstrip(' .'))}-" if vault_name.strip() else ""

    def _priv_part(part: str) -> bool:
        return (part in ("ozel", ".depolar") or part.rstrip(" .") in ("ozel", ".depolar")
                or (part.startswith(".") and part.lstrip(".") in ("ozel", "depolar"))
                or is_closed_dir_name(part))

    for cand in cands:
        parts = _components(cand)
        folded = [fold_part(part) for part in parts]
        if name:
            for i, part in enumerate(folded[:-1]):
                if part == name and any(_priv_part(folded[j]) for j in range(i + 1, len(folded))):
                    return True
            if enc_re is not None and any(enc_re.search(part) for part in folded):
                return True
            if marker:
                for part in folded:
                    start = 0
                    while (idx := part.find(marker, start)) != -1:
                        if _has_encoded_private_at(part[idx + len(marker):]):
                            return True
                        start = idx + 1
            continue
        for part in folded:
            if not part or (len(part) == 2 and part[1] == ":"):
                continue
            if _priv_part(part):
                return True
        if any(generic_enc.search(part) for part in folded):
            return True
        if any(_contains_encoded_private(part) for part in folded):
            return True
    return False


@lru_cache(maxsize=512)
def is_private_cwd(cwd: str, vault_name: str = "") -> bool:
    """is_private + normalize (NFKC/Cf/Mn/ö→o) + gerçek yol (junction/sembolik bağ özel klasöre çıkıyorsa da özel)."""
    if is_private(cwd, vault_name):
        return True
    norm = _normalize_private_path(cwd)
    if norm != cwd and is_private(norm, vault_name):
        return True
    try:
        real = os.path.realpath(cwd)
    except (OSError, ValueError):
        return False
    if real != cwd and is_private(real, vault_name):
        return True
    real_norm = _normalize_private_path(real)
    return real_norm != norm and is_private(real_norm, vault_name)


def _normalize_private_path(value: str) -> str:
    """NFKC + Cf/Mn (sıfır genişlik ve varyasyon seçicileri dahil) temizliği + Türkçe katlama (ö→o): `ozel` varyantları yakalanır."""
    text = unicodedata.normalize("NFKC", value)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Mn"))
    return strip_marks(fold(text))


def is_private_file_path(val: str, vault_name: str = "") -> bool:
    """Araç çağrısındaki dosya yolu özel mi: is_private_cwd + göreli `ozel/...`, `.depolar/...` (katlanmış)."""
    if is_private_cwd(val, vault_name):
        return True
    norm = _normalize_private_path(val)
    if not norm:
        return False
    if is_private(norm, vault_name):
        return True
    if norm.startswith(("/", "\\")) or (len(norm) >= 2 and norm[1] == ":"):
        return False
    parts = _components(norm)
    return bool(parts) and parts[0] in _PRIVATE_DIRS


def clean(text: str) -> str:
    """SQLite'a bağlanamayan karakterleri (eşsiz vekil karakter, ör. JSON kaçışı u-d800) değiştirir."""
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


MAX_INT = 2 ** 62
QUARANTINE_SLACK_S = 2.0  # saat/dosya sistemi zaman damgası farkı payı


def _ms(ts: Any) -> int | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def first_sentence(text: str) -> str:
    text = " ".join(text.split())
    return clean(_SENTENCE.split(text, maxsplit=1)[0][:MAX_HEAD])


@dataclass
class Turn:
    seq: int
    ts: int | None
    prompt: str
    tools: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    reply_head: str = ""
    dirty: bool = True

    def norm(self) -> str:
        return fold(" ".join([self.prompt, self.reply_head, " ".join(self.tools), " ".join(self.files)]))


@dataclass
class Stats:
    files: int = 0
    lines: int = 0
    bad: int = 0
    unknown: int = 0
    skipped_private: int = 0


KNOWN_TYPES = {"user", "assistant", "summary", "system", "file-history-snapshot", "attachment", "progress",
               "queue-operation", "custom-title", "tag"}


def _typed(text: str) -> str | None:
    """Kullanıcının yazdığı metin; Claude Code'un 'user' rolüyle eklediği kesme işareti ve sistem bloğu istem değildir."""
    text = text.strip()
    if _INTERRUPT_RE.fullmatch(text) or (text.startswith("<") and not _SYS_BLOCK_RE.sub("", text).strip()):
        return None
    return text or None


def _prompt_of(msg: Any) -> str | None:
    """Gerçek kullanıcı istemi; araç sonucu taşıyan 'user' satırı istem değildir."""
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    if isinstance(content, str):
        return _typed(content)
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return None
        texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return _typed("\n".join(t for t in texts if isinstance(t, str)))
    return None


class Parser:
    """Tek dosyanın satırlarını turlara çevirir; açık son tur artımlı okumada sürdürülür."""

    def __init__(self, open_turn: Turn | None, next_seq: int, vault_name: str = "") -> None:
        self.vault_name = vault_name
        self.turns: list[Turn] = [open_turn] if open_turn is not None else []
        self.next_seq = next_seq
        self.cwd: str | None = None
        self.private = False
        self.started: int | None = None
        self.ended: int | None = None
        self.ctx: int | None = None
        self.custom_title: str | None = None
        self.summary: str | None = None
        self.stats = Stats()

    def feed(self, raw: bytes) -> None:
        self.stats.lines += 1
        if len(raw) > MAX_LINE:
            self.stats.bad += 1
            return
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            self.stats.bad += 1
            return
        if not isinstance(obj, dict):
            self.stats.bad += 1
            return
        kind = obj.get("type")
        if kind not in KNOWN_TYPES:
            self.stats.unknown += 1
        cwd = obj.get("cwd")
        if isinstance(cwd, str) and cwd:
            self.cwd = clean(cwd)
            if is_private_cwd(cwd, self.vault_name):
                self.private = True
        ts = _ms(obj.get("timestamp"))
        if ts is not None:
            self.started = ts if self.started is None else min(self.started, ts)
            self.ended = ts if self.ended is None else max(self.ended, ts)
        if obj.get("isSidechain") is True:
            return
        if kind == "custom-title":
            raw_ct = _extract_custom_title(obj)
            if raw_ct is not None:
                cleaned = clean_title(raw_ct, vault_name=self.vault_name)
                if cleaned:
                    self.custom_title = cleaned
            return
        if kind == "summary":
            raw_sum = _extract_summary(obj)
            if raw_sum is not None:
                cleaned = clean_title(raw_sum, vault_name=self.vault_name)
                if cleaned:
                    self.summary = cleaned
            return
        if kind not in ("user", "assistant"):
            return
        if kind == "user":
            if obj.get("isMeta") or obj.get("isCompactSummary"):
                return
            prompt = _prompt_of(obj.get("message"))
            if prompt is not None:
                self.turns.append(Turn(self.next_seq, ts, clean(prompt[:MAX_PROMPT])))
                self.next_seq += 1
            return
        msg = obj.get("message")
        if not isinstance(msg, dict):
            return
        usage = msg.get("usage")
        if isinstance(usage, dict):
            total = sum(v for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                        if isinstance(v := usage.get(k), int) and not isinstance(v, bool))
            if total:
                self.ctx = min(total, MAX_INT)
        if not self.turns:  # istemsiz başlangıç (ör. sürdürülen oturumun ilk yanıtı): boş istemli tur
            self.turns.append(Turn(self.next_seq, ts, ""))
            self.next_seq += 1
        turn = self.turns[-1]
        content = msg.get("content")
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "text" and isinstance(c.get("text"), str) and c["text"].strip():
                turn.reply_head = first_sentence(c["text"])
                turn.dirty = True
            elif c.get("type") == "tool_use":
                name = c.get("name")
                if isinstance(name, str) and name and name not in turn.tools and len(turn.tools) < MAX_ITEMS:
                    turn.tools.append(clean(name[:64]))
                    turn.dirty = True
                inp = c.get("input")
                for key in _FILE_KEYS:
                    val = inp.get(key) if isinstance(inp, dict) else None
                    if (isinstance(val, str) and val and val not in turn.files and len(turn.files) < MAX_ITEMS
                            and not is_private_file_path(val, self.vault_name)):  # özel klasördeki dosya adı da sızmaz
                        turn.files.append(clean(val[:400]))
                        turn.dirty = True


def _join_text(val: Any) -> str:
    """İçerik parçalarından düz metin: str, list[{type,text}] ya da dict."""
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                for key in ("text", "content", "output"):
                    if isinstance(item.get(key), str):
                        out.append(item[key])
                        break
        return "\n".join(x for x in out if x)
    if isinstance(val, dict):
        for key in ("text", "content", "output"):
            if key in val:
                return _join_text(val[key])
    return ""


def _ms_value(value: Any) -> int | None:
    """ISO metin ya da Unix ms/sn sayısını Unix milisaniyeye çevirir."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = int(value)
        if v <= 0:
            return None
        return v if v > 10**11 else v * 1000
    return _ms(value)


_NOT_HIDDEN_VALUES = frozenset({"0", "false", "no", "off", "hayir", "hayır", "public", "visible", "acik", "açık", ""})
_HIDDEN_VISIBILITY = frozenset({"hidden", "private", "gizli", "ozel", "özel"})
_VISIBLE_VISIBILITY = frozenset({"", "public", "visible", "open", "acik", "açık", "normal"})


def _hidden_marker(obj: Any) -> bool:
    """Sağlayıcı üst verisinde açık gizli/özel işareti (fail-closed: bozuk/belirsiz değer gizli sayılır)."""
    if not isinstance(obj, dict):
        return False
    for key in ("hidden", "is_hidden", "isHidden", "private", "is_private", "isPrivate"):
        if key not in obj:
            continue
        val = obj.get(key)
        if val is None or val is False:
            continue
        if isinstance(val, bool):
            return True
        if isinstance(val, (int, float)):
            if val != 0:
                return True
            continue
        if isinstance(val, str):
            if val.strip().lower() in _NOT_HIDDEN_VALUES:
                continue
            return True
        return True  # belirsiz non-false değer (liste/dict/nesne)
    if "visibility" in obj:
        vis = obj.get("visibility")
        if isinstance(vis, str):
            v = vis.strip().lower()
            if v in _HIDDEN_VISIBILITY:
                return True
            if v not in _VISIBLE_VISIBILITY:
                return True
        elif vis not in (None, False, 0):
            return True
    meta = obj.get("metadata")
    if isinstance(meta, str) and meta.strip():
        try:
            meta = json.loads(meta)
        except (ValueError, RecursionError):
            return True  # bozuk JSON: fail-closed
    if meta is not None and meta is not obj:
        if isinstance(meta, dict):
            return _hidden_marker(meta)
        if isinstance(meta, list):
            return any(isinstance(m, dict) and _hidden_marker(m) for m in meta)
        if meta is False or meta == 0 or meta == "":
            return False
        return True
    return False


class CodexParser:
    """Codex CLI rollout JSONL (`session_meta`, `response_item`, `event_msg`) → turlar.

    Yeni biçimde metin `response_item.message` satırlarındadır; `event_msg` yalnız eski biçimde
    (`response_item` hiç yoksa) kullanılır. Araç adları ve dosya yolları turlara eklenir.
    """

    def __init__(self, open_turn: Turn | None, next_seq: int, vault_name: str = "", *,
                 sid: str | None = None, cwd: str | None = None, event_messages: bool = False) -> None:
        self.vault_name = vault_name
        self.turns: list[Turn] = [open_turn] if open_turn is not None else []
        self.next_seq = next_seq
        self.sid = sid
        self.sid_kesin = False  # dosyanın ilk session_meta kimliği alındı
        self.cwd: str | None = None
        self.private = False
        self.hidden = False
        self.event_messages = event_messages
        self.started: int | None = None
        self.ended: int | None = None
        self.ctx: int | None = None
        self.custom_title: str | None = None
        self.summary: str | None = None
        self.stats = Stats()
        if cwd:
            self._set_cwd(cwd)

    def _set_cwd(self, cwd: Any) -> None:
        if isinstance(cwd, str) and cwd:
            self.cwd = clean(cwd)
            if is_private_cwd(cwd, self.vault_name):
                self.private = True

    def _touch(self, ts: int | None) -> None:
        if ts is None:
            return
        self.started = ts if self.started is None else min(self.started, ts)
        self.ended = ts if self.ended is None else max(self.ended, ts)

    def _ensure_turn(self, ts: int | None) -> Turn:
        if not self.turns:
            self.turns.append(Turn(self.next_seq, ts, ""))
            self.next_seq += 1
        return self.turns[-1]

    def _add_tool(self, name: Any, args: Any, ts: int | None) -> None:
        turn = self._ensure_turn(ts)
        if isinstance(name, str) and name and name not in turn.tools and len(turn.tools) < MAX_ITEMS:
            turn.tools.append(clean(name[:64]))
            turn.dirty = True
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                args = None
        if isinstance(args, dict):
            for key in (*_FILE_KEYS, "filePath", "file"):
                val = args.get(key)
                if (isinstance(val, str) and val and val not in turn.files and len(turn.files) < MAX_ITEMS
                        and not is_private_file_path(val, self.vault_name)):
                    turn.files.append(clean(val[:400]))
                    turn.dirty = True

    def feed(self, raw: bytes) -> None:
        self.stats.lines += 1
        if len(raw) > MAX_LINE:
            self.stats.bad += 1
            return
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            self.stats.bad += 1
            return
        if not isinstance(obj, dict):
            self.stats.bad += 1
            return
        ts = _ms_value(obj.get("timestamp"))
        self._touch(ts)
        rtype = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            if rtype not in ("session_meta", "response_item", "event_msg", "turn_context", "compacted"):
                self.stats.unknown += 1
            return
        if rtype == "session_meta":
            pid = payload.get("id")
            # Çatallanan (fork) oturum üst oturumun session_meta satırını da kopyalar: ilk satırdaki kimlik geçerlidir
            if isinstance(pid, str) and pid.strip() and not self.sid_kesin:
                self.sid = clean(pid.strip())
                self.sid_kesin = True
            self._set_cwd(payload.get("cwd"))
            self._touch(_ms_value(payload.get("timestamp")))
            if _hidden_marker(payload):
                self.hidden = True
            for key in ("title", "name", "customTitle", "custom_title"):
                val = payload.get(key)
                if isinstance(val, str) and val.strip():
                    cleaned = clean_title(val, vault_name=self.vault_name)
                    if cleaned:
                        self.custom_title = cleaned
                    break
            return
        if rtype == "turn_context":
            self._set_cwd(payload.get("cwd"))
            return
        if rtype == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                text = _join_text(payload.get("content"))
                if role == "user":
                    if text.strip() and not CODEX_INJECTED_RE.match(text):
                        self.turns.append(Turn(self.next_seq, ts, clean(text.strip()[:MAX_PROMPT])))
                        self.next_seq += 1
                elif role == "assistant":
                    if text.strip():
                        turn = self._ensure_turn(ts)
                        turn.reply_head = first_sentence(text)
                        turn.dirty = True
                return
            if ptype in ("function_call", "custom_tool_call", "local_shell_call", "web_search_call", "mcp_tool_call"):
                name = payload.get("name") if isinstance(payload.get("name"), str) else ptype
                args = payload.get("arguments") if "arguments" in payload else payload.get("input")
                if args is None and isinstance(payload.get("action"), dict):
                    args = payload["action"]
                self._add_tool(name, args, ts)
                return
            if ptype in ("reasoning", "function_call_output", "custom_tool_call_output", "local_shell_call_output"):
                return
            self.stats.unknown += 1
            return
        if rtype == "event_msg":
            etype = payload.get("type")
            if etype == "token_count":
                info = payload.get("info") if isinstance(payload.get("info"), dict) else payload
                usage = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
                if usage is None:
                    usage = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else info
                total = usage.get("input_tokens") if isinstance(usage, dict) else None
                if not isinstance(total, int) or isinstance(total, bool):
                    total = usage.get("total_tokens") if isinstance(usage, dict) else None
                if isinstance(total, int) and not isinstance(total, bool) and total > 0:
                    self.ctx = min(total, MAX_INT)
                return
            if self.event_messages:
                if etype == "user_message" and isinstance(payload.get("message"), str) and payload["message"].strip():
                    self.turns.append(Turn(self.next_seq, ts, clean(payload["message"].strip()[:MAX_PROMPT])))
                    self.next_seq += 1
                elif etype == "agent_message" and isinstance(payload.get("message"), str) and payload["message"].strip():
                    turn = self._ensure_turn(ts)
                    turn.reply_head = first_sentence(payload["message"])
                    turn.dirty = True
            return
        if rtype == "compacted":
            return
        self.stats.unknown += 1


def codex_uses_event_messages(path: Path) -> bool:
    """Dosyada hiç `response_item` yoksa eski Codex biçimi: event_msg metinleri kullanılır."""
    try:
        with open(path, "rb") as f:
            tail = b""
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    return True
                buf = tail + chunk
                if b'"response_item"' in buf:
                    return False
                tail = buf[-64:]
    except OSError:
        return False


def _codex_peek(path: Path) -> dict[str, Any]:
    """İlk `session_meta` satırındaki payload (kimlik, cwd, gizli işareti)."""
    try:
        with open(path, "rb") as f:
            line = f.readline(MAX_LINE + 1)
    except OSError:
        return {}
    if len(line) > MAX_LINE:
        return {}
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    if isinstance(obj, dict) and obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
        return obj["payload"]
    return {}


_CODEX_UUID = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")


def _codex_fallback_sid(path: Path) -> str:
    stem = path.stem
    if stem.lower().startswith("rollout-"):
        stem = stem[len("rollout-"):]
    m = _CODEX_UUID.search(stem)
    base = m.group(1) if m else stem
    return (base or path.stem or "codex").lower()


HEAD_BYTES = 4096


def head_of(path: Path, limit: int) -> str:
    """Dosyanın ilk `limit` (en çok HEAD_BYTES) baytının özeti: "n:sha1"."""
    n = min(limit, HEAD_BYTES)
    with open(path, "rb") as f:
        data = f.read(n)
    return f"{len(data)}:{hashlib.sha1(data).hexdigest()}"


def head_matches(path: Path, head: str | None) -> bool:
    if not head or ":" not in head:
        return False
    try:
        n = int(head.split(":", 1)[0])
        return head_of(path, n) == head
    except (OSError, ValueError):
        return False


@dataclass(frozen=True)
class Root:
    """Bir sağlayıcının ayar/veri dizini ve hesap kimliği (`provider`: claude | codex | opencode)."""
    config_dir: Path
    account: str | None
    provider: str = "claude"


def discover(roots: Iterable[Root]) -> list[tuple[Path, Root]]:
    """Claude: projects/<klasör>/<oturum>.jsonl dosyaları. Alt ajan dökümleri (daha derin) oturum sayılmaz."""
    out: list[tuple[Path, Root]] = []
    seen: set[str] = set()
    for root in roots:
        if (root.provider or "claude") != "claude":
            continue
        base = root.config_dir / "projects"
        try:
            key = str(base.resolve()).lower()
        except OSError:
            continue
        if key in seen or not base.is_dir():
            continue
        seen.add(key)
        try:
            for f in base.glob("*/*.jsonl"):
                if _SESSION_RE.fullmatch(f.stem) and f.is_file():
                    out.append((f, root))
        except OSError:
            continue
    return out


def discover_codex(roots: Iterable[Root]) -> list[tuple[Path, Root]]:
    """Codex: <CODEX_HOME>/sessions/**/*.jsonl (ve varsa archived_sessions/**/*.jsonl)."""
    out: list[tuple[Path, Root]] = []
    seen: set[str] = set()
    for root in roots:
        if root.provider != "codex":
            continue
        for base in (root.config_dir / "sessions", root.config_dir / "archived_sessions"):
            try:
                if not base.is_dir():
                    continue
                key = str(base.resolve()).lower()
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            try:
                for f in base.rglob("*.jsonl"):
                    if not f.is_file():
                        continue
                    try:
                        fkey = str(f.resolve()).lower()
                    except OSError:
                        fkey = str(f).lower()
                    if fkey in seen:
                        continue
                    seen.add(fkey)
                    out.append((f, root))
            except OSError:
                continue
    return out


def opencode_db_path(root: Root) -> Path:
    p = Path(root.config_dir)
    return p if p.suffix.lower() == ".db" else p / "opencode.db"


def discover_opencode(roots: Iterable[Root]) -> list[tuple[Path, Root]]:
    """OpenCode: <veri dizini>/opencode.db (salt-okunur açılır)."""
    out: list[tuple[Path, Root]] = []
    seen: set[str] = set()
    for root in roots:
        if root.provider != "opencode":
            continue
        db = opencode_db_path(root)
        try:
            if not db.is_file():
                continue
            key = str(db.resolve()).lower()
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append((db, root))
    return out


def _json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        val = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return val if isinstance(val, dict) else {}


class Indexer:
    def __init__(self, db_path: Path | str, project_of: Callable[[str], str | None] = lambda _c: None,
                 conn: sqlite3.Connection | None = None, vault_name: str = "",
                 quarantine: Callable[[], list[tuple[str, float, float | None]]] | None = None) -> None:
        self.vault_name = vault_name
        self.conn = conn or sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=10000")
        self.project_of = project_of
        # P30 denetim: (Claude klasör adı, başlangıç sn, bitiş sn | None): gizli terminal açıkken o klasörde doğan
        # dökümler (hook gelmediyse oturum kimliği bilinmez) kimlik bağlanana kadar dizine girmez. Varsayılan:
        # veritabanındaki hidden_windows (daemon yazar; uzun taramada sonradan açılan terminal de görülür)
        self.quarantine = quarantine or self._db_windows
        self.stats = Stats()

    def close(self) -> None:
        self.conn.close()

    # --- yardımcılar ---

    def _delete_session(self, sid: str) -> None:
        self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
        with contextlib.suppress(sqlite3.OperationalError):
            self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
        self.conn.execute("DELETE FROM sessions WHERE id=?", (sid,))

    def _purge_session(self, sid: str, key: str | None = None) -> None:
        """Dizinlenmiş oturumun turlarını/kaydını siler (gizli bayrak varsa yalnız bayrak kalır)."""
        self.conn.execute("BEGIN")
        try:
            row = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is not None:
                if row[0]:
                    self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
                    with contextlib.suppress(sqlite3.OperationalError):
                        self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
                else:
                    self._delete_session(sid)
            if key is not None:
                self.conn.execute("DELETE FROM ingest_cursor WHERE path=?", (key,))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def _cursor(self, path: str) -> tuple[int, int, int, str | None, int, str | None] | None:
        return self.conn.execute("SELECT size, offset, mtime, session_id, skip, head FROM ingest_cursor WHERE path=?",
                                 (path,)).fetchone()

    def _set_cursor(self, path: str, size: int, offset: int, mtime: int, sid: str, skip: int,
                    head: str | None = None) -> None:
        self.conn.execute("INSERT INTO ingest_cursor(path, size, offset, mtime, session_id, skip, head)"
                          " VALUES (?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size=excluded.size,"
                          " offset=excluded.offset, mtime=excluded.mtime, session_id=excluded.session_id,"
                          " skip=excluded.skip, head=excluded.head",
                          (path, size, offset, mtime, sid, skip, head))

    # --- ana iş ---

    def run(self, roots: Iterable[Root], should_stop: Callable[[], bool] = lambda: False,
            pause: float = 0.0) -> Stats:
        self.stats = Stats()
        try:
            self._adopt_orphans()
        except sqlite3.Error as e:
            LOG.warning("geçmiş: projesiz oturumlar eşlenemedi (%s)", type(e).__name__)
            self._rollback()
        roots_list = list(roots)
        adapters: dict[str, tuple[Callable[[Iterable[Root]], list[tuple[Path, Root]]],
                                  Callable[[Path, Root], None]]] = {
            "claude": (discover, self.ingest_file),
            "codex": (discover_codex, self.ingest_codex_file),
            "opencode": (discover_opencode, lambda path, root: self.ingest_opencode_db(path, root, should_stop, pause)),
        }
        for provider in ("claude", "codex", "opencode"):
            subset = [r for r in roots_list if (r.provider or "claude") == provider]
            if not subset:
                continue
            disc, ingest = adapters[provider]
            try:
                sources = disc(subset)
            except Exception as e:  # noqa: BLE001 - bozuk kök diğer sağlayıcıları durdurmaz
                LOG.warning("geçmiş: kaynaklar bulunamadı (%s)", type(e).__name__)
                continue
            for path, root in sources:
                if should_stop():
                    return self.stats
                try:
                    ingest(path, root)
                except (OSError, sqlite3.Error) as e:  # geçici (kilit, dosya kaybı): sonraki turda yeniden denenir
                    LOG.warning("geçmiş: dosya işlenemedi (%s)", type(e).__name__)
                    self._rollback()
                except Exception as e:  # zehirli dosya: bir kez günlüğe yaz, dosya değişene kadar yeniden deneme
                    LOG.warning("geçmiş: dosya atlandı (%s)", type(e).__name__)
                    self._rollback()
                    if provider != "opencode":
                        self._mark_failed(path)
                if pause and provider != "opencode":
                    time.sleep(pause)  # düşük öncelik: diğer iş parçacıklarına yer aç
        return self.stats

    def _adopt_orphans(self) -> None:
        """Projesiz kalmış oturumlar: klasörü sonradan bir projeye (ya da projenin worktree'sine) denk gelenler bağlanır."""
        rows = self.conn.execute("SELECT DISTINCT cwd FROM sessions WHERE project IS NULL AND cwd IS NOT NULL LIMIT 1000")
        found = [(pid, cwd) for (cwd,) in rows.fetchall() if (pid := self.project_of(cwd)) is not None]
        if found:
            self.conn.executemany("UPDATE sessions SET project=? WHERE cwd=? AND project IS NULL", found)

    def _rollback(self) -> None:
        try:
            self.conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def _mark_failed(self, path: Path) -> None:
        try:
            st = path.stat()
            cur = self._cursor(str(path))
            self._set_cursor(str(path), st.st_size, cur[1] if cur and cur[1] <= st.st_size else 0,
                             int(st.st_mtime * 1000), path.stem.lower(), 0, cur[5] if cur else None)
        except (OSError, sqlite3.Error):
            pass

    def ingest_file(self, path: Path, root: Root) -> None:
        self.stats.files += 1
        key = str(path)
        sid = path.stem.lower()
        st = path.stat()
        size, mtime = st.st_size, int(st.st_mtime * 1000)
        cur = self._cursor(key)
        if cur is not None and cur[0] == size and cur[2] == mtime:
            return  # değişmemiş
        if is_private(str(path.parent.name), self.vault_name) or is_private(str(path.parent), self.vault_name):
            self._skip(key, size, mtime, sid)
            return
        if self._quarantined(path, st) and not self._in_visible_terminal(sid):
            self._skip(key, size, mtime, sid)
            return
        hidden = self.conn.execute("SELECT hidden, transcript_path FROM sessions WHERE id=?", (sid,)).fetchone()
        if hidden is not None and hidden[0]:
            self._skip(key, size, mtime, sid)
            return
        if cur is not None and cur[4]:  # bir kez ozel sayılan dosya hep atlanır
            self._skip(key, size, mtime, sid)
            return
        owner = hidden[1] if hidden is not None else None
        # küçüldüyse ya da baştan yeniden yazıldıysa (ilk baytlar değişti) baştan okunur
        restart = cur is None or size < cur[0] or cur[1] > size or not head_matches(path, cur[5])
        if owner is not None and owner != key:
            # aynı oturumun başka hesaptaki kopyası: en uzun döküm sahip olur
            owner_cur = self._cursor(owner)
            owner_size = owner_cur[0] if owner_cur is not None else -1
            try:
                owner_alive = Path(owner).is_file()
            except OSError:
                owner_alive = False
            if owner_alive and size <= owner_size:
                self._set_cursor(key, size, size, mtime, sid, 0)  # ikincil kopya: dizine girmez
                return
            restart = True  # sahiplik bu dosyaya geçer
        offset = 0 if restart else cur[1]
        self._ingest(path, root, sid, key, size, mtime, offset, restart)

    # --- yeni sağlayıcılar: Codex (JSONL) ve OpenCode (salt-okunur SQLite) ---

    def _load_prev(self, sid: str, restart: bool) -> tuple[tuple | None, Turn | None, int]:
        if restart:
            return None, None, 0
        prev = self.conn.execute("SELECT cwd, started, ended, last_ctx_tokens, title FROM sessions WHERE id=?",
                                 (sid,)).fetchone()
        row = self.conn.execute("SELECT seq, ts, prompt, tools_json, files_json, reply_head FROM turns "
                                "WHERE session_id=? ORDER BY seq DESC LIMIT 1", (sid,)).fetchone()
        open_turn: Turn | None = None
        next_seq = 0
        if row is not None:
            open_turn = Turn(row[0], row[1], row[2], json.loads(row[3]), json.loads(row[4]), row[5], dirty=False)
            next_seq = row[0] + 1
        return prev, open_turn, next_seq

    def _write_parsed(self, *, sid: str, provider: str, root: Root, cursor_key: str, transcript_path: str,
                      size: int, cursor_offset: int, mtime: int, head: str | None, restart: bool,
                      prev: tuple | None, cwd: str | None, started: int | None, ended: int | None,
                      ctx: int | None, custom_title: str | None, summary: str | None,
                      turns: list[Turn]) -> None:
        project = self.project_of(cwd) if cwd else None
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is not None and row[0]:
                self.conn.execute("ROLLBACK")
                self._skip(cursor_key, size, mtime, sid)
                return
            if restart:
                self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
                with contextlib.suppress(sqlite3.OperationalError):
                    self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
            self.conn.execute("INSERT OR IGNORE INTO sessions(id, transcript_path) VALUES (?, ?)", (sid, transcript_path))
            rows = [(sid, t.seq, t.ts, t.prompt, json.dumps(t.tools, ensure_ascii=False),
                     json.dumps(t.files, ensure_ascii=False), t.reply_head, t.norm())
                    for t in turns if t.dirty]
            self.conn.executemany(
                "INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(session_id, seq) DO UPDATE SET tools_json=excluded.tools_json,"
                " files_json=excluded.files_json, reply_head=excluded.reply_head, norm=excluded.norm", rows)
            count, first_prompt = self.conn.execute(
                "SELECT COUNT(*), (SELECT prompt FROM turns WHERE session_id=? AND prompt<>'' ORDER BY seq LIMIT 1)"
                " FROM turns WHERE session_id=?", (sid, sid)).fetchone()
            prompt_title = clean_title(first_prompt, vault_name=self.vault_name)
            prev_title = prev[4] if (prev is not None and not restart) else None
            if custom_title:
                title = custom_title
            elif summary:
                title = summary
            elif not restart and prev_title:
                title = prev_title
            else:
                title = prompt_title
            self.conn.execute(
                "UPDATE sessions SET provider=?, account=?, project=?, cwd=?, transcript_path=?, title=?,"
                " turns=?, last_ctx_tokens=?, started=?, ended=? WHERE id=?",
                (provider, root.account, project, cwd, transcript_path, title, count, ctx, started, ended, sid))
            self._set_cursor(cursor_key, size, cursor_offset, mtime, sid, 0, head)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def ingest_codex_file(self, path: Path, root: Root) -> None:
        self.stats.files += 1
        key = str(path)
        st = path.stat()
        size, mtime = st.st_size, int(st.st_mtime * 1000)
        cur = self._cursor(key)
        if cur is not None and cur[0] == size and cur[2] == mtime:
            if not cur[4]:
                meta = _codex_peek(path)
                raw_sid = meta.get("id")
                sid = raw_sid.strip().lower() if isinstance(raw_sid, str) and raw_sid.strip() else (
                    cur[3] if cur[3] else _codex_fallback_sid(path))
                sid = clean(sid).lower()
                meta_cwd = meta.get("cwd") if isinstance(meta.get("cwd"), str) else None
                if not meta_cwd:
                    row = self.conn.execute("SELECT cwd FROM sessions WHERE id=?", (sid,)).fetchone()
                    meta_cwd = row[0] if row is not None and isinstance(row[0], str) and row[0] else None
                born = getattr(st, "st_birthtime", st.st_ctime)  # dosyanın doğuşu = oturumun açılışı
                if meta_cwd and self._quarantine_match(self._cwd_names(meta_cwd), born):
                    self._skip(key, size, mtime, sid)
            return
        if is_private(str(path), self.vault_name) or is_private(str(path.parent), self.vault_name) \
                or is_private(str(path.parent.name), self.vault_name):
            sid0 = cur[3] if (cur is not None and cur[3]) else _codex_fallback_sid(path)
            self._skip(key, size, mtime, sid0)
            return
        if cur is not None and cur[4]:  # bir kez ozel/gizli sayilan dosya hep atlanir
            self._skip(key, size, mtime, cur[3] or _codex_fallback_sid(path))
            return
        meta = _codex_peek(path)
        raw_sid = meta.get("id")
        sid = raw_sid.strip().lower() if isinstance(raw_sid, str) and raw_sid.strip() else (
            cur[3] if (cur is not None and cur[3]) else _codex_fallback_sid(path))
        sid = clean(sid).lower()
        if _hidden_marker(meta):
            self._skip(key, size, mtime, sid)
            return
        meta_cwd = meta.get("cwd") if isinstance(meta.get("cwd"), str) else None
        if meta_cwd and is_private_cwd(meta_cwd, self.vault_name):
            self._skip(key, size, mtime, sid)
            return
        born = getattr(st, "st_birthtime", st.st_ctime)  # dosyanın doğuşu = oturumun açılışı
        if meta_cwd and self._quarantine_match(self._cwd_names(meta_cwd), born):
            self._skip(key, size, mtime, sid)
            return
        hidden = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
        if hidden is not None and hidden[0]:
            self._skip(key, size, mtime, sid)
            return
        restart = (cur is None or size < cur[0] or cur[1] > size or not head_matches(path, cur[5])
                   or (cur[3] is not None and cur[3] != sid))
        prev, open_turn, next_seq = self._load_prev(sid, restart)
        parser = CodexParser(open_turn, next_seq, self.vault_name, sid=sid,
                             cwd=(prev[0] if prev is not None and prev[0] else meta_cwd),
                             event_messages=codex_uses_event_messages(path))
        parser.sid_kesin = not restart or (isinstance(raw_sid, str) and bool(raw_sid.strip()))
        offset = 0 if restart else cur[1]
        end = offset
        with open(path, "rb") as f:
            f.seek(offset)
            while True:
                line = f.readline()
                if not line:
                    break
                if not line.endswith(b"\n"):
                    break  # yarım son satır: yazım sürüyor, sonraki tura
                end += len(line)
                if line.strip():
                    parser.feed(line)
                if parser.private or parser.hidden:
                    break
        self.stats.lines += parser.stats.lines
        self.stats.bad += parser.stats.bad
        self.stats.unknown += parser.stats.unknown
        final_sid = clean(parser.sid or sid).strip().lower() or sid
        if parser.private or parser.hidden:
            self._skip(key, size, mtime, final_sid)
            return
        if end == 0:
            return  # ilk satır (session_meta) henüz tam yazılmadı: karar verilmez, sonraki turda yeniden bakılır
        if not parser.cwd:
            self._skip(key, size, mtime, final_sid)  # fail-closed: klasörü bilinmeyen oturum dizine girmez
            return
        if self._quarantine_match(self._cwd_names(parser.cwd), born):
            self._skip(key, size, mtime, final_sid)
            return
        if final_sid != sid:
            # ilk satırda kimlik yoktu; meta satırı sonradan geldiyse yeni kimlikle temiz başla
            sid = final_sid
            restart = True
            prev = None
        started = parser.started
        if prev is not None and prev[1] is not None:
            started = prev[1] if started is None else min(prev[1], started)
        ended = parser.ended if parser.ended is not None else (prev[2] if prev is not None else None)
        ctx = parser.ctx if parser.ctx is not None else (prev[3] if prev is not None else None)
        self._write_parsed(sid=sid, provider="codex", root=root, cursor_key=key, transcript_path=key,
                           size=size, cursor_offset=end, mtime=mtime, head=head_of(path, end) if end else None,
                           restart=restart, prev=prev, cwd=parser.cwd, started=started, ended=ended, ctx=ctx,
                           custom_title=parser.custom_title, summary=parser.summary, turns=parser.turns)

    @staticmethod
    def _opencode_fingerprint(db_path: Path) -> str | None:
        try:
            st = db_path.stat()
            parts = [f"{st.st_size}:{st.st_mtime_ns}"]
            for suffix in ("-wal",):
                try:
                    ws = Path(str(db_path) + suffix).stat()
                    parts.append(f"{ws.st_size}:{ws.st_mtime_ns}")
                except OSError:
                    parts.append("-")
            return "|".join(parts)
        except OSError:
            return None

    def ingest_opencode_db(self, db_path: Path, root: Root, should_stop: Callable[[], bool] = lambda: False,
                           pause: float = 0.0) -> None:
        if not db_path.is_file():
            return
        if is_private(str(db_path), self.vault_name) or is_private(str(db_path.parent), self.vault_name):
            return
        fp = self._opencode_fingerprint(db_path)
        db_key = f"opencode-db:{db_path}"
        try:
            prev_fp = self.conn.execute("SELECT head, skip FROM ingest_cursor WHERE path=?", (db_key,)).fetchone()
        except sqlite3.Error:
            prev_fp = None
        if prev_fp is not None and not prev_fp[1] and prev_fp[0] == fp and not self._has_quarantine():
            return  # kaynak veritabanı değişmemiş ve etkin karantina penceresi yok
        try:
            conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        except (sqlite3.Error, OSError, ValueError) as e:
            LOG.warning("geçmiş: OpenCode deposu açılamadı (%s)", type(e).__name__)
            return
        conn.row_factory = sqlite3.Row
        stopped = False
        eksik = False  # geçici hatayla (kilit) atlanan oturum var: depo 'değişmedi' sayılmaz, sonraki turda yeniden bakılır
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "session_v2" in tables and "session_message" in tables:
                info = {r[1] for r in conn.execute("PRAGMA table_info(session_v2)")}
                cols = [c for c in ("id", "directory", "title", "parent_id", "time_created", "time_updated",
                                    "tokens_input", "tokens_cache_read", "tokens_cache_write", "metadata",
                                    "hidden", "is_hidden", "visibility") if c in info]
                if "id" not in cols or "directory" not in cols:
                    return
                sel = ", ".join(f"s.{c}" for c in cols)
                sql = f"SELECT {sel} FROM session_v2 s ORDER BY COALESCE(s.time_created,0), s.id"
                rows = conn.execute(sql).fetchall()
                agg: dict[str, tuple[int, int]] = {}
                for ar in conn.execute("SELECT session_id, COUNT(*), COALESCE(MAX(seq),0) FROM session_message GROUP BY session_id"):
                    agg[str(ar[0])] = (int(ar[1] or 0), int(ar[2] or 0))
                for srow in rows:
                    if should_stop():
                        stopped = True
                        break
                    sdict = dict(srow)
                    cnt, mx = agg.get(str(sdict.get("id") or ""), (0, 0))
                    sdict["_msg_count"], sdict["_max_seq"] = cnt, mx
                    try:
                        self._ingest_opencode_v2_row(conn, tables, sdict, root, db_path)
                    except (sqlite3.Error, OSError) as e:
                        LOG.warning("geçmiş: OpenCode oturumu işlenemedi (%s)", type(e).__name__)
                        self._rollback()
                        eksik = True
                    except Exception as e:  # noqa: BLE001 - bozuk oturum diğerlerini durdurmaz
                        LOG.warning("geçmiş: OpenCode oturumu atlandı (%s)", type(e).__name__)
                        self._rollback()
                    if pause:
                        time.sleep(pause)
            elif "session" in tables:
                info = {r[1] for r in conn.execute("PRAGMA table_info(session)")}
                cols = [c for c in ("id", "directory", "title", "parent_id", "time_created", "time_updated",
                                    "metadata", "hidden", "is_hidden", "visibility") if c in info]
                if "id" in cols and "directory" in cols:
                    msg_tbl = "message" if "message" in tables else ("session_message" if "session_message" in tables else None)
                    part_tbl = "part" if "part" in tables else ("session_part" if "session_part" in tables else None)
                    if msg_tbl is not None:
                        sel = ", ".join(f"s.{c}" for c in cols)
                        rows = conn.execute(f"SELECT {sel} FROM session s ORDER BY COALESCE(s.time_created,0), s.id").fetchall()
                        for srow in rows:
                            if should_stop():
                                stopped = True
                                break
                            try:
                                self._ingest_opencode_legacy_row(conn, msg_tbl, part_tbl, dict(srow), root, db_path)
                            except (sqlite3.Error, OSError) as e:
                                LOG.warning("geçmiş: OpenCode oturumu işlenemedi (%s)", type(e).__name__)
                                self._rollback()
                                eksik = True
                            except Exception as e:  # noqa: BLE001
                                LOG.warning("geçmiş: OpenCode oturumu atlandı (%s)", type(e).__name__)
                                self._rollback()
                            if pause:
                                time.sleep(pause)
            else:
                return
            if not stopped and not eksik:
                self._set_cursor(db_key, 0, 0, 0, "", 0, fp)
        except (sqlite3.Error, OSError) as e:
            LOG.warning("geçmiş: OpenCode deposu okunamadı (%s)", type(e).__name__)
        finally:
            conn.close()

    def _ingest_opencode_v2_row(self, conn: sqlite3.Connection, tables: set[str], row: dict[str, Any], root: Root,
                                db_path: Path) -> None:
        self.stats.files += 1
        source_sid = clean(str(row.get("id") or "")).strip()
        sid = source_sid.lower()
        if not source_sid:
            return
        raw_cwd = row.get("directory")
        cwd = clean(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd.strip() else ""
        key = f"opencode:{db_path}#{sid}"
        mtime = _ms_value(row.get("time_updated")) or 0
        count = int(row.get("_msg_count") or 0)
        max_seq = int(row.get("_max_seq") or 0)
        parent = row.get("parent_id")
        if isinstance(parent, str) and parent.strip():
            # alt ajan/çocuk oturum: daha önce dizinlenmiş turlar varsa temizlenir
            self._purge_session(sid, key)
            return
        cur = self._cursor(key)
        if cur is not None and cur[4]:
            if cur[0] == count and cur[2] == mtime:
                return
            self._skip(key, count, mtime, sid)
            return
        if _hidden_marker(row) or not cwd or is_private_cwd(cwd, self.vault_name):
            self._skip(key, count, mtime, sid)
            return
        hidden = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
        if hidden is not None and hidden[0]:
            self._skip(key, count, mtime, sid)
            return
        born_ms = _ms_value(row.get("time_created"))
        if born_ms is None:
            born_ms = _ms_value(row.get("time_updated"))
        if self._quarantine_match(self._cwd_names(cwd), born_ms / 1000.0 if born_ms is not None else None):
            self._skip(key, count, mtime, sid)
            return
        if cur is not None and cur[0] == count and cur[2] == mtime and cur[1] == max_seq and cur[3] == sid:
            return
        restart = (cur is None or count < cur[0] or max_seq < cur[1] or cur[3] != sid)
        prev, open_turn, next_seq = self._load_prev(sid, restart)
        after_seq = 0 if restart else cur[1]
        turns: list[Turn] = [open_turn] if open_turn is not None else []
        local_min: int | None = None
        local_max: int | None = None
        local_ctx: int | None = None

        def touch(ts: int | None) -> None:
            nonlocal local_min, local_max
            if ts is None:
                return
            local_min = ts if local_min is None else min(local_min, ts)
            local_max = ts if local_max is None else max(local_max, ts)

        def ensure_turn(ts: int | None) -> Turn:
            nonlocal next_seq
            if not turns:
                turns.append(Turn(next_seq, ts, ""))
                next_seq += 1
            return turns[-1]

        local_min = _ms_value(row.get("time_created"))
        local_max = _ms_value(row.get("time_updated"))
        if restart:
            msg_rows = conn.execute("SELECT id, type, seq, time_created, data FROM session_message "
                                    "WHERE session_id=? ORDER BY seq, time_created", (source_sid,)).fetchall()
        else:
            msg_rows = conn.execute("SELECT id, type, seq, time_created, data FROM session_message "
                                    "WHERE session_id=? AND seq>=? ORDER BY seq, time_created",
                                    (source_sid, after_seq)).fetchall()
        self.stats.lines += len(msg_rows)
        has_parts = "session_part" in tables
        for mrow in msg_rows:
            mtype = mrow["type"]
            mseq = int(mrow["seq"] or 0)
            data = _json_obj(mrow["data"])
            tdata = data.get("time") if isinstance(data.get("time"), dict) else {}
            mts = (_ms_value(tdata.get("created")) or _ms_value(tdata.get("completed"))
                   or _ms_value(mrow["time_created"]))
            touch(mts)
            if mtype == "user":
                if not restart and mseq <= after_seq:
                    continue
                text = data.get("text") if isinstance(data.get("text"), str) else ""
                if not text.strip() and has_parts:
                    parts_text: list[str] = []
                    for pr in conn.execute("SELECT data FROM session_part WHERE message_id=? ORDER BY ordinal, time_created",
                                           (mrow["id"],)):
                        pd = _json_obj(pr["data"])
                        if pd.get("type") == "text" and isinstance(pd.get("text"), str):
                            parts_text.append(pd["text"])
                    text = "\n".join(parts_text)
                if text.strip():
                    turns.append(Turn(next_seq, mts, clean(text.strip()[:MAX_PROMPT])))
                    next_seq += 1
                continue
            if mtype != "assistant":
                continue
            turn = ensure_turn(mts)
            tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
            if tokens:
                cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
                vals = [tokens.get("input"), cache.get("read"), cache.get("write")]
                total = sum(v for v in vals if isinstance(v, int) and not isinstance(v, bool) and v > 0)
                if total > 0:
                    local_ctx = min(total, MAX_INT)
            applied_text = False
            if has_parts:
                for pr in conn.execute("SELECT message_id, ordinal, type, call_id, time_created, data FROM session_part "
                                       "WHERE message_id=? ORDER BY ordinal, time_created", (mrow["id"],)):
                    pt = pr["type"]
                    pd = _json_obj(pr["data"])
                    ptype = pt or pd.get("type")
                    ptime = pd.get("time") if isinstance(pd.get("time"), dict) else {}
                    touch(_ms_value(ptime.get("created")) or _ms_value(ptime.get("completed"))
                          or _ms_value(pr["time_created"]))
                    if ptype == "text":
                        text = pd.get("text")
                        if isinstance(text, str) and text.strip():
                            turn.reply_head = first_sentence(text)
                            turn.dirty = True
                            applied_text = True
                    elif ptype == "tool":
                        state = pd.get("state") if isinstance(pd.get("state"), dict) else {}
                        name = pd.get("name") if isinstance(pd.get("name"), str) else "tool"
                        if name and name not in turn.tools and len(turn.tools) < MAX_ITEMS:
                            turn.tools.append(clean(name[:64]))
                            turn.dirty = True
                        inp = state.get("input") if isinstance(state.get("input"), (dict, list)) else pd.get("input")
                        if isinstance(inp, dict):
                            for fkey in (*_FILE_KEYS, "filePath", "file"):
                                val = inp.get(fkey)
                                if (isinstance(val, str) and val and val not in turn.files
                                        and len(turn.files) < MAX_ITEMS
                                        and not is_private_file_path(val, self.vault_name)):
                                    turn.files.append(clean(val[:400]))
                                    turn.dirty = True
            if not applied_text:
                content = data.get("content")
                if isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str) \
                                and c["text"].strip():
                            turn.reply_head = first_sentence(c["text"])
                            turn.dirty = True
        raw_title = row.get("title")
        custom_title = clean_title(raw_title, vault_name=self.vault_name) if isinstance(raw_title, str) else None
        started = local_min
        if prev is not None and prev[1] is not None:
            started = prev[1] if started is None else min(prev[1], started)
        ended = local_max if local_max is not None else (prev[2] if prev is not None else None)
        if prev is not None and prev[2] is not None:
            ended = prev[2] if ended is None else max(prev[2], ended)
        ctx = local_ctx
        if ctx is None:
            sess_total = 0
            for key_name in ("tokens_input", "tokens_cache_read", "tokens_cache_write"):
                val = row.get(key_name)
                if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                    sess_total += val
            if sess_total > 0:
                ctx = min(sess_total, MAX_INT)
        if ctx is None and prev is not None:
            ctx = prev[3]
        self._write_parsed(sid=sid, provider="opencode", root=root, cursor_key=key,
                           transcript_path=str(db_path), size=count, cursor_offset=max_seq, mtime=mtime,
                           head=None, restart=restart, prev=prev, cwd=cwd, started=started, ended=ended, ctx=ctx,
                           custom_title=custom_title, summary=None, turns=turns)

    def _ingest_opencode_legacy_row(self, conn: sqlite3.Connection, msg_tbl: str, part_tbl: str | None,
                                    row: dict[str, Any], root: Root, db_path: Path) -> None:
        self.stats.files += 1
        source_sid = clean(str(row.get("id") or "")).strip()
        sid = source_sid.lower()
        if not source_sid:
            return
        raw_cwd = row.get("directory")
        cwd = clean(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd.strip() else ""
        key = f"opencode:{db_path}#{sid}"
        mtime = _ms_value(row.get("time_updated")) or 0
        count_row = conn.execute(f"SELECT COUNT(*) FROM {msg_tbl} WHERE session_id=?", (source_sid,)).fetchone()
        count = int(count_row[0] or 0) if count_row else 0
        parent = row.get("parent_id")
        if isinstance(parent, str) and parent.strip():
            # alt ajan/çocuk oturum: daha önce dizinlenmiş turlar varsa temizlenir
            self._purge_session(sid, key)
            return
        cur = self._cursor(key)
        if cur is not None and cur[4]:
            if cur[0] == count and cur[2] == mtime:
                return
            self._skip(key, count, mtime, sid)
            return
        if _hidden_marker(row) or not cwd or is_private_cwd(cwd, self.vault_name):
            self._skip(key, count, mtime, sid)
            return
        hidden = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
        if hidden is not None and hidden[0]:
            self._skip(key, count, mtime, sid)
            return
        born_ms = _ms_value(row.get("time_created"))
        if born_ms is None:
            born_ms = _ms_value(row.get("time_updated"))
        if self._quarantine_match(self._cwd_names(cwd), born_ms / 1000.0 if born_ms is not None else None):
            self._skip(key, count, mtime, sid)
            return
        if cur is not None and cur[0] == count and cur[2] == mtime:
            return
        turns: list[Turn] = []
        next_seq = 0
        local_min: int | None = _ms_value(row.get("time_created"))
        local_max: int | None = _ms_value(row.get("time_updated"))
        try:
            msgs = conn.execute(f"SELECT * FROM {msg_tbl} WHERE session_id=? ORDER BY COALESCE(time_created,0), id",
                                (source_sid,)).fetchall()
        except sqlite3.Error:
            return
        for mrow in msgs:
            m = dict(mrow)
            data = _json_obj(m.get("data"))
            mts = (_ms_value(data.get("time").get("created")) if isinstance(data.get("time"), dict) else None) \
                or _ms_value(m.get("time_created"))
            if mts is not None:
                local_min = mts if local_min is None else min(local_min, mts)
                local_max = mts if local_max is None else max(local_max, mts)
            role = data.get("role") if isinstance(data.get("role"), str) else data.get("type")
            if role == "user":
                text = data.get("text") if isinstance(data.get("text"), str) else _join_text(data.get("content"))
                if not text.strip() and part_tbl is not None:
                    texts: list[str] = []
                    try:
                        for pr in conn.execute(f"SELECT data FROM {part_tbl} WHERE message_id=? ORDER BY COALESCE(time_created,0), id",
                                               (m.get("id"),)):
                            pd = _json_obj(pr[0])
                            if pd.get("type") == "text" and isinstance(pd.get("text"), str):
                                texts.append(pd["text"])
                    except sqlite3.Error:
                        pass
                    text = "\n".join(texts)
                if text.strip():
                    turns.append(Turn(next_seq, mts, clean(text.strip()[:MAX_PROMPT])))
                    next_seq += 1
                continue
            if role != "assistant":
                continue
            if not turns:
                turns.append(Turn(next_seq, mts, ""))
                next_seq += 1
            turn = turns[-1]
            text = data.get("text") if isinstance(data.get("text"), str) else ""
            if not text:
                text = _join_text(data.get("content"))
            if text.strip():
                turn.reply_head = first_sentence(text)
                turn.dirty = True
            if part_tbl is not None:
                try:
                    parts = conn.execute(f"SELECT * FROM {part_tbl} WHERE message_id=? ORDER BY COALESCE(time_created,0), id",
                                         (m.get("id"),)).fetchall()
                except sqlite3.Error:
                    parts = []
                for prw in parts:
                    pr = dict(prw)
                    pd = _json_obj(pr.get("data"))
                    ptype = pd.get("type") or pr.get("type")
                    if ptype == "text" and isinstance(pd.get("text"), str) and pd["text"].strip():
                        turn.reply_head = first_sentence(pd["text"])
                        turn.dirty = True
                    elif ptype == "tool":
                        st = pd.get("state") if isinstance(pd.get("state"), dict) else {}
                        name = pd.get("tool") or pd.get("name") or pr.get("tool") or "tool"
                        if isinstance(name, str) and name and name not in turn.tools and len(turn.tools) < MAX_ITEMS:
                            turn.tools.append(clean(name[:64]))
                            turn.dirty = True
                        inp = st.get("input") if isinstance(st.get("input"), dict) else pd.get("input")
                        if isinstance(inp, dict):
                            for fkey in (*_FILE_KEYS, "filePath", "file"):
                                val = inp.get(fkey)
                                if (isinstance(val, str) and val and val not in turn.files
                                        and len(turn.files) < MAX_ITEMS
                                        and not is_private_file_path(val, self.vault_name)):
                                    turn.files.append(clean(val[:400]))
                                    turn.dirty = True
        raw_title = row.get("title")
        custom_title = clean_title(raw_title, vault_name=self.vault_name) if isinstance(raw_title, str) else None
        ctx = None
        self._write_parsed(sid=sid, provider="opencode", root=root, cursor_key=key,
                           transcript_path=str(db_path), size=count, cursor_offset=count, mtime=mtime,
                           head=None, restart=True, prev=None, cwd=cwd, started=local_min, ended=local_max,
                           ctx=ctx, custom_title=custom_title, summary=None, turns=turns)

    def _db_windows(self) -> list[tuple[str, float, float | None]]:
        try:
            return [tuple(r) for r in self.conn.execute("SELECT dir, since, until FROM hidden_windows")]
        except sqlite3.OperationalError:  # eski şema: pencere yok
            return []

    def _cwd_names(self, cwd: str | None) -> list[str]:
        """Gizli pencere eşleşmesi için oturum cwd'sinin adları: ham yol + Claude'un kodladığı proje anahtarı."""
        if not cwd:
            return []
        names = [cwd.casefold(), cwd.replace("\\", "/").casefold()]
        try:
            norm = os.path.normpath(cwd)
        except (TypeError, ValueError):
            norm = cwd
        enc = _claude_encode(norm.rstrip(" .\\/"))
        if enc:
            names.append(enc.casefold())
        return names

    def _has_quarantine(self) -> bool:
        """Etkin gizli pencere var mı; kanca bozulursa fail-closed (tarama yapılıp gerekenler atılır)."""
        try:
            return bool(self.quarantine())
        except Exception:  # noqa: BLE001
            return True

    def _quarantine_match(self, names: Iterable[str], born: float | None) -> bool:
        try:
            windows = self.quarantine()
        except Exception:  # noqa: BLE001 - kanca bozulursa güvenli taraf: hiçbir şey dizine girmesin
            LOG.warning("geçmiş: karantina listesi alınamadı")
            return True
        if not windows:
            return False
        lowered = [n.casefold() for n in names if isinstance(n, str) and n]
        if not lowered:
            return False
        for d, since, until in windows:
            if not isinstance(d, str) or d.casefold() not in lowered:
                continue
            if born is None:  # zaman bilinmiyorsa fail-closed
                return True
            if born >= since - QUARANTINE_SLACK_S and (until is None or born <= until + QUARANTINE_SLACK_S):
                return True
        return False

    def _quarantined(self, path: Path, st: os.stat_result) -> bool:
        born = getattr(st, "st_birthtime", st.st_ctime)  # dosyanın doğuş zamanı (Windows: oluşturma)
        return self._quarantine_match([path.parent.name], born)

    def _in_visible_terminal(self, sid: str) -> bool:
        """Kimliği hook'la gizli OLMAYAN bir terminale bağlanmış oturum mu? Aynı klasördeki gizli terminalin penceresi
        onu kapsamaz. Gizli terminalin oturumu bağlanırken `hidden_marks`e yazılır; kayıt okunamazsa False (fail-closed)."""
        try:
            return self.conn.execute(
                "SELECT 1 FROM terminal_runs WHERE last_session_id=? AND NOT EXISTS"
                " (SELECT 1 FROM hidden_marks WHERE kind='session' AND id=?)", (sid, sid)).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    def _skip(self, key: str, size: int, mtime: int, sid: str) -> None:
        self.stats.skipped_private += 1
        self.conn.execute("BEGIN")
        try:
            row = self.conn.execute("SELECT transcript_path FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is not None and not self.conn.execute(
                    "SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()[0]:
                self._delete_session(sid)
            elif row is not None:
                self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))  # gizli: yalnız bayrak kalır
                with contextlib.suppress(sqlite3.OperationalError):
                    self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
            self._set_cursor(key, size, size, mtime, sid, 1)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def _ingest(self, path: Path, root: Root, sid: str, key: str, size: int, mtime: int, offset: int,
                restart: bool) -> None:
        open_turn: Turn | None = None
        next_seq = 0
        prev: tuple | None = None
        if not restart:
            prev = self.conn.execute("SELECT cwd, started, ended, last_ctx_tokens, title FROM sessions WHERE id=?",
                                     (sid,)).fetchone()
            row = self.conn.execute("SELECT seq, ts, prompt, tools_json, files_json, reply_head FROM turns "
                                    "WHERE session_id=? ORDER BY seq DESC LIMIT 1", (sid,)).fetchone()
            if row is not None:
                open_turn = Turn(row[0], row[1], row[2], json.loads(row[3]), json.loads(row[4]), row[5], dirty=False)
                next_seq = row[0] + 1
        parser = Parser(open_turn, next_seq, self.vault_name)
        if prev is not None and prev[0]:
            parser.cwd = prev[0]
        end = offset
        with open(path, "rb") as f:
            f.seek(offset)
            while True:
                line = f.readline()
                if not line:
                    break
                if not line.endswith(b"\n"):
                    break  # yarım son satır: yazım sürüyor, sonraki tura
                end += len(line)
                if line.strip():
                    parser.feed(line)
                if parser.private:
                    break
        self.stats.lines += parser.stats.lines
        self.stats.bad += parser.stats.bad
        self.stats.unknown += parser.stats.unknown
        if parser.private:
            self._skip(key, size, mtime, sid)
            return
        started = parser.started if prev is None or prev[1] is None else min(
            x for x in (prev[1], parser.started) if x is not None)
        ended = parser.ended if parser.ended is not None else (prev[2] if prev else None)
        ctx = parser.ctx if parser.ctx is not None else (prev[3] if prev else None)
        project = self.project_of(parser.cwd) if parser.cwd else None
        self.conn.execute("BEGIN IMMEDIATE")  # P30: gizleme ile yarışmasın (bayrak yazma kilidi altında yeniden okunur)
        try:
            row = self.conn.execute("SELECT hidden FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is not None and row[0]:
                self.conn.execute("ROLLBACK")
                self._skip(key, size, mtime, sid)
                return
            if restart:
                self.conn.execute("DELETE FROM turns WHERE session_id=?", (sid,))
                with contextlib.suppress(sqlite3.OperationalError):
                    self.conn.execute("DELETE FROM session_summaries WHERE session_id=?", (sid,))
            self.conn.execute("INSERT OR IGNORE INTO sessions(id, transcript_path) VALUES (?, ?)", (sid, key))
            rows = [(sid, t.seq, t.ts, t.prompt, json.dumps(t.tools, ensure_ascii=False),
                     json.dumps(t.files, ensure_ascii=False), t.reply_head, t.norm())
                    for t in parser.turns if t.dirty]
            self.conn.executemany(
                "INSERT INTO turns(session_id, seq, ts, prompt, tools_json, files_json, reply_head, norm)"
                " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(session_id, seq) DO UPDATE SET tools_json=excluded.tools_json,"
                " files_json=excluded.files_json, reply_head=excluded.reply_head, norm=excluded.norm", rows)
            count, first_prompt = self.conn.execute(
                "SELECT COUNT(*), (SELECT prompt FROM turns WHERE session_id=? AND prompt<>'' ORDER BY seq LIMIT 1)"
                " FROM turns WHERE session_id=?", (sid, sid)).fetchone()
            prompt_title = clean_title(first_prompt, vault_name=self.vault_name)
            prev_title = prev[4] if (prev is not None and not restart) else None
            if parser.custom_title:
                title = parser.custom_title
            elif parser.summary:
                prior_ct = (
                    _scan_prior_custom_title(path, offset, self.vault_name)
                    if (not restart and prev_title and prev_title != prompt_title)
                    else None
                )
                title = prior_ct or parser.summary
            elif not restart and prev_title:
                title = prev_title
            else:
                title = prompt_title
            self.conn.execute(
                "UPDATE sessions SET provider='claude', account=?, project=?, cwd=?, transcript_path=?, title=?,"
                " turns=?, last_ctx_tokens=?, started=?, ended=? WHERE id=?",
                (root.account, project, parser.cwd, key, title, count, ctx, started, ended, sid))
            self._set_cursor(key, size, end, mtime, sid, 0, head_of(path, end) if end else None)
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise


_LIVE_FULL_MAX_BYTES = 2 * 1024 * 1024
_LIVE_HEAD_BYTES = 256 * 1024
_LIVE_TAIL_BYTES = 512 * 1024


def _scan_prior_custom_title(path: Path, limit_bytes: int, vault_name: str = "") -> str | None:
    """Artımlı okumada önceki baytlarda Claude `/rename` (`custom-title`) varsa en sonuncusunu döner."""
    if limit_bytes <= 0:
        return None
    found: str | None = None
    try:
        with open(path, "rb") as f:
            read = 0
            while read < limit_bytes:
                line = f.readline()
                if not line:
                    break
                read += len(line)
                if b'"custom-title"' not in line or len(line) > MAX_LINE:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(obj, dict) or obj.get("isSidechain") is True or obj.get("type") != "custom-title":
                    continue
                raw_ct = _extract_custom_title(obj)
                if raw_ct is not None:
                    cleaned = clean_title(raw_ct, vault_name=vault_name)
                    if cleaned:
                        found = cleaned
    except OSError:
        return None
    return found


def read_session_title(path: Path, vault_name: str = "") -> tuple[str, str] | None:
    """Canlı Claude oturum jsonl'inden `(kisa_40, tam_160)` başlık çifti çıkarır.

    Öncelik: `custom-title` (/rename) > `summary` > ilk kullanıcı istemi.
    E4/özel koruması: klasör adı veya herhangi bir satırdaki `cwd` özel (`ozel/` / `.depolar/`) ise None döner.
    """
    if is_private(path.parent.name, vault_name) or is_private(str(path.parent), vault_name):
        return None
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size <= 0:
        return None

    chunks: list[bytes] = []
    try:
        with open(path, "rb") as f:
            if size <= _LIVE_FULL_MAX_BYTES:
                chunks.append(f.read())
            else:
                chunks.append(f.read(_LIVE_HEAD_BYTES))
                f.seek(max(0, size - _LIVE_TAIL_BYTES))
                f.readline()  # yarım ilk satırı atla
                chunks.append(f.read())
    except OSError:
        return None

    custom_title: str | None = None
    summary: str | None = None
    first_prompt: str | None = None

    for chunk in chunks:
        for line in chunk.splitlines():
            if not line or len(line) > MAX_LINE:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(obj, dict):
                continue
            cwd = obj.get("cwd")
            if isinstance(cwd, str) and cwd and is_private_cwd(cwd, vault_name):
                return None
            if obj.get("isSidechain") is True:
                continue
            kind = obj.get("type")
            if kind == "custom-title":
                raw_ct = _extract_custom_title(obj)
                if raw_ct is not None:
                    cleaned = clean_title(raw_ct, vault_name=vault_name, max_len=FULL_TITLE_LEN)
                    if cleaned:
                        custom_title = cleaned
            elif kind == "summary":
                raw_sum = _extract_summary(obj)
                if raw_sum is not None:
                    cleaned = clean_title(raw_sum, vault_name=vault_name, max_len=FULL_TITLE_LEN)
                    if cleaned:
                        summary = cleaned
            elif kind == "user" and first_prompt is None:
                if obj.get("isMeta") or obj.get("isCompactSummary"):
                    continue
                prompt = _prompt_of(obj.get("message"))
                if prompt is not None:
                    cleaned = clean_title(prompt, vault_name=vault_name, max_len=FULL_TITLE_LEN)
                    if cleaned:
                        first_prompt = cleaned

    full = custom_title or summary or first_prompt
    if not full:
        return None
    short = truncate_title(full, DISPLAY_TITLE_LEN)
    return (short, full) if short else None
