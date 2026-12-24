"""MCP köprüsü (0.5.0): Masa MCP sunucusunu (tools/masa_mcp.py) ajan ayar dosyalarına bağlar/ayırır.

Saf katman: süreç başlatmaz, ağa çıkmaz, sır/anahtar okumaz-yazmaz. Hedef dosya biçimleri:
- Claude Code: `~/.claude.json` ya da `CLAUDE_CONFIG_DIR` hesap dizinindeki `.claude.json` → `mcpServers.masa`
- Antigravity (agy): `<USERPROFILE>/.gemini/config/mcp_config.json` → `mcpServers.masa` (`agy mcp add` biçimi)
- OpenCode 2.5.1: `<XDG_CONFIG_HOME>/opencode/opencode.json` → `mcp.servers.masa` (`opencode mcp add --global` biçimi)
- Codex: `<CODEX_HOME>/config.toml` → `[mcp_servers.masa]` (bu makinede doğrulanmadı; deneysel işaretli)

Güvenlik kuralları: mevcut dosya ezilmez (yalnız `masa` girdisi eklenir/güncellenir/silinir), yazımdan önce
zaman damgalı yedek alınır, yazım atomiktir (aynı klasörde geçici dosya + os.replace), bozuk/BOM'lu/UTF-8
olmayan/JSONC dosyaya dokunulmaz ve durum bildirilir; UNC/cihaz yolu, kök/sürücü-göreli yol, ADS, Windows aygıt
adları, junction/symlink hedefleri reddedilir; token ve gizli ayar yazılmaz (girdi yalnız komut ve betik
yoludur). Plan anlık görüntüsü (SHA-256) apply sırasında yeniden denetlenir; dosya arada değiştiyse plan
reddedilir; yazım sonrası durum doğrulanır, hata olursa yedekten geri yüklenir.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

MCP_ADI = "masa"
MAX_DOSYA_BYTES = 10 * 1024 * 1024  # 10 MB üstü ayar dosyasına dokunulmaz
MAX_IC_ICE_DERINLIK = 100  # aşırı iç içe değerler deepcopy/karşılaştırmada RecursionError üretmeden reddedilir
KILIT_BAYAT_SN = 60.0  # yazım milisaniyeler sürer; bundan eski .masa.lock çöken bir süreçten kalmıştır
_KILIT_ALMA = threading.Lock()
_BEKLENEN_OZET: contextvars.ContextVar[str | None] = contextvars.ContextVar("masa_mcp_beklenen_ozet", default=None)
McpAgent = Literal["claude", "agy", "codex", "opencode"]
McpBicim = Literal["claude_json", "agy_json", "opencode_json", "codex_toml"]
ARAC_ETIKETLERI = {"claude": "Claude Code", "agy": "Antigravity", "codex": "Codex", "opencode": "OpenCode"}
_MCP_YOLU = {"claude_json": ("mcpServers", MCP_ADI), "agy_json": ("mcpServers", MCP_ADI),
             "opencode_json": ("mcp", "servers", MCP_ADI)}
_TOML_MASA_BASLIK = re.compile(r'^\[\s*mcp_servers\s*\.\s*(?:masa|"masa"|\'masa\')\s*(?:\]|\.)')
_TOML_HERHANGI_BASLIK = re.compile(r"^\s*\[")
_AYGIT_ADI_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$", re.IGNORECASE)
_ENV_TOKEN_RE = re.compile(r"%([^%]+)%|\$\{([^}]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")


class McpBaglamaHatasi(Exception):
    """Güvenli hata: `kod` ControlError kategorisiyle uyumlu (forbidden_path, bad_request, confirm_required, internal)."""

    def __init__(self, kod: str, mesaj: str) -> None:
        super().__init__(mesaj)
        self.kod = kod
        self.mesaj = mesaj


@dataclass(frozen=True)
class Hedef:
    id: str
    agent: McpAgent
    etiket: str
    hesap: str
    yol: Path
    bicim: McpBicim
    deneysel: bool = False


@dataclass
class Degisiklik:
    hedef: Hedef
    action: Literal["bagla", "ayir"]
    degisim: Literal["ekle", "guncelle", "sil", "yok"]
    ozet: str
    eski_ozet: str
    yeni_metin: str | None = None
    yedek: str | None = None
    python: str = ""
    script: str = ""


@dataclass
class DosyaDurumu:
    yol: Path
    var: bool
    veri: dict[str, Any] | None
    metin: str
    ozet: str


# --- Yol güvenliği ---

def _unc_mu(raw: str) -> bool:
    return "\x00" in raw or raw.strip().replace("/", "\\").startswith("\\\\")


def _reparse_mi(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        fn = getattr(p, "is_junction", None)
        return bool(fn and fn())
    except OSError:
        return True  # denetlenemeyen yol güvenli sayılmaz (fail-closed)


def _aygit_adi_mi(parca: str) -> bool:
    """Windows aygıt adları (CON, NUL, PRN, AUX, COM1-9, LPT1-9); uzantı ve sondaki nokta/boşluk yok sayılır."""
    govde = parca.rstrip(" .")
    if not govde:
        return False
    ad = govde.split(".", 1)[0]
    return bool(_AYGIT_ADI_RE.match(ad))


def guvenli_yol(yol: Path | str) -> Path:
    """Yerel, mutlak, `..`/ADS/aygıt adı içermeyen, kendisi ve üst dizinlerinde junction/symlink olmayan yol."""
    raw = str(yol)
    if not raw.strip() or "\x00" in raw:
        raise McpBaglamaHatasi("forbidden_path", "boş ya da geçersiz (NUL) yol reddedildi")
    if _unc_mu(raw):
        raise McpBaglamaHatasi("forbidden_path", "ağ/cihaz yolu (UNC) reddedildi")
    if os.name == "nt":
        if raw[:1] in ("/", "\\"):
            raise McpBaglamaHatasi("forbidden_path", "kök-göreli ya da UNC yol reddedildi")
        surucu = re.match(r"^[A-Za-z]:", raw)
        if surucu:
            if not re.match(r"^[A-Za-z]:[\\/]", raw):
                raise McpBaglamaHatasi("forbidden_path", "sürücü-göreli yol reddedildi")
            if ":" in raw[2:]:
                raise McpBaglamaHatasi("forbidden_path", "alternatif veri akışı (ADS) yolu reddedildi")
        elif ":" in raw:
            raise McpBaglamaHatasi("forbidden_path", "ADS/iki nokta içeren yol reddedildi")
    p = Path(raw)
    if not p.is_absolute():
        raise McpBaglamaHatasi("forbidden_path", "mutlak olmayan yol reddedildi")
    if ".." in p.parts:
        raise McpBaglamaHatasi("forbidden_path", "üst dizin (..) bileşeni reddedildi")
    if os.name == "nt":
        for parca in p.parts:
            if len(parca) == 3 and parca[1:2] == ":" and parca[0].isalpha():
                continue
            if _aygit_adi_mi(parca):
                raise McpBaglamaHatasi("forbidden_path", "Windows aygıt adı reddedildi")
    cur = p
    while True:
        if _reparse_mi(cur):
            raise McpBaglamaHatasi("forbidden_path", "junction/symlink hedefi reddedildi")
        if cur.parent == cur:
            break
        cur = cur.parent
    return p


def _env_yolu(deger: str, home: Path) -> Path:
    """Ortam değişkenli hesap yolunu izole ortamla genişletir (USERPROFILE/HOME = home); kaçış yollarını reddeder."""
    raw = str(deger).strip()
    if not raw or "\x00" in raw:
        raise McpBaglamaHatasi("forbidden_path", "boş ya da geçersiz hesap yolu reddedildi")
    if raw.startswith(("/", "\\")):
        raise McpBaglamaHatasi("forbidden_path", "kök-göreli/UNC hesap yolu reddedildi")
    if re.match(r"^[A-Za-z]:", raw) and not re.match(r"^[A-Za-z]:[\\/]", raw):
        raise McpBaglamaHatasi("forbidden_path", "sürücü-göreli hesap yolu reddedildi")
    s = re.sub(r"^~(?=$|[\\/])", lambda _m: str(home), raw)
    # Allowlist: yalnız USERPROFILE/HOME verilen ev dizinine genişler; diğer sistem değişkenleri reddedilir.
    izole = {"USERPROFILE": str(home), "HOME": str(home)}

    def _degistir(m: re.Match[str]) -> str:
        ad = (m.group(1) or m.group(2) or m.group(3) or "")
        for k, v in izole.items():
            if k.upper() == ad.upper():
                return v
        return m.group(0)

    s = _ENV_TOKEN_RE.sub(_degistir, s)
    if "%" in s or "$" in s:
        raise McpBaglamaHatasi("forbidden_path", "çözülemeyen ortam değişkeni içeren hesap yolu reddedildi")
    if s.startswith(("/", "\\")):
        raise McpBaglamaHatasi("forbidden_path", "kök-göreli hesap yolu reddedildi")
    if re.match(r"^[A-Za-z]:", s) and not re.match(r"^[A-Za-z]:[\\/]", s):
        raise McpBaglamaHatasi("forbidden_path", "sürücü-göreli hesap yolu reddedildi")
    return guvenli_yol(s)


# --- Hedefler (allowlist: yalnız bilinen ajan/hesap dizinleri) ---

def _alan(nesne: Any, ad: str, varsayilan: Any = "") -> Any:
    if isinstance(nesne, dict):
        return nesne.get(ad, varsayilan)
    return getattr(nesne, ad, varsayilan)


def _env(env: Any, ad: str) -> str:
    if not isinstance(env, dict):
        return ""
    for k, v in env.items():
        if isinstance(k, str) and k.upper() == ad.upper() and isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _kisa_hash(metin: str, n: int = 6) -> str:
    return hashlib.sha256(metin.encode("utf-8", errors="replace")).hexdigest()[:n]


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", s).strip("-")[:32] or "x"


def _guvenli_parca(raw: str, *, azami: int = 32) -> str:
    """Kimlik/hesap için ASCII güvenli parça: zaten güvenliyse kısa hali; değilse kısa slug + kısa hash."""
    temiz = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")
    if raw == temiz and 1 <= len(temiz) <= azami:
        return temiz
    govde = temiz[:azami] or "x"
    return f"{govde}-{_kisa_hash(raw)}"[:64]


def _tekil_id(temel: str, gorulen: set[str], ek: str, azami: int = 80) -> str:
    if temel not in gorulen and len(temel) <= azami and _SAFE_ID_RE.match(temel):
        return temel
    h = _kisa_hash(ek or temel)
    govde = temel[: max(1, azami - len(h) - 1)]
    aday = f"{govde}-{h}"
    if aday not in gorulen:
        return aday
    n = 2
    while True:
        sonek = f"-{n}"
        aday2 = temel[: max(1, azami - len(sonek))] + sonek
        if aday2 not in gorulen:
            return aday2
        n += 1


def _opencode_yolu(env: Any, home: Path) -> Path:
    xdg = _env(env, "XDG_CONFIG_HOME")
    kok = _env_yolu(xdg, home) if xdg else home / ".config"
    return kok / "opencode" / "opencode.json"


def _agy_yolu(env: Any, home: Path) -> Path:
    # Canlı doğrulama (agy 1.5.31 `agy mcp add`): yapılandırma USERPROFILE/.gemini/config/mcp_config.json.
    base = _env(env, "USERPROFILE")
    kok = _env_yolu(base, home) if base else home
    return kok / ".gemini" / "config" / "mcp_config.json"


def _opencode_hedef_yolu(env: Any, home: Path) -> Path:
    """opencode.json yoksa yanındaki opencode.jsonc hedefi gösterilir (JSONC desteklenmiyor; dokunulmaz)."""
    yol = _opencode_yolu(env, home)
    try:
        if not yol.exists() and yol.with_suffix(".jsonc").exists():
            return yol.with_suffix(".jsonc")
    except OSError:
        pass
    return yol


def hedefler(*, home: Path | None = None, accounts: Any = (), profiles: Any = None) -> list[Hedef]:
    """Ajan başına ana + hesaplı/profilli hedefler (tekrarsız; ilk kayıt kazanır). Yol kurulumu burada yapılır,
    plan/apply yalnız bu listedeki kimlikleri kabul eder (keyfi yol yok). Kimlik/hesap çakışmaları tekilleştirilir;
    geçersiz hesap env yolu olan hesap listeye alınmaz (tüm durum listesini çökertmez)."""
    ev = Path(home) if home is not None else Path(os.environ.get("USERPROFILE") or Path.home())
    env_kaynak: dict[str, str] = dict(os.environ) if home is None else {}
    out: list[Hedef] = []
    gorulen_yol: set[str] = set()
    gorulen_id: set[str] = set()
    gorulen_hesap: set[tuple[str, str]] = set()

    def ekle(agent: McpAgent, hesap_temel: str, etiket: str, yol: Path, bicim: McpBicim, *,
             deneysel: bool = False) -> None:
        try:
            yol = Path(yol)
        except (TypeError, ValueError):
            return
        anahtar = os.path.normcase(os.path.normpath(str(yol)))
        if anahtar in gorulen_yol:
            return
        hesap = _tekil_id(hesap_temel[:64], {h for a, h in gorulen_hesap if a == agent}, f"{agent}:{anahtar}", azami=64)
        kimlik = _tekil_id(f"{agent}:{hesap}", gorulen_id, f"{agent}:{anahtar}", azami=80)
        gorulen_yol.add(anahtar)
        gorulen_id.add(kimlik)
        gorulen_hesap.add((agent, hesap))
        out.append(Hedef(id=kimlik, agent=agent, etiket=etiket, hesap=hesap, yol=yol, bicim=bicim,
                         deneysel=deneysel))

    # Ana hedefler: home verilmediyse (gerçek daemon) ortam değişkenleri dikkate alınır; testlerde izole home.
    claude_bas = ev
    if home is None and _env(env_kaynak, "CLAUDE_CONFIG_DIR"):
        try:
            claude_bas = _env_yolu(_env(env_kaynak, "CLAUDE_CONFIG_DIR"), ev)
        except McpBaglamaHatasi:
            claude_bas = ev
    ekle("claude", "ana", "Claude Code (Ana)", claude_bas / ".claude.json", "claude_json")
    ekle("agy", "ana", "Antigravity (Ana)", ev / ".gemini" / "config" / "mcp_config.json", "agy_json")
    codex_bas = ev / ".codex"
    if home is None and _env(env_kaynak, "CODEX_HOME"):
        try:
            codex_bas = _env_yolu(_env(env_kaynak, "CODEX_HOME"), ev)
        except McpBaglamaHatasi:
            codex_bas = ev / ".codex"
    ekle("codex", "ana", "Codex (Ana) · deneysel", codex_bas / "config.toml", "codex_toml", deneysel=True)
    try:
        oc_yol = _opencode_hedef_yolu(env_kaynak, ev)
    except McpBaglamaHatasi:
        oc_yol = ev / ".config" / "opencode" / "opencode.json"
    ekle("opencode", "ana", "OpenCode (Ana)", oc_yol, "opencode_json")

    for acc in accounts or ():
        tool = _alan(acc, "tool", "")
        aid = str(_alan(acc, "id", "") or "").strip()
        if not aid or tool not in ARAC_ETIKETLERI:
            continue
        env = _alan(acc, "env", {}) or {}
        label = str(_alan(acc, "label", "") or aid)
        etiket = f"{ARAC_ETIKETLERI[tool]} · {label}"
        hesap_temel = _guvenli_parca(aid)
        try:
            if tool == "claude":
                cfg_dir = _env(env, "CLAUDE_CONFIG_DIR")
                if cfg_dir:
                    ekle("claude", hesap_temel, etiket, _env_yolu(cfg_dir, ev) / ".claude.json", "claude_json")
            elif tool == "agy":
                ekle("agy", hesap_temel, etiket, _agy_yolu(env, ev), "agy_json")
            elif tool == "codex":
                codex_home = _env(env, "CODEX_HOME")
                if codex_home:
                    ekle("codex", hesap_temel, etiket, _env_yolu(codex_home, ev) / "config.toml", "codex_toml",
                         deneysel=True)
            elif tool == "opencode":
                xdg = _env(env, "XDG_CONFIG_HOME")
                if xdg:
                    ekle("opencode", hesap_temel, etiket, _opencode_hedef_yolu(env, ev), "opencode_json")
        except McpBaglamaHatasi:
            continue  # kaçış yolu/aygıt adı içeren hesap env'i hedefe alınmaz

    for ad, spec in (profiles or {}).items():
        if not isinstance(spec, dict):
            continue
        env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
        if not env:
            continue
        araç = str(spec.get("tool", "") or "").strip()
        etiket = f"{ad} profili"
        parca = f"profil-{_guvenli_parca(str(ad))}"[:64]
        try:
            if _env(env, "CLAUDE_CONFIG_DIR"):
                ekle("claude", parca, f"Claude Code · {etiket}",
                     _env_yolu(_env(env, "CLAUDE_CONFIG_DIR"), ev) / ".claude.json", "claude_json")
            if _env(env, "CODEX_HOME"):
                ekle("codex", parca, f"Codex · {etiket} (deneysel)",
                     _env_yolu(_env(env, "CODEX_HOME"), ev) / "config.toml", "codex_toml", deneysel=True)
            if _env(env, "AGY_CLI_FORCE_FILE_TOKEN_STORAGE") or (_env(env, "ANTIGRAVITY_GEMINI_DIR") and _env(env, "USERPROFILE")):
                ekle("agy", parca, f"Antigravity · {etiket}", _agy_yolu(env, ev), "agy_json")
            p_metin = " ".join([str(ad), araç, str(spec.get("command", "")),
                                *(str(a) for a in spec.get("args", []) if isinstance(a, str))]).lower()
            if "opencode" in p_metin and _env(env, "XDG_CONFIG_HOME"):
                ekle("opencode", parca, f"OpenCode · {etiket}", _opencode_hedef_yolu(env, ev), "opencode_json")
        except McpBaglamaHatasi:
            continue
    return out


# --- Beklenen girdi ---

def beklenen_girdi(bicim: McpBicim, python: str, script: str) -> dict[str, Any]:
    if bicim == "claude_json":
        return {"type": "stdio", "command": python, "args": [script]}
    if bicim == "agy_json":
        # `agy mcp add` çıktısı: args, command, disabled
        return {"command": python, "args": [script], "disabled": False}
    if bicim == "opencode_json":
        return {"type": "local", "command": [python, script]}
    if bicim == "codex_toml":
        return {"command": python, "args": [script]}
    raise McpBaglamaHatasi("internal", f"bilinmeyen biçim: {bicim!r}")


# --- Okuma / doğrulama ---

def _jsonc_mi(metin: str) -> bool:
    """Dize dışındaki // veya /* yorumu ya da sondaki virgül (OpenCode JSONC işaretleri)."""
    i, n, tirnak, kacis = 0, len(metin), False, False
    while i < n:
        c = metin[i]
        if tirnak:
            if kacis:
                kacis = False
            elif c == "\\":
                kacis = True
            elif c == '"':
                tirnak = False
            i += 1
            continue
        if c == '"':
            tirnak = True
            i += 1
            continue
        if metin.startswith("//", i) or metin.startswith("/*", i):
            return True
        i += 1
    dis = re.sub(r'"(?:\\.|[^"\\])*"', '""', metin)
    return bool(re.search(r",\s*[}\]]", dis))


