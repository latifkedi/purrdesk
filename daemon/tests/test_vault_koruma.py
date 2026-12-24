"""Kullanıcı notlarını koruma: kilit beklerken gelen kayıt, uzun "Sıradaki Adım", kapalı klasör adları, rapor yolları."""

import os
from pathlib import Path

import pytest

from masa_daemon.vault import edits, writer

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
