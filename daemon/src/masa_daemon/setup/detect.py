"""Claude Code, Antigravity (agy), Codex ve Gemini CLI algılama: PATH + bilinen yollar, `--version` (gizli, 15 sn).

saha(d): AV taraması / ilk çalıştırma yavaşsa `--version` zaman aşımına düşebilir; dosya varsa araç "doğrulanamadı"
sayılır ("yok" değil, ama yarım kurulum da olabileceği için "kurulu" da değil: kurulum sonrası doğrulama bunu "bitti"
görmez). Zaman aşımında süreç AĞACI öldürülür (.cmd araçlarda cmd.exe -> node.exe yetim kalmaz) ve çıktı borusu en çok
birkaç saniye beklenir. Sonuçlar dosya (boyut, değişme zamanı) değişmedikçe kısa süre önbellekte tutulur: her
`setup.status` çağrısı araç başına yeniden 15 sn beklemez.
"""

import contextlib

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

CREATE_NO_WINDOW = 0x08000000
VERSION_TIMEOUT_S = 15
DRAIN_TIMEOUT_S = 2  # ağaç öldürüldükten sonra boruların kapanması için en çok bu kadar beklenir
VERSION_CACHE_S = 600  # aynı dosya için sonuç (başarı ya da zaman aşımı) en çok 10 dk önbellekte
_CACHE: dict[str, tuple[tuple[int, int], str | None, bool, float]] = {}  # yol -> (stat anahtarı, sürüm, zaman aşımı, an)
_CACHE_LOCK = threading.Lock()
TARGETS = ("claude", "agy")
WIZARD_TARGETS = ("claude", "agy", "codex", "gemini", "obsidian")  # obsidian: isteğe bağlı, ajan aracı değil
# Bundan eski Claude Code için "claude update" önerilir (yerel kurulum kendi kendini günceller; npm/winget güncellemez).
MIN_CLAUDE = (2, 0, 0)
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
MANUAL_URL = {
    "claude": "https://code.claude.com/docs/en/setup",
    "agy": "https://antigravity.google/docs/getting-started?tab=cli",
    "codex": "https://github.com/openai/codex",
    "gemini": "https://github.com/google-gemini/gemini-cli",
    "obsidian": "https://obsidian.md/download",
}


