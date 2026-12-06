"""Ortak yardımcılar: gerçek daemon sürecini geçici bir kökte başlatır."""

import contextlib
import json
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from websockets.exceptions import ConnectionClosed

DAEMON_SRC = Path(__file__).resolve().parents[1] / "src"
# Masa terminalinde koşan pytest bu değişkenleri devralır (MASA_HOOK_URL gerçek daemon portunu gösterir):
# masa_hook testleri sahte sunucu yerine gerçek daemon'a yazar ve kırılır. Testler ortamdan bağımsız başlar.
MASA_ENV = ("MASA_HOOK_URL", "MASA_TOKEN", "MASA_DAEMON_JSON", "MASA_TERMINAL_ID", "MASA_LAUNCH_ID",
            "MASA_PROJECT_ID", "MASA_ACCOUNT_ID")


@pytest.fixture(autouse=True)
def _temiz_masa_ortami(monkeypatch, tmp_path_factory):
    for name in MASA_ENV:
        monkeypatch.delenv(name, raising=False)
    # P28: daemon gerçek agy konuşmalarını / Codex oturumlarını yoklamasın (olmayan klasör = sessiz)
    yok = tmp_path_factory.getbasetemp() / "yok"
    monkeypatch.setenv("MASA_AGY_ROOT", str(yok / "agy"))
    monkeypatch.setenv("CODEX_HOME", str(yok / "codex"))


@pytest.fixture(autouse=True)
def _git_yurutucusu_acik():
    """GitPoller.stop() süreç genelinde git yürütücüsünü kapatır; sonraki testler bundan etkilenmesin."""
    from masa_daemon.git.status import open_executor
    open_executor()
    yield


@pytest.fixture
def daemon_lock():
    """Canlı daemon'un `daemon.lock` kilidini taklit eder (ayrı tanıtıcı; kilitler tanıtıcı başınadır). hook/statusline
    daemon.json'a yalnız kilit tutuluyken güvenir. Çağrı: daemon_lock(daemon_json_yolu) -> kapatıcı."""
    held: list = []

    def hold(json_path: Path):
        lock = Path(json_path).parent / "daemon.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock, "a+b")
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.append(fh)
        return fh.close

    yield hold
    for fh in held:
        fh.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DaemonProc:
    def __init__(self, root: Path, port: int) -> None:
        self.root, self.port = root, port
        self.json_path = root / "data" / "runtime" / "daemon.json"
        self.log_path = root / "data" / "logs" / "daemon.log"
        self.proc: subprocess.Popen | None = None

    def spawn(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-m", "masa_daemon", "--root", str(self.root), "--port", str(self.port)],
            cwd=DAEMON_SRC, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8")

    def start(self) -> "DaemonProc":
        self.proc = self.spawn()
        self.wait_ready()
        return self

    def wait_ready(self, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"daemon çıktı: {self.proc.communicate()}")
            try:
                # venv başlatıcısı yüzünden proc.pid daemon pid'i olmayabilir; /health ile eşle
                health = httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=0.5).json()
                if self.info["pid"] == health["pid"]:
                    return
            except (OSError, ValueError, KeyError, httpx.HTTPError):
                pass
            time.sleep(0.1)
        raise TimeoutError("daemon hazır olmadı")

    @property
    def info(self) -> dict:
        return json.loads(self.json_path.read_text("utf-8"))

    def kill(self) -> None:
        """Zorla öldürür (ağaçla birlikte): kapanış kodu çalışmaz, daemon.json bayat kalır."""
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True)
        self.proc.communicate()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.kill()


@pytest.fixture
def make_daemon(tmp_path):
    made: list[DaemonProc] = []

    def make(sub: str = "root") -> DaemonProc:
        root = tmp_path / sub
        root.mkdir(exist_ok=True)
        (root / "masa.toml").write_text('[paths]\ndata_dir = "data"\n', encoding="utf-8")
        d = DaemonProc(root, free_port())
        made.append(d)
        return d

    yield make
    for d in made:
        d.stop()


