"""U1 kişisel iz kapısı testleri. Fikstürde yalnız SAHTE kimlik kullanılır."""

from __future__ import annotations

import hashlib
import py_compile
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import iz_kapisi as ik  # noqa: E402

SAHTE = ik.Kimlik(
    adlar=("Işıl Çelik",),
    epostalar=("isil.celik" + "@ornekposta.org",),
    kullanicilar=("isilcelik99",),
    vault_adlari=("kasa-vault",),
    yollar=("D:/Calisma/Kasa",),
    kaynak="test",
)
IZIN = ["izinli/*", "masa.exe", "ok.txt"]


def _yaz(kok: Path, rel: str, veri: str | bytes) -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def _tara(kok: Path, **kw) -> ik.Rapor:
    return ik.tara([kok], kimlik=kw.pop("kimlik", SAHTE), izin=kw.pop("izin", IZIN), istisnalar=kw.pop("istisnalar", []), **kw)


def _desenler(r: ik.Rapor) -> dict[str, set[str]]:
    sonuc: dict[str, set[str]] = {}
    for b in r.bulgular:
        sonuc.setdefault(b.dosya, set()).add(b.desen.split("(")[0])
    return sonuc


def test_temiz_paket_yesil(tmp_path: Path) -> None:
    _yaz(tmp_path, "ok.txt", "cebir ve kalem değil; genel metin. C:\\Users\\Public\\x ve user@example.com\n")
    _yaz(tmp_path, "izinli/a.py", "YOL = 'C:/Users/<kullanici>/Documents'\n")
    _yaz(tmp_path, "masa.exe", b"MZ\x00\x00 temiz ikili C:\\Windows\\System32")
    r = _tara(tmp_path)
    assert r.temiz, r.metin()


def test_on_ihlal_yakalanir(tmp_path: Path) -> None:
    kok = tmp_path / "paket"
    _yaz(kok, "izinli/ad.txt", "yazar: ISIL CELIK\n")                                   # 1 ad (aksansız, büyük harf)
    _yaz(kok, "izinli/ad2.txt", "yazar: ışıl çelik\n")                                  # 2 ad (Türkçe, küçük)
    _yaz(kok, "izinli/mail.txt", "iletisim: isil.celik" + "@ornekposta.org\n")           # 3 e-posta
    _yaz(kok, "izinli/yol.txt", "dizin = C:\\Us" + "ers\\isilcelik99\\Documents\\x\n")    # 4 Windows kullanıcı yolu
    _yaz(kok, "izinli/yol2.txt", "dizin = /c/Us" + "ers/baskakisi/proje\n")               # 5 Git Bash yolu
    _yaz(kok, "izinli/vault.txt", "kok: x/KASA-Vault/y\n")                                # 6 vault adı
    _yaz(kok, "izinli/od.txt", "C:\\Users\\Public\\One" + "Drive - Firma\\Belg" + "eler\\a\n")  # 7 OneDrive/Belgeler
    _yaz(kok, "izinli/tel.txt", "ara: 0532" + " 123 45 67\n")                             # 8 telefon
    _yaz(kok, "izinli/not.md", "---\nsensitivity: E3\nallow_external_ai: false\n---\ngizli\n")  # 9 E3 not
    _yaz(kok, "masa.exe", b"MZ\x00\x00" + ("C:\\Us" + "ers\\isilcelik99\\.cargo\\x").encode("utf-16-le") + b"\x00\x00")  # 10 exe içi UTF-16 yol
    _yaz(kok, "baska/yetkisiz.txt", "temiz ama listede yok\n")                          # 11 izin listesi dışı
    r = _tara(kok)
    d = _desenler(r)
    assert "kimlik-ad" in d["izinli/ad.txt"] and "kimlik-ad" in d["izinli/ad2.txt"]
    assert "kimlik-eposta" in d["izinli/mail.txt"]
    assert {"kimlik-kullanici", "kullanici-yolu"} & d["izinli/yol.txt"]
    assert "kullanici-yolu" in d["izinli/yol2.txt"]
    assert "kimlik-vault" in d["izinli/vault.txt"]
    assert {"onedrive-yolu", "belgeler-yolu"} <= d["izinli/od.txt"]
    assert "telefon" in d["izinli/tel.txt"]
    assert "hassasiyet" in d["izinli/not.md"]
    assert {"kimlik-kullanici", "kullanici-yolu"} & d["masa.exe"]
    assert "izin-listesinde-yok" in d["baska/yetkisiz.txt"]
    assert len(d) >= 10
    rapor = r.metin().lower()
    for sizinti in ("celik", "isilcelik99", "ornekposta", "kasa-vault", "baskakisi", "123 45 67"):
        assert sizinti not in rapor, f"rapor kimlik değerini yazdı: {sizinti}"


