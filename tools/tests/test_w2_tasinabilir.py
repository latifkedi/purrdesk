"""W2 madde 18: taşınabilir paket (tools/tasi.py) + şifreli arşiv (parola_kripto). Yalnız tmp_path altında sahte
ev/vault/kod; gerçek kullanıcı klasörüne, vault'a ya da Credential Manager'a dokunulmaz. Parolalar açıkça sahtedir."""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "daemon" / "src"))
import tasi  # noqa: E402
import tasi_tara as tt  # noqa: E402
from masa_daemon import parola_kripto as pk  # noqa: E402

PAROLA = "sahte-test-parolasi"
HIZLI_KDF = {"ad": "argon2id", "bellek_kib": 64, "tur": 1, "serit": 1}
SAHTE_ANAHTAR = "sk-" + "x" * 28  # desen eşleşsin diye üretilir; gerçek değil
SAHTE_GH = "ghp_" + "y" * 36
GIT = shutil.which("git")


# ------------------------------------------------------------------ şifreli akış
def _sifrele(veri: bytes, parca: int = 4096, kdf=HIZLI_KDF) -> bytes:
    out = io.BytesIO()
    with pk.SifreliYazici(out, PAROLA, kdf=kdf, parca=parca) as w:
        for i in range(0, len(veri), 1000):
            w.write(veri[i:i + 1000])
    return out.getvalue()


@pytest.mark.parametrize("n", [0, 1, 4095, 4096, 4097, 3 * 4096, 3 * 4096 + 7])
def test_kripto_gidis_donus(n):
    veri = os.urandom(n)
    blob = _sifrele(veri)
    assert veri[:64] not in blob or n < 16  # kısa rastgele bayt dizisi başlıkta tesadüfen geçebilir
    assert pk.SifreliOkuyucu(io.BytesIO(blob), PAROLA).read() == veri


def test_kripto_yanlis_parola_hemen():
    blob = _sifrele(b"gizli icerik" * 1000)
    with pytest.raises(pk.ParolaHatasi):
        pk.SifreliOkuyucu(io.BytesIO(blob), "yanlis-sahte-parola")


def test_kripto_kurcalama_ve_kesme():
    veri = os.urandom(5 * 4096)  # 5 parça: 4 tam + son (4096 bayt)
    blob = _sifrele(veri)
    tam = 4096 + 16
    govde = len(blob) - 5 * tam
    bozuk = bytearray(blob)
    bozuk[govde + tam + 100] ^= 1  # 2. parça
    with pytest.raises(pk.ParolaHatasi):
        pk.SifreliOkuyucu(io.BytesIO(bytes(bozuk)), PAROLA).read()
    with pytest.raises(pk.ParolaHatasi):  # parça sınırında kesme: 4. parça son sanılır, bayrak tutmaz
        pk.SifreliOkuyucu(io.BytesIO(blob[:-tam]), PAROLA).read()
    takas = blob[:govde] + blob[govde + tam: govde + 2 * tam] + blob[govde: govde + tam] + blob[govde + 2 * tam:]
    with pytest.raises(pk.ParolaHatasi):  # parça sırası değişti
        pk.SifreliOkuyucu(io.BytesIO(takas), PAROLA).read()
    with pytest.raises(pk.BicimHatasi):
        pk.SifreliOkuyucu(io.BytesIO(blob[:govde + 5]), PAROLA)


def test_kripto_baslik_sinirlari():
    with pytest.raises(pk.BicimHatasi):
        pk.SifreliOkuyucu(io.BytesIO(b"BASKA_BICIM" + b"\0" * 40), PAROLA)
    with pytest.raises(pk.BicimHatasi):
        pk.anahtar_turet(PAROLA, b"t" * 16, {"ad": "argon2id", "bellek_kib": 1 << 30, "tur": 3, "serit": 4})
    with pytest.raises(ValueError):
        pk.anahtar_turet("", b"t" * 16)
    a = pk.anahtar_turet(PAROLA, b"t" * 16, HIZLI_KDF)
    blob = pk.muhurle(a, b"kayit", b"aad")
    assert pk.ac(a, blob, b"aad") == b"kayit"
    with pytest.raises(pk.ParolaHatasi):
        pk.ac(a, blob, b"baska")


def test_kripto_nfc_parola():
    """Aynı parola farklı Unicode normal biçimiyle girilince de açılır (ş = s + birleşik çengel)."""
    out = io.BytesIO()
    with pk.SifreliYazici(out, "parola-\u015f-sahte", kdf=HIZLI_KDF, parca=4096) as w:
        w.write(b"x")
    assert pk.SifreliOkuyucu(io.BytesIO(out.getvalue()), "parola-s\u0327-sahte").read() == b"x"


