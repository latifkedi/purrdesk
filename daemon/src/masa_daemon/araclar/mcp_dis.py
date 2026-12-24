"""Dış MCP sunucu istemcisi ve kayıt defteri (0.6.0 #11).

Masa'nın harici MCP sunucularına (stdio / yerel SSE) güvenli istemci olarak bağlanıp araç listesi alması.
Güvenlik (fail-closed):
- Alt süreç yalnız `env_keys` ile açıkça izin verilen ortam değişkenlerini alır; token/anahtar/şifre adları
  ve `MASA_*` reddedilir, ortam değişkeni değeri DB'ye/loga yazılmaz. `.env` ve `ozel/` argümanları reddedilir.
- Komut doğrulanır: kabuk sarmalayıcıları (.cmd/.bat/powershell/cmd...) çalıştırılmaz, `shell=False`, mutlak
  olmayan/`..`/UNC yollar reddedilir. SSE yalnız loopback HTTP; yönlendirme (redirect) izlenmez.
- Her çağrı zaman aşımına tabidir; zaman aşımında süreç ağacı öldürülür. `allowed_tools` boşsa hiçbir araç izinli değildir.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import queue
import select
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .. import DAEMON_VERSION, protocol as p
from ..config import McpExternalConfig
from ..db.store import SafeModeError
from ..ws_control import ControlError

MAX_RESPONSE_BYTES = 512 * 1024
MAX_SSE_LINE = 64 * 1024
_INIT_PROTOCOL = "2025-06-18"
_SHELLS = frozenset({"cmd", "powershell", "pwsh", "bash", "sh", "zsh", "wsl", "wscript", "cscript", "mshta",
                     "explorer", "rundll32", "regsvr32"})
_SECRET_ENV_SUBSTRINGS = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "KEY", "AUTH", "CREDENTIAL", "COOKIE",
                          "SESSION", "PRIVATE")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CLOSED_PARTS = frozenset({"ozel", ".depolar"})
_CLOSED_ARG_RE = re.compile(r"(?:^|[=:/\s])(?:ozel|\.depolar|\.env)(?:[/\\\s.]|$)", re.IGNORECASE)
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


class McpDisHatasi(Exception):
    def __init__(self, mesaj: str, *, zaman_asimi: bool = False) -> None:
        super().__init__(mesaj)
        self.mesaj = mesaj
        self.zaman_asimi = zaman_asimi


@dataclass(frozen=True)
class DisSunucu:
    id: str
    name: str
    transport: str
    command: str
    args: tuple[str, ...]
    url: str
    enabled: bool
    allowed_tools: tuple[str, ...]
    env_keys: tuple[str, ...]


def _temiz_metin(raw: Any, ad: str, azami: int = 300) -> str:
    if not isinstance(raw, str):
        raise McpDisHatasi(f"{ad} metin olmalı")
    s = raw.strip()
    if not s or len(s) > azami or _CTRL_RE.search(s):
        raise McpDisHatasi(f"{ad} boş olamaz, denetim karakteri içeremez ve en çok {azami} karakter olabilir")
    return s


def env_anahtari_guvenli(anahtar: str) -> bool:
    """Açık izin listesindeki anahtar adı güvenli mi: sır/anahtar/token adları ve MASA_* reddedilir."""
    if not _ENV_KEY_RE.match(anahtar):
        return False
    upper = anahtar.upper()
    if upper.startswith("MASA_"):
        return False
    return not any(part in upper for part in _SECRET_ENV_SUBSTRINGS)


_TR_HARF = str.maketrans({"ı": "i"})


def _arg_katla(arg: str) -> str:
    """NFKC + NFD ile ayır, görünmez (Cf) ve birleştirici (Mn) karakterleri sil, Türkçe harfleri ASCII'ye katla."""
    s = unicodedata.normalize("NFKC", arg)
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cf", "Mn"))
    return s.casefold().replace("\\", "/").translate(_TR_HARF)


def _ads_var(metin: str) -> bool:
    """Sürücü harfi (C:) dışında ':' içeriyorsa True: NTFS ADS / akış adı (ör. .env::$DATA) reddedilir."""
    if len(metin) >= 2 and metin[0].isascii() and metin[0].isalpha() and metin[1] == ":":
        return ":" in metin[2:]
    return ":" in metin


def _arg_guvenli(arg: str) -> bool:
    if not isinstance(arg, str) or len(arg) > 4096 or "\x00" in arg or _CTRL_RE.search(arg):
        return False
    folded = _arg_katla(arg)
    if _ads_var(folded):
        return False
    parts = [x for x in folded.split("/") if x]
    if any(x in _CLOSED_PARTS for x in parts):
        return False
    if any(x == ".env" or x.startswith(".env.") for x in parts):
        return False
    return not _CLOSED_ARG_RE.search(folded)


