"""Sağlayıcı adaptörleri: Claude Code / Codex JSONL dökümleri ve OpenCode SQLite oturum deposu.

Her adaptör satır baytlarını normalize mesajlara çevirir (metin maskeli); ham dosya arşivleyici tarafından
orijinaliyle kopyalanır. Antigravity (agy) oturumları protobuf blob'ları içinde olduğu için desteklenmez.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..history.ingest import CODEX_INJECTED_RE, MAX_LINE, clean, clean_title, fold, is_private_cwd, strip_marks
from .redact import mask_secrets

MAX_TEXT = 400_000
MAX_TITLE = 160
PROVIDERS = ("claude", "codex", "opencode", "agy", "masa")


def ms_of(value: Any) -> int | None:
    """ISO zaman damgası ya da Unix ms/sn sayısını Unix milisaniyeye çevirir."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = int(value)
        if v <= 0:
            return None
        return v if v > 10**11 else v * 1000
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def _clamp(text: str, limit: int = MAX_TEXT) -> str:
    text = clean(text)
    if len(text) > limit:
        return text[:limit] + "\n… [kısaltıldı; tam metin ham arşivde]"
    return text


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
                else:
                    if isinstance(item.get("content"), list):
                        out.append(_join_text(item["content"]))
        return "\n".join(x for x in out if x)
    if isinstance(val, dict):
        for key in ("text", "content", "output"):
            if key in val:
                return _join_text(val[key])
    return ""


@dataclass
class ArcMsg:
    idx: int
    role: str
    ts: int | None
    kind: str  # text | tool_call | tool_result | thinking
    text: str = ""
    tool_name: str | None = None
    tool_input_json: str | None = None
    tool_output_text: str | None = None
    tokens: int | None = None


ONBELLEK_OKUMA_FARK = 0.9
ONBELLEK_YAZMA_FARK = 0.25


@dataclass
class ParsedSession:
    sid: str
    provider: str
    account: str | None = None
    title: str | None = None
    title_guess: bool = False  # başlık okunan parçanın ilk isteminden: oturumun kayıtlı başlığını ezmez
    cwd: str | None = None
    started: int | None = None
    ended: int | None = None
    messages: list[ArcMsg] = field(default_factory=list)
    tokens_in_add: int = 0
    tokens_out_add: int = 0
    tokens_in_max: int = 0
    tokens_out_max: int = 0
    # Maliyet ağırlıklı giriş: önbellekten okunan token girişin ~%10'una, önbelleğe yazılan ~%125'ine fiyatlanır.
    billed_in_add: float = 0.0
    billed_in_max: float = 0.0
    cost: float | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    private: bool = False
    bad: int = 0
    unknown: int = 0


