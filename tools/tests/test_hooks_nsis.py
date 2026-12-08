"""K2 hooks.nsh davranış testi: gerçek makensis ile küçük bir sınama kurulumcusu derlenir ve /S ile koşturulur.

Sınama kurulumcusu Tauri şablonunun Install bölümünü taklit eder (SetOutPath → PREINSTALL → [POSTINSTALL]);
kayıt defterine, kısayola, Başlat menüsüne dokunmaz. Reddedilen klasörlerde hiçbir şey yazılmadan çıkış 4 olmalı.
makensis, Tauri'nin ilk `derle.py --kurulum` derlemesinde indirdiği önbellekten alınır.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / "shell" / "src-tauri" / "windows" / "hooks.nsh"
MAKENSIS = Path(os.environ.get("LOCALAPPDATA", "")) / "tauri" / "NSIS" / "makensis.exe"
GIZLI = 0x08000000

SABLON = r"""
Unicode true
!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh
!define VERSION "0.0.0"
Var UpdateMode
Var DeleteAppDataCheckboxState
!include "{hooks}"
Name "masa-hook-sinama"
OutFile "{cikti}"
RequestExecutionLevel user
InstallDir "$TEMP\masa-hook-sinama"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
Section Install
  SetOutPath $INSTDIR
  !insertmacro NSIS_HOOK_PREINSTALL
  ReadEnvStr $0 MASA_SINAMA_IZ
  FileOpen $1 $0 w
  FileWriteUTF16LE $1 "$INSTDIR"
  FileClose $1
  {post}
SectionEnd
"""


def _derle(tmp: Path, post: bool) -> Path:
    if not MAKENSIS.is_file():
        pytest.fail(f"makensis yok ({MAKENSIS}); önce tools/derle.py --kurulum (Tauri NSIS'i indirir)")
    nsi = tmp / ("post.nsi" if post else "pre.nsi")
    exe = nsi.with_suffix(".exe")
    nsi.write_text(SABLON.format(hooks=HOOKS, cikti=exe, post="!insertmacro NSIS_HOOK_POSTINSTALL" if post else ""),
                   encoding="utf-8-sig")
    r = subprocess.run([str(MAKENSIS), "/V2", str(nsi)], capture_output=True, text=True, errors="replace",
                       creationflags=GIZLI, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    return exe


@pytest.fixture(scope="module")
def kurulumcu(tmp_path_factory) -> Path:
    return _derle(tmp_path_factory.mktemp("nsis"), post=False)


def _kos(exe: Path, hedef: str, iz: Path) -> int:
    env = dict(os.environ, MASA_SINAMA_IZ=str(iz))
    # /D en sonda ve tırnaksız olmalı (NSIS kuralı); boşluklu yol da böyle geçer
    r = subprocess.run(f'"{exe}" /S /D={hedef}', env=env, creationflags=GIZLI, timeout=120)
    return r.returncode


def _iz(iz: Path) -> str:
    return iz.read_bytes().decode("utf-16-le")


def _kisa_ad(yol: Path) -> str:
    import ctypes

    tampon = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(yol), tampon, 1024)
    return tampon.value


@pytest.mark.parametrize("ad", ["kok", "ev", "ev_sonda_ters_bolu", "ev_kisa_ad", "users", "windows_alti",
                                "belgeler", "appdata_local"])
def test_tehlikeli_klasor_reddedilir_cikis_4(kurulumcu: Path, tmp_path: Path, ad: str):
    ev = Path(os.environ["USERPROFILE"])
    hedefler = {
        "kok": "C:\\",
        "ev": str(ev),
        "ev_sonda_ters_bolu": str(ev) + "\\",
        "ev_kisa_ad": _kisa_ad(ev),
        "users": str(ev.parent),
        "windows_alti": os.path.join(os.environ["WINDIR"], "System32", "masa-yok"),
        "belgeler": str(ev / "Documents"),
        "appdata_local": os.environ["LOCALAPPDATA"],
    }
    iz = tmp_path / "iz.txt"
    kod = _kos(kurulumcu, hedefler[ad], iz)
    if ad == "kok":
        # NSIS sürücü kökünü /D'de kendisi geçersiz sayıp varsayılan klasöre düşer; köke asla kurmamalı
        assert kod == 4 or _iz(iz).rstrip("\\") not in ("C:", "c:")
        return
    assert kod == 4
    assert not iz.exists()
    assert not Path(hedefler["windows_alti"]).exists()


def test_bos_olmayan_yabanci_ve_git_klasoru_reddedilir(kurulumcu: Path, tmp_path: Path):
    yabanci = tmp_path / "Fotoğraflar İş"
    yabanci.mkdir()
    (yabanci / "aile.jpg").write_bytes(b"x")
    depo = tmp_path / "masa kopya"
    (depo / ".git").mkdir(parents=True)
    (depo / "masa.toml").write_text("", encoding="utf-8")
    iz = tmp_path / "iz.txt"
    assert _kos(kurulumcu, str(yabanci), iz) == 4
    assert _kos(kurulumcu, str(depo), iz) == 4
    assert not iz.exists()
    assert sorted(p.name for p in yabanci.iterdir()) == ["aile.jpg"]


def test_yeni_bos_ve_eski_masa_klasoru_kabul(kurulumcu: Path, tmp_path: Path):
    yeni = tmp_path / "Deneme İş" / "Masa"
    iz = tmp_path / "iz.txt"
    assert _kos(kurulumcu, str(yeni), iz) == 0
    assert _iz(iz) == str(yeni)
    iz.unlink()
    eski = tmp_path / "Eski Masa"
    (eski / "data").mkdir(parents=True)
    (eski / "masa.toml").write_text("", encoding="utf-8")
    (eski / "masa.local.toml").write_text("", encoding="utf-8")
    assert _kos(kurulumcu, str(eski), iz) == 0
    iz.unlink()
    (eski / "masa.toml").unlink()
    (eski / ".masa-kurulum").write_text("masa 0.1.0\n", encoding="utf-8")
    assert _kos(kurulumcu, str(eski), iz) == 0


def test_postinstall_hatasi_sessiz_kipte_cikis_5(tmp_path: Path):
    """runtime\\python yok → kurulum_adim çalışamaz → /S'de de sıfır olmayan çıkış (5)."""
    exe = _derle(tmp_path, post=True)
    iz = tmp_path / "iz.txt"
    assert _kos(exe, str(tmp_path / "Masa"), iz) == 5
    assert _iz(iz) == str(tmp_path / "Masa")  # PREINSTALL geçti, hata POSTINSTALL'dan


