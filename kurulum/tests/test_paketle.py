"""P18 paketleme ve kurulum betikleri testleri."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
sys.path.insert(0, str(REPO_ROOT / "daemon" / "src"))

import iz_kapisi  # noqa: E402
import paketle as p18  # noqa: E402

SAHTE_KIMLIK = iz_kapisi.Kimlik(kullanicilar=("sahtekisi42",), vault_adlari=("sahte-kasa",), kaynak="test")
from masa_daemon.vault.cards import parse_card, read_note  # noqa: E402
from masa_daemon.vault.devir import parse_handoff  # noqa: E402


def _sahte_depo_kur(kok: Path, *, exe_ekle: bool = True) -> Path:
    if exe_ekle:
        exe = kok / "shell" / "src-tauri" / "target" / "release" / "masa.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"MZ\x00\x00SAHTE_EXE")

    (kok / "daemon" / "src" / "masa_daemon").mkdir(parents=True, exist_ok=True)
    (kok / "daemon" / "pyproject.toml").write_text('[project]\nname = "masa-daemon"\n', encoding="utf-8")
    (kok / "daemon" / "src" / "masa_daemon" / "__init__.py").write_text("", encoding="utf-8")
    (kok / "daemon" / "src" / "masa_daemon" / "app.py").write_text(
        '@app.get("/health")\ndef health():\n    return {"ok": True}\n',
        encoding="utf-8",
    )
    (kok / "daemon" / "src" / "masa_daemon" / "config.py").write_text(
        'DEFAULT_VAULT = "../vault"\n',
        encoding="utf-8",
    )
    (kok / "daemon" / "tests").mkdir(parents=True, exist_ok=True)
    (kok / "daemon" / "tests" / "test_dummy.py").write_text("def test_ok(): pass\n", encoding="utf-8")

    (kok / "migrations").mkdir(parents=True, exist_ok=True)
    (kok / "migrations" / "0001_init.sql").write_text("CREATE TABLE t (id INTEGER);\n", encoding="utf-8")

    (kok / "protocol" / "schema").mkdir(parents=True, exist_ok=True)
    (kok / "protocol" / "schema" / "health.json").write_text('{"type": "object"}\n', encoding="utf-8")

    (kok / "tools").mkdir(parents=True, exist_ok=True)
    (kok / "tools" / "masa_hook.py").write_text("# hook\n", encoding="utf-8")
    (kok / "tools" / "daily_brief.py").write_text("# brief\n", encoding="utf-8")
    (kok / "daemon" / "src" / "masa_collectors").mkdir(parents=True, exist_ok=True)
    (kok / "daemon" / "src" / "masa_collectors" / "__main__.py").write_text("", encoding="utf-8")
    (kok / "panels" / "gunluk-bakis").mkdir(parents=True, exist_ok=True)
    (kok / "panels" / "gunluk-bakis" / "panel.toml").write_text('name = "gunluk-bakis"\n', encoding="utf-8")
    (kok / "panels" / "gunluk-bakis" / "collect.py").write_text("# collect\n", encoding="utf-8")
    (kok / "panels" / "gunluk-bakis" / "__pycache__").mkdir(parents=True, exist_ok=True)
    (kok / "panels" / "gunluk-bakis" / "__pycache__" / "collect.cpython-314.pyc").write_bytes(b"x")

    # Gerçek kurulum/ klasörünü kopyala (tests hariç test edilecek)
    shutil.copytree(
        REPO_ROOT / "kurulum",
        kok / "kurulum",
        ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"),
    )
    (kok / "kurulum" / "tests").mkdir(parents=True, exist_ok=True)
    (kok / "kurulum" / "tests" / "test_ic.py").write_text("pass\n", encoding="utf-8")

    # Hariç tutulması gereken yasaklı klasör/dosyalar
    for yol in (
        "data/masa.db",
        "data/masa.db-wal",  # P21: notlar SQLite'ta; WAL/yedek de kişisel veri
        "data/backups/masa.db.v1.123.bak",
        "daemon/src/masa_daemon/yanlislikla.db",  # veri klasörü dışına düşmüş veritabanı kopyası
        "migrations/eski.db-shm",
        ".venv/Scripts/python.exe",
        "node_modules/pkg/index.js",
        "masa.local.toml",
        ".git/HEAD",
        "legacy/eski.py",
        ".omc/state.json",
        ".claude/settings.json",
    ):
        hedef = kok / yol
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_text("gizli\n", encoding="utf-8")

    return kok


def test_exe_yoksa_acik_hata(tmp_path: Path) -> None:
    depo = _sahte_depo_kur(tmp_path / "depo", exe_ekle=False)
    with pytest.raises(p18.PaketlemeHatasi, match="masa.exe bulunamadı"):
        p18.paketle(root=depo, cikti_dir=tmp_path / "cikti", zip_yolu=tmp_path / "paket.zip")


def test_gecerli_paketleme_ve_haric_tutma(tmp_path: Path) -> None:
    depo = _sahte_depo_kur(tmp_path / "depo")
    cikti = tmp_path / "dist" / "masa-kurulum"
    zip_yolu = tmp_path / "dist" / "masa-kurulum.zip"

    hedef_dir, hedef_zip = p18.paketle(root=depo, cikti_dir=cikti, zip_yolu=zip_yolu)

    assert hedef_dir.is_dir()
    assert hedef_zip.is_file()
    assert (hedef_dir / "masa.exe").is_file()
    assert (hedef_dir / "daemon" / "pyproject.toml").is_file()
    assert (hedef_dir / "daemon" / "src" / "masa_daemon" / "app.py").is_file()
    assert (hedef_dir / "migrations" / "0001_init.sql").is_file()
    assert (hedef_dir / "protocol" / "schema" / "health.json").is_file()
    assert (hedef_dir / "tools" / "masa_hook.py").is_file()
    assert (hedef_dir / "kurulum" / "kur.ps1").is_file()
    assert (hedef_dir / "kur.cmd").is_file()
    assert (hedef_dir / "BENIOKU.txt").is_file()

    # Hariç tutulanlar klasörde yok
    for yasak in (
        "data",
        ".venv",
        "node_modules",
        "masa.local.toml",
        ".git",
        "legacy",
        ".omc",
        ".claude",
        "daemon/tests",
        "kurulum/tests",
    ):
        assert not (hedef_dir / yasak).exists(), f"Hariç tutulmalıydı: {yasak}"

    # Zip içeriğini de doğrula
    with zipfile.ZipFile(hedef_zip, "r") as zf:
        adlar = set(zf.namelist())
    assert "masa-kurulum/masa.exe" in adlar
    assert "masa-kurulum/kurulum/kur.ps1" in adlar
    assert not any("/tests/" in a or "/.venv/" in a or "/data/" in a for a in adlar)
    assert not any(a.endswith((".db", ".db-wal", ".db-shm", ".bak")) for a in adlar)  # notlar/ayarlar sızmaz

    # masa.toml geçerli ve temiz
    toml_veri = tomllib.loads((hedef_dir / "masa.toml").read_text(encoding="utf-8"))
    assert toml_veri["paths"]["vault_root"] == "vault"
    assert toml_veri["daily_brief"]["ahbar_path"] == ""


@pytest.mark.parametrize(
    "icerik,beklenen",
    [
        ("kullanici: sahtekisi42", "kimlik-kullanici"),
        ("vault: C:/x/sahte-kasa", "kimlik-vault"),
        ("iletisim: ornek.kisi@example.com", "e-posta"),
        ("token = 'ghp_1234567890abcdefghij123456'", "GitHub token"),
    ],
)
def test_yasakli_icerik_tarayici_yakalar(tmp_path: Path, icerik: str, beklenen: str) -> None:
    depo = _sahte_depo_kur(tmp_path / "depo")
    (depo / "daemon" / "src" / "masa_daemon" / "sizinti.py").write_text(icerik, encoding="utf-8")
    cikti = tmp_path / "dist" / "masa-kurulum"
    zip_yolu = tmp_path / "dist" / "masa-kurulum.zip"

    with pytest.raises(p18.PaketlemeHatasi, match=beklenen):
        p18.paketle(root=depo, cikti_dir=cikti, zip_yolu=zip_yolu, kimlik=SAHTE_KIMLIK)

    assert not cikti.exists()
    assert not zip_yolu.exists()


def test_ps1_sozdizimi_ve_vault_iskeleti(tmp_path: Path) -> None:
    kur_ps1 = REPO_ROOT / "kurulum" / "kur.ps1"
    sablon_dir = REPO_ROOT / "kurulum" / "vault-sablon"
    hedef_vault = tmp_path / "TestVault"
    hedef_kod = tmp_path / "Kodlar"
    hedef_kurulum = tmp_path / "MasaKurulum"
    hedef_kurulum.mkdir()

    ps_exe = shutil.which("pwsh") or shutil.which("powershell")
    assert ps_exe is not None, "pwsh veya powershell bulunamadı"

    komut = (
        f"[ScriptBlock]::Create((Get-Content '{kur_ps1}' -Raw)) | Out-Null; "
        f". '{kur_ps1}' -YukleSadece; "
        f"Initialize-MasaVault -SablonDir '{sablon_dir}' -HedefVault '{hedef_vault}' "
        f"-KodKlasoru '{hedef_kod}' -Tarih '2026-11-16'; "
        f"Write-MasaLocalToml -HedefKlasor '{hedef_kurulum}' -VaultKlasoru '{hedef_vault}' -KodKlasoru '{hedef_kod}'"
    )
    res = subprocess.run([ps_exe, "-NoProfile", "-Command", komut], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"PowerShell hatası:\n{res.stderr}\n{res.stdout}"

    # Vault dosyaları oluştu mu ve Masa okuyucuları ile uyumlu mu?
    kart_yolu = hedef_vault / "projeler" / "Ornek Proje" / "Ornek Proje.md"
    devir_yolu = hedef_vault / "projeler" / "Ornek Proje" / "Ornek Proje - devir.md"
    assert kart_yolu.is_file()
    assert devir_yolu.is_file()
    assert (hedef_vault / "inbox.md").is_file()
    assert (hedef_vault / "00-ozet" / "Şimdi.md").is_file()
    assert (hedef_vault / "AGENTS.md").is_file()

    kart = parse_card(kart_yolu, read_note(kart_yolu))
    assert kart is not None
    assert kart.id == "ornek-proje"
    assert kart.status == "aktif"
    assert kart.folder is None  # örnek kart olmayan klasöre işaret etmez

    devir = parse_handoff(read_note(devir_yolu))
    assert devir.active_goal is not None

    # masa.local.toml geçerli TOML mi?
    local_toml = tomllib.loads((hedef_kurulum / "masa.local.toml").read_text(encoding="utf-8"))
    assert local_toml["paths"]["vault_root"] == hedef_vault.as_posix()
    assert local_toml["paths"]["code_root"] == hedef_kod.as_posix()
    # Port yazılmaz: kullanıcı başına otomatik (aynı PC'de iki kullanıcı çakışmasın)
    assert "port" not in local_toml.get("daemon", {})


def test_ps1_iskelet_yer_tutucularini_doldurur(tmp_path: Path) -> None:
    kur_ps1 = REPO_ROOT / "kurulum" / "kur.ps1"
    sablon_dir = REPO_ROOT / "kurulum" / "vault-sablon"
    hedef_vault = tmp_path / "Benim Vault ğüşıöç"
    hedef_kod = tmp_path / "Kodlar"
    ps_exe = shutil.which("pwsh") or shutil.which("powershell")
    assert ps_exe is not None, "pwsh veya powershell bulunamadı"
    komut = (
        f". '{kur_ps1}' -YukleSadece; "
        f"Initialize-MasaVault -SablonDir '{sablon_dir}' -HedefVault '{hedef_vault}' "
        f"-KodKlasoru '{hedef_kod}' -Tarih '2026-11-16' -Ad 'Çağrı Şen' -Dil 'tr'"
    )
    res = subprocess.run([ps_exe, "-NoProfile", "-Command", komut], capture_output=True, check=False)
    assert res.returncode == 0, res.stderr.decode("utf-8", "replace")
    for rel in ("00-ozet/Beni tanı.md", "sistem/AJAN-TALIMATI.md", "ozel/BENIOKU.md", "Dizin.md", "HARİTA.md", "log.md"):
        ham = (hedef_vault / rel).read_bytes()
        assert ham[:3] != bytes([0xEF, 0xBB, 0xBF]), f"BOM yazılmamalı: {rel}"
        metin = ham.decode("utf-8")
        assert "{{" not in metin and "}}" not in metin, f"doldurulmamış yer tutucu: {rel}"
    assert "Çağrı Şen" in (hedef_vault / "00-ozet/Beni tanı.md").read_text(encoding="utf-8")
    assert "sensitivity: E3" in (hedef_vault / "00-ozet/Beni tanı.md").read_text(encoding="utf-8")
    assert "sensitivity: E4" in (hedef_vault / "ozel/BENIOKU.md").read_text(encoding="utf-8")
    assert hedef_vault.as_posix() in (hedef_vault / "sistem/AJAN-TALIMATI.md").read_text(encoding="utf-8")
    assert not (hedef_vault / "_en").exists()

    # İngilizce (-Dil 'en') akışı da tüm yer tutucuları doldurur ve About me.md üretir.
    hedef_en = tmp_path / "English Vault"
    komut_en = (
        f". '{kur_ps1}' -YukleSadece; "
        f"Initialize-MasaVault -SablonDir '{sablon_dir}' -HedefVault '{hedef_en}' "
        f"-KodKlasoru '{hedef_kod}' -Tarih '2026-12-03' -Ad 'Alex' -Dil 'en'"
    )
    res_en = subprocess.run([ps_exe, "-NoProfile", "-Command", komut_en], capture_output=True, check=False)
    assert res_en.returncode == 0, res_en.stderr.decode("utf-8", "replace")
    about_txt = (hedef_en / "00-ozet/About me.md").read_text(encoding="utf-8")
    assert "Alex" in about_txt and "sensitivity: E3" in about_txt and "{{" not in about_txt
    assert "sensitivity: E4" in (hedef_en / "ozel/README.md").read_text(encoding="utf-8")


def test_paketlenmis_agacta_panels_ve_calisma_dosyalari_var(tmp_path: Path) -> None:
    depo = _sahte_depo_kur(tmp_path / "depo")
    hedef_dir, hedef_zip = p18.paketle(
        root=depo, cikti_dir=tmp_path / "dist" / "masa-kurulum", zip_yolu=tmp_path / "dist" / "p.zip"
    )
    for yol in (
        "panels/gunluk-bakis/panel.toml",
        "panels/gunluk-bakis/collect.py",
        "tools/daily_brief.py",
        "tools/masa_hook.py",
        "daemon/src/masa_collectors/__main__.py",
    ):
        assert (hedef_dir / yol).is_file(), f"pakette eksik: {yol}"
    assert not list((hedef_dir / "panels").rglob("__pycache__"))
    with zipfile.ZipFile(hedef_zip) as zf:
        adlar = set(zf.namelist())
    assert "masa-kurulum/panels/gunluk-bakis/panel.toml" in adlar
    assert "masa-kurulum/tools/daily_brief.py" in adlar


def test_gercek_depo_paketinde_panels_var(tmp_path: Path) -> None:
    """Gerçek depodan paketle: panels/ ve gerekli dosyalar sır taramasından geçerek pakette."""
    exe = tmp_path / "masa.exe"
    exe.write_bytes(b"MZ\x00\x00SAHTE")
    hedef_dir, _ = p18.paketle(
        root=REPO_ROOT, cikti_dir=tmp_path / "dist" / "k", zip_yolu=tmp_path / "dist" / "k.zip", exe_yolu=exe
    )
    assert (hedef_dir / "panels" / "gunluk-bakis" / "collect.py").is_file()
    assert (hedef_dir / "tools" / "daily_brief.py").is_file()
    assert (hedef_dir / "daemon" / "src" / "masa_collectors" / "__main__.py").is_file()


def test_gercek_agac_tarama_temiz(tmp_path: Path) -> None:
    """Gerçek depo ağacı (sahte exe ile) yasaklı desen taramasından sıfır bulguyla geçer."""
    exe = tmp_path / "masa.exe"
    exe.write_bytes(b"MZ\x00\x00SAHTE_EXE")
    cikti = tmp_path / "dist" / "masa-kurulum"
    hedef_dir, hedef_zip = p18.paketle(
        root=REPO_ROOT, cikti_dir=cikti, zip_yolu=tmp_path / "dist" / "masa-kurulum.zip", exe_yolu=exe
    )
    assert p18.tara_yasakli_icerik(hedef_dir) == []
    assert hedef_zip.is_file()


def test_bos_kimlik_dosyasi_paketlemeyi_durdurur(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bos = tmp_path / "kim.toml"
    bos.write_text("[kimlik]\nadlr = ['x']\n", encoding="utf-8")
    monkeypatch.setenv("MASA_PAKET_KIMLIK", str(bos))
    depo = _sahte_depo_kur(tmp_path / "depo")
    with pytest.raises(p18.PaketlemeHatasi, match="kimligi yuklenemedi"):
        p18.paketle(root=depo, cikti_dir=tmp_path / "d", zip_yolu=tmp_path / "d.zip")
    assert not (tmp_path / "d").exists()
