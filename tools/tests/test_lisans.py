"""LICENSE / TRADEMARKS.md bütünlüğü: yayın kapısı yalnız bilinen LICENSE metnine telif adı izni verir."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import yayin_hazirla  # noqa: E402


def test_license_sha_sabiti_koktaki_dosyayla_eslesir_ve_saf_mit():
    ham = (ROOT / "LICENSE").read_bytes().replace(bytes([13, 10]), bytes([10]))
    assert hashlib.sha256(ham).hexdigest() == yayin_hazirla.LICENSE_SHA256
    metin = ham.decode("utf-8")
    assert metin.startswith("MIT License\n\nCopyright (c) 2026 ")
    assert "Permission is hereby granted, free of charge" in metin


def test_trademarks_purrdesk_adi_ve_logosu_mit_disi():
    metin = (ROOT / "TRADEMARKS.md").read_text(encoding="utf-8")
    assert "The Purrdesk name and logo are not covered by the MIT License" in metin
    assert "MIT Lisansı kapsamında değildir" in metin