GUNCELLEME_SABLON = r"""
Unicode true
!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh
!define VERSION "0.2.0"
Var UpdateMode
Var DeleteAppDataCheckboxState
{ek}
!include "{hooks}"
Name "masa-hook-guncelle-sinama"
OutFile "{cikti}"
RequestExecutionLevel user
InstallDir "$TEMP\masa-hook-guncelle"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
Section Install
  StrCpy $UpdateMode "1"
  SetOutPath $INSTDIR
  !insertmacro NSIS_HOOK_PREINSTALL
  ReadEnvStr $0 MASA_SINAMA_V2_MANIFEST
  ${{If}} $0 != ""
    CopyFiles /SILENT $0 "$INSTDIR\manifest.json"
  ${{EndIf}}
  !insertmacro NSIS_HOOK_POSTINSTALL
SectionEnd
"""


def test_guncelleme_kipinde_nsis_guncelle_py_cagirir(tmp_path: Path):
    """U2: $UpdateMode == 1 iken PREINSTALL (--hazirla) ve POSTINSTALL (--yerinde) gerçek NSIS exe ile çalışır."""
    import json
    import shutil
    import sys
    import sqlite3
    import sys

    sys.path.insert(0, str(REPO / "tools"))
    import manifest as mf

    if not MAKENSIS.is_file():
        pytest.fail(f"makensis yok ({MAKENSIS})")

    nsi = tmp_path / "update.nsi"
    exe = tmp_path / "update.exe"
    nsi.write_text(GUNCELLEME_SABLON.format(hooks=HOOKS, cikti=exe, ek=""), encoding="utf-8-sig")
    r = subprocess.run([str(MAKENSIS), "/V2", str(nsi)], capture_output=True, text=True, errors="replace",
                       creationflags=GIZLI, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]

    hedef = tmp_path / "Çağrı Öz" / "Masa"
    (hedef / "tools").mkdir(parents=True)
    (hedef / "daemon" / "src").mkdir(parents=True)
    (hedef / "data").mkdir(parents=True)
    for ad in ("manifest.py", "guncelle_sistem.py", "guncelle_kutuk.py", "guncelle.py"):
        shutil.copy2(REPO / "tools" / ad, hedef / "tools" / ad)
    # POSTINSTALL sonundaki kurulum_adim.py çağrısını hafif saplama yap (sadece 0 dönsün)
    (hedef / "tools" / "kurulum_adim.py").write_text(
        (REPO / "tools" / "kurulum_adim.py").read_text(encoding="utf-8").replace(
            '    if args.komut == "kur":\n        return kur(args.hedef, args.surum)',
            '    if args.komut == "kur":\n        return 0',
        ),
        encoding="utf-8",
    )
    (hedef / ".masa-kurulum").write_text("masa 0.1.0\n", encoding="utf-8")
    (hedef / "masa.local.toml").write_text("yerel = true\n", encoding="utf-8")
    (hedef / "tools" / "benim.py").write_text("# benim\n", encoding="utf-8")
    (hedef / "daemon" / "src" / "a.py").write_text("v1", encoding="utf-8")
    (hedef / "daemon" / "src" / "artik_v1.py").write_text("sil", encoding="utf-8")

    db = hedef / "data" / "masa.db"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE t (x INT)")
    c.execute("INSERT INTO t VALUES (42)")
    c.commit()
    c.close()

    m1 = {
        "$schema": mf.SCHEMA_ID,
        "version": "0.1.0",
        "files": {
            "daemon/src/a.py": {"sha256": mf.sha256_dosya(hedef / "daemon/src/a.py"), "size": 2},
            "daemon/src/artik_v1.py": {"sha256": mf.sha256_dosya(hedef / "daemon/src/artik_v1.py"), "size": 3},
        },
        "protected_paths": list(mf.VARSAYILAN_KORUNAN),
        "managed_directories": list(mf.VARSAYILAN_YONETILEN),
    }
    mf.manifest_yaz(hedef / mf.MANIFEST_DOSYASI, m1)

    m2_yol = tmp_path / "v2_manifest.json"
    m2 = {
        "$schema": mf.SCHEMA_ID,
        "version": "0.2.0",
        "files": {
            "daemon/src/a.py": {"sha256": mf.sha256_dosya(hedef / "daemon/src/a.py"), "size": 2},
        },
        "protected_paths": list(mf.VARSAYILAN_KORUNAN),
        "managed_directories": list(mf.VARSAYILAN_YONETILEN),
    }
    m2_yol.write_text(json.dumps(m2), encoding="utf-8")

    (hedef / "runtime").mkdir(parents=True)
    rt_bag = hedef / "runtime" / "python"
    mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(rt_bag), sys.base_prefix],
                        capture_output=True, text=True, errors="replace", creationflags=GIZLI)
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        env = dict(os.environ, MASA_SINAMA_V2_MANIFEST=str(m2_yol))
        calis = subprocess.run(f'"{exe}" /S /D={hedef}', env=env, creationflags=GIZLI, timeout=120)
        assert calis.returncode == 0
        # v1 yetimi silindi, SQLite yedeği alındı, kullanıcı dosyaları korundu, kütük tamamlandı
        assert not (hedef / "daemon" / "src" / "artik_v1.py").exists()
        assert (hedef / "tools" / "benim.py").read_text(encoding="utf-8") == "# benim\n"
        assert (hedef / "masa.local.toml").read_text(encoding="utf-8") == "yerel = true\n"
        assert list((hedef / "data" / "yedek").glob("masa.db.v0.1.0_*.bak"))
        kutuk = json.loads((hedef / "data" / "kurulum" / "guncelleme.json").read_text(encoding="utf-8"))
        assert kutuk["durum"] == "tamamlandi"
        assert kutuk["yeni_surum"] == "0.2.0"
    finally:
        if rt_bag.exists():
            os.rmdir(rt_bag)


