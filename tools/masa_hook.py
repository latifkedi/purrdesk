"""Masa için Claude Code hook köprüsü ve kurulum yardımcısı (P11).

Köprü kipi (argümansız): stdin'den gelen hook JSON yükünü `data/runtime/daemon.json` içindeki
port ve token ile `http://127.0.0.1:<port>/hook/claude` ucuna 80 ms zaman aşımıyla POST eder.
Daemon kapalıysa ya da hata olursa sessizce geçer, her durumda `{}` yazar ve 0 ile çıkar;
Claude Code akışı asla durmaz ve izin/tur kararı etkilenmez.

Kurulum kipi (yalnız kullanıcı onayıyla elle çalıştırılır):
  python tools/masa_hook.py --install [--settings YOL]
  python tools/masa_hook.py --uninstall [--settings YOL]

Antigravity (P28): `masa_hook.py agy <Olay>` yükü `/hook/antigravity` ucuna gönderir (agy yükte olay adını
taşımaz; köprü `_masa_event` ekler). `~/.gemini/config/hooks.json` kurulumu (diğer girdiler korunur):
  python tools/masa_hook.py --install-agy [--hooks YOL]
  python tools/masa_hook.py --uninstall-agy [--hooks YOL]
"""

import argparse
import contextlib
import http.client
import json
import os
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
DEFAULT_PORT = 8770
HOOK_PATH = "/hook/claude"
MAX_BYTES = 64 * 1024
READ_CAP = 4 * 1024 * 1024  # bundan büyük yük ayrıştırılmadan düşer
# Kırpılmış yükte tutulan üst veri alanları (içerik/yol alanları atılır)
META_KEYS = ("session_id", "hook_event_name", "notification_type", "tool_name", "tool_use_id",
             "agent_id", "agent_type", "source", "reason", "trigger", "error_type", "error", "cwd")
MARKER = "masa_hook.py"
AGY_PATH = "/hook/antigravity"
AGY_KEY = "masa"  # hooks.json'daki Masa grubunun adı (vault-graf gibi diğer gruplar dokunulmaz)
AGY_EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop")
# agy yükünden tutulan üst veri (lastUserInput, toolArgs, toolOutput gibi içerik alanları atılır)
AGY_META = ("conversationId", "cascadeId", "trajectoryId", "sessionId", "toolName", "invocationNum",
            "toolResultIsError", "stopReason", "terminationReason", "cwd")

HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "PermissionRequest", "Notification", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
    "PreCompact", "PostCompact", "SessionEnd",
)


def _resolve_daemon_json(root: Path | None = None) -> Path:
    if env_path := os.environ.get("MASA_DAEMON_JSON"):
        return Path(env_path)
    base_root = root or ROOT
    paths_cfg: dict = {}
    for name in ("masa.toml", "masa.local.toml"):
        cfg_file = base_root / name
        if cfg_file.is_file():
            with contextlib.suppress(OSError, tomllib.TOMLDecodeError):
                parsed = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(parsed.get("paths"), dict):
                    paths_cfg.update(parsed["paths"])
    raw_dir = paths_cfg.get("data_dir")
    data_dir = raw_dir.strip() if isinstance(raw_dir, str) and raw_dir.strip() else "data"
    return (base_root / data_dir).resolve() / "runtime" / "daemon.json"


DEFAULT_DAEMON_JSON = _resolve_daemon_json()


def _venv_python(root: Path | None = None) -> str:
    """Hook komutunun yorumlayıcısı. Windows'ta pencere açmamak için pythonw.exe; yoksa python.exe'ye düşer."""
    base_root = root or ROOT
    for cand in (base_root / ".venv" / "Scripts" / "pythonw.exe", base_root / ".venv" / "Scripts" / "python.exe",
                 base_root / ".venv" / "bin" / "python"):
        if cand.is_file():
            return str(cand.resolve())
    return "python"


def _py_cmd(py: str) -> str:
    return py if py == "python" else f'"{py}"'


