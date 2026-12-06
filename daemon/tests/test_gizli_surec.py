"""K1: hiçbir alt süreç konsol penceresi açmaz (koruma testi) + junction/hook davranışı."""

import ast
import importlib.util
import io
import json
import os
import sys
from pathlib import Path

import pytest

from masa_daemon import accounts

ROOT = Path(__file__).resolve().parents[2]
SUBPROCESS_FUNCS = {"Popen", "run", "call", "check_output", "check_call", "getoutput", "getstatusoutput"}
ASYNC_FUNCS = {"create_subprocess_exec", "create_subprocess_shell"}
# Açık izin listesi (yol -> neden). Yeni giriş eklemek bilinçli bir karar olmalı.
IZIN = {
    "tools/derle.py": "geliştirici derleme betiği; kullanıcı konsolundan elle çalışır, arka planda değil",
    "tools/runtime_hazirla.py": "geliştirici derleme betiği (derle.py --kurulum çağırır); kullanıcı makinesinde çalışmaz",
}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sources() -> list[Path]:
    out = []
    for base in (ROOT / "daemon" / "src", ROOT / "tools", ROOT / "panels"):  # masa_collectors daemon/src altında
        for path in base.rglob("*.py"):
            if "tests" in path.relative_to(ROOT).parts or "__pycache__" in path.parts:
                continue
            out.append(path)
    return out


def _is_os_spawn(name: str) -> bool:
    return name in ("system", "popen", "startfile") or name.startswith(("spawn", "exec"))


def _flag_ok(node: ast.Call) -> bool:
    """creationflags verilmiş ve sabit 0 değil."""
    for k in node.keywords:
        if k.arg == "creationflags":
            text = ast.unparse(k.value)
            if "NEW_CONSOLE" in text or "DETACHED" in text:  # pencere açan bayraklar
                return False
            if isinstance(k.value, ast.Constant):
                return bool(k.value.value)
            if isinstance(k.value, ast.BinOp) and not any(t in text for t in ("NO_WINDOW", "0x08000000", "NOWIN")):
                return False  # "0 | 0" gibi bayraksız ifadeler
            return True
    return False


def _bad_calls(tree: ast.AST) -> list[int]:
    sub_mods: set[str] = set()  # subprocess modülünün yerel adları (import subprocess as sp)
    os_mods: set[str] = set()
    sub_funcs: set[str] = set()  # from subprocess import run [as r]
    os_funcs: set[str] = set()  # from os import system [as s]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "subprocess":
                    sub_mods.add(a.asname or a.name)
                elif a.name == "os":
                    os_mods.add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module == "subprocess":
                sub_funcs |= {a.asname or a.name for a in node.names if a.name in SUBPROCESS_FUNCS}
            elif node.module == "os":
                os_funcs |= {a.asname or a.name for a in node.names if _is_os_spawn(a.name)}
    sub_mods.add("subprocess")
    os_mods.add("os")
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Call) and isinstance(f.func, ast.Name) and f.func.id == "getattr" and f.args                 and isinstance(f.args[0], ast.Name) and f.args[0].id in (sub_mods | os_mods):
            bad.append(node.lineno)  # getattr(os|subprocess, ...)(...) taramayı atlatır
            continue
        dyn = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        if dyn in ("__import__", "import_module") and node.args and (
                not isinstance(node.args[0], ast.Constant) or node.args[0].value in ("subprocess", "os", "ctypes")):
            bad.append(node.lineno)
            continue
        if isinstance(f, ast.Attribute) and f.attr in (
                "CreateProcessW", "CreateProcessA", "ShellExecuteW", "ShellExecuteA", "WinExec"):
            bad.append(node.lineno)
            continue
        kind = None  # "sub" -> creationflags gerekir · "os" -> os.system/spawn: bayrak veremez, her zaman ihlal
        if isinstance(f, ast.Attribute):
            root = f.value.id if isinstance(f.value, ast.Name) else None
            if root in sub_mods and f.attr in SUBPROCESS_FUNCS or f.attr in ASYNC_FUNCS:
                kind = "sub"
            elif root in os_mods and _is_os_spawn(f.attr):
                kind = "os"
        elif isinstance(f, ast.Name):
            if f.id in sub_funcs or f.id in ASYNC_FUNCS:
                kind = "sub"
            elif f.id in os_funcs:
                kind = "os"
        if kind == "os" or (kind == "sub" and not _flag_ok(node)):
            bad.append(node.lineno)
    return sorted(bad)


