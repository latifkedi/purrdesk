"""U2 Dilim 4 testleri: kaldir.py manifest tabanlı temizlik ve manifest yoksa eski güvenli davranış."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import kaldir  # noqa: E402
import manifest as mf  # noqa: E402


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


@pytest.fixture()
def kurulum_ortam(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))

    def sahte(cmd, **_):
        if cmd[0] == "powershell.exe":
            return subprocess.CompletedProcess(cmd, 1, "", "yok")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(kaldir, "_calistir", sahte)
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])

    kok = tmp_path / "Çağrı Öz" / "Masa"
    vault = tmp_path / "vault"
    code = tmp_path / "code"
    vault.mkdir()
    code.mkdir()
    (vault / "not.md").write_text("dokunma", encoding="utf-8")

    # Manifest kapsamındaki uygulama dosyaları
    _yaz(kok, "masa.toml", f'[paths]\nvault_root = "{vault.as_posix()}"\ncode_root = "{code.as_posix()}"\n')
    _yaz(kok, "BENIOKU.txt", "bilgi\n")
    _yaz(kok, "daemon/src/uygulama.py", "print(1)\n")
    _yaz(kok, "daemon/src/salt_okunur.py", "ro\n")
    _yaz(kok, "tools/arac.py", "x = 1\n")
    _yaz(kok, "panels/p.py", "p = 1\n")
    m = mf.manifest_uret(kok, surum="0.2.0")
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)

    # Manifest dışı kullanıcı dosyaları ve veriler
    _yaz(kok, ".masa-kurulum", "masa 0.2.0\n")
    _yaz(kok, "masa.local.toml", 'yerel = "korunmali"\n')
    _yaz(kok, "data/masa.db", b"SQLITE")
    _yaz(kok, "tools/benim_aracim.py", "# kullanıcı aracı\n")
    _yaz(kok, "kullanici_notu.txt", "buna dokunma\n")

    return {"kok": kok, "vault": vault, "code": code, "ev": ev}


def test_kaldir_yalniz_manifest_dosyalarini_siler_kullanici_dosyalari_korunur(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    os.chmod(kok / "daemon/src/salt_okunur.py", stat.S_IREAD)

    try:
        kod = kaldir.calistir(kok, sessiz=True, veri_sil=False)
        assert kod == 0
        # Manifest dosyaları ve boş kalan yönetilen dizinler silinmiş
        assert not (kok / "BENIOKU.txt").exists()
        assert not (kok / "masa.toml").exists()
        assert not (kok / "daemon/src/uygulama.py").exists()
        assert not (kok / "daemon/src/salt_okunur.py").exists()
        assert not (kok / "daemon").exists()  # tamamen boşaldığı için silindi
        assert not (kok / "panels").exists()  # tamamen boşaldığı için silindi
        assert not (kok / "tools/arac.py").exists()
        assert not (kok / "manifest.json").exists()
        assert not (kok / ".masa-kurulum").exists()

        # Kullanıcı dosyaları ve içinde kullanıcı dosyası olan dizin korunur!
        assert (kok / "tools/benim_aracim.py").read_text(encoding="utf-8") == "# kullanıcı aracı\n"
        assert (kok / "kullanici_notu.txt").read_text(encoding="utf-8") == "buna dokunma\n"
        assert (kok / "masa.local.toml").read_text(encoding="utf-8") == 'yerel = "korunmali"\n'
        assert (kok / "data/masa.db").read_bytes() == b"SQLITE"
        assert (kurulum_ortam["vault"] / "not.md").read_text(encoding="utf-8") == "dokunma"
    finally:
        ro = kok / "daemon/src/salt_okunur.py"
        if ro.exists():
            os.chmod(ro, stat.S_IWRITE | stat.S_IREAD)


def test_kaldir_manifest_veri_sil_ile_data_ve_local_toml_silinir_kullanici_araci_kalir(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    kod = kaldir.calistir(kok, sessiz=True, veri_sil=True)
    assert kod == 0
    assert not (kok / "data").exists()
    assert not (kok / "masa.local.toml").exists()
    # Kullanıcı aracı manifestte olmadığı için --veri-sil ile bile silinmez
    assert (kok / "tools/benim_aracim.py").is_file()
    assert (kok / "kullanici_notu.txt").is_file()


def test_kaldir_manifest_kuru_kip_hicbir_seye_dokunmaz(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    once = sorted(p.relative_to(kok).as_posix() for p in kok.rglob("*"))
    assert kaldir.calistir(kok, kuru=True, veri_sil=True) == 0
    sonra = sorted(p.relative_to(kok).as_posix() for p in kok.rglob("*"))
    assert sonra == once


def test_kaldir_zehirli_manifest_fail_closed_hicbir_sey_silmez(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    disari = kok.parent / "disari_hedef.txt"
    disari.write_text("korunmali", encoding="utf-8")
    zehirli = {
        "$schema": "masa-manifest-v1",
        "version": "0.2.0",
        "files": {"../disari_hedef.txt": {"sha256": "a" * 64, "size": 9}},
    }
    (kok / "manifest.json").write_text(json.dumps(zehirli), encoding="utf-8")

    kod = kaldir.calistir(kok, sessiz=True, veri_sil=False)
    assert kod == 3  # uyarı verildi
    assert disari.read_text(encoding="utf-8") == "korunmali"
    assert (kok / "daemon/src/uygulama.py").exists()
    assert (kok / ".masa-kurulum").exists()


def test_kaldir_manifest_yoksa_eski_guvenli_davranisa_duser(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    (kok / "manifest.json").unlink()
    kod = kaldir.calistir(kok, sessiz=True, veri_sil=False)
    assert kod == 0
    # Eski davranış: SIL_DIZIN silinir, data/ ve kök kullanıcı dosyası ve vault korunur
    assert not (kok / "daemon").exists()
    assert not (kok / "panels").exists()
    assert (kok / "data/masa.db").read_bytes() == b"SQLITE"
    assert (kok / "kullanici_notu.txt").read_text(encoding="utf-8") == "buna dokunma\n"
    assert (kurulum_ortam["vault"] / "not.md").read_text(encoding="utf-8") == "dokunma"


def test_kaldir_eski_surumden_kalan_panels_artigini_temizler(tmp_path: Path, monkeypatch):
    """0.6.2'den önce kurulup yükseltilen kurulumda `panels/` yalnız __pycache__ ile kalır; kaldırma onu da silmeli."""
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", ""))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])

    kok = tmp_path / "Masa"
    _yaz(kok, "masa.toml", "[paths]\n")
    _yaz(kok, "daemon/src/uygulama.py", "print(1)\n")
    m = mf.manifest_uret(kok, surum="0.6.4")
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)
    assert "panels" in m["managed_directories"]
    _yaz(kok, ".masa-kurulum", "masa 0.6.4\n")
    _yaz(kok, "panels/__pycache__/haber.cpython-314.pyc", b"\x00pyc")

    assert kaldir.calistir(kok, sessiz=True, veri_sil=False) == 0
    assert not (kok / "panels").exists()


