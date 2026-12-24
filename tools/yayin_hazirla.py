"""Masa herkese açık (public) yayın hazırlık ve kapı aracı.

Yalnız etiketli ve elle `denendi: true` işaretli sürümleri kabul eder; seçilen git referansından
(varsayılan `master`) geçmişsiz, temiz bir public ağaç üretir ve hem `iz_kapisi` hem de
gitleaks benzeri sır taramasını (tek bulgu = fail-closed ret) uygular.

Kullanım:
  python tools/yayin_hazirla.py --hedef <dizin> [--ref master] [--manifest tools/yayin-manifest.json]
  python tools/yayin_hazirla.py --kontrol-manifest [--manifest tools/yayin-manifest.json] [--tag v0.3.0] [--ref HEAD]
  python tools/yayin_hazirla.py --sir-tara <dizin>
  python tools/yayin_hazirla.py --guncelleyici-denetle
  python tools/yayin_hazirla.py --denendi-isaretle --kanal stable|preview [--surum 0.3.0] [--not "..."]

Çıkış: 0 temiz / geçti, 1 kapı veya doğrulama hatası.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import iz_kapisi  # noqa: E402
import surum as surum_mod  # noqa: E402

SCHEMA_ID = "masa-yayin-manifest-v1"
VARSAYILAN_MANIFEST = ROOT_DIR / "tools" / "yayin-manifest.json"
GECERLI_KANALLAR = frozenset({"stable", "preview"})
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TARIH_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Public ağaca ASLA girmeyecek klasörler ve dosya desenleri
HARIC_KLASORLER = frozenset({
    ".git",
    ".claude",
    ".omc",
    ".runtime",
    ".venv",
    "node_modules",
    "data",
    "legacy",
    "dist",
    "__pycache__",
    ".pytest_cache",
})
# Haric klasörün içinde olsa da public'e giren sentetik test fikstürleri (public CI testleri bunları okur).
IZINLI_YOLLAR = frozenset({
    "daemon/tests/fixtures/vault/.runtime/limit.json",
})
LICENSE_SHA256 = "e81185a706a01db26a9f8d0961d80ab5faf6b60df6ad94cd8e692d210c1f3bc5"  # kökteki MIT LICENSE (telif: Purrdesk contributors)
HARIC_DOSYA_DESENLERI: tuple[str, ...] = (
    "masa.local.*",
    "*.local.toml",
    ".env",
    ".env.*",
    "paket-kimlik*.toml",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.db-journal",
    "*.sqlite",
    "*.masakasa",
    "*.masakasa.*",
    "kasa.dpapi",
    "daemon.json",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "*.pyc",
    "*.pyo",
    "VERSION.lock",
)
# `.env.example` gibi güvenli şablon adları istisnası
IZINLI_SABLON_ADLARI = frozenset({".env.example", "masa.local.toml.ornek", "paket-kimlik.local.toml.ornek"})

# Gitleaks benzeri sır desenleri (yalnız metin dosyaları)
SIR_DESENLERI: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("openai-anthropic-key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("stripe-live-key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    ("telegram-bot-token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("private-key-header", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("minisign-secret-key", re.compile(r"untrusted comment:\s*minisign encrypted secret key", re.IGNORECASE)),
    ("tauri-signing-secret", re.compile(r"TAURI_SIGNING_PRIVATE_KEY\s*[:=]\s*['\"]?[A-Za-z0-9+/=]{20,}")),
    ("jwt-token", re.compile(r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\b")),
)
# CI'da gate adımında .venv/node_modules kurulmuş olur; bağımlılık ağaçları depo içeriği değildir.
_SIR_ATLA_KLASORLER = frozenset({".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"})
_GENEL_SIR_RE = re.compile(
    r"""(?i)(?<![A-Za-z0-9])(?:api_?key|secret_?key|private_?key|access_?token|auth_?token|client_?secret)["']?\s*[:=]\s*"""
    r"""["']([A-Za-z0-9+/=_-]{24,})["']"""
)
_YASAKLI_DOSYA_DESENLERI: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.local.toml",
    "*.masakasa",
    "*.masakasa.*",
    "kasa.dpapi",
    "daemon.json",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
)

