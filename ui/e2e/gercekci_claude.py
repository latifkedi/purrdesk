"""Uçtan uca sınamanın Claude Code benzetimi: gerçek profillerin çalıştırdığı `claude` komutunun yerine geçer.

`sahte_ajan.py`den farkı: kabuk içinde (pwsh -NoExit) çalışır, olayları gerçek köprüyle (tools/masa_hook.py) yollar, tur
sürerken Esc ile kesilir, /clear ve /compact yeni oturum başlatır, `claude agents --json` sorgusunu yanıtlar. Ağa çıkmaz.

SINAMA_HOOKSUZ=1: hook kurulmamış bilgisayar. Olay yollanmaz; gerçeğinin yazdığı `sessions/<pid>.json` yazılır, o da (2.1.358'de
görüldüğü gibi) ilk tuşa kadar yoktur."""

import contextlib
import ctypes
import datetime
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
STATUS = HOME / "sahte-durum"
HOOKSUZ = os.environ.get("SINAMA_HOOKSUZ") == "1"
CWD = os.getcwd()
FOLDER = HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", CWD)
args = sys.argv[1:]

if args[:1] == ["--version"]:
    time.sleep(25)  # yavaş araç: açılıştaki sürüm sorgusu uygulamanın geri kalanını bekletmemeli
    print("2.0.0 (Claude Code)")
    sys.exit(0)
if args[:1] == ["agents"]:
    rows = [json.loads(f.read_text("utf-8")) for f in STATUS.glob("*.json")]

    def alive(pid: int) -> bool:
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        code = ctypes.c_uint32()
        ok = bool(h) and ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok)
    print(json.dumps([x for x in rows if alive(x["pid"])]))
    sys.exit(0)

if "-p" in args:  # penceresiz çalışma (rutin): istemi alır, yanıtı yazar, çıkar; ortam süzülmüş gelir
    text = args[args.index("--") + 1]
    root = Path(CWD).parents[1]
    env = {**os.environ, "MASA_DAEMON_JSON": str(root / "data" / "runtime" / "daemon.json")}
    base = {"session_id": args[args.index("--session-id") + 1], "cwd": CWD}
    FOLDER.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z")
    rows, parent = [], None
    for role, content in (("user", text), ("assistant", [{"type": "text", "text": "Özet hazır"}])):
        rows.append({"type": role, "uuid": str(uuid.uuid4()), "parentUuid": parent, "isSidechain": False, "cwd": CWD, "sessionId": base["session_id"],
                     "version": "2.0.0", "timestamp": now, "message": {"role": role, "content": content}})
        parent = rows[-1]["uuid"]
    (FOLDER / f"{base['session_id']}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8")
    for name, extra in (("SessionStart", {"source": "startup"}), ("UserPromptSubmit", {"prompt": text}), ("Stop", {}), ("SessionEnd", {"reason": "other"})):
        subprocess.run([sys.executable, str(Path(__file__).resolve().parents[2] / "tools" / "masa_hook.py")], env=env, capture_output=True,
                       input=json.dumps({"hook_event_name": name, **base, **extra}).encode(), timeout=10)
        time.sleep(0.5)
    if "acceptEdits" in args:
        Path(CWD, "rutin.txt").write_text("rutin yazdı\n", "utf-8", newline="\n")
    print(f"## Özet\n- **istem:** {text}\n- kip: {' '.join(args[:args.index('--')])}")
    sys.exit(0)

K = ctypes.windll.kernel32
K.GetStdHandle.restype = ctypes.c_void_p
IN = ctypes.c_void_p(K.GetStdHandle(-10))
OLD_MODE = ctypes.c_uint32()
K.GetConsoleMode(IN, ctypes.byref(OLD_MODE))
keys: "queue.Queue[str]" = queue.Queue()
sid = str(uuid.uuid4())
last_uuid = None


