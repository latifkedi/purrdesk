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


class ProcessTrees:
    """Terminallerin süreç ağaçları: süreç → terminal ve terminalde çalışan ajan."""

    def __init__(self) -> None:
        self._kinds: dict[tuple[int, float], str | None] = {}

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

    def scan(self, roots: dict[str, int]) -> tuple[dict[int, str], dict[str, str | None]]:
        pids: dict[int, str] = {}
        agents: dict[str, str | None] = {}
        for tid, root in roots.items():
            agents[tid] = None
            try:
                top = psutil.Process(root)
                procs = [top, *top.children(recursive=True)]
            except (psutil.Error, OSError, ValueError):
                continue
            for proc in procs:
                pids.setdefault(proc.pid, tid)
                if agents[tid] is None:
                    with contextlib.suppress(psutil.Error, OSError):
                        agents[tid] = self._kind(proc)
        return pids, agents
