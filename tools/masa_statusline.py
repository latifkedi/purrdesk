"""Masa durum satırı sarmalayıcısı: kota toplayıcının Claude tarafı (P33).

Claude Code durum satırı betiğinin stdin'ine oturum JSON'u verir; içindeki `rate_limits` alanı (5 saatlik ve 7 günlük
yüzde + sıfırlanma) abonelik kotasının resmi kaynağıdır. Bu sarmalayıcı

  1. stdin'i okur ve mevcut durum satırı komutunu (OMC HUD, limit_satiri.py ...) AYNI girdiyle çalıştırır;
     onun stdout'unu ve çıkış kodunu aynen geçirir (arayüzde hiçbir fark olmaz),
  2. aynı anda (ayrı iş parçacığı, 80 ms zaman aşımı) yalnız `rate_limits` + CLAUDE_CONFIG_DIR bilgisini
     `POST /hook/quota` ile Masa daemon'una yollar. Daemon kapalıysa, token yoksa, hata olursa sessiz geçer.

Kurulum (yalnız kullanıcı onayıyla elle; yedek alınır, settings.json'un başka anahtarlarına dokunulmaz, symlink ise
hedef dosya değişir):
  python tools/masa_statusline.py --install   [--settings YOL] [--force]
  python tools/masa_statusline.py --uninstall [--settings YOL]
Her ayar klasörü (CLAUDE_CONFIG_DIR) ve her proje `.claude/settings.json` için ayrı: proje düzeyi `statusLine`
kullanıcı düzeyini ezer. Özgün komut, sarmalayıcı komutuna base64 olarak gömülür (tırnak/kaçış sorunu yok);
`--uninstall` onu geri yazar.
"""

import base64
import binascii
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

# Hızlı yol (her durum satırı yenilemesinde çalışır): yalnız hafif standart kütüphane. masa_hook/argparse/tomllib
# yalnızca kurulum komutlarında yüklenir (Windows'ta her ek import ~10-50 ms).
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent

MARKER = "masa_statusline.py"
QUOTA_PATH = "/hook/quota"
READ_CAP = 1024 * 1024
INNER_TIMEOUT_S = 20.0
POST_TIMEOUT_S = 0.08
JOIN_S = 0.2
INNER_ARG = "--inner-b64"
DAEMON_ARG = "--daemon-json"
DEFAULT_PORT = 8770
WINDOWS = ("five_hour", "seven_day")
# bash'e özgü sözdizimi: Windows'ta iç komut cmd.exe ile çalışır; bunlar orada aynı anlama gelmez
BASH_ONLY = ("$", "'", "`", "~")


def build_payload(raw: bytes, environ=None) -> bytes | None:
    """stdin'den yalnız `rate_limits` pencerelerini (sayı alanları) ve hesap ipuçlarını süzer; yoksa None."""
    env = environ if environ is not None else os.environ
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    rl = data.get("rate_limits") if isinstance(data, dict) else None
    if not isinstance(rl, dict):
        return None
    slim: dict = {}
    for key in WINDOWS:
        block = rl.get(key)
        if isinstance(block, dict):
            slim[key] = {k: block[k] for k in ("used_percentage", "resets_at")
                         if isinstance(block.get(k), (int, float)) and not isinstance(block.get(k), bool)}
    if not any(slim.values()):
        return None
    cfg_dir = env.get("CLAUDE_CONFIG_DIR") or str(Path(env.get("USERPROFILE") or Path.home()) / ".claude")
    out = {"rate_limits": slim, "config_dir": cfg_dir}
    if acc := env.get("MASA_ACCOUNT_ID"):
        out["account_id"] = acc
    return json.dumps(out, ensure_ascii=False).encode("utf-8")


def _lock_held(lock: Path) -> bool:
    """daemon.lock'un ilk baytı canlı daemon'da kilitli mi? (masa_hook.daemon_lock_held ile aynı; hızlı yolda
    masa_hook yüklenmez.) Kilit alınabiliyorsa bırakılır ve False: daemon ölmüş, daemon.json bayattır."""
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


def _daemon_info(path: Path) -> tuple[int, str]:
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(info.get("port"), int):
            return DEFAULT_PORT, ""  # gerçek (kullanıcı başına) port yok: token sabit porta gönderilmez
        if not _lock_held(path.parent / "daemon.lock"):
            return DEFAULT_PORT, ""  # kilit boş: kayıt bayat, eski portu başkası almış olabilir; istek yok
        return info["port"], info["token"] if isinstance(info.get("token"), str) else ""
    except (OSError, ValueError, AttributeError, TypeError):
        return DEFAULT_PORT, ""


