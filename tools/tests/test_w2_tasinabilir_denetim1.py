"""W2-P denetim 1 regresyonları: sohbet/git geçmişi/SQLite/kasa sızıntısı, imzasız manifest kurcalama, kesik şifreli
akış, hedefte bağ üzerinden kök dışına yazma, aygıt adları, ortam ayıklama, yalıtım uyarısı. Yalnız tmp_path; sahte
parola ve sahte anahtarlar."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_w2_tasinabilir import (  # noqa: E402,F401  (fixture yeniden kullanımı)
    GIT,
    PAROLA,
    SAHTE_ANAHTAR,
    SAHTE_GH,
    _acik_uyeler,
    _git,
    _gizli_uyeler,
    ev,
    pk,
    tasi,
    tt,
)

import ajan_yalitim as ay  # noqa: E402
from masa_daemon.terminal import yalitim  # noqa: E402


def _manifest(paket: Path) -> dict:
    return json.loads((paket / "manifest.json").read_text(encoding="utf-8"))


def _manifest_yaz(paket: Path, m: dict) -> None:
    (paket / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")


def _acik_dosyalar(paket: Path) -> list[str]:
    m = _manifest(paket)
    with tasi.ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["acik"]["parcalar"]]) as r,             tarfile.open(fileobj=r, mode="r|") as tf:
        return [u.name for u in tf if u.isfile()]


def _sha(yol: Path) -> str:
    return tasi._sha_dosya(yol)


# ------------------------------------------------------------------ sızıntı (YÜKSEK)
def test_sohbet_dokumleri_sifreli_kisimda(ev):
    secim = {"ev": str(ev["ev"]), "sohbet": ["claude", "codex"]}
    paket = Path(tasi.paketle(secim, ev["tmp"] / "usb", PAROLA)["paket"])
    acik = _acik_uyeler(paket)
    assert not any(a.endswith(".jsonl") for a in acik), acik
    gizli = _gizli_uyeler(paket)
    assert any(g.endswith("s.jsonl") for g in gizli) and any(g.endswith("r.jsonl") for g in gizli)
    ev2 = ev["tmp"] / "ev2"
    tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    assert list((ev2 / ".codex" / "sessions").glob("*.jsonl"))


@pytest.mark.skipif(GIT is None, reason="git gerekli")
def test_git_gecmisindeki_sir_acik_kisma_girmez(ev):
    kod = ev["kod"]
    (kod / "ayar.txt").write_text(f"anahtar = {SAHTE_ANAHTAR}\n", encoding="utf-8")
    _git("add", "ayar.txt", cwd=kod)
    _git("commit", "-qm", "kaza", cwd=kod)
    _git("rm", "-q", "ayar.txt", cwd=kod)
    _git("commit", "-qm", "geri al", cwd=kod)
    _git("gc", "-q", cwd=kod)  # nesneler paket dosyasına (sıkıştırılmış, düz taramayla görünmez)
    paket = Path(tasi.paketle({"ev": str(ev["ev"]), "kod": [str(kod)]}, ev["tmp"] / "usb", PAROLA)["paket"])
    acik = _acik_dosyalar(paket)
    assert not any("/.git/objects/" in a for a in acik)
    assert any(a.endswith("/.git/HEAD") for a in acik)  # git dizininin geri kalanı açık kalır
    gizli = _gizli_uyeler(paket)
    assert any("/.git/objects/pack/" in g for g in gizli)
    ev2 = ev["tmp"] / "ev2"
    tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    k2 = ev2 / kod.relative_to(ev["ev"])
    import subprocess

    r = subprocess.run([GIT, "-C", str(k2), "log", "--oneline"], capture_output=True, text=True)
    assert r.returncode == 0 and "kaza" in r.stdout


@pytest.mark.skipif(GIT is None, reason="git gerekli")
def test_temiz_git_gecmisi_acik_kalir_taranamazsa_sifreli(ev, monkeypatch):
    secim = {"ev": str(ev["ev"]), "kod": [str(ev["kod"])]}
    p1 = Path(tasi.paketle(secim, ev["tmp"] / "usb1", PAROLA)["paket"])
    assert any("/.git/objects/" in a for a in _acik_dosyalar(p1))
    monkeypatch.setattr(tt, "git_gecmis_tara", lambda d: None)  # git yok / başarısız: ihtiyatlı davran
    p2 = Path(tasi.paketle(secim, ev["tmp"] / "usb2", PAROLA)["paket"])
    assert not any("/.git/objects/" in a for a in _acik_dosyalar(p2))


def test_git_nesne_dizini_alt_modul():
    assert tt.git_nesne_dizini(".git/objects/ab/cd") == ".git"
    assert tt.git_nesne_dizini("alt/.git/modules/x/objects/pack/a.pack") == "alt/.git/modules/x"
    assert tt.git_nesne_dizini(".git/HEAD") is None


def test_sirli_sqlite_paketi_dusurmez_sifreliye_gider(ev):
    db = sqlite3.connect(ev["vault"] / "notlar.db")
    db.execute("CREATE TABLE t (a TEXT)")
    db.execute("INSERT INTO t VALUES (?)", (f"token {SAHTE_GH}",))
    db.commit()
    db.close()
    paket = Path(tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, ev["tmp"] / "usb", PAROLA)["paket"])
    assert not any(a.endswith("notlar.db") for a in _acik_uyeler(paket))
    assert any(g.endswith("notlar.db") for g in _gizli_uyeler(paket))


def test_kasa_yedegi_sifreli_dpapi_hic_tasinmaz(ev):
    kasa = ev["masa"] / "data" / "kasa"
    kasa.mkdir(parents=True)
    for ad in ("kasa.masakasa", "kasa.masakasa.yedek", "kasa.dpapi"):
        (kasa / ad).write_bytes(b"sahte-sifreli-icerik")
    paket = Path(tasi.paketle({"ev": str(ev["ev"]), "masa": str(ev["masa"])}, ev["tmp"] / "usb", PAROLA)["paket"])
    acik, gizli = _acik_uyeler(paket), _gizli_uyeler(paket)
    assert not any("/data/kasa/" in a for a in acik)
    assert any(g.endswith("kasa.masakasa.yedek") for g in gizli)
    assert not any(x.endswith("kasa.dpapi") for x in acik + gizli)


# ------------------------------------------------------------------ manifest kurcalama (ORTA)
@pytest.fixture()
def paket(ev):
    kur = ev["tmp"] / "Masa-Kurulum-sahte.exe"
    kur.write_bytes(b"MZ sahte kurulum")
    s = tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"]), "kurulum": str(kur)}, ev["tmp"] / "usb",
                     PAROLA)
    return Path(s["paket"])


@pytest.mark.parametrize("bozma", [
    lambda m: m["baglar"].append({"kok": m["kokler"][0]["id"], "rel": "../../kacis", "hedef": "C:/", "dizin": True}),
    lambda m: m["yol_yaz"].append([m["kokler"][0]["id"], "a/../../kacis.txt"]),
    lambda m: m["kokler"][0].update(ev_goreli="../../Windows"),
    lambda m: m["baglar"].append({"kok": "yok-9", "rel": "x", "hedef": "", "dizin": True}),
    lambda m: m["acik"]["parcalar"][0].update(ad="..\\..\\x.001"),
    lambda m: m["kurulum"].append("../kotu.exe"),
    lambda m: m.pop("yol_yaz"),
])
def test_gecersiz_manifest_reddedilir(paket, ev, bozma):
    m = _manifest(paket)
    bozma(m)
    _manifest_yaz(paket, m)
    ev2 = ev["tmp"] / "ev2"
    with pytest.raises(tasi.TasiHatasi, match="manifest"):
        tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    assert not ev2.exists()


def test_acik_parca_degistirilirse_hic_yazmaz(paket, ev):
    """Saldırgan açık tar'a dosya ekleyip manifest özetini de günceller: parolalı bütünlük kaydı yakalar."""
    m = _manifest(paket)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo(f"{m['kokler'][0]['id']}/.git/hooks/post-checkout")
        veri = b"#!/bin/sh\necho kotu\n"
        ti.size = len(veri)
        tf.addfile(ti, io.BytesIO(veri))
    yol = paket / "veri" / m["acik"]["parcalar"][0]["ad"]
    yol.write_bytes(buf.getvalue())
    m["acik"]["parcalar"][0]["sha256"] = _sha(yol)
    _manifest_yaz(paket, m)
    ev2 = ev["tmp"] / "ev2"
    with pytest.raises(tasi.TasiHatasi, match="değiştirilmiş"):
        tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    assert not ev2.exists()
    with pytest.raises(tasi.TasiHatasi, match="değiştirilmiş"):
        tasi.dogrula(paket, PAROLA)


