"""Rutin güvenliği (FAIL-CLOSED): çalışma dizini, komut/argüman ve çıktı maskeleme.

- Çalışma dizini: `ozel/` ve `.depolar/` bileşenleri NFKC + Cf/Mn temizliği + `ö→o` katlamasıyla,
  ham yol, long_path ve realpath üzerinde aranır; mevcut her ata bileşende junction/symlink/reparse
  reddedilir. UNC/uzatılmış yollar, ADS ve denetim karakterleri reddedilir.
- Komut rutinleri kabuk yok (shell=False) ve argv listesiyle çalışır. Kabuk yorumlayıcıları ile
  `.cmd/.bat/.ps1/.vbs/...` sarmalayıcıları reddedilir; komut adında kabuk meta karakteri olamaz.
- Ajan rutinleri yalnız masa.toml profilindeki güvenilir komutu kullanır; istem `MASA_FIRST_PROMPT`
  ortam değişkeniyle geçer ve bayrak enjeksiyonuna karşı denetlenir.
- Çıktı özeti/hata metni her zaman `loglama.maskele` ile maskelenir (token, parola, `ozel/` yolu, e-posta).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

from .. import loglama
from ..vault.fs_safety import is_reparse_or_link, long_path
from ..ws_control import ControlError

CLOSED_DIRS = frozenset({"ozel", ".depolar"})
_SHELL_NAMES = frozenset({
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "bash", "bash.exe", "sh", "sh.exe",
    "wsl", "wsl.exe", "wscript", "wscript.exe", "cscript", "cscript.exe", "mshta", "mshta.exe",
})
_FORBIDDEN_SUFFIXES = frozenset({".cmd", ".bat", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".lnk", ".scr"})
_META_RE = re.compile(r'[\x00-\x1f\x7f&|<>^;`$()\'"%!]')
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x1bc")
MAX_OUTPUT_SUMMARY = 1200


def _strip_marks(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if unicodedata.category(c) != "Mn")


def fold_component(part: str) -> str:
    """Yol bileşeni katlaması: NFKC, Cf/Mn silme, `ö→o` (ve diğer Türkçe harfler), küçük harf, sondaki nokta/boşluk."""
    text = unicodedata.normalize("NFKC", part)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cf", "Mn"))
    text = text.replace("ö", "o").replace("Ö", "o").replace("İ", "i").replace("ı", "i").casefold()
    text = _strip_marks(text)
    return text.strip().rstrip(". ")


def _closed_component(part: str) -> bool:
    folded = fold_component(part)
    if not folded:
        return False
    if folded in CLOSED_DIRS:
        return True
    # Windows'ta `ozel`, `ozel.`, `.ozel`, `..depolar` gibi varyantlar da aynı klasöre çözülebilir: muhafazakâr ele.
    stripped = folded.lstrip(".")
    return stripped in ("ozel", "depolar")


def _raw_components(text: str) -> list[str]:
    out: list[str] = []
    for i, part in enumerate(re.split(r"[\\/]", text)):
        if not part:
            continue
        if i == 0 and re.fullmatch(r"[A-Za-z]:", part):
            continue
        out.append(part)
    return out


def _network_path(raw: str) -> bool:
    return "\x00" in raw or raw.strip().replace("/", "\\").startswith("\\\\")


def _path_texts(raw: str) -> list[str]:
    texts = [raw]
    try:
        lp = str(long_path(Path(raw)))
        if lp != raw:
            texts.append(lp)
    except (OSError, ValueError):
        pass
    try:
        real = os.path.realpath(raw)
        if real != raw:
            texts.append(real)
    except (OSError, ValueError):
        pass
    return texts


def is_closed_path(raw: str) -> bool:
    """Ham/long_path/realpath metinlerinden biri `ozel`/`.depolar` bileşeni içeriyor ya da UNC/ADS/denetimli mi?"""
    if not isinstance(raw, str) or not raw.strip() or _network_path(raw):
        return True
    for text in _path_texts(raw):
        for part in _raw_components(text):
            if ":" in part or any(ord(c) < 32 or ord(c) == 127 for c in part):
                return True
            if _closed_component(part):
                return True
    return False


def _check_reparse_ancestors(path: Path) -> None:
    cur = path
    while True:
        if os.path.lexists(cur) and is_reparse_or_link(cur):
            raise ControlError("forbidden_cwd", "çalışma dizini veya üst klasörü bağlantı/junction olamaz")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def validate_cwd(cwd: str | None, cfg: Any) -> Path:
    """Çalışma dizinini fail-closed doğrular; çözümlenmiş mutlak Path döner. Boşsa depo kökü."""
    root = Path(cfg.root)
    raw = (cwd or "").strip()
    if raw == "":
        raw = str(root)
    if not isinstance(raw, str) or _network_path(raw):
        raise ControlError("forbidden_cwd", "çalışma dizini geçersiz (UNC/uzatılmış yol reddedildi)")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ControlError("forbidden_cwd", "çalışma dizini denetim karakteri içeriyor")
    for part in _raw_components(raw):
        if ":" in part:
            raise ControlError("forbidden_cwd", "çalışma dizini iki nokta/ADS içeriyor")
        if part in (".", ".."):
            raise ControlError("forbidden_cwd", "çalışma dizini üst dizin (..) bileşeni içeremez")
    if is_closed_path(raw):
        raise ControlError("forbidden_cwd", "ozel/ ve .depolar/ altında rutin çalıştırılamaz")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        _check_reparse_ancestors(candidate)
        resolved = candidate.resolve(strict=True)
    except ControlError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise ControlError("forbidden_cwd", "çalışma dizini bulunamadı ya da açılamadı") from None
    if is_closed_path(str(candidate)) or is_closed_path(str(resolved)) or is_closed_path(str(long_path(resolved))):
        raise ControlError("forbidden_cwd", "ozel/ ve .depolar/ altında rutin çalıştırılamaz")
    try:
        _check_reparse_ancestors(resolved)
    except ControlError:
        raise
    if not resolved.is_dir():
        raise ControlError("forbidden_cwd", "çalışma dizini bir klasör değil")
    return resolved


def _check_arg_text(value: Any, what: str, *, max_len: int = 4000) -> str:
    if not isinstance(value, str):
        raise ControlError("bad_request", f"{what} metin olmalı")
    if len(value) > max_len:
        raise ControlError("bad_request", f"{what} en çok {max_len} karakter")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ControlError("bad_request", f"{what} kontrol karakteri içeriyor")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ControlError("bad_request", f"{what} geçersiz karakter içeriyor") from None
    return value


def _forbidden_executable(name: str) -> bool:
    base = Path(name.strip().strip('"')).name.lower()
    if base in _SHELL_NAMES:
        return True
    return Path(base).suffix.lower() in _FORBIDDEN_SUFFIXES


def validate_command(command: Any, args: list[Any] | None) -> tuple[str, list[str]]:
    """Komut rutini argv doğrulaması: kabuk/`.cmd` sarmalayıcı yok, meta karakter yok, argümanlar düz metin."""
    if not isinstance(command, str) or not command.strip():
        raise ControlError("bad_request", "komut boş olamaz")
    cmd = command.strip()
    if len(cmd) > 1000:
        raise ControlError("bad_request", "komut çok uzun")
    if cmd.startswith("-") or _META_RE.search(cmd):
        raise ControlError("bad_request", "komut adı kabuk meta karakteri içeremez")
    if _forbidden_executable(cmd):
        raise ControlError("bad_request", "kabuk yorumlayıcıları ve .cmd/.bat/.ps1 sarmalayıcıları komut rutininde kullanılamaz")
    if any(sep in cmd for sep in ("/", "\\")) or ":" in cmd:
        p = Path(cmd)
        if not p.is_absolute():
            raise ControlError("bad_request", "göreli komut yolu kullanılamaz; tam yol ya da PATH'teki adı verin")
        if any(ord(c) < 32 for c in str(p)):
            raise ControlError("bad_request", "komut yolu geçersiz")
        if _forbidden_executable(str(p)):
            raise ControlError("bad_request", "kabuk yorumlayıcıları ve .cmd/.bat/.ps1 sarmalayıcıları kullanılamaz")
        try:
            if not p.is_file():
                raise ControlError("bad_request", "komut dosyası bulunamadı")
        except OSError:
            raise ControlError("bad_request", "komut dosyası bulunamadı") from None
        resolved = str(p.resolve())
    else:
        found = shutil.which(cmd)
        if not found:
            raise ControlError("bad_request", "komut PATH'te bulunamadı")
        if _forbidden_executable(found):
            raise ControlError("bad_request", "kabuk yorumlayıcıları ve .cmd/.bat/.ps1 sarmalayıcıları kullanılamaz")
        resolved = str(Path(found).resolve())
    if os.name == "nt":
        suffix = Path(resolved).suffix.lower()
        if suffix not in ("", ".exe"):
            raise ControlError("bad_request", "Windows'ta komut rutini yalnız .exe çalıştırabilir")
    if _forbidden_executable(resolved):
        raise ControlError("bad_request", "kabuk yorumlayıcıları ve sarmalayıcılar kullanılamaz")
    clean_args: list[str] = []
    if args is not None:
        if not isinstance(args, list) or len(args) > 64:
            raise ControlError("bad_request", "argümanlar en çok 64 öğeli liste olmalı")
        clean_args = [_check_arg_text(a, "argüman") for a in args]
    return resolved, clean_args


# Oturum kimliği önceden verilir: çalışma bitince aynı oturum terminalde sürdürülebilsin.
HEADLESS = "-p --session-id $env:MASA_SESSION_ID"


def _takes_prompt(spec: dict[str, Any]) -> bool:
    args = spec.get("args")
    return isinstance(args, list) and any("MASA_FIRST_PROMPT" in str(a) for a in args)


def validate_agent(profile: Any, prompt: Any, cfg: Any) -> tuple[str, list[str], dict[str, str]]:
    """Ajan rutini: profil masa.toml'da olmalı, istem MASA_FIRST_PROMPT ile güvenle taşınır."""
    if not isinstance(profile, str) or not profile.strip():
        raise ControlError("bad_request", "ajan rutini için profil gerekli")
    profiles = getattr(cfg, "profiles", {}) or {}
    spec = profiles.get(profile)
    if not isinstance(spec, dict):
        raise ControlError("forbidden_profile", "profil izinli değil")
    command = spec.get("command")
    args = spec.get("args", [])
    if not isinstance(command, str) or not command.strip() or not isinstance(args, list):
        raise ControlError("forbidden_profile", "profil tanımı geçersiz")
    cmd = str(command).strip()
    if _META_RE.search(cmd) or any(not isinstance(a, str) or any(ord(c) < 32 or ord(c) == 127 for c in a) for a in args):
        raise ControlError("forbidden_profile", "profil komutu geçersiz")
    # Yalnız `claude` açan kabuk profili istemi almaz: rutin boş çalışıp "başarılı" görünürdü.
    if Path(cmd).name.lower() in _SHELL_NAMES and not _takes_prompt(spec):
        start = profiles.get(f"{profile}-ilk")
        if not isinstance(start, dict) or not _takes_prompt(start):
            raise ControlError("bad_request", "bu profil rutinde kullanılamaz: istemi ajana iletmiyor")
        return validate_agent(f"{profile}-ilk", prompt, cfg)
    if not isinstance(prompt, str) or not prompt.strip():
        raise ControlError("bad_request", "ajan rutini için istem (prompt) gerekli")
    if len(prompt.encode("utf-8")) > 16_000:
        raise ControlError("bad_request", "istem en çok 16000 UTF-8 bayt olabilir")
    if prompt.startswith("-"):
        raise ControlError("bad_request", "istem '-' ile başlayamaz")
    from ..templates import _check_prompt_safe  # noqa: PLC0415
    _check_prompt_safe(prompt, profile, spec)
    env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
    clean_env = {str(k): str(v) for k, v in env.items() if isinstance(k, str) and isinstance(v, (str, int, float))}
    # Penceresiz çalışır: `-p` ile Claude yanıtı yazıp çıkar, soru sormaz (soracağı işi yapmaz).
    return cmd, [str(a).replace("& $cl.Source ", f"& $cl.Source {HEADLESS} ") for a in args], clean_env


