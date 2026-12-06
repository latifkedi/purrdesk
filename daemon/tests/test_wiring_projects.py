"""Bağlama: P7 vault ↔ P8 git ↔ P5 terminal kökleri. Yalnız sentetik vault ve geçici git depoları."""

import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import Live, ready, write_term_toml
from masa_daemon import protocol as p
from masa_daemon import wiring
from masa_daemon.vault.poller import Poller

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
HIDDEN_NAME = "GizliSentetikAd"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *IDENT, "-C", str(cwd), *args], check=True, capture_output=True)


def make_repo(d: Path) -> Path:
    d.mkdir(parents=True)
    git(d, "init", "-q", "-b", "main")
    (d / "a.txt").write_text("x", encoding="utf-8")
    git(d, "add", "a.txt")
    git(d, "commit", "-q", "-m", "c")
    return d


def card(vault: Path, name: str, folder: str | None, sens: str | None = "E2", bump: int = 2) -> None:
    lines = ["---", "type: proje", "durum: aktif", f"id: {name.lower()}"]
    if folder is not None:
        lines.append(f"klasör: {folder}")
    if sens is not None:
        lines.append(f"sensitivity: {sens}")
    path = vault / "projeler" / name / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    before = path.stat().st_mtime_ns if path.exists() else time.time_ns()
    path.write_bytes(("\n".join([*lines, "---", f"# {name}", ""])).encode("utf-8"))
    os.utime(path, ns=(before + bump * 10**9,) * 2)


class FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        p.EVENTS[event].model_validate(data.model_dump(mode="json"))
        self.events.append((event, data))

    def updated(self, pid: str) -> list[p.ProjectDetail]:
        return [d for e, d in self.events if e == "project.updated" and d.project.id == pid]


@pytest.fixture
def world(tmp_path):
    vault, code = tmp_path / "vault", tmp_path / "code"
    (vault / "projeler").mkdir(parents=True)
    code.mkdir()
    hub = FakeHub()
    poller = Poller(vault, hub)
    terminals = SimpleNamespace(terminals={})

    def open_term(project_id: str, *, exited: bool = False) -> str:
        tid = f"t-{len(terminals.terminals) + 1}"
        terminals.terminals[tid] = SimpleNamespace(
            id=tid, project_id=project_id, session=SimpleNamespace(exited=exited)
        )
        return tid

    git_poller = wiring.connect_git(poller, SimpleNamespace(code_root=code), terminals)
    return SimpleNamespace(
        vault=vault, code=code, hub=hub, poller=poller, git=git_poller,
        terminals=terminals, open_term=open_term,
    )


# --- git hedefleri ---

def test_hedefler_yalniz_gorunur_projelerin_klasorleri(world):
    w = world
    for ad in ("alfa", "gizli", "etiketsiz"):
        make_repo(w.code / ad)
    card(w.vault, "Alfa", str(w.code / "alfa"))
    card(w.vault, "Gizli", str(w.code / "gizli"), sens="E4")
    card(w.vault, "Etiketsiz", str(w.code / "etiketsiz"), sens=None)
    card(w.vault, "Klasorsuz", None)
    card(w.vault, "Yok", str(w.code / "yok"))  # klasör diskte yok
    card(w.vault, "Goreli", "goreli\\klasor")  # göreli yol girmez
    card(w.vault, "Disari", str(w.code.parent / "disari"))  # kod kökü dışı: git hedefi olmaz
    for pid in ("alfa", "gizli", "etiketsiz", "klasorsuz", "yok", "goreli", "disari"):
        w.open_term(pid)
    w.poller.refresh()
    assert set(w.poller.folders()) == {"alfa", "yok", "disari"}
    assert set(w.git.targets()) == {"alfa", "yok"}
    asyncio.run(w.git.poll_once())  # var olmayan klasör sorun çıkarmaz
    assert w.git.get("alfa").branch == "main" and w.git.get("yok") is None


