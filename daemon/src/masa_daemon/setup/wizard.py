"""U3: Kurulum sihirbazı orkestrasyonu ve `durum.json` kalıcılığı.

`SetupService` tarafından çağrılır; `vault_init`, `project_scan`, `localcfg` ve `data/kurulum/durum.json`
arasındaki eşgüdümü tek yerde toplar.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import protocol as p
from . import arac_algi
from . import detect as det
from . import localcfg, project_scan, tanisma, vault_init

_KURULUM_ADIM_PATH = Path(__file__).resolve().parents[4] / "tools" / "kurulum_adim.py"
_TALIMAT_PATH = Path(__file__).resolve().parents[4] / "tools" / "talimat.py"
_YALITIM_PATH = Path(__file__).resolve().parents[4] / "tools" / "ajan_yalitim.py"
_YALITIM_MOD: Any = None
_ADIM_MOD: Any = None
_TALIMAT_MOD: Any = None
_TALIMAT_ARAC = {"claude": "claude", "agy": "agy", "gemini": "agy", "codex": "codex"}


def _load_kurulum_adim() -> Any:
    global _ADIM_MOD
    if _ADIM_MOD is not None:
        return _ADIM_MOD
    if not _KURULUM_ADIM_PATH.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("masa_kurulum_adim", _KURULUM_ADIM_PATH)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _ADIM_MOD = mod
        return mod
    except Exception:
        return None


def _load_talimat() -> Any:
    global _TALIMAT_MOD
    if _TALIMAT_MOD is None:
        spec = importlib.util.spec_from_file_location("masa_talimat", _TALIMAT_PATH)
        if spec is None or spec.loader is None:
            raise vault_init.VaultInitError(f"Talimat aracı yüklenemedi: {_TALIMAT_PATH}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod  # dataclass'lar modülü sys.modules'ta arar
        try:
            spec.loader.exec_module(mod)
        except (OSError, SyntaxError) as exc:
            sys.modules.pop(spec.name, None)
            raise vault_init.VaultInitError(f"Talimat aracı yüklenemedi: {exc}") from exc
        _TALIMAT_MOD = mod
    return _TALIMAT_MOD


def link_instructions(vault: Path, selected_tools: list[str], user_name: str, lang: str, code_root: Path | None) -> list[str]:
    """Seçili araçların global talimat dosyalarına Masa bloğu ekler (yalnız kullanıcı onayıyla çağrılır).

    Tek bir dosyadaki hata sihirbazı düşürmez; sonuç satırları (`durum|yol[|ayrıntı]`) `durum.json` sihirbaz
    bölümüne yazılır (`olusturulanlar`'a GİRMEZ: temizlik listesi silme yapar, kaldırma blok keşfiyle yürür).
    """
    araclar = tuple(dict.fromkeys(_TALIMAT_ARAC[t] for t in selected_tools if t in _TALIMAT_ARAC))
    if not araclar:
        return []
    mod = _load_talimat()
    kod = code_root.as_posix() if code_root is not None else ""
    sonuc = mod.hepsini_ekle(None, vault, araclar, ad=user_name.strip(), dil=lang or "tr", kod=kod)
    return [f"{s.durum}|{s.yol}" + (f"|{s.ayrinti}" if s.ayrinti else "") for s in sonuc]


def _load_yalitim() -> Any:
    global _YALITIM_MOD
    if _YALITIM_MOD is None:
        spec = importlib.util.spec_from_file_location("masa_ajan_yalitim", _YALITIM_PATH)
        if spec is None or spec.loader is None:
            raise vault_init.VaultInitError(f"Yalıtım aracı yüklenemedi: {_YALITIM_PATH}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        try:
            spec.loader.exec_module(mod)
        except (OSError, SyntaxError, ImportError) as exc:
            sys.modules.pop(spec.name, None)
            raise vault_init.VaultInitError(f"Yalıtım aracı yüklenemedi: {exc}") from exc
        _YALITIM_MOD = mod
    return _YALITIM_MOD


def apply_agent_isolation(vault: Path, masa_root: Path) -> list[str]:
    """Claude hesaplarının settings.json'una deny bloğu (yalnız kullanıcı onayıyla çağrılır; tam yalıtım değildir).

    Tek dosyadaki hata sihirbazı düşürmez; sonuç satırları (`durum|yol`) durum.json'a yazılır, `olusturulanlar`'a
    girmez (kaldırma `ajan_yalitim kaldir` ile yan dosyadan geri alır).
    """
    try:
        mod = _load_yalitim()
    except vault_init.VaultInitError as exc:
        return [f"hata|{exc}"]
    ev = mod.talimat.ev_klasoru()
    kurallar = mod.kurallar(vault, masa_root, ev)
    out: list[str] = []
    for yol in mod.hedefler(ev):
        try:
            durum = mod.uygula(yol, kurallar)
        except (mod.talimat.TalimatHata, OSError, KeyError, ValueError) as exc:
            durum = f"hata: {type(exc).__name__}"
        out.append(f"{durum}|{yol}")
    return out


def durum_file(data_dir: Path) -> Path:
    return data_dir / "kurulum" / "durum.json"


def _read_sihirbaz_raw(path: Path) -> dict[str, Any] | None:
    mod = _load_kurulum_adim()
    if mod is not None:
        return mod.sihirbaz_oku(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sih = data.get("sihirbaz") if isinstance(data, dict) else None
    return dict(sih) if isinstance(sih, dict) else None


def _write_sihirbaz_raw(
    path: Path,
    payload: dict[str, Any],
    *,
    created_paths: list[str] | None = None,
    completed: bool = False,
) -> None:
    mod = _load_kurulum_adim()
    if mod is not None:
        mod.sihirbaz_yaz(path, payload, olusturulanlar=created_paths, tamamlandi=completed)
        return
    # Yedek yol (tools/kurulum_adim.py yoksa aynı şemayla atomik yaz)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            doc = {}
    except (OSError, ValueError):
        doc = {}
    doc.setdefault("surum", 1)
    doc["guncelleme"] = datetime.now(UTC).isoformat(timespec="seconds")
    doc.setdefault("adimlar", {})
    doc["sihirbaz"] = dict(payload)
    fd, tmp_name = tempfile.mkstemp(prefix="durum.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)


def detect_wizard_tools(detect_fn: Callable[[str], dict[str, str | None]] = det.detect) -> list[p.WizardToolStatus]:
    out: list[p.WizardToolStatus] = []
    # saha(d): araçlar paralel algılanır; en yavaş araç kadar beklenir (araç sayısı x zaman aşımı değil)
    with ThreadPoolExecutor(max_workers=len(det.WIZARD_TARGETS)) as pool:
        infos = list(pool.map(detect_fn, det.WIZARD_TARGETS))
    for target, info in zip(det.WIZARD_TARGETS, infos, strict=True):
        out.append(
            p.WizardToolStatus(
                target=target,  # type: ignore[arg-type]
                state=info["state"],  # type: ignore[arg-type]
                version=info.get("version"),
                path=info.get("path"),
                manual_url=det.MANUAL_URL[target],
            )
        )
    return out


def build_wizard_state(
    data_dir: Path,
    config: Any = None,
    detect_fn: Callable[[str], dict[str, str | None]] = det.detect,
) -> p.WizardState:
    saved = _read_sihirbaz_raw(durum_file(data_dir)) or {}
    detected = detect_wizard_tools(detect_fn)

    vault_root = str(saved.get("vault_root") or "")
    code_root = str(saved.get("code_root") or "")
    vault_mode = saved.get("vault_mode")
    if not vault_root and config is not None and config.vault_root.is_dir():
        vault_root = str(config.vault_root)
        with contextlib.suppress(vault_init.VaultInitError):
            vault_mode = vault_init.inspect_vault(config.vault_root).mode
    if not code_root and config is not None and config.code_root.is_dir():
        code_root = str(config.code_root)

    valid_modes = {"yeni_iskelet", "taninan_vault", "taninmayan_dolu"}
    mode_val = vault_mode if vault_mode in valid_modes else None

    valid_steps = {"dil", "hitap", "vault", "kod", "araclar", "profil", "tamam"}
    step_val = saved.get("current_step") if saved.get("current_step") in valid_steps else "dil"

    valid_profiles = {"minimal", "yazilim", "web", "oyun"}
    profile_val = saved.get("skill_profile") if saved.get("skill_profile") in valid_profiles else "yazilim"

    sel_tools = saved.get("selected_tools")
    if not isinstance(sel_tools, list) or not all(isinstance(x, str) for x in sel_tools):
        sel_tools = ["claude", "agy"]

    return p.WizardState(
        current_step=step_val,  # type: ignore[arg-type]
        lang=str(saved.get("lang") or "tr"),
        user_name=str(saved.get("user_name") or ""),
        vault_root=vault_root,
        vault_mode=mode_val,  # type: ignore[arg-type]
        code_root=code_root,
        project_suggestions=[],
        selected_tools=sel_tools,
        detected_tools=detected,
        skill_profile=profile_val,  # type: ignore[arg-type]
        completed=bool(saved.get("completed", False)),
        tanisma_bekliyor=_tanisma_pending(data_dir),
    )


def _tanisma_pending(data_dir: Path) -> bool:
    try:
        return tanisma.has_pending_sync(data_dir)
    except (tanisma.TanismaError, OSError):
        return False


def _refresh_capabilities(data_dir: Path) -> dict[str, Any] | None:
    """v0.4 P2: Kurulu CLI araçlarını algılar ve `data/kurulum/capabilities.json` dosyasını günceller (sır okumaz)."""
    try:
        return arac_algi.refresh_capabilities(data_dir)
    except Exception:  # noqa: BLE001 - algılama hatası sihirbazı düşürmez
        return None


def _link_skills(
    config_root: Path,
    data_dir: Path,
    selected_tools: list[str],
    *,
    skill_profile: str | None = None,
    detected_tools: tuple[str, ...] | None = None,
) -> None:
    """U6/v0.4 P2: seçilen araçların skill klasörlerine paket/skills bağlanır (profil + algılanan opsiyonel CLI uyumlu)."""
    if not selected_tools or not (config_root / "paket" / "skills").is_dir():
        return
    mod = _load_kurulum_adim()
    if mod is None or not hasattr(mod, "skills_adimi"):
        return
    with contextlib.suppress(Exception):
        mod.skills_adimi(
            durum_file(data_dir),
            config_root,
            "sihirbaz",
            None,
            tuple(selected_tools),
            profil=skill_profile,
            algilanan_araclar=detected_tools,
        )


def submit_wizard(
    *,
    config_root: Path,
    data_dir: Path,
    params: p.SetupWizardSubmitParams,
    template_dir: Path | None = None,
) -> tuple[Path, p.VaultMode, list[Path]]:
    """Sihirbaz seçimlerini atomik uygular: iskelet (gerekirse), proje kartları, `masa.local.toml`, `durum.json`.

    - `taninan_vault` seçilirse HİÇBİR dosya yazılmaz (iskelet de, proje kartları da; SHA değişmez).
    - `taninmayan_dolu` seçilirse `use_subfolder=True` olmadan yazmaz; onaylıysa `<klasör>/Masa-vault` kullanılır.
    """
    if (params.lang.strip() or "tr") not in vault_init.ALLOWED_LANGS:
        raise vault_init.VaultInitError(f"Desteklenmeyen dil: {params.lang!r}")
    info = vault_init.inspect_vault(params.vault_root, template_dir=template_dir)
    if info.mode == "taninmayan_dolu":
        if not params.use_subfolder:
            raise vault_init.VaultInitError(
                "Tanınmayan dolu klasöre yazılamaz; altında 'Masa-vault' alt klasörü oluşturmayı onayla"
            )
        target_vault = vault_init.resolve_subfolder(info.path)
        info = vault_init.inspect_vault(target_vault, template_dir=template_dir)
        if info.mode == "taninmayan_dolu":
            raise vault_init.VaultInitError(
                f"Alt klasör de tanınmayan dosyalarla dolu, yazılamadı: {target_vault}"
            )
    else:
        target_vault = Path(info.path)

    raw_data_dir = vault_init.default_raw_data_dir(data_dir, target_vault)

    # Kod klasörü doğrulama, oluşturma ve yazılabilirlik denetimi vault iskeleti diske yazılmadan ÖNCE yapılır;
    # aksi halde hata sonrası tekrar denemede vault `taninan_vault` görünür ve seçili proje kartları atlanır.
    valid_code: Path | None = None
    if params.code_root and params.code_root.strip():
        valid_code = vault_init.validate_vault_path(params.code_root, "Kod")
        if valid_code.exists() and not valid_code.is_dir():
            raise vault_init.VaultInitError(f"Kod yolu bir klasör değil: {valid_code}")
        if not valid_code.is_dir():  # yeni kullanıcı: seçilen kod klasörü yoksa oluşturulur (terminal "bulunamadı" demesin)
            try:
                valid_code.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise vault_init.VaultInitError(f"Kod klasörü oluşturulamadı: {valid_code} ({exc.strerror or exc})") from exc
        try:
            with tempfile.NamedTemporaryFile(dir=valid_code, prefix=".masa-probe-", delete=True):
                pass
        except OSError as exc:
            raise vault_init.VaultInitError(f"Kod klasörü yazılabilir değil: {valid_code} ({exc.strerror or exc})") from exc

    created: list[Path] = []
    if info.mode == "yeni_iskelet":
        created.extend(
            vault_init.init_skeleton(
                target_vault,
                user_name=params.user_name,
                lang=params.lang,
                template_dir=template_dir,
                raw_data_dir=raw_data_dir,
            )
        )

    # Kartlar yalnız bu çağrıda yeni kurulan iskelete yazılır; tanınan (mevcut) vault'a asla.
    # `already_in_vault` ve `selected` istemciden gelir, güvenilmez: sunucuda yeniden hesaplanır.
    if info.mode == "yeni_iskelet" and valid_code is not None:
        fresh = {s.rel_code_path.casefold(): s for s in project_scan.scan_git_projects(valid_code, target_vault)}
        # Ad, dal, kimlik, yol sunucu taramasından alınır; istemci yalnız HANGİSİNİN seçildiğini söyler.
        selected_projects = [
            srv for proj in params.projects
            if proj.selected and (srv := fresh.get(proj.rel_code_path.casefold())) is not None and not srv.already_in_vault
        ]
        if selected_projects:
            created.extend(project_scan.create_project_cards(target_vault, selected_projects))

    localcfg.write_paths(config_root, str(target_vault), str(valid_code) if valid_code is not None else None)

    instruction_results = (
        link_instructions(target_vault, list(params.selected_tools), params.user_name, params.lang, valid_code)
        if params.link_instructions
        else []
    )
    isolation_results = apply_agent_isolation(target_vault, data_dir.parent) if params.agent_isolation else []

    capabilities = _refresh_capabilities(data_dir)
    detected_ai = tuple(capabilities["installed_ai_clis"]) if capabilities is not None else None

    persisted = {
        "current_step": "tamam",
        "lang": params.lang or "tr",
        "user_name": params.user_name.strip(),
        "vault_root": target_vault.as_posix(),
        "vault_mode": info.mode,
        "raw_data_dir": raw_data_dir.as_posix(),
        "code_root": valid_code.as_posix() if valid_code is not None else "",
        "selected_tools": list(params.selected_tools),
        "skill_profile": params.skill_profile,
        "instruction_results": instruction_results,
        "isolation_results": isolation_results,
        "capabilities_mode": capabilities["mode"] if capabilities is not None else None,
        "recommended_optional_skills": list(capabilities["recommended_optional_skills"]) if capabilities is not None else [],
        "completed": True,
    }
    _write_sihirbaz_raw(
        durum_file(data_dir),
        persisted,
        created_paths=None,  # kullanıcı vault dosyaları temizlik listesine ASLA girmez
        completed=True,
    )
    _link_skills(
        config_root,
        data_dir,
        params.selected_tools,
        skill_profile=params.skill_profile,
        detected_tools=detected_ai,
    )
    return target_vault, info.mode, created
