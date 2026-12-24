"""U3 + v0.4 P1: Vault profili algılama, OneDrive denetimi ve iki dilli (TR/EN) iskelet kurulumu.

Üç vault kipi:
- `yeni_iskelet`: klasör yok, boş ya da yarıda kalmış bir Masa iskelet kurulumu.
- `taninan_vault`: `AGENTS.md` ve `projeler/` (harf duyarsız) mevcut -> salt-okunur bağlan, 0 dosya yaz.
- `taninmayan_dolu`: başka dosyalar var, işaretler yok -> yazma YASAK, `<klasör>/Masa-vault` önerilir.
"""

from __future__ import annotations

import contextlib
import datetime
import os
import re
import tempfile
import unicodedata
import uuid
from collections.abc import Callable
from pathlib import Path

from .. import protocol as p
from ..vault.fs_safety import CLOSED_DIRS, fold_part, long_path

SUBFOLDER_NAME = "Masa-vault"
RAW_DATA_DIR_NAME = "ham-veri"
INCOMPLETE_MARKER = ".masa-iskelet-suruyor"
PROBE_FILE = ".masa-test-access"
TMP_SUFFIX = ".masa-tmp"
ALLOWED_LANGS = frozenset({"tr", "en"})
LANG_SUBDIRS = frozenset({"_en"})
DEFAULT_TEMPLATE_DIR = Path(__file__).resolve().parents[4] / "kurulum" / "vault-sablon"

PROFILE_NOTE_BY_LANG: dict[str, str] = {
    "tr": "00-ozet/Beni tanı.md",
    "en": "00-ozet/About me.md",
}
LEGACY_PROFILE_CANDIDATES: tuple[str, ...] = (
    "00-ozet/Beni tanı.md",
    "00-ozet/About me.md",
    "00-ozet/BENİ-TANI.md",
    "00-ozet/Ben.md",
)
_TR_ONLY_SISTEM_FILES = frozenset(
    unicodedata.normalize("NFC", f"sistem/{ad}").casefold()
    for ad in (
        "Etiket sözlüğü.md",
        "Not standardı.md",
        "AJAN-TALIMATI (ayrıntı).md",
        "Ajan dersleri.md",
        "Bağlam tarifleri.md",
        "Karar kaydı biçimi (mini ADR).md",
        "Kural denetimi.md",
        "Kural kilitleri (kancalar).md",
    )
)
DEFAULT_CHIEF_TEMPLATE_DIR = Path(__file__).resolve().parents[4] / "kurulum" / "sef-sablon"
CHIEF_DIR_NAME = "yonetim"
# Depoda araçların kendiliğinden yüklemesin diye `CLAUDE.md.sablon` gibi saklanan şablonlar; hedefte son ek düşer.
TEMPLATE_SUFFIX = ".sablon"


def _dest_rel(rel: Path) -> Path:
    """Şablon göreli yolundan hedef göreli yolu (`.sablon` son eki atılır)."""
    if rel.name.endswith(TEMPLATE_SUFFIX) and len(rel.name) > len(TEMPLATE_SUFFIX):
        return rel.with_name(rel.name[: -len(TEMPLATE_SUFFIX)])
    return rel
_WIN_LONG_THRESHOLD = 220

_FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
_ONEDRIVE_ENV_VARS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
ONEDRIVE_CODE = "onedrive_warning"
ONEDRIVE_WARNING = (
    "Seçilen klasör OneDrive eşitlemesi altında görünüyor. Bulut eşitlemesi not çakışmalarına yol açabilir; "
    "yerel bir klasör seçmen önerilir (Purrdesk veritabanı yerel klasörde kalır)."
)


