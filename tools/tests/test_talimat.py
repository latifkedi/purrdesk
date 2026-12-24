"""tools/talimat.py (U4): yalnız tmp_path içinde sahte ev dizini; gerçek ~/.claude* ~/.gemini ~/.codex'e dokunulmaz."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import talimat  # noqa: E402

AJAN = "# Ajan talimatı\n\nKural 1: Türkçe konuş.\n"


@pytest.fixture()
def ortam(tmp_path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    vault = tmp_path / "vault"
    (vault / "sistem").mkdir(parents=True)
    (vault / "sistem" / "AJAN-TALIMATI.md").write_text(AJAN, encoding="utf-8")
    return ev, vault


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _hedef(ev: Path, arac: str = "claude") -> talimat.Hedef:
    yol = {
        "claude": Path(".claude/CLAUDE.md"), "agy": Path(".gemini/GEMINI.md"),
        "codex": Path(".codex/AGENTS.md"), "opencode": Path(".config/opencode/AGENTS.md"),
    }[arac]
    (ev / yol).parent.mkdir(parents=True, exist_ok=True)
    return talimat.Hedef(arac, ev / yol)


ORIJINALLER = {
    "bos": b"",
    "tek_satir_sonsuz": b"x",
    "lf_sonlu": b"x\n",
    "crlf_sonlu": b"x\r\ny\r\n",
    "crlf_sonsuz": b"x\r\ny",
    "bom_lf": b"\xef\xbb\xbfx\n",
    "bom_crlf_sonsuz": b"\xef\xbb\xbfx\r\ny",
    "yalniz_bom": b"\xef\xbb\xbf",
    "bos_satirlar": b"a\n\n\n",
    "cr_ile_biten": b"a\r",
    "karisik": b"a\r\nb\nc\r\n",
    "turkce": "Şimdi: çalışıyorum ğüşiöç\n".encode(),
}


@pytest.mark.parametrize("arac", talimat.ARACLAR)
@pytest.mark.parametrize("ad", sorted(ORIJINALLER))
def test_bayt_bayt_geri_donus(ortam, ad, arac):
    ev, vault = ortam
    h = _hedef(ev, arac)
    h.yol.write_bytes(ORIJINALLER[ad])
    onceki = _sha(h.yol)
    s = talimat.ekle(h, vault)
    assert s.durum == "eklendi", s
    ham = h.yol.read_bytes()
    assert talimat.BITIR.encode() in ham
    assert ham.startswith(ORIJINALLER[ad])  # kullanıcı içeriği başta, değişmeden
    assert talimat.kaldir(h).durum == "kaldirildi"
    assert _sha(h.yol) == onceki
    assert not h.yol.with_name(h.yol.name + ".masa-yedek").exists()  # özgün hâle dönünce yedek gereksiz


@pytest.mark.parametrize("ad", ["crlf_sonlu", "crlf_sonsuz", "bom_crlf_sonsuz"])
def test_crlf_dosyada_blok_crlf(ortam, ad):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(ORIJINALLER[ad])
    talimat.ekle(h, vault)
    ham = h.yol.read_bytes()
    assert ham.count(b"\n") == ham.count(b"\r\n")


def test_dosya_yoksa_olusturur_kaldirinca_siler(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    assert not h.yol.exists()
    assert talimat.ekle(h, vault).durum == "eklendi"
    assert h.yol.read_text(encoding="utf-8").startswith("<!-- masa:basla")
    assert talimat.kaldir(h).durum == "silindi"
    assert not h.yol.exists()


def test_var_olan_bos_dosya_bos_kalir(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"")
    talimat.ekle(h, vault)
    assert talimat.kaldir(h).durum == "kaldirildi"
    assert h.yol.exists() and h.yol.read_bytes() == b""


def test_klasor_yoksa_arac_yok(ortam):
    ev, vault = ortam
    s = talimat.ekle(talimat.Hedef("codex", ev / ".codex" / "AGENTS.md"), vault)
    assert s.durum == "arac_yok"
    assert not (ev / ".codex").exists()


def test_ikinci_ekleme_degismez(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    talimat.ekle(h, vault)
    once = h.yol.read_bytes()
    assert talimat.ekle(h, vault).durum == "guncel"
    assert h.yol.read_bytes() == once


def test_blok_sonrasi_kullanici_icerigi_korunur(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"ilk\n")
    talimat.ekle(h, vault)
    h.yol.write_bytes(h.yol.read_bytes() + b"sonradan eklenen\n")
    talimat.kaldir(h)
    assert h.yol.read_bytes() == b"ilk\nsonradan eklenen\n"


def test_elle_degistirilen_blok_ezilmez(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    talimat.ekle(h, vault)
    bozuk = h.yol.read_bytes().replace("Masa tarafından".encode(), b"BEN tarafindan")
    h.yol.write_bytes(bozuk)
    for islem in (lambda: talimat.ekle(h, vault), lambda: talimat.kaldir(h), lambda: talimat.yol_guncelle(h, vault)):
        s = islem()
        assert s.durum == "degistirilmis" and s.sorunlu
        assert h.yol.read_bytes() == bozuk
    assert h.yol.with_name("CLAUDE.md.masa-degistirilmis.yedek").read_bytes() == bozuk
    assert talimat.kaldir(h, zorla=True).durum == "kaldirildi"
    assert h.yol.read_bytes() == b"x\n"


def test_mevcut_ajan_talimati_importu_varsa_dokunulmaz(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    kullanici_dosyasi = ("# Kişisel hafıza\r\n\r\n@D:/Notlar/ornek-vault/sistem/AJAN-TALIMATI.md\r\n"
               "@D:/Notlar/ornek-vault/00-ozet/Şimdi.md\r\n").encode()
    h.yol.write_bytes(kullanici_dosyasi)
    s = talimat.ekle(h, vault)
    assert s.durum == "zaten_bagli"
    assert h.yol.read_bytes() == kullanici_dosyasi
    assert talimat.kaldir(h).durum == "blok_yok"
    assert h.yol.read_bytes() == kullanici_dosyasi
    agy = _hedef(ev, "agy")
    gem = "metin AJAN-TALIMATI anlatımı\n@[Ajan talimatı](C:/x/sistem/AJAN-TALIMATI.md)\n".encode()
    agy.yol.write_bytes(gem)
    assert talimat.ekle(agy, vault).durum == "zaten_bagli"
    assert agy.yol.read_bytes() == gem


def test_import_satiri_olmayan_anma_bagli_sayilmaz(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes("Tek kaynak AJAN-TALIMATI.md dosyasıdır.\n".encode())
    assert talimat.ekle(h, vault).durum == "eklendi"


def test_salt_okunur_hata_ve_dosya_degismez(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    os.chmod(h.yol, stat.S_IREAD)
    try:
        s = talimat.ekle(h, vault)
        assert s.durum == "hata" and "salt okunur" in s.ayrinti
        assert h.yol.read_bytes() == b"x\n"
        assert not list(h.yol.parent.glob(".masa-tmp-*"))
    finally:
        os.chmod(h.yol, stat.S_IWRITE | stat.S_IREAD)


def test_yazma_yarida_kesilirse_dosya_saglam(ortam, monkeypatch):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")

    def patla(*_a, **_k):
        raise OSError("disk doldu")

    monkeypatch.setattr(talimat.os, "replace", patla)
    s = talimat.ekle(h, vault)
    assert s.durum == "hata"
    assert h.yol.read_bytes() == b"x\n"
    assert not list(h.yol.parent.glob(".masa-tmp-*"))
    assert not list(h.yol.parent.glob("*.masa-kilit"))


def test_replace_gecici_izin_hatasi_tekrar_denenir(ortam, monkeypatch):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    gercek, sayac = os.replace, {"n": 0}

    def kilitli_sonra_acik(a, b):
        sayac["n"] += 1
        if sayac["n"] < 3:
            raise PermissionError("tutuluyor")
        return gercek(a, b)

    monkeypatch.setattr(talimat.os, "replace", kilitli_sonra_acik)
    assert talimat.ekle(h, vault).durum == "eklendi"
    assert sayac["n"] == 3


def test_utf8_olmayan_dosyaya_dokunulmaz(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    ham = b"\xff\xfeA\x00"
    h.yol.write_bytes(ham)
    s = talimat.ekle(h, vault)
    assert s.durum == "hata" and "UTF-8" in s.ayrinti
    assert h.yol.read_bytes() == ham


def test_eszamanli_ekleme_tek_blok(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\r\n")
    sonuclar: list[talimat.Sonuc] = []

    def calis():
        sonuclar.append(talimat.ekle(h, vault))

    ts = [threading.Thread(target=calis) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert [s.durum for s in sonuclar].count("eklendi") == 1
    assert all(s.durum in ("eklendi", "guncel") for s in sonuclar), [(s.durum, s.ayrinti) for s in sonuclar]
    assert h.yol.read_bytes().count(b"masa:basla") == 1
    talimat.kaldir(h)
    assert h.yol.read_bytes() == b"x\r\n"


def test_kilit_tutuluyorsa_hata_eski_kilit_dusar(ortam, monkeypatch):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    kilit = h.yol.with_name("CLAUDE.md.masa-kilit")
    kilit.write_bytes(b"")
    monkeypatch.setattr(talimat, "KILIT_ZAMAN_ASIMI_SN", 0.3)
    s = talimat.ekle(h, vault)
    assert s.durum == "hata" and "kilit" in s.ayrinti
    assert h.yol.read_bytes() == b"x\n"
    eski = time.time() - 3600
    os.utime(kilit, (eski, eski))
    assert talimat.ekle(h, vault).durum == "eklendi"
    assert not kilit.exists()


def test_silinmeyi_bekleyen_kilit_yeniden_denenir(ortam, monkeypatch):
    """Windows'ta az önce silinen kilit, tutamacı kapanana dek PermissionError verir: işlem hataya düşmez."""
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    asil, ret = os.open, [2]

    def ac(yol, *a, **kw):
        if str(yol).endswith(".masa-kilit") and ret[0]:
            ret[0] -= 1
            raise PermissionError(13, "Access is denied")
        return asil(yol, *a, **kw)

    monkeypatch.setattr(talimat.os, "open", ac)
    s = talimat.ekle(h, vault)
    assert (s.durum, ret[0]) == ("eklendi", 0), s.ayrinti