def daemon_lock_held(lock: Path) -> bool:
    """Bu kurulumun daemon'u yaşıyor mu: `daemon.lock`'un ilk baytı başka tanıtıcıda kilitli mi? Kilit alınabiliyorsa
    hemen bırakılır ve False (daemon.json bayattır). Aynı yoklama: daemon runtime.instance_lock_held, kabuk daemon.rs."""
    try:
        fh = open(lock, "rb")
    except OSError:
        return False
    try:
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def _load_daemon_info(daemon_json: Path | None = None) -> tuple[int, str]:
    """Her çağrıda daemon.json TAZE okunur ve token için tek doğru kaynaktır (P27).

    Eskiden MASA_TOKEN ortam değişkeni dosyanın önüne geçiyordu: ortamda kalan eski token daemon yeniden başlayınca
    her hook'u 401'e düşürürdü. Artık MASA_TOKEN yalnız dosya yok/okunamıyorken yedektir.
    """
    path = daemon_json or _resolve_daemon_json()
    port, token, known = DEFAULT_PORT, "", False
    with contextlib.suppress(OSError, ValueError, TypeError):
        info = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(info, dict):
            if not daemon_lock_held(path.parent / "daemon.lock"):
                return port, ""  # kilit boş: daemon ölmüş, kayıt bayat (portu başkası almış olabilir); istek yok
            if isinstance(info.get("port"), int):
                port, known = info["port"], True
            if isinstance(info.get("token"), str):
                token = info["token"]
    if not token:
        token = os.environ.get("MASA_TOKEN", "")
    if url := os.environ.get("MASA_HOOK_URL"):
        with contextlib.suppress(ValueError):
            parsed = urlparse(url)
            if parsed.port:
                port, known = parsed.port, True
    # Port kullanıcı başına: gerçek port bilinmiyorsa token eski sabit porta gönderilmez (orada aynı PC'deki başka
    # kullanıcının daemon'u olabilir). Boş token = istek yok.
    return port, token if known else ""


def _slim(body: bytes) -> bytes:
    """64 KiB'ı aşan yükte yalnız üst veri alanlarını tutar; ayrıştırılamazsa boş döner (olay düşer)."""
    if len(body) > READ_CAP:
        return b""
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        return b""
    if not isinstance(data, dict):
        return b""
    slim = {k: v for k, v in data.items() if k in META_KEYS and isinstance(v, (str, int)) and len(str(v)) <= 1024}
    if isinstance(err := data.get("error"), dict) and isinstance(err.get("type"), str):
        slim["error"] = {"type": err["type"][:1024]}  # ileti metni (içerik olabilir) atılır
    return json.dumps(slim, ensure_ascii=False).encode("utf-8")


def _slim_agy(body: bytes, event: str) -> bytes:
    """agy yükünü her zaman kırpar (içerik hiç gönderilmez); olay adını ve ilk çalışma klasörünü ekler."""
    if len(body) > READ_CAP:
        return b""
    try:
        data = json.loads(body.decode("utf-8")) if body.strip() else {}
    except ValueError:
        return b""
    if not isinstance(data, dict):
        return b""
    slim = {k: v for k, v in data.items()
            if k in AGY_META and isinstance(v, (str, int, bool)) and len(str(v)) <= 1024}
    ws = data.get("workspacePaths")
    if isinstance(ws, list) and ws and isinstance(ws[0], str) and len(ws[0]) <= 1024:
        slim["workspacePaths"] = [ws[0]]
    slim["_masa_event"] = event
    return json.dumps(slim, ensure_ascii=False).encode("utf-8")