def _sabit_reddet(ad: str) -> Any:
    raise ValueError(f"standart dışı JSON sabiti: {ad}")


def _sonlu_sayi(metin: str) -> float:
    sayi = float(metin)
    if not math.isfinite(sayi):
        raise ValueError("standart dışı JSON değeri: sonlu olmayan sayı")
    return sayi


def _ic_ice_derinlik_denetle(veri: Any) -> None:
    """Kapsayıcı iç içe derinliğini yinelemeli ölçer; sınırı aşan dosya bozuk sayılır."""
    yigin: list[tuple[Any, int]] = [(veri, 1)]
    while yigin:
        nesne, derinlik = yigin.pop()
        if derinlik > MAX_IC_ICE_DERINLIK:
            raise McpBaglamaHatasi("bad_request", "dosya aşırı iç içe değer içeriyor; dokunulmadı")
        if isinstance(nesne, dict):
            for deger in nesne.values():
                if isinstance(deger, (dict, list)):
                    yigin.append((deger, derinlik + 1))
        elif isinstance(nesne, list):
            for deger in nesne:
                if isinstance(deger, (dict, list)):
                    yigin.append((deger, derinlik + 1))


def _kopyala(veri: dict[str, Any]) -> dict[str, Any]:
    try:
        return copy.deepcopy(veri)
    except RecursionError:
        raise McpBaglamaHatasi("bad_request", "dosya aşırı iç içe değer içeriyor; dokunulmadı") from None