def test_okunamayan_yerel_ayarda_varsayilan_vaulta_dusulmez(tmp_path):
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\n', encoding="utf-8")
    assert talimat._vault_varsayilan(tmp_path) == tmp_path / "vault"
    yerel = tmp_path / "masa.local.toml"
    yerel.write_bytes('[paths]\nvault_root = "defterim"\n'.encode("utf-8-sig"))
    assert talimat._vault_varsayilan(tmp_path) == tmp_path / "defterim"
    for bozuk in (b"[paths\nvault_root = ", '[paths]\nvault_root = "çalışma"\n'.encode("cp1254")):
        yerel.write_bytes(bozuk)
        assert talimat._vault_varsayilan(tmp_path) is None


def test_import_yolu_temiz_yol_ileri_egik(ortam):
    _, vault = ortam
    yol, ozel = talimat.import_yolu(vault)
    assert ozel is None and "\\" not in yol and yol.endswith("/sistem/AJAN-TALIMATI.md")
    assert talimat.govde_uret(vault, "claude").count(f"@{yol}") == 1
    assert talimat.govde_uret(vault, "agy").count(f"@[Ajan talimatı]({yol})") == 1
    assert talimat.govde_uret(vault, "codex").count(f"@{yol}") == 1


def _riskli_vault(tmp_path: Path) -> Path:
    v = tmp_path / "Türkçe Klasör" / "benim vault"
    (v / "sistem").mkdir(parents=True)
    (v / "sistem" / "AJAN-TALIMATI.md").write_text(AJAN, encoding="utf-8")
    return v