def test_u2_oncesi_kurulumda_paketten_gelen_hazirla_calisir(tmp_path: Path):
    """ORTA-1: hedefte tools\\guncelle.py yokken PREINSTALL yeni paketin betiğini ($PLUGINSDIR) çalıştırır;
    kullanıcının düzenlediği masa.toml ezilmeden yedeklenir."""
    import shutil
    import sys

    if not MAKENSIS.is_file():
        pytest.fail(f"makensis yok ({MAKENSIS})")
    hazirla_dir = tmp_path / "hazirla"
    hazirla_dir.mkdir()
    for ad in ("manifest.py", "guncelle_sistem.py", "guncelle_kutuk.py", "kurulum_adim.py", "guncelle.py"):
        shutil.copy2(REPO / "tools" / ad, hazirla_dir / ad)
    nsi = tmp_path / "update_u2_oncesi.nsi"
    exe = tmp_path / "update_u2_oncesi.exe"
    nsi.write_text(GUNCELLEME_SABLON.format(hooks=HOOKS, cikti=exe, ek=f'!define MASA_HAZIRLA_DIR "{hazirla_dir}"'),
                   encoding="utf-8-sig")
    r = subprocess.run([str(MAKENSIS), "/V2", str(nsi)], capture_output=True, text=True, errors="replace",
                       creationflags=GIZLI, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]

    hedef = tmp_path / "Çağrı Öz" / "Masa"
    (hedef / "tools").mkdir(parents=True)
    (hedef / "runtime").mkdir()
    (hedef / ".masa-kurulum").write_text("masa 0.1.0\n", encoding="utf-8")
    (hedef / "masa.toml").write_text("[paths]\nvault_root = 'D:/benim'\n", encoding="utf-8")
    (hedef / "tools" / "kurulum_adim.py").write_text(
        (REPO / "tools" / "kurulum_adim.py").read_text(encoding="utf-8").replace(
            '    if args.komut == "kur":\n        return kur(args.hedef, args.surum)',
            '    if args.komut == "kur":\n        return 0',
        ),
        encoding="utf-8",
    )
    assert not (hedef / "tools" / "guncelle.py").exists()
    rt_bag = hedef / "runtime" / "python"
    mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(rt_bag), sys.base_prefix],
                        capture_output=True, text=True, errors="replace", creationflags=GIZLI)
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        calis = subprocess.run(f'"{exe}" /S /D={hedef}', env=dict(os.environ), creationflags=GIZLI, timeout=120)
        assert calis.returncode == 0
        yedekler = list(hedef.glob("masa.toml.kullanici_*.yedek"))
        assert len(yedekler) == 1
        assert "D:/benim" in yedekler[0].read_text(encoding="utf-8")
        assert (hedef / "data" / "kurulum" / "guncelleme.json").is_file()
    finally:
        if rt_bag.exists():
            os.rmdir(rt_bag)