def _kapali_parca(parca: str) -> bool:
    p = parca.casefold()
    return p in _CLOSED_PARTS or p == ".env" or p.startswith(".env.")


def _komut_yolu_kapali(yol: Path) -> bool:
    return any(_kapali_parca(x) for x in yol.parts)


def _komut_coz(raw: str) -> Path:
    """Komutu doğrular ve mutlak çalıştırılabilir dosya yoluna çözer (kabuk sarmalayıcısı yok)."""
    cmd = _temiz_metin(raw, "komut", 260)
    if any(ch in cmd for ch in "<>|&;`") or cmd.startswith("\\\\"):
        raise McpDisHatasi("komut geçersiz karakter ya da UNC yol içeriyor")
    yol_metni = cmd.replace("\\", "/")
    if _ads_var(yol_metni):
        raise McpDisHatasi("komut NTFS akış (ADS) biçiminde olamaz")
    parts = [x for x in yol_metni.split("/") if x]
    if any(_kapali_parca(x) for x in parts):
        raise McpDisHatasi("komut kapalı klasörden (ozel/.depolar/.env) olamaz")
    if "/" in cmd or "\\" in cmd:
        path = Path(cmd)
        if not path.is_absolute() or ".." in path.parts or not path.is_file():
            raise McpDisHatasi("komut mutlak ve var olan bir dosya olmalı (.. / göreli yol yok)")
        exe = path
    else:
        if ":" in cmd or ".." in cmd:
            raise McpDisHatasi("komut adı geçersiz")
        found = shutil.which(cmd)
        if not found:
            raise McpDisHatasi("komut PATH'te bulunamadı")
        exe = Path(found)
    if os.name == "nt" and exe.suffix.lower() not in {".exe", ".com"}:
        raise McpDisHatasi("Windows'ta yalnız .exe/.com komutları çalıştırılabilir (.cmd/.bat/.ps1 reddedilir)")
    if exe.stem.lower() in _SHELLS:
        raise McpDisHatasi("kabuk sarmalayıcısı (cmd/powershell/wsl...) reddedildi")
    if os.name != "nt" and not os.access(exe, os.X_OK):
        raise McpDisHatasi("komut çalıştırılabilir değil")
    cozulen = exe.resolve()
    if _komut_yolu_kapali(cozulen):
        raise McpDisHatasi("komut kapalı klasöre (ozel/.depolar/.env) çözümleniyor")
    return cozulen


def _url_dogrula(raw: str) -> str:
    url = _temiz_metin(raw, "SSE adresi", 1024)
    if any(c.isspace() or c == "\\" for c in url):
        raise McpDisHatasi("SSE adresinde boşluk ya da ters eğik çizgi olamaz")
    u = urlsplit(url)
    if u.scheme != "http":
        raise McpDisHatasi("SSE yalnız yerel http:// adresi olabilir")
    if u.username is not None or u.password is not None or u.fragment or u.hostname not in _LOOPBACK:
        raise McpDisHatasi("SSE adresi yalnız 127.0.0.1/localhost/::1 (kimlik bilgisi/parça yok) olabilir")
    try:
        _ = u.port
    except ValueError:
        raise McpDisHatasi("SSE adresi portu geçersiz") from None
    if ".." in u.path.split("/"):
        raise McpDisHatasi("SSE adresi .. içeremez")
    return url


def _dogrula(params: p.McpExternalAddParams) -> dict[str, Any]:
    name = _temiz_metin(params.name, "sunucu adı", 64)
    if params.transport == "stdio":
        if params.url:
            raise McpDisHatasi("stdio sunucusunda SSE adresi verilemez")
        _komut_coz(params.command)
        args = []
        for arg in params.args:
            if not _arg_guvenli(arg):
                raise McpDisHatasi("argüman geçersiz (denetim karakteri, .env ya da kapalı klasör yolu)")
            args.append(arg)
        command, url = params.command.strip(), ""
    else:
        if params.command or params.args:
            raise McpDisHatasi("SSE sunucusunda komut/argüman verilemez")
        url, command, args = _url_dogrula(params.url), "", []
    tools: list[str] = []
    gorulen: set[str] = set()
    for raw_tool in params.allowed_tools:
        t = _temiz_metin(raw_tool, "izinli araç adı", 128)
        if not _TOOL_NAME_RE.match(t):
            raise McpDisHatasi("izinli araç adı geçersiz karakter içeriyor")
        if t not in gorulen:
            gorulen.add(t)
            tools.append(t)
    keys: list[str] = []
    key_seen: set[str] = set()
    for raw_key in params.env_keys:
        k = raw_key.strip()
        if not env_anahtari_guvenli(k):
            raise McpDisHatasi(f"ortam değişkeni izin verilemez: {k[:40]!r} (sır/anahtar/token adları reddedilir)")
        if k.upper() not in key_seen:
            key_seen.add(k.upper())
            keys.append(k)
    return {"name": name, "transport": params.transport, "command": command, "args": args, "url": url,
            "enabled": bool(params.enabled), "allowed_tools": tools, "env_keys": keys}