def test_her_alt_surec_creationflags_icerir_ya_da_izinlidir():
    offenders = []
    for path in _sources():
        rel = path.relative_to(ROOT).as_posix()
        if rel in IZIN:
            continue
        for line in _bad_calls(ast.parse(path.read_text(encoding="utf-8"))):
            offenders.append(f"{rel}:{line}")
    assert not offenders, f"creationflags (CREATE_NO_WINDOW) eksik alt süreç çağrıları: {offenders}"


def test_tarayici_kendi_ihlalini_yakalar():
    def bad(*lines: str) -> list[int]:
        return _bad_calls(ast.parse("\n".join(lines)))

    assert bad("import subprocess", "subprocess.run(['x'])", "subprocess.run(['x'], creationflags=1)",
               "os.system('x')") == [2, 4]
    assert bad("from subprocess import Popen", "Popen(['a'])") == [2]
    assert bad("import asyncio", "asyncio.create_subprocess_exec('a')") == [2]
    assert bad("import subprocess as sp", "sp.run(['a'])", "sp.run(['a'], creationflags=8)") == [2]
    assert bad("from subprocess import run as r", "r(['a'])") == [2]
    assert bad("from os import system, popen as po", "system('a')", "po('b')") == [2, 3]
    assert bad("import os as o", "o.startfile('a')", "o.spawnl(0, 'a')", "o.execv('a', [])") == [2, 3, 4]
    assert bad("import subprocess", "subprocess.run(['a'], creationflags=0)") == [2]
    assert bad("import subprocess", "subprocess.run(['a'], creationflags=NOWIN)") == []
    # denetim tur 2 atlatmaları
    assert bad("import subprocess", "subprocess.getoutput('d')", "subprocess.getstatusoutput('d')") == [2, 3]
    assert bad("import subprocess", "subprocess.run(['a'], creationflags=0 | 0)") == [2]
    assert bad("import subprocess", "subprocess.run(['a'], creationflags=subprocess.CREATE_NEW_CONSOLE)") == [2]
    assert bad("import subprocess", "subprocess.run(['a'], creationflags=subprocess.CREATE_NO_WINDOW | 8)") == []
    assert bad("import os, subprocess", "getattr(os, 'sys' + 'tem')('x')", "getattr(subprocess, 'run')(['x'])") == [2, 3]
    assert bad("import importlib", "importlib.import_module('subprocess').run(['x'])") == [2]
    assert bad("import importlib", "importlib.import_module('sub' + 'process').run(['x'])") == [2]
    assert bad("__import__('subprocess').run(['x'])") == [1]
    assert bad("import ctypes", "ctypes.windll.kernel32.CreateProcessW(1)") == [2]


def test_izin_listesi_dosyalari_var():
    assert all((ROOT / rel).is_file() for rel in IZIN)


# --- accounts: junction alt süreçsiz ---

def test_junction_alt_surec_acmaz(tmp_path, monkeypatch):
    src = tmp_path / "kaynak"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")

    def _yasak(*a, **k):
        raise AssertionError("alt süreç başlatıldı")

    monkeypatch.setattr(accounts.subprocess, "run", _yasak)
    dst = tmp_path / "bag"
    assert accounts._link_dir(src, dst) == "junction"
    assert (dst / "a.txt").read_text(encoding="utf-8") == "x"


def test_junction_kaynak_yoksa_artik_birakmaz(tmp_path):
    dst = tmp_path / "bag"
    with pytest.raises(OSError):  # eski davranış: kaynak yoksa copytree hata verir
        accounts._link_dir(tmp_path / "yok", dst)
    assert not dst.exists() and not os.path.lexists(dst)


# --- masa_hook: pythonw + idempotent yenileme ---

def _venv(tmp_path: Path, *names: str) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    scripts = repo / ".venv" / "Scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for n in names:
        (scripts / n).write_text("", encoding="utf-8")
    return repo, scripts


