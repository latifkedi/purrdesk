"""Madde 13 (v03-public): tools/yayin_hazirla.py testleri.

Yalnız geçici git depoları (tmp_path) ve SAHTE kimlik kullanılır; test dosyasının kendisi de
iz_kapisi ve sir_tara kapılarından 0 bulguyla geçer.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import iz_kapisi as ik  # noqa: E402
import yayin_hazirla as yh  # noqa: E402

SAHTE = ik.Kimlik(
    adlar=("Işıl Çelik",),
    epostalar=("isil.celik" + "@ornekposta.org",),
    kullanicilar=("isilcelik99",),
    vault_adlari=("kasa-vault",),
    yollar=("D:/Calisma/Kasa",),
    kaynak="test",
)


def _git(repo: Path, *args: str) -> None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    assert r.returncode == 0, f"git {args} basarisiz: {r.stderr}"


def _yaz(p: Path, metin: str | bytes) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(metin, bytes):
        p.write_bytes(metin)
    else:
        p.write_text(metin, encoding="utf-8", newline="\n")
    return p


def _depo_kur(
    tmp_path: Path,
    *,
    surum: str = "0.3.0",
    kanal: str = "stable",
    denendi: bool = True,
    etiketle: bool = True,
    ek_dosyalar: dict[str, str | bytes] | None = None,
) -> Path:
    repo = tmp_path / "kaynak-depo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.name", "Test Gelistirici")
    _git(repo, "config", "user.email", "dev@example.com")

    _yaz(repo / "VERSION", surum + "\n")
    _yaz(repo / "README.md", "# Masa\n")
    _yaz(repo / "CLAUDE.md", "# Masa\nVault: C:\\Us" + "ers\\isilcelik99\\kasa-vault\n## Notlar\nKişisel\n")
    _yaz(repo / "AGENTS.md", "# Masa\n- kasa-vault/skills/quarantine/\n")
    _yaz(
        repo / "masa.toml",
        '[paths]\nvault_root = "../../kasa-vault"\ncode_root = ".."\ndata_dir = "data"\n'
        '[daily_brief]\nahbar_path = "../haber/data/latest.tr.json"\n[daemon]\nport = 8770\n',
    )
    _yaz(repo / "daemon" / "src" / "app.py", "VERSION = '0.3.0'\n")
    _yaz(repo / "data" / "runtime.txt", "disarida kalmali\n")
    _yaz(repo / "legacy" / "eski.txt", "disarida kalmali\n")
    _yaz(repo / ".runtime" / "durum.json", "{}\n")
    _yaz(repo / "masa.local.toml", "[paths]\nvault_root = 'D:/Calisma/Kasa'\n")

    manifest = {
        "$schema": yh.SCHEMA_ID,
        "version": surum,
        "tag": f"v{surum}",
        "channel": kanal,
        "denendi": denendi,
        "deneme_tarihi": "2026-12-02" if denendi else "",
        "notlar": "elle denendi",
    }
    _yaz(repo / "tools" / "yayin-manifest.json", json.dumps(manifest, indent=2) + "\n")

    for rel, veri in (ek_dosyalar or {}).items():
        _yaz(repo / rel, veri)

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "ilk commit")
    if etiketle:
        _git(repo, "tag", f"v{surum}")

    # İzlenmeyen yerel dosyalar (public ağaca hiç girmemeli)
    _yaz(repo / "izlenmeyen.env", "SECRET=1\n")
    return repo


# ---------------------------------------------------------------- manifest + etiket

def test_manifest_denendi_yoksa_reddedilir():
    temel = {
        "$schema": yh.SCHEMA_ID,
        "version": "0.3.0",
        "tag": "v0.3.0",
        "channel": "stable",
        "denendi": False,
        "deneme_tarihi": "2026-12-02",
    }
    with pytest.raises(yh.YayinHatasi, match="denendi"):
        yh.manifest_dogrula(temel)
    for kotu in (None, "true", 1):
        with pytest.raises(yh.YayinHatasi):
            yh.manifest_dogrula({**temel, "denendi": kotu})


def test_manifest_kanal_ve_onsurum_kurallari():
    ok = {
        "$schema": yh.SCHEMA_ID,
        "version": "0.3.0-beta.1",
        "tag": "v0.3.0-beta.1",
        "channel": "preview",
        "denendi": True,
        "deneme_tarihi": "2026-12-02",
    }
    assert yh.manifest_dogrula(ok)["channel"] == "preview"
    with pytest.raises(yh.YayinHatasi, match="stable kanalda"):
        yh.manifest_dogrula({**ok, "channel": "stable"})
    with pytest.raises(yh.YayinHatasi, match="geçersiz yayın kanalı"):
        yh.manifest_dogrula({**ok, "channel": "nightly"})
    with pytest.raises(yh.YayinHatasi, match="etiket"):
        yh.manifest_dogrula(ok, beklenen_etiket="v0.3.0")
    with pytest.raises(yh.YayinHatasi, match="deneme_tarihi"):
        yh.manifest_dogrula({**ok, "deneme_tarihi": ""})


def test_manifest_isaretle_ve_etiket_dogrula(tmp_path: Path):
    repo = _depo_kur(tmp_path, surum="0.3.0", denendi=False, etiketle=False)
    m_yol = repo / "tools" / "yayin-manifest.json"
    with pytest.raises(yh.YayinHatasi, match="denendi"):
        yh.manifest_oku(m_yol, beklenen_surum="0.3.0")
    yh.manifest_isaretle(m_yol, surum="0.3.0", kanal="stable", denendi=True, tarih="2026-12-02", notlar="ok")
    assert yh.manifest_oku(m_yol, beklenen_surum="0.3.0")["denendi"] is True
    with pytest.raises(yh.YayinHatasi, match="etiketi depoda bulunamadı"):
        yh.etiket_dogrula(repo, "master", "v0.3.0")
    _git(repo, "tag", "v0.3.0")
    sha = yh.etiket_dogrula(repo, "master", "v0.3.0")
    assert len(sha) == 40
    # Yeni commit sonrası eski etiket artık master ile uyuşmaz
    _yaz(repo / "yeni.txt", "ek\n")
    _git(repo, "add", "yeni.txt")
    _git(repo, "commit", "-m", "ikinci")
    with pytest.raises(yh.YayinHatasi, match="aynı commit"):
        yh.etiket_dogrula(repo, "master", "v0.3.0")


# ---------------------------------------------------------------- sır taraması

def test_sir_tara_tum_anahtar_turlerini_yakalar_ve_maskeler(tmp_path: Path):
    d = tmp_path / "tara"
    aws = "AKIA" + "IOSFODNN7EXAMPLE"
    gh = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    sk = "sk-ant-" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ012345"
    priv = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nxxx\n"
    mini_sec = "untrusted comment: minisign " + "encrypted secret key\nRW...\n"
    genel = 'api_key = "' + "x9K2mP7qR4sT8vW1yZ5aB3cD6eF0gH" + '"\n'

    _yaz(d / "a.txt", f"{aws}\n{gh}\n{sk}\n")
    _yaz(d / "b.txt", priv)
    _yaz(d / "c.txt", mini_sec)
    _yaz(d / "d.py", genel)
    _yaz(d / ".env", "FOO=bar\n")
    _yaz(d / "kasa.masakasa", b"sifreli")

    bulgular = yh.sir_tara(d)
    kurallar = {b.kural for b in bulgular}
    assert {"aws-access-key", "github-token", "openai-anthropic-key", "private-key-header",
            "minisign-secret-key", "yuksek-entropi-sir", "yasakli-sir-dosyasi"} <= kurallar
    # Ham sır değerleri bulgu raporuna asla yazılmaz
    metin = " ".join(b.deger for b in bulgular)
    for ham in (aws, gh, sk, "x9K2mP7qR4sT8vW1yZ5aB3cD6eF0gH"):
        assert ham not in metin


def test_sir_tara_temiz_ve_public_anahtarda_yanlis_pozitif_yok(tmp_path: Path):
    d = tmp_path / "temiz"
    _yaz(d / ".env.example", "API_KEY=example-placeholder-value\n")
    _yaz(d / "masa.local.toml.ornek", '[paths]\nvault_root = "C:/Users/kullanici/vault"\n')
    _yaz(d / "tauri.conf.json", '{"pubkey": "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk="}\n')
    _yaz(d / "kod.py", 'api_key = "your-placeholder-example-secret-key-1234"\n')
    assert yh.sir_tara(d) == []


# ---------------------------------------------------------------- public ağaç üretimi

def test_sir_tara_bagimlilik_agaclarini_atlar_ama_kaynakta_yakalar(tmp_path: Path):
    tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    _yaz(tmp_path / "node_modules" / "x" / "a.js", tok)
    _yaz(tmp_path / ".venv" / "Lib" / "b.py", tok)
    assert yh.sir_tara(tmp_path) == []
    _yaz(tmp_path / "src" / "c.py", tok)
    assert [b.kural for b in yh.sir_tara(tmp_path)] == ["github-token"]


def test_public_agac_temiz_uretilir_gecmissiz_ve_notr(tmp_path: Path):
    repo = _depo_kur(tmp_path, surum="0.3.0", kanal="stable", denendi=True, etiketle=True)
    hedef = tmp_path / "public-cikti"
    sonuc = yh.public_agac_uret(repo, hedef, ref="master", kimlik=SAHTE)

    assert sonuc.version == "0.3.0" and sonuc.tag == "v0.3.0" and sonuc.channel == "stable"
    assert sonuc.dosya_sayisi >= 4 and len(sonuc.agac_sha256) == 64
    assert not (hedef / ".git").exists()
    assert not (hedef / "data").exists()
    assert not (hedef / "legacy").exists()
    assert not (hedef / ".runtime").exists()
    assert not (hedef / "masa.local.toml").exists()
    assert not (hedef / "izlenmeyen.env").exists()

    toml_txt = (hedef / "masa.toml").read_text(encoding="utf-8")
    assert 'vault_root = "vault"' in toml_txt and 'ahbar_path = ""' in toml_txt and "kasa-vault" not in toml_txt
    assert "kasa-vault" not in (hedef / "CLAUDE.md").read_text(encoding="utf-8")
    assert "kasa-vault" not in (hedef / "AGENTS.md").read_text(encoding="utf-8")


def test_public_agac_nokta_adlari_korunur_ve_haric_kurallari_atlanmaz(tmp_path: Path):
    repo = _depo_kur(
        tmp_path,
        ek_dosyalar={
            ".gitignore": "x\n",
            ".github/workflows/release.yml": "name: r\n",
            ".env": "A=1\n",
            ".claude/ayar.json": "{}\n",
            ".omc/durum.json": "{}\n",
        },
    )
    hedef = tmp_path / "public-nokta"
    yh.public_agac_uret(repo, hedef, ref="master", kimlik=SAHTE)
    assert (hedef / ".gitignore").is_file()
    assert (hedef / ".github" / "workflows" / "release.yml").is_file()
    for yanlis in (".env", "env", ".claude", "claude", ".omc", "omc", ".runtime", "runtime", "github"):
        assert not (hedef / yanlis).exists(), yanlis



def test_public_agac_izinli_fikstur_haric_klasorde_olsa_da_girer(tmp_path: Path):
    repo = _depo_kur(tmp_path, ek_dosyalar={
        "daemon/tests/fixtures/vault/.runtime/limit.json": "{}\n",
        "daemon/tests/fixtures/vault/.runtime/baska.json": "{}\n",
    })
    hedef = tmp_path / "public-fikstur"
    yh.public_agac_uret(repo, hedef, ref="master", kimlik=SAHTE)
    runtime = hedef / "daemon" / "tests" / "fixtures" / "vault" / ".runtime"
    assert (runtime / "limit.json").is_file()
    assert not (runtime / "baska.json").exists()

def test_public_agac_hedef_ust_klasor_olamaz(tmp_path: Path):
    repo = _depo_kur(tmp_path)
    with pytest.raises(yh.YayinHatasi, match="üst klasörü"):
        yh.public_agac_uret(repo, tmp_path, ref="master", kimlik=SAHTE, temizle=True)
    assert repo.exists()


def test_public_agac_iz_veya_sir_bulursa_durur_ve_hedefi_siler(tmp_path: Path):
    repo_iz = _depo_kur(tmp_path / "iz", ek_dosyalar={"docs/sizinti.md": "yazar: ISIL CELIK\n"})
    hedef_iz = tmp_path / "cikti-iz"
    with pytest.raises(yh.YayinHatasi, match="iz:kimlik-ad"):
        yh.public_agac_uret(repo_iz, hedef_iz, ref="master", kimlik=SAHTE)
    assert not hedef_iz.exists()

    repo_sir = _depo_kur(tmp_path / "sir", ek_dosyalar={"docs/token.txt": "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8\n"})
    hedef_sir = tmp_path / "cikti-sir"
    with pytest.raises(yh.YayinHatasi, match="sir:github-token"):
        yh.public_agac_uret(repo_sir, hedef_sir, ref="master", kimlik=SAHTE)
    assert not hedef_sir.exists()


def test_temizle_dogrulama_reddederse_onceki_agac_silinmez(tmp_path: Path):
    repo = _depo_kur(tmp_path, denendi=False)
    hedef = tmp_path / "public"
    _yaz(hedef / "onceki.txt", "önceki yayın\n")
    with pytest.raises(yh.YayinHatasi, match="denendi"):
        yh.public_agac_uret(repo, hedef, ref="master", kimlik=SAHTE, temizle=True)
    assert (hedef / "onceki.txt").is_file()


def test_temizle_git_kopyasini_silmez(tmp_path: Path):
    """--hedef yanlışlıkla public deponun kendi klasörü verilirse gönderilmemiş commit'ler geçmişle birlikte silinirdi."""
    repo = _depo_kur(tmp_path)
    kopya = tmp_path / "purrdesk"
    kopya.mkdir()
    _git(kopya, "init", "-b", "main")
    _yaz(kopya / "SECURITY.md", "yalnız public\n")
    with pytest.raises(yh.YayinHatasi, match=r"\.git"):
        yh.public_agac_uret(repo, kopya, ref="master", kimlik=SAHTE, temizle=True)
    assert (kopya / ".git" / "HEAD").is_file() and (kopya / "SECURITY.md").is_file()