def test_zip_ici_ve_ic_ice_zip(tmp_path: Path) -> None:
    kok = tmp_path / "paket"
    kok.mkdir()
    ic = tmp_path / "ic.zip"
    with zipfile.ZipFile(ic, "w") as z:
        z.writestr("a.txt", "iletisim isil.celik" + "@ornekposta.org")
    with zipfile.ZipFile(kok / "x.zip", "w") as z:
        z.write(ic, "ic.zip")
        z.writestr("b.bin", b"\x00\x00" + "ISIL CELIK".encode("utf-16-le"))
    r = ik.tara([kok], kimlik=SAHTE)
    dosyalar = {b.dosya for b in r.bulgular}
    assert any(d.endswith("ic.zip!/a.txt") for d in dosyalar)
    assert any(d.endswith("x.zip!/b.bin") for d in dosyalar)


def test_pyc_mutlak_yol(tmp_path: Path) -> None:
    kaynak = _yaz(tmp_path, "m.py", "x = 1\n")
    pyc = tmp_path / "m.pyc"
    py_compile.compile(str(kaynak), cfile=str(pyc), dfile="C:/Isler/baska/m.py", doraise=True)
    r = ik.tara([tmp_path], kimlik=ik.Kimlik())
    assert any(b.desen.startswith("pyc-mutlak-yol") for b in r.bulgular)
    py_compile.compile(str(kaynak), cfile=str(pyc), dfile="m.py", doraise=True)
    assert not any(b.desen.startswith("pyc-mutlak-yol") for b in ik.tara([tmp_path], kimlik=ik.Kimlik()).bulgular)


def test_e_duzeyi_izinleri(tmp_path: Path) -> None:
    _yaz(tmp_path, "izinli/e1.md", "---\nsensitivity: E1\n---\nx\n")
    _yaz(tmp_path, "izinli/e2.md", "---\nsensitivity: E2\n---\nx\n")
    _yaz(tmp_path, "izinli/e3ok.md", "---\nsensitivity: E3\ndagitim: true\n---\nx\n")
    _yaz(tmp_path, "izinli/e3ai.md", "---\nsensitivity: E3\nallow_external_ai: true\n---\nx\n")
    d = _desenler(_tara(tmp_path))
    assert "izinli/e2.md" in d and "izinli/e1.md" not in d
    assert "izinli/e3ok.md" not in d and "izinli/e3ai.md" not in d


def test_buyuk_ikili_parca_siniri_ve_8_3(tmp_path: Path) -> None:
    n = ik.PARCA - 5  # eşleşme parça sınırını keser
    veri = b"A" * (n - 1) + b" C:\\Us" + b"ers\\ORNEKK~1\\x" + b"B" * 100
    _yaz(tmp_path, "masa.exe", b"MZ\x00" + veri)
    r = _tara(tmp_path)
    sayi = [b for b in r.bulgular if b.desen.startswith("kullanici-yolu")]
    assert len(sayi) == 1  # sınırda kaçmaz, ikilenmez


def test_bos_kimlik_ve_sahte_pozitif(tmp_path: Path) -> None:
    _yaz(tmp_path, "izinli/a.txt", "cebir, zeynepler olmayan; kalım; isil\n")
    _yaz(tmp_path, "izinli/128x128@2x.png", b"\x89PNG\r\n\x1a\n")
    _yaz(tmp_path, "izinli/Cargo.lock", 'checksum = "deadbeef05421234567cafe"\n')
    assert ik.tara([tmp_path], kimlik=ik.Kimlik(), izin=IZIN).temiz
    assert ik.tara([tmp_path], kimlik=ik.Kimlik(adlar=("Zeynep Aksu",)), izin=IZIN).temiz


def test_istisna_sha_ile_gecerli_degisince_duser(tmp_path: Path) -> None:
    icerik = "iletisim: yazar" + "@ornek-alan.org\n"
    _yaz(tmp_path, "izinli/ad.txt", icerik)
    ist = [{"yol": "izinli/ad.txt", "sha256": hashlib.sha256(icerik.encode()).hexdigest(), "desen": "eposta"}]
    r = _tara(tmp_path, istisnalar=ist)
    assert r.temiz and r.istisna_uygulanan == 1
    _yaz(tmp_path, "izinli/ad.txt", icerik + "degisti\n")
    r2 = _tara(tmp_path, istisnalar=ist)
    assert {"istisna-gecersiz", "eposta"} <= {b.desen for b in r2.bulgular}


