"""Çalışma zamanı: tek örnek, kullanıcı başına port, daemon.json, günlük, Job Object. Plan §4.2, §4.8."""

import ctypes
import hashlib
import json
import logging
import os
import socket
import time
import urllib.request
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG = logging.getLogger("masa")
_job_handle: int | None = None  # süreç boyunca açık kalmalı; kapanınca alt süreçler ölür
_instance_lock = None  # süreç boyunca açık kalmalı; süreç ölünce işletim sistemi kilidi bırakır

# Kullanıcı başına otomatik port: aynı PC'de iki Windows kullanıcısının (ya da iki kurulumun) daemon'u çakışmasın.
# Aday sırası (kullanıcı SID'si + veri klasörü) özetinden deterministik; adım aralıkla aralarında asal olduğundan
# ardışık dışlanmış port bloklarını (Hyper-V/WSL ayırmaları) atlayarak bütün aralığı gezer.
AUTO_PORT_BASE = 38400
AUTO_PORT_SPAN = 1000
AUTO_PORT_STRIDE = 137
AUTO_PORT_TRIES = 40


def user_sid() -> str:
    """Geçerli kullanıcının SID metni (S-1-5-21-...); alınamazsa kullanıcı profil yolu (yine kullanıcıya özgü)."""
    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            adv = ctypes.WinDLL("advapi32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
            adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                                ctypes.POINTER(wintypes.DWORD)]
            adv.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
            k32.LocalFree.argtypes = [wintypes.HLOCAL]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            tok = wintypes.HANDLE()
            if adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):  # TOKEN_QUERY
                try:
                    buf = ctypes.create_string_buffer(256)
                    need = wintypes.DWORD()
                    if adv.GetTokenInformation(tok, 1, buf, len(buf), ctypes.byref(need)):  # TokenUser
                        sid_ptr = ctypes.cast(buf, ctypes.POINTER(wintypes.LPVOID))[0]  # TOKEN_USER.User.Sid
                        text = wintypes.LPWSTR()
                        if adv.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
                            try:
                                return text.value or ""
                            finally:
                                k32.LocalFree(ctypes.cast(text, wintypes.HLOCAL))
                finally:
                    k32.CloseHandle(tok)
        except (OSError, AttributeError):
            pass
    return str(Path.home())


def port_candidates(data_dir: Path, preferred: int | None = None,
                    avoid: tuple[tuple[int, int], ...] = ()) -> list[int]:
    """Denenecek portlar: önce ayardaki port (varsa), sonra kullanıcıya ve kuruluma özgü deterministik adaylar.
    `avoid` bileşen port aralıklarıdır (daemon portu bunların içine düşmez)."""
    key = f"{user_sid()}|{os.path.normcase(str(Path(data_dir).resolve()))}"
    h = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")
    out = [preferred] if preferred else []
    for i in range(AUTO_PORT_TRIES):
        port = AUTO_PORT_BASE + (h + i * AUTO_PORT_STRIDE) % AUTO_PORT_SPAN
        if port not in out and not any(lo <= port <= hi for lo, hi in avoid):
            out.append(port)
    return out


def acquire_instance_lock(runtime_dir: Path) -> bool:
    """Veri klasörü başına tek daemon: `runtime/daemon.lock` üzerinde süreç ömrü boyunca özel kilit.
    Kilit başkasındaysa (bu kullanıcının bu kurulumdaki daemon'u çalışıyor ya da açılıyor) False. Port değil kilit
    kullanılır: başka kullanıcının daemon'u portu tutsa bile "bizim daemon'umuz" sanılmaz. Kabuk aynı baytı
    LockFileEx ile yoklar (shell/src-tauri/src/daemon.rs `daemon_lock_held`); yoklama anlık olduğundan birkaç kez denenir."""
    global _instance_lock
    if _instance_lock is not None:
        return True
    runtime_dir.mkdir(parents=True, exist_ok=True)
    fh = open(runtime_dir / "daemon.lock", "a+b")  # süreç ömrü boyunca açık kalır (with yok)
    for _ in range(10):
        try:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _instance_lock = fh
            return True
        except OSError:
            time.sleep(0.03)
    fh.close()
    return False


def _health(host: str, port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=2) as r:
            body = json.loads(r.read(4096))
        if isinstance(body, dict) and body.get("ok") is True and "protocol_version" in body and "daemon_version" in body:
            return body
    except (OSError, ValueError, AttributeError):
        pass
    return None


def instance_lock_held(runtime_dir: Path) -> bool:
    """`runtime/daemon.lock` şu an başka bir tanıtıcıda kilitli mi (bu kurulumun daemon'u yaşıyor ya da açılıyor)?
    Kilit alınabiliyorsa hemen bırakılır ve False. daemon.json yalnız kilit tutuluyken güvenilir: daemon ölünce kayıt
    bayat kalır ve portu başka biri (pid'i taklit eden sahte /health dahil) alabilir. Aynı yoklama:
    shell/src-tauri/src/daemon.rs `daemon_lock_held`, tools/masa_hook.py ve tools/masa_statusline.py."""
    try:
        fh = open(runtime_dir / "daemon.lock", "rb")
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