class VaultInitError(ValueError):
    """Kullanıcıya gösterilebilir doğrulama/kurulum hatası: makine okunur kod + parametreler; `message` TR yedek."""

    def __init__(self, message: str, *, code: str = "vault_error", params: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.params = params or {}


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _win_long_str(path: Path | str) -> str:
    """Windows MAX_PATH (260) sınırını aşan yollar için `\\\\?\\` öneki ekler."""
    s = str(path)
    if os.name != "nt" or s.startswith("\\\\?\\") or len(s) < _WIN_LONG_THRESHOLD:
        return s
    return "\\\\?\\" + os.path.abspath(s)


def _strip_win_long(raw: str) -> str:
    """Görüntüleme/dönüş yolu için yerel `\\\\?\\` önekini temizler (`\\\\?\\UNC\\` hariç)."""
    if raw.startswith("\\\\?\\") and not raw.upper().startswith("\\\\?\\UNC\\"):
        return raw[4:]
    return raw


def _is_junction_or_symlink(path: Path) -> bool:
    """Klasör/dosya NTFS junction veya sembolik bağ mı? (Cloud Files reparse point'leri yanlış pozitif vermez.)"""
    p_win = Path(_win_long_str(path))
    try:
        if p_win.is_symlink():
            return True
        is_junc = getattr(p_win, "is_junction", None)
        if callable(is_junc) and is_junc():
            return True
    except OSError:
        return True
    return False


def validate_vault_path(value: object, what: str = "Vault", *, must_exist: bool = False) -> Path:
    """Vault veya kod yolu doğrulaması: UNC, sürücü kökü, kapalı klasör (ozel/.depolar) ve junction reddi."""
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise VaultInitError(f"{what} yolu boş ya da geçersiz", code="path_empty", params={"what": what})
    raw = _nfc(os.path.expandvars(value.strip().strip('"')))
    if raw.startswith(("\\\\", "//")):
        raise VaultInitError(
            f"{what} için ağ yolu desteklenmiyor (sunucu/paylaşım); yerel sürücüden bir klasör seç",
            code="path_unc", params={"what": what},
        )
    path = Path(raw)
    if not path.is_absolute():
        raise VaultInitError(f"{what} yolu tam yol olmalı (örn. D:/Notlarim/Vault)", code="path_not_absolute", params={"what": what})

    # Sürücü kökü denetimi (C:\, D:/): var olmasa bile abspath üstünden kontrol edilir.
    norm_abs = Path(os.path.abspath(str(path)))
    if norm_abs.parent == norm_abs:
        raise VaultInitError(f"{what} yolu sürücü kökü olamaz ({norm_abs}); içinde bir klasör seç", code="path_drive_root", params={"what": what, "path": str(norm_abs)})

    # Yol bileşenlerinde kapalı klasör denetimi (var olan ve olmayan yollar için).
    for cand in (path, norm_abs):
        if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
            raise VaultInitError(f"{what} yolu özel/kapalı bir klasörü (ozel, .depolar) gösteremez", code="path_closed", params={"what": what})

    exists = os.path.lexists(_win_long_str(norm_abs))
    if not exists:
        if must_exist:
            raise VaultInitError(f"{what} klasörü bulunamadı: {path}", code="path_not_found", params={"what": what, "path": str(path)})
        # Üst zincirde var olan en yakın dizin junction/kapalı klasör olmasın.
        anc = norm_abs.parent
        while anc.parent != anc and not os.path.lexists(_win_long_str(anc)):
            anc = anc.parent
        if os.path.lexists(_win_long_str(anc)):
            if _is_junction_or_symlink(anc):
                raise VaultInitError(f"{what} üst klasörü bağlantı (junction/symlink) olamaz: {anc}", code="path_parent_link", params={"what": what, "path": str(anc)})
            real_anc = Path(_strip_win_long(os.path.realpath(_win_long_str(anc))))
            long_anc = Path(_strip_win_long(str(long_path(real_anc))))
            for cand in (real_anc, long_anc):
                if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
                    raise VaultInitError(f"{what} yolu özel/kapalı bir klasörü (ozel, .depolar) gösteremez", code="path_closed", params={"what": what})
        return norm_abs

    if _is_junction_or_symlink(norm_abs):
        raise VaultInitError(f"{what} yolu junction veya sembolik bağ olamaz; gerçek bir yerel klasör seç", code="path_link", params={"what": what})
    if not os.path.isdir(_win_long_str(norm_abs)):
        raise VaultInitError(f"{what} yolu bir klasör olmalı (dosya seçilemez): {path}", code="path_not_folder", params={"what": what, "path": str(path)})

    real = Path(_strip_win_long(os.path.realpath(_win_long_str(norm_abs))))
    if real.parent == real:
        raise VaultInitError(f"{what} yolu sürücü kökü olamaz ({real}); içinde bir klasör seç", code="path_drive_root", params={"what": what, "path": str(real)})
    long_real = Path(_strip_win_long(str(long_path(real))))
    for cand in (path, real, long_real):
        if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
            raise VaultInitError(f"{what} yolu özel/kapalı bir klasörü (ozel, .depolar) gösteremez", code="path_closed", params={"what": what})
    return real


def _get_win_file_attributes(path: Path) -> int:
    """Windows dosya öznitelikleri (GetFileAttributesW); okunamazsa veya Windows dışıysa 0."""
    p_str = _win_long_str(path)
    if os.name != "nt" or not os.path.lexists(p_str):
        return 0
    try:
        st = os.lstat(p_str)
        return int(getattr(st, "st_file_attributes", 0))
    except OSError:
        return 0


def _is_under_prefix(path: Path, prefix: Path) -> bool:
    """`path`, `prefix`'in kendisi ya da alt öğesi mi (case-insensitive, NFC)."""
    p_parts = [_nfc(x).casefold() for x in Path(os.path.abspath(str(path))).parts]
    b_parts = [_nfc(x).casefold() for x in Path(os.path.abspath(str(prefix))).parts]
    return len(p_parts) >= len(b_parts) and p_parts[: len(b_parts)] == b_parts


def detect_onedrive(path: Path) -> tuple[bool, str | None]:
    """OneDrive klasörü veya bulut yer tutucu (RECALL_ON_DATA_ACCESS) algılar."""
    abs_path = Path(os.path.abspath(str(path)))
    # 1) Ortam değişkeni öneki (%OneDrive%, %OneDriveConsumer%, %OneDriveCommercial%)
    for env_name in _ONEDRIVE_ENV_VARS:
        val = os.environ.get(env_name, "").strip()
        if val and _is_under_prefix(abs_path, Path(val)):
            return True, ONEDRIVE_WARNING

    # 2) Yol bileşeni ("OneDrive", "OneDrive - Şirket" vb.)
    for part in abs_path.parts[1:]:
        if _nfc(part).casefold().startswith("onedrive"):
            return True, ONEDRIVE_WARNING

    # 3) Windows FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS / RECALL_ON_OPEN özniteliği
    cur = abs_path
    while True:
        attrs = _get_win_file_attributes(cur)
        if attrs & (_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | _FILE_ATTRIBUTE_RECALL_ON_OPEN):
            return True, ONEDRIVE_WARNING
        if cur.parent == cur:
            break
        cur = cur.parent

    return False, None


def _probe_writable(directory: Path) -> bool:
    """Boş veya yeni oluşturulacak klasörde geçici yoklama dosyasıyla yazma/silme izni sınar."""
    probe_dir = directory
    if not os.path.exists(_win_long_str(probe_dir)):
        # Var olan en yakın üst dizini sına (olmayan klasörü inspect sırasında oluşturma)
        cur = probe_dir.parent
        while cur.parent != cur and not os.path.exists(_win_long_str(cur)):
            cur = cur.parent
        if not os.path.isdir(_win_long_str(cur)):
            return False
        probe_dir = cur

    probe = probe_dir / f"{PROBE_FILE}.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    probe_win = _win_long_str(probe)
    try:
        fd = os.open(probe_win, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, b"ok")
        finally:
            os.close(fd)
        os.unlink(probe_win)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            if os.path.lexists(probe_win):
                os.unlink(probe_win)
        return False


def _ci_child(directory: Path, name: str) -> Path | None:
    """Klasör içinde büyük-küçük harf duyarsız doğrudan alt öğe arar."""
    target = _nfc(name).casefold()
    try:
        with os.scandir(_win_long_str(directory)) as it:
            for entry in it:
                if _nfc(entry.name).casefold() == target:
                    return directory / entry.name
    except OSError:
        return None
    return None


def _has_skills_dir(vault_root: Path) -> bool:
    """`jarvis-skills/LOCK.json` veya `skills/` var mı (harf duyarsız)."""
    skills = _ci_child(vault_root, "skills")
    if skills is not None and os.path.isdir(_win_long_str(skills)):
        return True
    js = _ci_child(vault_root, "jarvis-skills")
    if js is not None and os.path.isdir(_win_long_str(js)):
        lock = _ci_child(js, "LOCK.json")
        if lock is not None and os.path.isfile(_win_long_str(lock)):
            return True
    return False


def profile_note_rel(lang: str = "tr") -> str:
    """Seçilen dile göre varsayılan profil notunun vault'a göreli POSIX yolu."""
    dil = lang.strip() or "tr"
    if dil not in ALLOWED_LANGS:
        raise VaultInitError(f"Desteklenmeyen dil: {lang!r}", code="unsupported_lang", params={"lang": str(lang)})
    return PROFILE_NOTE_BY_LANG[dil]


def find_profile_note(vault_root: Path | str) -> Path | None:
    """Mevcut vault'taki profil notunu bulur (`Beni tanı.md`, `About me.md`, `BENİ-TANI.md`, eski `Ben.md`)."""
    root = Path(vault_root)
    ozet_dir = _ci_child(root, "00-ozet")
    if ozet_dir is None or _is_junction_or_symlink(ozet_dir) or not os.path.isdir(_win_long_str(ozet_dir)):
        return None
    for rel in LEGACY_PROFILE_CANDIDATES:
        fname = rel.rsplit("/", 1)[-1]
        cand = _ci_child(ozet_dir, fname)
        if cand is not None and not _is_junction_or_symlink(cand) and os.path.isfile(_win_long_str(cand)):
            return cand
    return None


def default_raw_data_dir(data_dir: Path | None, vault_root: Path) -> Path:
    """Ham veri arşivleri için vault dışı varsayılan klasör yolu (`<data_dir>/ham-veri` veya vault kardeşi)."""
    v_abs = Path(os.path.abspath(str(vault_root)))
    if data_dir is not None:
        cand = Path(os.path.abspath(str(data_dir))) / RAW_DATA_DIR_NAME
        if not _is_under_prefix(cand, v_abs):
            return cand
    return v_abs.parent / RAW_DATA_DIR_NAME


def _resolve_raw_data_dir(raw_data_dir: Path | str | None, vault_root: Path) -> str:
    """`{{RAW_DATA_DIR}}` yer tutucusunu doğrular; vault içi yol reddedilir."""
    if raw_data_dir is None or not str(raw_data_dir).strip():
        return default_raw_data_dir(None, vault_root).as_posix()
    validated = validate_vault_path(str(raw_data_dir), "Ham veri", must_exist=False)
    v_abs = Path(os.path.abspath(str(vault_root)))
    if _is_under_prefix(validated, v_abs):
        raise VaultInitError("Ham veri klasörü vault klasörünün içinde olamaz; vault dışında yerel bir klasör seç", code="raw_inside_vault")
    return validated.as_posix()


def _iter_template_files(src_root: Path, lang: str) -> list[tuple[Path, Path]]:
    """Dil için `(kaynak_dosya, hedef_goreli_yol)` listesini sıralı döner.

    - `tr`: `src_root` kökü (`_en/` gibi dil klasörleri hariç).
    - `en`: `src_root/_en/` varsa onu kullanır; ek ortak `sistem/` dosyaları (örn. P2 `ORKESTRASYON.md`)
      çevirisiz ise yedek olarak eklenir. Özel düz `template_dir` verildiyse köke düşer.
    """
    if lang == "en":
        en_root = src_root / "_en"
        if en_root.is_dir():
            pairs: list[tuple[Path, Path]] = []
            seen_ci: set[str] = set()
            for f in sorted(p_file for p_file in en_root.rglob("*") if p_file.is_file()):
                rel = _dest_rel(f.relative_to(en_root))
                pairs.append((f, rel))
                seen_ci.add(_nfc(rel.as_posix()).casefold())
            # Paralel paketlerin (P2) kökteki `sistem/` altına ekleyebileceği dil-bağımsız ortak dosyalar.
            sistem_root = src_root / "sistem"
            if sistem_root.is_dir():
                for f in sorted(p_file for p_file in sistem_root.iterdir() if p_file.is_file()):
                    rel = _dest_rel(f.relative_to(src_root))
                    rel_ci = _nfc(rel.as_posix()).casefold()
                    if rel_ci not in seen_ci and rel_ci not in _TR_ONLY_SISTEM_FILES:
                        pairs.append((f, rel))
                        seen_ci.add(rel_ci)
            pairs.sort(key=lambda item: item[1].as_posix())
            return pairs

    out: list[tuple[Path, Path]] = []
    for f in sorted(p_file for p_file in src_root.rglob("*") if p_file.is_file()):
        rel = f.relative_to(src_root)
        if rel.parts and rel.parts[0] in LANG_SUBDIRS:
            continue
        out.append((f, _dest_rel(rel)))
    return out


def _template_rel_paths(template_dir: Path | None) -> set[str]:
    """Şablondaki dosyaların (TR + EN birleşimi) göreli yolları (NFC, casefold, `/` ayraçlı)."""
    src = Path(template_dir) if template_dir is not None else DEFAULT_TEMPLATE_DIR
    if not src.is_dir():
        return set()
    rels: set[str] = set()
    for lang in ALLOWED_LANGS:
        for _src_file, rel in _iter_template_files(src, lang):
            rels.add(_nfc(rel.as_posix()).casefold())
    return rels


def _marker_is_trustworthy(root: Path, template_dir: Path | None) -> bool:
    """Çökmüş iskelet işareti yalnız klasörde Masa'nın yazabileceği yollar varsa geçerlidir.

    İzinli: şablon dosyaları (TR/EN), işaret, `.masa-tmp` geçici dosyaları, yoklama dosyaları. Başka her dosya
    (ya da bağlantı/junction) işareti geçersiz kılar: elle konmuş işaret tanınan/dolu klasöre yazma izni vermez.
    """
    allowed = _template_rel_paths(template_dir)
    if not allowed:
        return False
    marker_cf = INCOMPLETE_MARKER.casefold()
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        cur, prefix = stack.pop()
        try:
            entries = list(os.scandir(_win_long_str(cur)))
        except OSError:
            return False
        for e in entries:
            full = cur / e.name
            if _is_junction_or_symlink(full):
                return False
            rel = _nfc(f"{prefix}/{e.name}" if prefix else e.name).casefold()
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                return False
            if is_dir:
                stack.append((full, f"{prefix}/{e.name}" if prefix else e.name))
                continue
            name_cf = _nfc(e.name).casefold()
            if rel == marker_cf or name_cf.endswith(TMP_SUFFIX) or name_cf.startswith(PROBE_FILE):
                continue
            if rel not in allowed:
                return False
    return True


def inspect_vault(path: Path | str, *, template_dir: Path | None = None) -> p.VaultInspectResult:
    """Vault klasörünü inceler; mevcut vault'a veya tanınmayan dolu klasöre tek bayt yazmaz."""
    validated = validate_vault_path(str(path), "Vault", must_exist=False)
    is_od, od_warn = detect_onedrive(validated)

    if not os.path.exists(_win_long_str(validated)):
        can_write = _probe_writable(validated)
        return p.VaultInspectResult(
            path=str(validated),
            mode="yeni_iskelet",
            is_onedrive=is_od,
            onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
            file_count=0,
            can_write=can_write,
            subfolder_suggested=None,
            has_skills=False,
        )

    try:
        entries = list(os.scandir(_win_long_str(validated)))
    except PermissionError:
        return p.VaultInspectResult(
            path=str(validated),
            mode="taninmayan_dolu",
            is_onedrive=is_od,
            onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
            file_count=0,
            can_write=False,
            subfolder_suggested=None,
            has_skills=False,
        )

    names_ci = {_nfc(e.name).casefold(): e for e in entries}

    # Yarıda kalmış iskelet kurulumu işareti: kaldığı yerden tamamlanabilir.
    if INCOMPLETE_MARKER.casefold() in names_ci and _marker_is_trustworthy(validated, template_dir):
        visible_count = sum(1 for k in names_ci if k != INCOMPLETE_MARKER.casefold() and not k.endswith(TMP_SUFFIX))
        can_write = _probe_writable(validated)
        return p.VaultInspectResult(
            path=str(validated),
            mode="yeni_iskelet",
            is_onedrive=is_od,
            onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
            file_count=visible_count,
            can_write=can_write,
            subfolder_suggested=None,
            has_skills=_has_skills_dir(validated),
        )

    if not entries:
        can_write = _probe_writable(validated)
        return p.VaultInspectResult(
            path=str(validated),
            mode="yeni_iskelet",
            is_onedrive=is_od,
            onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
            file_count=0,
            can_write=can_write,
            subfolder_suggested=None,
            has_skills=False,
        )

    agents_entry = names_ci.get("agents.md")
    proj_entry = names_ci.get("projeler")
    is_agents_file = agents_entry is not None and agents_entry.is_file(follow_symlinks=False)
    is_proj_dir = proj_entry is not None and proj_entry.is_dir(follow_symlinks=False)
    if is_proj_dir and _is_junction_or_symlink(validated / proj_entry.name):
        raise VaultInitError("Vault içindeki 'projeler' klasörü junction veya sembolik bağ olamaz", code="projeler_junction")

    if is_agents_file and is_proj_dir:
        # Tanınan vault: DİSKE HİÇBİR YOKLAMA DOSYASI YAZILMAZ (SHA değişmezlik garantisi).
        return p.VaultInspectResult(
            path=str(validated),
            mode="taninan_vault",
            is_onedrive=is_od,
            onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
            file_count=len(entries),
            can_write=True,
            subfolder_suggested=None,
            has_skills=_has_skills_dir(validated),
        )

    # Tanınmayan dolu klasör: yazma YASAK, <klasör>/Masa-vault önerilir.
    return p.VaultInspectResult(
        path=str(validated),
        mode="taninmayan_dolu",
        is_onedrive=is_od,
        onedrive_warning=od_warn,
            onedrive_code=ONEDRIVE_CODE if is_od else None,
            onedrive_params={} if is_od else None,
        file_count=len(entries),
        can_write=False,
        subfolder_suggested=SUBFOLDER_NAME,
        has_skills=False,
    )


def resolve_subfolder(path: Path | str, subfolder: str = SUBFOLDER_NAME) -> Path:
    """Tanınmayan dolu klasör için onaylanan alt klasör yolunu doğrular ve döner."""
    base = validate_vault_path(str(path), "Vault", must_exist=True)
    clean_sub = _nfc(subfolder).strip()
    if not clean_sub or "/" in clean_sub or "\\" in clean_sub or clean_sub in (".", ".."):
        raise VaultInitError("Geçersiz alt klasör adı", code="invalid_subfolder")
    return validate_vault_path(str(base / clean_sub), "Vault", must_exist=False)


def _cleanup_stale_tmp(root: Path) -> None:
    """Önceki yarıda kalmış iskelet kurulumundan kalan `.masa-tmp` geçici dosyalarını temizler."""
    for dirpath, _dirnames, filenames in os.walk(_win_long_str(root)):
        d = Path(_strip_win_long(dirpath))
        if _is_junction_or_symlink(d):
            continue
        for fname in filenames:
            # Yalnız Masa'nın kendi geçici dosyaları (`.masa.<rastgele>.masa-tmp`); kullanıcının `*.masa-tmp` dosyasına dokunulmaz.
            if fname.startswith(".masa.") and fname.endswith(TMP_SUFFIX):
                with contextlib.suppress(OSError):
                    os.unlink(_win_long_str(d / fname))


def _atomic_write_text(dest: Path, text: str) -> None:
    _atomic_write_bytes(dest, text.encode("utf-8"))


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    """Aynı klasörde `.masa-tmp` geçici dosya + fsync + os.replace; yarım dosya bırakmaz."""
    parent_win = _win_long_str(dest.parent)
    os.makedirs(parent_win, exist_ok=True)
    if _is_junction_or_symlink(dest.parent):
        raise VaultInitError(f"Hedef alt klasör junction/symlink olamaz: {dest.parent}", code="target_link", params={"path": str(dest.parent)})
    fd, tmp_name = tempfile.mkstemp(prefix=".masa.", suffix=TMP_SUFFIX, dir=parent_win)
    tmp_path: str | None = tmp_name
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, _win_long_str(dest))
        tmp_path = None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