def test_istisna_kimlik_bulgusunu_susturamaz(tmp_path: Path) -> None:
    """Regresyon: migrations/0002 yorumundaki ad, SHA'lı istisnayla paketten geçiyordu."""
    icerik = "-- P21: Notlar kuyruğu (ISIL CELIK'in link ve metinleri)\nCREATE TABLE t(a);\n"
    _yaz(tmp_path, "izinli/0002_notes.sql", icerik)
    sha = hashlib.sha256(icerik.encode()).hexdigest()
    for desen in ("kimlik-ad", None):
        ist = [{"yol": "izinli/0002_notes.sql", "sha256": sha, **({"desen": desen} if desen else {})}]
        r = _tara(tmp_path, istisnalar=ist)
        assert not r.temiz and "kimlik-ad" in {b.desen for b in r.engelleyici}


def test_sql_yorumunda_ad_engelleyici_turkce_kelime_degil(tmp_path: Path) -> None:
    _yaz(tmp_path, "izinli/a.sql", "-- isilti, kalım, celiklik gibi sözcükler; Kullanıcının notları\nSELECT 1;\n")
    assert _tara(tmp_path).temiz
    _yaz(tmp_path, "izinli/b.sql", "-- Isil Celik'in notları\nSELECT 1;\n")
    assert {b.desen for b in _tara(tmp_path).engelleyici} == {"kimlik-ad"}


def test_kimlik_dosyasi_ve_turetme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dosya = _yaz(tmp_path, "k.toml", '[kimlik]\nadlar = ["Ada Test"]\nvault_adlari = ["x-vault"]\n')
    monkeypatch.setenv("MASA_PAKET_KIMLIK", str(dosya))
    k = ik.kimlik_yukle(tmp_path)
    assert k.adlar == ("Ada Test",) and k.vault_adlari == ("x-vault",)
    monkeypatch.delenv("MASA_PAKET_KIMLIK")
    assert ik.kimlik_yukle(tmp_path, turet=False) == ik.Kimlik()
    assert ik.kimlik_yukle(tmp_path).kaynak == "turetilmis"


def test_cli_cikis_kodu(tmp_path: Path) -> None:
    _yaz(tmp_path, "b.txt", "C:\\Us" + "ers\\baskasi\\x\n")
    assert ik.main([str(tmp_path), "--kimlik-kok", str(tmp_path)]) == 1


def test_derle_rust_bayraklari_yol_gizler(tmp_path: Path) -> None:
    import derle

    bayrak = derle.rust_bayraklari(tmp_path, {"RUSTFLAGS": "-Dwarnings", "CARGO_HOME": str(tmp_path / "ch")})
    assert bayrak.startswith("-Dwarnings") and "--remap-path-prefix" in bayrak and "/PDBALTPATH:%_PDB%" in bayrak


BOLGE = ["runtime/python/*", "wheels/*"]


def test_ucuncu_taraf_bolge_genel_bilgi_kimlik_engelleyici(tmp_path: Path) -> None:
    genel = "yapi: C:/Us" + "ers/yabanci/build ve yazar a.b" + "@yabanci.org\n"
    _yaz(tmp_path, "runtime/python/Lib/x.py", genel)
    _yaz(tmp_path, "daemon/src/ours.py", genel)                                  # bizim kod: genel desen de engeller
    _yaz(tmp_path, "runtime/python/Lib/y.py", "kullanici isilcelik99\n")        # bölgede bile kimlik engeller
    (tmp_path / "wheels").mkdir()
    with zipfile.ZipFile(tmp_path / "wheels" / "w.whl", "w") as z:
        z.writestr("pkg/m.py", genel)
        z.writestr("pkg/n.py", "ISIL CELIK")
    r = ik.tara([tmp_path], kimlik=SAHTE, bolgeler=BOLGE)
    by = {(b.dosya, b.desen.split("(")[0]): b.bilgi for b in r.bulgular}
    assert by[("runtime/python/Lib/x.py", "kullanici-yolu")] is True
    assert by[("runtime/python/Lib/x.py", "eposta")] is True
    assert by[("daemon/src/ours.py", "kullanici-yolu")] is False
    assert by[("daemon/src/ours.py", "eposta")] is False
    assert by[("runtime/python/Lib/y.py", "kimlik-kullanici")] is False
    assert by[("wheels/w.whl!/pkg/m.py", "eposta")] is True
    assert by[("wheels/w.whl!/pkg/n.py", "kimlik-ad")] is False
    assert not r.temiz and len(r.bilgiler) >= 3