def send_hook(stdin=None, *, port: int | None = None, token: str | None = None,
              timeout: float = 0.08, daemon_json: Path | None = None,
              env: dict[str, str] | None = None, agy_event: str | None = None) -> None:
    try:
        src = stdin if stdin is not None else (sys.stdin or open(0, "rb", closefd=False))  # pythonw: sys.stdin None olabilir
        raw = getattr(src, "buffer", src).read(READ_CAP + 1)  # bayt olarak oku (çok baytlı karakter sayımı yanıltmasın)
        body = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
        path = HOOK_PATH
        if agy_event is not None:
            body, path = _slim_agy(body, agy_event), AGY_PATH
        elif body.strip():
            body = _slim(body)
        if body.strip() and len(body) <= MAX_BYTES:
            d_port, d_tok = _load_daemon_info(daemon_json)
            target_port = port if port is not None else d_port
            target_tok = token if token is not None else d_tok
            environ = env if env is not None else os.environ
            # token yoksa (daemon kapalı / daemon.json yok) gönderilmez: boş token daemon günlüğünde 'token geçersiz'
            # reddi üretiyordu
            if target_tok and _post(target_port, target_tok, body, environ, timeout, path) == 401 and token is None:
                # okuma ile gönderme arasında daemon yeniden başladıysa dosyada yeni token vardır: bir kez yeniden dene
                n_port, n_tok = _load_daemon_info(daemon_json)
                if n_tok and n_tok != target_tok:
                    _post(port if port is not None else n_port, n_tok, body, environ, timeout, path)
    except BaseException:  # noqa: BLE001 - hook asla Claude'u durdurmamalı
        pass
    if sys.stdout is not None:  # pythonw'de sys.stdout None olabilir; yazılabilirse "{}" çıkar
        with contextlib.suppress(OSError, ValueError):
            sys.stdout.write("{}")
            sys.stdout.flush()


def _post(port: int, tok: str, body: bytes, environ, timeout: float, path: str = HOOK_PATH) -> int:
    headers = {"Content-Type": "application/json", "X-Masa-Token": tok}
    for env_key, hdr_key in (
        ("MASA_TERMINAL_ID", "X-Masa-Terminal-Id"),
        ("MASA_LAUNCH_ID", "X-Masa-Launch-Id"),
        ("MASA_PROJECT_ID", "X-Masa-Project-Id"),
        ("MASA_ROUTINE", "X-Masa-Routine"),
    ):
        if val := environ.get(env_key):
            headers[hdr_key] = val
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("POST", path, body, headers)
        resp = conn.getresponse()
        resp.read()
        return resp.status
    finally:
        conn.close()


def _is_masa_group(group: object) -> bool:
    if not isinstance(group, dict):
        return False
    hooks = group.get("hooks")
    return isinstance(hooks, list) and any(
        isinstance(h, dict) and MARKER in str(h.get("command", "")) for h in hooks
    )


def _load_settings(settings_path: Path) -> dict:
    text = settings_path.read_text(encoding="utf-8-sig")  # Windows araçlarının BOM'u bozuk JSON sayılmasın
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("settings.json bir JSON nesnesi değil")
    return data


