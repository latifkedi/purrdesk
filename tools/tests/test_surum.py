"""Sürüm aracı (tools/surum.py) ve derle.py sürüm artırma testleri."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import derle  # noqa: E402
import surum as sm  # noqa: E402

REPO = TOOLS.parent


def _kopya(tmp: Path) -> Path:
    """Gerçek sürüm kopyası dosyalarını geçici köke aynı yollarla kopyalar (bayt bayt)."""
    for rel in {h[0] for h in sm.HEDEFLER} | {"VERSION"}:
        hedef = tmp / rel
        hedef.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, hedef)
    return tmp


def test_depo_tutarli():
    assert sm.kontrol(REPO) == []
    assert sm.gecerli(sm.oku(REPO))


def test_ata_tum_kopyalar_ve_crlf_korunur(tmp_path):
    kok = _kopya(tmp_path)
    onceki = {rel: (kok / rel).read_bytes() for rel, _ in sm.HEDEFLER}
    sm.ata("9.8.7", kok)
    assert sm.kontrol(kok) == []
    assert (kok / "VERSION").read_text().strip() == "9.8.7"
    for rel, eski in onceki.items():
        yeni = (kok / rel).read_bytes()
        assert (b"\r\n" in eski) == (b"\r\n" in yeni), rel  # satır sonu türü değişmedi
        assert yeni.count(b"\n") == eski.count(b"\n"), rel
    assert json.loads((kok / "shell/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"] == "9.8.7"
    json.loads((kok / "ui/package-lock.json").read_text(encoding="utf-8"))


def test_cargo_lock_yalniz_masa_shell(tmp_path):
    kok = _kopya(tmp_path)
    lock = kok / "shell/src-tauri/Cargo.lock"
    onceki = lock.read_bytes().decode()
    sm.ata("5.5.5", kok)
    sonra = lock.read_bytes().decode()
    fark = [(a, b) for a, b in zip(onceki.splitlines(), sonra.splitlines()) if a != b]
    assert len(fark) == 1 and fark[0][1] == 'version = "5.5.5"'
    i = sonra.index('name = "masa-shell"')
    assert 'version = "5.5.5"' in sonra[i : i + 60]


@pytest.mark.parametrize("tur,beklenen", [("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0")])
def test_artir(tur, beklenen):
    assert sm.artir("1.2.3", tur) == beklenen


def test_artir_on_surum_reddedilir():
    with pytest.raises(sm.SurumHatasi):
        sm.artir("0.2.0-beta.1", "patch")


@pytest.mark.parametrize("kotu", ["1.2", "01.2.3", "1.2.3.4", "v1.2.3", "1.2.3+build", "1.2.3-", "1.2.3-01", "", "a.b.c", " 1.2.3", "1.2.3\n"])
def test_gecersiz_semver_reddedilir(kotu):
    assert not sm.gecerli(kotu)
    with pytest.raises(sm.SurumHatasi):
        sm.ayristir(kotu)


@pytest.mark.parametrize("iyi", ["0.2.0", "10.20.30", "0.2.0-beta.1", "1.0.0-rc.1", "1.0.0-0", "1.0.0-x-y.7"])
def test_gecerli_semver(iyi):
    assert sm.gecerli(iyi)


def test_on_surum_ata_ve_kontrol(tmp_path):
    kok = _kopya(tmp_path)
    sm.ata("0.2.0-beta.1", kok)
    assert sm.kontrol(kok) == []


def test_gecersiz_ata_hicbir_dosyayi_degistirmez(tmp_path):
    kok = _kopya(tmp_path)
    onceki = {rel: (kok / rel).read_bytes() for rel, _ in sm.HEDEFLER}
    with pytest.raises(sm.SurumHatasi):
        sm.ata("1.2", kok)
    assert {rel: (kok / rel).read_bytes() for rel, _ in sm.HEDEFLER} == onceki


def test_eksik_desen_yarim_yazmaz(tmp_path):
    kok = _kopya(tmp_path)
    (kok / "tools/masa_mcp.py").write_bytes(b"x = 1\r\n")
    onceki = {rel: (kok / rel).read_bytes() for rel, _ in sm.HEDEFLER}
    with pytest.raises(sm.SurumHatasi):
        sm.ata("3.3.3", kok)
    assert {rel: (kok / rel).read_bytes() for rel, _ in sm.HEDEFLER} == onceki
    assert any("masa_mcp" in s for s in sm.kontrol(kok))


def test_check_tutarsizlikta_cikis_1(tmp_path):
    kok = _kopya(tmp_path)
    p = kok / "daemon/pyproject.toml"
    p.write_bytes(p.read_bytes().replace(sm.oku(kok).encode(), b"0.0.9", 1))
    assert sm.main(["--check", "--root", str(kok)]) == 1
    assert sm.main(["--set", sm.oku(kok), "--root", str(kok)]) == 0
    assert sm.main(["--check", "--root", str(kok)]) == 0


def test_cli_gecersiz_ve_bump(tmp_path, capsys):
    kok = _kopya(tmp_path)
    assert sm.main(["--set", "abc", "--root", str(kok)]) == 1
    eski = sm.oku(kok)
    assert sm.main(["--bump", "patch", "--root", str(kok)]) == 0
    assert sm.oku(kok) != eski and sm.kontrol(kok) == []
    assert "→" in capsys.readouterr().out


def test_cli_alt_surec_depo_check():
    r = subprocess.run([sys.executable, str(TOOLS / "surum.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_daemon_surumu_dosyayla_ayni():
    ns: dict = {}
    exec((REPO / "daemon/src/masa_daemon/__init__.py").read_text(encoding="utf-8"), ns)
    assert ns["DAEMON_VERSION"] == sm.oku(REPO)


def test_derle_depo_surumu_VERSION_okur(tmp_path):
    (tmp_path / "VERSION").write_text("4.5.6\n", encoding="utf-8")
    assert derle._depo_surumu(tmp_path) == "4.5.6"


def test_surum_hazirla_artirir_ve_sabit_birakir(tmp_path):
    kok = _kopya(tmp_path)
    eski = sm.oku(kok)
    assert derle.surum_hazirla(kok, None) == (eski, eski)
    e, y = derle.surum_hazirla(kok, "patch")
    assert (e, y) == (eski, sm.artir(eski, "patch")) and sm.kontrol(kok) == []


def test_surum_hazirla_on_surum_ve_tutarsizlik_reddedilir(tmp_path):
    kok = _kopya(tmp_path)
    sm.ata("0.3.0-rc.1", kok)
    with pytest.raises(sm.SurumHatasi, match="ön sürüm"):
        derle.surum_hazirla(kok, "patch")
    sm.ata("0.3.0", kok)
    p = kok / "tools/masa_mcp.py"
    p.write_bytes(p.read_bytes().replace(b'SERVER_VERSION = "0.3.0"', b'SERVER_VERSION = "0.1.0"'))
    with pytest.raises(sm.SurumHatasi, match="tutarsız"):
        derle.surum_hazirla(kok, "patch")


def test_denetim_bom_kabul_ve_nsis_sinir(tmp_path):
    kok = _kopya(tmp_path)
    (kok / "VERSION").write_bytes(b"\xef\xbb\xbf" + sm.oku(REPO).encode() + b"\r\n")
    assert sm.oku(kok) == sm.oku(REPO)
    sm.nsis_uygun("65535.0.65535")
    for kotu in ("65536.0.0", "1.2.3-beta"):
        with pytest.raises(sm.SurumHatasi):
            sm.nsis_uygun(kotu)
    sm.ata("1.2.65535", kok)
    with pytest.raises(sm.SurumHatasi):
        derle.surum_hazirla(kok, "patch")
    assert sm.oku(kok) == "1.2.65535"  # sınır aşımında hiçbir şey yazılmaz


def test_denetim_kilit_eszamanli_ikinci_islem_reddedilir(tmp_path):
    kok = _kopya(tmp_path)
    with sm.kilit(kok):
        assert (kok / "VERSION.lock").exists()
        with pytest.raises(sm.SurumHatasi):
            derle.surum_hazirla(kok, "patch")
        assert sm.main(["--bump", "patch", "--root", str(kok)]) == 1
    assert not (kok / "VERSION.lock").exists()
    eski = sm.oku(kok)
    assert derle.surum_hazirla(kok, "patch")[0] == eski and not (kok / "VERSION.lock").exists()


def test_denetim_bayat_kilit_temizlenir(tmp_path):
    import os
    import time
    kok = _kopya(tmp_path)
    k = kok / "VERSION.lock"
    k.write_text("123")
    eski = time.time() - sm.KILIT_ESKI_S - 5
    os.utime(k, (eski, eski))
    with sm.kilit(kok):
        pass
    assert not k.exists()