def test_bolge_joker_tum_pakete_yayilamaz(tmp_path: Path) -> None:
    for kotu in ('"*"', '"*/python/*"', '"runtime*"', '"x/*"', '"runtime"'):
        dosya = _yaz(tmp_path, "p.toml", f"[ucuncu_taraf]\nbolgeler = [{kotu}]\n")
        with pytest.raises(ValueError):
            ik.bolge_yukle(dosya)
    assert ik.bolge_yukle(_yaz(tmp_path, "p.toml", '[ucuncu_taraf]\nbolgeler = ["runtime/python/*"]\n')) == ["runtime/python/*"]
    gercek = ik.bolge_yukle()  # depodaki paket.toml
    assert gercek and not any(d.startswith(("daemon", "tools", "panels", "kurulum", "ui", "migrations")) for d in gercek)
    assert all(not fnmatch_ok(d, "daemon/src/x.py") for d in gercek)


def fnmatch_ok(desen: str, yol: str) -> bool:
    import fnmatch
    return fnmatch.fnmatchcase(yol, desen)


# ---- denetim 1 düzeltmeleri
def _kimlik_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, icerik: str | None, *, var: bool = True) -> None:
    dosya = tmp_path / "kim.toml"
    if icerik is not None:
        dosya.write_text(icerik, encoding="utf-8")
    monkeypatch.setenv("MASA_PAKET_KIMLIK", str(dosya))


@pytest.mark.parametrize("icerik", ["", "[kimlik]\nadlr = ['x']\n", "[kimlik]\nadlar = []\n", "[kimlik]\nvault_adlari = ['v-vault']\n",
                                    "[baska]\nadlar = ['x']\n"])
def test_bos_ya_da_yanlis_kimlik_dosyasi_hata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, icerik: str) -> None:
    _kimlik_env(tmp_path, monkeypatch, icerik)
    with pytest.raises(ik.KimlikHatasi):
        ik.kimlik_yukle(tmp_path)


def test_olmayan_kimlik_dosyasi_hata_sessiz_turetmez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _kimlik_env(tmp_path, monkeypatch, None)
    with pytest.raises(ik.KimlikHatasi, match="bulunamadi"):
        ik.kimlik_yukle(tmp_path)


def test_turetme_tamamen_bossa_hata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MASA_PAKET_KIMLIK", raising=False)
    monkeypatch.setattr(ik, "_git", lambda *_: "")
    monkeypatch.setattr(ik.Path, "home", classmethod(lambda cls: Path("/")))
    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.delenv("USER", raising=False)
    with pytest.raises(ik.KimlikHatasi):
        ik.kimlik_yukle(tmp_path)