def _slug(name: str) -> str:
    tr = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
                        "Ç": "c", "Ğ": "g", "İ": "i", "Ö": "o", "Ş": "s", "Ü": "u"})
    s = re.sub(r"[^a-z0-9]+", "-", name.translate(tr).lower()).strip("-")[:40]
    return s or "sunucu"


def _row(row: tuple[Any, ...]) -> p.McpExternalServer:
    return p.McpExternalServer(
        id=row[0], name=row[1], transport=row[2], command=row[3], args=json.loads(row[4] or "[]"),
        url=row[5], enabled=bool(row[6]), allowed_tools=json.loads(row[7] or "[]"), env_keys=json.loads(row[8] or "[]"))


def _kayit(row: tuple[Any, ...]) -> DisSunucu:
    s = _row(row)
    return DisSunucu(s.id, s.name, s.transport, s.command, tuple(s.args), s.url, s.enabled,
                     tuple(s.allowed_tools), tuple(s.env_keys))


def _cocuk_env(env_keys: tuple[str, ...], base: dict[str, str] | None = None) -> dict[str, str]:
    """Alt sürece yalnız izinli anahtarların değerleri geçer (değerler asla loglanmaz/saklanmaz)."""
    kaynak = os.environ if base is None else base
    out: dict[str, str] = {}
    for k in env_keys:
        if not env_anahtari_guvenli(k):
            continue
        for bk, bv in kaynak.items():
            if bk.upper() == k.upper():
                out[k] = bv
                break
    return out


# --- stdio istemcisi ---

class _SatirOkuyucu:
    def __init__(self, stream: Any, azami: int) -> None:
        self.q: queue.Queue[bytes | Exception | None] = queue.Queue()
        self._stream = stream
        self._azami = azami
        self._is = threading.Thread(target=self._run, daemon=True)
        self._is.start()

    def kapat(self) -> None:
        """Boruyu yalnız okuyucu bittiyse kapatır: torun süreç boruyu tutarken `close()` okuyucunun kilidini
        süresiz bekler. Bitmeyen okuyucu bırakılır (daemon iş parçacığı; torun ölünce EOF ile biter)."""
        self._is.join(1)
        if not self._is.is_alive():
            with contextlib.suppress(OSError, ValueError):
                self._stream.close()

    def _run(self) -> None:
        try:
            while True:
                raw = self._stream.readline(self._azami + 1)
                if not raw:
                    self.q.put(None)
                    return
                if len(raw) > self._azami:
                    self.q.put(McpDisHatasi("MCP yanıtı çok büyük"))
                    return
                self.q.put(raw)
        except (OSError, ValueError) as exc:
            self.q.put(exc)

    def al(self, deadline: float) -> bytes:
        kalan = deadline - time.monotonic()
        if kalan <= 0:
            raise McpDisHatasi("MCP sunucusu zaman aşımına uğradı", zaman_asimi=True)
        try:
            item = self.q.get(timeout=kalan)
        except queue.Empty:
            raise McpDisHatasi("MCP sunucusu zaman aşımına uğradı", zaman_asimi=True) from None
        if item is None:
            raise McpDisHatasi("MCP sunucusu bağlantıyı kapattı")
        if isinstance(item, McpDisHatasi):
            raise item  # okuyucunun koyduğu boyut/time-out nedeni korunur
        if isinstance(item, Exception):
            raise McpDisHatasi(f"MCP çıktısı okunamadı ({type(item).__name__})")
        return item


def _gonder(proc: subprocess.Popen, payload: dict[str, Any]) -> None:
    try:
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        proc.stdin.flush()
    except (OSError, ValueError):
        raise McpDisHatasi("MCP sunucusuna yazılamadı") from None


def _yanit_al(reader: _SatirOkuyucu, msg_id: int, deadline: float) -> dict[str, Any]:
    while True:
        raw = reader.al(deadline)
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise McpDisHatasi("MCP sunucusu geçersiz JSON yanıtı döndürdü") from None
        if isinstance(msg, dict) and msg.get("id") == msg_id:
            if msg.get("error") is not None:
                raise McpDisHatasi("MCP sunucusu isteği reddetti")
            result = msg.get("result")
            return result if isinstance(result, dict) else {}