def _mask_obj(value: Any) -> Any:
    """Y4: tool_input dict/list içindeki tüm metin değerlerini json.dumps ÖNCESİNDE özyinelemeli maskeler."""
    if isinstance(value, str):
        return mask_secrets(clean(value))
    if isinstance(value, dict):
        # gizli_metin: ajanın tarayıcıda yazdığı şifre (masa_mcp); biçimi olmadığı için adından tanınır
        return {k: "•••" if k == "gizli_metin" and v else _mask_obj(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_obj(v) for v in value]
    if isinstance(value, tuple):
        return [_mask_obj(v) for v in value]
    return value


class Parser:
    """Artımlı satır çözümleyici ortak durumu."""

    provider = ""

    def __init__(self, vault_name: str, next_idx: int = 0, account: str | None = None) -> None:
        self.vault_name = vault_name
        self._acik: dict[str, int] = {}  # sonucu beklenen araç çağrıları: kimlik → mesaj sırası
        self.next_idx = next_idx
        self.account = account
        self.messages: list[ArcMsg] = []
        self.title: str | None = None
        self.title_pri = -1
        self.cwd: str | None = None
        self.started: int | None = None
        self.ended: int | None = None
        self.private = False
        self.bad = 0
        self.unknown = 0
        self.tokens_in_add = 0
        self.tokens_out_add = 0
        self.tokens_in_max = 0
        self.tokens_out_max = 0
        self.billed_in_add = 0.0
        self.billed_in_max = 0.0
        self.meta: dict[str, Any] = {}
        self.sid: str | None = None

    def _ts(self, ts: int | None) -> None:
        if ts is None:
            return
        self.started = ts if self.started is None else min(self.started, ts)
        self.ended = ts if self.ended is None else max(self.ended, ts)

    def _cwd(self, cwd: Any) -> None:
        if isinstance(cwd, str) and cwd:
            self.cwd = clean(cwd)
            if is_private_cwd(cwd, self.vault_name):
                self.private = True

    def _title(self, raw: Any, pri: int) -> None:
        cleaned = clean_title(raw, vault_name=self.vault_name, max_len=MAX_TITLE) if isinstance(raw, str) else None
        if cleaned and pri >= self.title_pri:
            self.title = cleaned
            self.title_pri = pri

    MAX_ACIK = 64

    def cagri(self, ts: int | None, name: str, tool_input: Any, cid: Any) -> None:
        """Araç çağrısı; sonucu gelene dek kimliği tutulur (taramalar arasında imleçte saklanır)."""
        idx = self.emit("assistant", "tool_call", ts, tool_name=name, tool_input=tool_input)
        if isinstance(cid, str) and 0 < len(cid) <= 200:
            self._acik[cid] = idx
            while len(self._acik) > self.MAX_ACIK:
                self._acik.pop(next(iter(self._acik)))

    def sonuc(self, ts: int | None, out: str, cid: Any) -> None:
        """Araç sonucu. Paralel çağrıların sonuçları başka sırayla gelebilir: hangi çağrının olduğu, çağrının sırasıyla
        (`{"call": idx}`) girdi alanına yazılır. Bilinmiyorsa alan boş kalır; okuyan sıraya göre eşler."""
        idx = self._acik.pop(cid, None) if isinstance(cid, str) else None
        self.emit("tool", "tool_result", ts, tool_output=out or "(çıktı yok)",
                  tool_input=None if idx is None else {"call": idx})

    def acik_yukle(self, val: Any) -> None:
        if isinstance(val, dict):
            self._acik = {str(k): v for k, v in val.items() if isinstance(v, int) and not isinstance(v, bool)}

    def acik_durumu(self) -> dict[str, int]:
        return dict(self._acik)

    def emit(self, role: str, kind: str, ts: int | None, *, text: str = "", tool_name: str | None = None,
             tool_input: Any = None, tool_output: str | None = None, tokens: int | None = None) -> int:
        # Maskeleme kırpmadan ÖNCE: kesilme sınırında yarım kalan PEM/token gövdesi sızmasın
        text = _clamp(mask_secrets(clean(text))) if text else ""
        inp = None
        if tool_input is not None:
            if isinstance(tool_input, str):
                inp = tool_input
            else:
                try:
                    inp = json.dumps(_mask_obj(tool_input), ensure_ascii=False, default=str)
                except (TypeError, ValueError):
                    inp = str(tool_input)
            inp = _clamp(mask_secrets(clean(inp)), 120_000)
        out = _clamp(mask_secrets(clean(tool_output))) if tool_output else None
        name = clean(tool_name[:80]) if isinstance(tool_name, str) and tool_name else None
        msg = ArcMsg(self.next_idx, role, ts, kind, text=text, tool_name=name, tool_input_json=inp,
                     tool_output_text=out, tokens=tokens)
        self.messages.append(msg)
        self.next_idx += 1
        return msg.idx

    def result(self, sid: str, provider: str, *extra_meta: dict[str, Any]) -> ParsedSession:
        meta = dict(self.meta)
        for m in extra_meta:
            meta.update(m)
        title, guess = self.title, self.title_pri <= 0
        if not title:
            for m in self.messages:
                if m.role == "user" and m.kind == "text" and m.text.strip():
                    title = clean_title(m.text, vault_name=self.vault_name, max_len=MAX_TITLE)
                    if title:
                        break
        return ParsedSession(
            sid=sid, provider=provider, account=self.account, title=title, title_guess=guess, cwd=self.cwd,
            started=self.started, ended=self.ended, messages=self.messages,
            tokens_in_add=self.tokens_in_add, tokens_out_add=self.tokens_out_add,
            tokens_in_max=self.tokens_in_max, tokens_out_max=self.tokens_out_max,
            billed_in_add=self.billed_in_add, billed_in_max=self.billed_in_max,
            meta=meta, private=self.private, bad=self.bad, unknown=self.unknown,
        )


def _load_obj(raw: bytes, p: Parser) -> dict[str, Any] | None:
    if len(raw) > MAX_LINE:
        p.bad += 1
        return None
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        p.bad += 1
        return None
    if not isinstance(obj, dict):
        p.bad += 1
        return None
    return obj


def _istem_mi(msg: Any) -> bool:
    """Kullanıcının yazdığı mesaj mı (araç sonucu ya da kesinti notu değil)?"""
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return False
        content = next((c["text"] for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)), "")
    return isinstance(content, str) and bool(content.strip()) and not content.startswith("[Request interrupted")