def test_git_degisince_proje_ayrintisi_guncellenir_ve_olay_yayilir(world):
    w = world
    repo = make_repo(w.code / "alfa")
    card(w.vault, "Alfa", str(repo))
    w.poller.refresh()
    w.poller.project_get(p.ProjectGetParams(project_id="alfa"))
    assert w.poller.detail("alfa").git is None  # henüz yoklanmadı

    async def run() -> None:
        await w.git.poll_once()
        await w.git.poll_once()  # değişmedi: ikinci olay yok
        (repo / "n.txt").write_text("x", encoding="utf-8")
        await w.git.poll_once()

    asyncio.run(run())
    assert [d.git.changed for d in w.hub.updated("alfa") if d.git] == [0, 1]  # git yokken yayılan ilk olay sayılmaz
    assert w.poller.detail("alfa").git.changed == 1
    assert w.poller.project_get(p.ProjectGetParams(project_id="alfa")).git.branch == "main"


def test_proje_listesi_degisince_hedefler_guncellenir(world):
    w = world
    a, b = make_repo(w.code / "a"), make_repo(w.code / "b")
    card(w.vault, "Alfa", str(a))
    w.open_term("alfa")
    w.poller.refresh()
    asyncio.run(w.git.poll_once())
    assert set(w.git.targets()) == {"alfa"}
    card(w.vault, "Beta", str(b))  # yeni proje
    w.open_term("beta")
    w.poller.refresh()
    assert set(w.git.targets()) == {"alfa", "beta"}
    card(w.vault, "Alfa", str(b), bump=4)  # klasörü değişti: eski klasörün durumu kalmaz
    w.poller.refresh()
    asyncio.run(w.git.poll_once())
    assert w.git.targets()["alfa"] == b
    assert w.git.get("alfa").worktrees[0].path.lower().replace("/", "\\") == str(b).lower()


def test_gizliye_donen_proje_git_hedefinden_ve_durumdan_kalkar(world):
    w = world
    repo = make_repo(w.code / "alfa")
    card(w.vault, "Alfa", str(repo))
    w.poller.refresh()
    w.poller.project_get(p.ProjectGetParams(project_id="alfa"))
    asyncio.run(w.git.poll_once())
    assert w.poller.detail("alfa").git is not None
    card(w.vault, "Alfa", str(repo), sens="E4", bump=4)
    w.poller.refresh()
    assert "alfa" not in w.poller.folders() and "alfa" not in w.git.targets()
    asyncio.run(w.git.poll_once())
    assert w.git.get("alfa") is None
    assert w.poller.detail("alfa") is None
    n = len(w.hub.events)
    w.poller.git_changed("alfa")  # gizli proje için git olayı yayılmaz
    assert len(w.hub.events) == n


def test_git_yalniz_acik_terminalli_ve_son_bakilan_projeyi_tarar(world):
    w = world
    for ad in ("alfa", "beta", "gama"):
        make_repo(w.code / ad)
        card(w.vault, ad.title(), str(w.code / ad))
    w.poller.refresh()
    assert w.git.targets() == {}  # hiç açık terminal veya son bakılan proje yoksa taranmaz

    w.open_term("alfa")
    w.open_term("gama", exited=True)  # kapanmış terminal hedefe girmez
    assert set(w.git.targets()) == {"alfa"}

    w.poller.project_get(p.ProjectGetParams(project_id="beta"))
    assert set(w.git.targets()) == {"alfa", "beta"}
    asyncio.run(w.git.poll_once())
    assert w.git.get("alfa") is not None and w.git.get("beta") is not None and w.git.get("gama") is None

    # Son bakılan proje değişince önceki (terminali yoksa) hedeften ve önbellekten düşer
    w.poller.project_get(p.ProjectGetParams(project_id="gama"))
    assert set(w.git.targets()) == {"alfa", "gama"}
    asyncio.run(w.git.poll_once())
    assert w.git.get("beta") is None and w.git.get("gama") is not None