def _el_sikisma_ve_araclar(gonder: Any, al: Any, deadline: float) -> tuple[str, str, list[dict[str, Any]], bool]:
    gonder({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": _INIT_PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "masa", "version": DAEMON_VERSION}}})
    init = al(1)
    protocol = init.get("protocolVersion") if isinstance(init.get("protocolVersion"), str) else ""
    info = init.get("serverInfo") if isinstance(init.get("serverInfo"), dict) else {}
    server_name = info.get("name") if isinstance(info.get("name"), str) else ""
    gonder({"jsonrpc": "2.0", "method": "notifications/initialized"})
    gonder({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    res = al(2)
    tools = res.get("tools") if isinstance(res.get("tools"), list) else []
    return protocol[:32], server_name[:128], tools, False


def _arac_ayikla(raw_tools: list[Any], azami: int) -> tuple[list[dict[str, Any]], bool]:
    out: list[dict[str, Any]] = []
    gorulen: set[str] = set()
    truncated = len(raw_tools) > azami
    for item in raw_tools[:azami]:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str):
            continue
        name = _CTRL_RE.sub("", raw_name).strip()[:128]
        if not name or name in gorulen:
            continue
        gorulen.add(name)
        desc = item.get("description")
        desc_s = _CTRL_RE.sub("", desc).strip()[:500] if isinstance(desc, str) else ""
        schema = item.get("inputSchema")
        schema_d = schema if isinstance(schema, dict) else {}
        out.append({"name": name, "description": desc_s, "input_schema": schema_d})
    return out, truncated


def _stdio_probe(rec: DisSunucu, timeout_s: float, max_tools: int, cwd: Path) -> tuple[str, str, list[dict[str, Any]], bool]:
    exe = _komut_coz(rec.command)
    env = _cocuk_env(rec.env_keys)
    deadline = time.monotonic() + timeout_s
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    job = None
    try:
        proc = subprocess.Popen(
            [str(exe), *rec.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=str(cwd), env=env, shell=False, creationflags=flags)
    except (OSError, ValueError) as exc:
        raise McpDisHatasi(f"MCP sunucusu başlatılamadı ({type(exc).__name__})") from None
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            from ..terminal.job import Job

            candidate = Job()
            if candidate.assign_tree(proc.pid):
                job = candidate
            else:
                candidate.close()
    reader = _SatirOkuyucu(proc.stdout, MAX_RESPONSE_BYTES)
    try:
        def send(payload: dict[str, Any]) -> None:
            _gonder(proc, payload)

        def wait(msg_id: int) -> dict[str, Any]:
            return _yanit_al(reader, msg_id, deadline)

        protocol, server_name, raw_tools, _ = _el_sikisma_ve_araclar(send, wait, deadline)
        tools, truncated = _arac_ayikla(raw_tools, max_tools)
        return protocol, server_name, tools, truncated
    finally:
        with contextlib.suppress(OSError, ValueError):
            if proc.stdin is not None:
                proc.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            proc.wait(timeout=0.2)
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=1)
        if job is not None:
            job.close()
        reader.kapat()


# --- yerel SSE istemcisi ---

class _YonlendirmeYok(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_OPENER = build_opener(_YonlendirmeYok)


def _kalan(deadline: float) -> float:
    k = deadline - time.monotonic()
    if k <= 0:
        raise McpDisHatasi("MCP sunucusu zaman aşımına uğradı", zaman_asimi=True)
    return k


def _sse_url_denetle(url: str, base: str | None = None) -> str:
    if base is not None:
        url = urljoin(base, url)
    url = _url_dogrula(url)
    if base is not None:
        b, t = urlsplit(base), urlsplit(url)
        if (b.hostname, b.port) != (t.hostname, t.port):
            raise McpDisHatasi("SSE uç noktası ilk adresle aynı yerel kaynak olmalı")
    return url


def _json_yanit(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise McpDisHatasi("MCP sunucusu geçersiz JSON yanıtı döndürdü") from None


class _SseAkis:
    """Bloklamayan seçimli (select) SSE akışı: arka plan iş parçacığı yok, kapatma anında döner."""

    def __init__(self, sock: socket.socket, chunked: bool, ilk: bytes) -> None:
        self.sock = sock
        self.chunked = chunked
        self.raw = bytearray(ilk)
        self.buf = bytearray()
        self.chunk_rem = 0
        self.crlf_bekle = False
        self.ended = False
        self.event = "message"
        self.data: list[str] = []
        if ilk:
            if chunked:
                self._chunk_coz()
            else:
                self.buf += self.raw
                self.raw.clear()

    def _doldur(self, deadline: float) -> None:
        kalan = _kalan(deadline)
        try:
            hazir, _, _ = select.select([self.sock], [], [], kalan)
        except (OSError, ValueError):
            raise McpDisHatasi("SSE bağlantısı okunamadı") from None
        if not hazir:
            raise McpDisHatasi("MCP sunucusu zaman aşımına uğradı", zaman_asimi=True)
        try:
            data = self.sock.recv(65536)
        except (OSError, ValueError):
            raise McpDisHatasi("SSE bağlantısı okunamadı") from None
        if not data:
            self.ended = True
            return
        self.raw += data
        if self.chunked:
            self._chunk_coz()
        else:
            self.buf += self.raw
            self.raw.clear()

    def _chunk_coz(self) -> None:
        while True:
            if self.crlf_bekle:
                if len(self.raw) < 2:
                    return
                if bytes(self.raw[:2]) != b"\r\n":
                    raise McpDisHatasi("SSE aktarım kodlaması bozuk")
                del self.raw[:2]
                self.crlf_bekle = False
            if self.chunk_rem == 0:
                idx = self.raw.find(b"\r\n")
                if idx < 0:
                    if len(self.raw) > 64:
                        raise McpDisHatasi("SSE aktarım kodlaması bozuk")
                    return
                size_line = bytes(self.raw[:idx]).split(b";", 1)[0].strip()
                del self.raw[: idx + 2]
                try:
                    size = int(size_line, 16)
                except ValueError:
                    raise McpDisHatasi("SSE aktarım kodlaması bozuk") from None
                if size == 0:
                    self.ended = True
                    return
                self.chunk_rem = size
            if self.chunk_rem > 0:
                take = min(self.chunk_rem, len(self.raw))
                if take:
                    self.buf += self.raw[:take]
                    del self.raw[:take]
                    self.chunk_rem -= take
                if self.chunk_rem > 0:
                    return
                self.crlf_bekle = True

    def _satir(self) -> str | None:
        idx = self.buf.find(b"\n")
        if idx < 0:
            if len(self.buf) > MAX_SSE_LINE:
                raise McpDisHatasi("SSE satırı çok uzun")
            return None
        line = bytes(self.buf[:idx]).rstrip(b"\r")
        del self.buf[: idx + 1]
        if len(line) > MAX_SSE_LINE:
            raise McpDisHatasi("SSE satırı çok uzun")
        return line.decode("utf-8", errors="replace")

    def olay(self, deadline: float) -> tuple[str, str]:
        while True:
            line = self._satir()
            if line is not None:
                if line == "":
                    if self.data:
                        ev, data = self.event, "\n".join(self.data)
                        self.event, self.data = "message", []
                        return ev, data
                elif not line.startswith(":"):
                    if line.startswith("event:"):
                        self.event = line[6:].strip()
                    elif line.startswith("data:"):
                        self.data.append(line[5:].lstrip(" "))
                continue
            if self.ended:
                if self.data:
                    ev, data = self.event, "\n".join(self.data)
                    self.event, self.data = "message", []
                    return ev, data
                raise McpDisHatasi("SSE bağlantısı kapandı")
            self._doldur(deadline)

    def mesaj(self, msg_id: int, deadline: float) -> dict[str, Any]:
        while True:
            _ev, data = self.olay(deadline)
            try:
                msg = json.loads(data)
            except (ValueError, RecursionError):
                continue
            if isinstance(msg, dict) and msg.get("id") == msg_id:
                if msg.get("error") is not None:
                    raise McpDisHatasi("MCP sunucusu isteği reddetti")
                result = msg.get("result")
                return result if isinstance(result, dict) else {}


def _http_basliklari(sock: socket.socket, deadline: float, ilk: bytes = b"") -> tuple[int, dict[str, str], bytes]:
    raw = bytearray(ilk)
    while b"\r\n\r\n" not in raw:
        if len(raw) > 64 * 1024:
            raise McpDisHatasi("SSE yanıt başlıkları çok büyük")
        kalan = _kalan(deadline)
        try:
            hazir, _, _ = select.select([sock], [], [], kalan)
        except (OSError, ValueError):
            raise McpDisHatasi("SSE sunucusuna bağlanılamadı") from None
        if not hazir:
            raise McpDisHatasi("MCP sunucusu zaman aşımına uğradı", zaman_asimi=True)
        try:
            data = sock.recv(8192)
        except (OSError, ValueError):
            raise McpDisHatasi("SSE sunucusuna bağlanılamadı") from None
        if not data:
            raise McpDisHatasi("SSE bağlantısı kapandı")
        raw += data
    idx = raw.find(b"\r\n\r\n")
    head = bytes(raw[:idx]).decode("iso-8859-1", errors="replace")
    kalan = bytes(raw[idx + 4:])
    lines = head.split("\r\n")
    if not lines or not lines[0].startswith("HTTP/"):
        raise McpDisHatasi("SSE yanıtı geçersiz")
    try:
        status = int(lines[0].split()[1])
    except (IndexError, ValueError):
        raise McpDisHatasi("SSE yanıtı geçersiz") from None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip().lower()
    return status, headers, kalan


def _sse_soket(url: str, deadline: float) -> tuple[socket.socket, int, dict[str, str], bytes]:
    u = urlsplit(url)
    try:
        port = u.port or 80
        sock = socket.create_connection((u.hostname or "", port), timeout=_kalan(deadline))
    except (OSError, ValueError):
        raise McpDisHatasi("SSE sunucusuna bağlanılamadı") from None
    try:
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        host = f"[{u.hostname}]" if ":" in (u.hostname or "") else (u.hostname or "")
        istek = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nAccept: text/event-stream\r\n"
                 f"Cache-Control: no-cache\r\nConnection: close\r\n\r\n").encode("utf-8")
        sock.sendall(istek)
        status, headers, kalan = _http_basliklari(sock, deadline)
        return sock, status, headers, kalan
    except BaseException:
        with contextlib.suppress(OSError):
            sock.close()
        raise


def _sse_probe(rec: DisSunucu, timeout_s: float, max_tools: int) -> tuple[str, str, list[dict[str, Any]], bool]:
    url = _sse_url_denetle(rec.url)
    deadline = time.monotonic() + timeout_s
    sock, status, headers, ilk = _sse_soket(url, deadline)
    try:
        ctype = headers.get("content-type", "")
        if status != 200 or "text/event-stream" not in ctype:
            if 300 <= status < 400:
                raise McpDisHatasi("SSE sunucusu yönlendirme denedi; reddedildi")
            with contextlib.suppress(OSError):
                sock.close()
            protocol, name, raw_tools, _ = _sse_http_json(url, deadline)
            tools, trunc = _arac_ayikla(raw_tools, max_tools)
            return protocol, name, tools, trunc
        akis = _SseAkis(sock, "chunked" in headers.get("transfer-encoding", ""), ilk)
        endpoint: str | None = None
        while endpoint is None:
            ev, data = akis.olay(deadline)
            if ev == "endpoint":
                endpoint = _sse_url_denetle(data.strip(), url)

        def sonuc_al(init_res: dict[str, Any], res: dict[str, Any]) -> tuple[str, str, list[dict[str, Any]], bool]:
            protocol = init_res.get("protocolVersion") if isinstance(init_res.get("protocolVersion"), str) else ""
            info = init_res.get("serverInfo") if isinstance(init_res.get("serverInfo"), dict) else {}
            server_name = info.get("name") if isinstance(info.get("name"), str) else ""
            raw_tools = res.get("tools") if isinstance(res.get("tools"), list) else []
            tools, truncated = _arac_ayikla(raw_tools, max_tools)
            return protocol[:32], server_name[:128], tools, truncated

        init_payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": _INIT_PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "masa", "version": DAEMON_VERSION}}}
        init_res = _sse_gonder_post(endpoint, init_payload, deadline)
        if init_res is None:
            init_res = akis.mesaj(1, deadline)
        _sse_notify(endpoint, {"jsonrpc": "2.0", "method": "notifications/initialized"}, deadline)
        tools_payload = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        res = _sse_gonder_post(endpoint, tools_payload, deadline)
        if res is None:
            res = akis.mesaj(2, deadline)
        return sonuc_al(init_res, res)
    finally:
        with contextlib.suppress(OSError):
            sock.close()


def _sse_post(url: str, payload: dict[str, Any], deadline: float) -> bytes:
    req = Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "Connection": "close"})
    try:
        with _OPENER.open(req, timeout=_kalan(deadline)) as resp:
            return resp.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise McpDisHatasi("SSE sunucusu yönlendirme denedi; reddedildi") from None
        raise McpDisHatasi(f"SSE sunucusu HTTP {exc.code} döndürdü") from None
    except (URLError, OSError, ValueError):
        raise McpDisHatasi("SSE sunucusuna bağlanılamadı") from None


def _sse_notify(url: str, payload: dict[str, Any], deadline: float) -> None:
    """Bildirim (notifications/initialized): yanıt gövdesi beklenmez, hata yutulur."""
    req = Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "Connection": "close"})
    try:
        with _OPENER.open(req, timeout=_kalan(deadline)):
            pass
    except (HTTPError, URLError, OSError, ValueError):
        pass