def _oku(yol: Path, bicim: McpBicim) -> DosyaDurumu:
    guvenli_yol(yol)
    if not yol.exists():
        return DosyaDurumu(yol=yol, var=False, veri={}, metin="", ozet="yok")
    if not yol.is_file():
        raise McpBaglamaHatasi("bad_request", f"{yol} bir dosya değil; dokunulmadı")
    if bicim == "opencode_json" and yol.suffix.lower() == ".jsonc":
        raise McpBaglamaHatasi("bad_request", f"{yol.name} (JSONC) desteklenmiyor; dokunulmadı")
    try:
        boyut = yol.stat().st_size
    except OSError as exc:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} okunamadı ({type(exc).__name__}); dokunulmadı") from None
    if boyut > MAX_DOSYA_BYTES:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} çok büyük (>10 MB); dokunulmadı")
    try:
        raw = yol.read_bytes()
    except OSError as exc:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} okunamadı ({type(exc).__name__}); dokunulmadı") from None
    ozet = hashlib.sha256(raw).hexdigest()
    if len(raw) > MAX_DOSYA_BYTES:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} çok büyük (>10 MB); dokunulmadı")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise McpBaglamaHatasi("bad_request", f"{yol.name} BOM'lu; dokunulmadı")
    try:
        metin = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} UTF-8 değil; dokunulmadı") from None
    if bicim == "codex_toml":
        try:
            veri = tomllib.loads(metin)
        except (tomllib.TOMLDecodeError, ValueError, RecursionError):
            raise McpBaglamaHatasi("bad_request", f"{yol.name} bozuk TOML; dokunulmadı") from None
        _ic_ice_derinlik_denetle(veri)
        return DosyaDurumu(yol=yol, var=True, veri=veri, metin=metin, ozet=ozet)
    try:
        veri = json.loads(metin, parse_constant=_sabit_reddet, parse_float=_sonlu_sayi)
    except RecursionError:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} bozuk JSON (aşırı iç içe); dokunulmadı") from None
    except ValueError as exc:
        if bicim == "opencode_json" and _jsonc_mi(metin):
            raise McpBaglamaHatasi(
                "bad_request", f"{yol.name} yorumlu JSONC içeriyor; yorumlu JSONC desteklenmiyor; dokunulmadı") from None
        if "standart dışı JSON" in str(exc):
            raise McpBaglamaHatasi(
                "bad_request", f"{yol.name} standart dışı JSON değeri (NaN/Infinity/sonsuz sayı); dokunulmadı") from None
        raise McpBaglamaHatasi("bad_request", f"{yol.name} bozuk JSON; dokunulmadı") from None
    if not isinstance(veri, dict):
        raise McpBaglamaHatasi("bad_request", f"{yol.name} kökü JSON nesnesi değil; dokunulmadı")
    _ic_ice_derinlik_denetle(veri)
    return DosyaDurumu(yol=yol, var=True, veri=veri, metin=metin, ozet=ozet)