def test_public_agac_hedef_depo_icinde_veya_doluysa_reddedilir(tmp_path: Path):
    repo = _depo_kur(tmp_path)
    with pytest.raises(yh.YayinHatasi, match="kaynak deponun içinde"):
        yh.public_agac_uret(repo, repo / "disa", ref="master", kimlik=SAHTE)

    dolu = tmp_path / "dolu"
    _yaz(dolu / "eski.txt", "var")
    with pytest.raises(yh.YayinHatasi, match="boş değil"):
        yh.public_agac_uret(repo, dolu, ref="master", kimlik=SAHTE)
    sonuc = yh.public_agac_uret(repo, dolu, ref="master", kimlik=SAHTE, temizle=True)
    assert sonuc.hedef == dolu.resolve() and not (dolu / "eski.txt").exists()


def test_cli_kontrol_manifest_ve_sir_tara(tmp_path: Path):
    repo = _depo_kur(tmp_path, surum="0.3.0", denendi=False, etiketle=True)
    assert yh.main(["--root", str(repo), "--kontrol-manifest", "--ref", "master", "--tag", "v0.3.0"]) == 1
    assert yh.main(["--root", str(repo), "--denendi-isaretle", "--kanal", "stable", "--surum", "0.3.0"]) == 0
    assert yh.main(["--root", str(repo), "--kontrol-manifest", "--ref", "master", "--tag", "v0.3.0"]) == 0
    assert yh.main(["--sir-tara", str(repo / "daemon")]) == 0


