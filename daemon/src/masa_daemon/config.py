"""Yapılandırma: masa.toml + masa.local.toml (yerel olan üste biner). Plan §4.2, §5.

Göreli yollar depo köküne göre çözülür. Sır bu dosyalara yazılmaz.
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import runtime

DEFAULT_ROOT = Path(__file__).resolve().parents[3]
LOOPBACK_HOST = "127.0.0.1"  # plan §4.8: daemon yalnız bu adrese bağlanır
VALID_ACCOUNT_TOOLS = frozenset({"claude", "agy", "codex", "api"})
DEFAULT_SEAL_PROMPT = "Devir notunu güncelle ve bitince tek satır MÜHÜRLENDİ yaz."


DEFAULT_BOARD_REL = "projeler/Yönetim/Yönetim - devir.md"
DEFAULT_IDEA_SOURCES: tuple[str, ...] = ("inbox.md", "02-notlar/Proje fikirleri.md")
_MAX_IDEA_SOURCES = 32
_CLOSED_DIR_NAMES = frozenset({"ozel", ".depolar"})


def _board_rel(raw: Any) -> str:
    """`[paths] vault_board`: pano notunun vault'a göreli yolu. Mutlak yol ya da `..` kabul edilmez (varsayılana düşer)."""
    if not isinstance(raw, str) or not raw.strip():
        return DEFAULT_BOARD_REL
    parts = raw.replace("\\", "/").strip().split("/")
    if raw.startswith(("/", "\\")) or ":" in raw or any(x in ("..", "") for x in parts):
        return DEFAULT_BOARD_REL
    return "/".join(parts)


def _idea_sources(raw: Any) -> tuple[str, ...]:
    """`[ideas] sources`: vault'ta açık izin listesiyle fikir taranacak göreli yollar.

    Mutlak yol, sürücü harfi, `..` ve kapalı klasörler (`ozel`, `.depolar`) reddedilir.
    Ayar yoksa varsayılan liste döner; açıkça boş liste (`sources = []`) verilirse boş kalır.
    """
    if not isinstance(raw, dict) or "sources" not in raw:
        return DEFAULT_IDEA_SOURCES
    items = raw.get("sources")
    if not isinstance(items, list):
        return DEFAULT_IDEA_SOURCES
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        cleaned = item.replace("\\", "/").strip()
        if cleaned.startswith("/") or ":" in cleaned or "\x00" in cleaned:
            continue
        parts = cleaned.split("/")
        if any(p in ("", ".", "..") for p in parts):
            continue
        if any(p.casefold().replace("ö", "o").strip().rstrip(". ") in _CLOSED_DIR_NAMES for p in parts):
            continue
        norm = "/".join(parts)
        key = norm.casefold()
        if key not in seen:
            seen.add(key)
            out.append(norm)
            if len(out) >= _MAX_IDEA_SOURCES:
                break
    return tuple(out)


def _seal(raw: Any) -> tuple[str, float]:
    """P27 `[seal]`: bozuk değer açılışı engellemez, varsayılana düşer. İstem tek satır (Enter gönderir)."""
    raw = raw if isinstance(raw, dict) else {}
    prompt = raw.get("prompt")
    prompt = " ".join(prompt.split())[:1000] if isinstance(prompt, str) and prompt.strip() else DEFAULT_SEAL_PROMPT
    t = raw.get("timeout_s", 300)
    timeout = float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and 10 <= t <= 3600 else 300.0
    return prompt, timeout


@dataclass(frozen=True)
class TermLogConfig:
    """P32 `[terminal_log]`: kalıcı terminal kaydı. Bozuk değer açılışı engellemez, varsayılana düşer."""
    enabled: bool = True
    file_mib: int = 8  # dosya başına ham bayt
    file_s: float = 60.0  # dosya başına süre
    days: float = 14.0  # saklama
    quota_mib: int = 2048  # toplam disk kotası