def _json_girdi(veri: dict[str, Any], bicim: McpBicim) -> tuple[bool, Any]:
    """(var mı, masa girdisi). Ara kaplar nesne değilse dosya bozuk sayılır (dokunulmaz)."""
    kapsam: Any = veri
    for anahtar in _MCP_YOLU[bicim][:-1]:
        if anahtar not in kapsam:
            return False, None
        kapsam = kapsam[anahtar]
        if not isinstance(kapsam, dict):
            raise McpBaglamaHatasi("bad_request", f"{'.'.join(_MCP_YOLU[bicim][:-1])} bölümü nesne değil; dokunulmadı")
    if MCP_ADI not in kapsam:
        return False, None
    girdi = kapsam[MCP_ADI]
    if not isinstance(girdi, dict):
        raise McpBaglamaHatasi("bad_request", f"{MCP_ADI} girdisi nesne değil; dokunulmadı")
    return True, girdi


def _json_kapsam_olustur(veri: dict[str, Any], bicim: McpBicim) -> dict[str, Any]:
    kapsam = veri
    for anahtar in _MCP_YOLU[bicim][:-1]:
        alt = kapsam.get(anahtar)
        if alt is None:
            alt = {}
            kapsam[anahtar] = alt
        if not isinstance(alt, dict):
            raise McpBaglamaHatasi("bad_request", f"{anahtar} bölümü nesne değil; dokunulmadı")
        kapsam = alt
    return kapsam


