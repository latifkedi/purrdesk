"""Çoklu AI hesabı çekirdeği (P17 + P20 + P23): profil dizini hazırlama, masa.local.toml'a ekleme, silme,
yeniden adlandırma, varsayılan seçme, giriş durumu.

`tools/hesap.py` (CLI) ve daemon'un `account.*` komutları bu modülü kullanır.
Kimlik/oturum verileri (FORBIDDEN_ITEMS) yeni hesap dizinine asla bağlanmaz/kopyalanmaz. Tek dar okuma istisnası
(P26, `account_info.py`): `.claude.json` içinden yalnız e-posta ve kullanım yüzdesi; token hiçbir zaman.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]  # depo kökü (daemon/src/masa_daemon/accounts.py)
LOG = logging.getLogger("masa.accounts")
VALID_TOOLS = ("claude", "agy", "codex", "opencode")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Yalnız bu paylaşılan öğeler yeni Claude dizinine bağlanır/kopyalanır.
SHARED_FILES = ("settings.json", "CLAUDE.md")
SHARED_DIRS = ("skills", "agents", "commands", "plugins")
# Güvenlik ve hesap izolasyonu gereği ASLA bağlanmaz / kopyalanmaz / okunmaz.
FORBIDDEN_ITEMS = frozenset({
    ".credentials.json",
    "projects",
    "history",
    "history.jsonl",
    "session-env",
    "todos",
    "debug",
    "stats-cache.json",
    "cache",
    ".claude.json",
})


@dataclass
class LinkAction:
    name: str
    kind: str  # "file" | "dir"
    status: str  # "linked" | "planned" | "exists" | "missing_source"
    mode: str | None = None


@dataclass
class AddResult:
    tool: str
    account_id: str
    label: str
    order: int
    dry_run: bool
    source_dir: Path | None
    target_dir: Path | None
    target_created: bool = False  # bu çağrı oluşturdu (çakışma reddinde yetim dizin kalmasın)
    actions: list[LinkAction] = field(default_factory=list)
    excluded_present: list[str] = field(default_factory=list)
    toml_block: str = ""
    login_instructions: list[str] = field(default_factory=list)


def _home_dir(home: Path | None = None) -> Path:
    if home is not None:
        return home
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _default_label(acc_id: str) -> str:
    return acc_id.replace("-", " ").replace("_", " ").strip().title() or acc_id


def _link_dir(src: Path, dst: Path) -> str:
    src, dst = src.resolve(), dst.absolute()  # göreli yol CWD'ye göre çözülmesin
    if not src.is_dir():
        raise FileNotFoundError(src)  # kaynak yoksa asılı junction/kopya artığı bırakma
    if os.name == "nt":
        try:
            import _winapi  # noqa: PLC0415 - yalnız Windows'ta var

            _winapi.CreateJunction(str(src), str(dst))  # alt süreç yok: konsol penceresi açılmaz
            if dst.exists():
                return "junction"
            os.rmdir(dst)  # hedef yoksa asılı bağ kalmasın
        except (ImportError, AttributeError, OSError):
            pass
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dst), str(src)],
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and dst.exists():
            return "junction"
        if dst.is_junction():
            os.rmdir(dst)  # mklink asılı bağ bıraktıysa temizle
    try:
        os.symlink(src, dst, target_is_directory=True)
        return "symlink"
    except OSError:
        shutil.copytree(src, dst)
        return "copy"


def _link_file(src: Path, dst: Path) -> str:
    try:
        os.symlink(src, dst)
        return "symlink"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def agy_env(base: str) -> dict[str, str]:
    """Antigravity (agy 1.5.27) hesabını yalıtan yedi değişken (13.12 canlı doğrulama). Dosya tabanlı token
    `%USERPROFILE%\\.gemini\\antigravity-cli\\antigravity-oauth-token-unified` yoluna yazılır ve yolu YALNIZ
    `USERPROFILE` belirler (HOME/APPDATA/GEMINI_HOME değil); bu yüzden USERPROFILE hesap dizinine alınır.
    Yan etki: o terminalde `~` (git config, ssh, npm, pwsh profili) hesap dizinine döner.
    USERPROFILE bilerek EN SONDA: PowerShell giriş talimatı sırayla atar; önce atanırsa sonraki
    `$env:USERPROFILE\\...` değerleri yeni dizine göre genişler (iç içe `.agy-x\\.agy-x`)."""
    gem = f"{base}\\.gemini"
    app = f"{gem}\\antigravity"
    return {
        "GEMINI_HOME": gem,
        "ANTIGRAVITY_GEMINI_DIR": gem,
        "ANTIGRAVITY_APP_DATA_DIR": app,
        "JETSKI_APP_DATA_DIR": app,
        "ANTIGRAVITY_SIDECAR_APP_DATA_DIR": app,
        "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
        "USERPROFILE": base,
    }


def opencode_env(base: str) -> dict[str, str]:
    """OpenCode (2.5.1) hesabını yalıtan dört XDG değişkeni (canlı `opencode debug paths` doğrulaması):
    config, data (opencode.db = oturumlar + kimlik), state ve cache hesap klasörünün altına taşınır.
    Yalnız XDG_CONFIG_HOME yetmez (kimlik veri dizininde kalır); dördü birlikte verilir.
    `OPENCODE_CONFIG_DIR` kullanılmaz: yalnız config'i değiştirir, veri/kimlik ana dizinde kalır."""
    return {
        "XDG_CONFIG_HOME": f"{base}\\config",
        "XDG_DATA_HOME": f"{base}\\data",
        "XDG_STATE_HOME": f"{base}\\state",
        "XDG_CACHE_HOME": f"{base}\\cache",
    }