class ClaudeParser(Parser):
    provider = "claude"
    KNOWN = {"user", "assistant", "summary", "system", "file-history-snapshot", "attachment", "progress",
             "queue-operation", "custom-title", "tag"}
    SON_YANIT = 16
    #: Sohbet görünümü: Claude Code'un kendi yanıtladığı komutlar ("/context", bilinmeyen "/komut") da okunur. Arşiv yalnız
    #: konuşmayı saklar, satır sıraları değişmesin diye orada kapalıdır.
    komutlar = False

    def __init__(self, vault_name: str, next_idx: int = 0, account: str | None = None) -> None:
        super().__init__(vault_name, next_idx, account)
        # Claude Code bir API yanıtını içerik bloğu başına ayrı satıra yazar ve aynı `usage`ı her satırda yineler;
        # yanıt kimliği başına sayılmış (girdi, çıktı) tutulur, yalnız artış eklenir. Taramalar arasında imleçte saklanır.
        self._kullanim: dict[str, tuple[int, int]] = {}
        # Yalnız `komutlar` açıkken: satır kimliği → o satırdan sonraki mesaj sayısı; istemlerin başladığı mesaj sıraları.
        self._sonrasi: dict[str, int] = {}
        self._istemler: list[int] = []

    def _geri_sarma(self, obj: dict[str, Any], ts: int | None) -> None:
        """`/rewind` (Esc Esc) dosyadan satır silmez: sonraki istem, geri dönülen satıra bağlanır. Arada kalan konuşma
        terminalde yoktur; sohbet görünümü de göstermesin diye kaçıncı mesaja dönüldüğü bildirilir. Bağ yalnız terk edilen
        parçada bir istem varsa geri sarmadır (paralel araçların sonuçları da dallanır)."""
        ust = obj.get("parentUuid")
        if ust is None:
            kalan = self._istemler[0] if self._istemler else None
        else:
            kalan = self._sonrasi.get(ust) if isinstance(ust, str) else None
        if kalan is not None and self._istemler and self._istemler[-1] >= kalan:
            self.emit("system", "text", ts, tool_name="rewind", text=str(kalan))
            while self._istemler and self._istemler[-1] >= kalan:
                self._istemler.pop()
        self._istemler.append(len(self.messages))

    def kullanim_yukle(self, val: Any) -> None:
        if isinstance(val, dict):
            self._kullanim = {str(k): (int(v[0]), int(v[1])) for k, v in val.items()
                              if isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)}

    def kullanim_durumu(self) -> dict[str, list[int]]:
        return {k: list(v) for k, v in self._kullanim.items()}

    def _yeni_token(self, key: str, t_in: int, t_out: int) -> tuple[int, int]:
        if not key:
            return t_in, t_out
        once = self._kullanim.pop(key, (0, 0))
        self._kullanim[key] = (max(once[0], t_in), max(once[1], t_out))
        while len(self._kullanim) > self.SON_YANIT:
            self._kullanim.pop(next(iter(self._kullanim)))
        return max(0, t_in - once[0]), max(0, t_out - once[1])

    def feed(self, raw: bytes) -> None:
        obj = _load_obj(raw, self)
        if obj is None:
            return
        kind = obj.get("type")
        if kind not in self.KNOWN:
            self.unknown += 1
        self._cwd(obj.get("cwd"))
        ts = ms_of(obj.get("timestamp"))
        self._ts(ts)
        if obj.get("isSidechain") is True:
            return
        if self.komutlar:
            if (kind == "user" and "parentUuid" in obj and not obj.get("isMeta") and not obj.get("isCompactSummary")
                    and _istem_mi(obj.get("message"))):
                self._geri_sarma(obj, ts)
            try:
                self._satir(obj, kind, ts)
            finally:
                if isinstance(uid := obj.get("uuid"), str):
                    self._sonrasi[uid] = len(self.messages)
            return
        self._satir(obj, kind, ts)

    def _satir(self, obj: dict[str, Any], kind: Any, ts: int | None) -> None:
        if kind == "custom-title":
            for key in ("customTitle", "custom_title", "title", "name"):
                if isinstance(obj.get(key), str) and obj[key].strip():
                    self._title(obj[key], 2)
                    break
            return
        if kind == "summary":
            self._title(obj.get("summary") or obj.get("title") or obj.get("text"), 1)
            return
        if kind == "system" and self.komutlar and isinstance(text := obj.get("content"), str) and text.strip():
            if obj.get("subtype") == "local_command":
                self.emit("user", "text", ts, text=text.strip())
            elif obj.get("subtype") == "informational" and obj.get("level") == "warning":
                self.emit("user", "text", ts, text=f"<local-command-stdout>{text.strip()}</local-command-stdout>")
            return
        if kind not in ("user", "assistant"):
            return
        msg = obj.get("message")
        if kind == "user":
            if obj.get("isMeta") or obj.get("isCompactSummary"):
                return
            if isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, str):
                    if content.strip():
                        idx = self.emit("user", "text", ts, text=content.strip())
                        if self.title is None and self.title_pri < 0 and len(self.messages) == 1:
                            self._title(content[:2000], 0)
                elif isinstance(content, list):
                    for c in content:
                        if not isinstance(c, dict):
                            continue
                        ctype = c.get("type")
                        if ctype == "tool_result":
                            out = _join_text(c.get("content"))
                            if out == "" and isinstance(c.get("content"), list):
                                out = "\n".join(_join_text(x) for x in c["content"] if x)
                            self.sonuc(ts, out, c.get("tool_use_id"))
                        elif ctype == "text" and isinstance(c.get("text"), str) and c["text"].strip():
                            self.emit("user", "text", ts, text=c["text"].strip())
            return
        if not isinstance(msg, dict):
            return
        content = msg.get("content")
        usage = msg.get("usage")
        line_tok = 0
        if isinstance(usage, dict):
            def _int(key: str) -> int:
                v = usage.get(key)
                return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
            yazilan, okunan = _int("cache_creation_input_tokens"), _int("cache_read_input_tokens")
            t_in = _int("input_tokens") + yazilan + okunan
            agirlik = (t_in + ONBELLEK_YAZMA_FARK * yazilan - ONBELLEK_OKUMA_FARK * okunan) / t_in if t_in else 1.0
            t_out = _int("output_tokens")
            rid = obj.get("requestId") or msg.get("id")
            t_in, t_out = self._yeni_token(rid[:200] if isinstance(rid, str) else "", t_in, t_out)
            self.tokens_in_add += t_in
            self.billed_in_add += t_in * agirlik
            self.tokens_out_add += t_out
            line_tok = t_in + t_out
        first = len(self.messages)
        if isinstance(content, str) and content.strip():
            self.emit("assistant", "text", ts, text=content.strip())
        elif isinstance(content, list):
            for c in content:
                if not isinstance(c, dict):
                    continue
                ctype = c.get("type")
                if ctype == "text" and isinstance(c.get("text"), str) and c["text"].strip():
                    self.emit("assistant", "text", ts, text=c["text"].strip())
                elif ctype == "thinking" and isinstance(c.get("thinking"), str) and c["thinking"].strip():
                    self.emit("assistant", "thinking", ts, text=c["thinking"].strip())
                elif ctype == "tool_use":
                    name = c.get("name") if isinstance(c.get("name"), str) else "tool"
                    self.cagri(ts, name, c.get("input") or {}, c.get("id"))
        if line_tok and len(self.messages) > first:
            self.messages[first].tokens = line_tok