def _sse_http_json(url: str, deadline: float) -> tuple[str, str, list[dict[str, Any]], bool]:
    """Modern Streamable HTTP: POST JSON-RPC doğrudan yanıt döndürür."""
    def rpc(msg_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raw = _sse_post(url, {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}, deadline)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise McpDisHatasi("MCP yanıtı çok büyük")
        msg = _json_yanit(raw)
        if not isinstance(msg, dict) or msg.get("error") is not None:
            raise McpDisHatasi("MCP sunucusu isteği reddetti")
        res = msg.get("result")
        return res if isinstance(res, dict) else {}

    init = rpc(1, "initialize", {"protocolVersion": _INIT_PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "masa", "version": DAEMON_VERSION}})
    _sse_notify(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, deadline)
    res = rpc(2, "tools/list", {})
    protocol = init.get("protocolVersion") if isinstance(init.get("protocolVersion"), str) else ""
    info = init.get("serverInfo") if isinstance(init.get("serverInfo"), dict) else {}
    server_name = info.get("name") if isinstance(info.get("name"), str) else ""
    raw_tools = res.get("tools") if isinstance(res.get("tools"), list) else []
    return protocol[:32], server_name[:128], raw_tools, False


def _sse_gonder_post(url: str, payload: dict[str, Any], deadline: float) -> dict[str, Any] | None:
    """POST eder; yanıt gövdesi JSON ise döner, boşsa (legacy SSE) None döner."""
    raw = _sse_post(url, payload, deadline)
    if not raw.strip():
        return None
    parsed = _json_yanit(raw)
    if isinstance(parsed, dict) and parsed.get("id") == payload.get("id"):
        if parsed.get("error") is not None:
            raise McpDisHatasi("MCP sunucusu isteği reddetti")
        res = parsed.get("result")
        return res if isinstance(res, dict) else {}
    return None


