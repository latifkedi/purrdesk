"""v0.4 P2: Yerel CLI yetenek algılama ve soyut rol orkestrasyon haritası ("Algıla + Yapılandır").

Yalnız `PATH` ve bilinen kurulum konumlarını kontrol eder; API anahtarı, kimlik dosyası, `.env` veya sır
ASLA okumaz ve `data/kurulum/capabilities.json` dosyasına yazmaz.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import detect as det

SCHEMA_VERSION = 1
CAPABILITIES_REL = Path("kurulum") / "capabilities.json"

AI_CLI_TOOLS: tuple[str, ...] = ("claude", "codex", "agy", "gemini")
LOCAL_LLM_TOOLS: tuple[str, ...] = ("ollama",)
VCS_TOOLS: tuple[str, ...] = ("git", "gh")
ALL_TOOLS: tuple[str, ...] = (*AI_CLI_TOOLS, *LOCAL_LLM_TOOLS, *VCS_TOOLS)

ABSTRACT_ROLES: tuple[str, ...] = ("scout", "builder", "architect", "reviewer", "bulk-e0")

# Çoklu araç ortamında her soyut rol için tercih sırası (model adı değil, yerel CLI aracı)
_ROLE_PREFS: dict[str, tuple[str, ...]] = {
    "builder": ("claude", "codex", "agy", "gemini", "ollama"),
    "architect": ("claude", "agy", "codex", "gemini", "ollama"),
    "scout": ("agy", "gemini", "claude", "codex", "ollama"),
    "reviewer": ("codex", "agy", "claude", "gemini", "ollama"),
    "bulk-e0": ("ollama", "gemini", "agy", "claude", "codex"),
}

_ROLE_TIERS: dict[str, str] = {
    "scout": "fast",
    "builder": "standard",
    "architect": "deep",
    "reviewer": "deep",
    "bulk-e0": "fast",
}

OPTIONAL_CLI_SKILLS: dict[str, str] = {
    "antigravity-fleet": "agy",
    "codex-fleet": "codex",
}

DEFAULT_POLICIES: dict[str, Any] = {
    "git_policy": "local_commit_confirm_push",
    "autonomy_mode": "semi_autonomous",
    "quota_threshold_pct": 90,
    "external_ai_max_sensitivity": "E1",
}


def capabilities_file(data_dir: Path) -> Path:
    return Path(data_dir) / CAPABILITIES_REL


def _tool_kind(name: str) -> str:
    if name in AI_CLI_TOOLS:
        return "ai_cli"
    if name in LOCAL_LLM_TOOLS:
        return "local_llm"
    return "vcs"


def _known_candidates(target: str) -> list[Path]:
    """Bilinen güvenli ikili yolları (yalnız çalıştırılabilir dosya varlığı; sır dosyası yok)."""
    if target in ("claude", "agy", "codex", "gemini"):
        return det.candidates(target)
    found = shutil.which(target)
    out = [Path(found)] if found else []
    local = Path(v) if (v := os.environ.get("LOCALAPPDATA")) else None
    pf = [Path(v) for k in ("ProgramFiles", "ProgramFiles(x86)") if (v := os.environ.get(k))]
    known: list[Path | None] = []
    if target == "ollama":
        known = [local and local / "Programs" / "Ollama" / "ollama.exe"]
    elif target == "git":
        known = [root / "Git" / "cmd" / "git.exe" for root in pf]
    elif target == "gh":
        known = [root / "GitHub CLI" / "gh.exe" for root in pf]
    for path in known:
        if path and path.is_file() and path not in out:
            out.append(path)
    return out


def detect_tool(
    target: str,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    version_fn: Callable[[Path], str | None] = det.run_version,
) -> dict[str, Any]:
    """Tek CLI aracını algılar (`{installed, version, path, kind}`). Hata veya eksik araçta çökmez."""
    if target not in ALL_TOOLS:
        raise ValueError(f"Desteklenmeyen araç: {target!r}")
    if which_fn is not None:
        raw = which_fn(target)
        paths = [Path(raw)] if raw else []
    else:
        paths = _known_candidates(target)
    for path in paths:
        version = version_fn(path)
        if version is not None:
            return {
                "installed": True,
                "version": version,
                "path": str(path),
                "kind": _tool_kind(target),
            }
    if paths:
        # Çalıştırılabilir bulundu ama `--version` ayrıştırılamadı (ör. sürüm bayrağı farklı); yine kurulu say.
        return {
            "installed": True,
            "version": None,
            "path": str(paths[0]),
            "kind": _tool_kind(target),
        }
    return {
        "installed": False,
        "version": None,
        "path": None,
        "kind": _tool_kind(target),
    }


def build_role_map(tools: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], str, bool]:
    """5 soyut rolü algılanan araçlara eşler. Dönüş: (roles, mode['none'|'single'|'multi'], degraded)."""
    available = [t for t in (*AI_CLI_TOOLS, *LOCAL_LLM_TOOLS) if bool((tools.get(t) or {}).get("installed"))]
    if not available:
        roles = {
            role: {
                "tool": None,
                "tier": "manual",
                "available": False,
                "fallback": True,
                **({"max_sensitivity": "E1"} if role == "bulk-e0" else {}),
            }
            for role in ABSTRACT_ROLES
        }
        return roles, "none", True

    if len(available) == 1:
        sole = available[0]
        roles = {}
        for role in ABSTRACT_ROLES:
            entry: dict[str, Any] = {
                "tool": sole,
                "tier": _ROLE_TIERS[role],
                "available": True,
                "fallback": True,
            }
            if role == "reviewer":
                entry["independent_reviewer"] = False
            if role == "bulk-e0":
                entry["max_sensitivity"] = "E1"
            roles[role] = entry
        return roles, "single", True

    avail_set = set(available)
    roles = {}
    builder_tool = next(t for t in _ROLE_PREFS["builder"] if t in avail_set)
    for role in ABSTRACT_ROLES:
        prefs = _ROLE_PREFS[role]
        if role == "reviewer":
            # Bağımsız denetçi: mümkünse builder'dan farklı bir kurulu araç seç.
            chosen = next((t for t in prefs if t in avail_set and t != builder_tool), builder_tool)
            roles[role] = {
                "tool": chosen,
                "tier": _ROLE_TIERS[role],
                "available": True,
                "fallback": chosen == builder_tool,
                "independent_reviewer": chosen != builder_tool,
            }
        else:
            chosen = next(t for t in prefs if t in avail_set)
            entry = {
                "tool": chosen,
                "tier": _ROLE_TIERS[role],
                "available": True,
                "fallback": False,
            }
            if role == "bulk-e0":
                entry["max_sensitivity"] = "E1"
            roles[role] = entry
    return roles, "multi", False


def recommend_optional_skills(tools: dict[str, dict[str, Any]]) -> list[str]:
    """Kurulu CLI araçlarına göre önerilen opsiyonel skill adları (otomatik indirme yok)."""
    return sorted(
        skill
        for skill, req_tool in OPTIONAL_CLI_SKILLS.items()
        if bool((tools.get(req_tool) or {}).get("installed"))
    )


def detect_capabilities(
    *,
    which_fn: Callable[[str], str | None] | None = None,
    version_fn: Callable[[Path], str | None] = det.run_version,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Tüm desteklenen CLI araçlarını algılar ve `capabilities.json` yapısını üretir (sır içermez)."""
    # saha(d): araçlar paralel; toplam bekleme en yavaş araç kadar (7 x zaman aşımı değil)
    with ThreadPoolExecutor(max_workers=len(ALL_TOOLS)) as pool:
        found = list(pool.map(lambda name: detect_tool(name, which_fn=which_fn, version_fn=version_fn), ALL_TOOLS))
    tools = dict(zip(ALL_TOOLS, found, strict=True))
    roles, mode, degraded = build_role_map(tools)
    installed_ai = [t for t in AI_CLI_TOOLS if tools[t]["installed"]]
    installed_all = [t for t in ALL_TOOLS if tools[t]["installed"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "detected_at": now_iso or datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": mode,
        "degraded": degraded,
        "installed_tools": installed_all,
        "installed_ai_clis": installed_ai,
        "tools": tools,
        "roles": roles,
        "recommended_optional_skills": recommend_optional_skills(tools),
        "policies": dict(DEFAULT_POLICIES),
    }


def write_capabilities(data_dir: Path, payload: dict[str, Any]) -> Path:
    """`data/kurulum/capabilities.json` dosyasını atomik (tmp + fsync + os.replace) yazar."""
    dest = capabilities_file(data_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="capabilities.", suffix=".tmp", dir=dest.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, dest)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
    return dest


def read_capabilities(data_dir: Path) -> dict[str, Any] | None:
    """Kayıtlı `capabilities.json` dosyasını okur; yoksa veya bozuksa None döner."""
    path = capabilities_file(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None
    return data


def refresh_capabilities(
    data_dir: Path,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    version_fn: Callable[[Path], str | None] = det.run_version,
) -> dict[str, Any]:
    """Araçları algılar, `data/kurulum/capabilities.json` içine atomik yazar ve döner."""
    payload = detect_capabilities(which_fn=which_fn, version_fn=version_fn)
    write_capabilities(data_dir, payload)
    return payload
