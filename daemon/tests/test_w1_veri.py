"""W1-A: proje kartı keşfi (yalnız klasör adıyla aynı adlı kart), kopya eleme, klasör alanı doğrulama,
açıklama (description) türetme ve oturum-proje eşleme. Yalnız sentetik vault (tmp_path)."""

import logging
from datetime import datetime
from pathlib import Path

from masa_daemon import protocol as p
from masa_daemon.history.service import project_matcher
from masa_daemon.vault import cards
from masa_daemon.vault.poller import Poller

BS = chr(92)
NOW = datetime(2026, 11, 12, 16, 0).timestamp()


class Hub:
    def publish(self, event, data):
        pass


def card(pid, folder=None, extra="", body="# X\n"):
    fm = ["---", "type: proje", "durum: aktif", "status: canonical", "sensitivity: E2", f"id: {pid}"]
    if folder is not None:
        fm.append(f"klasör: {folder}")
    if extra:
        fm.append(extra)
    fm.append("---")
    return "\n".join(fm) + "\n" + body


def put(root: Path, rel: str, text: str) -> None:
    f = root / "projeler" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(text.encode("utf-8"))


def make(root):
    return Poller(root, Hub(), clock=lambda: NOW)


# --- madde 13: yalnız asıl kart ---

def test_is_card_path_yalniz_klasor_adli_kart(tmp_path):
    pr = tmp_path / "projeler"
    assert cards.is_card_path(pr / "Asistan" / "Asistan.md")
    assert cards.is_card_path(pr / "asistan" / "ASISTAN.md")  # büyük/küçük harf
    assert cards.is_card_path(pr / "Eski.md")  # eski tek dosya biçimi
    assert not cards.is_card_path(pr / "Asistan" / "Rehber.md")
    assert not cards.is_card_path(pr / "Asistan" / "sartnameler" / "Sartname.md")
    assert not cards.is_card_path(pr / "Ornek Studyo" / "arsiv" / "Taslak (beklemede).md")
    assert not cards.is_card_path(pr / "A" / "A - devir.md")
    assert not cards.is_card_path(pr / "A" / "A.txt")
    # gizli/E4 izleme için aday sınıflaması değişmedi (fail-closed)
    assert cards.note_kind(pr / "A" / "Rehber.md") == "card"
    assert cards.note_kind(pr / "A" / "A - devir.md") == "devir"
    assert cards.note_kind(pr / "A" / "A - kararlar.md") == "kararlar"
    assert cards.note_kind(pr / "A" / "A - bağlam.md") == ""


def test_gercek_vault_yapisi_tek_proje(tmp_path):
    put(tmp_path, "Asistan/Asistan.md", card("projeler-asistan", f"C:{BS}Sentetik{BS}asistan"))
    for i in range(15):
        put(tmp_path, f"Asistan/sartnameler/Sartname {i}.md", card(f"sartname-{i}", f"C:{BS}Sentetik{BS}x{i}"))
    put(tmp_path, "Asistan/Claude Rehberi.md", card("rehber", f"C:{BS}Sentetik"))
    put(tmp_path, "Asistan/Havuz Sartnamesi.md", card("havuz", f"C:{BS}Sentetik{BS}depo"))
    put(tmp_path, "Ornek Studyo/Ornek Studyo.md", card("projeler-studyo", f"C:{BS}Sentetik{BS}studyo"))
    put(tmp_path, "Ornek Studyo/arsiv/Taslak (beklemede).md", card("taslak", f"C:{BS}Sentetik{BS}taslak"))
    put(tmp_path, "Eski.md", card("projeler-eski"))
    ids = {x.id for x in make(tmp_path).projects()}
    assert ids == {"projeler-asistan", "projeler-studyo", "projeler-eski"}


def test_ayni_klasor_ikinci_kart_elenir_ve_uyari(tmp_path, caplog):
    put(tmp_path, "A/A.md", card("projeler-a", f"C:{BS}Sentetik{BS}ortak"))
    put(tmp_path, "B/B.md", card("projeler-b", f"c:{BS}sentetik{BS}ORTAK{BS}"))  # aynı yol, farklı yazım
    put(tmp_path, "C/C.md", card("projeler-c", f"C:{BS}Sentetik{BS}baska"))
    pl = make(tmp_path)
    with caplog.at_level(logging.WARNING, logger="masa.vault"):
        projects = pl.projects()
        assert {x.id for x in projects} == {"projeler-a", "projeler-c"}  # sıralamada ilk kart kazanır
    assert any("aynı klasörü paylaşıyor" in r.message for r in caplog.records)
    assert pl.folders()["projeler-a"] == Path(f"C:{BS}Sentetik{BS}ortak")
    # elenen kopya, kazananın klasörünü gizli listeye sokmamalı (geçmiş görünür kalır)
    assert Path(f"C:{BS}Sentetik{BS}ortak") not in pl.hidden_folders()
    assert "projeler-b" not in pl.hidden_project_ids()


