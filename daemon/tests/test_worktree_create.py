"""`worktree.create` / `worktree.branches`: gerçek geçici git depolarıyla. Var olan hiçbir dal, klasör ya da dosya
değişmemeli; reddedilen istek iz bırakmamalı."""

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from masa_daemon import auth, protocol as p
from masa_daemon import worktree_api as api
from masa_daemon.git import worktree_create as wc
from masa_daemon.git import worktrees as wt
from masa_daemon.worktree_api import WorktreeService
from masa_daemon.ws_control import ControlError


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8")


def commit(repo: Path, name="f.txt", text="x\n", msg="ilk") -> None:
    (repo / name).write_text(text, "utf-8")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path) -> Path:
    r = tmp_path / "kod alanı" / "alfa proje çö"
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "master")
    commit(r)
    return r


def make(repo: Path, pid="Alfa Proje", code_root=None) -> WorktreeService:
    return WorktreeService(SimpleNamespace(code_root=code_root or repo.parent),
                           SimpleNamespace(terminals={}, locked_paths=set()), lambda: {pid: repo})


async def finish(svc, branch, base=None, pid="Alfa Proje"):
    prm = p.WorktreeCreateParams(project_id=pid, branch=branch, base=base)
    while (r := await svc.create(prm)).state == "running":
        await asyncio.sleep(0.05)
    return r


def create(svc, branch, base=None, pid="Alfa Proje"):
    return asyncio.run(finish(svc, branch, base, pid))


def state(repo: Path) -> str:
    return (git(repo, "for-each-ref").stdout + git(repo, "worktree", "list", "--porcelain").stdout
            + git(repo, "status", "--porcelain").stdout)


def test_olusturur_yolu_daemon_secer_ve_listede_gorunur(repo):
    svc = make(repo)
    r = create(svc, "özellik/Şef-ığ")
    assert r.state == "done" and r.reason is None
    path = Path(r.path)
    assert path.is_dir() and path.name == "ozellik-sef-ig"
    assert path.resolve().is_relative_to((repo.parent / ".worktrees").resolve())
    assert str(path).isprintable() and path.name.isascii()
    item = next(i for i in wt.collect(repo).items if i.id == r.worktree_id)
    assert item.branch == "özellik/Şef-ığ" and item.changed == 0 and not item.locked
    assert git(repo, "status", "--porcelain").stdout == ""  # ana klasör kirlenmedi
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "master"
    assert svc.terminals.locked_paths == set()


def test_taban_secilen_yerel_daldir(repo):
    git(repo, "checkout", "-q", "-b", "gelistirme")
    commit(repo, "g.txt")
    git(repo, "checkout", "-q", "master")
    svc = make(repo)
    assert (Path(create(svc, "a", "gelistirme").path) / "g.txt").exists()
    assert not (Path(create(svc, "b").path) / "g.txt").exists()  # varsayılan: ana klasörün dalı
    out = asyncio.run(svc.branches(p.WorktreeBranchesParams(project_id="Alfa Proje")))
    assert set(out.branches) == {"master", "gelistirme", "a", "b"} and out.default == "master" and not out.truncated


@pytest.mark.parametrize("bad", [
    "-f", "--force", "-b", "a b", "a..b", "a~1", "a^", "a:b", "a\\b", "a?", "a*", "a[", "/a", "a/", "a//b", ".a",
    "a.lock", "a.", "a./b", "@", "@{-1}", "HEAD", "head", "refs/heads/x", "a\nb", "a\x00b", "a\u202eb", "a\u00a0b",
    "nul", "x/CON", "com1.txt", "a|b", 'a"b', "a<b", "f" * 40, "x" * 121, " a", "a ",
])
def test_gecersiz_dal_adi_reddedilir_iz_kalmaz(repo, bad):
    once = state(repo)
    r = create(make(repo), bad)
    assert (r.state, r.reason) == ("refused", "bad_name")
    assert state(repo) == once and not (repo.parent / ".worktrees").exists()


@pytest.mark.parametrize("base", ["-f", "--orphan", "yok", "master~0", "HEAD", "refs/heads/master", "etiket"])
def test_taban_yalniz_yerel_dal_olabilir(repo, base):
    git(repo, "tag", "etiket")
    once = state(repo)
    assert create(make(repo), "yeni", base).reason == "base_missing"
    assert state(repo) == once