# ------------------------------------------------------------------ sahte ev
def _git(*a, cwd):
    subprocess.run([GIT, "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture()
def ev(tmp_path, monkeypatch):
    ev = tmp_path / "eski ev"
    vault = ev / "Documents" / "kasa notlar"
    kod = ev / "Documents" / "code" / "proje ç"
    masa = ev / "Masa"
    for d in (vault / "ozel", vault / ".depolar", vault / "projeler", kod / "src", kod / "node_modules" / "x",
              kod / "build", masa / "data" / "runtime", masa / ".venv", ev / ".claude" / "projects",
              ev / ".codex" / "sessions"):
        d.mkdir(parents=True)
    (vault / "projeler" / "not şiir.md").write_text("# Not\nmerhaba\n", encoding="utf-8")
    (vault / "ozel" / "saglik.md").write_text("gizli\n", encoding="utf-8")
    (vault / ".depolar" / "depo.txt").write_text("depo\n", encoding="utf-8")
    (vault / "projeler" / "sizan.md").write_text(f"token: {SAHTE_GH}\n", encoding="utf-8")
    uzun = vault / ("u" * 80) / ("v" * 80) / ("w" * 80)
    os.makedirs(tt.uzun(uzun), exist_ok=True)
    with open(tt.uzun(uzun / "derin dosya.md"), "w", encoding="utf-8") as f:
        f.write("derin\n")
    (kod / "src" / "ana.py").write_text("print('merhaba')\n", encoding="utf-8")
    (kod / ".gitignore").write_text("node_modules/\nbuild/\n.env\n*.log\n", encoding="utf-8")
    (kod / ".env").write_text(f"OPENAI_API_KEY={SAHTE_ANAHTAR}\n", encoding="utf-8")
    (kod / ".env.example").write_text("OPENAI_API_KEY=\n", encoding="utf-8")
    (kod / "node_modules" / "x" / "i.js").write_text("x\n", encoding="utf-8")
    (kod / "build" / "cikti.bin").write_bytes(b"\0" * 100)
    (kod / "hata.log").write_text("log\n", encoding="utf-8")
    if GIT:
        _git("init", "-q", cwd=kod)
        _git("add", "-A", cwd=kod)
        _git("commit", "-qm", "ilk", cwd=kod)
        _git("worktree", "add", "-q", "-b", "dal", str(ev / "Documents" / "code" / "wt"), cwd=kod)
    (masa / "masa.local.toml").write_text(f'[paths]\nvault_root = "{vault.as_posix()}"\n', encoding="utf-8")
    (masa / "data" / "daemon.json").write_text('{"token": "sahte"}', encoding="utf-8")
    (masa / ".venv" / "x.txt").write_text("x", encoding="utf-8")
    db = sqlite3.connect(masa / "data" / "masa.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE t (a TEXT)")
    db.executemany("INSERT INTO t VALUES (?)", [("satır",)] * 50)
    db.commit()  # bağlantı açık kalır: WAL kontrol noktası yapılmamış "çalışan daemon" durumu
    kodlu = tasi._claude_kod(str(kod))
    (ev / ".claude" / "projects" / kodlu).mkdir()
    (ev / ".claude" / "projects" / kodlu / "s.jsonl").write_text('{"m": "selam"}\n', encoding="utf-8")
    (ev / ".claude" / ".credentials.json").write_text('{"sahte": true}', encoding="utf-8")
    (ev / ".codex" / "sessions" / "r.jsonl").write_text("{}\n", encoding="utf-8")
    try:  # junction: hedefi izlenmez, döngü olmaz
        import _winapi

        _winapi.CreateJunction(str(kod / "src"), str(vault / "kod-bag"))
        _winapi.CreateJunction(str(vault), str(vault / "projeler" / "dongu"))
    except (ImportError, OSError):
        pass
    monkeypatch.setattr(tt, "credential_listesi", lambda: ["sahte-hedef-1"])
    yield {"ev": ev, "vault": vault, "kod": kod, "masa": masa, "db": db, "uzun": uzun, "tmp": tmp_path}
    db.close()


def _secim(e, **kw):
    s = {"ev": str(e["ev"]), "kod": [str(e["kod"])], "vault": str(e["vault"]), "masa": str(e["masa"]),
         "sohbet": ["claude", "codex"], "ajan_kimlik": True}
    s.update(kw)
    return s


def _acik_uyeler(paket: Path) -> list[str]:
    m = json.loads((paket / "manifest.json").read_text(encoding="utf-8"))
    with tasi.ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["acik"]["parcalar"]]) as r, \
            tarfile.open(fileobj=r, mode="r|") as tf:
        return [u.name for u in tf]