def mask_output(text: str | None, cfg: Any = None, limit: int = MAX_OUTPUT_SUMMARY) -> str:
    """Çıktıyı ANSI/kontrol karakterlerinden arındırır, sırları ve özel yolları maskeler, kuyruğu kısaltır."""
    if not text:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    raw = _ANSI_RE.sub("", str(text))
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = _CTRL_RE.sub("", raw)
    vault_root = getattr(cfg, "vault_root", None) if cfg is not None else None
    try:
        masked = loglama.maskele(raw, vault_root=vault_root)
    except Exception:  # maskeleme hatası çıktı sızdırmasın (fail-closed)
        masked = "[çıktı maskelenemedi]"
    masked = masked.strip()
    if len(masked) > limit:
        masked = masked[-limit:].lstrip()
    return masked


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Alt sürece geçen ortam: token/MASA_* yok; yalnız çalışma için güvenli değişkenler."""
    safe = (
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "LOCALAPPDATA",
        "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE",
        "LANG", "LC_ALL", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "USERNAME", "CLAUDE_CODE_GIT_BASH_PATH",
    )
    env = {k: os.environ[k] for k in safe if k in os.environ}
    for k, v in (extra or {}).items():
        upper = k.upper()
        if upper.startswith("MASA_") or upper in ("MASA_TOKEN", "MASA_HOOK_URL") or upper.endswith("_TOKEN"):
            continue
        env[k] = v
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    return env


def spawn_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0
