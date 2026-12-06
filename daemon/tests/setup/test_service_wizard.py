"""U3 Commit 4 testleri: SetupService sihirbaz RPC'leri, durum.json entegrasyonu, codex/gemini ve çift açılış."""

from __future__ import annotations

import asyncio
import functools
import json
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.config import load_config
from masa_daemon.setup import detect as det
from masa_daemon.setup import wizard
from masa_daemon.setup.service import SetupService
from masa_daemon.ws_control import ControlError
from u3_yardimci import snapshot_sha256


def arun(fn):
    @functools.wraps(fn)
    def wrapper(*a, **k):
        return asyncio.run(fn(*a, **k))
    wrapper.__signature__ = __import__("inspect").signature(fn)
    return wrapper


class _Hub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _make_svc(tmp_path: Path, *, vault: str = "yok", code: str = "yok-kod") -> SetupService:
    root = tmp_path / "kurulum"
    root.mkdir(exist_ok=True)
    (root / "masa.toml").write_text(
        f'[paths]\nvault_root = "{vault}"\ncode_root = "{code}"\ndata_dir = "data"\n',
        encoding="utf-8",
    )
    cfg = load_config(root)
    return SetupService(
        _Hub(),
        cfg.data_dir,
        detect=lambda t: {"state": "kurulu" if t == "claude" else "yok", "version": "2.1.0" if t == "claude" else None, "path": None},
        config=cfg,
    )


def test_detect_supports_codex_and_gemini(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "npm").mkdir(parents=True)
    (tmp_path / "npm" / "codex.cmd").write_text("@echo off\n", encoding="utf-8")
    (tmp_path / "npm" / "gemini.cmd").write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "yok"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "yok"))
    monkeypatch.setattr(det.shutil, "which", lambda _n: None)
    monkeypatch.setattr(det, "run_version", lambda _p: "1.2.3")

    c = det.detect("codex")
    g = det.detect("gemini")
    assert c["state"] == "kurulu" and c["version"] == "1.2.3" and c["path"].endswith("codex.cmd")
    assert g["state"] == "kurulu" and g["version"] == "1.2.3" and g["path"].endswith("gemini.cmd")


@arun
async def test_wizard_rpc_empty_vault_full_flow(tmp_path: Path, empty_vault: Path, mock_code_dir: Path) -> None:
    """Boş klasör -> inspect -> scan -> submit -> iskelet + kartlar + masa.local.toml + durum.json."""
    svc = _make_svc(tmp_path)

    ins = await svc.cmd_inspect_vault(p.SetupInspectVaultParams(path=str(empty_vault)))
    assert ins.mode == "yeni_iskelet" and ins.can_write is True

    scanned = await svc.cmd_scan_code_projects(
        p.SetupScanCodeParams(code_root=str(mock_code_dir), vault_root=str(empty_vault))
    )
    assert len(scanned.projects) == 3

    st = await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr",
            user_name="Deniz",
            vault_root=str(empty_vault),
            code_root=str(mock_code_dir),
            projects=scanned.projects,
            selected_tools=["claude", "agy"],
            skill_profile="yazilim",
        )
    )
    assert st.config is not None and st.config.restart_needed is True
    assert (empty_vault / "00-ozet" / "Beni tanı.md").is_file()
    assert (empty_vault / "ozel" / "BENIOKU.md").is_file()
    assert (empty_vault / "projeler" / "repo-a" / "repo-a.md").is_file()

    cfg_after = load_config(svc.config.root)
    assert cfg_after.vault_root == empty_vault.resolve()
    assert cfg_after.code_root == mock_code_dir.resolve()

    # durum.json kaydı ve wizard_status
    durum_path = wizard.durum_file(svc.data_dir)
    assert durum_path.is_file()
    durum_doc = json.loads(durum_path.read_text(encoding="utf-8"))
    assert durum_doc["adimlar"]["yapilandirma"]["durum"] == "tamam"
    assert durum_doc["sihirbaz"]["completed"] is True
    assert durum_doc["sihirbaz"]["user_name"] == "Deniz"
    assert durum_doc["sihirbaz"]["raw_data_dir"].endswith("/ham-veri")

    ws = await svc.cmd_wizard_status(p.Empty())
    assert ws.completed is True
    assert ws.current_step == "tamam"
    assert [t.target for t in ws.detected_tools] == ["claude", "agy", "codex", "gemini", "obsidian"]