def _gizli_uyeler(paket: Path, parola=PAROLA) -> list[str]:
    m = json.loads((paket / "manifest.json").read_text(encoding="utf-8"))
    with tasi.ParcaliOkuyucu([paket / "veri" / p["ad"] for p in m["gizli"]["parcalar"]]) as r, \
            tarfile.open(fileobj=pk.SifreliOkuyucu(r, parola), mode="r|") as tf:
        return [u.name for u in tf]


def test_plan_kuru_yazmaz(ev):
    hedef = ev["tmp"] / "usb"
    o = tasi.plan_ozeti(tasi.plan(_secim(ev), hedef))
    assert not hedef.exists()
    assert o["gizli_dosya"] >= 4 and o["yer_yeter"]
    assert o["gizli_nedenleri"].get("gizli-klasor", 0) >= 2


@pytest.mark.skipif(GIT is None, reason="git gerekli")
def test_paketle_geri_yukle_uctan_uca(ev):
    hedef = ev["tmp"] / "usb"
    s = tasi.paketle(_secim(ev), hedef, PAROLA)
    paket = Path(s["paket"])
    assert paket.name.startswith(tasi.PAKET_ONEK) and not list(hedef.glob(tasi.YARIM_ONEK + "*"))
    acik = _acik_uyeler(paket)
    blob = "\n".join(acik)
    for yasak in ("/ozel/", "/.depolar/", "/.env\n", "sizan.md", "node_modules", "/build/", "hata.log",
                  "daemon.json", ".venv", ".credentials.json"):
        assert yasak not in blob + "\n", yasak
    assert any(a.endswith("/.env.example") for a in acik)
    assert any(a.endswith("derin dosya.md") for a in acik)
    assert any("/.git/" in a for a in acik)
    gizli = _gizli_uyeler(paket)
    for beklenen in ("ozel/saglik.md", ".depolar/depo.txt", "/.env", "sizan.md", "__masa__/credential-manager.txt"):
        assert any(beklenen in g for g in gizli), beklenen
    m = json.loads((paket / "manifest.json").read_text(encoding="utf-8"))
    assert "sahte-hedef-1" not in (paket / "manifest.json").read_text(encoding="utf-8")
    assert m["gizli"]["credential_sayisi"] == 1
    # paket kendi çıktısını yeniden taramaz: şifresiz kısımda sır yok
    for p in m["acik"]["parcalar"]:
        assert SAHTE_GH.encode() not in (paket / "veri" / p["ad"]).read_bytes()
        assert SAHTE_ANAHTAR.encode() not in (paket / "veri" / p["ad"]).read_bytes()

    ev2 = ev["tmp"] / "yeni kullanıcı ş"
    ev2.mkdir()
    with pytest.raises(pk.ParolaHatasi):
        tasi.geri_yukle(paket, ev=ev2, parola="yanlis-sahte-parola")
    assert not any(ev2.iterdir())
    kuru = tasi.geri_yukle(paket, ev=ev2, parola=PAROLA, kuru=True)
    assert kuru["kuru"] and not any(ev2.iterdir())
    o = tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    v2, k2, m2 = (ev2 / Path(p).relative_to(ev["ev"]) for p in (ev["vault"], ev["kod"], ev["masa"]))
    assert (v2 / "ozel" / "saglik.md").read_text(encoding="utf-8") == "gizli\n"
    assert (k2 / ".env").is_file() and (k2 / "src" / "ana.py").is_file()
    assert not (k2 / "node_modules").exists()
    assert os.path.isfile(tt.uzun(v2 / Path(ev["uzun"]).relative_to(ev["vault"]) / "derin dosya.md"))
    db = sqlite3.connect(m2 / "data" / "masa.db")
    assert db.execute("SELECT count(*) FROM t").fetchone()[0] == 50
    db.close()
    assert "eski ev" not in (m2 / "masa.local.toml").read_text(encoding="utf-8")
    assert ev2.as_posix() in (m2 / "masa.local.toml").read_text(encoding="utf-8")
    wt_git = (ev2 / "Documents" / "code" / "wt")
    assert not wt_git.exists()  # seçilmeyen worktree taşınmaz; ana deponun kaydındaki yol yine güncellenir
    gitdir = next((k2 / ".git" / "worktrees").iterdir()) / "gitdir"
    assert str(ev2).replace("\\", "/").lower() in gitdir.read_text(encoding="utf-8").replace("\\", "/").lower()
    projeler = [d.name for d in (ev2 / ".claude" / "projects").iterdir()]
    assert projeler == [tasi._claude_kod(str(k2))]
    assert (ev2 / ".claude" / ".credentials.json").is_file()
    if (ev["vault"] / "kod-bag").exists():
        bag = v2 / "kod-bag"
        assert os.path.realpath(bag).lower() == os.path.realpath(k2 / "src").lower()
        assert (v2 / "projeler" / "dongu").exists()
    r = subprocess.run([GIT, "-C", str(k2), "status", "--short"], capture_output=True, text=True)
    assert r.returncode == 0
    with pytest.raises(tasi.TasiHatasi, match="dolu"):
        tasi.geri_yukle(paket, ev=ev2, parola=PAROLA)
    assert tasi.geri_yukle(paket, ev=ev2, parola=PAROLA, zorla=True)["yazilan"] > 0  # salt okunur git nesneleri