def add_account(
    tool: str,
    acc_id: str,
    *,
    label: str | None = None,
    order: int = 2,
    home: Path | None = None,
    source: Path | None = None,
    target: Path | None = None,
    dry_run: bool = False,
) -> AddResult:
    if tool not in VALID_TOOLS:
        raise ValueError(f"Desteklenmeyen araç: {tool!r} (izinli: {', '.join(VALID_TOOLS)})")
    if not ID_RE.match(acc_id):
        raise ValueError("Hesap kimliği yalnız harf, rakam, '-' ve '_' içerebilir (1-64 karakter)")

    lbl = label.strip() if isinstance(label, str) and label.strip() else _default_label(acc_id)
    base_home = _home_dir(home)

    if tool == "claude":
        src_dir = source if source is not None else (base_home / ".claude")
        dst_dir = target if target is not None else (base_home / f".claude-{acc_id}")
        if not dry_run:
            dst_dir.mkdir(parents=True, exist_ok=True)

        actions: list[LinkAction] = []
        items = [(n, "file") for n in SHARED_FILES] + [(n, "dir") for n in SHARED_DIRS]
        for name, kind in items:
            if name in FORBIDDEN_ITEMS:
                continue
            src_item = src_dir / name
            dst_item = dst_dir / name
            if dst_item.exists() or dst_item.is_symlink() or dst_item.is_junction():
                actions.append(LinkAction(name=name, kind=kind, status="exists"))
                continue
            if not src_item.exists():
                actions.append(LinkAction(name=name, kind=kind, status="missing_source"))
                continue
            if dry_run:
                planned_mode = "junction/symlink/kopya" if kind == "dir" else "symlink/kopya"
                actions.append(LinkAction(name=name, kind=kind, status="planned", mode=planned_mode))
            else:
                mode = _link_dir(src_item, dst_item) if kind == "dir" else _link_file(src_item, dst_item)
                actions.append(LinkAction(name=name, kind=kind, status="linked", mode=mode))

        excluded_present = sorted(n for n in FORBIDDEN_ITEMS if (src_dir / n).exists())
        env_dir = f"%USERPROFILE%\\.claude-{acc_id}" if target is None else str(dst_dir)
        ps_dir = f"$env:USERPROFILE\\.claude-{acc_id}" if target is None else str(dst_dir)
        toml_block = (
            "[[accounts]]\n"
            f'id = "{_toml_escape(acc_id)}"\n'
            f'label = "{_toml_escape(lbl)}"\n'
            'tool = "claude"\n'
            f"order = {order}\n"
            "[accounts.env]\n"
            f'CLAUDE_CONFIG_DIR = "{_toml_escape(env_dir)}"'
        )
        login_instructions = [
            f'PowerShell ile giriş yap: $env:CLAUDE_CONFIG_DIR="{ps_dir}"; claude',
            "Açılan Claude oturumunda `/login` çalıştırıp yeni hesapla oturum aç, sonra çık (`/exit`).",
            "Aşağıdaki bloğu depo kökündeki `masa.local.toml` dosyasına ekle (sır/anahtar yazma).",
        ]
        return AddResult(
            tool=tool,
            account_id=acc_id,
            label=lbl,
            order=order,
            dry_run=dry_run,
            source_dir=src_dir,
            target_dir=dst_dir,
            actions=actions,
            excluded_present=excluded_present,
            toml_block=toml_block,
            login_instructions=login_instructions,
        )

    if tool == "opencode":
        dst_dir = target if target is not None else (base_home / f".opencode-{acc_id}")
        created = False
        if not dry_run:
            created = not dst_dir.exists()
            dst_dir.mkdir(parents=True, exist_ok=True)  # boş hesap klasörü; opencode kendi XDG alt dizinlerini kurar
        env_dir = f"%USERPROFILE%\\.opencode-{acc_id}" if target is None else str(dst_dir)
        ps_dir = f"$env:USERPROFILE\\.opencode-{acc_id}" if target is None else str(dst_dir)
        penv = opencode_env(env_dir)
        toml_block = (
            "[[accounts]]\n"
            f'id = "{_toml_escape(acc_id)}"\n'
            f'label = "{_toml_escape(lbl)}"\n'
            'tool = "opencode"\n'
            f"order = {order}\n"
            "[accounts.env]\n"
            + "\n".join(f'{k} = "{_toml_escape(v)}"' for k, v in penv.items())
        )
        login_instructions = [
            "PowerShell ile giriş yap (dört XDG değişkeni birlikte verilmeli): "
            + "; ".join(f'$env:{k}="{v}"' for k, v in opencode_env(ps_dir).items())
            + "; opencode auth login --standalone",
            "Aşağıdaki bloğu depo kökündeki `masa.local.toml` dosyasına ekle.",
        ]
        return AddResult(
            tool=tool,
            account_id=acc_id,
            label=lbl,
            order=order,
            dry_run=dry_run,
            source_dir=None,
            target_dir=dst_dir,
            target_created=created,
            toml_block=toml_block,
            login_instructions=login_instructions,
        )

    if tool == "agy":
        dst_dir = target if target is not None else (base_home / f".agy-{acc_id}")
        if not dry_run:
            dst_dir.mkdir(parents=True, exist_ok=True)  # yalnız boş hesap klasörü; agy kendi alt dizinlerini kurar
        env_dir = f"%USERPROFILE%\\.agy-{acc_id}" if target is None else str(dst_dir)
        ps_dir = f"$env:USERPROFILE\\.agy-{acc_id}" if target is None else str(dst_dir)
        toml_block = (
            "[[accounts]]\n"
            f'id = "{_toml_escape(acc_id)}"\n'
            f'label = "{_toml_escape(lbl)}"\n'
            'tool = "agy"\n'
            f"order = {order}\n"
            "[accounts.env]\n"
            + "\n".join(f'{k} = "{_toml_escape(v)}"' for k, v in agy_env(env_dir).items())
        )
        login_instructions = [
            "PowerShell ile giriş yap (yedi değişken birlikte verilmeli): "
            + "; ".join(f'$env:{k}="{v}"' for k, v in agy_env(ps_dir).items())
            + "; agy",
            "Aşağıdaki bloğu depo kökündeki `masa.local.toml` dosyasına ekle.",
        ]
        return AddResult(
            tool=tool,
            account_id=acc_id,
            label=lbl,
            order=order,
            dry_run=dry_run,
            source_dir=None,
            target_dir=dst_dir,
            toml_block=toml_block,
            login_instructions=login_instructions,
        )

    # codex
    dst_dir = target if target is not None else (base_home / f".codex-{acc_id}")
    if not dry_run:
        dst_dir.mkdir(parents=True, exist_ok=True)
    env_dir = f"%USERPROFILE%\\.codex-{acc_id}" if target is None else str(dst_dir)
    ps_dir = f"$env:USERPROFILE\\.codex-{acc_id}" if target is None else str(dst_dir)
    toml_block = (
        "[[accounts]]\n"
        f'id = "{_toml_escape(acc_id)}"\n'
        f'label = "{_toml_escape(lbl)}"\n'
        'tool = "codex"\n'
        f"order = {order}\n"
        "[accounts.env]\n"
        f'CODEX_HOME = "{_toml_escape(env_dir)}"'
    )
    login_instructions = [
        f'PowerShell ile giriş yap: $env:CODEX_HOME="{ps_dir}"; codex login',
        "Aşağıdaki bloğu depo kökündeki `masa.local.toml` dosyasına ekle.",
    ]
    return AddResult(
        tool=tool,
        account_id=acc_id,
        label=lbl,
        order=order,
        dry_run=dry_run,
        source_dir=None,
        target_dir=dst_dir,
        toml_block=toml_block,
        login_instructions=login_instructions,
    )


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def list_accounts(root: Path | None = None) -> list[dict[str, Any]]:
    base = (root or ROOT).resolve()
    raw_accounts = _read_toml(base / "masa.local.toml").get("accounts")
    if raw_accounts is None:
        raw_accounts = _read_toml(base / "masa.toml").get("accounts") or []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_accounts):
        if not isinstance(item, dict):
            continue
        env = item.get("env") if isinstance(item.get("env"), dict) else {}
        out.append({
            "id": str(item.get("id", "")),
            "label": str(item.get("label") or item.get("id") or ""),
            "tool": str(item.get("tool", "")),
            "order": int(item.get("order", idx)) if isinstance(item.get("order", idx), int) else idx,
            "env_keys": sorted(str(k) for k in env),
        })
    out.sort(key=lambda x: x["order"])
    return out