def test_git_yoklayicisi_baslangic_ve_kapanis_kancalarina_bagli(tmp_path):
    from masa_daemon.app import create_app
    from masa_daemon.config import load_config
    write_term_toml(tmp_path)
    app = create_app(load_config(tmp_path, 1), "t" * 32)
    try:
        assert app.state.git.stop in app.router.on_shutdown
        assert app.state.git.start in app.router.on_startup
    finally:
        app.state.db.close()


# --- uçtan uca (gerçek daemon, gerçek pwsh) ---

@pytest.fixture
def live_vault(tmp_path):
    write_term_toml(tmp_path)
    vault, code = tmp_path / "vault", tmp_path / "code"
    make_repo(code / "alfa")
    make_repo(code / HIDDEN_NAME.lower())
    card(vault, "Alfa", str(code / "alfa"))
    card(vault, HIDDEN_NAME, str(code / HIDDEN_NAME.lower()), sens="E4")
    srv = Live(tmp_path)
    yield srv, vault, code
    srv.stop()


def wait_for(cond, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.2)
    raise AssertionError("koşul gerçekleşmedi")


def test_terminal_proje_klasorunde_acilir_ve_gizli_proje_yoklukla_ayni_hatayi_verir(live_vault, caplog):
    live, _vault, code = live_vault
    caplog.set_level(logging.DEBUG)
    ok = live.call("terminal.open", {"profile": "pwsh", "project_id": "alfa"})
    assert ok["ok"] and ok["data"]["cwd"].lower() == str((code / "alfa").resolve()).lower(), ok
    s = live.attach(ok["data"]["id"])
    ready(s)
    s.type("Write-Output ('P=' + $env:MASA_PROJECT_ID + ';')\r")
    s.until_text("P=alfa;")
    hidden = HIDDEN_NAME.lower()
    cases = (("terminal.open", {"profile": "pwsh"}),
             ("project.get", {}),
             ("terminal.open", {"profile": "pwsh", "worktree_id": "0" * 12}))
    for cmd, extra in cases:  # gizli proje ile var olmayan proje: aynı yanıt (varlık sızmaz)
        gizli = live.call(cmd, {**extra, "project_id": hidden})
        yok = live.call(cmd, {**extra, "project_id": "yok-proje"})
        assert not gizli["ok"] and not yok["ok"]
        assert gizli["error"] == yok["error"], (cmd, gizli, yok)
    assert len(live.manager.terminals) == 1
    assert hidden not in caplog.text.lower()


def test_git_durumu_proje_ayrintisinda_ve_gizli_proje_cikmaz(live_vault):
    live, _vault, _code = live_vault
    wait_for(lambda: live.call("project.get", {"project_id": "alfa"})["data"]["git"] is not None)
    assert live.call("project.get", {"project_id": "alfa"})["data"]["git"]["branch"] == "main"
    snap = live.call("snapshot", {})["data"]
    assert [x["id"] for x in snap["projects"]] == ["alfa"]
    assert HIDDEN_NAME.lower() not in str(snap).lower()
    assert live.app.state.git.get(HIDDEN_NAME.lower()) is None


def test_gorunurken_gizliye_donen_projede_acik_terminal_kalir_yenisi_acilmaz(live_vault):
    live, vault, code = live_vault
    tid = live.open(project_id="alfa")
    card(vault, "Alfa", str(code / "alfa"), sens="E4", bump=5)
    wait_for(lambda: not live.call("terminal.open", {"profile": "pwsh", "project_id": "alfa"})["ok"])
    reply = live.call("terminal.open", {"profile": "pwsh", "project_id": "alfa"})
    assert reply["error"]["code"] == "not_found"
    assert live.manager.get(tid).session.exited is False  # açık terminal kapatılmadı
    wait_for(lambda: live.app.state.git.get("alfa") is None, timeout=15)  # sonraki yoklamada git durumu da kalkar
