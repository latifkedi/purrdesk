"""Arkadaş önizlemesi: temiz kurulumda klasör düşüşü, varsayılan kod kökü oluşturma, sihirbaz sonrası yeniden başlatma."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon.config import ensure_default_dirs, load_config
from masa_daemon.setup.service import SetupService
from masa_daemon.terminal.manager import TerminalManager
from masa_daemon.ws_control import ControlError


def _cfg(tmp_path: Path, body: str):
    (tmp_path / "masa.toml").write_text(body, encoding="utf-8")
    return load_config(tmp_path, port=1)


def test_chef_cwd_var_olan_ilk_klasore_duser(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, '[paths]\nvault_root = "vault"\ncode_root = "code"\n')
    assert not cfg.vault_root.exists() and not cfg.code_root.exists()
    assert cfg.chef_cwd == Path.home()  # hiçbiri yok: ev dizini
    cfg.code_root.mkdir()
    assert cfg.chef_cwd == cfg.code_root  # vault yok: kod kökü
    cfg.vault_root.mkdir()
    assert cfg.chef_cwd == cfg.vault_root
    (cfg.code_root / "yonetim").mkdir()
    assert cfg.chef_cwd == cfg.code_root / "yonetim"


def test_varsayilan_kod_koku_kurulum_altinda_olusur(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, '[paths]\nvault_root = "vault"\ncode_root = "code"\n')
    assert ensure_default_dirs(cfg) == [cfg.code_root]
    assert cfg.code_root.is_dir() and not cfg.vault_root.exists()  # vault'u sihirbaz kurar


def test_kurulum_disindaki_kod_kokune_dokunulmaz(tmp_path: Path) -> None:
    kok = tmp_path / "kurulum"
    kok.mkdir()
    cfg = _cfg(kok, '[paths]\ncode_root = "../disarida"\n')
    assert ensure_default_dirs(cfg) == []
    assert not (tmp_path / "disarida").exists()


def test_olmayan_klasor_bulunamadi_iletisi(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, '[paths]\nvault_root = "vault"\ncode_root = "code"\n')
    hub = SimpleNamespace(publish=lambda *a, **k: None, register=lambda *a, **k: None)
    mgr = TerminalManager.__new__(TerminalManager)
    mgr.cfg = SimpleNamespace(chef_cwd=tmp_path / "yok", vault_root=tmp_path / "yok", code_root=cfg.code_root)
    mgr.locked_paths = set()
    mgr.hub = hub
    with pytest.raises(ControlError) as ei:
        asyncio.run(mgr._cwd(None, None))
    assert ei.value.code == "not_found"
    assert "bulunamadı" in str(ei.value.message) and "izinli" not in str(ei.value.message)


def test_klasorsuz_proje_karti_ayri_hata_iletisi(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, '[paths]\nvault_root = "vault"\ncode_root = "code"\n')
    mgr = TerminalManager.__new__(TerminalManager)
    mgr.cfg = SimpleNamespace(chef_cwd=tmp_path, vault_root=tmp_path, code_root=cfg.code_root)
    mgr.locked_paths = set()
    mgr.project_roots = dict
    mgr.project_names = lambda: {"ornek-proje": "Ornek Proje"}
    with pytest.raises(ControlError) as ei:
        asyncio.run(mgr._cwd("ornek-proje", None))
    assert ei.value.code == "not_found"
    assert "klasör tanımlı değil" in str(ei.value.message).lower()

    with pytest.raises(ControlError) as ei2:
        asyncio.run(mgr._cwd("hic-yok", None))
    assert ei2.value.code == "not_found"
    assert str(ei2.value.message) == "proje yok"


@pytest.mark.parametrize(("managed", "running", "beklenen"), [(True, False, True), (True, True, False), (False, False, False)])
def test_sihirbaz_sonrasi_kendini_yeniden_baslatma(tmp_path: Path, managed: bool, running: bool, beklenen: bool) -> None:
    exits: list[int] = []
    hub = SimpleNamespace(managed=managed, request_exit=lambda: exits.append(1), publish=lambda *a, **k: None)
    svc = SetupService(hub, tmp_path)
    svc.terminals_running = lambda: running

    async def run() -> bool:
        ok = svc._schedule_self_restart()
        await asyncio.sleep(1.2)
        return ok

    assert asyncio.run(run()) is beklenen
    assert bool(exits) is beklenen


def test_calisan_rutin_varken_daemon_kendini_yeniden_baslatmaz(tmp_path: Path) -> None:
    from masa_daemon.setup.service import setup_setup

    kayit = SimpleNamespace(managed=True, register=lambda *a, **k: None, publish=lambda *a, **k: None)
    rutinler = SimpleNamespace(running=True)
    app = SimpleNamespace(state=SimpleNamespace(hub=kayit, config=SimpleNamespace(data_dir=tmp_path),
                                                terminals=SimpleNamespace(terminals={}), routines=rutinler),
                          router=SimpleNamespace(add_event_handler=lambda *a: None))
    svc = setup_setup(app)
    assert svc.terminals_running() is True and svc._schedule_self_restart() is False
    rutinler.running = False
    assert svc.terminals_running() is False


def test_sihirbaz_sonrasi_exit_aninda_terminal_acilinca_ertelenir(tmp_path: Path) -> None:
    exits: list[int] = []
    running = False
    hub = SimpleNamespace(managed=True, request_exit=lambda: exits.append(1), publish=lambda *a, **k: None)
    svc = SetupService(hub, tmp_path)
    svc.terminals_running = lambda: running

    async def run() -> bool:
        nonlocal running
        ok = svc._schedule_self_restart()
        assert ok is True
        await asyncio.sleep(0.2)
        running = True  # 1.0s dolmadan kullanıcı yeni terminal açtı
        await asyncio.sleep(1.0)
        return ok

    assert asyncio.run(run()) is True
    assert exits == []
    assert svc.restart_needed is True


def test_sihirbaz_submit_managed_restart_needed_false(tmp_path: Path) -> None:
    from masa_daemon.protocol import SetupWizardSubmitParams

    exits: list[int] = []
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    code_dir = tmp_path / "code"
    cfg = _cfg(tmp_path, '[paths]\nvault_root = "vault"\ncode_root = "code"\n')
    hub = SimpleNamespace(managed=True, request_exit=lambda: exits.append(1), publish=lambda *a, **k: None)
    svc = SetupService(hub, tmp_path / "data", detect=lambda _t: {"state": "yok", "version": None, "path": None}, config=cfg)
    svc.terminals_running = lambda: False

    params = SetupWizardSubmitParams(
        lang="tr", user_name="Test", vault_root=str(vault_dir), code_root=str(code_dir),
        selected_tools=[], skill_profile="minimal", link_instructions=False, agent_isolation=False,
    )

    async def run():
        st = await svc.cmd_wizard_submit(params)
        await asyncio.sleep(1.2)
        return st

    st = asyncio.run(run())
    assert st.config is not None and st.config.restart_needed is False
    assert exits == [1]
