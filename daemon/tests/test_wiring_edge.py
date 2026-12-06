"""Bağlama denetimi: gizli/E4 sızıntısı ve klasör uç noktaları (senkron, daemon başlatmadan)."""

import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon import wiring
from masa_daemon.terminal.manager import TerminalManager
from masa_daemon.vault.poller import Poller
from test_wiring_projects import FakeHub, card, make_repo


@pytest.fixture
def world(tmp_path):
    vault, code = tmp_path / "vault", tmp_path / "code"
    (vault / "projeler").mkdir(parents=True)
    code.mkdir()
    poller = Poller(vault, FakeHub())
    cfg = SimpleNamespace(code_root=code)
    terminals = SimpleNamespace(terminals={})

    def open_term(project_id: str) -> None:
        tid = f"t-{len(terminals.terminals) + 1}"
        terminals.terminals[tid] = SimpleNamespace(
            id=tid, project_id=project_id, session=SimpleNamespace(exited=False)
        )

    git = wiring.connect_git(poller, cfg, terminals)
    return SimpleNamespace(vault=vault, code=code, poller=poller, git=git, cfg=cfg, open_term=open_term)


def _write_raw(vault, name, text):
    path = vault / "projeler" / name / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@pytest.mark.parametrize("sens_line", [
    "sensitivity: E4", "Sensitivity: e4", "\"sensitivity\": E4", "sensitivity: E4 # not",
    "sensitivity: E2, E4", "sensitivity: [E4]", "sensitivity:", "  sensitivity: E2",
])
def test_gizli_biçimler_hedef_ve_koke_girmez_crlf_dahil(world, sens_line):
    w = world
    make_repo(w.code / "g")
    w.open_term("g")
    for eol in ("\n", "\r\n"):
        text = eol.join(["---", "type: proje", "durum: aktif", "id: g", f"klasör: {w.code / 'g'}",
                         sens_line, "---", "# G", ""])
        _write_raw(w.vault, "G", text)
        w.poller.refresh()
        assert "g" not in w.poller.folders() and "g" not in w.git.targets(), (sens_line, eol)


def test_crlf_gorunur_kart_klasoru_temiz_gelir(world):
    w = world
    make_repo(w.code / "a")
    text = "\r\n".join(["---", "type: proje", "durum: aktif", "id: a", f"klasör: {w.code / 'a'}",
                         "sensitivity: E2", "---", "# A", ""])
    _write_raw(w.vault, "A", text)
    w.poller.refresh()
    assert w.poller.folders().get("a") == w.code / "a"  # sonda \r kalmamalı


def test_nokta_nokta_ve_kavsak_kod_kokunun_disina_cikamaz(world, tmp_path):
    w = world
    dis = tmp_path / "dis"
    make_repo(dis)
    card(w.vault, "Kacak", str(w.code / ".." / "dis"))
    link = w.code / "kavsak"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(dis)], check=True, capture_output=True)
    card(w.vault, "Kavsak", str(link))
    w.open_term("kacak")
    w.open_term("kavsak")
    w.poller.refresh()
    assert set(w.poller.folders()) == {"kacak", "kavsak"}
    assert w.git.targets() == {}  # ikisi de çözümlenince kod kökü dışı
    terms = TerminalManager.__new__(TerminalManager)
    terms.cfg, terms.project_roots = w.cfg, w.poller.folders
    terms.list_worktrees = lambda _r: []
    for pid in ("kacak", "kavsak"):
        with pytest.raises(Exception) as e:
            asyncio.run(terms._cwd(pid, None))
        assert getattr(e.value, "code", "") == "forbidden_cwd", pid


def test_ayni_klasor_iki_projede_ve_git_olmayan_klasor(world):
    w = world
    repo = make_repo(w.code / "ortak")
    plain = w.code / "duz"
    plain.mkdir()
    card(w.vault, "Bir", str(repo))
    card(w.vault, "Iki", str(repo))
    card(w.vault, "Duz", str(plain))
    w.open_term("bir")
    w.open_term("iki")
    w.open_term("duz")
    w.poller.refresh()
    asyncio.run(w.git.poll_once())
    # W1-A: aynı klasörü paylaşan ikinci kart (sıralamada sonra gelen) elenir; ilk kart git durumunu taşır.
    assert w.git.get("bir").branch == "main"
    assert w.git.get("iki") is None
    assert [x.id for x in w.poller.projects()].count("iki") == 0
    assert w.git.get("duz") is None
    assert w.poller.detail("duz").git is None
    assert isinstance(w.poller.detail("bir"), p.ProjectDetail)


def test_klasor_silinince_git_durumu_kalkar(world):
    import shutil
    w = world
    repo = make_repo(w.code / "r")
    card(w.vault, "R", str(repo))
    w.open_term("r")
    w.poller.refresh()
    asyncio.run(w.git.poll_once())
    assert w.git.get("r") is not None
    shutil.rmtree(repo, onerror=lambda f, path, _e: (__import__("os").chmod(path, 0o700), f(path)))
    asyncio.run(w.git.poll_once())
    assert w.git.get("r") is None


def test_silinmis_proje_klasorunde_terminal_acilmaz_ve_kayit_birakmaz(tmp_path):
    from conftest import Live, write_term_toml
    write_term_toml(tmp_path)
    vault, code = tmp_path / "vault", tmp_path / "code"
    card(vault, "Yok", str(code / "yok"))
    srv = Live(tmp_path)
    try:
        reply = srv.call("terminal.open", {"profile": "pwsh", "project_id": "yok"})
        assert not reply["ok"], reply
        assert len(srv.manager.terminals) == 0
    finally:
        srv.stop()