class CodexParser(Parser):
    """Belgelenmiş Codex CLI rollout JSONL (`session_meta`, `response_item`, `event_msg`)."""
    provider = "codex"

    def __init__(self, vault_name: str, next_idx: int = 0, account: str | None = None,
                 event_messages: bool = False) -> None:
        super().__init__(vault_name, next_idx, account)
        self.event_messages = event_messages

    def feed(self, raw: bytes) -> None:
        obj = _load_obj(raw, self)
        if obj is None:
            return
        ts = ms_of(obj.get("timestamp"))
        self._ts(ts)
        rtype = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            return
        if rtype == "session_meta":
            # Çatallanan (fork) oturum üst oturumun session_meta satırını da kopyalar: kimlik dosyanın ilk satırındadır
            if self.sid is None and isinstance(payload.get("id"), str) and payload["id"].strip():
                self.sid = payload["id"]
            self._cwd(payload.get("cwd"))
            self._ts(ms_of(payload.get("timestamp")))
            for key in ("cli_version", "originator", "model_provider"):
                if payload.get(key) is not None:
                    self.meta[key] = payload[key]
            return
        if rtype == "turn_context":
            self._cwd(payload.get("cwd"))
            for key in ("model", "effort", "approval_policy"):
                if payload.get(key) is not None:
                    self.meta[key] = payload[key]
            return
        if rtype == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                text = _join_text(payload.get("content"))
                # AGENTS.md ve ortam bilgisi de kullanıcı rolüyle yazılır; istem değildir (geçmiş dizini de atlar)
                if role in ("user", "assistant") and text.strip() \
                        and not (role == "user" and CODEX_INJECTED_RE.match(text)):
                    self.emit(role, "text", ts, text=text.strip())
            elif ptype == "reasoning":
                text = _join_text(payload.get("summary")) or _join_text(payload.get("content")) or _join_text(payload.get("text"))
                if text.strip():
                    self.emit("assistant", "thinking", ts, text=text.strip())
            elif ptype in ("function_call", "custom_tool_call"):
                name = payload.get("name") if isinstance(payload.get("name"), str) else "tool"
                args = payload.get("arguments") if "arguments" in payload else payload.get("input")
                if isinstance(args, str):
                    # T3-2: Codex arguments JSON string olabilir; çözüp özyinelemeli maskele (Unicode kaçışları dahil)
                    try:
                        parsed_args = json.loads(args)
                    except (ValueError, RecursionError):
                        parsed_args = args
                    args = parsed_args
                self.cagri(ts, name, args if args is not None else {}, payload.get("call_id"))
            elif ptype in ("function_call_output", "custom_tool_call_output"):
                out = _join_text(payload.get("output"))
                self.sonuc(ts, out, payload.get("call_id"))
            else:
                self.unknown += 1
            return
        if rtype == "event_msg":
            etype = payload.get("type")
            if etype == "token_count":
                info = payload.get("info") if isinstance(payload.get("info"), dict) else payload
                total = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else info
                if isinstance(total, dict):
                    ti, to = total.get("input_tokens"), total.get("output_tokens")
                    if isinstance(ti, int) and not isinstance(ti, bool) and ti >= 0:
                        self.tokens_in_max = max(self.tokens_in_max, ti)
                        okunan = total.get("cached_input_tokens")  # girişin içindedir, ayrıca eklenmez
                        okunan = min(okunan, ti) if isinstance(okunan, int) and not isinstance(okunan, bool) and okunan > 0 else 0
                        self.billed_in_max = max(self.billed_in_max, ti - ONBELLEK_OKUMA_FARK * okunan)
                    if isinstance(to, int) and not isinstance(to, bool) and to >= 0:
                        self.tokens_out_max = max(self.tokens_out_max, to)
                return
            if self.event_messages:
                if etype == "user_message" and isinstance(payload.get("message"), str) and payload["message"].strip():
                    self.emit("user", "text", ts, text=payload["message"].strip())
                elif etype == "agent_message" and isinstance(payload.get("message"), str) and payload["message"].strip():
                    self.emit("assistant", "text", ts, text=payload["message"].strip())
                elif etype == "agent_reasoning" and isinstance(payload.get("text"), str) and payload["text"].strip():
                    self.emit("assistant", "thinking", ts, text=payload["text"].strip())
            return