def kesfet(rec: DisSunucu, ayar: McpExternalConfig, cwd: Path) -> tuple[str, str, list[dict[str, Any]], bool]:
    if rec.transport == "stdio":
        return _stdio_probe(rec, ayar.timeout_s, ayar.max_tools, cwd)
    return _sse_probe(rec, ayar.timeout_s, ayar.max_tools)


# --- servis ---

class McpExternalService:
    def __init__(self, cfg: Any, db: Any) -> None:
        self.cfg = cfg
        self.db = db
        self.ayar: McpExternalConfig = getattr(cfg, "mcp_external", None) or McpExternalConfig()

    def _conn(self, fn: Any, *, write: bool) -> Any:
        try:
            return self.db.with_conn(fn, write=write)
        except SafeModeError:
            raise ControlError("internal", "veritabanı güvenli kipte; dış MCP kaydı yazılamadı") from None
        except sqlite3.Error as exc:
            raise ControlError("internal", f"dış MCP kaydı okunamadı/yazılamadı ({type(exc).__name__})") from None

    def _hepsi(self, conn: sqlite3.Connection) -> list[p.McpExternalServer]:
        rows = conn.execute(
            "SELECT id, name, transport, command, args_json, url, enabled, allowed_tools_json, env_keys_json "
            "FROM mcp_external_servers ORDER BY name COLLATE NOCASE").fetchall()
        return [_row(r) for r in rows]

    def liste(self, _params: p.Empty | None = None) -> p.McpExternalList:
        return p.McpExternalList(servers=self._conn(self._hepsi, write=False))

    def ekle(self, params: p.McpExternalAddParams) -> p.McpExternalList:
        try:
            data = _dogrula(params)
        except McpDisHatasi as exc:
            raise ControlError("bad_request", exc.mesaj) from None
        now = int(time.time() * 1000)

        def write(conn: sqlite3.Connection) -> list[p.McpExternalServer]:
            existing = conn.execute("SELECT id FROM mcp_external_servers WHERE name = ? COLLATE NOCASE",
                                    (data["name"],)).fetchone()
            args_json = json.dumps(data["args"], ensure_ascii=False)
            tools_json = json.dumps(data["allowed_tools"], ensure_ascii=False)
            env_json = json.dumps(data["env_keys"], ensure_ascii=False)
            if existing:
                conn.execute(
                    "UPDATE mcp_external_servers SET name=?, transport=?, command=?, args_json=?, url=?, enabled=?, "
                    "allowed_tools_json=?, env_keys_json=?, updated_at=? WHERE id=?",
                    (data["name"], data["transport"], data["command"], args_json, data["url"],
                     int(data["enabled"]), tools_json, env_json, now, existing[0]))
            else:
                count = conn.execute("SELECT COUNT(*) FROM mcp_external_servers").fetchone()[0]
                if count >= self.ayar.max_servers:
                    raise ControlError("limit_reached", f"en çok {self.ayar.max_servers} dış MCP sunucusu eklenebilir")
                ids = {r[0] for r in conn.execute("SELECT id FROM mcp_external_servers")}
                temel = _slug(data["name"])
                ek = hashlib.sha256(data["name"].casefold().encode("utf-8")).hexdigest()[:6]
                sid = temel if temel not in ids else f"{temel[:40]}-{ek}"
                n = 2
                while sid in ids:
                    sid = f"{temel}-{n}"
                    n += 1
                conn.execute(
                    "INSERT INTO mcp_external_servers (id, name, transport, command, args_json, url, enabled, "
                    "allowed_tools_json, env_keys_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sid, data["name"], data["transport"], data["command"], args_json, data["url"],
                     int(data["enabled"]), tools_json, env_json, now, now))
            return self._hepsi(conn)

        return p.McpExternalList(servers=self._conn(write, write=True))

    def sil(self, params: p.McpExternalRemoveParams) -> p.McpExternalList:
        def write(conn: sqlite3.Connection) -> list[p.McpExternalServer]:
            cur = conn.execute("DELETE FROM mcp_external_servers WHERE id=?", (params.id,))
            if cur.rowcount == 0:
                raise ControlError("not_found", "dış MCP sunucusu bulunamadı")
            return self._hepsi(conn)

        return p.McpExternalList(servers=self._conn(write, write=True))

    def _kayit_bul(self, sid: str) -> DisSunucu:
        def read(conn: sqlite3.Connection) -> DisSunucu | None:
            row = conn.execute(
                "SELECT id, name, transport, command, args_json, url, enabled, allowed_tools_json, env_keys_json "
                "FROM mcp_external_servers WHERE id=?", (sid,)).fetchone()
            return _kayit(row) if row else None

        rec = self._conn(read, write=False)
        if rec is None:
            raise ControlError("not_found", "dış MCP sunucusu bulunamadı")
        return rec

    def dene(self, params: p.McpExternalTestParams) -> p.McpExternalTestResult:
        rec = self._kayit_bul(params.id)
        if not rec.enabled:
            return p.McpExternalTestResult(id=rec.id, ok=False, status="disabled",
                                           message="sunucu pasif; önce etkinleştirin")
        t0 = time.monotonic()
        try:
            protocol, server_name, tools, _ = kesfet(rec, self.ayar, Path(self.cfg.root))
            dur = int((time.monotonic() - t0) * 1000)
            return p.McpExternalTestResult(id=rec.id, ok=True, status="ok", duration_ms=dur,
                                           server_name=server_name, protocol_version=protocol, tool_count=len(tools))
        except McpDisHatasi as exc:
            dur = int((time.monotonic() - t0) * 1000)
            return p.McpExternalTestResult(
                id=rec.id, ok=False, status="timeout" if exc.zaman_asimi else "error",
                message=exc.mesaj[:300], duration_ms=dur)
        except Exception as exc:  # ayrıntı/sır sızdırma yok: yalnız hata sınıfı
            dur = int((time.monotonic() - t0) * 1000)
            return p.McpExternalTestResult(id=rec.id, ok=False, status="error", duration_ms=dur,
                                           message=f"beklenmeyen hata ({type(exc).__name__})")

    def araclar(self, params: p.McpExternalToolsParams) -> p.McpExternalToolsResult:
        rec = self._kayit_bul(params.id)
        if not rec.enabled:
            raise ControlError("bad_request", "dış MCP sunucusu pasif; önce etkinleştirin")
        try:
            protocol, server_name, raw_tools, truncated = kesfet(rec, self.ayar, Path(self.cfg.root))
        except McpDisHatasi as exc:
            raise ControlError("internal", exc.mesaj) from None
        izinli = set(rec.allowed_tools)
        tools: list[p.McpExternalTool] = []
        for item in raw_tools:
            name = item["name"]
            tools.append(p.McpExternalTool(name=name, description=item["description"],
                                           allowed=name in izinli, input_schema=item["input_schema"]))
        return p.McpExternalToolsResult(id=rec.id, tools=tools, server_name=server_name,
                                        protocol_version=protocol, truncated=truncated)


def setup(app: Any) -> McpExternalService:
    svc = McpExternalService(app.state.config, app.state.db)
    hub = app.state.hub

    def threaded(fn: Any) -> Any:
        async def run(params: Any) -> Any:
            return await asyncio.to_thread(fn, params)
        return run

    hub.register("mcp.external.list", threaded(svc.liste))
    hub.register("mcp.external.add", threaded(svc.ekle))
    hub.register("mcp.external.remove", threaded(svc.sil))
    hub.register("mcp.external.test", threaded(svc.dene))
    hub.register("mcp.external.tools", threaded(svc.araclar))
    app.state.mcp_external = svc
    return svc
