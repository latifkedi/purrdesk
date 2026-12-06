"""U2 denetim 3 / tur 3: yarım hazırla kullanıcı yedeği, kaldır .venv sahipliği, NSIS Python yokluğu, derle yol kaçışı."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import derle  # noqa: E402
import guncelle  # noqa: E402
import guncelle_kutuk as gk  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
import kaldir  # noqa: E402
import kurulum_adim as ka  # noqa: E402
import manifest as mf  # noqa: E402

HOOKS = REPO / "shell" / "src-tauri" / "windows" / "hooks.nsh"
MAKENSIS = Path(os.environ.get("LOCALAPPDATA", "")) / "tauri" / "NSIS" / "makensis.exe"
GIZLI = 0x08000000


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def _paket(kok: Path, surum: str, dosyalar: dict[str, str]) -> None:
    for rel, icerik in dosyalar.items():
        _yaz(kok, rel, icerik)
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, mf.manifest_uret(kok, surum=surum))


def _kurulum(tmp: Path, dosyalar: dict[str, str], surum: str = "0.1.0") -> Path:
    hedef = tmp / "Çağrı Öz" / "Masa"
    _paket(hedef, surum, dosyalar)
    _yaz(hedef, ka.ISARET_DOSYASI, f"masa {surum}\n")
    return hedef


@pytest.fixture(autouse=True)
def _sahte_surecler(monkeypatch):
    monkeypatch.setattr(gs, "surecleri_tara", lambda _h: ([], []))


@pytest.fixture()
def sahte_ev(tmp_path: Path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    monkeypatch.setattr(kaldir, "_calistir", lambda cmd, **_: subprocess.CompletedProcess(cmd, 1, "", "yok"))
    monkeypatch.setattr(kaldir, "surecleri_bul", lambda _h: [])
    return ev


# ---------------------------------------------------------------- ORTA-1
def test_yarim_hazirla_yeniden_calisirken_araya_giren_duzenleme_yedeklenir(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n", "tools/b.py": "b1\n"})
    guncelle.hazirla(hedef, hedef_surum="0.2.0")  # kurulum kesildi
    _yaz(hedef, "tools/a.py", "kullanicinin duzenlemesi\n")
    sonuc = guncelle.hazirla(hedef, hedef_surum="0.2.0")
    assert [k["yol"] for k in sonuc.kullanici_yedekleri] == ["tools/a.py"]
    yedekler = list((hedef / "tools").glob("a.py.kullanici_*.yedek"))
    assert len(yedekler) == 1 and yedekler[0].read_text(encoding="utf-8") == "kullanicinin duzenlemesi\n"
    assert not list((hedef / "tools").glob("b.py.*yedek"))
    assert [k["yol"] for k in gk.kutuk_oku(hedef)["kullanici_yedekleri"]] == ["tools/a.py"]
    # üçüncü çalıştırma aynı içerik için tekrar yedek üretmez
    sonuc3 = guncelle.hazirla(hedef, hedef_surum="0.2.0")
    assert sonuc3.kullanici_yedekleri == []
    assert len(list((hedef / "tools").glob("a.py.kullanici_*.yedek"))) == 1
    # yeni bir düzenleme yeniden yedeklenir
    _yaz(hedef, "tools/a.py", "ikinci duzenleme\n")
    assert len(guncelle.hazirla(hedef, hedef_surum="0.2.0").kullanici_yedekleri) == 1


def test_yarim_hazirla_farkli_surumde_de_duzenleme_yedeklenir_yeni_surum_dosyasi_yedeklenmez(tmp_path: Path):
    hedef = _kurulum(tmp_path, {"tools/a.py": "v1\n", "tools/b.py": "b1\n"})
    guncelle.hazirla(hedef, hedef_surum="0.2.0")
    # NSIS v2'yi çıkardı: b.py yeni sürüm içeriği + yeni manifest; kullanıcı a.py'yi de düzenlemişti
    v2 = tmp_path / "v2"
    _paket(v2, "0.2.0", {"tools/a.py": "v1\n", "tools/b.py": "b2\n"})
    _yaz(hedef, "tools/b.py", "b2\n")
    (hedef / mf.MANIFEST_DOSYASI).write_bytes((v2 / mf.MANIFEST_DOSYASI).read_bytes())
    _yaz(hedef, "tools/a.py", "benim\n")
    sonuc = guncelle.hazirla(hedef, hedef_surum="0.3.0")
    assert [k["yol"] for k in sonuc.kullanici_yedekleri] == ["tools/a.py"]
    assert not list((hedef / "tools").glob("b.py.*yedek"))


# ---------------------------------------------------------------- ORTA-2
def test_kaldir_kullanicinin_kendi_venvi_korunur_ve_raporlanir(tmp_path: Path, sahte_ev, capsys):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    _yaz(hedef, ".venv/pyvenv.cfg", "home = C:\\Python\\benim\n")
    _yaz(hedef, ".venv/Lib/site-packages/benim_paketim.py", "x")
    kaldir.calistir(hedef, sessiz=False, veri_sil=False)
    assert (hedef / ".venv" / "Lib" / "site-packages" / "benim_paketim.py").is_file()
    assert "kullanıcının kendi .venv" in capsys.readouterr().out


def test_kaldir_masa_isaretli_venv_silinir(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    _yaz(hedef, ".venv/pyvenv.cfg", "home = x\n")
    _yaz(hedef, f".venv/{ka.VENV_ISARETI}", "masa\n")
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert not (hedef / ".venv").exists()


def test_kaldir_home_gomulu_runtimea_bagliysa_isaretsiz_eski_venv_silinir(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    (hedef / "runtime" / "python").mkdir(parents=True)
    _yaz(hedef, ".venv/pyvenv.cfg", f"home = {hedef / 'runtime' / 'python'}\n")
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert not (hedef / ".venv").exists()


def test_kaldir_runtime_python_olmayan_eski_kurulumda_isaretsiz_venv_korunur(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    _yaz(hedef, ".venv/pyvenv.cfg", f"home = {sys.base_prefix}\n")  # runtime yok, sistem Python'a bağlı
    kaldir.calistir(hedef, sessiz=True, veri_sil=False)
    assert (hedef / ".venv" / "pyvenv.cfg").is_file()


def test_kaldir_venv_junction_ise_hedefine_dokunulmaz(tmp_path: Path, sahte_ev):
    hedef = _kurulum(tmp_path, {"tools/arac.py": "b\n"})
    dis = tmp_path / "dis venv"
    _yaz(dis, "pyvenv.cfg", "home = x\n")
    _yaz(dis, ka.VENV_ISARETI, "masa\n")
    mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(hedef / ".venv"), str(dis)],
                        capture_output=True, text=True, errors="replace", creationflags=GIZLI)
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        kaldir.calistir(hedef, sessiz=True, veri_sil=False)
        assert (dis / "pyvenv.cfg").is_file() and (dis / ka.VENV_ISARETI).is_file()
    finally:
        if os.path.lexists(hedef / ".venv"):
            os.rmdir(hedef / ".venv")


# ---------------------------------------------------------------- ORTA-3 (gerçek makensis)
SABLON = r"""
Unicode true
!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh
!define VERSION "0.2.0"
Var UpdateMode
Var DeleteAppDataCheckboxState
!define MASA_HAZIRLA_DIR "{hazirla}"
!include "{hooks}"
Name "masa-hook-python-yok"
OutFile "{cikti}"
RequestExecutionLevel user
InstallDir "$TEMP\masa-hook-python-yok"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
Section Install
  StrCpy $UpdateMode "1"
  SetOutPath $INSTDIR
  !insertmacro NSIS_HOOK_PREINSTALL
  FileOpen $1 "$INSTDIR\yazildi.txt" w
  FileClose $1
