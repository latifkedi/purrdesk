"""Kullanıcı notlarını koruma: kilit beklerken gelen kayıt, uzun "Sıradaki Adım", kapalı klasör adları, rapor yolları."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon.tanilama import Diagnostics
from masa_daemon.vault import edits, writer
from masa_daemon.vault.devir import FIELD_MAX, parse_handoff
from masa_daemon.vault.pano import parse_pano
from masa_daemon.vault.poller import Poller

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


def test_okunamayan_kartin_gorevi_gorunur_projenin_altina_dusmez(tmp_path):
    """Kart açılamıyorsa (sabit bağ, kilit) gizli olup olmadığı bilinmez: adı, gizli kart adı gibi süzülür."""
    projects = tmp_path / "vault" / "projeler"
    for name, sens in (("Alfa", "E2"), ("Alfa Klinik", "E4")):
        (projects / name).mkdir(parents=True)
        (projects / name / f"{name}.md").write_text(
            f"---\ntype: proje\nid: {name.replace(' ', '-').lower()}\nsensitivity: {sens}\n---\n", "utf-8")
    os.link(projects / "Alfa Klinik" / "Alfa Klinik.md", tmp_path / "ikinci-ad.md")
    (projects / "Yönetim").mkdir()
    (projects / "Yönetim" / "Yönetim - devir.md").write_text(
        FM + HEAD + "- [sırada] Alfa yeni tur · görünür iş\n- [sırada] Alfa Klinik randevu · gizli iş\n", "utf-8")
    poller = Poller(tmp_path / "vault", SimpleNamespace(publish=lambda *_a: None))
    assert poller.uncertain_cards() and [x.name for x in poller.projects()] == ["Alfa"]
    assert [(t.project, t.title) for t in poller.tasks()] == [("Alfa", "görünür iş")]


# --- tanılama paketi: hata iletisindeki kaçışlı Windows yolu ---

def test_raporda_kacisli_windows_yolu_maskelenir(tmp_path, monkeypatch):
    """OSError iletisi yolu repr ile basar ("C:\\\\Users\\\\..."): çift ters bölü kullanıcı ve proje adını sızdırmamalı."""
    home = r"C:\Users\ornekkisi"
    monkeypatch.setattr(os.path, "expanduser", lambda s: s.replace("~", home, 1))
    logs = tmp_path / "logs"
    logs.mkdir()
    errors = [str(FileNotFoundError(2, "yok", home + tail)) for tail in (r"\belge.txt", r"\Notlarim\projeler\Alfa.md")]
    assert all("Users\\\\ornekkisi" in e for e in errors)
    (logs / "shell.log").write_text("".join(f"1790000000 ERROR {e}\n" for e in errors), "utf-8")
    cfg = SimpleNamespace(vault_root=home + r"\Notlarim", reports_dir=tmp_path / "rapor", data_dir=tmp_path,
                          log=SimpleNamespace(level="INFO", days=14, slow_ms=500, file_mib=1, backup_count=2))
    diag = Diagnostics(None, cfg, logs)
    try:
        out = json.loads(Path(diag.export_report().path).read_text("utf-8"))
    finally:
        diag.close()
    messages = [e["message"] for e in out["shell_log"]]
    assert len(messages) == 2
    assert not [m for m in messages if "ornekkisi" in m or "Notlarim" in m]
    assert any("~" in m for m in messages) and any("<vault>" in m for m in messages)


@pytest.mark.parametrize("raw, kept", [
    ("bağlanamadı: DB_PASSWORD=ornekdeger77 host=yerel", "host=yerel"),
    ("ortam {'OZEL_API_KEY': 'ornekdeger77 \\' ornekdeger77', 'PORT': '80'}", "'PORT': '80'"),
    ('gövde {"cloud-access-key": "ornekdeger77", "bolge": "x"}', '"bolge": "x"'),
    ('gövde {\\"servis_token\\": \\"ornekdeger77\\", \\"bolge\\": 1}', "bolge"),
    (r"SERVIS_PWD=bas\ornekdeger77 bitti", "bitti"),
    ("aws_secret_access_key: ornekdeger77\nsonraki satır", "sonraki satır"),
    ("servis_secret=\"ornekdeger77 kapanmayan", "servis_secret"),
])
def test_onekli_sir_degiskeni_tanilamada_maskelenir(tmp_path, raw, kept):
    """`DB_PASSWORD=...` gibi önekli adlar da sırdır; komşu alanlar ve sayaçlar (`max_tokens`) okunur kalır."""
    cfg = SimpleNamespace(vault_root=None, log=SimpleNamespace(level="INFO", days=14, slow_ms=500))
    diag = Diagnostics(None, cfg, tmp_path)
    try:
        for out in (diag.clean(raw), diag._scrub({"message": raw})["message"]):
            assert "ornekdeger77" not in out and "***" in out and kept in out
        assert diag.clean("max_tokens=4096 token_count: 12") == "max_tokens=4096 token_count: 12"
    finally:
        diag.close()
