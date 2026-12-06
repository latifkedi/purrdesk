"""P5 kabul: izin dışı profil ve dizin reddi, terminal soketi kimliği; profil komut satırı ve halka tampon."""

import json
import os
import subprocess

import pytest
from websockets.exceptions import InvalidStatus

from conftest import TERM_TOKEN, Screen, ready
from masa_daemon import paths
from masa_daemon.git import list_worktrees
from masa_daemon.terminal import profiles
from masa_daemon.terminal.session import Ring


def _git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def _junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


# --- komut ucu üzerinden ret ---

def test_izin_disi_profil_reddedilir(live):
    for profile in ("cmd", "../pwsh", "powershell"):
        reply = live.call("terminal.open", {"profile": profile})
        assert reply["error"]["code"] == "forbidden_profile", profile
    assert live.manager.terminals == {}


def test_izin_disi_dizin_reddedilir(live, tmp_path):
    code = live.cfg.code_root
    (code / "proje").mkdir()
    outside = tmp_path / "disari"
    outside.mkdir()
    _junction(code / "kacak", outside)  # kod kökünde duran ama dışarıyı gösteren bağ
    live.manager.project_roots = lambda: {
        "proje": code / "proje", "disari": outside, "kacak": code / "kacak",
        "noktali": code / "proje" / ".." / ".." / "disari"}
    cases = [
        ({"project_id": "disari"}, "forbidden_cwd"),
        ({"project_id": "kacak"}, "forbidden_cwd"),
        ({"project_id": "noktali"}, "forbidden_cwd"),
        ({"project_id": "proje", "worktree_id": "..\\..\\disari"}, "forbidden_cwd"),
        ({"project_id": "proje", "worktree_id": "yok"}, "forbidden_cwd"),
        ({"worktree_id": "proje"}, "forbidden_cwd"),
        ({"project_id": "bilinmeyen"}, "not_found"),
    ]
    for data, code_ in cases:
        reply = live.call("terminal.open", {"profile": "pwsh", **data})
        assert not reply["ok"] and reply["error"]["code"] == code_, (data, reply)
    assert live.manager.terminals == {}


def test_proje_ve_worktree_kokunde_acilir(live):
    code = live.cfg.code_root
    repo = code / "Proje"
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("commit", "-q", "--allow-empty", "-m", "ilk", cwd=repo)
    _git("worktree", "add", "-q", "-b", "dal", str(code / "proje-wt"), cwd=repo)
    # büyük-küçük harf farkı çözümlemeyi bozmamalı
    live.manager.project_roots = lambda: {"p": code / "proje"}
    root = live.call("terminal.open", {"profile": "pwsh", "project_id": "p"})
    assert root["ok"], root
    assert root["data"]["cwd"].lower() == str(repo).lower() and root["data"]["project_id"] == "p"
    wid = next(w.id for w in list_worktrees(code / "proje") if w.branch == "dal")  # P8 kimliği
    wt = live.call("terminal.open", {"profile": "pwsh", "project_id": "p", "worktree_id": wid})
    assert wt["ok"], wt
    assert wt["data"]["cwd"].lower() == str(code / "proje-wt").lower()
    s = live.attach(wt["data"]["id"])
    ready(s)
    s.type("Write-Output ('P=' + $env:MASA_PROJECT_ID + ';')\r")
    s.until_text("P=p;")


def test_bilinmeyen_worktree_kimligi_hata_ve_ayni_adli_klasorler_ayri_kimlik(live):
    code = live.cfg.code_root
    paths = {}
    for proje in ("a", "b"):
        repo = code / proje
        repo.mkdir()
        _git("init", "-q", cwd=repo)
        _git("commit", "-q", "--allow-empty", "-m", "ilk", cwd=repo)
        (code / f"{proje}-dizin").mkdir()
        _git("worktree", "add", "-q", "-b", "dal", str(code / f"{proje}-dizin" / "ortak"), cwd=repo)
        paths[proje] = code / f"{proje}-dizin" / "ortak"  # iki projede de klasör adı "ortak"
    live.manager.project_roots = lambda: {"a": code / "a", "b": code / "b"}
    ids = {k: next(w.id for w in list_worktrees(code / k) if os.path.normcase(os.path.normpath(w.path)) == os.path.normcase(str(v)))
           for k, v in paths.items()}
    assert ids["a"] != ids["b"]
    for proje in ("a", "b"):
        reply = live.call("terminal.open", {"profile": "pwsh", "project_id": proje, "worktree_id": ids[proje]})
        assert reply["ok"] and reply["data"]["cwd"].lower() == str(paths[proje]).lower(), reply
    # başka projenin kimliği ve hiç var olmayan kimlik: aynı hata, terminal açılmaz
    for proje, wid in (("a", ids["b"]), ("a", "ortak"), ("a", "0" * 12)):
        reply = live.call("terminal.open", {"profile": "pwsh", "project_id": proje, "worktree_id": wid})
        assert not reply["ok"] and reply["error"]["code"] == "forbidden_cwd", (wid, reply)
    assert len(live.manager.terminals) == 2


