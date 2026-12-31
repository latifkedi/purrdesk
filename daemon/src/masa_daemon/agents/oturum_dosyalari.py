"""Hook'suz algılama: Claude Code'un kendi oturum dosyaları ve terminalin süreç ağacı.

Claude Code açık her oturum için `<ayar dizini>/sessions/<pid>.json` yazar (oturum kimliği, klasör, durum). Dosyayı
okumak, aynı bilgiyi `claude agents --json` ile sormaktan yüzlerce kat ucuzdur, bütün hesapları kapsar ve `claude`
PATH'te olmasa da çalışır. Yalnız durum alanları okunur; içerik ya da anahtar dosyaları (`*.key`) okunmaz."""

import contextlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import psutil

MAX_FILES = 256
MAX_BYTES = 64 * 1024
CLOCK_SLACK_S = 120.0
_FIELDS = ("pid", "sessionId", "cwd", "kind", "startedAt", "status", "waitingFor", "statusUpdatedAt")
_SCRIPT = re.compile(r"[\\/](?:@anthropic-ai[\\/](?P<claude>claude)-code|@openai[\\/](?P<codex>codex))\b", re.I)
_RESUME = re.compile(r"^(?:--resume=)?([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$", re.I)
_HOSTS = frozenset({"node", "bun", "deno"})


def _alive(pid: int, started_ms: Any) -> bool:
    """Süreç yaşıyor ve dosyayı yazan süreç mi (çökmüş oturumun dosyası kalır, kimliği başka süreç alabilir)."""
    try:
        born = psutil.Process(pid).create_time()
    except psutil.AccessDenied:
        return True
    except (psutil.Error, OSError, ValueError):
        return False
    return not isinstance(started_ms, (int, float)) or born <= started_ms / 1000 + CLOCK_SLACK_S


def read_sessions(dirs: Iterable[Path]) -> list[dict[str, Any]] | None:
    """Yaşayan oturumlar; ilk dizin varsayılan hesaptır, ötekilerin kayıtları `other` taşır. Hiçbir dizinde oturum
    dosyası yoksa None (eski Claude Code sürümü ya da açık oturum yok): çağıran başka kaynağa sorar."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    any_file = False
    for n, base in enumerate(dirs):
        folder = base / "sessions"
        try:
            key = str(folder.resolve()).lower()
            files = [] if key in seen else sorted(folder.glob("*.json"))[:MAX_FILES]
        except OSError:
            continue
        seen.add(key)
        for f in files:
            with contextlib.suppress(OSError, ValueError, RecursionError):
                if f.stat().st_size > MAX_BYTES:
                    continue
                raw = json.loads(f.read_text("utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("pid"), int) or not isinstance(raw.get("sessionId"), str):
                    continue
                any_file = True
                if not _alive(raw["pid"], raw.get("startedAt")):
                    continue
                item = {k: raw[k] for k in _FIELDS if k in raw}
                item["file"] = True
                item["other"] = n > 0
                item["desktop"] = "desktop" in str(raw.get("entrypoint") or "")
                out.append(item)
    return out if any_file else None


def agent_of(name: str, cmdline: Iterable[str] = ()) -> str | None:
    """Süreç adından ajan: `claude.exe`, `codex.exe` ya da onu çalıştıran node."""
    base = name.lower().removesuffix(".exe")
    if base in ("claude", "codex"):
        return base
    if base in _HOSTS:
        for part in list(cmdline)[:4]:
            if m := _SCRIPT.search(part):
                return "claude" if m.group("claude") else "codex"
    return None


TAIL_BYTES = 256 * 1024


def failed_turn(path: Path) -> str | None:
    """Son tur API hatasıyla (limit, kimlik…) bittiyse nedeni. Claude Code bunu dökümün son yanıtına yazar; ekranda ya da
    ajanın kendi yazısında geçen limit cümlesi buna yol açmaz."""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().split(b"\n")
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") in ("user", "assistant") and not row.get("isSidechain") and not row.get("isMeta"):
            if row["type"] != "assistant" or row.get("isApiErrorMessage") is not True:
                return None
            return row["error"][:40] if isinstance(row.get("error"), str) else "unknown"
    return None


def resumed_session(cmdline: Iterable[str]) -> str | None:
    """`claude --resume <kimlik>` ile sürdürülen oturum. Claude Code oturum dosyasını ilk tuşa kadar yazmaz: o ana dek
    hangi oturum olduğu yalnız komut satırından bilinir."""
    prev = ""
    parts = list(cmdline)
    if "--fork-session" in parts:
        return None  # yeni kimlikle sürer
    for part in parts:
        if (m := _RESUME.match(part)) and (prev in ("--resume", "-r") or part.startswith("--resume=")):
            return m.group(1).lower()
        prev = part
    return None


def _descendants(roots: Iterable[int]) -> dict[int, list[psutil.Process]]:
    """Her kökün kendisi ve altındaki süreçler. Bütün süreçlerin listesi tarama başına bir kez alınır: `children()` onu
    her terminal için yeniden çıkarırdı ve bu tarama hook'suz bilgisayarda saniyede bir döner."""
    below: dict[int, list[int]] = {}
    lister = getattr(psutil, "_ppid_map", None)
    if lister is not None:
        for pid, parent in lister().items():
            below.setdefault(parent, []).append(pid)
    out: dict[int, list[psutil.Process]] = {}
    for root in roots:
        try:
            top = psutil.Process(root)
            if lister is None:
                out[root] = [top, *top.children(recursive=True)]
                continue
            born, found, seen, stack = top.create_time(), [top], {root}, [root]
            while stack:
                for pid in below.get(stack.pop(), ()):
                    if pid in seen:
                        continue
                    seen.add(pid)
                    with contextlib.suppress(psutil.Error):
                        child = psutil.Process(pid)
                        if child.create_time() >= born:  # daha eskiyse üst sürecin numarası yeniden kullanılmıştır
                            found.append(child)
                            stack.append(pid)
            out[root] = found
        except (psutil.Error, OSError, ValueError):
            continue
    return out