def _atomic_write(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _backup(settings_path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = settings_path.with_name(f"{settings_path.name}.masa.{stamp}.bak")
    n = 1
    while backup.exists():  # var olan yedek asla ezilmez
        backup = settings_path.with_name(f"{settings_path.name}.masa.{stamp}-{n}.bak")
        n += 1
    backup.write_bytes(settings_path.read_bytes())
    return backup


def install_hooks(settings_path: Path, script_path: Path | None = None, *, root: Path | None = None) -> Path | None:
    """settings.json yedeğini alır, mevcut kayıtlara dokunmadan yalnız Masa hook'larını ekler.

    Bozuk settings.json'da (ValueError) hiçbir şey yazılmaz.
    """
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = _load_settings(settings_path) if settings_path.exists() else {}
    hooks_root = data.setdefault("hooks", {})
    target = str((script_path or Path(__file__)).resolve())
    cmd = f'{_py_cmd(_venv_python(root))} "{target}"'
    entry = {"hooks": [{"type": "command", "command": cmd, "async": True, "timeout": 2}]}
    changed = False
    for ev in HOOK_EVENTS:
        lst = hooks_root.setdefault(ev, [])
        if not any(_is_masa_group(g) for g in lst):
            lst.append(dict(entry))
            changed = True
        else:  # eski kayıt (python.exe vb.) yenilenir; gruptaki başka araçların hook'larına dokunulmaz
            for g in lst:
                if _is_masa_group(g):
                    for h in g["hooks"]:
                        if isinstance(h, dict) and MARKER in str(h.get("command", "")) and h.get("command") != cmd:
                            h["command"] = cmd
                            changed = True
    backup = _backup(settings_path) if settings_path.exists() else None
    if changed or backup is None:
        _atomic_write(settings_path, data)
    return backup


def uninstall_hooks(settings_path: Path) -> bool:
    """settings.json içinden yalnız Masa'nın hook girdilerini kaldırır; gruptaki diğer hook'lar kalır."""
    if not settings_path.exists():
        return False
    data = _load_settings(settings_path)
    hooks_root = data.get("hooks")
    if not isinstance(hooks_root, dict):
        return False
    changed = False
    for ev in list(hooks_root):
        lst = hooks_root.get(ev)
        if not isinstance(lst, list):
            continue
        kept: list = []
        for g in lst:
            if _is_masa_group(g):
                rest = [h for h in g["hooks"] if not (isinstance(h, dict) and MARKER in str(h.get("command", "")))]
                changed = True
                if rest:
                    kept.append({**g, "hooks": rest})
            else:
                kept.append(g)
        if kept:
            hooks_root[ev] = kept
        elif ev in hooks_root and len(kept) != len(lst):
            del hooks_root[ev]
    if changed:
        _backup(settings_path)
        _atomic_write(settings_path, data)
    return changed


def install_agy_hooks(hooks_path: Path, script_path: Path | None = None, *, root: Path | None = None) -> Path | None:
    """hooks.json'a yalnız "masa" grubunu ekler/yeniler; diğer gruplar (vault-graf) aynen kalır.

    Bozuk/kilitli dosyada (ValueError/OSError) hiçbir şey yazılmaz. Var olan dosyanın yedeği alınır.
    """
    hooks_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = _load_settings(hooks_path) if hooks_path.exists() else {}
    target = str((script_path or Path(__file__)).resolve())
    py_cmd = _py_cmd(_venv_python(root))
    group = {ev: [{"type": "command", "command": f'{py_cmd} "{target}" agy {ev}', "timeout": 2}]
             for ev in AGY_EVENTS}
    if data.get(AGY_KEY) == group:
        return None
    backup = _backup(hooks_path) if hooks_path.exists() else None
    data[AGY_KEY] = group
    _atomic_write(hooks_path, data)
    return backup


def uninstall_agy_hooks(hooks_path: Path) -> bool:
    """hooks.json'dan yalnız "masa" grubunu kaldırır."""
    if not hooks_path.exists():
        return False
    data = _load_settings(hooks_path)
    if AGY_KEY not in data:
        return False
    _backup(hooks_path)
    del data[AGY_KEY]
    _atomic_write(hooks_path, data)
    return True


def main(argv: list[str] | None = None, *, stdin=None, port: int | None = None,
         token: str | None = None, timeout: float = 0.08, daemon_json: Path | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        send_hook(stdin, port=port, token=token, timeout=timeout, daemon_json=daemon_json)
        return 0
    if args[0] == "agy":
        ev = args[1] if len(args) > 1 and args[1].isalnum() and len(args[1]) <= 64 else "unknown"
        send_hook(stdin, port=port, token=token, timeout=timeout, daemon_json=daemon_json, agy_event=ev)
        return 0
    ap = argparse.ArgumentParser(description="Masa Claude Code hook köprüsü")
    ap.add_argument("--install", action="store_true", help="Hook kayıtlarını settings.json'a ekle")
    ap.add_argument("--uninstall", action="store_true", help="Yalnız Masa hook kayıtlarını kaldır")
    ap.add_argument("--settings", type=Path, default=Path.home() / ".claude" / "settings.json")
    ap.add_argument("--install-agy", action="store_true", help="Antigravity hooks.json'a Masa grubunu ekle")
    ap.add_argument("--uninstall-agy", action="store_true", help="Antigravity hooks.json'dan Masa grubunu kaldır")
    ap.add_argument("--hooks", type=Path, default=Path.home() / ".gemini" / "config" / "hooks.json")
    parsed = ap.parse_args(args)
    if parsed.install_agy or parsed.uninstall_agy:
        try:
            if parsed.install_agy:
                install_agy_hooks(parsed.hooks)
            else:
                uninstall_agy_hooks(parsed.hooks)
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"hooks.json işlenemedi, hiçbir şey yazılmadı: {exc}\n")
            return 1
    elif parsed.install or parsed.uninstall:
        try:
            if parsed.install:
                install_hooks(parsed.settings)
            else:
                uninstall_hooks(parsed.settings)
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"settings.json işlenemedi, hiçbir şey yazılmadı: {exc}\n")
            return 1
    else:
        send_hook(stdin, port=port, token=token, timeout=timeout, daemon_json=daemon_json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