# --- Arayüzden ekleme (P20): tek tıkla dizin + masa.local.toml + yeniden yükleme ---

LOCAL_TOML_HEADER = (
    "# Bu makineye özgü Masa ayarları (git dışı). Sır, anahtar, token yazma.\n"
    "# [[accounts]] blokları Ayarlar > AI hesapları > Hesap ekle ile eklenir.\n"
)
MAX_LABEL_LEN = 40
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class UiAddResult:
    account_id: str
    blocks: list[str]
    label: str = ""
    actions: list[LinkAction] = field(default_factory=list)
    target_dir: Path | None = None
    target_created: bool = False


def next_account_id(tool: str, existing_ids: set[str]) -> str:
    """Sıradaki boş kimlik: claude için hesap2, hesap3…; diğerleri için codex2, agy2…"""
    prefix = "hesap" if tool == "claude" else tool
    n = 2
    while f"{prefix}{n}" in existing_ids:
        n += 1
    return f"{prefix}{n}"


def default_block(tool: str, acc_id: str, order: int = 1) -> str:
    """Ortam değişkensiz varsayılan hesap bloğu (aracın mevcut girişi)."""
    return (
        "[[accounts]]\n"
        f'id = "{_toml_escape(acc_id)}"\n'
        'label = "Ana"\n'
        f'tool = "{tool}"\n'
        f"order = {order}"
    )


def clean_label(label: str | None) -> str | None:
    if label is None:
        return None
    lbl = label.strip()
    if not lbl:
        return None
    if len(lbl) > MAX_LABEL_LEN or _CTRL_RE.search(lbl):
        raise ValueError(f"etiket en çok {MAX_LABEL_LEN} karakter olmalı ve satır sonu içermemeli")
    return lbl


def plan_ui_add(
    tool: str,
    label: str | None,
    existing: list[tuple[str, str, int]],
    *,
    home: Path | None = None,
) -> UiAddResult:
    """Yeni hesabın dizinini hazırlar ve masa.local.toml'a eklenecek blokları döner.

    `existing`: (id, tool, order) üçlüleri. Bu araç için hiç hesap yoksa önce mevcut girişi
    temsil eden varsayılan "Ana" bloğu eklenir; böylece seçici ve limit geçişi iki hesabı da görür.
    """
    if tool not in VALID_TOOLS:
        raise ValueError(f"Desteklenmeyen araç: {tool!r}")
    lbl = clean_label(label)
    ids = {i for i, _, _ in existing}
    blocks: list[str] = []
    same_tool = [o for _, t, o in existing if t == tool]
    if not same_tool:
        default_id = f"{tool}-ana"
        n = 2
        while default_id in ids:
            default_id = f"{tool}-ana{n}"
            n += 1
        ids.add(default_id)
        blocks.append(default_block(tool, default_id, 1))
        same_tool = [1]
    acc_id = next_account_id(tool, ids)
    res = add_account(tool, acc_id, label=lbl, order=max(same_tool) + 1, home=home)
    blocks.append(res.toml_block)
    return UiAddResult(account_id=acc_id, blocks=blocks, label=res.label, actions=res.actions,
                       target_dir=res.target_dir, target_created=res.target_created)