def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def candidates(target: str) -> list[Path]:
    """PATH'te bulunan, sonra bilinen yollar (var olanlar, tekrarsız)."""
    found = shutil.which(target)
    out = [Path(found)] if found else []
    home, appdata, local = _env_dir("USERPROFILE"), _env_dir("APPDATA"), _env_dir("LOCALAPPDATA")
    if target == "claude":
        known = [home and home / ".local" / "bin" / "claude.exe", appdata and appdata / "npm" / "claude.cmd"]
    elif target == "agy":
        known = [local and local / "agy" / "bin" / "agy.exe", home and home / ".local" / "bin" / "agy.exe"]
    elif target == "codex":
        known = [
            appdata and appdata / "npm" / "codex.cmd",
            appdata and appdata / "npm" / "codex.exe",
            home and home / ".local" / "bin" / "codex.exe",
        ]
    elif target == "gemini":
        known = [
            appdata and appdata / "npm" / "gemini.cmd",
            appdata and appdata / "npm" / "gemini.exe",
            home and home / ".local" / "bin" / "gemini.exe",
        ]
    else:
        known = []
    for path in known:
        if path and path.is_file() and path not in out:
            out.append(path)
    return out


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = VERSION_RE.search(text)
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def _stat_key(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def _cached(path: Path, key: tuple[int, int] | None) -> tuple[str | None, bool] | None:
    if key is None:
        return None
    with _CACHE_LOCK:
        hit = _CACHE.get(str(path))
    if hit is None or hit[0] != key or time.monotonic() - hit[3] > VERSION_CACHE_S:
        return None
    return hit[1], hit[2]


def clear_version_cache() -> None:
    """Kurulum/güncelleme sonrası doğrulama taze sürümü görsün."""
    with _CACHE_LOCK:
        _CACHE.clear()


def version_timed_out(path: Path) -> bool:
    """Son `--version` denemesi zaman aşımına mı uğradı (dosya o zamandan beri değişmediyse)."""
    hit = _cached(path, _stat_key(path))
    return bool(hit and hit[1])


def kill_tree(proc: subprocess.Popen) -> None:
    """Süreci ve bütün alt süreçlerini öldürür. `.cmd` araçlarda zaman aşımında yalnız cmd.exe ölürse asıl iş yapan
    node.exe yetim kalır ve çıktı borusunu açık tutar (communicate süresiz bekler)."""
    try:
        parent = psutil.Process(proc.pid)
        victims = [*parent.children(recursive=True), parent]
    except psutil.Error:
        victims = []
    for v in victims:
        with contextlib.suppress(psutil.Error):
            v.kill()
    with contextlib.suppress(OSError):
        proc.kill()


def _reap(proc: subprocess.Popen) -> None:
    """Öldürülen sürecin çıkışını en çok DRAIN_TIMEOUT_S bekler (süreç tanıtıcısı kapanır, zombi/sızıntı kalmaz).
    Borular burada kapatılmaz: Popen okuyucu iş parçacıkları onları okurken kapatmak kilitlenebilir; torun ölünce
    EOF ile kendileri biter (daemon iş parçacıkları, süreci bekletmez)."""
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        proc.wait(timeout=DRAIN_TIMEOUT_S)


def run_version(path: Path) -> str | None:
    """`<path> --version` çıktısındaki sürüm metni; çalışmazsa/zaman aşımında None (zaman aşımı `version_timed_out`)."""
    key = _stat_key(path)
    hit = _cached(path, key)
    if hit is not None:
        return hit[0]
    argv = [str(path), "--version"]
    if path.suffix.lower() in (".cmd", ".bat"):
        argv = ["cmd.exe", "/d", "/c", *argv]
    timed_out = False
    version: str | None = None
    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
            encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    try:
        out, _ = proc.communicate(timeout=VERSION_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        # Ağaç öldürülemediyse (erişim reddi) torun boruyu tutar: süresiz beklenmez, okuyucular bırakılır.
        with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
            proc.communicate(timeout=DRAIN_TIMEOUT_S)
        _reap(proc)
    except (OSError, ValueError, subprocess.SubprocessError):
        kill_tree(proc)
        _reap(proc)
        return None
    else:
        ver = parse_version(out or "")
        version = ".".join(map(str, ver)) if proc.returncode == 0 and ver else None
        if version is None:
            return None  # çalışmayan/bozuk çıktı önbelleğe girmez: sonraki denemede yine bakılır
    if key is not None:
        with _CACHE_LOCK:
            _CACHE[str(path)] = (key, version, timed_out, time.monotonic())
    return version


def detect_obsidian() -> dict[str, str | None]:
    """Obsidian masaüstü uygulaması: `obsidian://` protokolü kayıtlıysa (HKCR, obsidian anahtarı) ya da bilinen exe varsa kurulu."""
    local = _env_dir("LOCALAPPDATA")
    exe = local and local / "Programs" / "Obsidian" / "Obsidian.exe"
    if exe and exe.is_file():
        return {"state": "kurulu", "version": None, "path": str(exe)}
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "obsidian"):
                return {"state": "kurulu", "version": None, "path": None}
        except OSError:
            pass
    return {"state": "yok", "version": None, "path": None}


def detect(target: str) -> dict[str, str | None]:
    """{state: yok|kurulu|eski|dogrulanamadi, version, path}"""
    if target == "obsidian":
        return detect_obsidian()
    try:  # Masa dışında sonradan kurulan araç (bayat PATH) da bulunsun
        from .pathenv import refresh_process_path
        refresh_process_path()
    except Exception:  # noqa: BLE001 - kayıt defteri okunamazsa eski PATH ile sürer
        pass
    slow: Path | None = None
    for path in candidates(target):
        version = run_version(path)
        if version is None:
            if slow is None and path.is_file() and version_timed_out(path):
                slow = path
            continue
        old = target == "claude" and (parse_version(version) or MIN_CLAUDE) < MIN_CLAUDE
        return {"state": "eski" if old else "kurulu", "version": version, "path": str(path)}
    if slow is not None:  # dosya var ama `--version` yanıt vermedi: "yok" değil, yarım kurulum olabileceği için "kurulu" da değil
        return {"state": "dogrulanamadi", "version": None, "path": str(slow)}
    return {"state": "yok", "version": None, "path": None}


def git_for_windows() -> bool:
    if shutil.which("git"):
        return True
    return any((Path(root) / "Git" / "cmd" / "git.exe").is_file()
               for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if root)