def test_agac_kapi_denetle_birlesik_iz_ve_sir_kapisi(tmp_path: Path):
    d = tmp_path / "agac"
    _yaz(d / "paket/skills/kendi/ornek/SKILL.md", "---\nname: ornek\nlicense: MIT\nsensitivity: E0\n---\n# Ornek\n")
    iz, sirlar = yh.agac_kapi_denetle(d, kimlik=SAHTE, izin=["paket/skills/*"], bolgeler=["paket/skills/ucuncu/*"], lisans_istisnasi=False)
    assert iz.temiz and sirlar == []
    _yaz(d / "paket/skills/kendi/ornek/sizinti.md", "yazar: ISIL CELIK\ntok: ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8\n")
    iz2, sirlar2 = yh.agac_kapi_denetle(d, kimlik=SAHTE, izin=["paket/skills/*"], bolgeler=["paket/skills/ucuncu/*"], lisans_istisnasi=False)
    assert not iz2.temiz and len(sirlar2) == 1


@pytest.mark.parametrize("pubkey,uclar,temiz", [
    ("", ["https://github.com/ornek/purrdesk/releases/latest/download/latest.json"], False),
    ("A" * 56, ["https://github.com/OWNER/purrdesk/releases/latest/download/latest.json"], False),
    ("OWNER" * 12, ["https://github.com/ornek/purrdesk/releases/latest/download/latest.json"], False),
    ("A" * 56, [], False),
    ("A" * 56, ["http://github.com/ornek/purrdesk/releases/latest/download/latest.json"], False),
    ("A" * 56, ["https://github.com/ornek/purrdesk/releases/latest/download/latest.json"], True),
])
def test_guncelleyici_denetimi(tmp_path: Path, capsys, pubkey, uclar, temiz):
    conf = tmp_path / "shell" / "src-tauri" / "tauri.conf.json"
    conf.parent.mkdir(parents=True)
    conf.write_text(json.dumps({"plugins": {"updater": {"pubkey": pubkey, "endpoints": uclar}}}), encoding="utf-8")
    assert yh.main(["--root", str(tmp_path), "--guncelleyici-denetle"]) == (0 if temiz else 1)
    assert ("HATA" in capsys.readouterr().err) is not temiz