@arun
async def test_wizard_rpc_existing_vault_zero_file_changes(tmp_path: Path, existing_vault: Path) -> None:
    """Kabul ölçütü (2) RPC üstünden: mevcut tam vault'ta tek bayt değişmez."""
    svc = _make_svc(tmp_path)
    before = snapshot_sha256(existing_vault)

    ins = await svc.cmd_inspect_vault(p.SetupInspectVaultParams(path=str(existing_vault)))
    assert ins.mode == "taninan_vault" and ins.has_skills is True

    st = await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr",
            user_name="Test",
            vault_root=str(existing_vault),
            selected_tools=["claude"],
            skill_profile="minimal",
        )
    )
    assert st.config is not None and st.config.restart_needed is True
    assert snapshot_sha256(existing_vault) == before
    assert load_config(svc.config.root).vault_root == existing_vault.resolve()


@arun
async def test_wizard_rpc_unknown_full_refuses_then_accepts_subfolder(tmp_path: Path, unknown_full_vault: Path) -> None:
    """Kabul ölçütü (3) RPC üstünden: tanınmayan dolu reddedilir, use_subfolder=True ile Masa-vault açılır."""
    svc = _make_svc(tmp_path)
    before = snapshot_sha256(unknown_full_vault)

    with pytest.raises(ControlError) as exc:
        await svc.cmd_wizard_submit(
            p.SetupWizardSubmitParams(vault_root=str(unknown_full_vault), use_subfolder=False)
        )
    assert exc.value.code == "bad_request"
    assert snapshot_sha256(unknown_full_vault) == before

    st = await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            vault_root=str(unknown_full_vault),
            use_subfolder=True,
            user_name="Ayşe",
        )
    )
    assert st.config is not None and st.config.restart_needed is True
    sub = unknown_full_vault / "Masa-vault"
    assert (sub / "AGENTS.md").is_file()
    assert (sub / "00-ozet" / "Beni tanı.md").is_file()
    assert load_config(svc.config.root).vault_root == sub.resolve()
    # Üst klasördeki orijinal dosyalar dokunulmadan kalır
    assert (unknown_full_vault / "notlar.txt").read_text(encoding="utf-8") == "eski kisisel notlar\n"


@arun
async def test_wizard_opened_and_submitted_twice_is_idempotent(
    tmp_path: Path, empty_vault: Path, mock_code_dir: Path
) -> None:
    """Uç nokta: sihirbaz iki kez açılıp gönderilirse var olan dosyalar ezilmez, çift kart/anahtar oluşmaz."""
    svc = _make_svc(tmp_path)
    scanned = await svc.cmd_scan_code_projects(p.SetupScanCodeParams(code_root=str(mock_code_dir)))
    params = p.SetupWizardSubmitParams(
        user_name="Birinci",
        vault_root=str(empty_vault),
        code_root=str(mock_code_dir),
        projects=scanned.projects,
        skill_profile="yazilim",
    )

    ws1 = await svc.cmd_wizard_status(p.Empty())
    assert ws1.completed is False
    await svc.cmd_wizard_submit(params)

    # Kullanıcı bir dosyayı düzenlemiş olsun
    ben = empty_vault / "00-ozet" / "Beni tanı.md"
    edited = ben.read_text(encoding="utf-8") + "\nKullanici notu\n"
    ben.write_text(edited, encoding="utf-8")
    before = snapshot_sha256(empty_vault)

    # İkinci açılış ve ikinci gönderim
    ws2 = await svc.cmd_wizard_status(p.Empty())
    assert ws2.completed is True
    await svc.cmd_wizard_submit(params.model_copy(update={"user_name": "Ikinci"}))

    assert snapshot_sha256(empty_vault) == before
    local_text = (svc.config.root / "masa.local.toml").read_text(encoding="utf-8")
    assert local_text.count("vault_root") == 1
    assert local_text.count("code_root") == 1


