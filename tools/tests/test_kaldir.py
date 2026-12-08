"""tools/kaldir.py: yalnız tmp_path içinde sahte ev dizini ve sahte kurulum; gerçek ~/.claude'a dokunulmaz."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import kaldir  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="kaldir yalnız Windows")


@pytest.fixture()
def ortam(tmp_path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.setenv("APPDATA", str(ev / "AppData"))
    # Gerçek zamanlanmış görev sorgulanmasın / silinmesin.
    cagrilar: list[list[str]] = []

    gorev = {"cikti": None}  # None: görev yok; metin: Get-ScheduledTask eylem satırları

    def sahte(cmd, **_):
        cagrilar.append(list(cmd))
        if cmd[0] == "powershell.exe":
            if gorev["cikti"] is None:
                return subprocess.CompletedProcess(cmd, 1, "", "yok")
            return subprocess.CompletedProcess(cmd, 0, gorev["cikti"], "")
        if cmd[0] == "schtasks":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              cwd=str(tmp_path), stdin=subprocess.DEVNULL, timeout=60)

    monkeypatch.setattr(kaldir, "_calistir", sahte)
    kok = tmp_path / "Türkçe Klasör" / "Masa Kurulum"
    for d in ("tools", "daemon", "runtime", "data", ".venv/Scripts", "kurulum"):
        (kok / d).mkdir(parents=True)
    for ad in ("masa_hook.py", "masa_statusline.py"):
        (kok / "tools" / ad).write_bytes((REPO / "tools" / ad).read_bytes())
    (kok / "tools" / "__pycache__").mkdir()
    (kok / "tools" / "__pycache__" / "x.pyc").write_bytes(b"0")
    (kok / ".masa-kurulum").write_text("1", encoding="utf-8")
    (kok / "masa.exe").write_bytes(b"MZ")
    vault, code = tmp_path / "vault", tmp_path / "code"
    for d in (vault, code):
        d.mkdir()
        (d / "not.md").write_text("dokunma", encoding="utf-8")
    hesap2 = ev / ".claude-hesap2"
    hesap2.mkdir()
    (hesap2 / "kimlik.json").write_text("{}", encoding="utf-8")
    (kok / "masa.toml").write_text(
        f'[paths]\nvault_root = "{vault.as_posix()}"\ncode_root = "{code.as_posix()}"\n', encoding="utf-8")
    (kok / "masa.local.toml").write_text(
        f'[[accounts]]\nid = "a2"\ntool = "claude"\n[accounts.env]\nCLAUDE_CONFIG_DIR = "{hesap2.as_posix()}"\n',
        encoding="utf-8")
    gorev["cikti"] = f"{kok}\\.venv\\Scripts\\pythonw.exe|\"{kok}\\tools\\daily_brief.py\"|\n"
    return {"gorev": gorev, "ev": ev, "kok": kok, "vault": vault, "code": code, "hesap2": hesap2, "cagrilar": cagrilar,
            "tmp": tmp_path}


def _lnk_bytes(hedef: str, unicode: bool = False) -> bytes:
    """Asgari geçerli .lnk (HasLinkInfo + LocalBasePath); TargetIDList yok."""
    vol = b"\x10\x00\x00\x00" + b"\x03\x00\x00\x00" + b"\x00" * 4 + b"\x10\x00\x00\x00"
    ansi = hedef.encode("cp1252", errors="replace") + b"\x00"
    baslik = 0x24 if unicode else 0x1C
    vol_ofs = baslik
    base_ofs = vol_ofs + len(vol)
    suffix_ofs = base_ofs + len(ansi)
    govde = vol + ansi + b"\x00"
    uni_ofs = suffix_ofs + 1
    if unicode:
        govde += hedef.encode("utf-16-le") + b"\x00\x00" + b"\x00\x00"
    toplam = baslik + len(govde)
    li = (toplam.to_bytes(4, "little") + baslik.to_bytes(4, "little") + (1).to_bytes(4, "little")
          + vol_ofs.to_bytes(4, "little") + base_ofs.to_bytes(4, "little") + (0).to_bytes(4, "little")
          + suffix_ofs.to_bytes(4, "little"))
    if unicode:
        li += uni_ofs.to_bytes(4, "little") + (uni_ofs + len(hedef) * 2 + 2).to_bytes(4, "little")
    bas = (0x4C).to_bytes(4, "little") + b"\x00" * 16 + (2).to_bytes(4, "little") + b"\x00" * (0x4C - 24)
    return bas + li + govde


@pytest.mark.parametrize("unicode", [False, True])
def test_lnk_hedefi_okunur(tmp_path, unicode):
    f = tmp_path / "a.lnk"
    f.write_bytes(_lnk_bytes(r"C:\Masa Kurulum\masa.exe", unicode))
    assert kaldir.lnk_hedefi(f) == r"C:\Masa Kurulum\masa.exe"
    f.write_bytes(b"bozuk")
    assert kaldir.lnk_hedefi(f) is None



def test_bozuk_lnk_sonsuz_dongu_yok_ve_none(tmp_path):
    import random
    gecerli = _lnk_bytes(r"C:\Masa\masa.exe", True)
    adaylar = [gecerli[:n] for n in range(0, len(gecerli), 3)]  # her uzunlukta kesik
    adaylar.append(gecerli[:0x4C] + b"\x00" * 400)  # sıfırlarla dolu
    adaylar.append(b"\x4c\x00\x00\x00" + b"\x00" * 0x100)
    # unicode dizi sonlanmıyor: sonlandırıcıları ez
    adaylar.append(gecerli[:-4] + b"AB\x00A")
    rng = random.Random(7)
    for _ in range(300):
        b = bytearray(gecerli)
        for _ in range(rng.randint(1, 12)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        adaylar.append(bytes(b))
    adaylar.append(b"\x4c\x00\x00\x00" + rng.randbytes(2000))
    f = tmp_path / "b.lnk"
    basla = time.time()
    for ad in adaylar:
        f.write_bytes(ad)
        sonuc = kaldir.lnk_hedefi(f)
        assert sonuc is None or isinstance(sonuc, str)
    assert time.time() - basla < 20


def test_8_3_kisa_yol_uzun_yolla_eslesir(tmp_path):
    import ctypes
    uzun = tmp_path / "Çok Uzun Klasör Adı Burada" / "Masa Kurulum"
    uzun.mkdir(parents=True)
    (uzun / "masa.exe").write_bytes(b"MZ")
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(uzun / "masa.exe"), buf, 1024)
    kisa = buf.value
    if kisa.lower() == str(uzun / "masa.exe").lower():
        pytest.skip("8.3 kısa adlar kapalı")
    assert kaldir._metin_hedefte_mi(kisa, uzun)
    assert kaldir._metin_hedefte_mi(f'{kisa}|"{kisa}" --x|', uzun)
    assert not kaldir._metin_hedefte_mi(r"D:\Baska\masa.exe", uzun)


def test_gercek_lnk_okunur(tmp_path):
    f = tmp_path / "Türkçe gerçek.lnk"
    hedef = tmp_path / "Türkçe Klasör" / "masa.exe"
    hedef.parent.mkdir()
    hedef.write_bytes(b"MZ")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                        f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{f}'); $s.TargetPath='{hedef}'; $s.Save()"],
                       capture_output=True, timeout=60, creationflags=0x08000000)
    if r.returncode != 0 or not f.exists():
        pytest.skip("WScript.Shell ile .lnk üretilemedi")
    assert os.path.normcase(kaldir.lnk_hedefi(f)) == os.path.normcase(str(hedef))


def test_gorev_baska_yeri_gosteriyorsa_dokunulmaz(ortam):
    o = ortam
    o["gorev"]["cikti"] = r"C:\Python\pythonw.exe|D:\Gelistirici\code\masa\tools\daily_brief.py|" + "\n"
    kaldir.calistir(o["kok"], sessiz=True)
    assert not any(c[:2] == ["schtasks", "/Delete"] for c in o["cagrilar"])


def test_gorev_yoksa_silme_cagrilmaz(ortam):
    ortam["gorev"]["cikti"] = None
    kaldir.calistir(ortam["kok"], sessiz=True)
    assert not any(c[:2] == ["schtasks", "/Delete"] for c in ortam["cagrilar"])


@pytest.mark.parametrize("veri_sil", [False, True])
def test_kurulum_icindeki_vault_ve_code_silinmez(ortam, veri_sil, capsys):
    o = ortam
    kok = o["kok"]
    vault, code = kok / "vault", kok / "code"
    for d in (vault, code):
        (d / "__pycache__").mkdir(parents=True)
        (d / "not.md").write_text("dokunma", encoding="utf-8")
        (d / "__pycache__" / "x.pyc").write_bytes(b"0")
    (kok / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', encoding="utf-8")
    (kok / "masa.local.toml").unlink()
    kod = kaldir.calistir(kok, veri_sil=veri_sil)
    assert kod in (0, 3)
    for d in (vault, code):
        assert (d / "not.md").read_text(encoding="utf-8") == "dokunma"
        assert (d / "__pycache__" / "x.pyc").exists()
    assert not (kok / "runtime").exists() and not (kok / "tools").exists()
    cikti = capsys.readouterr().out
    assert "Elle silebilirsin" in cikti and str(vault) in cikti and str(code) in cikti


def test_data_icindeki_vault_veri_silde_korunur(ortam):
    kok = ortam["kok"]
    (kok / "data" / "vault").mkdir()
    (kok / "data" / "vault" / "kalmali.md").write_text("k", encoding="utf-8")
    (kok / "data" / "masa.db").write_text("db", encoding="utf-8")
    (kok / "masa.toml").write_text('[paths]\nvault_root = "data/vault"\ncode_root = "code"\n', encoding="utf-8")
    kaldir.calistir(kok, sessiz=True, veri_sil=True)
    assert (kok / "data" / "vault" / "kalmali.md").exists()
    assert not (kok / "data" / "masa.db").exists()


def test_kuru_icerdeki_vault_korunuyor_notu(ortam, capsys):
    kok = ortam["kok"]
    (kok / "vault").mkdir()
    (kok / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', encoding="utf-8")
    assert kaldir.calistir(kok, kuru=True) == 0
    assert "korunuyor (kurulum klasörü içinde" in capsys.readouterr().out and (kok / "vault").exists()


def _hook_kur(o) -> dict[str, Path]:
    kok, ev = o["kok"], o["ev"]
    ayarlar = {"ana": ev / ".claude" / "settings.json", "hesap2": o["hesap2"] / "settings.json"}
    for a in ayarlar.values():
        a.parent.mkdir(parents=True, exist_ok=True)
        a.write_text(json.dumps({"model": "x"}), encoding="utf-8")
        for betik, arg in (("masa_hook.py", "--install"), ("masa_statusline.py", "--install")):
            subprocess.run([sys.executable, str(kok / "tools" / betik), arg, "--settings", str(a)], check=True,
                           timeout=60, env=dict(os.environ))
        assert "masa" in a.read_text(encoding="utf-8").lower()
    agy = ev / ".gemini" / "config" / "hooks.json"
    agy.parent.mkdir(parents=True)
    agy.write_text(json.dumps({"vault-graf": {"SessionStart": [{"type": "command", "command": "python g.py"}]}}),
                   encoding="utf-8")
    subprocess.run([sys.executable, str(kok / "tools" / "masa_hook.py"), "--install-agy", "--hooks", str(agy)],
                   check=True, timeout=60)
    return {**ayarlar, "agy": agy}


def _mcp_yaz(o) -> Path:
    cj = o["ev"] / ".claude.json"
    py = str(o["kok"] / ".venv" / "Scripts" / "python.exe")
    cj.write_text(json.dumps({
        "numStartups": 3,
        "mcpServers": {
            "masa": {"type": "stdio", "command": py, "args": [str(o["kok"] / "tools" / "masa_mcp.py")]},
            "baska": {"type": "stdio", "command": "node", "args": ["x.js"]},
            "masa-baska-kurulum": {"type": "stdio", "command": r"D:\Baska\Masa\py.exe", "args": []},
        },
        "projects": {"p": {"mcpServers": {"masa": {"command": py, "args": []}}}},
    }), encoding="utf-8")
    return cj


def test_temizlik_hook_statusline_mcp_ve_dokunulmazlar(ortam, monkeypatch):
    o = ortam
    ayar = _hook_kur(o)
    cj = _mcp_yaz(o)
    lnk = o["ev"] / "Desktop" / "Masa.lnk"
    lnk.parent.mkdir(parents=True)
    lnk.write_bytes(_lnk_bytes(str(o["kok"] / "masa.exe")))
    yeni_lnk = lnk.with_name("Purrdesk.lnk")  # 0.4.2: yeni ad da aynı kuralla silinir
    yeni_lnk.write_bytes(_lnk_bytes(str(o["kok"] / "masa.exe"), unicode=True))
    baska = o["ev"] / "Start" / "Masa.lnk"  # geliştirici kurulumu: başka yeri gösterir
    baska.parent.mkdir()
    gelistirici = r"D:\Gelistirici\code\masa\masa.exe"
    baska.write_bytes(_lnk_bytes(gelistirici))
    programlar = o["ev"] / "Start" / "x" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    programlar.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(o["ev"] / "Start" / "x"))
    baska2 = programlar / "Masa.lnk"
    baska2.write_bytes(_lnk_bytes(gelistirici))

    kod = kaldir.calistir(o["kok"], sessiz=True, veri_sil=True)

    assert kod in (0, 3)
    for a in (ayar["ana"], ayar["hesap2"]):
        veri = json.loads(a.read_text(encoding="utf-8"))
        assert veri.get("model") == "x" and not veri.get("hooks") and "statusLine" not in veri
    agy = json.loads(ayar["agy"].read_text(encoding="utf-8"))
    assert "masa" not in agy and "vault-graf" in agy
    mcp = json.loads(cj.read_text(encoding="utf-8"))
    assert list(mcp["mcpServers"]) == ["baska", "masa-baska-kurulum"] and mcp["numStartups"] == 3
    assert mcp["projects"]["p"]["mcpServers"] == {}
    assert not lnk.exists() and not yeni_lnk.exists() and baska.exists() and baska2.exists()  # yalnız hedefi gösteren kısayol silinir
    assert ["schtasks", "/Delete", "/TN", "Masa_DailyBrief", "/F"] in o["cagrilar"]
    # silinenler
    for ad in ("data", "runtime", "tools", "daemon", "masa.toml", "masa.local.toml", ".masa-kurulum"):
        assert not (o["kok"] / ad).exists(), ad
    assert (o["kok"] / "masa.exe").exists()  # NSIS'in dosyası
    # dokunulmazlar
    assert (o["vault"] / "not.md").read_text(encoding="utf-8") == "dokunma"
    assert (o["code"] / "not.md").read_text(encoding="utf-8") == "dokunma"
    assert (o["hesap2"] / "kimlik.json").exists()


def test_veri_sil_yoksa_data_kalir(ortam):
    (ortam["kok"] / "data" / "masa.db").write_text("db", encoding="utf-8")
    kaldir.calistir(ortam["kok"], sessiz=True)
    assert (ortam["kok"] / "data" / "masa.db").exists()
    assert not (ortam["kok"] / "runtime").exists()


def test_elle_silebilirsin_listesi(ortam, capsys):
    kaldir.calistir(ortam["kok"])
    cikti = capsys.readouterr().out
    assert "Elle silebilirsin" in cikti and str(ortam["vault"]) in cikti and ".claude-hesap2" in cikti


def test_kuru_hicbir_sey_degistirmez(ortam):
    o = ortam
    _hook_kur(o)
    _mcp_yaz(o)

    def ozet():
        return {str(p.relative_to(o["tmp"])): (p.read_bytes() if p.is_file() else None)
                for p in sorted(o["tmp"].rglob("*"))}

    once = ozet()
    kod = kaldir.calistir(o["kok"], kuru=True, veri_sil=True)
    assert kod == 0
    assert ozet() == once
    assert not any(c[:2] == ["schtasks", "/Delete"] for c in o["cagrilar"])


@pytest.mark.parametrize("bozma", ["isaretsiz", "git"])
def test_isaretsiz_ve_git_reddedilir(ortam, bozma):
    kok = ortam["kok"]
    if bozma == "isaretsiz":
        (kok / ".masa-kurulum").unlink()
    else:
        (kok / ".git").mkdir()
    assert kaldir.calistir(kok, veri_sil=True) == 2
    assert (kok / "data").exists() and (kok / "tools" / "masa_hook.py").exists() and (kok / "masa.toml").exists()


def test_yasak_hedefler(ortam, monkeypatch):
    o = ortam
    # hedef vault_root'un kendisi / vault'u içeriyor / USERPROFILE'ı içeriyor / sürücü kökü
    (o["vault"] / ".masa-kurulum").write_text("1", encoding="utf-8")
    (o["vault"] / "masa.toml").write_text(f'[paths]\nvault_root = "{o["vault"].as_posix()}"\n', encoding="utf-8")
    assert kaldir.calistir(o["vault"]) == 2
    assert (o["vault"] / "not.md").exists()
    # ata klasör: altında vault bulunan bir kurulum
    ata = o["tmp"]
    (ata / ".masa-kurulum").write_text("1", encoding="utf-8")
    (ata / "masa.toml").write_text(f'[paths]\nvault_root = "{o["vault"].as_posix()}"\n', encoding="utf-8")
    assert kaldir.calistir(ata) == 2
    assert (o["vault"] / "not.md").exists()
    # USERPROFILE içeren hedef
    monkeypatch.setenv("USERPROFILE", str(o["kok"] / "alt"))
    (o["kok"] / "alt").mkdir()
    assert kaldir.calistir(o["kok"]) == 2
    # sürücü kökü
    kok = Path(os.path.abspath(o["kok"]).split(os.sep)[0] + os.sep)
    with pytest.raises(kaldir.Reddedildi):
        kaldir.guvenlik(kok)


def test_data_junction_hedefi_korunur(ortam):
    o = ortam
    gercek = o["tmp"] / "disarida"
    gercek.mkdir()
    (gercek / "kalmali.txt").write_text("kal", encoding="utf-8")
    data = o["kok"] / "data"
    data.rmdir()
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(data), str(gercek)], capture_output=True, text=True, errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    # data içine de normal dosya + iç junction
    kod = kaldir.calistir(o["kok"], sessiz=True, veri_sil=True)
    assert kod in (0, 3)
    assert not data.exists()
    assert (gercek / "kalmali.txt").read_text(encoding="utf-8") == "kal"


def test_ic_junction_izlenmez(ortam):
    o = ortam
    gercek = o["tmp"] / "claude-gercek"
    gercek.mkdir()
    (gercek / "oturum.jsonl").write_text("x", encoding="utf-8")
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(o["kok"] / "runtime" / "baglanti"), str(gercek)],
                       capture_output=True, text=True, errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    kaldir.calistir(o["kok"], sessiz=True)
    assert not (o["kok"] / "runtime").exists()
    assert (gercek / "oturum.jsonl").exists()


def test_yalniz_hedefteki_surec_kapanir(ortam, monkeypatch):
    o = ortam
    monkeypatch.setattr(kaldir, "_benim_agacim", lambda: {os.getpid()})  # test süreçleri bizim çocuğumuz
    betik = o["kok"] / "tools" / "uyku.py"
    betik.write_text("import time; time.sleep(120)", encoding="utf-8")
    disbetik = o["tmp"] / "baska.py"
    disbetik.write_text("import time; time.sleep(120)", encoding="utf-8")
    hedefteki = subprocess.Popen([sys.executable, str(betik)])
    disarida = subprocess.Popen([sys.executable, str(disbetik)])
    try:
        time.sleep(0.5)
        kuru = kaldir.surecleri_bul(o["kok"])
        assert hedefteki.pid in {p.pid for p in kuru} and disarida.pid not in {p.pid for p in kuru}
        kaldir.calistir(o["kok"], kuru=True, sessiz=True)
        assert hedefteki.poll() is None  # kuru: dokunmadı
        kaldir.calistir(o["kok"], sessiz=True)
        assert hedefteki.wait(timeout=10) is not None
        assert disarida.poll() is None
    finally:
        for p in (hedefteki, disarida):
            if p.poll() is None:
                p.kill()


def test_bozuk_claude_json_dokunulmaz(ortam):
    cj = ortam["ev"] / ".claude.json"
    cj.write_text("{bozuk", encoding="utf-8")
    kod = kaldir.calistir(ortam["kok"], sessiz=True)
    assert kod == 3 and cj.read_text(encoding="utf-8") == "{bozuk"
    assert not (ortam["kok"] / "runtime").exists()  # kaldırma yine sürdü
    assert (ortam["kok"] / ".masa-kurulum").exists()  # uyarı varken işaret kalır: yeniden çalıştırılabilir


def test_cli_cikis_kodu_reddedilince_2(ortam):
    (ortam["kok"] / ".masa-kurulum").unlink()
    r = subprocess.run([sys.executable, str(REPO / "tools" / "kaldir.py"), "--hedef", str(ortam["kok"]), "--kuru"],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 2 and "REDDEDİLDİ" in r.stderr


def test_parametre_olarak_hedef_gecen_dis_surec_sag_kalir(ortam, monkeypatch):
    o = ortam
    monkeypatch.setattr(kaldir, "_benim_agacim", lambda: {os.getpid()})
    dis = o["tmp"] / "yedek.py"
    dis.write_text("import time; time.sleep(120)", encoding="utf-8")
    p = subprocess.Popen([sys.executable, str(dis), "--hedef", str(o["kok"])])
    try:
        time.sleep(0.5)
        assert p.pid not in {x.pid for x in kaldir.surecleri_bul(o["kok"])}
        kaldir.calistir(o["kok"], sessiz=True)
        assert p.poll() is None
    finally:
        p.kill()


def _alt_kurulum(o, alt):
    alt.mkdir(parents=True)
    (alt / ".masa-kurulum").write_text("1", encoding="utf-8")
    (alt / "masa.toml").write_text(
        f'[paths]\nvault_root = "{o["vault"].as_posix()}"\ncode_root = "{o["code"].as_posix()}"\n', encoding="utf-8")
    (alt / "data").mkdir()


@pytest.mark.parametrize("yol", [("vault", "Masa"), ("vault", "derin", "Masa"),
                                 ("code", "alt", "Masa")])
def test_vault_veya_code_altindaki_alt_klasor_reddedilir(ortam, yol):
    o = ortam
    alt = o[yol[0]].joinpath(*yol[1:])
    _alt_kurulum(o, alt)
    assert kaldir.calistir(alt, veri_sil=True) == 2
    assert (alt / "data").exists()


def test_code_root_hemen_ust_izinli(ortam):
    o = ortam
    alt = o["code"] / "Masa"
    _alt_kurulum(o, alt)
    assert kaldir.calistir(alt, sessiz=True, veri_sil=True) in (0, 3)
    assert not (alt / "data").exists()


def test_unc_hedef_reddedilir():
    with pytest.raises(kaldir.Reddedildi, match="UNC"):
        kaldir.guvenlik(Path(r"\\sunucu\paylasim\Masa"))
    with pytest.raises(kaldir.Reddedildi, match="UNC"):
        kaldir.guvenlik(Path(r"\\sunucu\paylasim"))
