"""U3 setup testleri ortak yardımcıları (conftest adı çakışmasını önlemek için ayrı modül)."""

from __future__ import annotations

import hashlib
from pathlib import Path


def snapshot_sha256(root: Path) -> dict[str, str]:
    """Dizin altındaki tüm dosyaların göreli POSIX yol -> SHA-256 eşlemesi."""
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out