def test_kaldir_panels_icindeki_kullanici_dosyasina_dokunmaz(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", ""))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])

    kok = tmp_path / "Masa"
    _yaz(kok, "masa.toml", "[paths]\n")
    m = mf.manifest_uret(kok, surum="0.6.4")
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)
    _yaz(kok, ".masa-kurulum", "masa 0.6.4\n")
    _yaz(kok, "panels/benim_panelim.py", "# kullanıcının\n")

    assert kaldir.calistir(kok, sessiz=True, veri_sil=False) == 0
    assert (kok / "panels/benim_panelim.py").read_text(encoding="utf-8") == "# kullanıcının\n"


@pytest.mark.parametrize("icerik", [
    '[paths]\nvault_root = "data/çalışma notları"\n'.encode("cp1254"),  # ANSI kaydedilmiş: UTF-8 değil
    '[paths]\nvault_root = "data/çalışma notları\n'.encode(),  # kapanmamış tırnak
])
def test_yerel_ayar_okunamazsa_kaldirma_cokmez_ve_veri_silinmez(kurulum_ortam, icerik):
    """Ayarı bozulduğu için açılmayan uygulama `--veri-sil` ile kaldırılırken data/ altındaki vault bilinmeden gidiyordu."""
    kok = kurulum_ortam["kok"]
    (kok / "masa.local.toml").write_bytes(icerik)
    notu = _yaz(kok, "data/çalışma notları/not.md", "kişisel")
    assert kaldir.calistir(kok, sessiz=True, veri_sil=True) == 3
    assert notu.read_text(encoding="utf-8") == "kişisel"
    assert (kok / "masa.local.toml").is_file() and (kok / ".masa-kurulum").is_file()
    assert not (kok / "daemon" / "src" / "uygulama.py").exists()  # uygulama dosyaları yine kalkar


def test_yerel_ayar_bomlu_olsa_da_data_altindaki_vault_korunur(kurulum_ortam):
    kok = kurulum_ortam["kok"]
    (kok / "masa.local.toml").write_bytes(b"\xef\xbb\xbf" + '[paths]\nvault_root = "data/notlarım"\n'.encode())
    notu = _yaz(kok, "data/notlarım/not.md", "kişisel")
    kaldir.calistir(kok, sessiz=True, veri_sil=True)
    assert notu.is_file()
    assert not (kok / "data" / "masa.db").exists()


def test_yerel_ayar_ansi_ise_skill_baglari_yine_kalkar(kurulum_ortam):
    """Ayar UTF-8 değilse skill adımı çöküyor, ~/.claude/skills içinde silinmiş klasöre giden bağlar kalıyordu."""
    import skill_bagla

    kok, ev = kurulum_ortam["kok"], kurulum_ortam["ev"]
    kaynak = _yaz(kok, "paket/skills/kendi/ornek-skill/SKILL.md").parent
    (ev / ".claude" / "skills").mkdir(parents=True)
    bag = ev / ".claude" / "skills" / "ornek-skill"
    skill_bagla._junction_olustur(kaynak, bag)
    (kok / "masa.local.toml").write_bytes('[paths]\nvault_root = "D:/çalışma"\n'.encode("cp1254"))
    kaldir.calistir(kok, sessiz=True)
    assert not os.path.lexists(bag)