def test_vault_adi_turetme_sirasi_ve_uyari(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _kimlik_env(tmp_path, monkeypatch, '[kimlik]\nadlar = ["Ada Test"]\nvault_adi = "dosya-vault"\n')
    assert ik.kimlik_yukle(tmp_path).vault_adlari == ("dosya-vault",)
    _kimlik_env(tmp_path, monkeypatch, '[kimlik]\nadlar = ["Ada Test"]\n')
    k = ik.kimlik_yukle(tmp_path)
    assert k.vault_adlari == () and any("vault korumasi kapali" in u for u in k.uyarilar)
    assert "vault korumasi kapali" in ik.tara([tmp_path], kimlik=k).metin()
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "D:/Veri/toml-vault"\n', encoding="utf-8")
    assert ik.kimlik_yukle(tmp_path).vault_adlari == ("toml-vault",)
    (tmp_path / "masa.local.toml").write_text('[paths]\nvault_root = "D:/Veri/yerel-vault"\n', encoding="utf-8")
    assert ik.kimlik_yukle(tmp_path).vault_adlari == ("yerel-vault",)
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "../../goreli-vault"\n', encoding="utf-8")
    (tmp_path / "masa.local.toml").unlink()
    assert ik.kimlik_yukle(tmp_path).vault_adlari == ("goreli-vault",)  # daemon gibi kökten çözülür
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\n', encoding="utf-8")
    k = ik.kimlik_yukle(tmp_path)
    assert k.vault_adlari == () and k.uyarilar  # şablon adı "vault" kimlik sayılmaz


def test_wheels_bolgesinde_kendi_paketlerimiz_haric(tmp_path: Path) -> None:
    genel = "yapi: C:/Us" + "ers/yabanci/x\n"
    (tmp_path / "wheels").mkdir()
    for ad in ("masa_daemon-0.1-py3-none-any.whl", "ucuncu-1.0-py3-none-any.whl"):
        with zipfile.ZipFile(tmp_path / "wheels" / ad, "w") as z:
            z.writestr("m.py", genel)
    bolge = ["wheels/*", "!wheels/masa_*", "!wheels/masa-*"]
    by = {b.dosya: b.bilgi for b in ik.tara([tmp_path], kimlik=SAHTE, bolgeler=bolge).bulgular}
    assert by["wheels/masa_daemon-0.1-py3-none-any.whl!/m.py"] is False
    assert by["wheels/ucuncu-1.0-py3-none-any.whl!/m.py"] is True
    gercek = ik.bolge_yukle()
    assert any(d.startswith("!wheels/masa") for d in gercek)


def test_utf16_kimlik_dosyasi_kimlik_hatasi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dosya = tmp_path / "kim.toml"
    dosya.write_bytes('[kimlik]\nadlar = ["Ada Test"]\n'.encode("utf-16"))
    monkeypatch.setenv("MASA_PAKET_KIMLIK", str(dosya))
    with pytest.raises(ik.KimlikHatasi, match="UTF-8"):
        ik.kimlik_yukle(tmp_path)


def test_vault_adi_daemon_config_ile_ayni_cozumleme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MASA_PAKET_KIMLIK", raising=False)
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "../../ortak-kasa"\n', encoding="utf-8")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "daemon" / "src"))
    from masa_daemon.config import load_config
    assert ik.kimlik_yukle(tmp_path).vault_adlari == (load_config(tmp_path).vault_root.name,) == ("ortak-kasa",)


def test_v04_vault_sablonu_iz_kapisi_ve_yayin_kapisi_temiz(tmp_path: Path) -> None:
    """v0.4 P1 kabul ölçütü: tüm başlangıç vault şablonları (TR + EN) iz_kapisi + yayin_hazirla kapılarından geçer."""
    import json
    import shutil
    import subprocess
    import yayin_hazirla as yh

    depo_kok = Path(__file__).resolve().parents[2]
    sablon_kok = depo_kok / "kurulum" / "vault-sablon"
    assert sablon_kok.is_dir()

    # 1) paket.toml izin listesi + gerçek/türetilmiş kimlik + sıfır istisna ile iz_kapisi
    ev_kok = tmp_path / "paket"
    shutil.copytree(sablon_kok, ev_kok / "kurulum" / "vault-sablon")
    kimlik = ik.kimlik_yukle(depo_kok)
    rapor = ik.tara([ev_kok], kimlik=kimlik, izin=ik.izin_yukle(depo_kok / "tools" / "paket.toml"), istisnalar=[])
    assert rapor.temiz, rapor.metin()
    assert rapor.taranan >= 50

    # 2) yayin_hazirla.sir_tara sıfır bulgu
    assert yh.sir_tara(sablon_kok) == []

    # 3) yayin_hazirla.public_agac_uret fail-closed geçişi (tüm şablon ağacıyla geçici git deposu)
    repo = tmp_path / "pub-repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "master"],
        ["config", "user.name", "Test Gelistirici"],
        ["config", "user.email", "dev@example.com"],
    ):
        assert subprocess.run(["git", "-C", str(repo), *cmd], capture_output=True, check=False).returncode == 0
    (repo / "VERSION").write_text("0.4.0\n", encoding="utf-8")
    (repo / "README.md").write_text("# Purrdesk\n", encoding="utf-8")
    (repo / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', encoding="utf-8")
    (repo / "tools").mkdir()
    (repo / "tools" / "yayin-manifest.json").write_text(
        json.dumps({
            "$schema": yh.SCHEMA_ID,
            "version": "0.4.0",
            "tag": "v0.4.0",
            "channel": "stable",
            "denendi": True,
            "deneme_tarihi": "2026-12-03",
            "notlar": "p1 test",
        }),
        encoding="utf-8",
    )
    shutil.copytree(sablon_kok, repo / "kurulum" / "vault-sablon")
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "v0.4.0"], capture_output=True, check=False).returncode == 0

    hedef = tmp_path / "public-cikti"
    sonuc = yh.public_agac_uret(repo, hedef, ref="master", kimlik=kimlik)
    assert sonuc.dosya_sayisi >= 50
    assert (hedef / "kurulum" / "vault-sablon" / "00-ozet" / "Beni tanı.md").is_file()
    assert (hedef / "kurulum" / "vault-sablon" / "_en" / "00-ozet" / "About me.md").is_file()
    assert (hedef / "kurulum" / "vault-sablon" / "ozel" / ".gitignore").is_file()

    # Fail-closed doğrulama: şablona kişisel iz enjekte edilince public_agac_uret reddetmeli
    (repo / "kurulum" / "vault-sablon" / "sizinti.md").write_text("yazar: ISIL CELIK\n", encoding="utf-8")
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "sizinti"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "-f", "v0.4.0"], capture_output=True, check=False).returncode == 0
    hedef_ret = tmp_path / "public-ret"
    with pytest.raises(yh.YayinHatasi, match="iz:kimlik-ad"):
        yh.public_agac_uret(repo, hedef_ret, ref="master", kimlik=SAHTE)
    assert not hedef_ret.exists()