def _post_raw(port: int, token: str, body: bytes, timeout: float) -> int:
    """Ham HTTP/1.1 POST (http.client'ın ağır import'u yok). Dönüş: durum kodu; okunamazsa 0."""
    import socket

    head = (f"POST {QUOTA_PATH} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nX-Masa-Token: {token}\r\nConnection: close\r\n\r\n").encode("ascii")
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.sendall(head + body)
        reply = sock.recv(32)
    return int(reply[9:12]) if reply[:5] == b"HTTP/" and reply[9:12].isdigit() else 0


def post_quota(body: bytes, *, port: int | None = None, token: str | None = None, timeout: float = POST_TIMEOUT_S,
               daemon_json: Path | None = None) -> None:
    """Sessiz: her hata yutulur. Token yoksa (daemon kapalı) hiç bağlanılmaz."""
    try:
        path = daemon_json or Path(os.environ.get("MASA_DAEMON_JSON") or ROOT / "data" / "runtime" / "daemon.json")
        d_port, d_tok = _daemon_info(path)
        port = port if port is not None else d_port
        tok = token if token is not None else d_tok
        if not tok or any(c in tok for c in ("\r", "\n")):
            return
        if _post_raw(port, tok, body, timeout) == 401 and token is None:
            n_port, n_tok = _daemon_info(path)  # daemon yeniden başladıysa dosyada yeni token vardır
            if n_tok and n_tok != tok and not any(c in n_tok for c in ("\r", "\n")):
                _post_raw(n_port, n_tok, body, timeout)
    except BaseException:  # noqa: BLE001 - durum satırı asla bozulmaz
        pass


def encode_inner(command: str | None) -> str:
    return base64.urlsafe_b64encode(command.encode("utf-8")).decode("ascii").rstrip("=") if command else ""


def decode_inner(value: str | None) -> str | None:
    if not value:
        return None
    try:
        text = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return text or None