def _toml_girdi(veri: dict[str, Any]) -> tuple[bool, Any]:
    mcp = veri.get("mcp_servers")
    if mcp is None:
        return False, None
    if not isinstance(mcp, dict):
        raise McpBaglamaHatasi("bad_request", "mcp_servers bölümü tablo değil; dokunulmadı")
    if MCP_ADI not in mcp:
        return False, None
    girdi = mcp[MCP_ADI]
    if not isinstance(girdi, dict):
        raise McpBaglamaHatasi("bad_request", "mcp_servers.masa tablosu değil; dokunulmadı")
    return True, girdi


def _girdi_durumu(var: bool, girdi: Any, beklenen: dict[str, Any], bicim: McpBicim) -> tuple[str, str]:
    if not var:
        return "bagli_degil", ""
    if girdi == beklenen:
        return "bagli", ""
    eski = _eski_ozet(girdi)
    return "bayat", f"girdi beklenen komut/betik yoluyla uyuşmuyor ({eski})"


def _kisa(metin: Any, sinir: int = 200) -> str:
    s = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in str(metin))
    return s if len(s) <= sinir else s[: sinir - 1] + "…"


def _eski_ozet(girdi: Any) -> str:
    """Yalnız komut/argüman ipucu; env, token ve diğer alanlar asla özetlenmez."""
    if not isinstance(girdi, dict):
        return "tanınmayan girdi"
    cmd = girdi.get("command")
    args = girdi.get("args")
    cmd_s = _kisa(cmd, 120) if not isinstance(cmd, list) else " ".join(_kisa(x, 60) for x in cmd[:4])
    args_s = " ".join(_kisa(x, 80) for x in args[:3]) if isinstance(args, list) else ""
    extra = len(set(girdi) - {"type", "command", "args", "disabled"})
    tail = f" (+{extra} ek alan)" if extra else ""
    return f"command={cmd_s or '?'} args={args_s or '-'}{tail}"


def durum(hedef: Hedef, python: str, script: str) -> tuple[str, str]:
    """(durum, neden): bagli | bagli_degil | bayat | bozuk."""
    try:
        ds = _oku(hedef.yol, hedef.bicim)
        if hedef.bicim == "codex_toml":
            var, girdi = _toml_girdi(ds.veri or {})
        else:
            var, girdi = _json_girdi(ds.veri or {}, hedef.bicim)
        return _girdi_durumu(var, girdi, beklenen_girdi(hedef.bicim, python, script), hedef.bicim)
    except McpBaglamaHatasi as exc:
        return "bozuk", _kisa(exc.mesaj, 300)


# --- TOML düzenleme (yalnız [mcp_servers.masa] ve alt tabloları) ---

def _toml_baslik_indeksleri(satirlar: list[str]) -> tuple[list[int], set[int]]:
    """(başlık satırları, boş/yorum satırları). Çok satırlı string (\"\"\"/''') ve parantez derinliği
    (dizi/inline tablo) içindeki satırlar ikisine de sayılmaz."""
    basliklar: list[int] = []
    bos_yorum: set[int] = set()
    coklu: str | None = None
    derinlik = 0
    for no, satir in enumerate(satirlar):
        if coklu is None and derinlik == 0 and _TOML_HERHANGI_BASLIK.match(satir):
            basliklar.append(no)
            continue
        if coklu is None and derinlik == 0 and satir.lstrip()[:1] in ("", "#"):
            bos_yorum.add(no)
            continue
        i, n = 0, len(satir)
        while i < n:
            if coklu is not None:
                if coklu == '"""':
                    if satir[i] == "\\":
                        i += 2
                        continue
                    if satir.startswith('"""', i):
                        coklu = None
                        i += 3
                        continue
                elif satir.startswith("'''", i):
                    coklu = None
                    i += 3
                    continue
                i += 1
                continue
            c = satir[i]
            if c == "#":
                break
            if satir.startswith('"""', i):
                coklu = '"""'
                i += 3
                continue
            if satir.startswith("'''", i):
                coklu = "'''"
                i += 3
                continue
            if c == '"':
                i += 1
                while i < n:
                    if satir[i] == "\\":
                        i += 2
                        continue
                    if satir[i] == '"':
                        i += 1
                        break
                    i += 1
                continue
            if c == "'":
                i += 1
                while i < n and satir[i] != "'":
                    i += 1
                i += 1
                continue
            if c in "[{":
                derinlik += 1
            elif c in "]}":
                derinlik = max(0, derinlik - 1)
            i += 1
    return basliklar, bos_yorum


