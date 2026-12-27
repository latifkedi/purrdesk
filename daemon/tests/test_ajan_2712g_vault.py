"""Vault kartları: İngilizce kurulumun devir notu ve adında " - " geçen depo."""

import hashlib

from masa_daemon.setup import project_scan as ps
from masa_daemon.vault import edits
from masa_daemon.vault.cards import parse_card, read_note, walk_notes
from masa_daemon.vault.devir import parse_handoff
from masa_daemon.vault.writer import VaultWriter


def _kur(tmp_path, ad, lang):
    kod, vault = tmp_path / "kod", tmp_path / "vault"
    (kod / ad / ".git").mkdir(parents=True)
    (vault / "projeler").mkdir(parents=True)
    ps.create_project_cards(vault, ps.scan_git_projects(kod, vault), lang=lang)
    return kod, vault


def test_ingilizce_devir_notunun_siradaki_adimi_okunur_ve_duzenlenir(tmp_path):
    _kod, vault = _kur(tmp_path, "alfa", "en")
    note = vault / "projeler" / "alfa" / "alfa - devir.md"
    note.write_bytes(note.read_bytes().replace(b"\n", b"\r\n"))
    eski = note.read_bytes()
    h = parse_handoff(eski.decode())
    assert h.raw is None and h.active_goal and h.last_step and h.open_question == "None."
    assert h.next_step == "Open the project in a terminal and start the first step."
    out = VaultWriter(vault, tmp_path / "kilit").apply(
        "projeler/alfa/alfa - devir.md", edits.set_next_step("Write the parser"), hashlib.sha256(eski).hexdigest(), "test", "t")
    assert out.status == "written"
    assert note.read_bytes() == eski.replace(h.next_step.encode(), b"Write the parser")


def test_iki_dilde_madde_varsa_ekranda_gorunen_satir_yazilir():
    metin = "- **Next Step:** a\n- **Sıradaki Adım:** b\n"
    assert parse_handoff(metin).next_step == "a"
    assert edits.set_next_step("c")(metin) == "- **Next Step:** c\n- **Sıradaki Adım:** b\n"


def test_adinda_tire_gecen_deponun_karti_projelerde_gorunur(tmp_path):
    kod, vault = _kur(tmp_path, "Ödev - 1", "tr")
    kartlar = [c for q in walk_notes(vault) if (c := parse_card(q, read_note(q, vault_root=vault)))]
    assert [(c.name, c.folder) for c in kartlar] == [("Ödev-1", "Ödev - 1")]
    assert ps.scan_git_projects(kod, vault)[0].already_in_vault is True