# --- dizin denetiminin kendisi ---

def test_cwd_denetimi_cozumler(tmp_path):
    root = tmp_path / "Kok"
    (root / "alt").mkdir(parents=True)
    other = tmp_path / "baska"
    other.mkdir()
    _junction(tmp_path / "bag-kok", root)
    _junction(tmp_path / "bag-baska", other)
    assert profiles.cwd_allowed(root, [root])
    assert profiles.cwd_allowed(str(root).upper(), [root])
    assert profiles.cwd_allowed(root / "alt" / "..", [root])
    assert profiles.cwd_allowed(tmp_path / "bag-kok", [root])  # bağ izinli köke çözülüyor
    assert not profiles.cwd_allowed(root / "alt", [root])  # alt klasör kök değildir
    assert not profiles.cwd_allowed(root / ".." / "baska", [root])
    assert not profiles.cwd_allowed(tmp_path / "bag-baska", [root])
    assert not profiles.cwd_allowed(root / "yok", [root / "yok"])  # var olmayan klasör
    assert paths.under(root / "alt", tmp_path)
    assert not paths.under(tmp_path / "Kok2", root)  # önek benzerliği alt klasör sayılmaz
    _junction(root / "kacis", other)
    assert not paths.under(root / "kacis", root)


# --- terminal soketi kimliği ---

def test_terminal_soketi_token_ve_kimlik(live):
    tid = live.open()
    bad = Screen(live.connect(f"/ws/term/{tid}"))
    bad.ws.send(json.dumps({"type": "attach", "token": "yanlis", "cols": 80, "rows": 24}))
    bad.until(lambda s: s.frames)
    assert bad.frames[0]["code"] == "unauthorized" and not bad.raw

    first = Screen(live.connect(f"/ws/term/{tid}"))
    first.ws.send(json.dumps({"type": "resize", "cols": 80, "rows": 24}))
    first.until(lambda s: s.frames)
    assert first.frames[0]["code"] == "bad_request" and not first.raw

    missing = live.attach("yok")
    missing.until(lambda s: s.frames)
    assert missing.frames[0]["code"] == "not_found"

    with pytest.raises(InvalidStatus):
        live.connect(f"/ws/term/{tid}", origin="http://kotu.example")

    ok = live.attach(tid)
    ready(ok)
    ok.ws.send("{bozuk")
    ok.until(lambda s: s.frames)
    assert ok.frames[0]["code"] == "bad_request"  # bağlantı açık kalır
    ok.type("Write-Output ('HA'+'LA')\r")
    ok.until_text("HALA")


def test_token_url_ve_gunluge_yazilmaz(live, caplog):
    tid = live.open()
    with caplog.at_level("INFO"):
        s = live.attach(tid)
        ready(s)
        s.type("Write-Output ('GIZ'+'LIICERIK')\r")
        s.until_text("GIZLIICERIK")
        live.call("terminal.close", {"id": tid, "force": True})
    assert TERM_TOKEN not in caplog.text and "GIZLIICERIK" not in caplog.text


# --- birim ---

def test_profil_komut_satiri_utf8_baslangici():
    assert profiles.build_argv({"command": "pwsh", "args": ["-NoLogo"]}) == [
        "pwsh", "-NoLogo", "-NoExit", "-Command", profiles.PS_INIT]
    assert profiles.build_argv({"command": "pwsh", "args": ["-NoLogo", "-NoExit", "-Command", "claude -c"]}) == [
        "pwsh", "-NoLogo", "-NoExit", "-Command", f"{profiles.PS_INIT}; claude -c"]
    assert profiles.build_argv({"command": "cmd.exe", "args": ["/k"]}) == ["cmd.exe", "/k"]


def test_ortam_proje_kimligi_yoksa_temizlenir(monkeypatch):
    monkeypatch.setenv("MASA_PROJECT_ID", "eski")
    env = profiles.build_env("t1", "l1", None, "http://127.0.0.1:8770/hook/claude")
    assert "MASA_PROJECT_ID" not in env
    assert env["MASA_TERMINAL_ID"] == "t1" and env["MASA_LAUNCH_ID"] == "l1"
    assert env["MASA_HOOK_URL"].endswith("/hook/claude")


def test_halka_tampon_bayt_siniri():
    ring = Ring(cap=10)
    for chunk in (b"abcd", b"efgh", b"ijklmn"):
        ring.append(chunk)
    assert ring.get() == b"efghijklmn" and ring.size == 10
    ring.append(b"0123456789AB")
    assert ring.get() == b"23456789AB" and ring.size == 10


def test_terminal_pid_ozelligi(tmp_path):
    from types import SimpleNamespace
    from masa_daemon.terminal.manager import Terminal

    sess = SimpleNamespace(pty=SimpleNamespace(pid=4242), exited=False, exit_code=None, last_activity_at=0)
    term = Terminal("t1", "l1", None, "pwsh", tmp_path, sess)
    assert term.pid == 4242