def test_v04_p3_tanisma_dosyalari_iz_kapisi_ve_yayin_kapisi_fail_closed(tmp_path: Path) -> None:
    """v0.4 P3 kabul ölçütü: paketlenen tüm Tanışma dosyaları (TR+EN 50 soru, daemon, şema, UI) iz_kapisi + yayin_hazirla'dan geçer."""
    import json
    import shutil
    import subprocess
    import yayin_hazirla as yh

    depo_kok = Path(__file__).resolve().parents[2]
    paket_yollari = [
        "daemon/src/masa_daemon/setup/tanisma_sorulari.tr.json",
        "daemon/src/masa_daemon/setup/tanisma_sorulari.en.json",
        "daemon/src/masa_daemon/setup/tanisma.py",
        "daemon/src/masa_daemon/setup/service.py",
        "daemon/src/masa_daemon/protocol.py",
        "protocol/schema/commands.json",
        "protocol/schema/request.json",
    ]
    ui_yollari = [
        "ui/src/components/tanisma/TanismaWizard.tsx",
        "ui/src/components/tanisma/tanismaLogic.ts",
        "ui/src/components/tanisma/tanisma.css",
        "ui/src/app/actions/tanismaActions.ts",
        "ui/src/metin/tr.ts",
        "ui/src/metin/en.ts",
        "ui/src/components/SetupWizard.tsx",
        "ui/src/lib/protocol.gen.ts",
    ]

    # 1) paket.toml izin listesi + gerçek/türetilmiş kimlik + 0 istisna ile iz_kapisi
    ev_kok = tmp_path / "paket"
    for rel in paket_yollari:
        src = depo_kok / rel
        assert src.is_file(), rel
        dst = ev_kok / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    kimlik = ik.kimlik_yukle(depo_kok)
    rapor = ik.tara([ev_kok], kimlik=kimlik, izin=ik.izin_yukle(depo_kok / "tools" / "paket.toml"), istisnalar=[])
    assert rapor.temiz, rapor.metin()
    assert rapor.taranan == len(paket_yollari)

    # UI dosyaları da iz_kapisi (kimlik/genel iz) + sir_tara kapısından temiz geçmeli
    ui_kok = tmp_path / "ui_tara"
    for rel in ui_yollari:
        src = depo_kok / rel
        assert src.is_file(), rel
        dst = ui_kok / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    rapor_ui = ik.tara([ui_kok], kimlik=kimlik, istisnalar=[])
    assert rapor_ui.temiz, rapor_ui.metin()
    assert yh.sir_tara(ev_kok) == []
    assert yh.sir_tara(ui_kok) == []

    # 2) yayin_hazirla.public_agac_uret fail-closed geçişi (tüm P3 dosyalarıyla geçici git deposu)
    repo = tmp_path / "p3-pub-repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "master"],
        ["config", "user.name", "Test Gelistirici"],
        ["config", "user.email", "dev@example.com"],
    ):
        assert subprocess.run(["git", "-C", str(repo), *cmd], capture_output=True, check=False).returncode == 0
    (repo / "VERSION").write_text("0.4.0\n", encoding="utf-8")
    (repo / "README.md").write_text("# Purrdesk\n", encoding="utf-8")
    (repo / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', encoding="utf-8")
    (repo / "tools").mkdir()
    (repo / "tools" / "yayin-manifest.json").write_text(
        json.dumps({
            "$schema": yh.SCHEMA_ID,
            "version": "0.4.0",
            "tag": "v0.4.0",
            "channel": "stable",
            "denendi": True,
            "deneme_tarihi": "2026-12-03",
            "notlar": "p3 test",
        }),
        encoding="utf-8",
    )
    for rel in [*paket_yollari, *ui_yollari]:
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(depo_kok / rel, dst)
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "p3 init"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "v0.4.0"], capture_output=True, check=False).returncode == 0

    hedef = tmp_path / "p3-public-ok"
    sonuc = yh.public_agac_uret(repo, hedef, ref="master", kimlik=kimlik)
    assert sonuc.dosya_sayisi >= len(paket_yollari) + len(ui_yollari)
    assert (hedef / "daemon/src/masa_daemon/setup/tanisma_sorulari.tr.json").is_file()
    assert (hedef / "daemon/src/masa_daemon/setup/tanisma_sorulari.en.json").is_file()

    # 3) Fail-closed kanıtı: TR soru dosyasına kişisel iz enjekte edilince public_agac_uret reddetmeli
    tr_copy = repo / "daemon/src/masa_daemon/setup/tanisma_sorulari.tr.json"
    tr_copy.write_text(tr_copy.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    bozuk = json.loads(tr_copy.read_text(encoding="utf-8"))
    bozuk["sorular"][0]["ipucu"] = "Örn. ISIL CELIK"
    tr_copy.write_text(json.dumps(bozuk, ensure_ascii=False, indent=2), encoding="utf-8")
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "sizinti"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "-f", "v0.4.0"], capture_output=True, check=False).returncode == 0

    hedef_ret = tmp_path / "p3-public-ret"
    with pytest.raises(yh.YayinHatasi, match="iz:kimlik-ad"):
        yh.public_agac_uret(repo, hedef_ret, ref="master", kimlik=SAHTE)
    assert not hedef_ret.exists()