def append_local_toml(root: Path, blocks: list[str]) -> str:
    """Blokları masa.local.toml sonuna ekler; dosya yoksa başlıkla oluşturur. Yeni metni döner (yazmadan önce
    çağıran doğrulayabilsin diye ayrı `write_local_toml` var)."""
    path = root / "masa.local.toml"
    old = path.read_text(encoding="utf-8") if path.is_file() else LOCAL_TOML_HEADER
    if old and not old.endswith("\n"):
        old += "\n"
    return old + "".join(f"\n{b}\n" for b in blocks)


def write_local_toml(root: Path, text: str) -> None:
    path = root / "masa.local.toml"
    tmp = path.with_suffix(f".toml.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --- P23: kilitli okuma-değiştirme-yazma; sil, adlandır, varsayılan; etiket tekrarı; giriş durumu ---

# masa.local.toml üzerindeki her okuma-değiştirme-yazma bu kilidin içinde yapılır: iş parçacıkları arası
# threading.Lock, süreçler arası (daemon ↔ tools/hesap.py) `masa.local.toml.lock` dosyasında bayt kilidi
# (süreç ölünce işletim sistemi bırakır; bayat kilit kalmaz).
LOCAL_TOML_LOCK = threading.Lock()
FILE_LOCK_TIMEOUT = 10.0
ANA_LABEL = "Ana"
_HEADER_RE = re.compile(r"^\s*\[")
_CAPS_HEADER_RE = re.compile(r"^\s*\[\s*account_switch\s*\.\s*caps\s*\]\s*(#.*)?$")
_ACC_HEADER_RE = re.compile(r"^\s*\[\[\s*accounts\s*\]\]\s*(#.*)?$")
_ACC_SUB_RE = re.compile(r"^\s*\[\[?\s*accounts\s*\.")
_LABEL_LINE_RE = re.compile(r"^\s*label\s*=")
_DEFAULT_LINE_RE = re.compile(r"^\s*default\s*=")
_SKIP_RE = re.compile(r"^\s*(#.*)?$")
_MANUAL_MSG = "masa.local.toml hesap blokları tanınamadı (elle düzenlenmiş olabilir); dosyaya dokunulmadı"


def _acquire_file_lock(root: Path) -> Any:
    f = open(root / "masa.local.toml.lock", "a+b")  # noqa: SIM115  (kilit bırakılırken kapatılır)
    deadline = time.monotonic() + FILE_LOCK_TIMEOUT
    while True:
        try:
            f.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= deadline:
                f.close()
                raise OSError("masa.local.toml başka bir süreç tarafından kullanılıyor; biraz sonra tekrar dene") from None
            time.sleep(0.05)


def _release_file_lock(f: Any) -> None:
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        f.close()


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    with LOCAL_TOML_LOCK:
        f = _acquire_file_lock(root)
        try:
            yield
        finally:
            _release_file_lock(f)


def _split_lines(text: str) -> list[str]:
    """Yalnız LF'de böler (str.splitlines U+2028/U+0085 gibi TOML'da satır sonu olmayanlarda da böler)."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


class AccountNotFound(ValueError):
    """İstenen kimlikte hesap yok."""


def label_key(label: str) -> str:
    """Etiket karşılaştırma anahtarı: boşluk sadeleşir; büyük/küçük harf ve Türkçe İ/I/ı/i ayrımı yok sayılır."""
    s = " ".join(label.split())
    return s.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()


def _effective_label(item: dict[str, Any]) -> str:
    raw = item.get("label")
    return raw.strip() if isinstance(raw, str) and raw.strip() else str(item.get("id", "")).strip()


def _check_label_free(label: str, tool: str, items: list[dict[str, Any]], skip_id: str | None = None) -> None:
    key = label_key(label)
    for it in items:
        if it.get("tool") != tool or str(it.get("id", "")).strip() == skip_id:
            continue
        if label_key(_effective_label(it)) == key:
            raise ValueError(f"bu araçta {label!r} adlı bir hesap zaten var")


@dataclass
class _Block:
    start: int  # [[accounts]] satırı
    body_end: int  # ilk alt tablo ([accounts.env]) satırı ya da blok sonu
    end: int  # blok sonu (sondaki boş/yorum satırları hariç)
    data: dict[str, Any]


def _split_blocks(lines: list[str]) -> list[_Block]:
    """[[accounts]] bloklarını satır aralıklarıyla bulur; her blok tek başına ayrıştırılamazsa reddeder."""
    blocks: list[_Block] = []
    for s, line in enumerate(lines):
        if not _ACC_HEADER_RE.match(line):
            continue
        e = s + 1
        while e < len(lines):
            ln = lines[e]
            if _HEADER_RE.match(ln) and (_ACC_HEADER_RE.match(ln) or not _ACC_SUB_RE.match(ln)):
                break
            e += 1
        while e > s + 1 and _SKIP_RE.match(lines[e - 1]):
            e -= 1
        body_end = next((i for i in range(s + 1, e) if _HEADER_RE.match(lines[i])), e)
        try:
            data = tomllib.loads("".join(lines[s:e]))["accounts"][0]
        except (tomllib.TOMLDecodeError, KeyError, IndexError, TypeError):
            raise ValueError(_MANUAL_MSG) from None
        if not isinstance(data, dict):
            raise ValueError(_MANUAL_MSG)
        blocks.append(_Block(start=s, body_end=body_end, end=e, data=data))
    return blocks


def _read_local(root: Path) -> tuple[str, dict[str, Any]]:
    path = root / "masa.local.toml"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"masa.local.toml bozuk, değişiklik yazılmadı: {exc}") from None


def validate_text(root: Path, text: str) -> tuple[Any, ...]:
    """Yazmadan önce: masa.toml + yeni metin, daemon açılışındaki gibi birleştirilip ayrıştırılır."""
    from . import config as cfgmod

    try:
        over = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"yeni yapılandırma geçersiz: {exc}") from None
    merged = cfgmod._merge(cfgmod._read(root / "masa.toml"), over)
    return cfgmod._parse_accounts(merged.get("accounts"))


def _load_blocks(root: Path) -> tuple[list[str], list[_Block], dict[str, Any]]:
    text, parsed = _read_local(root)
    lines = _split_lines(text)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    blocks = _split_blocks(lines)
    raw = parsed.get("accounts")
    if raw is None:
        ok = not blocks
    else:
        raw_ids = [str(a.get("id", "")).strip() for a in raw if isinstance(a, dict)] if isinstance(raw, list) else None
        ok = raw_ids == [str(b.data.get("id", "")).strip() for b in blocks]
    if not ok:
        raise ValueError(_MANUAL_MSG)
    return lines, blocks, parsed


def _find(root: Path, blocks: list[_Block], parsed: dict[str, Any], acc_id: str) -> _Block:
    for b in blocks:
        if str(b.data.get("id", "")).strip() == acc_id:
            return b
    if "accounts" not in parsed:
        from . import config as cfgmod

        repo = cfgmod._read(root / "masa.toml").get("accounts")
        if isinstance(repo, list) and any(isinstance(a, dict) and a.get("id") == acc_id for a in repo):
            raise ValueError("bu hesap masa.toml'da (depoda) tanımlı; Purrdesk yalnız masa.local.toml'daki hesapları değiştirir")
    raise AccountNotFound(f"hesap yok: {acc_id!r}")


def _commit(root: Path, lines: list[str]) -> tuple[Any, ...]:
    text = "".join(lines)
    accounts = validate_text(root, text)
    write_local_toml(root, text)
    return accounts


def _is_main(item: dict[str, Any]) -> bool:
    """Ana (varsayılan dizinli) hesap: ortam değişkeni tanımlamayan blok."""
    return item.get("tool") != "api" and not item.get("env")


def _drop_cap(lines: list[str], acc_id: str) -> list[str]:
    """Silinen hesabın geçiş tavanı satırını çıkarır: kimlikler yeniden kullanılır (hesap2…), kalan tavan sonradan eklenen
    hesaba sessizce uygulanırdı."""
    out, in_caps = [], False
    for ln in lines:
        if _HEADER_RE.match(ln):
            in_caps = bool(_CAPS_HEADER_RE.match(ln))
        elif in_caps and ln.split("=", 1)[0].strip().strip("\"'") == acc_id:
            continue
        out.append(ln)
    return out


def remove_account(root: Path, acc_id: str) -> tuple[Any, ...]:
    """Hesabın TOML bloğunu kaldırır; hesap dizinine dokunmaz. Ana hesap silinemez."""
    with _locked(root):
        lines, blocks, parsed = _load_blocks(root)
        b = _find(root, blocks, parsed, acc_id)
        if _is_main(b.data):
            raise ValueError("Ana hesap silinemez (yalnız yeniden adlandırılabilir)")
        is_api = b.data.get("tool") == "api"
        del lines[b.start:b.end]
        # bloğun iki yanındaki boş satırlar üst üste binmesin
        s = b.start
        if 0 < s < len(lines) and not lines[s - 1].strip() and not lines[s].strip():
            del lines[s]
        elif s == len(lines) and s > 0 and not lines[s - 1].strip():
            del lines[s - 1]
        lines = _drop_cap(lines, acc_id)
        text = "".join(lines)
        accounts = validate_text(root, text)  # önce doğrula: geçersizse anahtara ve kullanıma dokunulmaz
        if not is_api:
            write_local_toml(root, text)
        else:
            # Sıra: anahtarı sil (silinemezse hesap korunur, fail-closed) -> toml'u yaz (yazılamazsa anahtar geri
            # konur) -> kullanım durumunu unut. Eskiden kullanım ve anahtar toml'dan önce siliniyordu: dosya
            # kilitliyse hesap listede kalıyor ama anahtarı ve kullanım geçmişi kaybolmuş oluyordu.
            from . import api_accounts, credstore

            eski_anahtar = credstore.load_key(acc_id)
            try:
                credstore.delete_key(acc_id)
            except credstore.CredStoreError as exc:
                raise ValueError(f"anahtar Credential Manager'dan silinemedi, hesap korundu: {exc}") from None
            try:
                write_local_toml(root, text)
            except OSError:
                if eski_anahtar:
                    with contextlib.suppress(Exception):
                        credstore.save_key(acc_id, eski_anahtar)
                raise
            api_accounts.forget(acc_id)
        LOG.info("hesap silindi: %s (kalan %d)", acc_id, len(accounts))
        return accounts


def rename_account(root: Path, acc_id: str, label: str) -> tuple[Any, ...]:
    """Hesabın etiketini değiştirir (Ana dahil); aynı araçta etiket tekrarı reddedilir."""
    lbl = clean_label(label)
    if lbl is None:
        raise ValueError("etiket boş olamaz")
    with _locked(root):
        lines, blocks, parsed = _load_blocks(root)
        b = _find(root, blocks, parsed, acc_id)
        _check_label_free(lbl, str(b.data.get("tool", "")), [x.data for x in blocks], skip_id=acc_id)
        new_line = f'label = "{_toml_escape(lbl)}"\n'
        idx = next((i for i in range(b.start + 1, b.body_end) if _LABEL_LINE_RE.match(lines[i])), None)
        if idx is None:
            lines.insert(b.start + 1, new_line)
        else:
            lines[idx] = new_line
        text = "".join(lines)
        accounts = validate_text(root, text)
        if next((a.label for a in accounts if a.id == acc_id), None) != lbl:
            raise ValueError(_MANUAL_MSG)  # çok satırlı etiket gibi tanınmayan biçim: yazma
        write_local_toml(root, text)
        LOG.info("hesap adlandırıldı: %s", acc_id)
        return accounts


def set_default_account(root: Path, acc_id: str) -> tuple[Any, ...]:
    """Hesabı kendi aracı için kalıcı varsayılan yapar (`default = true`); aynı araçtaki diğer işaretler kalkar."""
    with _locked(root):
        lines, blocks, parsed = _load_blocks(root)
        target = _find(root, blocks, parsed, acc_id)
        tool = target.data.get("tool")
        if tool == "api":
            raise ValueError("API hesabı başlatma varsayılanı olamaz")
        for b in sorted(blocks, key=lambda x: x.start, reverse=True):
            if b.data.get("tool") != tool:
                continue
            for i in range(b.body_end - 1, b.start, -1):
                if _DEFAULT_LINE_RE.match(lines[i]):
                    del lines[i]
            if b is target:
                lines.insert(b.start + 1, "default = true\n")
        text = "".join(lines)
        accounts = validate_text(root, text)
        if [a.id for a in accounts if a.tool == tool and a.default] != [acc_id]:
            raise ValueError(_MANUAL_MSG)
        write_local_toml(root, text)
        LOG.info("hesap varsayılan yapıldı: %s (%s)", acc_id, tool)
        return accounts


def copy_warnings(actions: list[LinkAction]) -> list[str]:
    """Junction/symlink kurulamayıp kopyaya düşen paylaşılan öğeler için kullanıcı uyarısı."""
    copied = [a.name for a in actions if a.mode == "copy"]
    if not copied:
        return []
    return [f"Bağlantı kurulamadı, kopyalandı: {', '.join(copied)}. Ana Claude dizinindeki sonraki "
            "değişiklikler bu hesaba yansımaz."]


@dataclass
class UiAddOutcome:
    plan: UiAddResult
    accounts: tuple[Any, ...]
    warnings: list[str]


def add_ui_account(root: Path, tool: str, label: str | None, *, home: Path | None = None) -> UiAddOutcome:
    """Arayüz ekleme yolu: kilit içinde güncel dosyadan okur, etiketi denetler, dizini hazırlar, doğrulayıp yazar."""
    if tool not in VALID_TOOLS:
        raise ValueError(f"Desteklenmeyen araç: {tool!r}")
    lbl = clean_label(label)
    with _locked(root):
        text, _ = _read_local(root)
        current = validate_text(root, text)
        items = [{"id": a.id, "tool": a.tool, "label": a.label} for a in current]
        if lbl is not None:
            _check_label_free(lbl, tool, items)
            if not any(a.tool == tool for a in current) and label_key(lbl) == label_key(ANA_LABEL):
                raise ValueError(f"{ANA_LABEL!r} etiketi aracın mevcut girişine ayrıldı; başka bir ad seç")
        plan = plan_ui_add(tool, lbl, [(a.id, a.tool, a.order) for a in current], home=home)
        try:
            if lbl is None:
                _check_label_free(plan.label, tool, items)
            new_text = append_local_toml(root, plan.blocks)
            accounts = validate_text(root, new_text)
            if tool == "agy":
                _check_agy_dirs_unique(accounts, plan.account_id)
            if tool == "opencode":
                _check_opencode_dirs_unique(accounts, plan.account_id, home=home)
            write_local_toml(root, new_text)
            LOG.info("hesap eklendi: %s (%s)", plan.account_id, tool)
        except Exception:
            if plan.target_created and plan.target_dir is not None:
                with contextlib.suppress(OSError):
                    plan.target_dir.rmdir()  # yalnız boş klasör; reddedilen ekleme diskte yetim bırakmaz
            raise
        return UiAddOutcome(plan=plan, accounts=accounts, warnings=copy_warnings(plan.actions))


def _check_agy_dirs_unique(accounts: tuple[Any, ...], new_id: str) -> None:
    """Aynı agy veri dizini iki hesaba verilmez (kota ve giriş karışır). Token yolunu USERPROFILE belirlediği
    için GEMINI_HOME'un yanında USERPROFILE de karşılaştırılır."""
    def keys(a: Any) -> set[str]:
        env = a.env or {}
        return {f"{n}={os.path.normcase(os.path.normpath(env[n]))}" for n in ("GEMINI_HOME", "USERPROFILE") if env.get(n)}

    new = next(a for a in accounts if a.id == new_id)
    k = keys(new)
    if k and any(a.tool == "agy" and a.id != new_id and keys(a) & k for a in accounts):
        raise ValueError("Bu Antigravity dizini başka bir hesapta kullanılıyor")


_OPENCODE_XDG_VARS = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME")
_OPENCODE_XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": (".config",), "XDG_DATA_HOME": (".local", "share"),
    "XDG_STATE_HOME": (".local", "state"), "XDG_CACHE_HOME": (".cache",),
}