def test_var_olan_dal_ve_cakisan_ad(repo):
    git(repo, "branch", "Var/Olan")
    once = state(repo)
    svc = make(repo)
    assert create(svc, "Var/Olan").reason == "exists"
    assert create(svc, "var/olan").reason == "exists"  # Windows dosya sistemi harf ayırmaz
    assert create(svc, "var").reason == "conflict"
    assert create(svc, "Var/Olan/alt").reason == "conflict"
    assert state(repo) == once


def test_ayni_klasor_adina_dusen_dallar_ve_dolu_klasor(repo):
    svc = make(repo)
    a, b = create(svc, "x/y"), create(svc, "x-y")
    assert a.state == b.state == "done" and a.path != b.path
    parent = Path(a.path).parent
    (parent / "dolu").mkdir()
    (parent / "dolu" / "not.txt").write_text("benim", "utf-8")
    (parent / f"dolu-{wc._tag('dolu')}").write_text("dosya", "utf-8")
    assert create(svc, "dolu").reason == "path_exists"
    assert (parent / "dolu" / "not.txt").read_text("utf-8") == "benim"
    assert git(repo, "branch", "--list", "dolu").stdout == ""


def test_kapsayici_baglanti_ile_disari_cikamaz(repo, tmp_path):
    dis = tmp_path / "dis"
    dis.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(repo.parent / ".worktrees"), str(dis)], check=True, capture_output=True)
    assert create(make(repo), "a").reason == "path_blocked"
    assert list(dis.iterdir()) == [] and git(repo, "branch", "--list", "a").stdout == ""


def test_kapsayici_dosyaysa_dokunulmaz(repo):
    (repo.parent / ".worktrees").write_text("benim", "utf-8")
    assert create(make(repo), "a").reason == "path_blocked"
    assert (repo.parent / ".worktrees").read_text("utf-8") == "benim"


def test_proje_kimligi_yol_kacisi_yapamaz(repo):
    r = create(make(repo, "../../kaç"), "a", pid="../../kaç")
    assert Path(r.path).resolve().is_relative_to((repo.parent / ".worktrees").resolve())


def test_commitsiz_depo_ve_ayrik_head(tmp_path, repo):
    bos = tmp_path / "kod alanı" / "bos"
    bos.mkdir()
    git(bos, "init", "-q", "-b", "master")
    assert create(make(bos), "a").reason == "no_commits"
    git(repo, "checkout", "-q", "--detach")
    commit(repo, "ayrik.txt")
    r = create(make(repo), "a")
    assert (Path(r.path) / "ayrik.txt").exists()  # ayrık HEAD'de taban o anki commit


def test_kod_koku_depoysa_ana_depo_temiz_kalir(tmp_path):
    kok = tmp_path / "tekdepo"
    (kok / "paket").mkdir(parents=True)
    git(kok, "init", "-q", "-b", "master")
    commit(kok)
    r = create(make(kok / "paket", code_root=kok), "a")
    assert r.state == "done"
    assert git(kok, "status", "--porcelain").stdout == ""


def test_depo_kancasi_calismaz(repo):
    iz = repo.parent / "iz.txt"
    for ad in ("post-checkout", "reference-transaction"):
        (repo / ".git" / "hooks" / ad).write_text(f"#!/bin/sh\necho {ad} >> '{iz.as_posix()}'\n", "utf-8", newline="\n")
    assert create(make(repo), "a").state == "done"
    assert not iz.exists()
    git(repo, "checkout", "-q", "-b", "elle")  # kanca gerçekten çalışır durumda
    assert iz.exists()


def test_checkout_hatasinda_acilan_dal_geri_alinir(repo):
    (repo / ".gitattributes").write_text("*.bin filter=bozuk\n", "utf-8")
    git(repo, "add", ".gitattributes")
    commit(repo, "a.bin")
    git(repo, "config", "filter.bozuk.smudge", "exit 1")
    git(repo, "config", "filter.bozuk.clean", "cat")
    git(repo, "config", "filter.bozuk.required", "true")
    once = state(repo)
    r = create(make(repo), "a")
    assert (r.state, r.reason) == ("refused", "failed") and r.detail
    assert state(repo) == once