def test_kurulum_exe_degistirilirse_calistirilmaz(paket, ev, monkeypatch):
    (paket / "kurulum" / "Masa-Kurulum-sahte.exe").write_bytes(b"MZ baska program")
    calisti = []
    monkeypatch.setattr(tasi.subprocess, "run", lambda *a, **k: calisti.append(a))
    with pytest.raises(tasi.TasiHatasi, match="kurulum/Masa-Kurulum-sahte.exe"):
        tasi.geri_yukle(paket, ev=ev["tmp"] / "ev2", parola=PAROLA, kur=True)
    assert calisti == []


def test_manifest_bag_listesi_degistirilirse_reddedilir(paket, ev):
    m = _manifest(paket)
    m["baglar"].append({"kok": m["kokler"][0]["id"], "rel": "yeni-bag", "hedef": "C:\\Windows", "dizin": True})
    _manifest_yaz(paket, m)
    with pytest.raises(tasi.TasiHatasi, match="baglar"):
        tasi.geri_yukle(paket, ev=ev["tmp"] / "ev2", parola=PAROLA)


def test_kesik_sifreli_akis_sessiz_gecmez(ev, monkeypatch):
    """Son şifreli parça(lar) ve manifest girdileri silinir: tar erken biter gibi görünse de son-parça etiketi tutmaz."""
    (ev["vault"] / "ozel" / "buyuk.bin").write_bytes(os.urandom(200_000))
    monkeypatch.setattr(tasi, "dosya_sistemi", lambda yol: "FAT32")
    monkeypatch.setattr(tasi, "FAT_SINIR", 16 * 1024)
    paket = Path(tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, ev["tmp"] / "usb", PAROLA)["paket"])
    m = _manifest(paket)
    son = m["gizli"]["parcalar"].pop()
    (paket / "veri" / son["ad"]).unlink()
    _manifest_yaz(paket, m)
    ev2 = ev["tmp"] / "ev2"
    with pytest.raises((pk.ParolaHatasi, tarfile.TarError, tasi.TasiHatasi)):
        tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    assert not ev2.exists()


