"""Kurulum sonrası PATH'i kayıt defterinden (HKCU + HKLM Environment) tazeler.

Çalışan daemon eski PATH'i görür; yeni açılan terminaller `claude`/`agy`'yi bulsun diye `os.environ["PATH"]`
kayıt defterindeki girdilerle birleştirilir (var olan sıra korunur, tekrarlar atılır).
"""

import os
import sys
from collections.abc import Callable

# Ortam bloğu 32767 karakterle sınırlıdır; PATH'e bu kadarı bırakılır (diğer değişkenlere pay).
MAX_PATH_CHARS = 30000


def registry_paths() -> list[str]:
    """HKCU sonra HKLM Environment Path değerleri (ortam değişkenleri açılmış). Windows dışında boş."""
    if sys.platform != "win32":
        return []
    import winreg

    out: list[str] = []
    for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, sub) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        if isinstance(value, str):
            clean = value.replace("\x00", "")
            if clean:
                out.append(os.path.expandvars(clean))
    return out


def merge_path(current: str, extra: list[str], limit: int = MAX_PATH_CHARS) -> str:
    """`current` önce gelir; `extra` içindeki yeni girdiler sona eklenir. Sınır aşılırsa yeni girdiler eklenmez."""
    seen: set[str] = set()
    parts: list[str] = []
    for chunk in [current, *extra]:
        for item in chunk.replace("\x00", "").split(os.pathsep):
            item = item.strip().strip('"')
            key = os.path.normcase(os.path.normpath(item)) if item else ""
            if not item or key in seen:
                continue
            if sum(len(x) + 1 for x in parts) + len(item) > limit and chunk is not current:
                continue  # çok uzun PATH: mevcut girdiler asla kesilmez, yenisi sığmıyorsa atlanır
            seen.add(key)
            parts.append(item)
    return os.pathsep.join(parts)


def refresh_process_path(read: Callable[[], list[str]] = registry_paths, env: dict[str, str] | None = None) -> str:
    """İşlem ortamındaki PATH'i tazeler, yeni değeri döner."""
    target = os.environ if env is None else env
    merged = merge_path(target.get("PATH", ""), read()).replace("\x00", "")
    target["PATH"] = merged
    return merged
