"""`worktree.check`: gerçek süreçle; kabuk yerine Python kullanılır (sonuç kuralları kabuktan bağımsız)."""

import asyncio
import shutil
import sys
import time

import pytest

from masa_daemon import protocol as p
from masa_daemon.git import worktree_check as wk
from masa_daemon.ws_control import ControlError
from test_worktree_merge import dal, repo, svc_for  # noqa: F401 - fixture'lar

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git yok")


@pytest.fixture(autouse=True)
def python_kabuk(monkeypatch):
    monkeypatch.setattr(wk, "_argv", lambda command: [sys.executable, "-c", command])


async def _wid(svc) -> str:
    items = (await svc.list(p.WorktreeListParams(project_id="alfa"))).items
    return next(i.id for i in items if i.branch == "is/bir")


async def _iste(svc, wid: str, action: str, command: str | None = None) -> p.WorktreeCheckResult:
    return await svc.check(p.WorktreeCheckParams(project_id="alfa", worktree_id=wid, action=action, command=command))


async def _bitir(svc, wid: str, command: str) -> p.WorktreeCheckResult:
    r = await _iste(svc, wid, "run", command)
    while r.state == "running":
        r = await _iste(svc, wid, "status")
    return r


def test_gecen_ve_dusen_komut_worktree_klasorunde_kosar(repo, dal):  # noqa: F811
    async def go():
        svc = svc_for(repo)
        wid = await _wid(svc)
        assert (await _iste(svc, wid, "status")).state == "idle"
        ok = await _bitir(svc, wid, "import os; print(os.path.basename(os.getcwd()), 'çş')")
        assert (ok.ok, ok.exit_code, ok.output) == (True, 0, "is çş") and ok.finished_at
        bad = await _bitir(svc, wid, "import sys; print('API_KEY=' + 'sk-ant-' + 'a' * 40); sys.exit(3)")
        assert (bad.ok, bad.exit_code) == (False, 3) and "a" * 40 not in bad.output
        assert (await _iste(svc, wid, "status")).exit_code == 3  # pencere kapanıp açılınca son sonuç görünür
    asyncio.run(go())


def test_durdurulan_ve_suresi_dolan_kosu(repo, dal, monkeypatch):  # noqa: F811
    monkeypatch.setattr("masa_daemon.worktree_api.CREATE_WAIT_S", 0.3)

    async def go():
        svc = svc_for(repo)
        wid = await _wid(svc)
        assert (await _iste(svc, wid, "run", "import time; time.sleep(60)")).state == "running"
        with pytest.raises(ControlError) as e:
            await _iste(svc, wid, "run", "print(1)")
        assert e.value.message_code == "worktree_check_running"
        with pytest.raises(ControlError) as e:  # koşan komutun klasörü silinmez
            await svc.remove(p.WorktreeRemoveParams(project_id="alfa", worktree_id=wid))
        assert e.value.message_code == "worktree_check_running" and dal.is_dir()
        t0 = time.monotonic()
        r = await _iste(svc, wid, "stop")
        while r.state == "running":
            r = await _iste(svc, wid, "status")
        assert (r.stopped, r.ok, r.exit_code) == (True, False, None) and time.monotonic() - t0 < 10
    asyncio.run(go())
    out = wk.CheckRun(str(dal), "import time; print('son satır', flush=True); time.sleep(60)", timeout_s=1).run()
    assert (out.timed_out, out.stopped, out.ok, out.output) == (True, False, False, "son satır")


def test_daemon_kapanirken_suren_kontrol_durur(repo, dal, monkeypatch):  # noqa: F811
    monkeypatch.setattr("masa_daemon.worktree_api.CREATE_WAIT_S", 0.3)

    async def go():
        svc = svc_for(repo)
        wid = await _wid(svc)
        await _iste(svc, wid, "run", "import time; time.sleep(60)")
        await svc.stop_checks()
        assert (await _iste(svc, wid, "status")).stopped
    asyncio.run(go())


def test_ortam_ajan_anahtari_ve_masa_degiskeni_tasimaz(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "gizli")
    monkeypatch.setenv("MASA_TOKEN", "gizli")
    env = wk._env()
    assert env["CI"] == "true" and "gizli" not in env.values()
    assert not [k for k in env if k.upper().startswith("MASA_")]