def test_parcalama_fat32(ev, monkeypatch):
    (ev["vault"] / "buyuk.bin").write_bytes(os.urandom(300_000))
    (ozel := ev["vault"] / "ozel" / "buyuk gizli.bin").write_bytes(os.urandom(300_000))
    monkeypatch.setattr(tasi, "dosya_sistemi", lambda yol: "FAT32")
    monkeypatch.setattr(tasi, "FAT_SINIR", 64 * 1024)
    s = tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, ev["tmp"] / "usb", PAROLA)
    m = json.loads((Path(s["paket"]) / "manifest.json").read_text(encoding="utf-8"))
    assert len(m["acik"]["parcalar"]) >= 5 and len(m["gizli"]["parcalar"]) >= 5
    assert all(p["boyut"] <= 64 * 1024 for p in m["acik"]["parcalar"] + m["gizli"]["parcalar"])
    ev2 = ev["tmp"] / "ev2"
    tasi.geri_yukle(Path(s["paket"]), ev=ev2, parola=PAROLA)
    assert (ev2 / ozel.relative_to(ev["ev"])).read_bytes() == ozel.read_bytes()


def test_yer_yetmez_hic_yazmaz(ev, monkeypatch):
    monkeypatch.setattr(tasi, "bos_yer", lambda yol: 1024)
    hedef = ev["tmp"] / "usb"
    with pytest.raises(tasi.TasiHatasi, match="yer yetmiyor"):
        tasi.paketle(_secim(ev), hedef, PAROLA)
    assert not hedef.exists() or not any(hedef.iterdir())


def test_yarim_kalan_temiz_geri_alinir(ev, monkeypatch):
    hedef = ev["tmp"] / "usb"
    asil = tasi._ekle_tar
    sayac = {"n": 0}

    def patla(tf, ad, k):
        sayac["n"] += 1
        if sayac["n"] == 3:
            raise KeyboardInterrupt
        asil(tf, ad, k)

    monkeypatch.setattr(tasi, "_ekle_tar", patla)
    with pytest.raises(KeyboardInterrupt):
        tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, hedef, PAROLA)
    assert list(hedef.iterdir()) == []
    bayat = hedef / (tasi.YARIM_ONEK + "eski")  # elektrik kesildi: temizlenmemiş yarım klasör
    bayat.mkdir()
    (bayat / tasi.ISARET).write_text('{"durum": "yarim"}', encoding="utf-8")
    monkeypatch.setattr(tasi, "_ekle_tar", asil)
    s = tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, hedef, PAROLA)
    assert s["temizlenen_yarim"] == [bayat.name] and not bayat.exists()
    with pytest.raises(tasi.TasiHatasi, match="yarım"):
        (Path(s["paket"]) / tasi.ISARET).write_text('{"durum": "yarim"}', encoding="utf-8")
        tasi.dogrula(Path(s["paket"]))


def test_ozyineleme_hedef_vault_icinde(ev):
    hedef = ev["vault"] / "yedek"
    secim = {"ev": str(ev["ev"]), "vault": str(ev["vault"])}
    p1 = Path(tasi.paketle(secim, hedef, PAROLA)["paket"])
    p2 = Path(tasi.paketle(secim, hedef, PAROLA)["paket"])
    assert not any("Masa-Tasi-" in u for u in _acik_uyeler(p2))
    assert p1 != p2