@dataclass(frozen=True)
class NoteMediaConfig:
    """Paket C `[notes]`: notlara eklenen resim/video boyut üst sınırları (MB). Bozuk değer varsayılana düşer."""
    max_image_mb: int = 25
    max_video_mb: int = 300
    gc_grace_s: int = 600  # yeni yüklenen blob bu süre GC'den muaf

    @property
    def max_image_bytes(self) -> int:
        return self.max_image_mb * 1024 * 1024

    @property
    def max_video_bytes(self) -> int:
        return self.max_video_mb * 1024 * 1024


def _num(raw: dict, key: str, default: float, lo: float, hi: float) -> float:
    v = raw.get(key, default)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else default


def _termlog(raw: Any) -> TermLogConfig:
    raw = raw if isinstance(raw, dict) else {}
    on = raw.get("enabled", True)
    return TermLogConfig(
        enabled=on if isinstance(on, bool) else True,
        file_mib=int(_num(raw, "file_mib", 8, 1, 256)), file_s=_num(raw, "file_s", 60, 5, 3600),
        days=_num(raw, "days", 14, 1, 365), quota_mib=int(_num(raw, "quota_mib", 2048, 16, 1_048_576)))


def _note_media(raw: Any) -> NoteMediaConfig:
    raw = raw if isinstance(raw, dict) else {}
    return NoteMediaConfig(
        max_image_mb=int(_num(raw, "max_image_mb", 25, 1, 1024)),
        max_video_mb=int(_num(raw, "max_video_mb", 300, 1, 4096)),
        gc_grace_s=int(_num(raw, "gc_grace_s", 600, 0, 86400)),
    )


@dataclass(frozen=True)
class AccountConfig:
    id: str
    label: str
    tool: str
    env: dict[str, str]
    order: int = 0
    default: bool = False  # P23: aracın kalıcı başlatma varsayılanı (`default = true`)
    # W1-D: yalnız tool="api" (anahtar burada DEĞİL, Windows Credential Manager'da)
    provider: str = ""
    base_url: str = ""
    budget_usd: float | None = None


@dataclass(frozen=True)
class AccountSwitchConfig:
    """P26: `[account_switch]` (masa.local.toml). auto kapalıyken hiçbir otomatik geçiş yapılmaz."""
    auto: bool = False
    threshold_pct: int = 95
    caps: tuple[tuple[str, int], ...] = ()  # (hesap kimliği, tavan %)

    def limit_for(self, acc_id: str) -> int:
        """Hesabın dolu sayıldığı yüzde: eşik ile hesap tavanının küçüğü."""
        cap = dict(self.caps).get(acc_id)
        return min(self.threshold_pct, cap) if cap is not None else self.threshold_pct


def _pct_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
        raise ValueError(f"{what} 1-100 arası tam sayı olmalı")
    return value


def parse_account_switch(raw: Any) -> AccountSwitchConfig:
    if raw is None:
        return AccountSwitchConfig()
    if not isinstance(raw, dict):
        raise ValueError("[account_switch] bir tablo olmalı")
    auto = raw.get("auto", False)
    if not isinstance(auto, bool):
        raise ValueError("account_switch.auto true/false olmalı")
    threshold = _pct_int(raw.get("threshold_pct", 95), "account_switch.threshold_pct")
    caps_raw = raw.get("caps", {})
    if not isinstance(caps_raw, dict):
        raise ValueError("[account_switch.caps] bir tablo olmalı")
    caps = tuple(sorted((str(k), _pct_int(v, f"account_switch.caps.{k}")) for k, v in caps_raw.items()))
    return AccountSwitchConfig(auto=auto, threshold_pct=threshold, caps=caps)


def _switch_or_default(raw: Any) -> AccountSwitchConfig:
    """Bozuk geçiş ayarı daemon açılışını engellemez: otomatik geçiş kapalı sayılır (güvenli taraf)."""
    try:
        return parse_account_switch(raw)
    except ValueError:
        return AccountSwitchConfig()