class ProcessTrees:
    """Terminallerin süreç ağaçları: süreç → terminal ve terminalde çalışan ajan."""

    def __init__(self) -> None:
        self._kinds: dict[tuple[int, float], str | None] = {}
        self._resumed: dict[tuple[int, float], str | None] = {}
        #: Son taramada terminallerde çalışan, sürdürülen oturumlar: (süreç, oturum, başlangıç ms)
        self.resumed: list[tuple[int, str, int]] = []
        #: Son taramada terminalde görülen ajan sürecinin başlangıcı (ms)
        self.started: dict[str, int] = {}

    def _kind(self, proc: psutil.Process) -> str | None:
        name = proc.name()
        if (base := name.lower().removesuffix(".exe")) not in _HOSTS:
            return agent_of(base)
        key = (proc.pid, proc.create_time())
        if key not in self._kinds:
            if len(self._kinds) > 512:
                self._kinds.clear()
            self._kinds[key] = agent_of(base, proc.cmdline())
        return self._kinds[key]

    def _note_resumed(self, proc: psutil.Process) -> None:
        key = (proc.pid, proc.create_time())
        if key not in self._resumed:
            if len(self._resumed) > 512:
                self._resumed.clear()
            self._resumed[key] = resumed_session(proc.cmdline())
        if sid := self._resumed[key]:
            self.resumed.append((proc.pid, sid, int(key[1] * 1000)))

    def scan(self, roots: dict[str, int]) -> tuple[dict[int, str], dict[str, str | None]]:
        pids: dict[int, str] = {}
        agents: dict[str, str | None] = {}
        self.resumed = []
        self.started = {}
        trees = _descendants(roots.values())
        for tid, root in roots.items():
            agents[tid] = None
            for proc in trees.get(root, ()):
                pids.setdefault(proc.pid, tid)
                if agents[tid] is None:
                    with contextlib.suppress(psutil.Error, OSError):
                        agents[tid] = self._kind(proc)
                        if agents[tid] is not None:
                            self.started[tid] = int(proc.create_time() * 1000)
                        if agents[tid] == "claude":
                            self._note_resumed(proc)
        return pids, agents