def unlocked_daemon_alive(json_path: Path) -> int | None:
    """Kilidi almış daemon, kaydı silmeden önce sorar: kayıttaki pid kilit kullanmayan ESKİ sürüm (0.4.1) bir Masa
    daemon'u olarak hâlâ yaşıyor mu? /health'e güvenilmez (portu başkası almış olabilir); süreç bilgisine bakılır:
    pid canlı, python yorumlayıcısı, komut satırında `masa_daemon` ve süreç kayıttan ÖNCE başlamış (sonra başlayan
    süreç kaydı yazmış olamaz: pid yeniden kullanımı). Dönüş: yaşayan eski daemon'un pid'i ya da None."""
    import psutil

    try:
        info = json.loads(json_path.read_text(encoding="utf-8"))
        pid = info.get("pid") if isinstance(info, dict) else None
        written = json_path.stat().st_mtime
    except (OSError, ValueError):
        return None
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid == os.getpid():
        return None
    try:
        proc = psutil.Process(pid)
        name = Path(proc.exe()).name.lower()
        cmd = " ".join(proc.cmdline())
        started = proc.create_time()
    except (psutil.Error, OSError, ValueError):
        return None
    if not name.startswith("python") or "masa_daemon" not in cmd or started > written + 1.0:
        return None
    return pid


def discard_stale_daemon_json(json_path: Path) -> bool:
    """Kilidi yeni almış daemon çağırır: kilit bizdeyken var olan daemon.json önceki (ölmüş) daemon'undur. Hemen
    silinir; kayıttaki eski portu ele geçiren yerel süreç (eski pid'i /health'te döndürse bile) kabuk/hook tarafından
    "bizim daemon" sanılmaz ve yeni daemon "zaten çalışıyor" deyip çıkmaz. Okuyucu dosyayı o an açık tutuyorsa kısa
    süre yeniden denenir; silinemezse OSError (çağıran açılmaz: kilit bizdeyken bayat kayıt yaşarsa kabuk onu
    doğrulanmış sanabilir). Dönüş: bayat dosya vardı."""
    if not json_path.exists():
        return False
    last: OSError | None = None
    for _ in range(20):
        try:
            json_path.unlink(missing_ok=True)
            return True
        except PermissionError as e:
            last = e
            time.sleep(0.05)
        except OSError as e:
            last = e
            break
    raise OSError(f"bayat daemon.json silinemedi: {last}")


def bind_exclusive(host: str, port: int) -> socket.socket | None:
    """Portu tek başına bağlar; doluysa None. Windows'ta SO_EXCLUSIVEADDRUSE (port çalınmasın)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, port))
    except OSError:
        sock.close()
        return None
    sock.set_inheritable(False)
    return sock


def is_masa(host: str, port: int) -> bool:
    """Portta bir Masa daemon'u mu var (/health)?"""
    return _health(host, port) is not None


def write_daemon_json(path: Path, port: int, token: str, read_token: str | None = None) -> None:
    """Önce geçici dosyaya yazıp yer değiştirir; yarım dosya görünmez. Bayat dosyanın üstüne yazar."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    data = {"port": port, "pid": os.getpid(), "token": token}
    if read_token:
        data["read_token"] = read_token  # P31: salt-okuma (MCP) token'ı
    if os.name == "nt":
        # Windows'ta os.open'ın mode'u izin vermez; erişim, kullanıcı profilindeki data klasörünün (%LOCALAPPDATA%) mirasına
        # güvenir. Bkz. daemon/tests/test_k1r_saglamlik.py::test_daemon_json_erisimi.
        tmp.write_text(json.dumps(data), encoding="utf-8")
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # oluşturma anında yalnız sahibi (umask beklenmez)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data))
    os.replace(tmp, path)


def remove_daemon_json(path: Path) -> None:
    """Yalnız kendi yazdığımız dosyayı siler (pid eşleşmeli)."""
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


class _Redact(logging.Filter):
    """Savunma katmanı: ana token, `read_token` ve ek sırlar mesajda ve biçimlenmiş traceback'te (exc_text/stack_info)
    günlüğe geçmesin."""

    def __init__(self, secret: str, *extra: str | None) -> None:
        super().__init__()
        self.secret = secret
        self.secrets = tuple(s for s in (secret, *extra) if s)

    def _mask(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "***")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secrets:
            return True
        msg = record.getMessage()
        if any(s in msg for s in self.secrets):
            record.msg = self._mask(msg)
            record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)  # biçimleyici önbelleği yeniden kullanır
        if record.exc_text:
            record.exc_text = self._mask(record.exc_text)
        if record.stack_info:
            record.stack_info = self._mask(record.stack_info)
        return True


def setup_logging(logs_dir: Path, secret: str, *extra_secrets: str | None) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        logs_dir / "daemon.log", maxBytes=1024 * 1024, backupCount=4, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(_Redact(secret, *extra_secrets))
    for name in ("masa", "uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = [handler]
        lg.setLevel(logging.INFO)
        lg.propagate = False


def attach_job_object() -> bool:
    """Daemon'u KILL_ON_JOB_CLOSE Job Object'ine koyar: daemon ölünce alt süreçleri de ölür."""
    global _job_handle
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in (
            "ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job = k32.CreateJobObjectW(None, None)
    if not job:
        LOG.warning("Job Object oluşturulamadı: %s", ctypes.get_last_error())
        return False
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) and \
        k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())
    if not ok:
        LOG.warning("Job Object'e atanamadı: %s", ctypes.get_last_error())
        k32.CloseHandle(job)
        return False
    _job_handle = job
    return True