PUBLIC_CLAUDE_MD = """\
# Purrdesk

Purrdesk, yerel masaüstü ajan komuta masasıdır: terminallerde yapay zekâ ajanlarını çalıştırır, bilgi deposu (vault) ve git çalışma ağaçlarının durumunu tek pencerede gösterir.

## Mimari (özet)
- `shell/` Tauri 2 kabuğu (pencere, tepsi, tek örnek, daemon başlatma, güncelleyici). İş mantığı yok.
- `daemon/` Python 3.14 (FastAPI, uvicorn, pywinpty); 127.0.0.1 üzerinde kullanıcı başına otomatik port (gerçek port `data/runtime/daemon.json`), JSON kontrol soketi + terminal başına ikili soket.
- `ui/` React 19 + TypeScript + Vite; yalnız yerel WebSocket konuşur.
- `protocol/` daemon'daki Pydantic modellerinden üretilen JSON Schema ve fixture'lar (`tools/gen_protocol.py`).
- `migrations/` SQLite şemaları · `tools/` yardımcı betikler · `docs/` belgeler.
- `data/` (git dışı): `masa.db`, `runtime/`, `logs/`.

## Ayar
- `masa.toml`: varsayılan yollar, port, profiller, terminal üst sınırı.
- Makineye özgü ayar: `masa.local.toml` (git dışı; örnek: `masa.local.toml.ornek`).

## Doğrulama
- `kontrol.cmd`: depo genelindeki doğrulama adımlarını çalıştırır.
- Global paket kurma yok; Python `.venv`, Node `ui/node_modules`.
"""

PUBLIC_AGENTS_MD = """\
# Masa — Ajan Sınırları

## Güvenlik
- Yalnız 127.0.0.1. Token her daemon başlangıcında yeniden üretilir; `daemon.json` dışında hiçbir yere yazılmaz (log, vault, SQLite yok).
- Arayüz süreç başlatamaz, dosya okuyamaz, SQLite açamaz. Tauri izinleri en az ayrıcalıkla sınırlıdır; genel kabuk/dosya izni yok.
- Dar CSP: uzak betik, uzak font, uzak görsel yok; bağlantı yalnız `127.0.0.1`.
- Prompt metni ve terminal içeriği loglanmaz. `activity_events.detail_json` yalnız araç adı, olay türü gibi üst veri tutar.

## Geliştirme Kuralları
- Yasak: global paket kurmak; uzak betik/font; prompt, token ya da terminal içeriğini loglamak; test atlamak (`skip`/`only`), boş gövdeli test; TLS doğrulamasını kapatmak; sır yazmak.
- Protokol değişirse `tools/gen_protocol.py` ile yeniden üret ve `--check` ile doğrula.
- Yayın öncesi `tools/yayin_hazirla.py` + `tools/iz_kapisi.py` kapıları yeşil olmalıdır.
"""


class YayinHatasi(RuntimeError):
    """Yayın manifesti, etiket veya güvenlik kapısı reddi."""


@dataclass(frozen=True)
class SirBulgu:
    dosya: str
    kural: str
    konum: str
    deger: str


@dataclass
class YayinSonucu:
    version: str
    tag: str
    channel: str
    hedef: Path
    dosya_sayisi: int
    agac_sha256: str
    haric_tutulan: int = 0
    uyarilar: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- manifest ve etiket

def _tarih_gecerli(metin: str) -> bool:
    if not isinstance(metin, str) or not _TARIH_RE.fullmatch(metin):
        return False
    try:
        datetime.date.fromisoformat(metin)
        return True
    except ValueError:
        return False