def codex_uses_event_messages(path: Path) -> bool:
    """Dosyada hiç `response_item` yoksa eski biçim: event_msg metinleri kullanılır."""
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


def parse_opencode_session(row: dict[str, Any], messages: list[dict[str, Any]], parts: dict[str, list[dict[str, Any]]],
                           vault_name: str) -> ParsedSession:
    sid = str(row.get("id") or "")
    cwd = row.get("directory") if isinstance(row.get("directory"), str) else None
    private = bool(cwd and is_private_cwd(cwd, vault_name))
    p = Parser(vault_name, 0, None)
    p.cwd = clean(cwd) if cwd else None
    p.private = private
    started = ms_of(row.get("time_created"))
    ended = ms_of(row.get("time_updated"))
    p.started = started
    p.ended = ended
    title = row.get("title")
    if isinstance(title, str) and title.strip():
        p._title(title, 5)
    for key in ("model", "agent", "version", "parent_id"):
        if row.get(key) is not None:
            p.meta[key] = row[key]
    for m in messages:
        mtype = m.get("type")
        if mtype in ("idle", "model-switched", "synthetic"):
            continue
        try:
            data = json.loads(m.get("data") or "{}")
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            continue
        tdata = data.get("time") if isinstance(data.get("time"), dict) else {}
        mts = ms_of(tdata.get("created")) or ms_of(tdata.get("completed")) or ms_of(m.get("time_created"))
        p._ts(mts)
        if mtype == "user":
            text = data.get("text") if isinstance(data.get("text"), str) else ""
            if text.strip():
                p.emit("user", "text", mts, text=text.strip())
            continue
        if mtype != "assistant":
            continue
        tok = 0
        tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
        if tokens:
            cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
            vals = [tokens.get("input"), tokens.get("output"), tokens.get("reasoning"), cache.get("read"), cache.get("write")]
            tok = sum(v for v in vals if isinstance(v, int) and not isinstance(v, bool) and v > 0)
        first = len(p.messages)
        plist = parts.get(str(m.get("id"))) or []
        for part in plist:
            try:
                pd = json.loads(part.get("data") or "{}")
            except (TypeError, ValueError):
                pd = {}
            if not isinstance(pd, dict):
                continue
            pt = part.get("type") or pd.get("type")
            pt_time = pd.get("time") if isinstance(pd.get("time"), dict) else {}
            pts = ms_of(pt_time.get("created")) or ms_of(pt_time.get("completed")) or ms_of(part.get("time_created")) or mts
            p._ts(pts)
            if pt == "reasoning":
                text = pd.get("text")
                if isinstance(text, str) and text.strip():
                    p.emit("assistant", "thinking", pts, text=text.strip())
            elif pt == "text":
                text = pd.get("text")
                if isinstance(text, str) and text.strip():
                    p.emit("assistant", "text", pts, text=text.strip())
            elif pt == "tool":
                state = pd.get("state") if isinstance(pd.get("state"), dict) else {}
                name = pd.get("name") if isinstance(pd.get("name"), str) else "tool"
                inp = state.get("input") if isinstance(state.get("input"), (dict, list)) else {}
                out = _join_text(state.get("content")) or _join_text(state.get("output"))
                p.emit("assistant", "tool_call", pts, tool_name=name, tool_input=inp)
                p.emit("tool", "tool_result", pts, tool_name=name, tool_output=out or "(çıktı yok)")
        if tok and len(p.messages) > first:
            p.messages[first].tokens = tok
    res = p.result(sid, "opencode")
    res.tokens_in_add = res.tokens_out_add = 0
    ti = row.get("tokens_input")
    to = row.get("tokens_output")
    res.tokens_in_max = ti if isinstance(ti, int) and not isinstance(ti, bool) and ti > 0 else 0
    res.tokens_out_max = to if isinstance(to, int) and not isinstance(to, bool) and to > 0 else 0
    cost = row.get("cost")
    res.cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0 else None
    res.private = private
    return res