@arun
@pytest.mark.parametrize("bad_path", [r"\\sunucu\pay", "C:\\"])
async def test_wizard_rpc_rejects_unc_and_drive_root(tmp_path: Path, bad_path: str) -> None:
    svc = _make_svc(tmp_path)
    with pytest.raises(ControlError) as exc:
        await svc.cmd_inspect_vault(p.SetupInspectVaultParams(path=bad_path))
    assert exc.value.code == "bad_request"


def test_w2e_obsidian_algilama_ve_winget_plani(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert det.detect_obsidian()["state"] in ("yok", "kurulu")  # kayıt defterine bağlı; yalnız çökmemeli
    exe = tmp_path / "Programs" / "Obsidian" / "Obsidian.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert det.detect("obsidian") == {"state": "kurulu", "version": None, "path": str(exe)}
    svc = _make_svc(tmp_path)
    monkeypatch.setattr("masa_daemon.setup.service.shutil.which", lambda n: "C:/w/winget.exe" if n == "winget" else None)
    plan = svc._plan("obsidian", {"state": "yok", "path": None})
    assert [n for n, _ in plan] == ["winget"] and "Obsidian.Obsidian" in plan[0][1]
    monkeypatch.setattr("masa_daemon.setup.service.shutil.which", lambda n: None)
    assert svc._plan("obsidian", {"state": "yok", "path": None}) == []
    # status() araç listesine obsidian girmez (eksik araç sayılıp kurulum penceresini kendiliğinden açmasın)
    assert "obsidian" not in [t.target for t in svc.status().tools]


@arun
async def test_wizard_bad_code_root_fails_before_init_skeleton_and_retry_creates_cards(
    tmp_path: Path, empty_vault: Path, mock_code_dir: Path
) -> None:
    """Bulgu 4: oluşturulamayan code_root vault iskeleti yazılmadan reddedilir; tekrar denemede kartlar oluşur."""
    svc = _make_svc(tmp_path)
    dosya = tmp_path / "engel-dosya"
    dosya.write_text("x", encoding="utf-8")
    imkansiz_kod = dosya / "alt-kod"

    scanned = await svc.cmd_scan_code_projects(p.SetupScanCodeParams(code_root=str(mock_code_dir)))
    assert len(scanned.projects) == 3

    with pytest.raises(ControlError) as exc:
        await svc.cmd_wizard_submit(
            p.SetupWizardSubmitParams(
                lang="tr",
                user_name="Deniz",
                vault_root=str(empty_vault),
                code_root=str(imkansiz_kod),
                projects=scanned.projects,
            )
        )
    assert exc.value.code == "bad_request"
    # Yarım kurulum olmamalı: vault hâlâ tamamen boş
    assert list(empty_vault.iterdir()) == []

    # Tekrar dene (geçerli kod klasörüyle): iskelet VE seçili proje kartları birlikte oluşur
    await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr",
            user_name="Deniz",
            vault_root=str(empty_vault),
            code_root=str(mock_code_dir),
            projects=scanned.projects,
        )
    )
    assert (empty_vault / "projeler" / "repo-a" / "repo-a.md").is_file()


@arun
async def test_wizard_readonly_code_root_fails_before_init_skeleton(
    tmp_path: Path, empty_vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bulgu 4: yazılabilir olmayan (salt-okunur) code_root init_skeleton'dan önce yakalanır."""
    svc = _make_svc(tmp_path)
    ro_code = tmp_path / "ro-kod"
    ro_code.mkdir()

    def _deny(*_a, **_k):
        raise PermissionError(13, "Erişim engellendi")

    monkeypatch.setattr(wizard.tempfile, "NamedTemporaryFile", _deny)
    with pytest.raises(ControlError) as exc:
        await svc.cmd_wizard_submit(
            p.SetupWizardSubmitParams(
                lang="tr",
                user_name="Deniz",
                vault_root=str(empty_vault),
                code_root=str(ro_code),
            )
        )
    assert exc.value.code == "bad_request"
    assert "yazılabilir değil" in exc.value.message
    assert list(empty_vault.iterdir()) == []