# --- P5: gerçek pwsh terminalleriyle süreç içi daemon (uvicorn ayrı iş parçacığında) ---

TERM_TOKEN = "term-test-token"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x1bc")


def write_term_toml(root: Path, max_terminals: int = 16) -> None:
    (root / "vault").mkdir(exist_ok=True)
    (root / "code").mkdir(exist_ok=True)
    (root / "masa.toml").write_text(
        '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
        f"[terminal]\nmax_terminals = {max_terminals}\n"
        '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n', encoding="utf-8")


class Screen:
    """Terminal soketinden gelen ikili çıktıyı biriktirir; metin çerçevelerini ayrı tutar."""

    def __init__(self, ws) -> None:
        self.ws, self.raw, self.frames = ws, bytearray(), []

    def text(self) -> str:
        return ANSI_RE.sub("", self.raw.decode("utf-8", errors="replace"))

    def pump(self, timeout: float) -> bool:
        try:
            msg = self.ws.recv(timeout=timeout)
        except TimeoutError:
            return False
        if isinstance(msg, bytes):
            self.raw += msg
        else:
            self.frames.append(json.loads(msg))
        return True

    def until(self, pred, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        while not pred(self):
            left = deadline - time.monotonic()
            if left <= 0:
                raise AssertionError(f"beklenen çıktı gelmedi; son: {self.text()[-400:]!r} {self.frames}")
            self.pump(min(left, 0.5))

    def until_text(self, needle: str, timeout: float = 20) -> None:
        self.until(lambda s: needle in s.text(), timeout)

    def type(self, text: str) -> None:
        self.ws.send(text.encode("utf-8"))


class Live:
    def __init__(self, root: Path) -> None:
        import uvicorn

        from masa_daemon.app import create_app
        from masa_daemon.config import load_config
        self.cfg = load_config(root, free_port())
        self.app = create_app(self.cfg, TERM_TOKEN)
        self.manager = self.app.state.terminals
        self.server = uvicorn.Server(uvicorn.Config(
            self.app, host="127.0.0.1", port=self.cfg.port, log_config=None, log_level="warning"))
        self.app.state.hub.request_exit = lambda: setattr(self.server, "should_exit", True)
        self.conns = contextlib.ExitStack()  # açılan bütün soketler sonda kapanır
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            assert time.monotonic() < deadline, "uvicorn başlamadı"
            time.sleep(0.05)
        self.ctl = self.connect("/ws/control")
        self.call("hello", {"token": TERM_TOKEN, "protocol_version": 1})

    def connect(self, path: str, **kw):
        from websockets.sync.client import connect
        kw.setdefault("max_size", None)
        return self.conns.enter_context(connect(f"ws://127.0.0.1:{self.cfg.port}{path}", proxy=None, **kw))

    def call(self, cmd: str, data: dict, timeout: float = 30) -> dict:
        rid = f"r{time.monotonic_ns()}"
        self.ctl.send(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
        deadline = time.monotonic() + timeout
        while True:
            msg = json.loads(self.ctl.recv(timeout=max(0.1, deadline - time.monotonic())))
            if msg.get("id") == rid:
                return msg

    def open(self, **data) -> str:
        reply = self.call("terminal.open", {"profile": "pwsh", **data})
        assert reply["ok"], reply
        return reply["data"]["id"]

    def attach(self, tid: str, cols: int = 100, rows: int = 30, **kw) -> Screen:
        ws = self.connect(f"/ws/term/{tid}", **kw)
        ws.send(json.dumps({"type": "attach", "token": TERM_TOKEN, "cols": cols, "rows": rows}))
        return Screen(ws)

    def stop(self) -> None:
        try:
            if not getattr(self.server, "should_exit", False):
                self.call("daemon.shutdown", {"kill_terminals": True}, timeout=3)
        except (TimeoutError, OSError, ConnectionError, ConnectionClosed):
            pass  # yalnız kapanış sırasındaki bağlantı/zaman aşımı yutulur; asıl hatalar görünür kalır
        finally:
            self.conns.close()
            self.server.should_exit = True
            self.thread.join(15)


@pytest.fixture
def live(tmp_path):
    write_term_toml(tmp_path)
    srv = Live(tmp_path)
    yield srv
    srv.stop()


def ready(screen: Screen) -> None:
    """Kabuk komut alıyor mu: hesaplanan bir işaretin çıktıda görünmesini bekler (yankı eşleşmez)."""
    screen.type("Write-Output ('HAZ'+'IR')\r")
    screen.until_text("HAZIR", 30)


# --- U3 setup/sihirbaz fikstürleri (yalnız geçici dizinler; gerçek vault'a asla dokunulmaz) ---
# tests/setup/conftest.py ayrı dosya olamaz: ikisi de `conftest` modül adıyla çakışıp üstünü gölgeler.


@pytest.fixture
def empty_vault(tmp_path: Path) -> Path:
    d = tmp_path / "empty_vault"
    d.mkdir()
    return d


@pytest.fixture
def existing_vault(tmp_path: Path) -> Path:
    """Mevcut standart tam vault fikstürü (test içinde üretilir; gerçek vault kullanılmaz)."""
    v = tmp_path / "mevcut-vault"
    (v / "projeler" / "Masa").mkdir(parents=True)
    (v / "jarvis-skills").mkdir(parents=True)
    (v / "00-ozet").mkdir(parents=True)
    (v / "AGENTS.md").write_text("# AGENTS.md\n\nKisisel hafiza kurallari.\n", encoding="utf-8")
    (v / "inbox.md").write_text("# Inbox\n\n- 2026-11-26 · Masa · test\n", encoding="utf-8")
    (v / "00-ozet" / "Şimdi.md").write_text("---\nsensitivity: E0\n---\n# Şimdi\n", encoding="utf-8")
    (v / "projeler" / "Masa" / "Masa.md").write_text(
        "---\ntype: proje\nid: masa\ndurum: aktif\nklasör: C:/kod/masa\nsensitivity: E0\n---\n# Masa\n",
        encoding="utf-8",
    )
    (v / "projeler" / "Masa" / "Masa - devir.md").write_text(
        "---\ntype: devir\nsensitivity: E0\n---\n# Masa - devir\n",
        encoding="utf-8",
    )
    (v / "jarvis-skills" / "LOCK.json").write_text('{"version": 1, "skills": {}}\n', encoding="utf-8")
    return v


@pytest.fixture
def unknown_full_vault(tmp_path: Path) -> Path:
    """Tanınmayan dolu klasör: AGENTS.md ve projeler/ yok."""
    d = tmp_path / "dolu_klasor"
    d.mkdir()
    (d / "notlar.txt").write_text("eski kisisel notlar\n", encoding="utf-8")
    (d / "resim.png").write_bytes(b"\x89PNG\r\n\x1a\nSAHTE")
    return d


@pytest.fixture
def mock_code_dir(tmp_path: Path) -> Path:
    """3 adet .git deposu (repo-a, repo-b, alt/repo-c) + 1 adet git olmayan klasör + 3. derinlikte git."""
    code = tmp_path / "kodlar"
    for rel, branch in (
        ("repo-a", "master"),
        ("repo-b", "main"),
        ("alt/repo-c", "dev"),
        ("derin/seviye2/repo-d", "main"),  # 3. derinlik: 2 derinlik sınırının dışında
    ):
        git_dir = code / rel / ".git"
        git_dir.mkdir(parents=True)
        (git_dir / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")
    (code / "git-yok").mkdir(parents=True)
    (code / "git-yok" / "readme.txt").write_text("merhaba\n", encoding="utf-8")
    return code