def opencode_db_paths(cfg: Any, home: Path | None = None, env: dict[str, str] | None = None) -> list[tuple[Path, str | None]]:
    """OpenCode veri depoları: varsayılan XDG veri dizini + hesapların XDG_DATA_HOME / OPENCODE_DATA_HOME'u."""
    home = home or Path(os.environ.get("USERPROFILE") or Path.home())
    out: list[tuple[Path, str | None]] = []
    seen: set[str] = set()

    def add(path: Path, acc: str | None) -> None:
        try:
            key = str(path.resolve()).lower()
        except OSError:
            key = str(path).lower()
        if key not in seen:
            seen.add(key)
            out.append((path, acc))

    env = env if env is not None else os.environ
    add(home / ".local" / "share" / "opencode" / "opencode.db", None)
    xdg = env.get("XDG_DATA_HOME")
    if xdg:
        add(Path(xdg) / "opencode" / "opencode.db", None)
    for acc in getattr(cfg, "accounts", ()) or ():
        aenv = getattr(acc, "env", {}) or {}
        if aenv.get("OPENCODE_DATA_HOME"):
            add(Path(aenv["OPENCODE_DATA_HOME"]) / "opencode.db", acc.id)
        elif aenv.get("OPENCODE_DATA_DIR"):
            add(Path(aenv["OPENCODE_DATA_DIR"]) / "opencode.db", acc.id)
        elif aenv.get("XDG_DATA_HOME"):
            add(Path(aenv["XDG_DATA_HOME"]) / "opencode" / "opencode.db", acc.id)
    return out