# ------------------------------------------------------------------ çıkarma (ORTA/DÜŞÜK)
@pytest.mark.skipif(sys.platform != "win32", reason="junction yalnız Windows")
def test_zorla_hedefteki_junction_uzerinden_kok_disina_yazmaz(ev):
    import _winapi

    secim = {"ev": str(ev["ev"]), "vault": str(ev["vault"])}
    paket = Path(tasi.paketle(secim, ev["tmp"] / "usb", PAROLA)["paket"])
    ev2 = ev["tmp"] / "ev2"
    tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    v2 = ev2 / ev["vault"].relative_to(ev["ev"])
    dis = ev["tmp"] / "dis"
    dis.mkdir()
    import shutil

    shutil.rmtree(v2 / "projeler")
    _winapi.CreateJunction(str(dis), str(v2 / "projeler"))
    o = tasi.geri_yukle(paket, ev=ev2, parola=PAROLA, zorla=True)
    assert list(dis.iterdir()) == []
    assert any("bağ" in u for u in o["uyarilar"])
    assert (v2 / "ozel" / "saglik.md").is_file()


def test_yarim_gecici_dosya_kalmaz(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo("vault-1/a.txt")
        ti.size = 3
        tf.addfile(ti, io.BytesIO(b"abc"))
    buf.seek(0)

    def patla(*a, **k):
        raise OSError("disk dolu (sahte)")

    monkeypatch.setattr(tasi.shutil, "copyfileobj", patla)
    with pytest.raises(OSError):
        tasi._cikar(buf, {"vault-1": tmp_path / "v"}, set(), [])
    assert not list((tmp_path / "v").glob("*.masa-tasi-gecici"))


@pytest.mark.parametrize("ad", ["vault-1/CON", "vault-1/nul.txt", "vault-1/x/LPT1", "vault-1/sonda nokta.",
                                "vault-1/sonda bosluk "])
def test_aygit_ve_sonda_nokta_adlari_reddedilir(tmp_path, ad):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo(ad)
        ti.size = 1
        tf.addfile(ti, io.BytesIO(b"x"))
    buf.seek(0)
    with pytest.raises(tasi.TasiHatasi):
        tasi._cikar(buf, {"vault-1": tmp_path / "v"}, set(), [])


def test_cli_kok_esle_bicimi(capsys):
    with pytest.raises(SystemExit) as e:
        tasi.main(["geri-yukle", "olmayan", "--kok-esle", "esittirsiz"])
    assert e.value.code == 2


# ------------------------------------------------------------------ kripto (DÜŞÜK)
def test_yazici_istisnada_gecerli_arsiv_birakmaz():
    out = io.BytesIO()
    kdf = {"ad": "argon2id", "bellek_kib": 64, "tur": 1, "serit": 1}
    with pytest.raises(RuntimeError):
        with pk.SifreliYazici(out, PAROLA, kdf=kdf, parca=4096) as w:
            w.write(b"a" * 10_000)
            raise RuntimeError("yarıda")
    with pytest.raises((pk.ParolaHatasi, pk.BicimHatasi)):
        pk.SifreliOkuyucu(io.BytesIO(out.getvalue()), PAROLA).read()


@pytest.mark.parametrize("kdf", [{"bellek_kib": 1 << 21, "tur": 3, "serit": 4},
                                 {"bellek_kib": 65536, "tur": 11, "serit": 4}])
def test_kdf_ust_sinirlari_kasa_ile_ayni(kdf):
    with pytest.raises(pk.BicimHatasi):
        pk.anahtar_turet(PAROLA, b"t" * 16, {"ad": "argon2id", **kdf})


# ------------------------------------------------------------------ ajan yalıtımı (ORTA)
@pytest.mark.parametrize("ad,deger", [
    ("GROQ_KEY", "x"), ("NPM_AUTH", "x"), ("SITE_COOKIE", "x"), ("BENIM_DEGISKEN", "gsk_" + "a" * 30),
    ("HF_YOL", "hf_" + "b" * 34), ("X", "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + ".imza"),
    ("MASA_EK", SAHTE_ANAHTAR),
])
def test_ortam_ayiklama_genis(ad, deger):
    assert yalitim.sir_mi(ad, deger)


@pytest.mark.parametrize("ad,deger", [("MASA_DATA_DIR", "C:/Masa/data"), ("PATH", "C:/x"),
                                      ("ANTHROPIC_API_KEY", SAHTE_ANAHTAR), ("SESSIONNAME", "Console"),
                                      ("USERDOMAIN", "PC")])
def test_ortam_ayiklama_korunanlar(ad, deger):
    assert not yalitim.sir_mi(ad, deger, "claude")


def test_yalitim_durumu_tam_yalitim_degil_der(tmp_path, capsys):
    d = ay.durum(tmp_path)
    assert any("Tam yalıtım değil" in (x.get("uyari") or "") for x in d)
    ay.main(["uygula", "--ev", str(tmp_path), "--vault", str(tmp_path / "v"), "--kuru"])
    assert "Tam yalıtım değil" in capsys.readouterr().out