def _toml_bloklari(satirlar: list[str]) -> list[tuple[int, int]]:
    """Masa blokları. Bloğun ardındaki boş/yorum satırları kullanıcınındır (çoğu kez sonraki bölümün notu ya da
    kapatılmış bir sunucu); ardından yine masa'nın alt tablosu gelmiyorsa bloğa katılmaz."""
    basliklar, bos_yorum = _toml_baslik_indeksleri(satirlar)
    masa = [bool(_TOML_MASA_BASLIK.match(satirlar[no].strip())) for no in basliklar]
    bloklar: list[tuple[int, int]] = []
    for idx, start in enumerate(basliklar):
        if not masa[idx]:
            continue
        end = basliklar[idx + 1] if idx + 1 < len(basliklar) else len(satirlar)
        if idx + 1 == len(basliklar) or not masa[idx + 1]:
            while end - 1 in bos_yorum:
                end -= 1
        bloklar.append((start, end))
    return bloklar


def _toml_duzenle(mevcut: str, eski_veri: dict[str, Any], action: str, beklenen: dict[str, Any]) -> str:
    satirlar = mevcut.splitlines()
    bloklar = _toml_bloklari(satirlar)
    eski_var, _ = _toml_girdi(eski_veri)
    if action == "bagla":
        cmd = str(beklenen["command"])
        args = beklenen["args"]
        yeni_blok = ["[mcp_servers.masa]", f"command = {json.dumps(cmd, ensure_ascii=False)}",
                     f"args = [{', '.join(json.dumps(a, ensure_ascii=False) for a in args)}]"]
        if bloklar:
            out: list[str] = []
            i = 0
            while i < len(satirlar):
                blok = next((b for b in bloklar if b[0] == i), None)
                if blok is None:
                    out.append(satirlar[i])
                    i += 1
                    continue
                if blok[0] == bloklar[0][0]:
                    out.extend(yeni_blok)
                i = blok[1]
            satirlar = out
        else:
            if eski_var:
                raise McpBaglamaHatasi("bad_request", "masa girdisi [mcp_servers.masa] bölümü biçiminde değil; dokunulmadı")
            if satirlar and satirlar[-1].strip():
                satirlar.append("")
            satirlar.extend(yeni_blok)
    else:  # ayir
        if not bloklar:
            if eski_var:
                raise McpBaglamaHatasi("bad_request", "masa girdisi [mcp_servers.masa] bölümü biçiminde değil; dokunulmadı")
            return mevcut
        out = []
        i = 0
        while i < len(satirlar):
            blok = next((b for b in bloklar if b[0] == i), None)
            if blok is None:
                out.append(satirlar[i])
                i += 1
            else:
                i = blok[1]
        satirlar = out
    return "\n".join(satirlar).rstrip("\n") + "\n" if satirlar else ""