def manifest_dogrula(
    veri: object,
    *,
    beklenen_surum: str | None = None,
    beklenen_etiket: str | None = None,
    denendi_zorunlu: bool = True,
) -> dict:
    """Sürüm yayın manifestini fail-closed doğrular."""
    if not isinstance(veri, dict):
        raise YayinHatasi("yayın manifesti JSON nesnesi olmalı")
    if veri.get("$schema") != SCHEMA_ID:
        raise YayinHatasi(f"beklenmeyen yayın manifesti şeması: {veri.get('$schema')!r}")

    version = veri.get("version")
    if not isinstance(version, str) or not version.strip():
        raise YayinHatasi("manifest version alanı eksik")
    version = version.strip()
    try:
        _, _, _, ons = surum_mod.ayristir(version)
    except surum_mod.SurumHatasi as exc:
        raise YayinHatasi(f"geçersiz manifest sürümü: {exc}") from exc

    if beklenen_surum is not None and version != beklenen_surum:
        raise YayinHatasi(f"manifest sürümü ({version}) VERSION dosyasıyla ({beklenen_surum}) uyuşmuyor")

    channel = veri.get("channel")
    if channel not in GECERLI_KANALLAR:
        raise YayinHatasi(f"geçersiz yayın kanalı: {channel!r} (yalnız 'stable' veya 'preview')")
    if channel == "stable" and ons is not None:
        raise YayinHatasi(f"stable kanalda ön sürüm ({version}) yayınlanamaz; channel='preview' kullanın")

    tag = veri.get("tag")
    beklenen = f"v{version}"
    if not isinstance(tag, str) or tag != beklenen:
        raise YayinHatasi(f"manifest tag alanı {beklenen!r} olmalı, gelen: {tag!r}")
    if beklenen_etiket is not None and tag != beklenen_etiket:
        raise YayinHatasi(f"etiket uyuşmuyor: beklenen {beklenen_etiket!r}, manifestte {tag!r}")

    denendi = veri.get("denendi")
    if type(denendi) is not bool:
        raise YayinHatasi("manifest 'denendi' alanı boolean (true/false) olmalı")
    if denendi_zorunlu and denendi is not True:
        raise YayinHatasi("yayın reddedildi: sürüm manifestinde 'denendi' bayrağı true değil (önce elle deneyip işaretleyin)")

    tarih = veri.get("deneme_tarihi", "")
    if denendi is True and not _tarih_gecerli(tarih):
        raise YayinHatasi(f"denendi=true iken geçerli 'deneme_tarihi' (YYYY-AA-GG) zorunludur, gelen: {tarih!r}")

    return {
        "$schema": SCHEMA_ID,
        "version": version,
        "tag": tag,
        "channel": channel,
        "denendi": denendi,
        "deneme_tarihi": str(tarih),
        "notlar": str(veri.get("notlar") or ""),
    }