def test_uzun_surerse_running_doner_soket_beklemez_ayni_istek_sonucu_alir(repo, monkeypatch):
    (repo / ".gitattributes").write_text("*.bin filter=yavas\n", "utf-8")
    git(repo, "add", ".gitattributes")
    commit(repo, "a.bin")
    git(repo, "config", "filter.yavas.smudge", "sleep 3; cat")
    monkeypatch.setattr(api, "CREATE_WAIT_S", 0.8)
    svc = make(repo)
    prm = p.WorktreeCreateParams(project_id="Alfa Proje", branch="yavas")

    async def akis():
        ilk = await svc.create(prm)
        kilitler = set(svc.terminals.locked_paths)
        with pytest.raises(ControlError) as baska:  # eşzamanlı ikinci oluşturma ve silme hemen reddedilir
            await svc.create(p.WorktreeCreateParams(project_id="Alfa Proje", branch="ikinci"))
        with pytest.raises(ControlError) as sil:
            await svc.remove(p.WorktreeRemoveParams(project_id="Alfa Proje", worktree_id="x"))
        return ilk, kilitler, baska.value.code, sil.value.code, await finish(svc, "yavas")

    ilk, kilitler, baska, sil, son = asyncio.run(akis())
    assert ilk.state == "running" and len(kilitler) == 1 and (baska, sil) == ("busy", "busy")
    assert son.state == "done" and (Path(son.path) / "a.bin").exists()
    assert svc.terminals.locked_paths == set() and svc._creates == {}


def test_zaman_asiminda_yarim_kalan_silinmez(repo, monkeypatch):
    (repo / ".gitattributes").write_text("*.bin filter=yavas\n", "utf-8")
    git(repo, "add", ".gitattributes")
    commit(repo, "a.bin")
    git(repo, "config", "filter.yavas.smudge", "sleep 30; cat")
    monkeypatch.setattr(wc, "CREATE_TIMEOUT_S", 2)
    r = create(make(repo), "yavas")
    assert (r.state, r.reason) == ("refused", "timeout_partial")
    assert git(repo, "branch", "--list", "yavas").stdout.strip()


def test_geri_alma_ilerlemis_dala_ve_kullanilan_dala_dokunmaz(repo):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "-b", "ilerledi")
    commit(repo, "yeni.txt")
    git(repo, "checkout", "-q", "master")
    yok = repo.parent / "yok"
    assert wc._undo_branch(str(repo), "ilerledi", sha, yok) is False
    assert wc._undo_branch(str(repo), "master", sha, yok) is False
    assert {"ilerledi", "master"} <= set(wc.local_branches(str(repo)))


def test_ust_sinir(repo, monkeypatch):
    monkeypatch.setattr(wt, "MAX_ITEMS", 2)
    svc = make(repo)
    assert create(svc, "a").state == "done"
    assert create(svc, "b").reason == "limit"


def test_bilinmeyen_silinmis_ve_kok_disi_proje(repo, tmp_path):
    svc = make(repo)
    with pytest.raises(ControlError) as e:
        create(svc, "a", pid="yok")
    assert e.value.code == "not_found"
    with pytest.raises(ControlError) as e:
        create(make(repo, code_root=tmp_path / "baska"), "a")
    assert e.value.code == "forbidden_cwd"
    shutil.move(repo, tmp_path / "tasindi")
    assert create(svc, "a").reason == "failed"
    assert not os.path.exists(repo)


def test_yol_alani_yok_ve_okuma_tokenina_kapali():
    with pytest.raises(ValidationError):
        p.WorktreeCreateParams(project_id="a", branch="b", path="C:\\x")
    assert not {"worktree.create", "worktree.branches"} & auth.READ_COMMANDS


def test_gercek_sokette_olusturur_ve_okuma_tokeni_giremez(tmp_path, caplog):
    """Uçtan uca: gerçek uygulama + kontrol soketi. Günlüğe dal adı ve yol düşmez."""
    from starlette.testclient import TestClient

    from masa_daemon.app import create_app
    from masa_daemon.config import load_config

    caplog.set_level("DEBUG", logger="masa")
    vault, repo = tmp_path / "vault", tmp_path / "code" / "alfa"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "master")
    commit(repo)
    card = vault / "projeler" / "Alfa" / "Alfa.md"
    card.parent.mkdir(parents=True)
    card.write_text(f"---\ntype: proje\ndurum: aktif\nid: alfa\nklasör: {repo}\nsensitivity: E2\n---\n# Alfa\n", "utf-8")
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', "utf-8")
    app = create_app(load_config(tmp_path, 8770), "t0k")
    app.state.hub.read_token = "oku"
    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        def baglan(ws, token):
            ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
            assert ws.receive_json()["ok"] is True

        def soket():
            return client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"})

        def iste(ws, cmd, data):
            ws.send_text(json.dumps({"v": 1, "id": "1", "cmd": cmd, "data": data}))
            while (m := ws.receive_json()).get("id") != "1":
                pass
            return m

        pid = next(iter(app.state.vault.folders()))
        istek = {"project_id": pid, "branch": "gizliad/x"}
        with soket() as ro:
            baglan(ro, "oku")
            assert iste(ro, "worktree.create", istek)["error"]["code"] == "unauthorized"
        with soket() as ws:
            baglan(ws, "t0k")
            while (r := iste(ws, "worktree.create", istek))["data"]["state"] == "running":
                pass
            assert r["data"]["state"] == "done"
            items = iste(ws, "worktree.list", {"project_id": pid})["data"]["items"]
            assert r["data"]["worktree_id"] in {i["id"] for i in items}
    assert "gizliad" not in caplog.text


