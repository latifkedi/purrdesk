"""tools/skill_bagla.py: yalnız tmp_path içinde sahte ev dizini; gerçek ~/.claude* / ~/.agents'a dokunulmaz."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import skill_bagla as sb  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junction yalnız Windows")

ARACLAR = (".claude", ".claude-is", ".agents", ".gemini/config")


def _skill(kok: Path, alt: str, ad: str, icerik: str = "x") -> Path:
    d = kok / "paket" / "skills" / alt / ad
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {ad}\n---\n{icerik}", encoding="utf-8")
    (d / "ek.txt").write_text(icerik, encoding="utf-8")
    return d


def _fat(*_a):
    raise OSError("FAT32: reparse point desteklenmiyor")


@pytest.fixture()
def ortam(tmp_path, monkeypatch):
    ev = tmp_path / "Kullanıcı Ev" / "OneDrive - Özel"
    ev.mkdir(parents=True)
    for k in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(k, str(ev))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    for d in ARACLAR:
        (ev / d).mkdir(parents=True)
    kur = tmp_path / "Türkçe Klasör" / "Masa Kurulum"
    kur.mkdir(parents=True)
    _skill(kur, "kendi", "capture-idea")
    _skill(kur, "ucuncu", "harici-skill")
    return ev, kur


def test_uc_arac_iki_hesap_baglanir(ortam):
    ev, kur = ortam
    s = sb.bagla_tum(kur, ev)
    assert not s["hatalar"] and not s["cakismalar"]
    for d in ARACLAR:
        for ad in ("capture-idea", "harici-skill"):
            assert (ev / d / "skills" / ad / "SKILL.md").is_file()
            assert sb._bag_mi(ev / d / "skills" / ad)
    assert len(s["baglar"]) == 8 and all(b["tur"] == "junction" for b in s["baglar"])
    kayit = json.loads((kur / sb.KAYIT_GORELI).read_text(encoding="utf-8"))
    assert len(kayit["baglar"]) == 8
    assert len(sb.bagla_tum(kur, ev)["baglar"]) == 8  # idempotent


def test_olmayan_arac_olusturulmaz_ve_paketsiz_dokunmaz(ortam, tmp_path):
    ev, kur = ortam
    (ev / ".gemini" / "config").rmdir()
    (ev / ".gemini").rmdir()
    (ev / ".agents").rmdir()
    sb.bagla_tum(kur, ev)
    assert not (ev / ".agents").exists() and not (ev / ".gemini").exists()
    bos = tmp_path / "bos"
    bos.mkdir()
    ev2 = tmp_path / "ev2"
    ev2.mkdir()
    assert sb.bagla_tum(bos, ev2)["baglar"] == [] and list(ev2.iterdir()) == []


def test_fat32_benzetimi_kopyaya_duser(ortam, monkeypatch):
    ev, kur = ortam
    monkeypatch.setattr(sb, "_junction_olustur", _fat)
    s = sb.bagla_tum(kur, ev)
    assert len(s["baglar"]) == 8 and all(b["tur"] == "kopya" for b in s["baglar"])
    k = ev / ".claude" / "skills" / "capture-idea"
    assert not sb._bag_mi(k) and (k / "SKILL.md").is_file() and (k / sb.ISARET).is_file()
    assert not [p for p in k.parent.iterdir() if p.name.startswith(".tmp_skill_")]
    sb.bagla_tum(kur, ev)  # kopya idempotent
    (kur / "paket/skills/kendi/capture-idea/ek.txt").write_text("yeni", encoding="utf-8")
    sb.bagla_tum(kur, ev)  # güncellemede yeniden kopyalanır
    assert (k / "ek.txt").read_text(encoding="utf-8") == "yeni"


def test_cakisma_kullanici_klasoru_ezilmez(ortam):
    ev, kur = ortam
    ben = ev / ".claude" / "skills" / "capture-idea"
    ben.mkdir(parents=True)
    (ben / "SKILL.md").write_text("BENIM", encoding="utf-8")
    s = sb.bagla_tum(kur, ev)
    assert (ben / "SKILL.md").read_text(encoding="utf-8") == "BENIM" and not sb._bag_mi(ben)
    assert [c["skill"] for c in s["cakismalar"]] == ["capture-idea"]
    assert (ev / ".claude-is" / "skills" / "capture-idea" / "SKILL.md").is_file()
    # büyük/küçük harf farkı da çakışmadır
    sb.kaldir_tum(kur, ev)
    (ev / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    (ev / ".agents" / "skills" / "HARICI-SKILL").mkdir()
    s = sb.bagla_tum(kur, ev)
    assert any(c["hedef"].lower().endswith("harici-skill") and ".agents" in c["hedef"] for c in s["cakismalar"])
    assert (ev / ".agents" / "skills" / "HARICI-SKILL").is_dir()


def test_baska_junction_korunur(ortam, tmp_path):
    ev, kur = ortam
    baska = tmp_path / "baska"
    baska.mkdir()
    (baska / "SKILL.md").write_text("b", encoding="utf-8")
    skills = ev / ".agents" / "skills"
    skills.mkdir(parents=True)
    sb._junction_olustur(baska, skills / "capture-idea")
    s = sb.bagla_tum(kur, ev)
    assert os.path.normcase(sb._bag_hedefi(skills / "capture-idea")).rstrip("\\").endswith("baska")
    assert any(c["skill"] == "capture-idea" and ".agents" in c["hedef"] for c in s["cakismalar"])
    sb.kaldir_tum(kur, ev)
    assert (baska / "SKILL.md").is_file() and sb._bag_mi(skills / "capture-idea")


def test_kaldir_hedef_icerigi_ve_kullanici_skill_saglam(ortam):
    ev, kur = ortam
    kullanici = ev / ".claude" / "skills" / "benim-skill"
    kullanici.mkdir(parents=True)
    (kullanici / "SKILL.md").write_text("k", encoding="utf-8")
    assert sb.bagla_tum(kur, ev)["baglar"]
    assert len(sb.kaldir_tum(kur, ev)) == 8
    for alt, a in (("kendi", "capture-idea"), ("ucuncu", "harici-skill")):
        assert (kur / "paket/skills" / alt / a / "SKILL.md").is_file()
        assert (kur / "paket/skills" / alt / a / "ek.txt").is_file()
        for h in ARACLAR:
            assert not os.path.lexists(ev / h / "skills" / a)
    assert (kullanici / "SKILL.md").read_text(encoding="utf-8") == "k"
    assert (ev / ".claude" / "skills").is_dir() and not (kur / sb.KAYIT_GORELI).exists()


def test_kaldir_kopya_yalniz_isaretli_silinir(ortam, monkeypatch):
    ev, kur = ortam
    monkeypatch.setattr(sb, "_junction_olustur", _fat)
    sb.bagla_tum(kur, ev)
    k = ev / ".claude" / "skills" / "capture-idea"
    os.chmod(k / "ek.txt", 0o444)  # salt okunur dosya
    sahte = ev / ".claude" / "skills" / "isaretsiz"
    sahte.mkdir()
    (sahte / "SKILL.md").write_text("m", encoding="utf-8")
    baska_kur = ev / ".claude-is" / "skills" / "capture-idea"
    (baska_kur / sb.ISARET).write_text(json.dumps({"kurulum_yolu": r"C:\BaskaMasa"}), encoding="utf-8")
    sb.kaldir_tum(kur, ev)
    assert not k.exists() and (sahte / "SKILL.md").is_file()
    assert (baska_kur / "SKILL.md").is_file()  # başka kuruluma ait kopya korunur


def test_guncelleme_kalkan_skill_temizlenir(ortam):
    ev, kur = ortam
    sb.bagla_tum(kur, ev)
    shutil.rmtree(kur / "paket/skills/ucuncu/harici-skill")
    _skill(kur, "kendi", "yeni-skill")
    s = sb.bagla_tum(kur, ev)
    assert not os.path.lexists(ev / ".claude" / "skills" / "harici-skill")
    assert (ev / ".claude" / "skills" / "yeni-skill" / "SKILL.md").is_file()
    assert {b["skill"] for b in s["baglar"]} == {"capture-idea", "yeni-skill"}


def test_salt_okunur_hedef_hata_kayda_gecer(ortam, monkeypatch):
    ev, kur = ortam
    gercek = Path.mkdir

    def mk(self, *a, **k):
        if ".claude-is" in str(self) and self.name == "skills":
            raise PermissionError("salt okunur")
        return gercek(self, *a, **k)

    monkeypatch.setattr(Path, "mkdir", mk)
    s = sb.bagla_tum(kur, ev)
    assert any(".claude-is" in h["hedef"] for h in s["hatalar"])
    assert (ev / ".claude" / "skills" / "capture-idea").exists()


def test_hesap_toml_ve_codex_home(ortam, tmp_path, monkeypatch):
    ev, kur = ortam
    ozel = tmp_path / "Özel Hesap"
    ozel.mkdir()
    yol = str(ozel).replace("\\", "/")
    (kur / "masa.toml").write_text(
        f'[[accounts]]\nname = "a"\n[accounts.env]\nCLAUDE_CONFIG_DIR = "{yol}"\n', encoding="utf-8")
    ch = tmp_path / "codexhome"
    ch.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(ch))
    sb.bagla_tum(kur, ev)
    assert (ozel / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert (ch / "skills" / "capture-idea" / "SKILL.md").is_file()


def test_arac_secimi_dizin_olusturur(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    ev = tmp_path / "ev"
    ev.mkdir()
    kur = tmp_path / "k"
    kur.mkdir()
    _skill(kur, "kendi", "a")
    sb.bagla_tum(kur, ev, araclar=("agy", "codex"))
    assert (ev / ".agents" / "skills" / "a" / "SKILL.md").is_file() and not (ev / ".claude").exists()


def test_eszamanli_bagla_cakismasiz(ortam):
    ev, kur = ortam
    hatalar: list[Exception] = []

    def is_():
        try:
            sb.bagla_tum(kur, ev)
        except Exception as exc:  # noqa: BLE001
            hatalar.append(exc)

    t = [threading.Thread(target=is_) for _ in range(4)]
    for x in t:
        x.start()
    for x in t:
        x.join()
    assert not hatalar
    for h in (".claude", ".agents"):
        assert (ev / h / "skills" / "capture-idea" / "SKILL.md").is_file()
    assert not [p for p in (ev / ".claude" / "skills").iterdir() if p.name.startswith((".tmp_", ".old_"))]


def test_cli_bagla_kaldir(ortam):
    ev, kur = ortam
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "USERPROFILE": str(ev), "HOME": str(ev)}
    betik = str(REPO / "tools" / "skill_bagla.py")
    r = subprocess.run([sys.executable, "-I", betik, "bagla", "--hedef", str(kur), "--ev", str(ev)],
                       capture_output=True, text=True, env=env, creationflags=0x08000000, encoding="utf-8")
    assert r.returncode == 0 and "baglanan 8" in r.stdout
    r = subprocess.run([sys.executable, "-I", betik, "kaldir", "--hedef", str(kur), "--ev", str(ev)],
                       capture_output=True, text=True, env=env, creationflags=0x08000000, encoding="utf-8")
    assert "kaldirilan 8" in r.stdout


def test_v04_profil_ve_opsiyonel_cli_skill_esleme(ortam):
    ev, kur = ortam
    _skill(kur, "kendi", "vault-audit")
    _skill(kur, "opsiyonel", "antigravity-fleet")
    _skill(kur, "opsiyonel", "codex-fleet")
    ihracat = {
        "version": "1.0.0",
        "skills_count": 4,
        "skills": {
            "capture-idea": {"dizin": "kendi/capture-idea"},
            "vault-audit": {"dizin": "kendi/vault-audit"},
            "harici-skill": {"dizin": "ucuncu/harici-skill"},
            "antigravity-fleet": {"dizin": "opsiyonel/antigravity-fleet", "opsiyonel": True, "gerekli_arac": "agy"},
            "codex-fleet": {"dizin": "opsiyonel/codex-fleet", "opsiyonel": True, "gerekli_arac": "codex"},
        },
        "opsiyonel_arac": {"antigravity-fleet": "agy", "codex-fleet": "codex"},
        "profiller": {"minimal": ["capture-idea"], "yazilim": ["capture-idea", "vault-audit"]},
    }
    (kur / "paket" / "skills" / "IHRACAT.json").write_text(json.dumps(ihracat), encoding="utf-8")

    # Yalnız claude algılandı + minimal profil: vault-audit ve iki opsiyonel CLI skill bağlanmaz
    s = sb.bagla_tum(kur, ev, araclar=("claude",), profil="minimal", algilanan_araclar=("claude",))
    bagli = {b["skill"] for b in s["baglar"]}
    assert "capture-idea" in bagli and "harici-skill" in bagli
    assert "vault-audit" not in bagli
    assert "antigravity-fleet" not in bagli and "codex-fleet" not in bagli
    assert {a["skill"] for a in s["atlanan_opsiyonel"]} == {"antigravity-fleet", "codex-fleet"}
    assert not os.path.lexists(ev / ".claude" / "skills" / "antigravity-fleet")

    # agy algılandı + yazilim profili: vault-audit + antigravity-fleet bağlanır, codex-fleet hâlâ atlanır
    s2 = sb.bagla_tum(kur, ev, araclar=("claude", "agy"), profil="yazilim", algilanan_araclar=("claude", "agy"))
    bagli2 = {b["skill"] for b in s2["baglar"]}
    assert {"capture-idea", "vault-audit", "harici-skill", "antigravity-fleet"} == bagli2
    assert "codex-fleet" not in bagli2
    assert [a["skill"] for a in s2["atlanan_opsiyonel"]] == ["codex-fleet"]

    # Profil minimal'e düşürülünce artık seçili olmayan Masa bağı temizlenir, kullanıcının özel skill'ine dokunulmaz
    ozel = ev / ".claude" / "skills" / "benim-ozel-skill"
    ozel.mkdir(parents=True)
    (ozel / "SKILL.md").write_text("kullanici", encoding="utf-8")
    sb.bagla_tum(kur, ev, araclar=("claude",), profil="minimal", algilanan_araclar=("claude",))
    assert not os.path.lexists(ev / ".claude" / "skills" / "vault-audit")
    assert not os.path.lexists(ev / ".claude" / "skills" / "antigravity-fleet")
    assert (ozel / "SKILL.md").read_text(encoding="utf-8") == "kullanici"