def test_hook_pythonw_varsa_pythonw_yoksa_python_exe(tmp_path):
    hook = _load("masa_hook")
    repo, scripts = _venv(tmp_path, "python.exe")
    assert hook._venv_python(repo) == str((scripts / "python.exe").resolve())  # pythonw yok: python.exe'ye düşer
    (scripts / "pythonw.exe").write_text("", encoding="utf-8")
    assert hook._venv_python(repo) == str((scripts / "pythonw.exe").resolve())
    s = tmp_path / "settings.json"
    hook.install_hooks(s, root=repo)
    cmd = json.loads(s.read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert "pythonw.exe" in cmd


def test_hook_install_eski_kaydi_yeniler_baskalarina_dokunmaz(tmp_path):
    hook = _load("masa_hook")
    repo, scripts = _venv(tmp_path, "python.exe")
    s = tmp_path / "settings.json"
    other = {"type": "command", "command": "baska-arac.exe"}
    old = {"type": "command", "command": '"C:\\eski\\python.exe" "X\\masa_hook.py"', "async": True, "timeout": 2}
    s.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [other]}, {"hooks": [old]}]}}), encoding="utf-8")
    hook.install_hooks(s, root=repo)
    d1 = json.loads(s.read_text(encoding="utf-8"))
    assert d1["hooks"]["Stop"][0] == {"hooks": [other]}
    assert d1["hooks"]["Stop"][1]["hooks"][0]["command"].startswith(f'"{(scripts / "python.exe").resolve()}"')
    assert len(d1["hooks"]["Stop"]) == 2
    (scripts / "pythonw.exe").write_text("", encoding="utf-8")  # sonradan pythonw geldi: tekrar kurulum yeniler
    hook.install_hooks(s, root=repo)
    d2 = json.loads(s.read_text(encoding="utf-8"))
    assert "pythonw.exe" in d2["hooks"]["Stop"][1]["hooks"][0]["command"]
    assert d2["hooks"]["Stop"][0] == {"hooks": [other]} and len(d2["hooks"]["Stop"]) == 2
    before = s.read_text(encoding="utf-8")
    hook.install_hooks(s, root=repo)  # üçüncü kez: değişmez
    assert s.read_text(encoding="utf-8") == before


def test_agy_hook_ciktisi_ve_pythonw_stdout_none(tmp_path, monkeypatch, capsys):
    hook = _load("masa_hook")
    monkeypatch.setenv("MASA_DAEMON_JSON", str(tmp_path / "yok.json"))
    assert hook.main(["agy", "Stop"], stdin=io.BytesIO(b'{"conversationId": "c1"}')) == 0
    assert capsys.readouterr().out == "{}"  # agy/claude hook çıktısı: boş JSON nesnesi
    monkeypatch.setattr(sys, "stdout", None)  # pythonw: stdout yok, çökmemeli
    assert hook.main(["agy", "Stop"], stdin=io.BytesIO(b"{}")) == 0
    assert hook.main([], stdin=io.BytesIO(b"{}")) == 0


def test_agy_install_pythonw_komutu_ve_idempotent(tmp_path):
    hook = _load("masa_hook")
    repo, _ = _venv(tmp_path, "pythonw.exe")
    hp = tmp_path / "hooks.json"
    hp.write_text(json.dumps({"vault-graf": {"Stop": []}}), encoding="utf-8")
    hook.install_agy_hooks(hp, root=repo)
    d = json.loads(hp.read_text(encoding="utf-8"))
    assert d["vault-graf"] == {"Stop": []}
    cmd = d["masa"]["Stop"][0]["command"]
    assert "pythonw.exe" in cmd and cmd.endswith("agy Stop")
    assert hook.install_agy_hooks(hp, root=repo) is None


def test_statusline_ic_komut_pencere_acmaz(monkeypatch):
    sl = _load("masa_statusline")
    seen = {}

    def _fake_run(*a, **k):
        seen.update(k)

        class R:
            returncode, stdout = 0, b"ok"

        return R()

    monkeypatch.setattr(sl.subprocess, "run", _fake_run)
    assert sl.run_inner("echo", b"{}") == (0, b"ok")
    assert seen.get("creationflags") == getattr(sl.subprocess, "CREATE_NO_WINDOW", 0)