def test_preuninstall_python_izole_ve_argv_dogru(tmp_path: Path):
    """Bulgu 8: PREUNINSTALL kaldir.py'yi -I ile çağırır (dış PYTHON*, kullanıcı site, cwd gölge modülü yok);
    .venv site-packages yalnız argümanla eklenir ve betiğin argv'si bozulmaz. Makro metnindeki -c kodu gerçekten koşturulur."""
    import json
    import re
    import sys

    metin = HOOKS.read_text(encoding="utf-8")
    makro = metin[metin.index("!macro NSIS_HOOK_PREUNINSTALL"):]
    makro = makro[:makro.index("!macroend")]
    assert "SetEnvironmentVariable" not in makro  # dış PYTHONPATH/HOME ayarı yok; izolasyon -I ile
    satir = next(s for s in makro.splitlines() if "nsExec::ExecToLog" in s and "kaldir.py" in s)
    assert '"$2" -I -X utf8 -c "' in satir
    kod = re.search(r'-c "([^"]+)"', satir).group(1)

    site = tmp_path / "site-packages"
    golge = tmp_path / "calisma"
    dis = tmp_path / "dis-pythonpath"
    for d, kaynak in ((site, "site"), (golge, "cwd"), (dis, "pythonpath")):
        d.mkdir()
        (d / "masa_sinama_mod.py").write_text(f"KAYNAK = {kaynak!r}\n", encoding="utf-8")
    betik = tmp_path / "araçlar" / "kaldir.py"
    betik.parent.mkdir()
    cikti = tmp_path / "sonuc.json"
    betik.write_text("import json, sys, masa_sinama_mod\n"
                     f"json.dump({{'argv': sys.argv[1:], 'kaynak': masa_sinama_mod.KAYNAK, 'ad': __name__}}, open({str(cikti)!r}, 'w'))\n",
                     encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(dis), "PYTHONSTARTUP": str(golge / "masa_sinama_mod.py"), "PYTHONWARNINGS": "error"}
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", kod, str(site), str(betik), "--hedef", "C:/Masa Kur", "--sessiz"],
                       cwd=golge, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    d = json.loads(cikti.read_text(encoding="utf-8"))
    assert d == {"argv": ["--hedef", "C:/Masa Kur", "--sessiz"], "kaynak": "site", "ad": "__main__"}