_HOME_TOKEN_RE = re.compile(r"%USERPROFILE%|%HOME%|\$\{USERPROFILE\}|\$\{HOME\}|\$USERPROFILE\b|\$HOME\b", re.IGNORECASE)


def _expand_with_home(raw: str | Path, home: Path) -> str:
    """`~`, `%USERPROFILE%`, `%HOME%` ve `$HOME`/`$USERPROFILE` verilen eve göre genişletilir (ortam değişkeni
    USERPROFILE farklı olsa bile home parametresi geçerlidir); kalan ortam değişkenleri `expandvars` ile genişler."""
    s = str(raw)
    s = re.sub(r"^~(?=$|[\\/])", lambda _m: str(home), s)
    s = _HOME_TOKEN_RE.sub(lambda _m: str(home), s)
    s = os.path.expandvars(s)
    return os.path.expanduser(s)


def _is_reparse_link(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        is_junction = getattr(p, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return False


def _canonical_with_links(p: Path) -> str:
    """Junction/symlink zincirini (hedefi henüz olmayan dangling bağlar dahil) `os.readlink` ile çözer."""
    cur = p
    for _ in range(32):
        if not _is_reparse_link(cur):
            break
        try:
            target = os.readlink(cur)
        except OSError:
            break
        t = str(target)
        if t.startswith(("\\\\?\\", "\\??\\")):
            t = t[4:]
        tp = Path(t)
        if not tp.is_absolute():
            tp = cur.parent / tp
        cur = tp
    try:
        return os.path.realpath(cur)
    except OSError:
        return os.path.normpath(str(cur))


def _resolve_dir_key(value: str | Path, home: Path) -> str:
    """Dizin anahtarı: home ile genişlet (`~`, `%USERPROFILE%`), göreliyse eve göre çöz, junction/symlink'i
    (dangling dahil) çöz, yoksa en yakın mevcut ebeveyni çöz, Windows'ta büyük/küçük harf duyarsız karşılaştır."""
    p = Path(_expand_with_home(value, home))
    if not p.is_absolute():
        p = home / p
    cur, tail = p, []
    while not (cur.exists() or os.path.lexists(cur)) and cur.parent != cur:
        tail.append(cur.name)
        cur = cur.parent
    base = _canonical_with_links(cur)
    full = os.path.join(base, *reversed(tail)) if tail else base
    return os.path.normcase(os.path.normpath(full))


def _opencode_effective_dirs(account: Any, home: Path) -> set[str]:
    """Hesabın OpenCode'un gerçekten kullanacağı dört dizini: config (OPENCODE_CONFIG_DIR ya da
    <XDG_CONFIG_HOME>/opencode), <XDG_DATA_HOME>/opencode, <XDG_STATE_HOME>/opencode, <XDG_CACHE_HOME>/opencode."""
    env = {str(k).upper(): str(v) for k, v in (getattr(account, "env", None) or {}).items() if v}

    def xdg_root(var: str) -> Path:
        raw = env.get(var)
        if raw:
            p = Path(_expand_with_home(raw, home))
            return p if p.is_absolute() else home / p
        return (home if home.is_absolute() else home.resolve()).joinpath(*_OPENCODE_XDG_DEFAULTS[var])

    out: set[str] = set()
    cfg_dir = env.get("OPENCODE_CONFIG_DIR")
    if cfg_dir:
        p = Path(_expand_with_home(cfg_dir, home))
        if not p.is_absolute():
            p = home / p
        out.add(_resolve_dir_key(p, home))
    else:
        out.add(_resolve_dir_key(xdg_root("XDG_CONFIG_HOME") / "opencode", home))
    for var in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        out.add(_resolve_dir_key(xdg_root(var) / "opencode", home))
    return out


def _check_opencode_dirs_unique(accounts: tuple[Any, ...], new_id: str, *, home: Path | None = None) -> None:
    """Aynı OpenCode yapılandırma/veri dizini iki hesaba verilmez (kimlik ve oturumlar karışır).
    Dört XDG değişkeni birlikte, anahtar büyük/küçük harf duyarsız, junction/symlink çözülmüş yolla ve ana hesabın
    varsayılan yolları (~/.config, ~/.local/share, ~/.local/state, ~/.cache) dahil karşılaştırılır."""
    del new_id  # tüm OpenCode hesapları çift çift denetlenir (elle eklenen çakışmalar da yakalanır)
    home_dir = _home_dir(home)
    ocs = [a for a in accounts if getattr(a, "tool", None) == "opencode"]
    for i, a in enumerate(ocs):
        ka = _opencode_effective_dirs(a, home_dir)
        for b in ocs[i + 1:]:
            if ka & _opencode_effective_dirs(b, home_dir):
                raise ValueError("Bu OpenCode dizini başka bir hesapta kullanılıyor")


def login_state(acc: Any, *, environ: Any = None, home: Path | None = None) -> bool | None:
    """Giriş durumu yalnız dosya VARLIĞINDAN çıkarılır; içerik okunmaz, loglanmaz, aktarılmaz.

    Claude: `.credentials.json` yoksa None (kimlik işletim sistemi kasasında da olabilir, kesin değil).
    Codex: `auth.json` yoksa False. Antigravity: ortamsızsa None, ek hesapta token dosyası varlığı.
    P26: ortamsız hesap daima ev dizinine bakar (terminali de daemon ortamındaki CLAUDE_CONFIG_DIR / CODEX_HOME
    temizlenerek açılır); `environ` yalnız geriye uyumluluk için kabul edilir, kullanılmaz.
    """
    del environ
    from .account_info import claude_config_dir, codex_home

    if acc.tool == "claude":
        return True if (claude_config_dir(acc, home) / ".credentials.json").exists() else None
    if acc.tool == "codex":
        return (codex_home(acc, home) / "auth.json").exists()
    if acc.tool == "agy":
        # Ana (ortamsız) hesabın girişi Windows kasasında: dosya aranmaz, bilinmiyor. Ek hesapta token dosyası
        # `<USERPROFILE>\.gemini\antigravity-cli\antigravity-oauth-token-unified` (yalnız varlık).
        up = (getattr(acc, "env", None) or {}).get("USERPROFILE")
        if not up:
            return None
        return (Path(up) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified").exists()
    if acc.tool == "opencode":
        # Kimlik opencode veri dizinindeki SQLite'ta (opencode.db) tutulur; güvenilir dosya göstergesi yok.
        # Yanlış "Girişli/Giriş yok" rozeti yerine daima bilinmiyor (None) döner.
        return None
    return None


# --- P26: otomatik hesap geçişi ayarı ([account_switch] bölümü, kilitli yazım) ---

_SWITCH_HEADER_RE = re.compile(r"^\s*\[\s*account_switch(\s*\.[^\]]*)?\s*\]\s*(#.*)?$")


def switch_block(auto: bool, threshold_pct: int, caps: dict[str, int]) -> str:
    out = ["[account_switch]", f"auto = {'true' if auto else 'false'}", f"threshold_pct = {int(threshold_pct)}"]
    if caps:
        out.append("[account_switch.caps]")
        out += [f'"{_toml_escape(k)}" = {int(v)}' for k, v in sorted(caps.items())]
    return "\n".join(out)


def set_switch(root: Path, auto: bool, threshold_pct: int, caps: dict[str, int]) -> tuple[Any, Any]:
    """`[account_switch]` (ve `.caps`) bölümünü kilit içinde yeniden yazar; hesap blokları olduğu gibi kalır.

    Bilinmeyen hesap kimliğine tavan yazılmaz. Dönen: (hesaplar, AccountSwitchConfig).
    """
    from . import config as cfgmod

    if not 1 <= int(threshold_pct) <= 100:
        raise ValueError("eşik 1-100 arası olmalı")
    with _locked(root):
        text, _ = _read_local(root)
        known = {a.id for a in validate_text(root, text)}
        caps = {k: int(v) for k, v in caps.items() if k in known}
        if any(not 1 <= v <= 100 for v in caps.values()):
            raise ValueError("hesap tavanı 1-100 arası olmalı")
        lines = _split_lines(text)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        kept: list[str] = []
        notes: list[str] = []  # bölümün sonundaki yorum/boş satırlar sonraki bölüme (kullanıcıya) aittir: silinmez
        skipping = False
        for ln in lines:
            if _HEADER_RE.match(ln):
                skipping = bool(_SWITCH_HEADER_RE.match(ln))
                if not skipping:
                    kept += notes
                notes = []
            if not skipping:
                kept.append(ln)
            elif _SKIP_RE.match(ln):
                notes.append(ln)
            else:
                notes = []
        kept += notes
        while kept and not kept[-1].strip():
            kept.pop()
        if not kept:
            kept = [LOCAL_TOML_HEADER]
        new_text = "".join(kept) + "\n" + switch_block(auto, threshold_pct, caps) + "\n"
        accounts = validate_text(root, new_text)
        parsed = cfgmod.parse_account_switch(tomllib.loads(new_text).get("account_switch"))
        if _load_blocks_text_ids(text) != _load_blocks_text_ids(new_text):
            raise ValueError(_MANUAL_MSG)
        write_local_toml(root, new_text)
        LOG.info("hesap geçiş ayarı kaydedildi: auto=%s eşik=%s", bool(auto), int(threshold_pct))
        return accounts, parsed


def _load_blocks_text_ids(text: str) -> list[str]:
    try:
        raw = tomllib.loads(text).get("accounts") or []
    except tomllib.TOMLDecodeError:
        return []
    return [str(a.get("id", "")) for a in raw if isinstance(a, dict)]


# --- W1-D: kullanıcının kendi LLM API anahtarı (tool="api") ---

_BUDGET_LINE_RE = re.compile(r"^\s*budget_usd\s*=")


def api_block(acc_id: str, label: str, order: int, provider: str, base_url: str, budget: float | None) -> str:
    out = ["[[accounts]]", f'id = "{_toml_escape(acc_id)}"', f'label = "{_toml_escape(label)}"', 'tool = "api"',
           f"order = {order}", f'provider = "{provider}"']
    if base_url:
        out.append(f'base_url = "{_toml_escape(base_url)}"')
    if budget is not None:
        out.append(f"budget_usd = {budget!r}")
    return "\n".join(out)


def add_api_account(root: Path, provider: str, label: str | None, base_url: str | None, budget: float | None,
                    raw_key: str) -> tuple[str, tuple[Any, ...], list[str]]:
    """API hesabı ekler: anahtar YALNIZ Credential Manager'a (toml'a asla), meta (sağlayıcı, adres, bütçe) toml'a.
    Kasa yazılamazsa hiçbir şey eklenmez; toml yazılamazsa kasadaki kayıt geri silinir. Dönen: (kimlik, hesaplar, uyarılar)."""
    from . import api_accounts, credstore

    prov, base, warns = api_accounts.validate_new(provider, base_url, budget)
    lbl = clean_label(label) or api_accounts.PROVIDERS[prov].label
    with _locked(root):
        text, _ = _read_local(root)
        current = validate_text(root, text)
        _check_label_free(lbl, "api", [{"id": a.id, "tool": a.tool, "label": a.label} for a in current])
        ids = {a.id for a in current}
        n = 1
        while f"api{n}" in ids:
            n += 1
        acc_id = f"api{n}"
        order = max([a.order for a in current if a.tool == "api"] + [0]) + 1
        try:
            credstore.save_key(acc_id, raw_key)  # önce kasa: yazılamazsa hesap hiç oluşmaz
        except credstore.CredStoreError as exc:
            raise ValueError(f"anahtar kaydedilemedi, hesap eklenmedi: {exc}") from None
        try:
            new_text = append_local_toml(root, [api_block(acc_id, lbl, order, prov, base, budget)])
            accounts = validate_text(root, new_text)
            write_local_toml(root, new_text)
        except Exception:
            try:
                credstore.delete_key(acc_id)
            except credstore.CredStoreError:
                pass
            raise
        LOG.info("API hesabı eklendi: %s (%s)", acc_id, prov)
        return acc_id, accounts, warns


def set_api_budget(root: Path, acc_id: str, budget: float | None) -> tuple[Any, ...]:
    """`budget_usd` satırını yazar/kaldırır (boş = uyarısız)."""
    if budget is not None and not 0 < budget <= 1_000_000:
        raise ValueError("bütçe 0'dan büyük olmalı")
    with _locked(root):
        lines, blocks, parsed = _load_blocks(root)
        b = _find(root, blocks, parsed, acc_id)
        if b.data.get("tool") != "api":
            raise ValueError("bütçe yalnız API hesabına tanımlanır")
        idx = next((i for i in range(b.start + 1, b.body_end) if _BUDGET_LINE_RE.match(lines[i])), None)
        if idx is not None:
            del lines[idx]
        if budget is not None:
            lines.insert(b.start + 1, f"budget_usd = {float(budget)!r}\n")
        text = "".join(lines)
        accounts = validate_text(root, text)
        got = next((a.budget_usd for a in accounts if a.id == acc_id), None)
        if got != (None if budget is None else float(budget)):
            raise ValueError(_MANUAL_MSG)
        write_local_toml(root, text)
        return accounts
