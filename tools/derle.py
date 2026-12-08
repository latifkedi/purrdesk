"""Masa exe derlemesi (P27): arayüz (npm run build) + kabuk (cargo build --release), hedef `data/paket-target`.

Çalışan Masa `release\\masa.exe`'yi kilitlediğinde cargo yeni exe'yi `release\\deps\\masa.exe`'de bırakıp kopyalayamaz;
eskiden bu sessizce gözden kaçıyordu (eski exe açılıyordu). Bu betik durumu AÇIKÇA yazar ve yeni exe'yi
`release\\masa-yeni.exe` olarak yanına koyar.

  .venv\\Scripts\\python.exe tools\\derle.py [--atla-ui] [--hedef data\\paket-target]
  .venv\\Scripts\\python.exe tools\\derle.py --kurulum [--atla-ui] [--skills-yok]   (K2: data\\paket\\Purrdesk-Setup-<sürüm>.exe)

--kurulum: önce sürüm artar (varsayılan patch, `--bump minor|major`, `--no-bump` ile kapanır; tools/surum.py, tek kaynak
VERSION) ve "sürüm 0.2.0 → 0.2.1" yazılır; artış commit'lenmez (commit sizde), kirli ağaçta uyarı verilir. Kurulum adı
Purrdesk-Setup-<yeni sürüm>.exe. Gömülü Python + wheel (runtime_hazirla.py) ve uygulama dosyaları `data/kurulum-kaynak/` altında toplanır,
paketle.py'nin sır/ad taraması uygulanır, Tauri NSIS (currentUser) ile tek exe üretilir. Exe'ye kullanıcı yolu
girmesin diye RUSTFLAGS --remap-path-prefix kullanılır; sonunda exe'lerde kişisel ad izi aranır (bulunursa hata).
Çıkış: 0 exe hazır (güncel ya da yan kopya), 1 derleme/kopya/tarama başarısız.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import iz_kapisi  # noqa: E402
import manifest as manifest_mod  # noqa: E402
import surum as surum_mod  # noqa: E402
import skill_disa_aktar  # noqa: E402

# Kuruluma giren uygulama dosyaları (depo köküne göre); klasörler paketle.py hariç tutma kurallarıyla kopyalanır.
KURULUM_KLASORLERI: tuple[str, ...] = ("daemon/src", "migrations", "protocol/schema", "panels", "kurulum/vault-sablon", "kurulum/ajan-sablon")
KURULUM_ARACLARI: tuple[str, ...] = (
    "masa_hook.py",
    "daily_brief.py",
    "masa_statusline.py",
    "kurulum_adim.py",
    "kaldir.py",
    "ad_gecisi.py",  # 0.4.2: Masa -> Purrdesk ad geçişi (NSIS_HOOK_POSTINSTALL çağırır; kaldir.py yardımcılarını kullanır)
    "skill_bagla.py",
    "talimat.py",
    "manifest.py",
    "guncelle_sistem.py",
    "guncelle_kutuk.py",
    "guncelle.py",
    "api_fiyat.toml",  # W1-D: kurulu daemon fiyat tablosunu <kök>/tools altında arar
    "tasi.py",
    "tasi_tara.py",
    "ajan_yalitim.py",
    "masa_mcp.py",  # Masa MCP köprüsü: kullanıcı ajanına salt-okuma Masa araçları bağlamak için
)


def yerlestir(hedef: Path) -> tuple[str, Path | None]:
    """deps\\masa.exe → release\\masa.exe. Dönen: ("guncel" | "yan-kopya" | "yok", exe yolu)."""
    rel = hedef / "release" / "masa.exe"
    dep = hedef / "release" / "deps" / "masa.exe"
    if not dep.is_file():
        return "yok", rel if rel.is_file() else None
    if rel.is_file() and rel.stat().st_size == dep.stat().st_size and rel.stat().st_mtime >= dep.stat().st_mtime:
        return "guncel", rel
    try:
        shutil.copy2(dep, rel)
        return "guncel", rel
    except OSError:  # PermissionError: çalışan Masa dosyayı tutuyor
        yan = rel.with_name("masa-yeni.exe")
        shutil.copy2(dep, yan)
        return "yan-kopya", yan


def remap_bayraklari(root: Path, ev: Path, cargo_home: Path) -> str:
    """Exe'ye gömülen kaynak yollarını (panik iletileri) genel adlara çevirir. rustc'de son eşleşen kural kazanır."""
    return " ".join(f"--remap-path-prefix={k}={v}" for k, v in ((ev, "/ev"), (cargo_home, "/cargo"), (root, "/masa")))


def rust_bayraklari(root: Path, env: dict[str, str]) -> str:
    """Mevcut RUSTFLAGS + yol yeniden eşleme + PDB yolunu yalnız dosya adına indirme (exe'de kullanıcı yolu kalmaz)."""
    ev = Path.home()
    remap = remap_bayraklari(root, ev, Path(env.get("CARGO_HOME") or ev / ".cargo"))
    return f"{env.get('RUSTFLAGS', '')} {remap} -C link-arg=/PDBALTPATH:%_PDB%".strip()


def _depo_surumu(root: Path) -> str:
    """Tek kaynak `VERSION`; yoksa (eski kopya/test düzeni) tauri.conf.json."""
    try:
        return surum_mod.oku(root)
    except surum_mod.SurumHatasi:
        pass
    conf = root / "shell" / "src-tauri" / "tauri.conf.json"
    if conf.is_file():
        try:
            s = json.loads(conf.read_text(encoding="utf-8")).get("version")
            if isinstance(s, str) and s.strip():
                return s.strip()
        except (OSError, ValueError):
            pass
    return "0.0.0"


def surum_hazirla(root: Path, bump: str | None) -> tuple[str, str]:
    """Kurulum üretmeden önce sürümü artırır (bump None: sabit bırakır). (eski, yeni) döner.

    Kurulum NSIS ile üretildiği için yalnız X.Y.Z kabul edilir (ön sürüm etiketi reddedilir). Artırma commit'lenmez:
    commit kullanıcıya bırakılır; kirli çalışma ağacında uyarı verilir.
    """
    with surum_mod.kilit(root):
        return _surum_hazirla(root, bump)


def _surum_hazirla(root: Path, bump: str | None) -> tuple[str, str]:
    eski = surum_mod.oku(root)
    surum_mod.nsis_uygun(eski)
    sorun = surum_mod.kontrol(root)
    if sorun:
        raise surum_mod.SurumHatasi("sürüm kopyaları tutarsız: " + "; ".join(sorun) + " (tools/surum.py --set ile eşitleyin)")
    if bump is None:
        return eski, eski
    try:
        kirli = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        kirli = ""
    if kirli:
        print("[derle] UYARI: çalışma ağacı kirli (commit edilmemiş değişiklik var); sürüm artışı bu değişikliklere karışacak.",
              file=sys.stderr)
    yeni = surum_mod.artir(eski, bump)
    surum_mod.nsis_uygun(yeni)
    surum_mod.ata(yeni, root)
    return eski, yeni


def kurulum_kaynagi_hazirla(
    root: Path,
    kaynak: Path,
    kimlik: iz_kapisi.Kimlik | None = None,
    *,
    surum: str | None = None,
    skills_kaynak: Path | None = None,
    skills_zorunlu: bool = False,
) -> Path:
    """`<kaynak>/uygulama`: kuruluma giren uygulama dosyaları (temiz masa.toml + manifest.json dahil), sır/ad taramasından geçmiş."""
    import paketle

    uygulama = kaynak / "uygulama"
    if uygulama.exists():
        shutil.rmtree(uygulama)
    for rel in KURULUM_KLASORLERI:
        if not (root / rel).is_dir():
            raise RuntimeError(f"kurulum için gerekli klasör yok: {rel}")
        paketle._agac_kopyala(root / rel, uygulama / rel)
    (uygulama / "tools").mkdir(parents=True, exist_ok=True)
    (uygulama / "daemon").mkdir(exist_ok=True)
    shutil.copy2(root / "daemon" / "pyproject.toml", uygulama / "daemon" / "pyproject.toml")
    for ad in KURULUM_ARACLARI:
        if (root / "tools" / ad).is_file():
            shutil.copy2(root / "tools" / ad, uygulama / "tools" / ad)
    for gerekli in ("kurulum_adim.py", "masa_hook.py"):
        if not (uygulama / "tools" / gerekli).is_file():
            raise RuntimeError(f"tools/{gerekli} yok")
    (uygulama / "masa.toml").write_text(paketle.TEMIZ_MASA_TOML, encoding="utf-8")
    if (root / "kurulum" / "BENIOKU.txt").is_file():
        shutil.copy2(root / "kurulum" / "BENIOKU.txt", uygulama / "BENIOKU.txt")
    kimlik = kimlik if kimlik is not None else iz_kapisi.kimlik_yukle(root)
    skills = skill_disa_aktar.kaynak_coz(root, skills_kaynak)
    if skills is not None and skills.is_dir():  # U5: vault skills salt okunur; kendi iz kapısından geçmeden yayımlanmaz
        try:
            r = skill_disa_aktar.disa_aktar(skills, uygulama / "paket" / "skills", kimlik=kimlik)
        except (skill_disa_aktar.SkillHatasi, OSError, ValueError) as exc:
            raise RuntimeError(f"skill dışa aktarımı başarısız: {exc}") from exc
        print(f"[derle] skill dışa aktarımı: {r.ozet()}")
    elif skills_kaynak is not None or os.environ.get("MASA_SKILLS_KAYNAK"):
        raise RuntimeError(f"skills kaynağı klasör değil: {skills}")
    elif skills_zorunlu:
        raise RuntimeError(f"skills kaynağı bulunamadı ({skills}): --skills-kaynak / MASA_SKILLS_KAYNAK / masa.toml vault_root verin "
                           "ya da bilerek skill'siz derlemek için --skills-yok kullanın")
    else:
        print("[derle] UYARI: skill kaynağı bulunamadı/yapılandırılmamış (MASA_SKILLS_KAYNAK / masa.toml vault_root): pakete skill girmiyor",
              file=sys.stderr)
    ek_dizinler: dict[str, Path] = {}
    if (kaynak / "runtime" / "python").is_dir():
        ek_dizinler["runtime/python"] = kaynak / "runtime" / "python"
    if (kaynak / "wheels").is_dir():
        ek_dizinler["wheels"] = kaynak / "wheels"
    m = manifest_mod.manifest_uret(
        uygulama,
        surum=surum or _depo_surumu(root),
        ek_dizinler=ek_dizinler,
        uretici="tools/derle.py",
    )
    manifest_mod.manifest_yaz(uygulama / manifest_mod.MANIFEST_DOSYASI, m)
    ihlaller = paketle.tara_yasakli_icerik(uygulama)
    kapi = iz_kapisi.tara([uygulama], kimlik=kimlik,
                          izin=iz_kapisi.izin_yukle(), istisnalar=iz_kapisi.istisna_yukle())
    ihlaller += [f"{b.dosya} [{b.desen}] {b.konum} -> {b.deger}" for b in kapi.engelleyici]
    if ihlaller:
        raise RuntimeError("kurulum içeriğinde yasaklı içerik:\n  - " + "\n  - ".join(ihlaller[:15]))
    return uygulama


HAZIRLA_BETIKLERI: tuple[str, ...] = ("manifest.py", "guncelle_sistem.py", "guncelle_kutuk.py", "kurulum_adim.py", "guncelle.py")


def nsis_dizge(yol: str | Path) -> str:
    """Yolu NSIS çift tırnaklı dize içine güvenle koyar: `$` -> `$$`, tırnak kaçışı; satır sonu içeren yol reddedilir."""
    metin = str(yol)
    if "\r" in metin or "\n" in metin:
        raise OSError(f"yolda satır sonu karakteri var: {metin!r}")
    return metin.replace("$", "$$").replace('"', '$\\"')


def nsh_dogrula(nsh: Path) -> None:
    """hazirla-yolu.nsh yoksa ya da MASA_HAZIRLA_DIR tanımı içermiyorsa hata verir (hooks.nsh /NONFATAL ile sessiz geçerdi)."""
    if not nsh.is_file() or "!define MASA_HAZIRLA_DIR " not in nsh.read_text(encoding="utf-8"):
        raise OSError(f"{nsh} yok ya da MASA_HAZIRLA_DIR tanımlamıyor")


def hazirla_betikleri_hazirla(root: Path, kaynak: Path, tauri_dir: Path) -> Path:
    """NSIS PREINSTALL için güncelleyici betiklerini `<kaynak>/hazirla` altına kopyalar ve hooks.nsh'nin
    `!include /NONFATAL` ettiği `windows/hazirla-yolu.nsh` dosyasını (MASA_HAZIRLA_DIR) yazar."""
    hedef = kaynak / "hazirla"
    if hedef.exists():
        shutil.rmtree(hedef)
    hedef.mkdir(parents=True)
    for ad in HAZIRLA_BETIKLERI:
        shutil.copy2(root / "tools" / ad, hedef / ad)
    nsh = tauri_dir / "windows" / "hazirla-yolu.nsh"
    nsh.write_text(f'!define MASA_HAZIRLA_DIR "{nsis_dizge(hedef)}"\n', encoding="utf-8")
    nsh_dogrula(nsh)
    return nsh


def kaynak_haritasi(kaynak: Path, tauri_dir: Path) -> dict[str, str]:
    """Tauri `bundle.resources` haritası (kaynak → kurulum klasöründeki yer). Kaynak yolları göreli: exe'ye gömülür."""
    def gorel(p: Path) -> str:
        return Path(os.path.relpath(p, tauri_dir)).as_posix()

    harita = {}
    for oge in sorted((kaynak / "uygulama").iterdir()):
        ek = "/" if oge.is_dir() else ""
        harita[gorel(oge) + ek] = oge.name + ek
    harita[gorel(kaynak / "runtime" / "python") + "/"] = "runtime/python/"
    harita[gorel(kaynak / "wheels") + "/"] = "wheels/"
    return harita


def kurulum_derle(root: Path, hedef: Path, cikti: Path, skills_kaynak: Path | None = None, skills_yok: bool = False) -> int:
    import runtime_hazirla

    tauri_dir = root / "shell" / "src-tauri"
    kaynak = root / "data" / "kurulum-kaynak"
    tauri_cli = root / "ui" / "node_modules" / ".bin" / "tauri.cmd"
    if not tauri_cli.is_file():
        print("[derle] HATA: Tauri CLI yok (ui klasöründe npm install; @tauri-apps/cli devDependency)", file=sys.stderr)
        return 1
    if runtime_hazirla.main(["--cikti", str(kaynak)]) != 0:
        return 1
    try:
        kurulum_kaynagi_hazirla(root, kaynak, skills_kaynak=skills_kaynak, skills_zorunlu=not skills_yok)
    except (RuntimeError, OSError) as exc:
        print(f"[derle] HATA: {exc}", file=sys.stderr)
        return 1
    try:
        hazirla_betikleri_hazirla(root, kaynak, tauri_dir)
    except OSError as exc:
        print(f"[derle] HATA: hazırlık betikleri kopyalanamadı: {exc}", file=sys.stderr)
        return 1
    surum = _depo_surumu(root)
    bundle: dict = {"resources": kaynak_haritasi(kaynak, tauri_dir)}
    if not os.environ.get("TAURI_SIGNING_PRIVATE_KEY"):
        # İmza anahtarı yok (imzasız önizleme): güncelleme yapıtı (.sig) üretilmez, yoksa Tauri derlemeyi düşürür.
        bundle["createUpdaterArtifacts"] = False
        print("[derle] not: TAURI_SIGNING_PRIVATE_KEY yok; güncelleme yapıtı üretilmiyor (imzasız önizleme).")
    ek_ayar = json.dumps({"bundle": bundle})
    env = dict(os.environ, CARGO_TARGET_DIR=str(hedef), PYTHONUTF8="1")
    env["RUSTFLAGS"] = rust_bayraklari(root, env)
    kod = subprocess.call([str(tauri_cli), "build", "--bundles", "nsis", "--ci", "--config", ek_ayar],
                          cwd=tauri_dir, env=env)
    bulunan = sorted((hedef / "release" / "bundle" / "nsis").glob(f"*_{surum}_x64-setup.exe"))
    if kod != 0 or not bulunan:
        print(f"[derle] HATA: Tauri NSIS derlemesi başarısız (çıkış {kod}). NSIS indirilemediyse ağı denetleyin "
              "(önbellek %LOCALAPPDATA%\\tauri\\NSIS).", file=sys.stderr)
        return 1
    hedef_exe = cikti / f"Purrdesk-Setup-{surum}.exe"
    cikti.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bulunan[-1], hedef_exe)
    kimlik = iz_kapisi.kimlik_yukle(root)
    kapi = iz_kapisi.tara_nsis(hedef_exe, kimlik=kimlik, istisnalar=iz_kapisi.istisna_yukle())
    kapi_exe = iz_kapisi.tara([hedef / "release" / "masa.exe"], kimlik=kimlik)
    kirli = {f"{b.dosya}[{b.desen}@{b.konum}]": b.deger for b in kapi.engelleyici + kapi_exe.engelleyici}
    if kirli:
        hedef_exe.unlink()
        print(f"[derle] HATA: exe içinde kişisel iz: {kirli}", file=sys.stderr)
        return 1
    boyut = hedef_exe.stat().st_size
    print(f"[derle] kurulum: {hedef_exe} ({boyut:,} B, sha256 {runtime_hazirla.sha256_dosya(hedef_exe)})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa exe derlemesi")
    ap.add_argument("--atla-ui", action="store_true", help="ui derlemesini atla (ui\\dist hazırsa)")
    ap.add_argument("--hedef", type=Path, default=None, help="cargo hedef klasörü")
    ap.add_argument("--kurulum", action="store_true", help="tek exe kurulum (NSIS): data\\paket\\Purrdesk-Setup-<sürüm>.exe")
    ap.add_argument("--skills-kaynak", type=Path, default=None, help="vault skills klasörü (U5; yoksa ortam/yapılandırmadan)")
    ap.add_argument("--no-bump", action="store_true", help="--kurulum: sürümü artırma (varsayılan: patch artır)")
    ap.add_argument("--bump", choices=["patch", "minor", "major"], default="patch", help="--kurulum: artırma türü (varsayılan patch)")
    ap.add_argument("--skills-yok", action="store_true", help="--kurulum: skills kaynağı olmadan (skill'siz) derlemeye açıkça izin ver")
    args = ap.parse_args(argv)
    hedef = (args.hedef or ROOT / "data" / ("kurulum-target" if args.kurulum else "paket-target")).resolve()
    if args.kurulum:
        try:
            eski_s, yeni_s = surum_hazirla(ROOT, None if args.no_bump else args.bump)
        except surum_mod.SurumHatasi as exc:
            print(f"[derle] HATA: {exc}", file=sys.stderr)
            return 1
        print(f"[derle] sürüm {eski_s} → {yeni_s}" if eski_s != yeni_s else f"[derle] sürüm {yeni_s} (artırılmadı)")
        if eski_s != yeni_s:
            print("[derle] not: sürüm artışı commit'lenmedi (VERSION ve kopyalar); commit sizde.")
    if not args.atla_ui:
        npm = shutil.which("npm") or "npm"
        if subprocess.call([npm, "run", "build"], cwd=ROOT / "ui", shell=False) != 0:
            print("[derle] HATA: ui derlemesi başarısız", file=sys.stderr)
            return 1
    if args.kurulum:
        return kurulum_derle(ROOT, hedef, ROOT / "data" / "paket", args.skills_kaynak, args.skills_yok)
    env = dict(os.environ, CARGO_TARGET_DIR=str(hedef))
    env["RUSTFLAGS"] = rust_bayraklari(ROOT, env)
    code = subprocess.call(["cargo", "build", "--release"], cwd=ROOT / "shell" / "src-tauri", env=env)
    durum, exe = yerlestir(hedef)
    if durum == "yan-kopya":
        print("\n" + "!" * 72)
        print("[derle] UYARI: release\\masa.exe KİLİTLİ (Purrdesk açık). Yeni derleme ESKİ exe'nin yerine konamadı.")
        print(f"[derle] Yeni exe: {exe}")
        print("[derle] Purrdesk'i kapatıp yeniden derleyin ya da masa-yeni.exe'yi açın.")
        print("!" * 72)
        return 0
    if durum == "guncel" and code == 0:
        print(f"[derle] tamam: {exe}")
        return 0
    print(f"[derle] HATA: derleme başarısız (cargo çıkış {code}); deps\\masa.exe yok", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