def test_bosluklu_turkce_yol_inline_fallback(ortam, tmp_path, monkeypatch):
    ev, _ = ortam
    v = _riskli_vault(tmp_path)
    monkeypatch.setattr(talimat, "_kisa_yol", lambda _y: None)
    assert talimat.import_yolu(v) == ("", "inline")
    h = _hedef(ev)
    assert talimat.ekle(h, v).durum == "eklendi"
    metin = h.yol.read_text(encoding="utf-8")
    assert "Kural 1: Türkçe konuş." in metin
    assert "@" + str(v).replace("\\", "/") not in metin
    assert talimat.kaldir(h).durum == "silindi"


def test_bosluklu_yol_8_3_kisa_yol(ortam, tmp_path, monkeypatch):
    ev, _ = ortam
    v = _riskli_vault(tmp_path)
    monkeypatch.setattr(talimat, "_kisa_yol", lambda _y: str(tmp_path / "TRKCEK~1" / "BENIMV~1" / "sistem" / "AJAN-TALIMATI.md"))
    yol, ozel = talimat.import_yolu(v)
    assert ozel == "8.3" and " " not in yol and "~1" in yol
    h = _hedef(ev)
    talimat.ekle(h, v)
    assert f"@{yol}" in h.yol.read_text(encoding="utf-8")