# ---------------------------------------------------------------- 0.4.2 Masa -> Purrdesk ad geçişi
ADGECIS_SABLON = r"""
Unicode true
!include MUI2.nsh
!include FileFunc.nsh
!include LogicLib.nsh
!define VERSION "0.4.2"
Var UpdateMode
Var DeleteAppDataCheckboxState
!define PURRDESK_TAURI_VARSAYILAN "{tauri}"
!define PURRDESK_KAYIT "{kayit_yeni}"
!define MASA_ESKI_KAYIT "{kayit_eski}"
!define MASA_ESKI_KLASOR "{eski}"
!define PURRDESK_YENI_KLASOR "{yeni}"
!include "{hooks}"
Name "purrdesk-adgecis-sinama"
OutFile "{cikti}"
RequestExecutionLevel user
InstallDir "${{PURRDESK_TAURI_VARSAYILAN}}"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
Section Install
  SetOutPath $INSTDIR
  !insertmacro NSIS_HOOK_PREINSTALL
  ReadEnvStr $0 MASA_SINAMA_IZ
  FileOpen $1 $0 w
  FileWriteUTF16LE $1 "$INSTDIR"
  FileClose $1
  {post}
SectionEnd
"""


@pytest.fixture()
def adgecis(tmp_path: Path):
    import uuid
    import winreg

    kok = rf"Software\PurrdeskSinama-{uuid.uuid4().hex}"
    y = {"tauri": tmp_path / "LocalAppData" / "Purrdesk", "eski": tmp_path / "Ev İş" / "Masa",
         "yeni": tmp_path / "Ev İş" / "Purrdesk", "kayit_yeni": kok + r"\Purrdesk\Purrdesk",
         "kayit_eski": kok + r"\Masa\Masa", "kok": kok, "tmp": tmp_path}

    def derle(post: str = "") -> Path:
        nsi = tmp_path / "adgecis.nsi"
        exe = nsi.with_suffix(".exe")
        nsi.write_text(ADGECIS_SABLON.format(hooks=HOOKS, cikti=exe, post=post, **{k: y[k] for k in (
            "tauri", "eski", "yeni", "kayit_yeni", "kayit_eski")}), encoding="utf-8-sig")
        r = subprocess.run([str(MAKENSIS), "/V2", str(nsi)], capture_output=True, text=True, errors="replace",
                           creationflags=GIZLI, timeout=120)
        assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
        return exe

    def kayit(anahtar: str, deger: str) -> None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, y[anahtar]) as h:
            winreg.SetValueEx(h, "", 0, winreg.REG_SZ, deger)

    def kos(exe: Path) -> tuple[int, str]:
        iz = tmp_path / "iz.txt"
        iz.unlink(missing_ok=True)
        r = subprocess.run(f'"{exe}" /S', env=dict(os.environ, MASA_SINAMA_IZ=str(iz)), creationflags=GIZLI,
                           timeout=120)
        return r.returncode, (_iz(iz) if iz.exists() else "")

    y.update(derle=derle, kayit=kayit, kos=kos)
    try:
        yield y
    finally:
        import contextlib

        for alt in (r"\Purrdesk\Purrdesk", r"\Purrdesk", r"\Masa\Masa", r"\Masa", ""):
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, kok + alt)