def test_hedef_masa_deposunda_reddedilir(ev):
    with pytest.raises(tasi.TasiHatasi, match="Purrdesk deposu"):
        tasi.plan({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, REPO / "data" / "kurulum-kaynak")


def test_ic_ice_secim_reddedilir(ev):
    with pytest.raises(tasi.TasiHatasi, match="iç içe"):
        tasi.plan({"ev": str(ev["ev"]), "vault": str(ev["vault"]), "kod": [str(ev["vault"] / "projeler")]},
                  ev["tmp"] / "usb")


def test_sizinti_dogrulamasi_paketi_siler(ev, monkeypatch):
    monkeypatch.setattr(tt, "sir_tara", lambda yol: [])  # sınıflama kaçırsın: son doğrulama yakalamalı
    hedef = ev["tmp"] / "usb"
    with pytest.raises(tasi.TasiHatasi, match="sır izi"):
        tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, hedef, PAROLA)
    assert list(hedef.iterdir()) == []


def test_kisa_parola_reddedilir(ev):
    with pytest.raises(tasi.TasiHatasi, match="parola"):
        tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, ev["tmp"] / "usb", "kisa")


def test_bozuk_ve_eksik_parca(ev):
    s = tasi.paketle({"ev": str(ev["ev"]), "vault": str(ev["vault"])}, ev["tmp"] / "usb", PAROLA)
    paket = Path(s["paket"])
    p = next((paket / "veri").glob("gizli.masakrp.*"))
    ham = bytearray(p.read_bytes())
    ham[-40] ^= 1
    p.write_bytes(bytes(ham))
    with pytest.raises(tasi.TasiHatasi, match="bozuk"):
        tasi.dogrula(paket)
    p.unlink()
    with pytest.raises(tasi.TasiHatasi, match="eksik"):
        tasi.geri_yukle(paket, ev=ev["tmp"] / "ev2", parola=PAROLA)


@pytest.mark.parametrize("ad", ["../kacis.txt", "vault-1/../../kacis.txt", "vault-1/c:x", "bilinmeyen/x",
                                "vault-1//x"])
def test_kotu_uye_reddedilir(tmp_path, ad):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo(ad)
        ti.size = 1
        tf.addfile(ti, io.BytesIO(b"x"))
    buf.seek(0)
    with pytest.raises(tasi.TasiHatasi):
        tasi._cikar(buf, {"vault-1": tmp_path / "v"}, set(), [])
    assert not (tmp_path / "kacis.txt").exists()


def test_sembolik_bag_uyesi_reddedilir(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo("vault-1/bag")
        ti.type, ti.linkname = tarfile.SYMTYPE, "C:/Windows"
        tf.addfile(ti)
    buf.seek(0)
    with pytest.raises(tasi.TasiHatasi, match="tür"):
        tasi._cikar(buf, {"vault-1": tmp_path / "v"}, set(), [])


def test_yol_yaz_sinir_ve_json():
    ev_eski = "C:\\Users\\user"
    d = tasi._eski_ev_deseni(ev_eski)
    assert d.search('"C:\\\\Users\\\\user\\\\x"') and d.search("C:/Users/user/x") and d.search("c:\\users\\user")
    assert not d.search("C:\\Users\\username\\x")


def test_cli_plan_ve_paketle(ev, monkeypatch, capsys):
    monkeypatch.setenv("SAHTE_TASI_PAROLA", PAROLA)
    hedef = ev["tmp"] / "usb"
    assert tasi.main(["plan", "--hedef", str(hedef), "--vault", str(ev["vault"]), "--ev", str(ev["ev"])]) == 0
    assert json.loads(capsys.readouterr().out)["gizli_dosya"] >= 2 and not hedef.exists()
    assert tasi.main(["paketle", "--hedef", str(hedef), "--vault", str(ev["vault"]), "--ev", str(ev["ev"]),
                      "--parola-ortam", "SAHTE_TASI_PAROLA"]) == 0
    paket = json.loads(capsys.readouterr().out)["paket"]
    assert tasi.main(["dogrula", paket, "--parola-ortam", "SAHTE_TASI_PAROLA"]) == 0
    monkeypatch.setenv("SAHTE_TASI_PAROLA", "yanlis-sahte-parola")
    assert tasi.main(["dogrula", paket, "--parola-ortam", "SAHTE_TASI_PAROLA"]) == 1