SectionEnd
"""


def test_nsis_guncellemede_python_yoksa_sessizce_atlanmaz_hicbir_sey_yazilmadan_cikis_7(tmp_path: Path):
    import shutil

    if not MAKENSIS.is_file():
        pytest.fail(f"makensis yok ({MAKENSIS})")
    hazirla_dir = tmp_path / "hazirla"
    hazirla_dir.mkdir()
    for ad in derle.HAZIRLA_BETIKLERI:
        shutil.copy2(REPO / "tools" / ad, hazirla_dir / ad)
    nsi = tmp_path / "pyyok.nsi"
    exe = tmp_path / "pyyok.exe"
    nsi.write_text(SABLON.format(hazirla=hazirla_dir, hooks=HOOKS, cikti=exe), encoding="utf-8-sig")
    r = subprocess.run([str(MAKENSIS), "/V2", str(nsi)], capture_output=True, text=True, errors="replace",
                       creationflags=GIZLI, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    hedef = tmp_path / "Çağrı Öz" / "Masa"  # runtime\python da .venv de yok (bozuk/eski kurulum)
    (hedef / "data").mkdir(parents=True)
    (hedef / ".masa-kurulum").write_text("masa 0.1.0\n", encoding="utf-8")
    (hedef / "masa.toml").write_text("[paths]\nvault_root = 'D:/benim'\n", encoding="utf-8")
    calis = subprocess.run(f'"{exe}" /S /D={hedef}', env=dict(os.environ), creationflags=GIZLI, timeout=120)
    assert calis.returncode == 7
    assert not (hedef / "yazildi.txt").exists()
    assert (hedef / "masa.toml").read_text(encoding="utf-8") == "[paths]\nvault_root = 'D:/benim'\n"


# ---------------------------------------------------------------- DÜŞÜK-1 / DÜŞÜK-2
def test_nsis_dizge_dolar_ve_tirnak_kacirilir():
    assert derle.nsis_dizge(r"C:\a$b\c") == r"C:\a$$b\c"
    assert derle.nsis_dizge('C:\\a"b') == 'C:\\a$\\"b'
    assert derle.nsis_dizge(r"C:\Çağrı Öz\Masa") == r"C:\Çağrı Öz\Masa"
    with pytest.raises(OSError):
        derle.nsis_dizge("C:\\a\nb")


def test_hazirla_yolu_nsh_kacisli_yazilir_ve_dogrulanir(tmp_path: Path):
    root = tmp_path / "depo$1"
    (root / "tools").mkdir(parents=True)
    for ad in derle.HAZIRLA_BETIKLERI:
        (root / "tools" / ad).write_text("#", encoding="utf-8")
    tauri = root / "shell" / "src-tauri"
    (tauri / "windows").mkdir(parents=True)
    nsh = derle.hazirla_betikleri_hazirla(root, root / "data" / "kaynak", tauri)
    icerik = nsh.read_text(encoding="utf-8")
    assert "depo$$1" in icerik and "depo$1" not in icerik.replace("depo$$1", "")
    nsh.unlink()
    with pytest.raises(OSError):
        derle.nsh_dogrula(nsh)
    nsh.write_text("; bos\n", encoding="utf-8")
    with pytest.raises(OSError):
        derle.nsh_dogrula(nsh)


def test_hooks_nsh_tanimsiz_hazirla_dizininde_derleme_uyarisi_verir():
    metin = HOOKS.read_text(encoding="utf-8")
    i = metin.index('!include /NONFATAL')
    assert "!warning" in metin[i:i + 400]