def test_adgecis_kurulu_masa_yerinde_benimsenir_degilse_yeni_klasor(adgecis):
    y = adgecis
    exe = y["derle"]()
    # 1) kayıt yok, eski klasör yok: yeni kurulum %USERPROFILE%\Purrdesk
    assert y["kos"](exe) == (0, str(y["yeni"]))
    # 2) eski zip kurulumu (kayıtsız, masa.toml): yerinde benimsenir
    y["eski"].mkdir(parents=True)
    (y["eski"] / "masa.toml").write_text("", encoding="utf-8")
    assert y["kos"](exe) == (0, str(y["eski"]))
    # 3) özel yerdeki Masa kurulumu (kayıtta): klasör taşınmaz, orada yükseltilir
    ozel = y["tmp"] / "D sürücüsü" / "Araçlar" / "Masa"
    ozel.mkdir(parents=True)
    (ozel / ".masa-kurulum").write_text("masa 0.4.1\n", encoding="utf-8")
    (ozel / "data").mkdir()
    y["kayit"]("kayit_eski", str(ozel))
    assert y["kos"](exe) == (0, str(ozel))
    assert (ozel / "data").is_dir() and (ozel / ".masa-kurulum").is_file()
    # 4) kayıt bayat (klasör silinmiş): eski zip klasörüne düşer
    y["kayit"]("kayit_eski", str(y["tmp"] / "yok" / "Masa"))
    assert y["kos"](exe) == (0, str(y["eski"]))
    # 5) Purrdesk kaydı varsa makro karışmaz (şablonun RestorePreviousInstallLocation'ı geçerli)
    y["kayit"]("kayit_yeni", str(y["yeni"]))
    assert y["kos"](exe)[1] == str(y["tauri"])


def test_adgecis_postinstall_ad_gecisi_cagirir_sonra_kurulum_adim(adgecis):
    """POSTINSTALL ad_gecisi.py'yi kurulum_adim'dan ÖNCE, izole Python ve NSIS yollarıyla çağırır; hatası ölümcül değil."""
    import sys

    y = adgecis
    hedef = y["eski"]
    (hedef / "tools").mkdir(parents=True)
    (hedef / ".masa-kurulum").write_text("masa 0.4.1\n", encoding="utf-8")
    sira = y["tmp"] / "sira.txt"
    kayit = ("import sys, pathlib\n"
             f"p = pathlib.Path({str(sira)!r})\n"
             "with p.open('a', encoding='utf-8') as f: f.write(pathlib.Path(sys.argv[0]).name + '|' + '|'.join(sys.argv[1:]) + chr(10))\n")
    (hedef / "tools" / "ad_gecisi.py").write_text(kayit + "sys.exit(3)\n", encoding="utf-8")
    (hedef / "tools" / "kurulum_adim.py").write_text(kayit + "sys.exit(0)\n", encoding="utf-8")
    rt_bag = hedef / "runtime" / "python"
    rt_bag.parent.mkdir()
    mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(rt_bag), sys.base_prefix],
                        capture_output=True, text=True, errors="replace", creationflags=GIZLI)
    assert mk.returncode == 0, mk.stdout + mk.stderr
    try:
        exe = y["derle"]("!insertmacro NSIS_HOOK_POSTINSTALL")
        kod, yer = y["kos"](exe)
        assert (kod, yer) == (0, str(hedef))  # ad_gecisi çıkış 3: kurulum sürer
        satirlar = sira.read_text(encoding="utf-8").splitlines()
        assert [s.split("|")[0] for s in satirlar] == ["ad_gecisi.py", "kurulum_adim.py"]
        arg = satirlar[0].split("|")[1:]
        assert arg[:2] == ["--hedef", str(hedef)]
        assert arg[2] == "--masaustu" and arg[4] == "--programlar" and Path(arg[3]).is_dir() and Path(arg[5]).is_dir()
    finally:
        if rt_bag.exists():
            os.rmdir(rt_bag)