def _clean_user_name(user_name: str, lang: str) -> str:
    """Tek satır, kontrol/bidi karaktersiz, en çok 80 karakter; boşsa dil varsayılanı."""
    filtered = "".join(
        " " if unicodedata.category(c) == "Cc" else c
        for c in _nfc(user_name)
        if unicodedata.category(c) != "Cf"
    )
    cleaned = " ".join(filtered.split())[:80]
    if cleaned:
        return cleaned
    return "User" if lang == "en" else "Kullanıcı"


_PLACEHOLDER_RE = re.compile(
    r"\{\{(?:AD|DIL|VAULT|TARIH|RAW_DATA_DIR|DUYARLILIK_PROFIL|DUYARLILIK_OZEL|GIRIS)\}\}|\{\{KOD_KLASORU\}\}/?"
)


def _render_template(
    raw: str,
    *,
    vault_root: Path,
    user_name: str,
    lang: str,
    today: str,
    raw_data_dir: str | None = None,
) -> str:
    dil = lang.strip() or "tr"
    if dil not in ALLOWED_LANGS:
        raise VaultInitError(f"Desteklenmeyen dil: {lang!r}", code="unsupported_lang", params={"lang": str(lang)})
    ad = _clean_user_name(user_name, dil)
    ham_veri = raw_data_dir.strip() if isinstance(raw_data_dir, str) and raw_data_dir.strip() else default_raw_data_dir(None, vault_root).as_posix()
    values = {
        "{{AD}}": ad,
        "{{DIL}}": dil,
        "{{VAULT}}": vault_root.as_posix(),
        "{{TARIH}}": today,
        "{{RAW_DATA_DIR}}": ham_veri,
        "{{DUYARLILIK_PROFIL}}": "E3",
        "{{DUYARLILIK_OZEL}}": "E4",
        # Dil-bağımsız ortak `sistem/` notlarındaki giriş notu bağlantısı: TR vault `Dizin.md`, EN vault `Index.md`.
        "{{GIRIS}}": "Index" if dil == "en" else "Dizin",
        "{{KOD_KLASORU}}/": "",
        "{{KOD_KLASORU}}": "",
    }
    return _PLACEHOLDER_RE.sub(lambda m: values[m.group(0)], raw)


