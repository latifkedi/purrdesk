"""Ortak yol yardımcıları: symlink/junction çözümleme ve kapsam denetimi."""

import os
from pathlib import Path


def real_path(path: Path | str) -> str:
    """Sembolik bağ / junction, `..` ve büyük-küçük harf farkı çözülmüş karşılaştırma anahtarı."""
    return os.path.normcase(os.path.realpath(path))


def under(path: Path | str, root: Path | str) -> bool:
    """Çözümlenmiş yol, çözümlenmiş kökün kendisi ya da altında mı."""
    real, base = real_path(path), real_path(root)
    return real == base or real.startswith(base.rstrip("\\/") + os.sep)