def run_inner(command: str, raw: bytes) -> tuple[int, bytes]:
    """İç komutu kabukla, aynı stdin baytlarıyla çalıştırır; (çıkış kodu, stdout baytları). stderr devralınır."""
    try:
        res = subprocess.run(command, shell=True, input=raw, stdout=subprocess.PIPE, timeout=INNER_TIMEOUT_S,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        sys.stderr.write("masa_statusline: iç komut zaman aşımına uğradı\n")
        return 124, b""
    except OSError as exc:
        sys.stderr.write(f"masa_statusline: iç komut başlatılamadı: {exc}\n")
        return 127, b""
    return res.returncode, res.stdout


def wrap(inner: str | None, *, stdin=None, stdout=None, daemon_json: Path | None = None,
         port: int | None = None, token: str | None = None, environ=None) -> int:
    src = stdin if stdin is not None else sys.stdin.buffer
    raw = src.read(READ_CAP + 1)
    out = stdout if stdout is not None else sys.stdout.buffer
    body = build_payload(raw, environ) if len(raw) <= READ_CAP else None
    sender = None
    if body is not None:
        sender = threading.Thread(target=post_quota, args=(body,), daemon=True, kwargs={
            "port": port, "token": token, "daemon_json": daemon_json})
        sender.start()  # iç komutla eşzamanlı: ek gecikme yalnız bu betiğin açılışı
    code, text = run_inner(inner, raw) if inner else (0, b"")
    if text:
        out.write(text)
        out.flush()
    if sender is not None:
        sender.join(JOIN_S)
    return code


# --- kurulum ---

def _real(settings: Path) -> Path:
    return Path(os.path.realpath(settings))  # symlink ise değişiklik hedefe yazılır, bağlantı bozulmaz


def _mh():
    sys.path.insert(0, str(TOOLS))
    import masa_hook

    return masa_hook


def _fast_python(root: Path) -> str:
    """Venv'in TEMEL yorumlayıcısı (venv python.exe iki süreç başlatır: ~60 ms fazla); yoksa venv, yoksa 'python'."""
    cfg = root / ".venv" / "pyvenv.cfg"
    try:
        lines = cfg.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        key, _, val = line.partition("=")
        if key.strip() == "home":
            for name in ("python.exe", "python3", "python"):
                cand = Path(val.strip()) / name
                if cand.is_file():
                    return str(cand)
    return _mh()._venv_python(root)


def wrapped_command(inner: str | None, *, root: Path | None = None, script: Path | None = None,
                    daemon_json: Path | None = None) -> str:
    base = root or ROOT
    py = _fast_python(base)
    py_cmd = "python" if py == "python" else f'"{Path(py).as_posix()}" -S -I'
    target = (script or Path(__file__)).resolve().as_posix()
    dj = daemon_json or _mh()._resolve_daemon_json(base)
    cmd = f'{py_cmd} "{target}" "{DAEMON_ARG}={Path(dj).as_posix()}"'
    return f"{cmd} {INNER_ARG}={encode_inner(inner)}" if inner else cmd


def inner_of(command: str) -> str | None:
    """Sarmalayıcı komutundan özgün komutu çıkarır (yoksa None)."""
    for part in command.split():
        if part.startswith(INNER_ARG + "="):
            return decode_inner(part.split("=", 1)[1])
    return None


def install(settings: Path, *, root: Path | None = None, script: Path | None = None,
            force: bool = False) -> Path | None | bool:
    """statusLine komutunu sarar. Zaten sarılıysa False; aksi halde yedek yolu (dosya yoksa None) döner.

    Bozuk settings.json, komut olmayan statusLine ya da bash'e özgü iç komut (--force yoksa) → ValueError, yazılmaz.
    """
    path = _real(settings)
    data: dict = _mh()._load_settings(path) if path.exists() else {}
    sl = data.get("statusLine")
    inner: str | None = None
    if sl is not None:
        if not isinstance(sl, dict) or sl.get("type") != "command" or not isinstance(sl.get("command"), str):
            raise ValueError("statusLine bir 'command' girdisi değil; elle bakın")
        inner = sl["command"]
        if MARKER in inner:
            return False
        if os.name == "nt" and not force and any(ch in inner for ch in BASH_ONLY):
            raise ValueError("iç komut bash sözdizimi içeriyor ($ ' ` ~); Windows'ta cmd.exe ile çalışır. "
                             "Sorun yoksa --force")
    entry = dict(sl) if isinstance(sl, dict) else {"type": "command"}
    entry["command"] = wrapped_command(inner, root=root, script=script)
    data["statusLine"] = entry
    backup = _mh()._backup(path) if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    _mh()._atomic_write(path, data)
    return backup


def uninstall(settings: Path) -> bool:
    """Sarmalayıcıyı kaldırıp özgün komutu geri yazar (özgün yoksa statusLine anahtarı silinir)."""
    path = _real(settings)
    if not path.exists():
        return False
    data = _mh()._load_settings(path)
    sl = data.get("statusLine")
    if not isinstance(sl, dict) or MARKER not in str(sl.get("command", "")):
        return False
    inner = inner_of(sl["command"])
    if inner is None and INNER_ARG in sl["command"]:
        raise ValueError("gömülü özgün komut çözülemedi; statusLine elle onarılmalı (dosya değiştirilmedi)")
    _mh()._backup(path)
    if inner:
        data["statusLine"] = {**sl, "command": inner}
    else:
        del data["statusLine"]
    _mh()._atomic_write(path, data)
    return True


def _opt(args: list[str], name: str) -> str:
    """`--ad=değer` biçimindeki seçenek (kabuk tırnakları argv'ye girmeden önce kalkmıştır)."""
    return next((a.split("=", 1)[1] for a in args if a.startswith(name + "=")), "")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not any(a in ("--install", "--uninstall", "--help", "-h") for a in args):  # hızlı yol: argparse yok
        dj = _opt(args, DAEMON_ARG)
        return wrap(decode_inner(_opt(args, INNER_ARG)), daemon_json=Path(dj) if dj else None)
    import argparse

    ap = argparse.ArgumentParser(description="Masa durum satırı sarmalayıcısı (kota toplayıcı)")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--force", action="store_true", help="iç komutta bash sözdizimi olsa da sar")
    ap.add_argument("--settings", type=Path, default=Path.home() / ".claude" / "settings.json")
    parsed = ap.parse_args(args)
    try:
        if parsed.install:
            res = install(parsed.settings, force=parsed.force)
            sys.stdout.write("zaten kurulu\n" if res is False else f"kuruldu (yedek: {res})\n")
        else:
            sys.stdout.write("kaldırıldı\n" if uninstall(parsed.settings) else "kurulu değil\n")
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"settings.json işlenemedi, hiçbir şey yazılmadı: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