def init_skeleton(
    vault_root: Path | str,
    user_name: str = "",
    lang: str = "tr",
    *,
    template_dir: Path | None = None,
    today: str | None = None,
    raw_data_dir: Path | str | None = None,
    on_file_written: Callable[[Path], None] | None = None,
) -> list[Path]:
    """Boş veya yarıda kalmış klasöre nötr, iki dilli (TR/EN) vault iskeleti kurar.

    - `taninan_vault`: 0 dosyaya dokunur, `[]` döner (SHA değişmezlik garantisi).
    - `taninmayan_dolu`: `VaultInitError` (`ValueError` alt sınıfı) fırlatır, 0 dosya yazar.
    - `yeni_iskelet`: var olan dosyaların üzerine ASLA yazmaz; atomik `.masa-tmp` + `os.replace` kullanır.
    """
    dil = lang.strip() or "tr"
    if dil not in ALLOWED_LANGS:
        raise VaultInitError(f"Desteklenmeyen dil: {lang!r}", code="unsupported_lang", params={"lang": str(lang)})

    info = inspect_vault(vault_root, template_dir=template_dir)
    if info.mode == "taninan_vault":
        return []
    if info.mode == "taninmayan_dolu":
        raise VaultInitError("Tanınmayan dolu klasöre yazılamaz", code="vault_not_recognized")
    if not info.can_write:
        raise VaultInitError("Seçilen klasör salt okunur veya yazma izni yok", code="vault_readonly")

    target = Path(info.path)
    resolved_raw = _resolve_raw_data_dir(raw_data_dir, target)
    src_root = Path(template_dir) if template_dir is not None else DEFAULT_TEMPLATE_DIR
    if not src_root.is_dir():
        raise VaultInitError(f"Vault şablon klasörü bulunamadı: {src_root}", code="template_dir_missing", params={"path": str(src_root)})

    try:
        os.makedirs(_win_long_str(target), exist_ok=True)
    except OSError as exc:
        raise VaultInitError(f"Vault klasörü oluşturulamadı (salt okunur/izin hatası): {exc}", code="vault_mkdir_failed", params={"error": str(exc)}) from None

    if not _probe_writable(target):
        raise VaultInitError("Seçilen klasör salt okunur veya yazma izni yok", code="vault_readonly")

    # Yarıda kesilme işaretini baştan koy; tüm şablonlar tamamlanınca kaldır.
    marker = target / INCOMPLETE_MARKER
    _atomic_write_text(marker, "suruyor\n")
    _cleanup_stale_tmp(target)

    day = today or datetime.date.today().isoformat()
    created: list[Path] = []
    template_files = _iter_template_files(src_root, dil)

    for src_file, rel in template_files:
        dest = target / rel
        if os.path.lexists(_win_long_str(dest)):
            continue  # Var olan dosyanın üzerine ASLA yazma
        # Alt klasör zincirinde junction olmasın
        cur = target
        for part in rel.parts[:-1]:
            cur = cur / part
            if os.path.lexists(_win_long_str(cur)) and _is_junction_or_symlink(cur):
                raise VaultInitError(f"Vault alt klasörü junction/symlink olamaz: {cur}", code="vault_subfolder_link", params={"path": str(cur)})
        raw = src_file.read_text(encoding="utf-8")
        rendered = _render_template(
            raw,
            vault_root=target,
            user_name=user_name,
            lang=dil,
            today=day,
            raw_data_dir=resolved_raw,
        )
        _atomic_write_text(dest, rendered)
        created.append(dest)
        if on_file_written is not None:
            on_file_written(dest)

    with contextlib.suppress(OSError):
        os.unlink(_win_long_str(marker))
    return created


