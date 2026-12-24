"""Kullanıcı notlarını koruma: kilit beklerken gelen kayıt, uzun "Sıradaki Adım", kapalı klasör adları, rapor yolları."""

import os
from pathlib import Path

import pytest

from masa_daemon.vault import edits, writer
from masa_daemon.vault.devir import FIELD_MAX, parse_handoff
from masa_daemon.vault.pano import parse_pano

DEV = "projeler/Alfa/Alfa - devir.md"
FM = "---\ntype: devir\nsensitivity: E2\n---\n"


@pytest.fixture
def note(tmp_path: Path) -> Path:
    path = tmp_path / "vault" / "projeler" / "Alfa" / "Alfa - devir.md"
    path.parent.mkdir(parents=True)
    path.write_bytes((FM + "- **Sıradaki Adım:** eski adım\n").encode())
    return path


def _apply(note: Path, value: str) -> writer.Applied:
    w = writer.VaultWriter(note.parents[2])
    fn = edits.set_next_step(value)
    return w.apply(DEV, fn, w.propose(DEV, fn).sha, "test", "handoff.next_step")


# --- kilitli dosyada yeniden deneme ---

def test_kilit_beklerken_kaydedilen_not_ezilmez(note, monkeypatch):
    """Editör dosyayı tutarken ilk os.replace reddedilir; editör kaydedip bırakınca yeniden deneme o kaydı silmemeli."""
    real, calls = os.replace, []
    saved = (FM + "- **Sıradaki Adım:** eski adım\n\nkullanıcının yeni paragrafı\n").encode()

    def replace(src, dst):
        calls.append(1)
        if len(calls) == 1:
            note.write_bytes(saved)
            raise PermissionError("başka program tutuyor")
        real(src, dst)

    monkeypatch.setattr(writer.os, "replace", replace)
    out = _apply(note, "yeni adım")
    assert note.read_bytes() == saved
    assert out.status == "conflict" and out.sha == writer.sha256(saved) and out.proposal is not None
    assert [f.name for f in note.parent.iterdir()] == [note.name]  # geçici dosya kalmadı


def test_kilit_kalkinca_degismeyen_not_yazilir(note, monkeypatch):
    real_replace, real_read, calls = os.replace, writer.read_note_bytes, []

    def replace(src, dst):
        calls.append("replace")
        if len(calls) == 1:
            raise PermissionError("başka program tutuyor")
        real_replace(src, dst)

    def read(*a, **kw):
        if calls == ["replace"]:  # kilit sürerken okuma da reddedilir: çakışma değil, beklenir
            calls.append("read")
            raise PermissionError("okuma da kilitli")
        return real_read(*a, **kw)

    monkeypatch.setattr(writer.os, "replace", replace)
    monkeypatch.setattr(writer, "read_note_bytes", read)
    assert _apply(note, "yeni adım").status == "written"
    assert calls == ["replace", "read", "replace"]
    assert note.read_bytes() == (FM + "- **Sıradaki Adım:** yeni adım\n").encode()


# --- arayüzde kesik görünen satır ---

def test_kesik_gosterilen_siradaki_adim_ustune_yazilmaz(note):
    tail = "SONDAKİ ÖNEMLİ AYRINTI"
    raw = (FM + f"- **Sıradaki Adım:** {'uzun adım ' * 220}{tail}\n").encode()
    note.write_bytes(raw)
    shown = parse_handoff(raw.decode()).next_step  # arayüzün düzenleme kutusuna koyduğu metin
    assert len(shown) == FIELD_MAX and tail not in shown
    with pytest.raises(writer.WriteRefused) as e:
        _apply(note, shown.replace("uzun", "kısa", 1))
    assert e.value.code == "bad_request" and note.read_bytes() == raw


def test_sinirdaki_siradaki_adim_duzenlenir(note):
    note.write_bytes((FM + f"- **Sıradaki Adım:** {'a' * FIELD_MAX}\n").encode())
    assert _apply(note, "kısa").status == "written"
    assert note.read_bytes() == (FM + "- **Sıradaki Adım:** kısa\n").encode()


# --- pano: kapalı klasör adı ve etiketi yayınlanmaz ---

HEAD = "## Açık görevler\n"
TABLE = "| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |\n|---|---|---|---|---|---|---|\n"


def _text(task) -> str:
    return " | ".join(str(x) for x in (task.title, task.path, task.status, *task.details))


@pytest.mark.parametrize("link", ["[[ozel/Klinik/kayit|Klinik kaydı]]", "[[.depolar/Klinik|Klinik kaydı]]",
                                  "[[projeler/../özel/Klinik]]", "ozel/Klinik kaydı.md", "vault\\ÖZEL\\Klinik.md",
                                  "o\u0308zel/Klinik.md"])
def test_kapali_klasor_adi_panoda_gorunmez(link):
    rows = (TABLE + f"| 2026-11-24 09:00 | Alfa | Özeti yaz: {link} | {link} | opus | sırada {link} | {link} |\n"
            f"\n- [sırada] Alfa · Özeti yaz: {link}\n  - kaynak {link}\n")
    tasks = parse_pano(HEAD + rows)
    assert len(tasks) == 2
    for t in tasks:
        assert "linik" not in _text(t) and t.title.startswith("Özeti yaz")
    assert [t.id for t in tasks if t.editable] == [i for _n, i in edits.task_ids(HEAD + rows)]  # düzenleme kimliği aynı


def test_acik_baglanti_ve_yol_panoda_kalir():
    row = "| 2026-11-24 09:00 | Alfa | [[projeler/Alfa/Alfa|Kartı]] güncelle | paket/ozel-degil | opus | sırada | |\n"
    [t] = parse_pano(HEAD + TABLE + row)
    assert (t.title, t.path, t.status) == ("Kartı güncelle", "paket/ozel-degil", "sırada")