def manifest_oku(
    yol: Path,
    *,
    beklenen_surum: str | None = None,
    beklenen_etiket: str | None = None,
    denendi_zorunlu: bool = True,
) -> dict:
    yol = Path(yol)
    try:
        ham = json.loads(yol.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise YayinHatasi(f"yayın manifesti okunamadı ({yol}): {exc}") from exc
    return manifest_dogrula(
        ham,
        beklenen_surum=beklenen_surum,
        beklenen_etiket=beklenen_etiket,
        denendi_zorunlu=denendi_zorunlu,
    )


def manifest_isaretle(
    yol: Path,
    *,
    surum: str,
    kanal: str,
    denendi: bool = True,
    tarih: str | None = None,
    notlar: str = "",
) -> dict:
    """Elle deneme sonrası yayın manifestini yazar."""
    veri = {
        "$schema": SCHEMA_ID,
        "version": surum.strip(),
        "tag": f"v{surum.strip()}",
        "channel": kanal,
        "denendi": denendi,
        "deneme_tarihi": tarih or (datetime.date.today().isoformat() if denendi else ""),
        "notlar": notlar,
    }
    temiz = manifest_dogrula(veri, denendi_zorunlu=denendi)
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text(json.dumps(temiz, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return temiz


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        creationflags=_NOWIN,
        timeout=30,
        check=False,
    )


def etiket_dogrula(root: Path, ref: str, tag: str) -> str:
    """Git etiketinin var olduğunu ve seçilen ref commit'iyle aynı olduğunu doğrular; commit SHA döner."""
    r_ref = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if r_ref.returncode != 0:
        raise YayinHatasi(f"git referansı çözülemedi: {ref!r}")
    ref_sha = r_ref.stdout.decode("utf-8", errors="replace").strip()

    r_tag = _git(root, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
    if r_tag.returncode != 0:
        raise YayinHatasi(f"yayın etiketi depoda bulunamadı: {tag!r} (önce `git tag {tag}` oluşturun)")
    tag_sha = r_tag.stdout.decode("utf-8", errors="replace").strip()

    if ref_sha != tag_sha:
        raise YayinHatasi(f"etiket {tag} ({tag_sha[:8]}) seçilen ref {ref} ({ref_sha[:8]}) ile aynı commit'e bakmıyor")
    return ref_sha


# ---------------------------------------------------------------- gitleaks benzeri sır taraması

def _shannon_entropi(metin: str) -> float:
    if not metin:
        return 0.0
    sayim: dict[str, int] = {}
    for ch in metin:
        sayim[ch] = sayim.get(ch, 0) + 1
    n = len(metin)
    return -sum((c / n) * math.log2(c / n) for c in sayim.values())


def _yasakli_dosya_mi(rel: str) -> bool:
    ad = rel.replace("\\", "/").rsplit("/", 1)[-1]
    if ad in IZINLI_SABLON_ADLARI:
        return False
    low = ad.lower()
    return any(fnmatch.fnmatchcase(low, d.lower()) for d in _YASAKLI_DOSYA_DESENLERI)


def _sir_gorunumleri(ham: bytes) -> list[str]:
    """Taranacak metin görünümleri. UTF-8 olmayan dosya atlanmaz: PowerShell 5 `>` UTF-16, `Set-Content` ANSI yazar."""
    if ham[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return [ham.decode("utf-16", errors="replace")]
    if b"\x00" not in ham:
        try:
            return [ham.decode("utf-8-sig")]
        except UnicodeDecodeError:
            return [ham.decode("latin-1")]  # sır desenleri ASCII'dir; tek baytlık kodlamada aynen görünür
    return [ham.decode("latin-1"), ham.replace(b"\x00", b"").decode("latin-1")]  # ikili + BOM'suz UTF-16


def _satirda_sir(satir: str) -> list[tuple[str, int, str]]:
    """(kural, başlangıç, değer): satırdaki desen eşleşmeleri; yer tutucudan sonraki gerçek değer de görülür."""
    out = [(kural, m.start(), m.group(0)) for kural, desen in SIR_DESENLERI if (m := desen.search(satir))]
    for gm in _GENEL_SIR_RE.finditer(satir):
        val = gm.group(1)
        low = val.lower()
        if not any(s in low for s in ("placeholder", "example", "ornek", "changeme", "replace", "dummy", "test")) \
                and _shannon_entropi(val) >= 3.5:
            out.append(("yuksek-entropi-sir", gm.start(), val))
    return out


def sir_tara(kok: Path) -> list[SirBulgu]:
    """Dizin altındaki dosyalarda gitleaks benzeri sır desenleri ve yasaklı sır dosyalarını arar."""
    kok = Path(kok)
    bulgular: list[SirBulgu] = []
    if not kok.is_dir():
        return [SirBulgu(str(kok), "yol-yok", "-", "taranacak dizin bulunamadi")]

    for dosya in sorted(p for p in kok.rglob("*") if p.is_file()):
        rel = dosya.relative_to(kok).as_posix()
        if any(part in _SIR_ATLA_KLASORLER for part in dosya.relative_to(kok).parts):
            continue
        if _yasakli_dosya_mi(rel):
            bulgular.append(SirBulgu(rel, "yasakli-sir-dosyasi", "-", iz_kapisi.maskele(dosya.name)))
        try:
            ham = dosya.read_bytes()
        except OSError as exc:
            bulgular.append(SirBulgu(rel, "okunamadi", "-", type(exc).__name__))
            continue
        gorulen: set[str] = set()
        for metin in _sir_gorunumleri(ham):
            bu = [(no, *b) for no, satir in enumerate(metin.splitlines(), 1) for b in _satirda_sir(satir)]
            bulgular += [SirBulgu(rel, kural, f"satir {no}:{bas + 1}", iz_kapisi.maskele(deger))
                         for no, kural, bas, deger in bu if kural not in gorulen]
            gorulen |= {kural for _, kural, _, _ in bu}
    return bulgular


# ---------------------------------------------------------------- public ağaç üretimi

def _haric_yol_mu(rel: str) -> bool:
    parcalar = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parcalar:
        return True
    if "/".join(parcalar) in IZINLI_YOLLAR:
        return False
    if any(p in HARIC_KLASORLER for p in parcalar[:-1]) or parcalar[-1] in HARIC_KLASORLER:
        return True
    ad = parcalar[-1]
    if ad in IZINLI_SABLON_ADLARI:
        return False
    low = ad.lower()
    return any(fnmatch.fnmatchcase(low, d.lower()) for d in HARIC_DOSYA_DESENLERI)


def _masa_toml_notrlestir(metin: str) -> str:
    """Public repo için masa.toml içindeki geliştiriciye özgü varsayılan yolları nötrleştirir."""
    metin = re.sub(r'^(vault_root\s*=\s*)"[^"]*"', r'\1"vault"', metin, flags=re.M)
    metin = re.sub(r'^(code_root\s*=\s*)"[^"]*"', r'\1"code"', metin, flags=re.M)
    metin = re.sub(r'^(ahbar_path\s*=\s*)"[^"]*"', r'\1""', metin, flags=re.M)
    return metin


def _agac_sha256(kok: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(x for x in kok.rglob("*") if x.is_file()):
        rel = p.relative_to(kok).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _hedef_icinde_mi(hedef: Path, kok: Path) -> bool:
    try:
        hedef.resolve().relative_to(kok.resolve())
        return True
    except ValueError:
        return False


def agac_kapi_denetle(
    hedef: Path,
    *,
    kimlik: iz_kapisi.Kimlik,
    izin: list[str] | None = None,
    bolgeler: list[str] | None = None,
    lisans_istisnasi: bool = True,
) -> tuple[iz_kapisi.Rapor, list[SirBulgu]]:
    """Verilen ağaçta iz_kapisi + sir_tara kapılarını birlikte çalıştırır (fail-closed ortak kapı)."""
    iz = iz_kapisi.tara(
        [hedef],
        kimlik=kimlik,
        izin=izin,
        istisnalar=[],
        izin_denetle=izin is not None,
        bolgeler=bolgeler,
    )
    if lisans_istisnasi:
        lic = Path(hedef) / "LICENSE"
        if lic.is_file() and hashlib.sha256(lic.read_bytes().replace(bytes([13, 10]), bytes([10]))).hexdigest() == LICENSE_SHA256:
            iz.bulgular[:] = [b for b in iz.bulgular if not (b.dosya.replace("\\", "/") == "LICENSE" and b.desen == "kimlik-ad")]
    sirlar = sir_tara(hedef)
    return iz, sirlar


def public_agac_uret(
    root: Path,
    hedef: Path,
    *,
    ref: str = "master",
    manifest_yolu: Path | None = None,
    kimlik: iz_kapisi.Kimlik | None = None,
    temizle: bool = False,
    etiket_kontrol: bool = True,
) -> YayinSonucu:
    """`ref` commit'inden geçmişsiz, temiz public ağaç üretir; iz kapısı veya sır bulgusunda reddeder."""
    root = Path(root).resolve()
    hedef = Path(hedef).resolve()
    if _hedef_icinde_mi(hedef, root):
        raise YayinHatasi(f"hedef klasör kaynak deponun içinde olamaz: {hedef}")
    if _hedef_icinde_mi(root, hedef):
        raise YayinHatasi(f"hedef klasör kaynak deponun üst klasörü (ya da kendisi) olamaz: {hedef}")

    if hedef.exists():
        if (hedef / ".git").exists():
            raise YayinHatasi(f"hedef bir git kopyası (.git var); --temizle geçmişi de silerdi, boş bir klasör verin: {hedef}")
        if not temizle and any(hedef.iterdir()):
            raise YayinHatasi(f"hedef klasör boş değil (üzerine yazmak için --temizle verin): {hedef}")

    # Sürüm ve manifest doğrulaması (ref ağacındaki VERSION ile karşılaştır)
    v_res = _git(root, "show", f"{ref}:VERSION")
    if v_res.returncode != 0:
        raise YayinHatasi(f"{ref}:VERSION okunamadı")
    beklenen_surum = v_res.stdout.decode("utf-8-sig").strip()

    if manifest_yolu is not None:
        m = manifest_oku(manifest_yolu, beklenen_surum=beklenen_surum, denendi_zorunlu=True)
    else:
        m_res = _git(root, "show", f"{ref}:tools/yayin-manifest.json")
        if m_res.returncode != 0:
            raise YayinHatasi(f"{ref}:tools/yayin-manifest.json okunamadı")
        try:
            ham = json.loads(m_res.stdout.decode("utf-8-sig"))
        except ValueError as exc:
            raise YayinHatasi(f"{ref}:tools/yayin-manifest.json bozuk JSON: {exc}") from exc
        m = manifest_dogrula(ham, beklenen_surum=beklenen_surum, denendi_zorunlu=True)

    if etiket_kontrol:
        etiket_dogrula(root, ref, m["tag"])

    # Kimlik yükle (fail-closed)
    try:
        k = kimlik if kimlik is not None else iz_kapisi.kimlik_yukle(root)
    except iz_kapisi.KimlikHatasi as exc:
        raise YayinHatasi(f"iz kapısı kimliği yüklenemedi: {exc}") from exc

    # git archive ile geçmişsiz kopyalama
    ar = _git(root, "archive", "--format=tar", ref)
    if ar.returncode != 0:
        raise YayinHatasi(f"git archive başarısız ({ref}): {ar.stderr.decode('utf-8', errors='replace').strip()}")

    if hedef.exists():  # ancak bütün doğrulamalar geçince: reddedilen yayın önceki ağacı silmesin
        shutil.rmtree(hedef)
    hedef.mkdir(parents=True, exist_ok=True)
    dosya_sayisi = 0
    haric_sayisi = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(ar.stdout), mode="r:") as tf:
            for uye in tf.getmembers():
                rel = uye.name
                while rel.startswith("./"):
                    rel = rel[2:]
                rel = rel.lstrip("/")  # yalnız "./" ve "/" öneki; nokta ile başlayan adlar (.github, .env) korunur
                if not rel or uye.isdir():
                    continue
                if uye.issym() or uye.islnk():
                    haric_sayisi += 1
                    continue
                if _haric_yol_mu(rel):
                    haric_sayisi += 1
                    continue
                cik = (hedef / rel).resolve()
                cik.relative_to(hedef)  # yol kaçışı koruması
                cik.parent.mkdir(parents=True, exist_ok=True)
                kaynak_f = tf.extractfile(uye)
                if kaynak_f is None:
                    continue
                veri = kaynak_f.read()
                if rel == "CLAUDE.md":
                    veri = PUBLIC_CLAUDE_MD.encode("utf-8")
                elif rel == "AGENTS.md":
                    veri = PUBLIC_AGENTS_MD.encode("utf-8")
                elif rel == "masa.toml":
                    veri = _masa_toml_notrlestir(veri.decode("utf-8")).encode("utf-8")
                cik.write_bytes(veri)
                dosya_sayisi += 1

        # Kapı 1 + Kapı 2: Kişisel iz kapısı + Gitleaks benzeri sır taraması (sıfır engelleyici, sıfır sır)
        iz, sirlar = agac_kapi_denetle(hedef, kimlik=k, izin=None, lisans_istisnasi=True)

        if iz.engelleyici or sirlar:
            satirlar: list[str] = []
            for b in iz.engelleyici[:25]:
                satirlar.append(f"[iz:{b.desen}] {b.dosya} @ {b.konum} -> {b.deger}")
            for s in sirlar[:25]:
                satirlar.append(f"[sir:{s.kural}] {s.dosya} @ {s.konum} -> {s.deger}")
            toplam = len(iz.engelleyici) + len(sirlar)
            raise YayinHatasi(
                f"public ağaç kapıdan geçemedi ({len(iz.engelleyici)} iz, {len(sirlar)} sır; toplam {toplam}):\n  "
                + "\n  ".join(satirlar)
            )
    except Exception:
        shutil.rmtree(hedef, ignore_errors=True)
        raise

    return YayinSonucu(
        version=m["version"],
        tag=m["tag"],
        channel=m["channel"],
        hedef=hedef,
        dosya_sayisi=dosya_sayisi,
        agac_sha256=_agac_sha256(hedef),
        haric_tutulan=haric_sayisi,
        uyarilar=list(iz.uyarilar),
    )


# ---------------------------------------------------------------- CLI

def guncelleyici_dogrula(root: Path) -> None:
    """İmzalı derlemeden önce: tauri.conf.json'da gerçek minisign açık anahtarı ve gerçek https adresi olmalı.

    Yer tutucuyla derlenen uygulama (updater.rs `is_configured`) hiç güncelleme denetlemez; bu sessiz kalmasın.
    """
    conf = root / "shell" / "src-tauri" / "tauri.conf.json"
    try:
        g = json.loads(conf.read_text(encoding="utf-8"))["plugins"]["updater"]
        pubkey, uclar = str(g.get("pubkey") or "").strip(), list(g.get("endpoints") or [])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise YayinHatasi(f"güncelleyici ayarı okunamadı ({conf.name}): {exc}") from exc
    yer_tutucu = ("OWNER", "PLACEHOLDER", "REPLACE", "CHANGEME", "TODO")
    if len(pubkey) < 40 or any(y in pubkey.upper() for y in yer_tutucu):
        raise YayinHatasi("imza anahtarı var ama tauri.conf.json plugins.updater.pubkey boş ya da yer tutucu")
    if not uclar:
        raise YayinHatasi("tauri.conf.json plugins.updater.endpoints boş")
    for u in uclar:
        if not str(u).startswith("https://") or "/OWNER/" in str(u) or "PLACEHOLDER" in str(u):
            raise YayinHatasi(f"tauri.conf.json güncelleme adresi yer tutucu ya da https değil: {u}")


def _utf8_stdio() -> None:
    """Windows CI (cp1252/cp1254) konsolunda Türkçe karakterler UnicodeEncodeError vermesin."""
    for akis in (sys.stdout, sys.stderr):
        ayar = getattr(akis, "reconfigure", None)
        if ayar is not None:
            try:
                ayar(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="Masa herkese açık (public) yayın hazırlık aracı")
    ap.add_argument("--root", type=Path, default=ROOT_DIR, help="depo kökü")
    ap.add_argument("--manifest", type=Path, default=None, help="yayın manifesti yolu (varsayılan tools/yayin-manifest.json)")
    ap.add_argument("--hedef", type=Path, default=None, help="temiz public ağaç çıktı klasörü (depo dışında)")
    ap.add_argument("--ref", default="master", help="dışa aktarılacak git referansı (varsayılan master)")
    ap.add_argument("--temizle", action="store_true", help="hedef klasör doluysa temizleyip yeniden yaz")
    ap.add_argument("--kontrol-manifest", action="store_true", help="yalnız yayın manifestini ve (varsa) etiketi doğrula")
    ap.add_argument("--tag", default=None, help="--kontrol-manifest için beklenen etiket (ör. v0.3.0)")
    ap.add_argument("--etiket-atla", action="store_true", help="git tag eşleşme denetimini atla (yalnız CI/yerel ön deneme)")
    ap.add_argument("--sir-tara", type=Path, default=None, help="verilen dizinde yalnız sır taraması çalıştır")
    ap.add_argument("--guncelleyici-denetle", action="store_true",
                    help="imzalı derleme öncesi: tauri.conf.json pubkey/endpoint gerçek mi (yer tutucuysa 1)")
    ap.add_argument("--denendi-isaretle", action="store_true", help="manifestte denendi=true işaretle")
    ap.add_argument("--kanal", choices=["stable", "preview"], default="stable", help="--denendi-isaretle kanalı")
    ap.add_argument("--surum", default=None, help="--denendi-isaretle sürümü (varsayılan VERSION)")
    ap.add_argument("--not", dest="notlar", default="", help="--denendi-isaretle kısa notu")
    ap.add_argument("--kimlik-kok", type=Path, default=None, help="iz kapısı kimlik kaynağı depo kökü")
    a = ap.parse_args(argv)

    root = a.root.resolve()
    manifest_yolu = a.manifest or (root / "tools" / "yayin-manifest.json")

    try:
        if a.sir_tara is not None:
            bulgular = sir_tara(a.sir_tara)
            if bulgular:
                for b in bulgular[:50]:
                    print(f"  [sir:{b.kural}] {b.dosya} @ {b.konum} -> {b.deger}", file=sys.stderr)
                print(f"[yayin] SIR TARAMASI BASARISIZ: {len(bulgular)} bulgu", file=sys.stderr)
                return 1
            print(f"[yayin] sir taramasi temiz: {a.sir_tara}")
            return 0

        if a.guncelleyici_denetle:
            guncelleyici_dogrula(root)
            print("[yayin] guncelleyici ayari gecerli")
            return 0

        if a.denendi_isaretle:
            surum = a.surum or surum_mod.oku(root)
            m = manifest_isaretle(manifest_yolu, surum=surum, kanal=a.kanal, denendi=True, notlar=a.notlar)
            print(f"[yayin] manifest isaretlendi: {m['tag']} ({m['channel']}, denendi=true, {m['deneme_tarihi']})")
            return 0

        if a.kontrol_manifest:
            beklenen_surum = surum_mod.oku(root)
            m = manifest_oku(
                manifest_yolu,
                beklenen_surum=beklenen_surum,
                beklenen_etiket=a.tag,
                denendi_zorunlu=True,
            )
            if not a.etiket_atla:
                etiket_dogrula(root, a.ref, m["tag"])
            print(f"[yayin] manifest gecerli: {m['tag']} kanal={m['channel']} denendi=true ({m['deneme_tarihi']})")
            return 0

        if a.hedef is None:
            ap.error("--hedef, --kontrol-manifest, --sir-tara veya --denendi-isaretle seceneklerinden biri gerekli")

        kimlik = iz_kapisi.kimlik_yukle(a.kimlik_kok or root)
        sonuc = public_agac_uret(
            root,
            a.hedef,
            ref=a.ref,
            manifest_yolu=a.manifest,
            kimlik=kimlik,
            temizle=a.temizle,
            etiket_kontrol=not a.etiket_atla,
        )
        print(
            f"[yayin] temiz public agac hazir: {sonuc.hedef} "
            f"({sonuc.tag}, {sonuc.channel}, {sonuc.dosya_sayisi} dosya, {sonuc.haric_tutulan} haric, sha256 {sonuc.agac_sha256[:16]})"
        )
        for u in sonuc.uyarilar:
            print(f"  UYARI: {u}")
        return 0
    except (YayinHatasi, surum_mod.SurumHatasi, iz_kapisi.KimlikHatasi) as exc:
        print(f"[yayin] HATA: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