def init_chief_desk(
    desk_root: Path | str,
    *,
    vault_root: Path | str,
    code_root: Path | str | None = None,
    user_name: str = "",
    lang: str = "tr",
    template_dir: Path | None = None,
    today: str | None = None,
) -> list[Path]:
    """Şef masası klasörünü (`CLAUDE.md` + `AGENTS.md`) şablondan kurar; var olan dosyanın üzerine ASLA yazmaz.

    - Klasör yoksa ya da boşsa: şablon dosyaları yazılır.
    - Klasörde yalnız şablon dosyaları varsa (yarıda kalmış kurulum): eksikler tamamlanır, var olanlara dokunulmaz.
    - Klasörde başka bir şey varsa (kullanıcının kendi klasörü/deposu): hiçbir şey yazılmaz, `[]` döner.
    - Şablonun dil klasörü yoksa EN kurulumda `[]` döner; `_en` klasörü varsa İngilizce şablonlar yazılır.
    """
    dil = lang.strip() or "tr"
    if dil not in ALLOWED_LANGS:
        raise VaultInitError(f"Desteklenmeyen dil: {lang!r}", code="unsupported_lang", params={"lang": str(lang)})
    src_root = Path(template_dir) if template_dir is not None else DEFAULT_CHIEF_TEMPLATE_DIR
    if dil != "tr":
        src_root = src_root / f"_{dil}"
    if not src_root.is_dir():
        return []
    files = sorted(
        (f, _dest_rel(f.relative_to(src_root)))
        for f in src_root.rglob("*")
        if f.is_file() and not (f.relative_to(src_root).parts[0] in LANG_SUBDIRS)
    )
    if not files:
        return []

    target = validate_vault_path(str(desk_root), "Şef klasörü", must_exist=False)
    vault = Path(os.path.abspath(str(vault_root)))
    if _is_under_prefix(target, vault):
        raise VaultInitError("Şef klasörü vault klasörünün içinde olamaz", code="chief_inside_vault")
    allowed = {_nfc(rel.as_posix()).casefold() for _f, rel in files}
    target_win = _win_long_str(target)
    if os.path.lexists(target_win):
        if not os.path.isdir(target_win):
            raise VaultInitError(f"Şef klasörü yolu bir klasör değil: {target}", code="chief_not_folder", params={"path": str(target)})
        for dirpath, _dirs, names in os.walk(target_win):
            base = Path(_strip_win_long(dirpath))
            for name in names:
                rel = _nfc((base / name).relative_to(target).as_posix()).casefold()
                if rel not in allowed and not name.endswith(TMP_SUFFIX):
                    return []  # kullanıcının kendi klasörü: tek bayt yazılmaz
    else:
        try:
            os.makedirs(target_win, exist_ok=True)
        except OSError as exc:
            raise VaultInitError(f"Şef klasörü oluşturulamadı: {exc}", code="chief_mkdir_failed", params={"error": str(exc)}) from None

    kod = Path(os.path.abspath(str(code_root))).as_posix() if code_root else target.parent.as_posix()
    day = today or datetime.date.today().isoformat()
    created: list[Path] = []
    for src_file, rel in files:
        dest = target / rel
        if os.path.lexists(_win_long_str(dest)):
            continue
        rendered = _render_template(
            src_file.read_text(encoding="utf-8"), vault_root=vault, user_name=user_name, lang=dil, today=day
        ).replace("{{KOD}}", kod)
        _atomic_write_text(dest, rendered)
        created.append(dest)
    return created