def test_inline_fallback_kaynak_yoksa_hata(ortam, tmp_path, monkeypatch):
    ev, _ = ortam
    v = tmp_path / "Boş Yer" / "v"
    v.mkdir(parents=True)
    monkeypatch.setattr(talimat, "_kisa_yol", lambda _y: None)
    h = _hedef(ev)
    s = talimat.ekle(h, v)
    assert s.durum == "hata" and not h.yol.exists()


def test_gercek_8_3_yolu_calisiyorsa_temiz(ortam, tmp_path):
    v = _riskli_vault(tmp_path)
    yol, ozel = talimat.import_yolu(v)
    # makinede 8.3 kapalıysa inline, açıksa temiz kısa yol: ikisi de boşluk/Türkçe içermez
    assert ozel in ("8.3", "inline")
    assert not talimat.RISKLI_YOL_RE.search(yol)


def _junction(link: Path, hedef: Path) -> None:
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(hedef)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="junction Windows'a özgü")
def test_junction_ev_klasoru_gercek_dosyaya_yazar(ortam, tmp_path):
    ev, vault = ortam
    gercek = tmp_path / "paylasilan"
    gercek.mkdir()
    (gercek / "CLAUDE.md").write_bytes(b"x\r\n")
    _junction(ev / ".claude", gercek)
    h = talimat.Hedef("claude", ev / ".claude" / "CLAUDE.md")
    talimat.ekle(h, vault)
    assert b"masa:basla" in (gercek / "CLAUDE.md").read_bytes()
    assert (ev / ".claude").is_junction()  # bağ bozulmadı (dosya, bağ değil, hedefte yer değiştirdi)
    talimat.kaldir(h)
    assert (gercek / "CLAUDE.md").read_bytes() == b"x\r\n"