def _open_opencode_ro(db_path: Path) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _read_opencode_session_rows(
    conn: sqlite3.Connection, session_id: Any, has_parts: bool
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    msgs = [dict(r) for r in conn.execute(
        "SELECT id, type, seq, time_created, data FROM session_message WHERE session_id=? ORDER BY seq, time_created",
        (session_id,))]
    pby: dict[str, list[dict[str, Any]]] = {}
    if has_parts:
        for pr in conn.execute(
                "SELECT message_id, ordinal, type, call_id, time_created, data FROM session_part"
                " WHERE session_id=? ORDER BY message_id, ordinal", (session_id,)):
            pby.setdefault(str(pr["message_id"]), []).append(dict(pr))
    return msgs, pby


def read_opencode_headers(db_path: Path) -> tuple[list[dict[str, Any]], bool, bool]:
    """OpenCode `session_v2` üst bilgilerini salt-okunur okur: ([satır], tablo_var, part_var)."""
    if not db_path.is_file():
        return [], False, False
    conn = _open_opencode_ro(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "session_v2" not in tables or "session_message" not in tables:
            return [], False, False
        rows = [dict(r) for r in conn.execute("SELECT * FROM session_v2 ORDER BY time_created")]
        return rows, True, ("session_part" in tables)
    finally:
        conn.close()


def read_opencode_session_data(
    db_path: Path, session_id: Any, has_parts: bool = True
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Tek bir OpenCode oturumunun mesaj ve parça satırlarını salt-okunur okur."""
    conn = _open_opencode_ro(db_path)
    try:
        return _read_opencode_session_rows(conn, session_id, has_parts)
    finally:
        conn.close()


def read_opencode(db_path: Path) -> tuple[list[tuple[dict[str, Any], list[dict[str, Any]], dict[str, list[dict[str, Any]]]]], bool]:
    """OpenCode oturumlarını salt-okunur açar: ([(oturum, mesajlar, parçalar)], tablo_var)."""
    if not db_path.is_file():
        return [], False
    conn = _open_opencode_ro(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "session_v2" not in tables or "session_message" not in tables:
            return [], False
        has_parts = "session_part" in tables
        out: list[tuple[dict[str, Any], list[dict[str, Any]], dict[str, list[dict[str, Any]]]]] = []
        for srow in conn.execute("SELECT * FROM session_v2 ORDER BY time_created"):
            row = dict(srow)
            msgs, pby = _read_opencode_session_rows(conn, row.get("id"), has_parts)
            out.append((row, msgs, pby))
        return out, True
    finally:
        conn.close()


def opencode_raw(row: dict[str, Any], messages: list[dict[str, Any]],
                 parts: dict[str, list[dict[str, Any]]]) -> str:
    """Bir OpenCode oturumunun ham SQL satırlarının JSON dökümü (kimlik/hesap tabloları hariç)."""
    def dec(s: Any) -> Any:
        if isinstance(s, str):
            try:
                return json.loads(s)
            except ValueError:
                return s
        return s
    doc = {
        "format": "opencode-session-v2",
        "session": row,
        "messages": [dict(m, data=dec(m.get("data"))) for m in messages],
        "parts": {mid: [dict(p, data=dec(p.get("data"))) for p in plist] for mid, plist in parts.items()},
    }
    return json.dumps(doc, ensure_ascii=False, default=str)