def test_v04_p4_icerial_dosyalari_iz_kapisi_ve_yayin_kapisi_fail_closed(tmp_path: Path) -> None:
    """v0.4 P4 kabul ölçütü: paketlenen tüm veri rehberi + 5 ayrıştırıcı + UI + protokol dosyaları iz_kapisi + yayin_hazirla'dan geçer."""
    import json
    import shutil
    import subprocess
    import yayin_hazirla as yh

    depo_kok = Path(__file__).resolve().parents[2]
    paket_yollari = [
        "daemon/src/masa_daemon/importer/__init__.py",
        "daemon/src/masa_daemon/importer/rehber.json",
        "daemon/src/masa_daemon/importer/guvenlik.py",
        "daemon/src/masa_daemon/importer/ayristiricilar.py",
        "daemon/src/masa_daemon/importer/servis.py",
        "daemon/src/masa_daemon/protocol.py",
        "daemon/src/masa_daemon/wiring.py",
        "protocol/schema/commands.json",
        "protocol/schema/request.json",
    ]
    ui_yollari = [
        "ui/src/components/importer/ImportGuideDialog.tsx",
        "ui/src/components/importer/importerLogic.ts",
        "ui/src/components/importer/importer.css",
        "ui/src/app/actions/importerActions.ts",
        "ui/src/app/actions.ts",
        "ui/src/app/App.tsx",
        "ui/src/lib/store.ts",
        "ui/src/lib/protocol.gen.ts",
        "ui/src/metin/tr.ts",
        "ui/src/metin/en.ts",
        "ui/src/components/tanisma/TanismaWizard.tsx",
        "ui/src/views/settings/PreferencesSection.tsx",
    ]

    # 1) paket.toml izin listesi + gerçek/türetilmiş kimlik + 0 istisna ile iz_kapisi
    ev_kok = tmp_path / "paket"
    for rel in paket_yollari:
        src = depo_kok / rel
        assert src.is_file(), rel
        dst = ev_kok / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    kimlik = ik.kimlik_yukle(depo_kok)
    rapor = ik.tara([ev_kok], kimlik=kimlik, izin=ik.izin_yukle(depo_kok / "tools" / "paket.toml"), istisnalar=[])
    assert rapor.temiz, rapor.metin()
    assert rapor.taranan == len(paket_yollari)

    ui_kok = tmp_path / "ui_tara"
    for rel in ui_yollari:
        src = depo_kok / rel
        assert src.is_file(), rel
        dst = ui_kok / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    rapor_ui = ik.tara([ui_kok], kimlik=kimlik, istisnalar=[])
    assert rapor_ui.temiz, rapor_ui.metin()
    assert yh.sir_tara(ev_kok) == []
    assert yh.sir_tara(ui_kok) == []

    # 2) yayin_hazirla.public_agac_uret fail-closed geçişi (tüm P4 dosyalarıyla geçici git deposu)
    repo = tmp_path / "p4-pub-repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "master"],
        ["config", "user.name", "Test Gelistirici"],
        ["config", "user.email", "dev@example.com"],
    ):
        assert subprocess.run(["git", "-C", str(repo), *cmd], capture_output=True, check=False).returncode == 0
    (repo / "VERSION").write_text("0.4.0\n", encoding="utf-8")
    (repo / "README.md").write_text("# Purrdesk\n", encoding="utf-8")
    (repo / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', encoding="utf-8")
    (repo / "tools").mkdir()
    (repo / "tools" / "yayin-manifest.json").write_text(
        json.dumps({
            "$schema": yh.SCHEMA_ID,
            "version": "0.4.0",
            "tag": "v0.4.0",
            "channel": "stable",
            "denendi": True,
            "deneme_tarihi": "2026-12-03",
            "notlar": "p4 test",
        }),
        encoding="utf-8",
    )
    for rel in [*paket_yollari, *ui_yollari]:
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(depo_kok / rel, dst)
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "p4 init"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "v0.4.0"], capture_output=True, check=False).returncode == 0

    hedef = tmp_path / "p4-public-ok"
    sonuc = yh.public_agac_uret(repo, hedef, ref="master", kimlik=kimlik)
    assert sonuc.dosya_sayisi >= len(paket_yollari) + len(ui_yollari)
    assert (hedef / "daemon/src/masa_daemon/importer/rehber.json").is_file()

    # 3) Fail-closed kanıtı: rehber.json içine kişisel iz enjekte edilince public_agac_uret reddetmeli
    rehber_copy = repo / "daemon/src/masa_daemon/importer/rehber.json"
    bozuk = json.loads(rehber_copy.read_text(encoding="utf-8"))
    bozuk["kaynaklar"][0]["privacy_note"]["tr"] = "Örnek ISIL CELIK notu"
    rehber_copy.write_text(json.dumps(bozuk, ensure_ascii=False, indent=2), encoding="utf-8")
    assert subprocess.run(["git", "-C", str(repo), "add", "-A"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "commit", "-m", "sizinti"], capture_output=True, check=False).returncode == 0
    assert subprocess.run(["git", "-C", str(repo), "tag", "-f", "v0.4.0"], capture_output=True, check=False).returncode == 0

    hedef_ret = tmp_path / "p4-public-ret"
    with pytest.raises(yh.YayinHatasi, match="iz:kimlik-ad"):
        yh.public_agac_uret(repo, hedef_ret, ref="master", kimlik=SAHTE)
    assert not hedef_ret.exists()