def expand_env_value(value: str) -> str:
    """`~` ve `%USERPROFILE%` / ortam değişkeni yer tutucularını genişletir."""
    tilde = value == "~" or value.startswith(("~/", "~\\"))
    if tilde:
        value = os.path.expanduser(value)
    if "%USERPROFILE%" in value and "USERPROFILE" not in os.environ:
        value = value.replace("%USERPROFILE%", str(Path.home()))
    expanded = os.path.expandvars(value)
    return os.path.normpath(expanded) if tilde else expanded


def expand_env(raw: Any) -> dict[str, str]:
    """Ortam değişkeni tablosunu doğrular ve değerlerini genişletir."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("env bir tablo olmalı")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError("env anahtarı boş olmayan metin olmalı")
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise ValueError(f"env[{k!r}] değeri metin ya da sayı olmalı")
        out[k] = expand_env_value(str(v))
    return out


def _parse_profiles(raw_profiles: Any) -> dict[str, dict[str, Any]]:
    if raw_profiles is None:
        return {}
    if not isinstance(raw_profiles, dict):
        raise ValueError("profiles bir tablo olmalı")
    out: dict[str, dict[str, Any]] = {}
    for name, spec in raw_profiles.items():
        if isinstance(spec, dict):
            copied = dict(spec)
            if "env" in spec:
                copied["env"] = expand_env(spec["env"])
            out[name] = copied
        else:
            out[name] = spec
    return out


API_PROVIDERS = frozenset({"openai", "anthropic", "gemini", "openrouter", "groq", "mistral", "deepseek", "custom"})


def _api_fields(item: dict[str, Any], tool: str, idx: int) -> dict[str, Any]:
    """tool="api" alanları: provider, base_url (yalnız custom), budget_usd (boş = uyarısız). Diğer araçlarda yok sayılır."""
    if tool != "api":
        return {}
    prov = item.get("provider")
    if not isinstance(prov, str) or prov not in API_PROVIDERS:
        raise ValueError(f"accounts[{idx}].provider geçersiz: {prov!r}")
    base = item.get("base_url", "")
    if not isinstance(base, str):
        raise ValueError(f"accounts[{idx}].base_url metin olmalı")
    if prov == "custom" and not base.strip():
        raise ValueError(f"accounts[{idx}].base_url özel sağlayıcıda zorunlu")
    bud = item.get("budget_usd")
    if bud is not None and (isinstance(bud, bool) or not isinstance(bud, (int, float)) or not 0 < bud <= 1_000_000):
        raise ValueError(f"accounts[{idx}].budget_usd 0'dan büyük sayı olmalı")
    return {"provider": prov, "base_url": base.strip(), "budget_usd": None if bud is None else float(bud)}


def _parse_accounts(raw_accounts: Any) -> tuple[AccountConfig, ...]:
    if raw_accounts is None:
        return ()
    if not isinstance(raw_accounts, list):
        raise ValueError("[[accounts]] bir liste olmalı")
    items: list[tuple[int, int, AccountConfig]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_accounts):
        if not isinstance(item, dict):
            raise ValueError(f"accounts[{idx}] bir tablo olmalı")
        acc_id = item.get("id")
        if not isinstance(acc_id, str) or not acc_id.strip():
            raise ValueError(f"accounts[{idx}].id boş olmayan metin olmalı")
        acc_id = acc_id.strip()
        if acc_id in seen:
            raise ValueError(f"yinelenen hesap kimliği: {acc_id!r}")
        seen.add(acc_id)
        tool = item.get("tool")
        if not isinstance(tool, str) or tool not in VALID_ACCOUNT_TOOLS:
            raise ValueError(f"accounts[{idx}].tool geçersiz: {tool!r}")
        raw_label = item.get("label")
        if raw_label is not None and not isinstance(raw_label, str):
            raise ValueError(f"accounts[{idx}].label metin olmalı")
        label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else acc_id
        raw_order = item.get("order", idx)
        if isinstance(raw_order, bool) or not isinstance(raw_order, int):
            raise ValueError(f"accounts[{idx}].order tam sayı olmalı")
        raw_default = item.get("default", False)
        if not isinstance(raw_default, bool):
            raise ValueError(f"accounts[{idx}].default true/false olmalı")
        env = expand_env(item.get("env"))
        items.append((raw_order, idx, AccountConfig(id=acc_id, label=label, tool=tool, env=env, order=raw_order,
                                                    default=raw_default, **_api_fields(item, tool, idx))))
    items.sort(key=lambda x: (x[0], x[1]))
    return tuple(x[2] for x in items)


@dataclass(frozen=True)
class ComponentConfig:
    """U7 `[components.<ad>]`: daemon'un yan süreci (ör. Asistan). Varsayılan KAPALI (fail-closed): kapalı bileşen
    hiç süreç başlatmaz. Bozuk tanım daemon açılışını engellemez; `error` dolu ve kapalı sayılır."""
    name: str
    label: str = ""
    enabled: bool = False
    command: tuple[str, ...] = ()  # {runtime_python} ve {port} yer tutucuları
    cwd: str = ""  # depo köküne göreli ya da mutlak; boşsa depo kökü
    port_range: tuple[int, int] | None = None  # yoksa bileşen port istemez
    auto_restart: bool = True
    max_restarts: int = 3  # penceredeki hızlı çökme sınırı; aşılınca `failed`
    health_path: str = ""  # boş değilse port üzerinde GET ile yoklanır
    start_timeout_s: float = 15.0
    stop_timeout_s: float = 5.0
    mcp: bool = False
    env: dict[str, str] = field(default_factory=dict)
    error: str = ""


def _component(name: str, raw: Any, daemon_port: int) -> ComponentConfig:
    try:
        if not isinstance(raw, dict):
            raise ValueError("tablo olmalı")
        enabled = raw.get("enabled", False)
        auto = raw.get("auto_restart", True)
        mcp = raw.get("mcp", False)
        if not all(isinstance(x, bool) for x in (enabled, auto, mcp)):
            raise ValueError("enabled/auto_restart/mcp true/false olmalı")
        cmd = raw.get("command", [])
        if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) and x for x in cmd):
            raise ValueError("command boş olmayan metin listesi olmalı")
        pr = raw.get("port_range")
        rng = None
        if pr is not None:
            if (not isinstance(pr, list) or len(pr) != 2 or not all(
                    isinstance(x, int) and not isinstance(x, bool) and 1024 <= x <= 65535 for x in pr) or pr[0] > pr[1]):
                raise ValueError("port_range [alt, üst] (1024-65535) olmalı")
            if pr[0] <= daemon_port <= pr[1]:
                raise ValueError("port_range daemon portunu içeremez")
            rng = (pr[0], pr[1])
        mx = raw.get("max_restarts", 3)
        if isinstance(mx, bool) or not isinstance(mx, int) or not 1 <= mx <= 20:
            raise ValueError("max_restarts 1-20 tam sayı olmalı")
        hp = raw.get("health_path", "")
        if not isinstance(hp, str) or (hp and not hp.startswith("/")):
            raise ValueError("health_path '/' ile başlamalı")
        if hp and rng is None:
            raise ValueError("health_path için port_range gerekli")
        cwd = raw.get("cwd", "")
        label = raw.get("label", "")
        if not isinstance(cwd, str) or not isinstance(label, str):
            raise ValueError("cwd/label metin olmalı")
        return ComponentConfig(
            name=name, label=label.strip() or name, enabled=enabled, command=tuple(cmd), cwd=cwd, port_range=rng,
            auto_restart=auto, max_restarts=mx, health_path=hp, mcp=mcp, env=expand_env(raw.get("env")),
            start_timeout_s=_num(raw, "start_timeout_s", 15.0, 1.0, 300.0),
            stop_timeout_s=_num(raw, "stop_timeout_s", 5.0, 0.2, 60.0))
    except ValueError as e:
        return ComponentConfig(name=name, label=name, error=f"bozuk tanım: {e}")


def _parse_components(raw: Any, daemon_port: int) -> tuple[ComponentConfig, ...]:
    if not isinstance(raw, dict):
        return ()
    return tuple(_component(str(n), v, daemon_port) for n, v in sorted(raw.items())
                 if str(n).replace("-", "").replace("_", "").isalnum() and len(str(n)) <= 64)


@dataclass(frozen=True)
class Config:
    root: Path
    host: str
    port: int
    vault_root: Path
    code_root: Path
    data_dir: Path
    max_terminals: int
    profiles: dict[str, dict[str, Any]]
    max_exited: int = 8
    # `port` başlangıçta ilk adaydır; daemon portu bağladıktan sonra gerçekte kullanılan porta güncellenir.
    # port_fixed: --port verildi (dolu ise hata, başka adaya geçilmez). port_pref: ayar dosyasındaki port (yoksa None:
    # kullanıcı başına otomatik); dolu ise sıradaki kullanıcı adayına geçilir.
    port_fixed: bool = False
    port_pref: int | None = None
    accounts: tuple[AccountConfig, ...] = ()
    chef_dir: Path | None = None  # şef terminallerinin klasörü (varsayılan code_root/yonetim)
    account_switch: AccountSwitchConfig = AccountSwitchConfig()
    seal_prompt: str = DEFAULT_SEAL_PROMPT  # P27: [seal] prompt
    seal_timeout_s: float = 300.0  # P27: [seal] timeout_s
    templates: tuple[dict[str, Any], ...] = ()  # P34: [[templates]] ham kayıtlar (doğrulama templates.py'de)
    quota_pool_file: Path | None = None  # P33: [quota] pool_file (ücretsiz havuz göstergesi; yoksa bilinmiyor)
    quota_pool_url: str = ""  # W1-D: [quota] pool_url (yalnız loopback; pool_file ile aynı JSON sözleşmesi)
    terminal_log: TermLogConfig = TermLogConfig()  # P32: [terminal_log]
    note_media: NoteMediaConfig = NoteMediaConfig()  # Paket C: [notes]
    components: tuple[ComponentConfig, ...] = ()  # U7: [components.<ad>]
    vault_board: str = DEFAULT_BOARD_REL  # [paths] vault_board: global pano notu (yoksa sessizce atlanır)
    idea_sources: tuple[str, ...] = DEFAULT_IDEA_SOURCES  # [ideas] sources: açık izin listeli vault fikir yolları

    @property
    def chef_cwd(self) -> Path:
        """Şef (proje seçilmeden) açılan terminalin klasörü: var olan ilk klasör (şef → vault → kod kökü → ev dizini).
        Hiçbiri yoksa vault kökü döner (terminal "bulunamadı" iletisiyle reddeder)."""
        for cand in (self.chef_dir, self.vault_root, self.code_root, Path.home()):
            if cand is not None and cand.is_dir():
                return cand
        return self.vault_root

    @property
    def runtime_dir(self) -> Path:
        return self.data_dir / "runtime"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def daemon_json(self) -> Path:
        return self.runtime_dir / "daemon.json"

    @property
    def notes_media_dir(self) -> Path:
        return self.data_dir / "notes-media"


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def _pool_file(raw: Any, root: Path) -> Path | None:
    value = raw.get("pool_file") if isinstance(raw, dict) else None
    return (root / expand_env_value(value)).resolve() if isinstance(value, str) and value.strip() else None


def _pool_url(raw: Any) -> str:
    value = raw.get("pool_url") if isinstance(raw, dict) else None
    return value.strip() if isinstance(value, str) else ""


def ensure_default_dirs(cfg: Config) -> list[Path]:
    """Kurulum klasörünün altındaki varsayılan kod kökü (paket varsayılanı `code`) yoksa oluşturulur: temiz kurulumda
    terminal/şef klasörü "bulunamadı" demesin. Kurulum kökü dışındaki (kullanıcının seçtiği) yollara dokunulmaz; vault
    burada oluşturulmaz (boş klasör sihirbazın "vault yok" algısını bozar; vault'u sihirbaz kurar)."""
    made: list[Path] = []
    root = cfg.root.resolve()
    for d in (cfg.code_root,):
        try:
            if not d.exists() and d.resolve().is_relative_to(root) and d.resolve() != root:
                d.mkdir(parents=True, exist_ok=True)
                made.append(d)
        except OSError:
            pass
    return made


def _port_pref(raw: Any) -> int | None:
    """`[daemon] port`: yok ya da 0 = kullanıcı başına otomatik; 1-65535 tamsayı = tercih edilen port."""
    if raw is None or (raw == 0 and not isinstance(raw, bool)):
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 < raw < 65536:
        raise ValueError(f"masa.toml [daemon] port 1-65535 tamsayı (ya da otomatik için 0/boş) olmalı (verilen: {raw!r})")
    return raw


def load_config(root: Path | None = None, port: int | None = None) -> Config:
    root = (root or DEFAULT_ROOT).resolve()
    raw = _merge(_read(root / "masa.toml"), _read(root / "masa.local.toml"))
    paths = raw.get("paths", {})
    daemon = raw.get("daemon", {})
    host = daemon.get("host", LOOPBACK_HOST)
    if host != LOOPBACK_HOST:
        raise ValueError(f"masa.toml [daemon] host yalnız {LOOPBACK_HOST!r} olabilir (verilen: {host!r}); dış ağa açılmaz")

    def resolve(key: str, default: str) -> Path:
        return (root / paths.get(key, default)).resolve()

    terminal = raw.get("terminal", {})
    pref = _port_pref(daemon.get("port"))
    data_dir = resolve("data_dir", "data")
    if port is not None or pref is not None:
        eff_port = port if port is not None else pref
        components = _parse_components(raw.get("components"), eff_port)
    else:
        # Otomatik port bileşen aralıklarından kaçınır; bu yüzden aralık denetimi burada değil aday seçiminde yapılır.
        components = _parse_components(raw.get("components"), 0)
        avoid = tuple(c.port_range for c in components if c.port_range is not None)
        eff_port = runtime.port_candidates(data_dir, None, avoid)[0]
    seal_prompt, seal_timeout = _seal(raw.get("seal"))
    return Config(
        root=root,
        host=host,
        port=eff_port,
        port_fixed=port is not None,
        port_pref=pref,
        vault_root=resolve("vault_root", "../vault"),
        code_root=resolve("code_root", ".."),
        data_dir=data_dir,
        max_terminals=int(terminal.get("max_terminals", 16)),
        profiles=_parse_profiles(raw.get("profiles", {})),
        max_exited=int(terminal.get("max_exited", 8)),
        accounts=_parse_accounts(raw.get("accounts")),
        account_switch=_switch_or_default(raw.get("account_switch")),
        seal_prompt=seal_prompt,
        quota_pool_file=_pool_file(raw.get("quota"), root),
        quota_pool_url=_pool_url(raw.get("quota")),
        seal_timeout_s=seal_timeout,
        templates=tuple(t for t in (raw.get("templates") or []) if isinstance(t, dict)),
        terminal_log=_termlog(raw.get("terminal_log")),
        note_media=_note_media(raw.get("notes")),
        vault_board=_board_rel(paths.get("vault_board")),
        idea_sources=_idea_sources(raw.get("ideas")),
        components=components,
        chef_dir=(resolve("chef_dir", "") if paths.get("chef_dir")
                  else (root / paths.get("code_root", "..") / "yonetim").resolve()),
    )
