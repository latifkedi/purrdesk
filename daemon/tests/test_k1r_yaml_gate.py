"""K1R gerçek YAML E4 kapısı (vault/gate.py): Denetim 5'in 7 bulgusu, 7 kapı kuralı,
PyYAML yokken fail-closed davranışı ve deterministik daemon ↔ MCP fark testi.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import random
import time
from pathlib import Path

import pytest

from masa_daemon.vault import cards, fallback_scan, fs_safety, gate, yaml_gate
from masa_daemon.vault.poller import Poller

ROOT = Path(__file__).resolve().parents[2]


class _FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_yaml_gate", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- Bulgu 1: diskte çıplak \r (evrensel satır sonu çevirisi yok) ---

@pytest.mark.parametrize("raw", [
    b"---\nsensitivity: E2\r---\rsensitivity: E4\n---\nSECRET",
    b"---\nsensitivity: E2\nnot: merhaba\r---\rsensitivity: E4\n---\nSECRET",
    b"---\r\nsensitivity: E2\r---\r\nsensitivity: E4\r\n---\r\nSECRET",
    b"---\nsensitivity: E2\r...\rsensitivity: E4\n---\nSECRET",
    b"---\rsensitivity: E2\n---\nSECRET",
    b"---\nsensitivity: E2\n---\rbody",
    "\ufeff---\rnot: :bar\rsensitivity: E\u2082\r...\r---\nsensitivity: E4\n---\nSECRET".encode("utf-8"),
])
def test_bulgu1_diskte_ciplak_cr_gizli(tmp_path: Path, raw: bytes):
    mcp = _mcp()
    p = tmp_path / "cr.md"
    p.write_bytes(raw)
    assert gate.evaluate_bytes(raw).visible is False
    assert gate.evaluate_file(p).visible is False
    assert cards.is_visible(cards.read_note(p)) is False
    assert mcp._is_e4(mcp._read_head(p)) is True


# --- Bulgu 2: NTFS junction / symlink -> ozel/ (walk_notes, Poller, MCP) ---

@pytest.mark.skipif(os.name != "nt", reason="NTFS junction yalnız Windows")
def test_bulgu2_junction_ozel_okunmadan_reddedilir(tmp_path: Path):
    import _winapi

    mcp = _mcp()
    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    (vault / "projeler").mkdir(parents=True)
    secret = vault / "ozel" / "giz.md"
    secret.write_bytes(b"---\ntype: proje\nid: symid\nsensitivity: E2\n---\nSECRET\n")
    junc = vault / "projeler" / "Junc"
    _winapi.CreateJunction(str(vault / "ozel"), str(junc))

    assert cards.is_closed(vault, junc / "giz.md") is True
    assert list(cards.walk_notes(vault)) == []
    assert list(gate.walk_projeler(vault)) == []
    pl = Poller(vault, _FakeHub())
    assert pl.projects() == []
    assert mcp._card_state(vault, "giz") != "visible"
    assert mcp._card_state(vault, "symid") != "visible"
    assert mcp._card_state(vault, "Junc") == "hidden"
    assert mcp._project_card_e4(vault, "giz") is True
    assert mcp._project_card_e4(vault, "symid") is True

    # İç junction bile (vault/projeler/IcBag -> vault/projeler/Acik) okunmadan reddedilir
    (vault / "projeler" / "Acik").mkdir()
    (vault / "projeler" / "Acik" / "Acik.md").write_bytes(b"---\ntype: proje\nid: acik\nsensitivity: E2\n---\n")
    ic = vault / "projeler" / "IcBag"
    _winapi.CreateJunction(str(vault / "projeler" / "Acik"), str(ic))
    assert cards.is_closed(vault, ic / "Acik.md") is True
    walked = list(cards.walk_notes(vault))
    assert walked == [vault / "projeler" / "Acik" / "Acik.md"]
    assert mcp._card_state(vault, "IcBag") == "hidden"


def test_bulgu2_dosya_symlink_gercek_okunmadan_reddedilir(tmp_path: Path):
    mcp = _mcp()
    vault = tmp_path / "vault"
    (vault / "ozel").mkdir(parents=True)
    (vault / "projeler" / "Sym").mkdir(parents=True)
    secret = vault / "ozel" / "giz.md"
    secret.write_bytes(b"---\ntype: proje\nid: symfile\nsensitivity: E2\n---\nSECRET\n")
    sym = vault / "projeler" / "Sym" / "Sym.md"

    try:
        os.symlink(secret, sym)
    except OSError:
        pytest.skip("dosya symlink yetkisi yok")

    assert gate.is_reparse_or_link(sym) is True
    assert cards.is_closed(vault, sym) is True
    assert list(cards.walk_notes(vault)) == []
    with pytest.raises(OSError):
        gate.read_note_bytes(sym, vault_root=vault)
    assert mcp._card_state(vault, "Sym") == "hidden"
    assert mcp._card_state(vault, "symfile") != "visible"
    assert mcp._project_card_e4(vault, "Sym") is True


def test_kural6_83_kisa_ad_ve_buyuk_kucuk_harf_yollari(tmp_path: Path):
    mcp = _mcp()
    vault = tmp_path / "Vault"
    (vault / "Ozel").mkdir(parents=True)
    (vault / "projeler" / "Acik").mkdir(parents=True)
    ozel_f = vault / "Ozel" / "sir.md"
    ozel_f.write_bytes(b"---\nsensitivity: E2\n---\nSECRET\n")
    ok_f = vault / "projeler" / "Acik" / "Acik.md"
    ok_f.write_bytes(b"---\ntype: proje\nid: acik\nsensitivity: E2\n---\n")

    assert gate.is_closed(vault, ozel_f) is True
    assert gate.is_closed(vault, vault / "OZEL" / "sir.md") is True
    assert gate.is_closed(vault, vault / "Özel" / "sir.md") is True
    assert gate.is_closed(vault, vault / "OZEL~1" / "sir.md") is True
    assert mcp._vault_forbidden(vault / "OZEL~1" / "sir.md", vault) is True
    assert gate.is_closed(vault, ok_f) is False
    if os.name == "nt":
        assert gate.is_closed(Path(str(vault).upper()), Path(str(ok_f).lower())) is False
        assert gate.is_closed(Path(str(vault).upper()), Path(str(ozel_f).lower())) is True


def test_writer_cift_bom_dosyayi_reddeder(tmp_path: Path):
    from masa_daemon.vault.writer import VaultWriter, WriteRefused

    vault = tmp_path / "v"
    pr = vault / "projeler" / "A"
    pr.mkdir(parents=True)
    (pr / "A.md").write_bytes(b"\xef\xbb\xbf\xef\xbb\xbf---\nsensitivity: E2\n---\n## \xc5\x9eu an \xc3\xa7al\xc4\xb1\xc5\x9fan\n")
    w = VaultWriter(vault)
    with pytest.raises(WriteRefused) as ei:
        w.read("projeler/A/A.md")
    assert ei.value.code == "forbidden"


# --- Bulgu 3: `...` ve sonda boşluklu `--- ` kapanış değildir ---

@pytest.mark.parametrize("raw", [
    b"---\nsensitivity: E2\n...\nsensitivity: E4\n---\nSECRET\n",
    b"---\nsensitivity: E2\n...\n---\nsensitivity: E4\n---\nSECRET\n",
    b"---\nsensitivity: E2\n--- \nsensitivity: E4\n---\nSECRET\n",
    b"---\nsensitivity: E2\n...\n# govde\n",
    b"---\nsensitivity: E2\n--- \n# govde\n",
    b"--- \nsensitivity: E2\n---\n# govde\n",
    b"---\t\nsensitivity: E2\n---\n# govde\n",
])
def test_bulgu3_nokta_ve_bosluklu_cit_gizli(tmp_path: Path, raw: bytes):
    mcp = _mcp()
    p = tmp_path / "f.md"
    p.write_bytes(raw)
    assert gate.evaluate_bytes(raw).visible is False
    assert cards.is_visible(cards.read_note(p)) is False
    assert mcp._is_e4(mcp._read_head(p)) is True


# --- Bulgu 4: 64 KB frontmatter sınırı tek yerde + >64 KB `id:` çakışması ---

def test_bulgu4_boyut_siniri_ve_66kb_id_cakismasi(tmp_path: Path):
    mcp = _mcp()
    vault = tmp_path / "vault"
    pr = vault / "projeler" / "Col"
    pr.mkdir(parents=True)

    # Açılış çiti boşluklu şişirme -> katı çit + boyut sınırı: her iki kapıda GİZLİ
    pad2k = ("---" + " " * 2000 + "\np: " + "a" * 63_800 + "\ntype: proje\nid: bsp\nsensitivity: E2\n---\n").encode()
    pad66k = ("---" + " " * 66_000 + "\ntype: proje\nid: bsp66\nsensitivity: E2\n---\n").encode()
    for i, raw in enumerate((pad2k, pad66k)):
        f = pr / f"Pad{i}.md"
        f.write_bytes(raw)
        assert cards.is_visible(cards.read_note(f)) is False
        assert cards.parse_card(f, cards.read_note(f)) is None
        assert mcp._is_e4(mcp._read_head(f)) is True
        assert mcp._card_state(vault, f"Pad{i}") == "hidden"

    # Tam sınır: <= MAX_FM_BYTES görünür, > MAX_FM_BYTES gizli
    prefix = "---\nsensitivity: E2\np: "
    suffix = "\n---\n"
    exact_len = gate.MAX_FM_BYTES - len(prefix) - len(suffix)
    ok_raw = (prefix + "a" * exact_len + suffix).encode("utf-8")
    over_raw = (prefix + "a" * (exact_len + 1) + suffix).encode("utf-8")
    assert len(ok_raw) == gate.MAX_FM_BYTES
    assert gate.evaluate_bytes(ok_raw).visible is True
    assert mcp._is_e4(ok_raw) is False
    assert gate.evaluate_bytes(over_raw).visible is False
    assert mcp._is_e4(over_raw) is True

    # 66 KB sonrası `id: colid` taşıyan E4 kartı görünür Col.md ile çakışınca hem Daemon hem MCP gizler
    (pr / "Col.md").write_bytes(b"---\ntype: proje\nid: colid\nsensitivity: E2\n---\n")
    (pr / "ColE4.md").write_bytes(("---\np: " + "x" * 66_000 + "\nid: colid\nsensitivity: E4\n---\n").encode())
    assert mcp._card_state(vault, "colid") == "hidden"
    pl = Poller(vault, _FakeHub())
    assert "colid" not in {x.id for x in pl.projects()}

    # Çıplak \r veya kapanmamış çit taşıyan gizli kart da ortak id'yi karartır
    (pr / "ColE4.md").unlink()
    (pr / "ColCR.md").write_bytes(b"---\nid: colid\r---\rsensitivity: E4\n---\n")
    assert mcp._card_state(vault, "colid") == "hidden"
    pl2 = Poller(vault, _FakeHub())
    assert "colid" not in {x.id for x in pl2.projects()}


# --- Bulgu 5: geçersiz YAML, karışık liste girintisi, Unicode sensitivity, bozuk UTF-8 ---

@pytest.mark.parametrize("raw", [
    b"---\nsensitivity: E2\na: ,foo\n---\n",
    b"---\nsensitivity: E2\na: ,\n---\n",
    b"---\nsensitivity: E2\ntags:\n  - a\n - b\n---\n",
    b"---\nsensitivity: E2\ntags:\n- a\n  - b\n---\n",
    b"---\nsensitivity: E2\ntags:\n  - a\n    - b\n---\n",
    "---\nsensitivity: E\u00b2\n---\n".encode("utf-8"),      # E²
    "---\nsensitivity: E\u2082\n---\n".encode("utf-8"),      # E₂
    "---\nsensitivity: \U0001d53c2\n---\n".encode("utf-8"),  # 𝔼2
    "---\nsensitivity: \uff25\uff12\n---\n".encode("utf-8"), # Ｅ２
    b"---\nsensitivity: E2\nnot: \xff\xfe\n---\n",           # geçersiz UTF-8
])
def test_bulgu5_gecersiz_yaml_unicode_ve_bozuk_utf8_gizli(tmp_path: Path, raw: bytes):
    mcp = _mcp()
    p = tmp_path / "b5.md"
    p.write_bytes(raw)
    assert gate.evaluate_bytes(raw).visible is False
    assert cards.is_visible(cards.read_note(p)) is False
    assert mcp._is_e4(mcp._read_head(p)) is True


# --- Bulgu 6: satır içi yorumlu `id:` daemon ↔ MCP tam eşitliği + çakışma ---

def test_bulgu6_yorumlu_id_ortak_yaml_dugumunden_gelir(tmp_path: Path):
    mcp = _mcp()
    vault = tmp_path / "vault"
    pr = vault / "projeler" / "P1"
    pr.mkdir(parents=True)
    for raw in (
        b"---\ntype: proje\nid: p1 # yorum\nsensitivity: E2\n---\n",
        b'---\ntype: proje\nid: "p1" # yorum\nsensitivity: E2\n---\n',
        b"---\ntype: proje\nid: 'p1' # yorum\nsensitivity: E2\n---\n",
    ):
        f = pr / "P1.md"
        f.write_bytes(raw)
        card = cards.parse_card(f, cards.read_note(f))
        assert card is not None and card.id == "p1"
        assert mcp._frontmatter_ids(mcp._read_head(f)) == ["p1"]
        assert mcp._card_state(vault, "p1") == "visible"

    # Aynı id'yi yorumlu taşıyan E4 kartı: hem Daemon hem MCP gizler
    (pr / "Gizli.md").write_bytes(b"---\ntype: proje\nid: p1 # yorum\nsensitivity: E4\n---\n")
    assert mcp._card_state(vault, "p1") == "hidden"
    pl = Poller(vault, _FakeHub())
    assert "p1" not in {x.id for x in pl.projects()}


# --- Bulgu 7: DoS / karmaşıklık / derinlik / düğüm sınırları ---

def test_bulgu7_dos_ve_sinirlar_hizli_ve_guvenli():
    # Tırnak fırtınası O(N^2) olmamalı
    q60 = "---\nsensitivity: E2\na: [a" + "'" * 60_000 + "]\n---\n"
    t0 = time.perf_counter()
    gate.evaluate_text(q60)
    assert time.perf_counter() - t0 < 1.0

    # Derinlik aşımı (MAX_YAML_DEPTH)
    deep_ok = "---\nsensitivity: E2\na: " + "[" * (gate.MAX_YAML_DEPTH - 2) + "1" + "]" * (gate.MAX_YAML_DEPTH - 2) + "\n---\n"
    deep_bad = "---\nsensitivity: E2\na: " + "[" * (gate.MAX_YAML_DEPTH + 1) + "1" + "]" * (gate.MAX_YAML_DEPTH + 1) + "\n---\n"
    assert gate.evaluate_text(deep_ok).visible is True
    assert gate.evaluate_text(deep_bad).visible is False
    assert gate.evaluate_text(deep_bad).reason == "too_deep"

    # 30k iç içe köşeli parantez ve derin blok listesi anında durur
    t0 = time.perf_counter()
    res = gate.evaluate_text("---\nsensitivity: E2\na: " + "[" * 30_000 + "]" * 30_000 + "\n---\n")
    assert res.visible is False and res.reason == "too_deep"
    assert time.perf_counter() - t0 < 0.5

    t0 = time.perf_counter()
    res_blk = gate.evaluate_text("---\nsensitivity: E2\na:\n  " + "- " * 5_000 + "1\n---\n")
    assert res_blk.visible is False and res_blk.reason == "too_deep"
    assert time.perf_counter() - t0 < 0.5

    # Düğüm sayısı aşımı (MAX_YAML_NODES)
    many = "---\nsensitivity: E2\n" + "".join(f"k{i}: v\n" for i in range(gate.MAX_YAML_NODES // 2 + 5)) + "---\n"
    res_many = gate.evaluate_text(many)
    assert res_many.visible is False and res_many.reason == "too_many_nodes"

    # 5 MB gövde: hızlı ve görünür
    big_body = "---\nsensitivity: E2\n---\n" + "x" * 5_000_000
    t0 = time.perf_counter()
    assert gate.evaluate_text(big_body).visible is True
    assert time.perf_counter() - t0 < 0.5


# --- Kapı kuralları 1-7: kapsamlı kontroller ---

@pytest.mark.parametrize("raw,expected_reason", [
    # Kural 1: satır sonu / denetim karakteri / çift BOM
    (b"\xef\xbb\xbf\xef\xbb\xbf---\nsensitivity: E2\n---\n", "no_open_fence"),
    (b"---\nsensitivity: E2\nnot: a\x00b\n---\n", "bad_char"),
    ("---\nsensitivity: E2\nnot: a\x85b\n---\n".encode("utf-8"), "bad_char"),
    ("---\nsensitivity: E2\nnot: a\u2028b\n---\n".encode("utf-8"), "bad_char"),
    ("---\nsensitivity: E2\nnot: a\u2029b\n---\n".encode("utf-8"), "bad_char"),
    (b"---\nsensitivity: E2\nnot: a\x0bb\n---\n", "bad_char"),
    (b"---\nsensitivity: E2\nnot: a\x0cb\n---\n", "bad_char"),
    ("---\nsensitivity: E2\nnot: a\ufffdb\n---\n".encode("utf-8"), "bad_char"),
    # Kural 3: çoklu belge / kök eşleme değil / yönerge
    (b"---\n- a\n- b\n---\n", "root_not_mapping"),
    (b"---\nscalar\n---\n", "root_not_mapping"),
    (b"---\n---\n", "empty_fm"),
    (b"---\n%YAML 1.1\n---\nsensitivity: E2\n---\n", "yaml_error"),
    # Kural 4: anchor (kullanılmasa bile), alias, merge <<, açık etiket, karmaşık anahtar, iç içe çift anahtar
    (b"---\nsensitivity: &a E2\n---\n", "anchor"),
    (b"---\nsensitivity: E2\na: &x 1\nb: *x\n---\n", "anchor"),
    (b"---\nsensitivity: E2\nb: *x\n---\n", "alias"),
    (b"---\nsensitivity: E2\n<<: {a: 1}\n---\n", "merge_key"),
    (b'---\nsensitivity: E2\n"<<": 1\n---\n', "merge_key"),
    (b"---\nsensitivity: E2\nmeta:\n  <<: {a: 1}\n---\n", "merge_key"),
    (b"---\nsensitivity: !!str E2\n---\n", "explicit_tag"),
    (b"---\nsensitivity: !ozel E2\n---\n", "explicit_tag"),
    (b"---\nsensitivity: ! E2\n---\n", "explicit_tag"),
    (b"---\nsensitivity: !<tag:yaml.org,2002:str> E2\n---\n", "explicit_tag"),
    (b"---\n!!map\nsensitivity: E2\n---\n", "explicit_tag"),
    (b"---\nsensitivity: E2\n[a, b]: 1\n---\n", "complex_key"),
    (b"---\nsensitivity: E2\n{a: 1}: 2\n---\n", "complex_key"),
    (b"---\nsensitivity: E2\n? [a]\n: 1\n---\n", "complex_key"),
    (b"---\nsensitivity: E2\nmeta:\n  x: 1\n  x: 2\n---\n", "duplicate_key"),
    (b"---\nsensitivity: E2\nmeta:\n  x: 1\n  X: 2\n---\n", "duplicate_key"),
    (b"---\nsensitivity: E2\nliste:\n  - a: 1\n    a: 2\n---\n", "duplicate_key"),
    (b"---\nsensitivity: E2\n: 1\n---\n", "yaml_error"),
    (b'---\nsensitivity: E2\n"": 1\n---\n', "empty_key"),
    (b"---\n  sensitivity: E2\n---\n", "indented_root_key"),
    # Kural 5: sensitivity ve kaçışlı E4 (değer ve anahtar)
    (b"---\nsensitivity: |\n  E2\n---\n", "bad_sensitivity_value"),
    (b"---\nsensitivity: E2\nnot: \"\\x45\\x34\"\n---\n", "e4_in_scalar"),
    (b"---\nsensitivity: E2\nnot: \"\\u00454\"\n---\n", "e4_in_scalar"),
    (b'---\nsensitivity: E2\n"\\x45\\x34": 1\n---\n', "e4_in_scalar"),
    (b"---\nsensitivity: E2\n# E4\n---\n", "e4_in_raw"),
])
def test_kapi_kurallari_ret_sebepleri(raw: bytes, expected_reason: str):
    res = gate.evaluate_bytes(raw)
    assert res.visible is False
    assert res.reason == expected_reason


def test_kural3_yalniz_compose_nesne_kurulmaz(monkeypatch):
    import yaml

    def yasak(*_a, **_k):
        raise AssertionError("load/construct çağrılamaz")

    monkeypatch.setattr(yaml, "load", yasak)
    monkeypatch.setattr(yaml, "safe_load", yasak)
    monkeypatch.setattr(yaml.SafeLoader, "construct_document", yasak)
    text = "---\ntype: proje\nid: p1\nsensitivity: e2\nguncelleme: 2026-11-23\nallow_external_ai: false\n---\n"
    res = gate.evaluate_text(text)
    assert res.visible is True
    assert res.fields["guncelleme"] == "2026-11-23"  # datetime.date değil, ham metin
    assert res.fields["allow_external_ai"] == "false"  # bool değil, ham metin


def test_kural5_mesru_sozcukler_yanlis_yakalanmaz():
    for val in ("base4", "page4", "deneme4", "1e4", "e404", "a1e4b2c", "phase40", "çe4"):
        res = gate.evaluate_text(f"---\nsensitivity: E2\nnot: {val}\n---\n")
        assert res.visible is True, f"yanlış pozitif: {val} -> {res.reason}"
    for bad in ("E4", "e4", "e4_gizli", "_e4", "e4-not", "[E4]", "Ｅ４", "E⁴", "E\u200b4"):
        res = gate.evaluate_text(f"---\nsensitivity: E2\nnot: \"{bad}\"\n---\n")
        assert res.visible is False, f"kaçtı: {bad}"


def test_kural1_400kb_sinirinda_cok_baytli_utf8_kesilmesi(tmp_path: Path):
    # Gövde 400_000 bayt sınırında 2-baytlı 'ş' karakterini tam ortadan bölerse bile meşru not görünür kalır
    head = b"---\nsensitivity: E2\n---\n"
    pad_len = gate.MAX_NOTE_BYTES - len(head) - 1  # son 1 bayt 'ş'nin ilk baytı (0xc5) olacak
    raw = head + (b"a" * pad_len) + "ş".encode("utf-8") + b"son"
    p = tmp_path / "turkce.md"
    p.write_bytes(raw)
    assert gate.evaluate_file(p).visible is True
    assert cards.is_visible(cards.read_note(p)) is True
    assert _mcp()._is_e4(_mcp()._read_head(p)) is False


def test_kural4_recursion_ve_beklenmeyen_hata_gizli(monkeypatch):
    def boom(*_a, **_k):
        raise RecursionError("derin")

    loader_cls = yaml_gate._get_loader_cls(yaml_gate._yaml)
    monkeypatch.setattr(loader_cls, "compose_document", boom)
    res = gate.evaluate_text("---\nsensitivity: E2\n---\n")
    assert res.visible is False and res.reason == "yaml_error"


def test_pyyaml_yoksa_kapi_acilmaz_ve_hata_loglanir(tmp_path: Path, monkeypatch, caplog):
    monkeypatch.setattr(yaml_gate, "_yaml", None)
    monkeypatch.setattr(yaml_gate, "_YAML_IMPORT_ERR", "ModuleNotFoundError: No module named 'yaml'")
    monkeypatch.setattr(yaml_gate, "_yaml_error_logged", False)
    vault = tmp_path / "v"
    (vault / "projeler" / "Acik").mkdir(parents=True)
    (vault / "projeler" / "Acik" / "Acik.md").write_bytes(b"---\ntype: proje\nid: acik\nsensitivity: E2\n---\n")
    with caplog.at_level(logging.ERROR, logger="masa.vault.gate"):
        res = gate.evaluate_text("---\nsensitivity: E2\n---\n")
        assert res.visible is False and res.reason == "yaml_missing"
        assert cards.is_visible("---\nsensitivity: E2\n---\n") is False
        assert gate.card_state(vault, "acik") == "hidden"
        assert _mcp()._is_e4("---\nsensitivity: E2\n---\n") is True
    assert any("PyYAML" in r.getMessage() for r in caplog.records)


# --- Deterministik Daemon ↔ MCP fark testi (sabit tohum, bellek + disk) ---

def _gen_case(rng: random.Random) -> bytes:
    bom = rng.choice([b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf\xef\xbb\xbf"])
    nl = rng.choice([b"\n", b"\r\n", b"\r"])
    open_f = rng.choice([b"---", b"--- ", b"---\t", b"  ---", b""])
    close_f = rng.choice([b"---", b"--- ", b"...", b"... ", b""])
    sens_lines = [
        b"sensitivity: E2", b"sensitivity: e1", b"sensitivity: 'E0'", b'sensitivity: "E3"',
        b"sensitivity: E4", b"sensitivity: E5", b"Sensitivity: E2", b'"sensitivity": E2',
        "sensitivity: E\u00b2".encode("utf-8"), "sensitivity: \uff25\uff12".encode("utf-8"),
        b"sensitivity: [E2]", b"sensitivity: !!str E2", b"sensitivity: &a E2", b"",
    ]
    id_lines = [
        b"id: p1", b"id: p1 # yorum", b'id: "p1" # not', b"id: 'p1'",
        b"id: \xc4\xb0leri", b"id: [p1]", b"",
    ]
    extra_lines = [
        b"type: proje", b"tags: [a, b]", b"not: base4", b"not: merhaba",
        b"not: \"\\x45\\x34\"", b"a: ,foo", b"meta:\n  x: 1\n  x: 2",
        b"a: &k 1\nb: *k", b"<<: {z: 1}", b"# e4", b"# normal yorum",
        b"not: \xff\xfe", "not: a\u2028b".encode("utf-8"), b"not: a\x00b",
        b"sensitivity: E4", b"not: |\n  ---\nsensitivity: E4", b"",
    ]
    parts = [open_f, rng.choice(sens_lines), rng.choice(id_lines)]
    for _ in range(rng.randint(0, 3)):
        parts.append(rng.choice(extra_lines))
    parts.append(close_f)
    body = rng.choice([b"# govde", b"sensitivity: E4\n---", b"## Aktif Hedef\nx"])
    parts.append(body)
    return bom + nl.join(p for p in parts if p is not None)


def _gen_visible_biased_case(rng: random.Random) -> bytes:
    bom = rng.choice([b"", b"", b"\xef\xbb\xbf"])
    nl = rng.choice([b"\n", b"\r\n"])
    sens = rng.choice([b"sensitivity: E0", b"sensitivity: E1", b"sensitivity: E2", b"sensitivity: e3",
                       b"sensitivity: 'E2'", b'sensitivity: "E1"', b"sensitivity: E4", b"sensitivity: E2 # not"])
    id_ln = rng.choice([b"id: p1", b"id: p1 # yorum", b'id: "p1" # not', b"id: 'p1'",
                        b"id: \xc4\xb0leri", b"id: p-2 # ek"])
    extras = [
        b"tags: [a, b]", b"not: base4", b"not: 'merhaba''dunya'", b'faz: "M1 \\"test\\""',
        b"guncelleme: 2026-11-23", b"durum: aktif # not", b"not: \"\\x45\\x34\"", b"# normal yorum",
    ]
    lines = [b"---", b"type: proje", sens, id_ln, rng.choice(extras), b"---", b"# govde"]
    return bom + nl.join(lines) + nl


def test_deterministik_fark_daemon_ve_mcp_ayni_karar(tmp_path: Path):
    mcp = _mcp()
    rng = random.Random(20261123)
    sample = tmp_path / "sample.md"
    visible_count = 0
    hidden_count = 0
    card_count = 0
    cases = [_gen_case(rng) for _ in range(300)] + [_gen_visible_biased_case(rng) for _ in range(200)]
    for i, raw in enumerate(cases):
        sample.write_bytes(raw)

        d_bytes = gate.evaluate_bytes(raw)
        d_disk_text = cards.read_note(sample)
        d_vis_disk = cards.is_visible(d_disk_text)
        m_raw = mcp._read_head(sample)
        m_vis_disk = not mcp._is_e4(m_raw)

        assert d_vis_disk == d_bytes.visible, f"iter {i}: {raw!r}"
        assert m_vis_disk == d_vis_disk, f"iter {i}: daemon={d_vis_disk} mcp={m_vis_disk} raw={raw!r}"

        card = cards.parse_card(sample, d_disk_text)
        m_ids = mcp._frontmatter_ids(m_raw)
        if card is not None:
            card_count += 1
            assert gate.fold_part(card.id) in m_ids, f"iter {i}: card.id={card.id!r} m_ids={m_ids!r}"
        if d_vis_disk:
            visible_count += 1
        else:
            hidden_count += 1

    assert visible_count > 50 and hidden_count > 100 and card_count > 50


# --- Paket 4A Denetim 1 düzeltmeleri: reload dunder filtresi, delattr/raising=False, canlı tekil durum ---

def test_gate_reload_alt_modul_dunder_ust_verilerini_ezmez():
    import importlib
    orig_files = (fs_safety.__file__, fallback_scan.__file__, yaml_gate.__file__)
    orig_names = (fs_safety.__name__, fallback_scan.__name__, yaml_gate.__name__)
    orig_docs = (fs_safety.__doc__, fallback_scan.__doc__, yaml_gate.__doc__)
    orig_specs = (fs_safety.__spec__, fallback_scan.__spec__, yaml_gate.__spec__)

    importlib.reload(gate)

    assert (fs_safety.__file__, fallback_scan.__file__, yaml_gate.__file__) == orig_files
    assert all(f != gate.__file__ for f in orig_files)
    assert (fs_safety.__name__, fallback_scan.__name__, yaml_gate.__name__) == orig_names
    assert (fs_safety.__doc__, fallback_scan.__doc__, yaml_gate.__doc__) == orig_docs
    assert (fs_safety.__spec__, fallback_scan.__spec__, yaml_gate.__spec__) == orig_specs


def test_gate_duz_cephe_alt_modul_nesnelerini_aynen_disa_aktarir():
    import types

    assert type(gate) is types.ModuleType
    owners = (fs_safety, fallback_scan, yaml_gate)
    for name in gate.__all__:
        assert any(getattr(m, name, None) is getattr(gate, name) for m in owners), name
    # Cephe atama yönlendirmesi yapmaz: gate üzerindeki yama alt modülün işlevini değiştirmez.
    orig = fs_safety.is_closed
    try:
        gate.is_closed = lambda _v, _p: False
        assert fs_safety.is_closed is orig
    finally:
        gate.is_closed = orig
    # Düz atama + silme alt modül işlevini silmez (eski katmanın AttributeError hatası).
    gate.is_closed = lambda _v, _p: False
    del gate.is_closed
    assert fs_safety.is_closed is orig
    gate.is_closed = orig


def test_gate_alt_modul_yamasi_kapi_davranisini_degistirir(monkeypatch):
    text = "---" + chr(10) + "sensitivity: E2" + chr(10) + "---" + chr(10)
    monkeypatch.setattr(yaml_gate, "_yaml", None)
    monkeypatch.setattr(yaml_gate, "_yaml_error_logged", False)
    assert gate.evaluate_text(text).visible is False
    assert yaml_gate._yaml_error_logged is True



