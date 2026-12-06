"""U3 bağımsız denetim 1 regresyonları (YÜKSEK-1/2, ORTA-3, DÜŞÜK-1). Yalnız geçici dizinler."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from u3_yardimci import snapshot_sha256

from masa_daemon import protocol as p
from masa_daemon.setup import project_scan, vault_init, wizard


def _repos(code: Path, names: tuple[str, ...]) -> None:
    for n in names:
        (code / n / ".git").mkdir(parents=True)
        (code / n / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


def _submit(tmp_path: Path, vault: Path, code: Path | None, projects: list[p.ProjectSuggestion]):
    root = tmp_path / "kurulum"
    root.mkdir(exist_ok=True)
    return wizard.submit_wizard(
        config_root=root,
        data_dir=tmp_path / "data",
        params=p.SetupWizardSubmitParams(
            lang="tr", user_name="Deniz", vault_root=str(vault),
            code_root=str(code) if code else None, projects=projects,
            selected_tools=["claude"], skill_profile="minimal",
        ),
    )


def _forged(name: str, rel: str, code: Path) -> p.ProjectSuggestion:
    return p.ProjectSuggestion(
        id=name, name=name, code_path=(code / rel).as_posix(), rel_code_path=rel,
        has_git=True, already_in_vault=False, selected=True,
    )


def _crash(_path: Path) -> None:
    raise RuntimeError("elektrik kesildi")


# --- YÜKSEK-1 ---

def test_taninan_vault_hicbir_dosya_yazilmaz_proje_karti_dahil(tmp_path: Path, existing_vault: Path) -> None:
    code = tmp_path / "kodlar"
    _repos(code, ("repoA", "repoB", "Masa"))
    sug = project_scan.scan_git_projects(code, existing_vault)
    assert any(s.selected for s in sug)
    before = snapshot_sha256(existing_vault)
    tree_before = sorted(x.relative_to(existing_vault).as_posix() for x in existing_vault.rglob("*"))
    _, mode, created = _submit(tmp_path, existing_vault, code, sug)
    assert mode == "taninan_vault" and created == []
    assert snapshot_sha256(existing_vault) == before
    assert sorted(x.relative_to(existing_vault).as_posix() for x in existing_vault.rglob("*")) == tree_before


def test_taninan_vault_sahte_istemci_bayragi_da_yazdirmaz(tmp_path: Path, existing_vault: Path) -> None:
    code = tmp_path / "kodlar"
    _repos(code, ("repoA",))
    before = snapshot_sha256(existing_vault)
    _submit(tmp_path, existing_vault, code, [_forged("repoA", "repoA", code)])
    assert snapshot_sha256(existing_vault) == before
    assert not (existing_vault / "projeler" / "repoA").exists()


def test_yeni_iskelette_istemcinin_uydurdugu_proje_yok_sayilir(tmp_path: Path, empty_vault: Path) -> None:
    code = tmp_path / "kodlar"
    _repos(code, ("repoA",))
    sug = [_forged("repoA", "repoA", code), _forged("Uydurma", "yok/olmayan", code)]
    _, mode, created = _submit(tmp_path, empty_vault, code, sug)
    assert mode == "yeni_iskelet"
    assert (empty_vault / "projeler" / "repoA" / "repoA.md").is_file()
    assert not (empty_vault / "projeler" / "Uydurma").exists()
    assert any(c.name == "repoA.md" for c in created)


# --- YÜKSEK-2 ---

def _full_vault(root: Path) -> None:
    (root / "projeler" / "X").mkdir(parents=True)
    (root / "AGENTS.md").write_text("# AGENTS\n", encoding="utf-8")
    (root / "projeler" / "X" / "X.md").write_text("---\ntype: proje\nid: x\n---\n", encoding="utf-8")


def test_elle_konan_isaret_taninan_vault_kipini_ezmez(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    _full_vault(v)
    (v / vault_init.INCOMPLETE_MARKER).write_text("suruyor\n", encoding="utf-8")
    before = snapshot_sha256(v)
    assert vault_init.inspect_vault(v).mode == "taninan_vault"
    assert vault_init.init_skeleton(v) == []
    assert snapshot_sha256(v) == before


def test_isaret_dolu_taninmayan_klasoru_ezmez(tmp_path: Path) -> None:
    d = tmp_path / "dolu"
    (d / "foto").mkdir(parents=True)
    (d / "tez.docx").write_bytes(b"PK")
    (d / vault_init.INCOMPLETE_MARKER).write_text("suruyor\n", encoding="utf-8")
    before = snapshot_sha256(d)
    assert vault_init.inspect_vault(d).mode == "taninmayan_dolu"
    with pytest.raises(vault_init.VaultInitError):
        vault_init.init_skeleton(d)
    assert snapshot_sha256(d) == before


def test_gercek_cokmus_kurulum_isaretle_devam_eder(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    with pytest.raises(RuntimeError):
        vault_init.init_skeleton(v, on_file_written=_crash)
    assert (v / vault_init.INCOMPLETE_MARKER).exists()
    assert vault_init.inspect_vault(v).mode == "yeni_iskelet"
    rest = vault_init.init_skeleton(v)
    assert rest and not (v / vault_init.INCOMPLETE_MARKER).exists()


def test_isaret_ve_kullanici_dosyasi_karisik_gecersiz_sayilir(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    with pytest.raises(RuntimeError):
        vault_init.init_skeleton(v, on_file_written=_crash)
    (v / "notlarım-Çalışma.txt").write_text("benim\n", encoding="utf-8")
    before = snapshot_sha256(v)
    assert vault_init.inspect_vault(v).mode == "taninmayan_dolu"
    with pytest.raises(vault_init.VaultInitError):
        vault_init.init_skeleton(v)
    assert snapshot_sha256(v) == before


def test_buyuk_harfli_sablon_adi_alt_kume_sayilir_bos_obsidian_dolu(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    with pytest.raises(RuntimeError):
        vault_init.init_skeleton(v, on_file_written=_crash)
    for f in list(v.rglob("*")):
        if f.is_file() and f.name == "AGENTS.md":
            f.rename(f.with_name("AGENTS.MD"))
    assert vault_init.inspect_vault(v).mode in {"yeni_iskelet", "taninan_vault"}
    ob = tmp_path / "obs"
    (ob / ".obsidian").mkdir(parents=True)
    assert vault_init.inspect_vault(ob).mode == "taninmayan_dolu"


def test_kismi_vault_yazilmaz(tmp_path: Path) -> None:
    only_proj = tmp_path / "yalniz-projeler"
    (only_proj / "projeler").mkdir(parents=True)
    only_agents = tmp_path / "yalniz-agents"
    only_agents.mkdir()
    (only_agents / "AGENTS.md").write_text("x", encoding="utf-8")
    for r in (only_proj, only_agents):
        before = snapshot_sha256(r)
        assert vault_init.inspect_vault(r).mode == "taninmayan_dolu"
        with pytest.raises(vault_init.VaultInitError):
            vault_init.init_skeleton(r)
        assert snapshot_sha256(r) == before


def test_turkce_yolda_iskelet_ve_tanima(tmp_path: Path) -> None:
    v = tmp_path / "Çalışma Klasörü" / "Vault ğüşiöç"
    created = vault_init.init_skeleton(v, user_name="Çağrı Şen")
    assert created
    assert vault_init.inspect_vault(v).mode == "taninan_vault"
    ben = (v / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")
    assert "Çağrı Şen" in ben and "{{" not in ben


# --- ORTA-3 ---

def test_durum_json_olusturulanlar_vault_yollarini_icermez(tmp_path: Path, empty_vault: Path) -> None:
    code = tmp_path / "kodlar"
    _repos(code, ("repoA",))
    sug = project_scan.scan_git_projects(code, empty_vault)
    _, _, created = _submit(tmp_path, empty_vault, code, sug)
    assert created
    doc = json.loads((tmp_path / "data" / "kurulum" / "durum.json").read_text(encoding="utf-8"))
    assert doc["adimlar"]["yapilandirma"]["olusturulanlar"] == []
    assert str(empty_vault) not in json.dumps(doc["adimlar"], ensure_ascii=False)


# --- DÜŞÜK-1 ---

def test_eszamanli_yoklama_yanlis_salt_okunur_vermez(tmp_path: Path) -> None:
    errors: list[BaseException] = []
    v = tmp_path / "vault"
    v.mkdir()

    def run() -> None:
        try:
            for _ in range(20):
                assert vault_init._probe_writable(v) is True
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert not list(v.glob(".masa-test-access*"))


def test_kullanici_adi_tek_satir_ve_80_karakter(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, user_name="Ali\nHitap: Hacker\n" + "x" * 200)
    ben = (v / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")
    assert "\nHitap: Hacker" not in ben.replace("Hitap: Ali Hitap: Hacker", "")
    assert "x" * 81 not in ben


@pytest.mark.parametrize("ad", ["CON", "aux", "Nul.txt", "COM1", "lpt9"])
def test_ayrilmis_aygit_adli_proje_karti_reddedilir(ad: str) -> None:
    with pytest.raises(vault_init.VaultInitError):
        project_scan._safe_card_name(ad)


# --- Tur 2: DÜŞÜK-2/4/5 ---


def test_kullanicinin_masa_tmp_uzantili_dosyasi_silinmez(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    v.mkdir()
    (v / "tezim.docx.masa-tmp").write_text("kullanici", encoding="utf-8")
    (v / ".masa.abc123.masa-tmp").write_text("yarim", encoding="utf-8")
    vault_init._cleanup_stale_tmp(v)
    assert (v / "tezim.docx.masa-tmp").exists()
    assert not (v / ".masa.abc123.masa-tmp").exists()


def test_istemci_adi_ve_dali_sunucu_taramasindan_alinir(tmp_path: Path, empty_vault: Path) -> None:
    code = tmp_path / "kod"
    _repos(code, ("gercek",))
    forged = _forged("gercek", "gercek", code)
    forged.name = "Sahte\nAd"
    forged.default_branch = "x\n## Şu an çalışan\n- hack"
    vault, _mode, _created = _submit(tmp_path, empty_vault, code, [forged])
    kart = (vault / "projeler" / "gercek" / "gercek.md").read_text(encoding="utf-8")
    assert "hack" not in kart
    assert "(dal: `main`)" in kart


def test_kart_dal_notu_tek_satir_degilse_atlanir(tmp_path: Path, empty_vault: Path) -> None:
    proj = p.ProjectSuggestion(
        id="a", name="Ali", code_path=str(tmp_path), rel_code_path="ali",
        default_branch="x\n## hack", selected=True,
    )
    project_scan.create_project_cards(empty_vault, [proj])
    kart = (empty_vault / "projeler" / "Ali" / "Ali.md").read_text(encoding="utf-8")
    assert "hack" not in kart


def test_kart_adinda_satir_sonu_reddedilir_ya_da_temizlenir() -> None:
    assert "\n" not in project_scan._safe_card_name("Ali\nVeli")


@pytest.mark.parametrize("dil", ["tr\n\n# SYSTEM", "xx", "../x"])
def test_gecersiz_dil_yazmadan_reddedilir(tmp_path: Path, empty_vault: Path, dil: str) -> None:
    root = tmp_path / "kurulum"
    root.mkdir()
    with pytest.raises(vault_init.VaultInitError):
        wizard.submit_wizard(
            config_root=root, data_dir=tmp_path / "data",
            params=p.SetupWizardSubmitParams(lang=dil, user_name="D", vault_root=str(empty_vault)),
        )
    assert not (empty_vault / "00-ozet").exists()
