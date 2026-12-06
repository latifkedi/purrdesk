"""P29: Claude oturum dökümlerini (projects/<cwd>/<id>.jsonl) yerel SQLite dizinine artımlı işler (K21, K22).

LLM'siz: her tur = kullanıcı istemi → araç adları → dokunulan dosyalar → son yanıtın ilk cümlesi.
- Artımlı: dosya başına (boyut, ofset, mtime) imleci; dosya küçülürse baştan, yarım son satır sonraki tura kalır.
- Bozuk ya da bilinmeyen satır türü sayılır, işi durdurmaz.
- Yapılandırılmış vault klasörünün ozel/.depolar altında çalışmış oturum ve gizli bayraklı oturum HİÇ yazılmaz (yazılmışsa silinir).
- Aynı oturum iki hesapta (P26 kopyası) tek kayıttır: en uzun döküm sahiptir.
Kendi bağlantısını kullanır (WAL): ana veritabanı kilidini uzun süre tutmaz.
"""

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
_SYS_BLOCK_RE = re.compile(r"<(?:system-reminder|local-command-caveat)>.*?</(?:system-reminder|local-command-caveat)>", re.DOTALL)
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
    if any(p.rstrip(" .").lower() in _PRIVATE_DIRS for p in parts):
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
    """FTS5 `remove_diacritics 2` ile aynı yönde: birleşik işaretleri atar (ş→s, ç→c, ö→o)."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def _components(path: str) -> list[str]:
    r"""Yolu bileşenlerine ayırır: `.`/`..` çözülür, Windows'un bileşen sonundaki nokta/boşluğu yok saydığı
    gibi atılır, küçük harfe çevrilir (`<vault>\projeler\..\ozel.` de özeldir)."""
    out: list[str] = []
    for part in path.replace("\\", "/").split("/"):
        if part == "..":
            if out:
                out.pop()
            continue
        if part == ".":
            continue
        part = part.rstrip(" .")
        if part:
            out.append(part.lower())
    return out


_PRIVATE_DIRS = ("ozel", ".depolar")


def _claude_encode(name: str) -> str:
    """Claude Code'un klasör adı kodlaması: ASCII harf/rakam dışındaki her UTF-16 birimi `-` olur
    (küçük harfe çevirme kodlamadan SONRA: `İ`.lower() iki karakterdir)."""
    return "".join(c if c.isascii() and c.isalnum() else "-" * (2 if ord(c) > 0xFFFF else 1) for c in name).lower()


def is_private(path_or_cwd: str, vault_name: str = "") -> bool:
    r"""`<vault>\ozel` ya da `<vault>\.depolar` altında mı (cwd ya da Claude'un kodlanmış klasör adı:
    `...-<vault>-ozel...`, `...-<vault>--depolar...`). `vault_name` yapılandırılmış vault klasörünün adıdır.
    Ad boşsa güvenli tarafta kalınır (fail-closed): HERHANGİ bir klasörün ozel/.depolar alt klasörü özeldir."""
    name_parts = _components(vault_name.strip())
    parts = _components(path_or_cwd)
    if not name_parts:
        if any(part in _PRIVATE_DIRS for part in parts[1:]):
            return True
        return any(re.search(r"-(?:-depolar|ozel)(?:-|$)", part) for part in parts)
    name = name_parts[-1]
    for i, part in enumerate(parts[:-1]):
        if part == name and parts[i + 1] in _PRIVATE_DIRS:
            return True
    enc = re.compile(rf"{re.escape(_claude_encode(vault_name.strip().rstrip(' .')))}-(?:-depolar|ozel)(?:-|$)")
    return any(enc.search(part) for part in parts)


@lru_cache(maxsize=512)
def is_private_cwd(cwd: str, vault_name: str = "") -> bool:
    """is_private + gerçek yol (junction/sembolik bağ özel klasöre çıkıyorsa da özel)."""
    if is_private(cwd, vault_name):
        return True
    try:
        real = os.path.realpath(cwd)
    except (OSError, ValueError):
        return False
    return real != cwd and is_private(real, vault_name)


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


def _prompt_of(msg: Any) -> str | None:
    """Gerçek kullanıcı istemi; araç sonucu taşıyan 'user' satırı istem değildir."""
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return None
        texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        joined = "\n".join(t for t in texts if isinstance(t, str)).strip()
        return joined or None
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
                            and not is_private_cwd(val, self.vault_name)):  # özel klasördeki dosya adı da sızmaz
                        turn.files.append(clean(val[:400]))
                        turn.dirty = True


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
    """Bir Claude ayar dizini ve ona bağlı hesap kimliği (ortamsız ev dizini için hesap olabilir de olmayabilir de)."""
    config_dir: Path
    account: str | None


def discover(roots: Iterable[Root]) -> list[tuple[Path, Root]]:
    """projects/<klasör>/<oturum>.jsonl dosyaları. Alt ajan dökümleri (daha derin) oturum sayılmaz."""
    out: list[tuple[Path, Root]] = []
    seen: set[str] = set()
    for root in roots:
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
        self.conn.execute("DELETE FROM sessions WHERE id=?", (sid,))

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
        for path, root in discover(roots):
            if should_stop():
                break
            try:
                self.ingest_file(path, root)
            except (OSError, sqlite3.Error) as e:  # geçici (kilit, dosya kaybı): sonraki turda yeniden denenir
                LOG.warning("geçmiş: dosya işlenemedi (%s)", type(e).__name__)
                self._rollback()
            except Exception as e:  # zehirli dosya: bir kez günlüğe yaz, dosya değişene kadar yeniden deneme
                LOG.warning("geçmiş: dosya atlandı (%s)", type(e).__name__)
                self._rollback()
                self._mark_failed(path)
            if pause:
                time.sleep(pause)  # düşük öncelik: diğer iş parçacıklarına yer aç
        return self.stats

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
        if self._quarantined(path, st):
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

    def _db_windows(self) -> list[tuple[str, float, float | None]]:
        try:
            return [tuple(r) for r in self.conn.execute("SELECT dir, since, until FROM hidden_windows")]
        except sqlite3.OperationalError:  # eski şema: pencere yok
            return []

    def _quarantined(self, path: Path, st: os.stat_result) -> bool:
        try:
            windows = self.quarantine()
        except Exception:  # noqa: BLE001 - kanca bozulursa güvenli taraf: hiçbir şey dizine girmesin
            LOG.warning("geçmiş: karantina listesi alınamadı")
            return True
        if not windows:
            return False
        born = getattr(st, "st_birthtime", st.st_ctime)  # dosyanın doğuş zamanı (Windows: oluşturma)
        name = path.parent.name.casefold()
        return any(d.casefold() == name and born >= since - QUARANTINE_SLACK_S
                   and (until is None or born <= until + QUARANTINE_SLACK_S) for d, since, until in windows)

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