def test_e4_not_izin_bayragi_olsa_da_her_zaman_engellenir(tmp_path: Path) -> None:
    _yaz(tmp_path, "izinli/e4.md", "---\nsensitivity: E4\nallow_external_ai: true\ndagitim: true\n---\ngizli\n")
    _yaz(tmp_path, "kurulum/vault-sablon/ozel/not.md", "---\nsensitivity: E4\ndagitim: true\n---\ngizli\n")
    _yaz(tmp_path, "daemon/tests/fixtures/vault/e4.md", "---\nsensitivity: E4\ndagitim: true\n---\nsahte fikstur\n")
    r = ik.tara([tmp_path], kimlik=SAHTE, izin=None, istisnalar=[], izin_denetle=False)
    eng = {b.dosya for b in r.engelleyici}
    assert "izinli/e4.md" in eng and "kurulum/vault-sablon/ozel/not.md" in eng
    assert "daemon/tests/fixtures/vault/e4.md" not in eng


def test_skill_lisans_private_ve_yasak_kok_engellenir(tmp_path: Path) -> None:
    _yaz(tmp_path, "paket/skills/kendi/x/SKILL.md", "---\nname: x\nlicense: private\n---\n# x\n")
    _yaz(tmp_path, "paket/skills/quarantine/q/SKILL.md", "---\nname: q\nlicense: MIT\n---\n# q\n")
    _yaz(tmp_path, "paket/skills/projects/p/SKILL.md", "---\nname: p\nlicense: MIT\n---\n# p\n")
    r = ik.tara([tmp_path], kimlik=SAHTE, izin=["paket/skills/*"], istisnalar=[])
    desenler = _desenler(r)
    assert "skill-lisans-ozel" in desenler["paket/skills/kendi/x/SKILL.md"]
    assert "skill-yasak-kok" in desenler["paket/skills/quarantine/q/SKILL.md"]
    assert "skill-yasak-kok" in desenler["paket/skills/projects/p/SKILL.md"]