@pytest.mark.skipif(sys.platform != "win32", reason="junction Windows'a özgü")
def test_kesfet_ayni_gercek_klasoru_bir_kez_verir(ortam, tmp_path):
    ev, _ = ortam
    (ev / ".claude").mkdir()
    (ev / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    _junction(ev / ".claude-b", ev / ".claude")
    hedefler = talimat.kesfet(ev, ("claude",))
    assert len(hedefler) == 1


def test_onedrive_yer_tutucusu_uyarisi(ortam, monkeypatch):
    ev, _ = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    gercek = os.stat

    class _St:
        def __init__(self, st):
            self._st = st

        def __getattr__(self, ad):
            if ad == "st_file_attributes":
                return talimat.FILE_ATTRIBUTE_RECALL
            return getattr(self._st, ad)

    monkeypatch.setattr(talimat.os, "stat", lambda p, *a, **k: _St(gercek(p, *a, **k)))
    assert "OneDrive" in talimat._durum_uyari(h.yol)


def test_kesfet_coklu_hesap_ve_eksik_araclar(ortam, tmp_path):
    ev, _ = ortam
    for ad in (".claude", ".claude-hesap2", ".claude-hesap3", ".claude-bos"):
        (ev / ad).mkdir()
    (ev / ".claude-hesap2" / "settings.json").write_text("{}", encoding="utf-8")
    (ev / ".claude-hesap3" / "CLAUDE.md").write_bytes(b"x")
    (ev / ".claude.json").write_text("{}", encoding="utf-8")  # dosya: hesap klasörü değil
    (ev / ".gemini").mkdir()
    ekstra = tmp_path / "baska hesap"
    ekstra.mkdir()
    hedefler = talimat.kesfet(ev, ekstra_claude=(ekstra,))
    yollar = {str(h.yol) for h in hedefler}
    assert yollar == {
        str(ev / ".claude" / "CLAUDE.md"),
        str(ev / ".claude-hesap2" / "CLAUDE.md"),
        str(ev / ".claude-hesap3" / "CLAUDE.md"),
        str(ekstra / "CLAUDE.md"),
        str(ev / ".gemini" / "GEMINI.md"),
    }
    assert [h.arac for h in talimat.kesfet(ev, ("agy",))] == ["agy"]


def test_yol_guncelle_vault_tasininca(ortam, tmp_path):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\r\n")
    talimat.ekle(h, vault)
    yeni = tmp_path / "yeni-vault"
    (yeni / "sistem").mkdir(parents=True)
    (yeni / "sistem" / "AJAN-TALIMATI.md").write_text(AJAN, encoding="utf-8")
    assert talimat.yol_guncelle(h, yeni).durum == "guncellendi"
    metin = h.yol.read_text(encoding="utf-8")
    assert "yeni-vault" in metin and str(vault).replace("\\", "/") not in metin
    blok = talimat.incele(metin)
    assert blok is not None and blok.sha_tamam
    assert talimat.yol_guncelle(h, yeni).durum == "guncel"
    talimat.kaldir(h)
    assert h.yol.read_bytes() == b"x\r\n"  # güncellemeden sonra da bayt bayt geri dönüş


def test_yol_guncelle_blok_yoksa_dokunmaz(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    assert talimat.yol_guncelle(h, vault).durum == "blok_yok"
    assert h.yol.read_bytes() == b"x\n"
    yok = talimat.Hedef("claude", ev / ".claude" / "yok.md")
    assert talimat.yol_guncelle(yok, vault).durum == "blok_yok"
    assert not yok.yol.exists()


def test_kuru_calisma_yazmaz(ortam):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    assert talimat.ekle(h, vault, kuru=True).durum == "kuru"
    assert h.yol.read_bytes() == b"x\n"
    talimat.ekle(h, vault)
    once = h.yol.read_bytes()
    assert talimat.kaldir(h, kuru=True).durum == "kuru"
    assert h.yol.read_bytes() == once
    assert not list(h.yol.parent.glob("*.masa-kilit"))


def test_sablon_degiskenleri_ve_dosya(ortam):
    _, vault = ortam
    assert talimat.SABLON.is_file()
    ham = talimat.SABLON.read_text(encoding="utf-8")
    assert "{{IMPORT}}" in ham
    assert "{{" not in talimat.govde_uret(vault, "claude", ad="Ada", dil="tr", kod="C:/kod")


def test_cli_kesfet_ekle_kaldir_json(ortam, capsys):
    ev, vault = ortam
    h = _hedef(ev)
    h.yol.write_bytes(b"x\n")
    assert talimat.main(["ekle", "--ev", str(ev), "--vault", str(vault), "--arac", "claude", "--json"]) == 0
    cikti = json.loads(capsys.readouterr().out)
    assert cikti[0]["durum"] == "eklendi"
    assert talimat.main(["kesfet", "--ev", str(ev), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["durum"] == "var"
    assert talimat.main(["kaldir", "--ev", str(ev), "--json"]) == 0
    assert h.yol.read_bytes() == b"x\n"


def test_cli_degistirilmis_blok_cikis_2(ortam, capsys):
    ev, vault = ortam
    h = _hedef(ev)
    talimat.ekle(h, vault)
    h.yol.write_bytes(h.yol.read_bytes().replace("yönetilir".encode(), b"yonetilir"))
    assert talimat.main(["kaldir", "--ev", str(ev)]) == 2
    assert "degistirilmis" in capsys.readouterr().out


def test_v04_orkestrasyon_varsa_import_edilir_yoksa_temiz_atlanir(ortam):
    ev, vault = ortam
    h = _hedef(ev, "claude")
    assert talimat.ekle(h, vault).durum == "eklendi"
    ilk = h.yol.read_text(encoding="utf-8")
    assert "ORKESTRASYON.md" not in ilk and "{{" not in ilk
    assert "This block is managed by Purrdesk" in ilk

    (vault / "sistem" / "ORKESTRASYON.md").write_text("# Orkestrasyon\nYerel commit.\n", encoding="utf-8")
    assert talimat.ekle(h, vault).durum == "guncellendi"
    guncel = h.yol.read_text(encoding="utf-8")
    assert "ORKESTRASYON.md" in guncel
    agy = _hedef(ev, "agy")
    assert talimat.ekle(agy, vault).durum == "eklendi"
    assert "@[Orkestrasyon](" in agy.yol.read_text(encoding="utf-8")
    # Kaldırma bayt bayt geri alır
    assert talimat.kaldir(h).durum == "silindi" and not h.yol.exists()