# --- bağımlılık klasörlerini bağlama ---

def _baglantili(tmp: Path) -> bool:
    return tmp.is_symlink() or os.path.isjunction(tmp)


def _bagla(svc, branch, link=True):
    async def go():
        prm = p.WorktreeCreateParams(project_id="Alfa Proje", branch=branch, link_deps=link)
        while (r := await svc.create(prm)).state == "running":
            await asyncio.sleep(0.05)
        return r
    return asyncio.run(go())


@pytest.fixture
def bagimli(repo) -> Path:
    """Kökte .venv, ui/ altında node_modules (yok sayılan); izlenen `paket/venv` klasörü bağlanmaz."""
    (repo / "ui").mkdir()
    (repo / "paket" / "venv").mkdir(parents=True)
    (repo / "ui" / "a.ts").write_text("1", "utf-8")
    (repo / "paket" / "venv" / "izlenen.txt").write_text("1", "utf-8")
    (repo / ".gitignore").write_text("node_modules\n.venv\n", "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "iki")
    (repo / "ui" / "node_modules" / "react").mkdir(parents=True)
    (repo / "ui" / "node_modules" / "react" / "index.js").write_text("x", "utf-8")
    (repo / ".venv" / "Lib" / "site-packages").mkdir(parents=True)
    return repo


def test_bagimliliklar_istenince_baglanir_ve_worktree_temiz_kalir(bagimli):
    r = _bagla(make(bagimli), "a")
    assert (r.state, r.linked, r.link_skipped) == ("done", [".venv", "ui/node_modules"], [])
    wtp = Path(r.path)
    assert _baglantili(wtp / "ui" / "node_modules") and _baglantili(wtp / ".venv")
    assert (wtp / "ui" / "node_modules" / "react" / "index.js").read_text("utf-8") == "x"
    assert not _baglantili(wtp / "paket" / "venv")
    assert git(wtp, "status", "--porcelain").stdout == ""
    # Silme bağlantıyı ayırır, ana klasörün paketleri durur
    out = wt.remove_worktree(str(bagimli), r.path, "a")
    assert out.removed and not wtp.exists()
    assert (bagimli / "ui" / "node_modules" / "react" / "index.js").exists()
    assert (bagimli / ".venv" / "Lib" / "site-packages").is_dir()


def test_istenmezse_baglanmaz(bagimli):
    r = _bagla(make(bagimli), "a", link=False)
    assert (r.linked, r.link_skipped) == ([], []) and not os.path.lexists(Path(r.path) / ".venv")


def test_ana_klasorun_koduna_donen_bagimlilik_atlanir(bagimli):
    """Düzenlenebilir kurulum: worktree sessizce ana klasörün kodunu çalıştırmasın."""
    (bagimli / ".venv" / "Lib" / "site-packages" / "__editable__.alfa-1.0.pth").write_text(str(bagimli), "utf-8")
    r = _bagla(make(bagimli), "a")
    assert (r.linked, r.link_skipped) == (["ui/node_modules"], [".venv"])
    assert not os.path.lexists(Path(r.path) / ".venv")


def test_calisma_alani_baglantisi_olan_node_modules_atlanir(bagimli):
    from masa_daemon.git import worktree_link as wl

    wl._make_link(str(bagimli / "ui" / "node_modules" / "react"), str(bagimli / "ui" / "node_modules" / "takma"))
    assert not wl._points_back(str(bagimli), str(bagimli / "ui" / "node_modules"))  # kendi içine bağlantı (pnpm) sorun değil
    (bagimli / "ui" / "node_modules" / "@alfa").mkdir()
    wl._make_link(str(bagimli / "paket"), str(bagimli / "ui" / "node_modules" / "@alfa" / "paket"))
    r = _bagla(make(bagimli), "a")
    assert (r.linked, r.link_skipped) == ([".venv"], ["ui/node_modules"])


def test_yok_sayilmayan_ya_da_dalda_olmayan_klasor_baglanmaz(bagimli):
    (bagimli / "yeni" / "node_modules").mkdir(parents=True)  # `yeni/` commit'li değil: worktree'de üst klasör yok
    (bagimli / "ui" / "venv").mkdir()  # yok sayılmıyor
    r = _bagla(make(bagimli), "a")
    assert r.linked == [".venv", "ui/node_modules"] and r.link_skipped == []
    assert not (Path(r.path) / "yeni").exists() and not os.path.lexists(Path(r.path) / "ui" / "venv")


def test_baglama_hatasi_worktree_yi_bozmaz(bagimli, monkeypatch):
    from masa_daemon.git import worktree_link as wl

    def patla(*_a):
        raise OSError("izin yok")

    monkeypatch.setattr(wl, "_make_link", patla)
    r = _bagla(make(bagimli), "a")
    assert (r.state, r.linked, r.link_skipped) == ("done", [], [".venv", "ui/node_modules"])
    monkeypatch.setattr(wl, "candidates", patla)
    r = _bagla(make(bagimli), "b")
    assert (r.state, r.linked) == ("done", [])


# --- .env ve .worktreeinclude dosyalarını kopyalama ---

def _kopyala(svc, branch):
    async def go():
        prm = p.WorktreeCreateParams(project_id="Alfa Proje", branch=branch, copy_env=True)
        while (r := await svc.create(prm)).state == "running":
            await asyncio.sleep(0.05)
        return r
    return asyncio.run(go())


@pytest.fixture
def yerelli(bagimli) -> Path:
    (bagimli / ".gitignore").write_text("node_modules\n.venv\n.env*\n!.env.example\nyerel/*.json\n", "utf-8")
    (bagimli / ".worktreeinclude").write_text("yerel/*.json\nui/a.ts\n", "utf-8")
    (bagimli / ".env.example").write_text("ANAHTAR=", "utf-8")
    (bagimli / "yerel").mkdir()
    (bagimli / "yerel" / "not.txt").write_text("1", "utf-8")
    git(bagimli, "add", "-A")
    git(bagimli, "commit", "-q", "-m", "uc")
    (bagimli / ".env").write_text("ANAHTAR=1", "utf-8")
    (bagimli / "ui" / ".env.local").write_text("B=2", "utf-8")
    (bagimli / "ui" / "node_modules" / "react" / ".env").write_text("alma", "utf-8")
    (bagimli / "yerel" / "ayar.json").write_text("{}", "utf-8")
    return bagimli


def test_env_ve_listedeki_dosyalar_kopyalanir_ve_silmeyi_engellemez(yerelli):
    r = _kopyala(make(yerelli), "a")
    assert (r.state, r.linked, r.copied, r.copy_skipped) == ("done", [], [".env", "ui/.env.local", "yerel/ayar.json"], [])
    w = Path(r.path)
    assert (w / ".env").read_text("utf-8") == "ANAHTAR=1" and not (w / ".env").is_symlink()
    assert git(w, "status", "--porcelain").stdout == ""
    # Worktree'de değiştirilen kopya tek nüshadır: silme reddedilir. Ana klasördekiyle aynıysa kayıp yoktur.
    (w / ".env").write_text("ANAHTAR=2", "utf-8")
    assert wt.valuable_ignored(str(w), str(yerelli)) == [".env"]
    with pytest.raises(wt.GitError):
        wt.remove_worktree(str(yerelli), r.path, "a")
    (w / ".env").write_text("ANAHTAR=1", "utf-8")
    assert wt.remove_worktree(str(yerelli), r.path, "a").removed and not w.exists()
    assert (yerelli / ".env").read_text("utf-8") == "ANAHTAR=1"


def test_env_istenmezse_ya_da_yok_sayilmiyorsa_kopyalanmaz(yerelli):
    r = _bagla(make(yerelli), "a", link=False)
    assert r.copied == [] and not (Path(r.path) / ".env").exists()
    (yerelli / ".gitignore").write_text("node_modules\n.venv\n", "utf-8")  # commit'siz: dalda hâlâ yok sayılıyor
    r = _kopyala(make(yerelli), "b")
    assert r.copied == [] and not (Path(r.path) / ".env").exists()


def test_env_kopyasi_yarida_kalirsa_iz_birakmaz(yerelli, monkeypatch):
    from masa_daemon.git import worktree_link as wl

    def patla(*_a):
        raise OSError("disk dolu")

    monkeypatch.setattr(wl.shutil, "copyfileobj", patla)
    r = _kopyala(make(yerelli), "a")
    assert r.state == "done" and r.copied == [] and ".env" in r.copy_skipped
    assert not (Path(r.path) / ".env").exists()