def say(text: str) -> None:
    sys.stdout.buffer.write((text.replace("\n", "\r\n") + "\r\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def hook(name: str, **extra: object) -> None:
    if HOOKSUZ:
        return
    body = {"hook_event_name": name, "session_id": sid, "cwd": CWD, "transcript_path": str(FOLDER / f"{sid}.jsonl"),
            "permission_mode": "default", **extra}
    subprocess.run([sys.executable, os.environ["SINAMA_KOPRU"]], input=json.dumps(body).encode(), capture_output=True, timeout=10)


keyed = False
opened = int(time.time() * 1000)


def status(value: str | None, waiting_for: str = "") -> None:
    if HOOKSUZ:
        f = HOME / "sessions" / f"{os.getpid()}.json"
        if value is None:
            f.unlink(missing_ok=True)
        elif keyed:
            f.parent.mkdir(parents=True, exist_ok=True)
            now = int(time.time() * 1000)
            f.write_text(json.dumps({"pid": os.getpid(), "sessionId": sid, "cwd": CWD, "startedAt": opened, "version": "2.1.358", "kind": "interactive",
                                     "entrypoint": "cli", "status": value, "updatedAt": now, "statusUpdatedAt": now,
                                     **({"waitingFor": waiting_for} if waiting_for else {})}), "utf-8")
        return
    f = STATUS / f"{sid}.json"
    if value is None:
        f.unlink(missing_ok=True)
        return
    STATUS.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sessionId": sid, "pid": os.getpid(), "cwd": CWD, "kind": "interactive", "status": value}), "utf-8")
    os.replace(tmp, f)


def write(role: str, content: object, *, row: dict | None = None, **message: object) -> None:
    global last_uuid
    FOLDER.mkdir(parents=True, exist_ok=True)
    me = str(uuid.uuid4())
    data = {"type": role, "uuid": me, "parentUuid": last_uuid, "isSidechain": False, "userType": "external", "cwd": CWD,
            "sessionId": sid, "version": "2.0.0", "gitBranch": "main",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
            "message": {"role": role, "content": content, **message}, **(row or {})}
    last_uuid = me
    with (FOLDER / f"{sid}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False) + "\n")


def assistant(*blocks: dict, stop: str | None = "end_turn") -> None:
    write("assistant", list(blocks), id="msg_" + uuid.uuid4().hex[:12], model="claude-sahte", type="message", stop_reason=stop,
          usage={"input_tokens": 12, "cache_read_input_tokens": 9000, "output_tokens": 7})


def reader() -> None:
    while True:
        buf, n = ctypes.create_unicode_buffer(8192), ctypes.c_uint32()
        if not K.ReadConsoleW(IN, buf, 8191, ctypes.byref(n), None):
            return
        text = re.sub(r"\x1b\[[IO]|\x1b\[[?>]?[0-9;]*[cnR]", "", buf[:n.value])
        for part in re.findall(r"\x1b\[20[01]~|\x1b\[[AB]|\x1b\r|\x1b|\r|\x03|\x15|[^\x1b\r\x03\x15]+", text):
            keys.put(part)


def interrupted(seconds: float) -> bool:
    """Bekler; o arada Esc gelirse True. O arada gönderilen istem gerçeği gibi sıraya girer."""
    global line
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        try:
            k = keys.get(timeout=left)
        except queue.Empty:
            break
        if k == "\x1b":
            return True
        if k == "\r":
            if line.strip():
                waiting.append(line.strip())
            line = ""
        elif k == "\x15":  # Ctrl+U: kutudaki yazıyı siler
            line = ""
        elif k != "\x03" and not k.startswith("\x1b"):
            line += k
    return False


def choose(about: str, question: str, options: list[str]) -> int:
    """Gerçeğinin seçim kutusu: ❯ işareti oklarla gezer, Enter işaretliyi, rakam yazılanı seçer; Esc son seçenektir."""
    at = 0

    def rows() -> str:
        return "\n".join(f" {'❯' if i == at else ' '} {i + 1}. {o}\x1b[K" for i, o in enumerate(options))

    def draw(clear: str = "") -> None:
        say(clear + "─" * 60 + f"\n {about}\n\n {question}\n{rows()}\n\n Esc to cancel")

    draw()
    while True:
        k = keys.get()
        if k == "\r":
            return at
        if k == "\x1b":
            return len(options) - 1
        if k[:1].isdigit() and 1 <= int(k[0]) <= len(options):
            return int(k[0]) - 1
        if k in ("\x1b[A", "\x1b[B"):
            at = (at + (1 if k == "\x1b[B" else -1)) % len(options)
            draw("\x1b[2J\x1b[H")  # dar pencerede satırlar bölünür: kutu baştan çizilir


def confirm_folder() -> bool:
    yes = False
    clear = ""
    while True:
        say(clear + "─" * 60 + f"\n Trust this folder?\n\n {os.getcwd()}\n\n Files here can run code without asking.\n\n"
            f" {' ' if yes else '❯'} No, exit\n {'❯' if yes else ' '} Yes, I trust this folder\n\n enter to confirm · esc to cancel")
        k = keys.get()
        if k == "\r":
            return yes
        if k == "\x1b":
            return False
        if k in ("\x1b[A", "\x1b[B"):
            yes = not yes
        clear = "\x1b[2J\x1b[H"


def turn(prompt: str) -> None:
    status("busy")
    hook("UserPromptSubmit", prompt=prompt)
    write("user", prompt)
    say("> " + prompt)
    if prompt == "çök":  # süreç hiçbir şey bildirmeden ölür
        K.SetConsoleMode(IN, OLD_MODE)
        os._exit(3)
    if "araç" in prompt:
        tool = "toolu_" + uuid.uuid4().hex[:10]
        assistant({"type": "tool_use", "id": tool, "name": "Bash", "input": {"command": "git status"}}, stop="tool_use")
        hook("PreToolUse", tool_name="Bash", tool_input={"command": "git status"}, tool_use_id=tool)
        interrupted(0.3)
        hook("PostToolUse", tool_name="Bash", tool_input={"command": "git status"}, tool_use_id=tool)
        write("user", [{"type": "tool_result", "tool_use_id": tool, "content": "temiz", "is_error": False}])
    if "izin" in prompt:
        # "art arda": yanıttan hemen sonra ikinci soru; ajan yavaş, arada basılan tuş ikinci soruya kalır (gerçeği gibi).
        for command in (["git push", "rm -rf build"] if "art arda" in prompt else ["git push"]):
            tool = "toolu_" + uuid.uuid4().hex[:10]
            ask = {"tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": tool}
            assistant({"type": "tool_use", "id": tool, "name": "Bash", "input": {"command": command}}, stop="tool_use")
            hook("PreToolUse", **ask)
            hook("PermissionRequest", **ask)
            if HOOKSUZ:
                status("waiting", "permission prompt")
            answer = choose(f"Bash command\n\n   {command}\n   Uzak depoya gönder", "Do you want to proceed?",
                            ["Yes", f"Yes, and don't ask again for {command} commands", "No, and tell Claude what to do differently (esc)"])
            if HOOKSUZ:
                status("busy")
            if "art arda" in prompt:
                time.sleep(1.5)
            if answer == 2:
                write("user", [{"type": "tool_result", "tool_use_id": tool, "is_error": True,
                                "content": "The user doesn't want to proceed with this tool use. The tool use was rejected."}])
                write("user", [{"type": "text", "text": "[Request interrupted by user for tool use]"}])
                say("  Interrupted")
                status("idle")
                return
            hook("PostToolUse", **ask)
            write("user", [{"type": "tool_result", "tool_use_id": tool, "content": f"tamam: {command}", "is_error": False}])
            say("\x1b[2J\x1b[H")
    if prompt.startswith("dosya yaz "):
        name = prompt.removeprefix("dosya yaz ")
        ask = {"tool_name": "Write", "tool_input": {"file_path": name, "content": "ajan yazdı\n"}, "tool_use_id": "toolu_" + uuid.uuid4().hex[:10]}
        assistant({"type": "tool_use", "id": ask["tool_use_id"], "name": "Write", "input": ask["tool_input"]}, stop="tool_use")
        hook("PreToolUse", **ask)
        Path(CWD, name).write_text("ajan yazdı\n", "utf-8", newline="\n")
        hook("PostToolUse", **ask)
        write("user", [{"type": "tool_result", "tool_use_id": ask["tool_use_id"], "content": "yazıldı", "is_error": False}])
    if prompt == "bol çıktı":
        for i in range(6000):
            sys.stdout.write(f"\x1b[3{i % 8}msatır {i:05d} çğıöşü {'=' * (i % 90)}\x1b[0m\r\n")
        sys.stdout.flush()
    if prompt == "limit":
        text = "You've hit your limit · resets 3pm"
        write("assistant", [{"type": "text", "text": text}], row={"isApiErrorMessage": True, "error": "rate_limit"},
              id="msg_" + uuid.uuid4().hex[:12], model="<synthetic>", type="message", stop_reason="stop_sequence",
              usage={"input_tokens": 0, "output_tokens": 0})
        say("  " + text)
        status("idle")
        hook("StopFailure", error="rate_limit", error_details=text)
        return
    if "alt ajan" in prompt:
        tool, child = "toolu_" + uuid.uuid4().hex[:10], uuid.uuid4().hex[:12]
        work = {"description": "Dosyaları tara", "prompt": "tara", "subagent_type": "Explore"}
        assistant({"type": "tool_use", "id": tool, "name": "Task", "input": work}, stop="tool_use")
        hook("PreToolUse", tool_name="Task", tool_input=work, tool_use_id=tool)
        hook("SubagentStart", agent_id=child, agent_type="Explore")
        say("ALT AJAN")
        interrupted(4)
        hook("SubagentStop", agent_id=child, agent_type="Explore", stop_hook_active=False)
        hook("PostToolUse", tool_name="Task", tool_input=work, tool_use_id=tool)
        write("user", [{"type": "tool_result", "tool_use_id": tool, "content": "tarandı", "is_error": False}])
    if interrupted(20 if "uzun" in prompt else 0.5):
        write("user", [{"type": "text", "text": "[Request interrupted by user]"}])
        say("  Interrupted")
        status("idle")
        return
    assistant({"type": "text", "text": f"Yanıt: {prompt}"})
    say(f"* Yanit {prompt}")
    status("idle")
    hook("Stop", stop_hook_active=False)


def begin(source: str) -> None:
    status("idle")
    hook("SessionStart", source=source)
    say(f"HAZIR {source} {sid}")


def restart(source: str) -> None:
    global sid, last_uuid
    if source == "clear":
        hook("SessionEnd", reason="clear")
        status(None)
        sid, last_uuid = str(uuid.uuid4()), None
        write("user", "<command-name>/clear</command-name>\n<command-message>clear</command-message>", row={"isMeta": False})
        begin("clear")
        return
    status("busy")
    hook("PreCompact", trigger="manual", custom_instructions="")
    interrupted(1)
    write("user", "This session is being continued from a previous conversation. ÖZET", row={"isCompactSummary": True, "isVisibleInTranscriptOnly": True})
    hook("SessionStart", source="compact")
    hook("PostCompact", trigger="manual")
    status("idle")
    say("COMPACTED")


prompt = ""
if "--resume" in args:
    sid = args[args.index("--resume") + 1]
    with contextlib.suppress(OSError):  # gerçeği gibi: sürdürülen oturumun ilk istemi son satıra bağlanır
        for row in (FOLDER / f"{sid}.jsonl").read_text("utf-8").splitlines():
            last_uuid = json.loads(row).get("uuid") or last_uuid
    if not (FOLDER / f"{sid}.jsonl").exists():
        say(f"No conversation found with session ID: {sid}")
        sys.exit(1)
if "--" in args:
    prompt = " ".join(args[args.index("--") + 1:])
K.SetConsoleMode(IN, 0x0200)
threading.Thread(target=reader, daemon=True).start()
line = ""
waiting: list[str] = []
trust = STATUS.parent / "guven.txt"
time.sleep(0.4)
if not trust.exists() and os.environ.get("SINAMA_HOOKSUZ"):
    # Claude Code 2.1.358'in sorusu: numarasız, çıkış seçeneği işaretli gelir.
    if not confirm_folder():
        say("Claude Code didn't start because this folder isn't trusted.")
        sys.exit(1)
    trust.parent.mkdir(parents=True, exist_ok=True)
    trust.write_text("evet", "utf-8")
if not trust.exists():
    say("Do you trust the files in this folder?\n> 1. Yes, proceed\n  2. No, exit")
    while keys.get() != "\r":
        pass
    trust.parent.mkdir(parents=True, exist_ok=True)
    trust.write_text("evet", "utf-8")
say("Welcome to Claude Code")
begin("resume" if "--resume" in args else "startup")
try:
    if prompt:
        turn(prompt)
    while True:
        if waiting:
            line = waiting.pop(0)
            k = "\r"
        else:
            k = keys.get()
        if not keyed:
            keyed = True
            status("idle")
        if k == "\x03":
            break
        if k == "\x1b\r":
            line += "\n"
        elif k == "\r":
            text, line = line.strip(), ""
            if text == "/exit":
                break
            if text in ("/clear", "/compact"):
                restart(text[1:])
            elif text == "/model":  # sohbette gösterilemeyen pencere: Esc ile kapanır
                status("waiting", "dialog open")
                say("─" * 60 + "\n Select model\n\n ❯ 1. Default\n   2. Opus\n\n enter to save · esc to cancel")
                while keys.get() != "\x1b":
                    pass
                say("\x1b[2J\x1b[H  Kept model as Default")
                status("idle")
            elif text:
                turn(text)
        elif k == "\x15":
            line = ""
        elif not k.startswith("\x1b"):
            line += k
    hook("SessionEnd", reason="prompt_input_exit")
finally:
    status(None)
    K.SetConsoleMode(IN, OLD_MODE)
    # Okuyan iş parçacığı konsolu tutar; kabuğa temiz dönmek için süreç doğrudan biter.
    sys.stdout.buffer.flush()
    os._exit(0)
