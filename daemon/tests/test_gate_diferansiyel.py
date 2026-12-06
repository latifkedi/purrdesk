"""Paket E: gate.py düz cephe; eski tek parça gate (9925754) ile yeni gate arasında diferansiyel test.

E4/ozel kapısı fail-closed kalmalı: rastgele frontmatter ve yollar için iki sürüm aynı sonucu vermeli.
"""

from __future__ import annotations

import importlib.util
import random
import sys
from pathlib import Path

import pytest

from masa_daemon.vault import gate

_LEGACY_PATH = Path(__file__).parent / "fixtures" / "gate_legacy_9925754.py"


@pytest.fixture(scope="module")
def legacy():
    spec = importlib.util.spec_from_file_location("gate_legacy_9925754", _LEGACY_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.modules.pop(spec.name, None)


_SENS = ["E0", "E1", "E2", "E3", "E4", "e4", "Ｅ４", "E​4", "'E4'", '"E4"', "[E4]", "!!str E4", "&a E4", "*a", "E4 # c", ""]
_KEYS = ["sensitivity", "Sensitivity", "sensitivity\t", "sensitiv​ity", "ｓensitivity", "type", "id", "klasör", "folder", "title"]
_BOMS = [b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\xef\xbb\xbf"]
_NLS = [b"\n", b"\r\n", b"\r"]


def _frontmatter(rng: random.Random) -> bytes:
    nl = rng.choice(_NLS)
    lines = []
    for _ in range(rng.randint(0, 5)):
        k = rng.choice(_KEYS)
        v = rng.choice(_SENS) if rng.random() < 0.6 else rng.choice(["proje", "a1", "[x, y]", "ozel/x", "|\n  E4", "{a: 1}"])
        sep = rng.choice([": ", ":\t", ":", " : "])
        lines.append(f"{k}{sep}{v}")
    if rng.random() < 0.2:
        lines.append(rng.choice(lines) if lines else "sensitivity: E4")
    fence = rng.choice([b"---", b"---", b"--- ", b"+++", b"----"])
    body = nl.join(l.encode("utf-8") for l in lines)
    tail = rng.choice([fence, b"---", b"..."])
    return rng.choice(_BOMS) + fence + nl + body + nl + tail + nl + b"govde" + nl


_PARTS = ["ozel", "OZEL", "Ozel", "ozel::$DATA", "OZEL~1", "ｏｚｅｌ", "oz​el", "ozel.", "ozel ", ".depolar", ".DEPOLAR", ".depolar.", "projeler", "Masa", "..", ".", "a b", "x"]


def _rel_path(rng: random.Random) -> str:
    sep = rng.choice(["/", "\\"])
    return sep.join(rng.choice(_PARTS) for _ in range(rng.randint(1, 4)))


def test_gate_diferansiyel_frontmatter_eski_yeni_ayni(legacy):
    rng = random.Random(20261125)
    hidden = 0
    for _ in range(1500):
        raw = _frontmatter(rng)
        old = legacy.evaluate_bytes(raw)
        new = gate.evaluate_bytes(raw)
        assert (new.visible, new.reason, new.fields, new.card_id, new.all_ids, new.yaml_ok, new.all_folders) == (
            old.visible, old.reason, old.fields, old.card_id, old.all_ids, old.yaml_ok, old.all_folders), raw
        hidden += not new.visible
    assert hidden > 100


def test_gate_diferansiyel_e4_elle_varyantlar_fail_closed(legacy):
    for sens in _SENS:
        if "E4" not in sens.upper().replace("Ｅ４", "E4") and "​" not in sens:
            continue
        raw = f"---\nsensitivity: {sens}\n---\n".encode()
        old, new = legacy.evaluate_bytes(raw), gate.evaluate_bytes(raw)
        assert old.visible == new.visible and old.reason == new.reason, sens


def test_gate_diferansiyel_yol_kapisi_eski_yeni_ayni(legacy, tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "projeler" / "Masa").mkdir(parents=True)
    (vault / "ozel").mkdir()
    rng = random.Random(20261126)
    closed = 0
    for _ in range(1200):
        p = vault / _rel_path(rng)
        old_c, new_c = legacy.is_closed(vault, p), gate.is_closed(vault, p)
        assert old_c == new_c, p
        assert legacy.vault_forbidden(p, vault) == gate.vault_forbidden(p, vault), p
        closed += new_c
    assert closed > 100
    for fixed in (vault / "ozel" / "a.md", vault / ".depolar" / "x", vault / "OZEL" / "y.md", vault / "ozel::$DATA"):
        assert gate.is_closed(vault, fixed) is True