def test_ayni_id_ikinci_kart_elenir(tmp_path):
    put(tmp_path, "A/A.md", card("ayni"))
    put(tmp_path, "B.md", card("ayni"))
    assert len(make(tmp_path).projects()) <= 1


def test_klasor_alani_yol_degilse_eslenmez_proje_gorunur(tmp_path):
    bad = f"C:{BS}Sentetik{BS}haber · GitHub: x/y"
    put(tmp_path, "Ahbar/Ahbar.md", card("projeler-ahbar", f"'{bad}'"))
    put(tmp_path, "Yunus/Yunus.md", card("projeler-yunus", f"'C:{BS}Sentetik{BS}yunus · Netlify'"))
    put(tmp_path, "Iyi/Iyi.md", card("projeler-iyi", f"C:{BS}Sentetik{BS}iyi"))
    pl = make(tmp_path)
    assert {x.id for x in pl.projects()} == {"projeler-ahbar", "projeler-yunus", "projeler-iyi"}
    assert set(pl.folders()) == {"projeler-iyi"}
    assert cards.resolve_card_folder(bad) is None
    assert cards.resolve_card_folder(f"C:{BS}a{BS}b") == Path(f"C:{BS}a{BS}b")
    assert cards.resolve_card_folder(f"{BS}{BS}?{BS}C:{BS}a{BS}b") is not None  # uzun yol öneki geçerli
    assert cards.resolve_card_folder(f"C:{BS}a{BS}b?c") is None


# --- madde 15b: açıklama ---

def test_aciklama_oncelik_ve_temizlik(tmp_path):
    body = "# X\n\n## Özet ve şu anki durum\nBu **proje** [[Masa|masaüstü]] uygulaması, [bağ](http://x.y) `kod`.\n\nİkinci.\n"
    put(tmp_path, "A/A.md", card("a", extra='aciklama: "Kısa [[Açık]] **metin**"', body=body))
    put(tmp_path, "B/B.md", card("b", extra='ozet: "Yalnız özet alanı"', body=body))
    put(tmp_path, "C/C.md", card("c", body=body))
    put(tmp_path, "D/D.md", card("d", body="# D\n\n## Başka\nmetin\n"))
    by = {x.id: x.description for x in make(tmp_path).projects()}
    assert by["a"] == "Kısa Açık metin"
    assert by["b"] == "Yalnız özet alanı"
    assert by["c"] == "Bu proje masaüstü uygulaması, bağ kod."
    assert by["d"] is None


def test_aciklama_400_karakter_sinir():
    out = cards.clean_description("kelime " * 200)
    assert out is not None and len(out) <= cards.DESCRIPTION_MAX and out.endswith("…")
    assert cards.clean_description("   ") is None and cards.clean_description(None) is None


def test_protokol_description_alani():
    prj = p.Project(id="x", name="X", workers=[], description="d")
    assert p.Project.model_validate(prj.model_dump(mode="json")).description == "d"
    assert p.Project(id="x", name="X", workers=[]).description is None


# --- madde 15a: oturum-proje eşleme ---

def test_matcher_worktree_ana_repoya_ve_yanlis_pozitif_yok():
    repo = Path(f"C:{BS}Sentetik{BS}masa")
    match = project_matcher(lambda: {"masa": repo, "diger": Path(f"C:{BS}Sentetik{BS}masa-eski")})
    assert match(f"C:{BS}Sentetik{BS}masa") == "masa"
    assert match(f"C:{BS}Sentetik{BS}masa{BS}.claude{BS}worktrees{BS}w1-veri") == "masa"
    assert match(f"c:{BS}sentetik{BS}MASA{BS}daemon") == "masa"
    assert match(f"C:{BS}Sentetik{BS}masa-eski{BS}x") == "diger"  # önek sınırı: masa-eski, masa'ya düşmez
    assert match(f"C:{BS}Sentetik{BS}yonetim") is None  # cwd başka yerdeyse eşleşmez (içerik tahmini yok)


def test_aciklama_kapali_klasor_baglantisi_sizmaz():
    out = cards.clean_description(
        "Bkz [[ozel/Sağlık notu|takma]] ve [[.depolar/x]] ile [b](ozel/Borç.md) ama [[Masa]] [cc](Masa.md)")
    assert out is not None
    for bad in ("Sağlık", "takma", "depolar", "Borç", "ozel"):
        assert bad not in out
    assert "Masa" in out and "cc" in out