def _json_yaz(veri: dict[str, Any]) -> str:
    try:
        return json.dumps(veri, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    except (ValueError, RecursionError):
        raise McpBaglamaHatasi(
            "bad_request", "dosya sonlu olmayan sayı ya da aşırı iç içe değer içeriyor; dokunulmadı") from None


def _toml_dogrula(eski: dict[str, Any], yeni_metin: str, action: str, beklenen: dict[str, Any]) -> None:
    try:
        yeni = tomllib.loads(yeni_metin)
    except (tomllib.TOMLDecodeError, ValueError, RecursionError):
        raise McpBaglamaHatasi("bad_request", "düzenlenmiş TOML geçersiz; dosyaya dokunulmadı") from None
    eski_diger = {k: v for k, v in eski.items() if k != "mcp_servers"}
    yeni_diger = {k: v for k, v in yeni.items() if k != "mcp_servers"}
    eski_mcp = {k: v for k, v in (eski.get("mcp_servers") or {}).items() if k != MCP_ADI}
    yeni_mcp = {k: v for k, v in (yeni.get("mcp_servers") or {}).items() if k != MCP_ADI}
    if eski_diger != yeni_diger or eski_mcp != yeni_mcp:
        raise McpBaglamaHatasi("bad_request", "düzenleme masa dışındaki ayarları değiştirecekti; dosyaya dokunulmadı")
    var, girdi = _toml_girdi(yeni)
    if action == "bagla" and (not var or girdi != beklenen):
        raise McpBaglamaHatasi("bad_request", "masa girdisi doğrulanamadı; dosyaya dokunulmadı")
    if action == "ayir" and var:
        raise McpBaglamaHatasi("bad_request", "masa girdisi silinemedi; dosyaya dokunulmadı")


# --- Plan (önizleme) ve uygulama ---

def _ozet_satirlari(hedef: Hedef, action: str, degisim: str, yol: Path, beklenen: dict[str, Any],
                    eski_girdi: Any, var: bool) -> str:
    islem = {"ekle": "ekle", "guncelle": "güncelle (bayat girdi)", "sil": "sil (yalnız masa girdisi)", "yok": "değişiklik yok"}[degisim]
    if hedef.bicim == "codex_toml":
        anahtar = "[mcp_servers.masa]"
        yeni = f"command = {beklenen['command']} · args = {beklenen['args']}"
    elif hedef.bicim == "opencode_json":
        anahtar = "mcp.servers.masa"
        yeni = f"type = local · command = {beklenen['command']}"
    else:
        anahtar = "mcpServers.masa"
        yeni = f"command = {beklenen['command']} · args = {beklenen['args']}"
    satirlar = [f"Ajan: {hedef.etiket}", f"Dosya: {yol}", f"İşlem: {anahtar} {islem}"]
    if degisim in ("ekle", "guncelle"):
        satirlar.append(f"Yeni girdi: {_kisa(yeni, 600)}")
    if degisim == "guncelle" and var:
        satirlar.append(f"Eski girdi: {_kisa(_eski_ozet(eski_girdi), 300)}")
    if degisim != "yok":
        satirlar.append("Yedek: yazımdan önce mevcut dosya .masa.<zaman>.bak olarak yedeklenir; yazım atomiktir.")
        if action == "ayir":
            satirlar.append("Diğer MCP sunucuları ve ayarlar korunur.")
        else:
            satirlar.append("Mevcut ayarlar ve diğer MCP sunucuları korunur; token/şifre yazılmaz.")
    if hedef.deneysel:
        satirlar.append("Not: Codex bu makinede kurulu değil; biçim doğrulanmadı (deneysel).")
    return "\n".join(satirlar)


def hesapla(hedef: Hedef, action: Literal["bagla", "ayir"], python: str, script: str) -> Degisiklik:
    """Değişiklik önizlemesi + yazılacak yeni içerik (dosyaya dokunmaz)."""
    guvenli_yol(hedef.yol)
    ds = _oku(hedef.yol, hedef.bicim)
    beklenen = beklenen_girdi(hedef.bicim, python, script)
    if hedef.bicim == "codex_toml":
        var, eski_girdi = _toml_girdi(ds.veri or {})
    else:
        var, eski_girdi = _json_girdi(ds.veri or {}, hedef.bicim)

    if action == "bagla":
        if var and eski_girdi == beklenen:
            return Degisiklik(hedef, action, "yok", _ozet_satirlari(hedef, action, "yok", hedef.yol, beklenen, eski_girdi, var),
                              ds.ozet, None, python=python, script=script)
        degisim: Literal["ekle", "guncelle"] = "guncelle" if var else "ekle"
        if hedef.bicim == "codex_toml":
            if ds.var:
                yeni_metin = _toml_duzenle(ds.metin, ds.veri or {}, "bagla", beklenen)
                _toml_dogrula(ds.veri or {}, yeni_metin, "bagla", beklenen)
            else:
                yeni_metin = _toml_duzenle("", {}, "bagla", beklenen)
                _toml_dogrula({}, yeni_metin, "bagla", beklenen)
        else:
            yeni_veri = _kopyala(ds.veri or {})
            kapsam = _json_kapsam_olustur(yeni_veri, hedef.bicim)
            kapsam[MCP_ADI] = beklenen
            yeni_metin = _json_yaz(yeni_veri)
        return Degisiklik(hedef, action, degisim,
                          _ozet_satirlari(hedef, action, degisim, hedef.yol, beklenen, eski_girdi, var),
                          ds.ozet, yeni_metin, python=python, script=script)
    # ayir
    if not var:
        return Degisiklik(hedef, action, "yok", _ozet_satirlari(hedef, action, "yok", hedef.yol, beklenen, None, False),
                          ds.ozet, None, python=python, script=script)
    if hedef.bicim == "codex_toml":
        yeni_metin = _toml_duzenle(ds.metin, ds.veri or {}, "ayir", beklenen)
        _toml_dogrula(ds.veri or {}, yeni_metin, "ayir", beklenen)
    else:
        yeni_veri = _kopyala(ds.veri or {})
        kapsam: Any = yeni_veri
        for anahtar in _MCP_YOLU[hedef.bicim][:-1]:
            kapsam = kapsam[anahtar]
        del kapsam[MCP_ADI]
        yeni_metin = _json_yaz(yeni_veri)
    return Degisiklik(hedef, action, "sil", _ozet_satirlari(hedef, action, "sil", hedef.yol, beklenen, None, True),
                      ds.ozet, yeni_metin, python=python, script=script)


def _yedek_al(yol: Path, raw: bytes, now: float | None = None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
    aday = yol.with_name(f"{yol.name}.masa.{stamp}.bak")
    n = 1
    while aday.exists():  # var olan yedek asla ezilmez
        aday = yol.with_name(f"{yol.name}.masa.{stamp}-{n}.bak")
        n += 1
    with aday.open("xb") as fh:
        fh.write(raw)
    return aday


def _atomik_bayt_yaz(yol: Path, data: bytes) -> None:
    guvenli_yol(yol)
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise McpBaglamaHatasi("internal", f"klasör oluşturulamadı ({type(exc).__name__})") from None
    guvenli_yol(yol)  # mkdir sonrası üst zinciri yeniden denetle
    try:
        fd, tmp = tempfile.mkstemp(dir=yol.parent, prefix=yol.name + ".", suffix=".masa-tmp")
    except OSError as exc:
        raise McpBaglamaHatasi("internal", f"geçici dosya açılamadı ({type(exc).__name__})") from None
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        beklenen = _BEKLENEN_OZET.get()
        if beklenen is not None:
            # Yazımdan hemen önce, os.replace'e bitişik son bayt/hash denetimi (yarışta ezme yok).
            _, guncel = _anlik_durum(yol)
            if guncel != beklenen:
                raise McpBaglamaHatasi("confirm_required", "dosya plandan sonra değişti; önizlemeyi yeniden alın")
        os.replace(tmp, yol)
    except BaseException as exc:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        if isinstance(exc, OSError):
            raise McpBaglamaHatasi("internal", f"yazılamadı ({type(exc).__name__})") from None
        raise


def atomik_yaz(yol: Path, metin: str) -> None:
    _atomik_bayt_yaz(yol, metin.encode("utf-8"))


def _bayat_kilit_mi(kilit: Path) -> bool:
    try:
        return abs(time.time() - kilit.stat().st_mtime) > KILIT_BAYAT_SN
    except OSError:
        return False


def _kilit_ac(kilit: Path) -> int:
    """Kilidi alır; çökme ya da elektrik kesintisinden kalan bayat kilidi bir kez temizleyip yeniden dener."""
    bayraklar = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    with _KILIT_ALMA:  # bayat denetimi + silme + alma tek adım: başka iş parçacığının taze kilidi silinmez
        try:
            return os.open(kilit, bayraklar, 0o600)
        except FileExistsError:
            if not _bayat_kilit_mi(kilit):
                raise
        with contextlib.suppress(FileNotFoundError):
            kilit.unlink()
        return os.open(kilit, bayraklar, 0o600)


@contextlib.contextmanager
def _dosya_kilidi(yol: Path):
    """Aynı hedefe eşzamanlı Masa yazımlarını serileştiren atomik sahiplenme (.masa.lock)."""
    kilit = yol.with_name(yol.name + ".masa.lock")
    guvenli_yol(yol)
    try:
        yol.parent.mkdir(parents=True, exist_ok=True)
        fd = _kilit_ac(kilit)
    except FileExistsError:
        raise McpBaglamaHatasi(
            "confirm_required", "dosya için başka bir yazım sürüyor; önizlemeyi yeniden alın") from None
    except OSError as exc:
        raise McpBaglamaHatasi("internal", f"dosya kilidi alınamadı ({type(exc).__name__})") from None
    try:
        os.close(fd)
        yield
    finally:
        with contextlib.suppress(OSError):
            kilit.unlink()


def _geri_yukle(yol: Path, raw: bytes | None) -> bool:
    try:
        if raw is None:
            if yol.exists():
                yol.unlink()
            return True
        _atomik_bayt_yaz(yol, raw)
        return True
    except (OSError, McpBaglamaHatasi):
        return False


def _anlik_durum(yol: Path) -> tuple[bytes | None, str]:
    try:
        if yol.exists():
            if not yol.is_file():
                raise McpBaglamaHatasi("bad_request", f"{yol} bir dosya değil; dokunulmadı")
            raw = yol.read_bytes()
            return raw, hashlib.sha256(raw).hexdigest()
        return None, "yok"
    except OSError as exc:
        raise McpBaglamaHatasi("bad_request", f"{yol.name} okunamadı ({type(exc).__name__})") from None


def uygula(degisiklik: Degisiklik, *, now: float | None = None) -> Degisiklik:
    """Planı uygular: anlık görüntü aynı mı, yedek (aynı baytlardan), yazım öncesi son hash denetimi,
    atomik yazım, durum doğrulaması ve hata halinde yedekten geri yükleme. No-op planda değişiklik yapmaz."""
    if degisiklik.degisim == "yok" or degisiklik.yeni_metin is None:
        return degisiklik
    yol = guvenli_yol(degisiklik.hedef.yol)
    with _dosya_kilidi(yol):
        raw, simdiki = _anlik_durum(yol)
        if simdiki != degisiklik.eski_ozet:
            raise McpBaglamaHatasi("confirm_required", "dosya plandan sonra değişti; önizlemeyi yeniden alın")
        yedek: Path | None = None
        if raw is not None:
            try:
                yedek = _yedek_al(yol, raw, now)  # hashlenen baytların aynısı yedeklenir
            except OSError as exc:
                raise McpBaglamaHatasi(
                    "internal", f"yedek alınamadı ({type(exc).__name__}); dosyaya dokunulmadı") from None
        # Yazımdan hemen önce son hash denetimi: yedek alınırken araya yazılan değişiklik ezilmez.
        _, son_hash = _anlik_durum(yol)
        if son_hash != degisiklik.eski_ozet:
            if yedek is not None:
                with contextlib.suppress(OSError):
                    yedek.unlink()
            raise McpBaglamaHatasi("confirm_required", "dosya plandan sonra değişti; önizlemeyi yeniden alın")
        token = _BEKLENEN_OZET.set(degisiklik.eski_ozet)
        try:
            atomik_yaz(yol, degisiklik.yeni_metin)
        except BaseException:
            if yedek is not None:
                with contextlib.suppress(OSError):
                    yedek.unlink()  # yazılamayan/yarışta ezilen hedefte sahipsiz yedek bırakma
            raise
        finally:
            _BEKLENEN_OZET.reset(token)
        beklenen_durum = "bagli" if degisiklik.action == "bagla" else "bagli_degil"
        gercek, neden = durum(degisiklik.hedef, degisiklik.python, degisiklik.script)
        if gercek != beklenen_durum:
            # Dosya artık bizim yazdığımız değilse ajan araya girip kendi ayarını yazmıştır: eski hal onun üstüne yazılmaz.
            if _anlik_durum(yol)[1] != hashlib.sha256(degisiklik.yeni_metin.encode("utf-8")).hexdigest():
                raise McpBaglamaHatasi(
                    "confirm_required", "dosya yazım sırasında başka bir program tarafından değiştirildi; önizlemeyi yeniden alın"
                    + (f" (yedek: {yedek})" if yedek is not None else ""))
            if _geri_yukle(yol, raw):
                if yedek is not None:
                    with contextlib.suppress(OSError):
                        yedek.unlink()
                raise McpBaglamaHatasi(
                    "internal", f"yazım sonrası doğrulama başarısız ({gercek}: {neden}); dosya yedekten geri yüklendi")
            raise McpBaglamaHatasi(
                "internal", "yazım sonrası doğrulama başarısız; geri yükleme başarısız"
                + (f" (yedek: {yedek})" if yedek is not None else ""))
        degisiklik.yedek = yedek.name if yedek is not None else None
        if yedek is not None:
            degisiklik.ozet = f"{degisiklik.ozet}\nYedek dosyası: {yedek}"
        return degisiklik
