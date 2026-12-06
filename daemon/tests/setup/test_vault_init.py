"""U3 Commit 1 testleri: vault kipi algılama, OneDrive denetimi ve yol uç noktaları."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from masa_daemon.setup import vault_init as vi
from u3_yardimci import snapshot_sha256


def test_inspect_modes(empty_vault: Path, existing_vault: Path, unknown_full_vault: Path) -> None:
    r_empty = vi.inspect_vault(empty_vault)
    assert r_empty.mode == "yeni_iskelet"
    assert r_empty.can_write is True
    assert r_empty.file_count == 0
    assert r_empty.subfolder_suggested is None

    before_sha = snapshot_sha256(existing_vault)
    r_known = vi.inspect_vault(existing_vault)
    assert r_known.mode == "taninan_vault"
    assert r_known.can_write is True
    assert r_known.has_skills is True
    assert r_known.subfolder_suggested is None
    assert snapshot_sha256(existing_vault) == before_sha

    before_unk = snapshot_sha256(unknown_full_vault)
    r_unk = vi.inspect_vault(unknown_full_vault)
    assert r_unk.mode == "taninmayan_dolu"
    assert r_unk.can_write is False
    assert r_unk.file_count == 2
    assert r_unk.subfolder_suggested == "Masa-vault"
    assert snapshot_sha256(unknown_full_vault) == before_unk


def test_inspect_nonexistent_dir_is_yeni_iskelet(tmp_path: Path) -> None:
    target = tmp_path / "henuz-yok-vault"
    res = vi.inspect_vault(target)
    assert res.mode == "yeni_iskelet"
    assert res.can_write is True
    assert not target.exists()  # inspect sırasında klasör yaratılmaz


def test_inspect_case_insensitive_vault_detection(tmp_path: Path) -> None:
    v = tmp_path / "BuyukKucukVault"
    (v / "PROJELER").mkdir(parents=True)
    (v / "agents.MD").write_text("# Agents\n", encoding="utf-8")
    (v / "SKILLS").mkdir()
    res = vi.inspect_vault(v)
    assert res.mode == "taninan_vault"
    assert res.has_skills is True


def test_inspect_turkish_and_spaced_path(tmp_path: Path) -> None:
    v = tmp_path / "Çağrı Öz" / "Masa Günlük Vault"
    v.mkdir(parents=True)
    res = vi.inspect_vault(v)
    assert res.mode == "yeni_iskelet"
    assert res.can_write is True
    assert "Çağrı Öz" in res.path


def test_detect_onedrive_env_and_path_and_attribute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) %OneDrive% ortam değişkeni
    od_root = tmp_path / "BulutKlasoru"
    sub = od_root / "Masa-vault"
    sub.mkdir(parents=True)
    monkeypatch.setenv("OneDrive", str(od_root))
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    monkeypatch.delenv("OneDriveCommercial", raising=False)
    is_od, warn = vi.detect_onedrive(sub)
    assert is_od is True and warn is not None and "OneDrive" in warn

    # 2) Yol bileşeninde OneDrive adı
    monkeypatch.delenv("OneDrive", raising=False)
    od_named = tmp_path / "OneDrive - Kisisel" / "Vault"
    od_named.mkdir(parents=True)
    res = vi.inspect_vault(od_named)
    assert res.is_onedrive is True and res.onedrive_warning is not None

    # 3) FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS (0x00400000)
    plain = tmp_path / "normal_yerel"
    plain.mkdir()
    assert vi.detect_onedrive(plain) == (False, None)
    monkeypatch.setattr(vi, "_get_win_file_attributes", lambda _p: 0x00400000)
    is_od_attr, warn_attr = vi.detect_onedrive(plain)
    assert is_od_attr is True and warn_attr is not None


@pytest.mark.parametrize("unc", [r"\\sunucu\paylasim\vault", "//sunucu/paylasim/vault"])
def test_unc_network_path_rejected(unc: str) -> None:
    with pytest.raises(vi.VaultInitError, match="ağ yolu"):
        vi.inspect_vault(unc)


@pytest.mark.parametrize("root", ["C:\\", "C:/", "D:\\"])
def test_drive_root_rejected(root: str) -> None:
    with pytest.raises(vi.VaultInitError, match="sürücü kökü"):
        vi.inspect_vault(root)


@pytest.mark.parametrize("closed", ["ozel", "OZEL", "Özel", ".depolar"])
def test_closed_dir_rejected(tmp_path: Path, closed: str) -> None:
    d = tmp_path / closed
    d.mkdir()
    with pytest.raises(vi.VaultInitError, match="özel/kapalı"):
        vi.inspect_vault(d)


@pytest.mark.skipif(os.name != "nt", reason="junction yalnız Windows")
def test_junction_vault_and_projeler_rejected(tmp_path: Path) -> None:
    real = tmp_path / "gercek_klasor"
    real.mkdir()
    link = tmp_path / "bag_klasor"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(real)],
        check=True,
        capture_output=True,
        creationflags=0x08000000,
    )
    with pytest.raises(vi.VaultInitError, match="junction"):
        vi.inspect_vault(link)

    # Vault normal ama içindeki projeler/ junction
    v = tmp_path / "v_ic_junc"
    v.mkdir()
    (v / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    proj_link = v / "projeler"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(proj_link), str(real)],
        check=True,
        capture_output=True,
        creationflags=0x08000000,
    )
    with pytest.raises(vi.VaultInitError, match="junction"):
        vi.inspect_vault(v)


def test_readonly_empty_dir_sets_can_write_false(empty_vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_open(*_a, **_k):
        raise PermissionError("erişim reddedildi")

    monkeypatch.setattr(vi.os, "open", deny_open)
    res = vi.inspect_vault(empty_vault)
    assert res.mode == "yeni_iskelet"
    assert res.can_write is False


def test_resolve_subfolder_validates_target(unknown_full_vault: Path) -> None:
    sub = vi.resolve_subfolder(unknown_full_vault)
    assert sub == (unknown_full_vault.resolve() / "Masa-vault")
    with pytest.raises(vi.VaultInitError):
        vi.resolve_subfolder(unknown_full_vault, "../kacis")


# --- Commit 2: Genişletilmiş iskelet kurulumu ve SHA değişmezlik koruması ---


EXPECTED_TR_RELS = {
    "AGENTS.md",
    "Dizin.md",
    "HARİTA.md",
    "inbox.md",
    "log.md",
    "00-ozet/Beni tanı.md",
    "00-ozet/Şimdi.md",
    "00-ozet/Vault nasıl kullanılır.md",
    "01-alanlar/Projeler.md",
    "02-notlar/.gitkeep",
    "03-kaynaklar/.gitkeep",
    "planlar/.gitkeep",
    "09-arsiv/.gitkeep",
    "ozel/.gitignore",
    "ozel/BENIOKU.md",
    "sistem/AJAN-TALIMATI.md",
    "sistem/Etiket sözlüğü.md",
    "sistem/ORKESTRASYON.md",
    "sistem/Not standardı.md",
    "sistem/sablonlar/proje/_Proje.md",
    "sistem/sablonlar/proje/_Proje - devir.md",
    "sistem/sablonlar/proje/_Proje - bağlam.md",
    "sistem/sablonlar/proje/_Proje - kararlar.md",
    "sistem/sablonlar/proje/_Proje - oturumlar.md",
    "projeler/Ornek Proje/Ornek Proje.md",
    "projeler/Ornek Proje/Ornek Proje - devir.md",
    "projeler/Ornek Proje/Ornek Proje - bağlam.md",
    "projeler/Ornek Proje/Ornek Proje - kararlar.md",
    "projeler/Ornek Proje/Ornek Proje - oturumlar.md",
    "skills/.gitkeep",
}

EXPECTED_EN_RELS = {
    "AGENTS.md",
    "Index.md",
    "MAP.md",
    "inbox.md",
    "log.md",
    "00-ozet/About me.md",
    "00-ozet/Now.md",
    "00-ozet/How to use this vault.md",
    "01-alanlar/Projects.md",
    "02-notlar/.gitkeep",
    "03-kaynaklar/.gitkeep",
    "planlar/.gitkeep",
    "09-arsiv/.gitkeep",
    "ozel/.gitignore",
    "ozel/README.md",
    "sistem/AJAN-TALIMATI.md",
    "sistem/Tag dictionary.md",
    "sistem/ORKESTRASYON.md",
    "sistem/Note standard.md",
    "sistem/sablonlar/proje/_Project.md",
    "sistem/sablonlar/proje/_Project - devir.md",
    "sistem/sablonlar/proje/_Project - bağlam.md",
    "sistem/sablonlar/proje/_Project - kararlar.md",
    "sistem/sablonlar/proje/_Project - oturumlar.md",
    "projeler/Sample Project/Sample Project.md",
    "projeler/Sample Project/Sample Project - devir.md",
    "projeler/Sample Project/Sample Project - bağlam.md",
    "projeler/Sample Project/Sample Project - kararlar.md",
    "projeler/Sample Project/Sample Project - oturumlar.md",
    "skills/.gitkeep",
}


def test_empty_folder_creates_skeleton(empty_vault: Path) -> None:
    from masa_daemon.vault.cards import parse_card, read_note
    from masa_daemon.vault.fs_safety import is_closed
    from masa_daemon.vault.yaml_gate import evaluate_text

    raw_dir = empty_vault.parent / "dis-ham-veri"
    created = vi.init_skeleton(empty_vault, user_name="Deniz", lang="tr", today="2026-12-03", raw_data_dir=raw_dir)
    assert len(created) == len(EXPECTED_TR_RELS)
    actual_rels = {p.relative_to(empty_vault).as_posix() for p in empty_vault.rglob("*") if p.is_file()}
    assert actual_rels == EXPECTED_TR_RELS
    assert not (empty_vault / vi.INCOMPLETE_MARKER).exists()
    assert not list(empty_vault.rglob(f"*{vi.TMP_SUFFIX}"))

    # Kabul ölçütü (1): hiçbir şablon dosyasında işlenmemiş {{...}} kalmaz.
    for created_file in created:
        txt = created_file.read_text(encoding="utf-8")
        assert "{{" not in txt and "}}" not in txt, f"işlenmemiş yer tutucu: {created_file}"

    ben = (empty_vault / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")
    assert "# Beni tanı (Deniz)" in ben and "Hitap: Deniz" in ben
    assert "sensitivity: E3" in ben and "allow_external_ai: false" in ben
    assert raw_dir.resolve().as_posix() in ben
    assert evaluate_text(ben).visible is True

    ozel_readme = empty_vault / "ozel" / "BENIOKU.md"
    ozel_txt = ozel_readme.read_text(encoding="utf-8")
    assert "sensitivity: E4" in ozel_txt and "allow_external_ai: false" in ozel_txt
    assert evaluate_text(ozel_txt).visible is False
    assert is_closed(empty_vault, ozel_readme) is True
    assert "*" in (empty_vault / "ozel" / ".gitignore").read_text(encoding="utf-8")

    talimat = (empty_vault / "sistem" / "AJAN-TALIMATI.md").read_text(encoding="utf-8")
    assert empty_vault.resolve().as_posix() in talimat and "Deniz" in talimat and raw_dir.resolve().as_posix() in talimat

    kart_yolu = empty_vault / "projeler" / "Ornek Proje" / "Ornek Proje.md"
    kart = parse_card(kart_yolu, read_note(kart_yolu))
    assert kart is not None and kart.id == "ornek-proje" and kart.folder is None  # klasörsüz örnek kart (olmayan klasöre işaret etmez)

    # Kurulum sonrası artık tanınan vault olmalı
    after = vi.inspect_vault(empty_vault)
    assert after.mode == "taninan_vault" and after.has_skills is True


def test_empty_folder_creates_english_skeleton(empty_vault: Path) -> None:
    from masa_daemon.vault.cards import parse_card, read_note
    from masa_daemon.vault.fs_safety import is_closed
    from masa_daemon.vault.yaml_gate import evaluate_text

    raw_dir = empty_vault.parent / "raw-exports"
    created = vi.init_skeleton(empty_vault, user_name="Alex", lang="en", today="2026-12-03", raw_data_dir=raw_dir)
    assert len(created) == len(EXPECTED_EN_RELS)
    actual_rels = {p.relative_to(empty_vault).as_posix() for p in empty_vault.rglob("*") if p.is_file()}
    assert actual_rels == EXPECTED_EN_RELS
    assert not (empty_vault / "_en").exists()

    for created_file in created:
        txt = created_file.read_text(encoding="utf-8")
        assert "{{" not in txt and "}}" not in txt, f"unrendered placeholder: {created_file}"

    about = (empty_vault / "00-ozet" / "About me.md").read_text(encoding="utf-8")
    assert "# About me (Alex)" in about and "Language: en" in about
    assert "sensitivity: E3" in about and "allow_external_ai: false" in about
    assert raw_dir.resolve().as_posix() in about
    assert evaluate_text(about).visible is True

    ozel_readme = empty_vault / "ozel" / "README.md"
    ozel_txt = ozel_readme.read_text(encoding="utf-8")
    assert "sensitivity: E4" in ozel_txt and "allow_external_ai: false" in ozel_txt
    assert evaluate_text(ozel_txt).visible is False
    assert is_closed(empty_vault, ozel_readme) is True

    kart_yolu = empty_vault / "projeler" / "Sample Project" / "Sample Project.md"
    kart = parse_card(kart_yolu, read_note(kart_yolu))
    assert kart is not None and kart.id == "sample-project" and kart.folder is None
    assert vi.inspect_vault(empty_vault).mode == "taninan_vault"


def test_existing_vault_sha_immutable(existing_vault: Path) -> None:
    """Kabul ölçütü (2): mevcut tam vault fikstüründe tek dosya değişmez, SHA listesi birebir aynı."""
    before = snapshot_sha256(existing_vault)
    assert len(before) >= 5
    created = vi.init_skeleton(existing_vault, user_name="Test", lang="tr")
    assert created == []
    after = snapshot_sha256(existing_vault)
    assert after == before


def test_unknown_full_refuses_write(unknown_full_vault: Path) -> None:
    """Kabul ölçütü (3a): tanınmayan dolu klasöre yazma kesin reddedilir."""
    before = snapshot_sha256(unknown_full_vault)
    with pytest.raises(ValueError, match="Tanınmayan dolu klasöre yazılamaz"):
        vi.init_skeleton(unknown_full_vault, user_name="Test")
    assert snapshot_sha256(unknown_full_vault) == before


def test_unknown_full_subfolder_flow(unknown_full_vault: Path) -> None:
    """Kabul ölçütü (3b): onaylı alt klasör (<klasör>/Masa-vault) iskeleti kurar, üst dosyalara dokunmaz."""
    before_root = {
        p.name: p.read_bytes() for p in unknown_full_vault.iterdir() if p.is_file()
    }
    sub = vi.resolve_subfolder(unknown_full_vault)
    assert vi.inspect_vault(sub).mode == "yeni_iskelet"
    created = vi.init_skeleton(sub, user_name="Ali", today="2026-12-03")
    assert len(created) == len(EXPECTED_TR_RELS)
    assert (sub / "AGENTS.md").is_file()
    assert (sub / "00-ozet" / "Beni tanı.md").is_file()
    # Üst klasördeki orijinal dosyalar değişmeden durur
    after_root = {
        p.name: p.read_bytes() for p in unknown_full_vault.iterdir() if p.is_file()
    }
    assert after_root == before_root


def test_interrupted_skeleton_resumes_without_overwriting_existing(empty_vault: Path) -> None:
    """Yarıda kesilen iskelet kurulumu: tekrar çalıştırınca tamamlanır, var olan dosyanın üzerine yazmaz."""
    written: list[Path] = []

    def crash_after_three(dest: Path) -> None:
        written.append(dest)
        if len(written) == 3:
            raise RuntimeError("güç kesildi")

    with pytest.raises(RuntimeError, match="güç kesildi"):
        vi.init_skeleton(empty_vault, user_name="İlkAd", on_file_written=crash_after_three)

    # İşaret dosyası duruyor ve sahte bir .masa-tmp artığı bırakalım
    assert (empty_vault / vi.INCOMPLETE_MARKER).is_file()
    stale_tmp = empty_vault / f".masa.yarim{vi.TMP_SUFFIX}"
    stale_tmp.write_text("artik", encoding="utf-8")

    # İlk oluşturulan dosyalardan birini kullanıcı düzenlemiş olsun
    first_file = written[0]
    custom_content = "# Kullanici ozel duzenlemesi\n"
    first_file.write_text(custom_content, encoding="utf-8")

    # inspect_vault hâlâ yeni_iskelet (yarım kalmış) olarak görmeli
    assert vi.inspect_vault(empty_vault).mode == "yeni_iskelet"

    # İkinci çalıştırma: kalan dosyaları tamamlar, artığı ve işareti siler, mevcut dosyayı EZMEZ
    resumed = vi.init_skeleton(empty_vault, user_name="İkinciAd")
    assert len(resumed) == len(EXPECTED_TR_RELS) - 3
    assert first_file.read_text(encoding="utf-8") == custom_content
    assert not stale_tmp.exists()
    assert not (empty_vault / vi.INCOMPLETE_MARKER).exists()
    assert vi.inspect_vault(empty_vault).mode == "taninan_vault"


def test_interrupted_english_skeleton_resumes_safely(empty_vault: Path) -> None:
    written: list[Path] = []

    def crash_after_two(dest: Path) -> None:
        written.append(dest)
        if len(written) == 2:
            raise RuntimeError("power lost")

    with pytest.raises(RuntimeError, match="power lost"):
        vi.init_skeleton(empty_vault, user_name="Sam", lang="en", on_file_written=crash_after_two)

    assert (empty_vault / vi.INCOMPLETE_MARKER).is_file()
    assert vi.inspect_vault(empty_vault).mode == "yeni_iskelet"
    resumed = vi.init_skeleton(empty_vault, user_name="Sam", lang="en")
    assert len(resumed) == len(EXPECTED_EN_RELS) - 2
    assert not (empty_vault / vi.INCOMPLETE_MARKER).exists()
    assert vi.inspect_vault(empty_vault).mode == "taninan_vault"


def test_readonly_folder_refuses_init_skeleton(empty_vault: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vi, "_probe_writable", lambda _d: False)
    with pytest.raises(vi.VaultInitError, match="salt okunur"):
        vi.init_skeleton(empty_vault, user_name="Deniz")
    assert list(empty_vault.iterdir()) == []


def test_turkish_spaced_path_init_skeleton(tmp_path: Path) -> None:
    target = tmp_path / "Çağrı Öz" / "Masa Günlük Vault"
    created = vi.init_skeleton(target, user_name="Çağrı", today="2026-12-03")
    assert len(created) == len(EXPECTED_TR_RELS)
    assert "Çağrı" in (target / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")


def test_raw_data_dir_inside_vault_rejected(empty_vault: Path) -> None:
    with pytest.raises(vi.VaultInitError, match="vault klasörünün içinde olamaz"):
        vi.init_skeleton(empty_vault, user_name="Deniz", raw_data_dir=empty_vault / "ham-veri")
    assert list(empty_vault.iterdir()) == []


def test_placeholder_injection_in_user_name_not_expanded(empty_vault: Path) -> None:
    vi.init_skeleton(empty_vault, user_name="Deniz {{VAULT}}", lang="tr", today="2026-12-03")
    ben = (empty_vault / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")
    assert "Hitap: Deniz {{VAULT}}" in ben
    assert f"Hitap: Deniz {empty_vault.resolve().as_posix()}" not in ben


def test_profile_note_helpers_and_legacy_fallback(tmp_path: Path) -> None:
    assert vi.profile_note_rel("tr") == "00-ozet/Beni tanı.md"
    assert vi.profile_note_rel("en") == "00-ozet/About me.md"

    v_tr = tmp_path / "v_tr"
    vi.init_skeleton(v_tr, lang="tr")
    assert vi.find_profile_note(v_tr) == v_tr / "00-ozet" / "Beni tanı.md"

    v_en = tmp_path / "v_en"
    vi.init_skeleton(v_en, lang="en")
    assert vi.find_profile_note(v_en) == v_en / "00-ozet" / "About me.md"

    v_legacy = tmp_path / "v_legacy"
    (v_legacy / "00-ozet").mkdir(parents=True)
    legacy_file = v_legacy / "00-ozet" / "Ben.md"
    legacy_file.write_text("# Ben\n", encoding="utf-8")
    assert vi.find_profile_note(v_legacy) == legacy_file


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH uzun yol testi")
def test_windows_long_path_over_260_chars(tmp_path: Path) -> None:
    """Uç nokta: 260 karakter üstü Windows yolunda (\\\\?\\) inspect_vault ve init_skeleton hatasız çalışır."""
    cur = tmp_path
    while len(str(cur / "vault")) < 250:
        cur = cur / ("uzun_klasor_segmenti_" + "a" * 25)
    target = cur / "vault"
    assert len(str(target)) >= 250
    deep_file = target / "sistem" / "sablonlar" / "proje" / "_Proje - oturumlar.md"
    assert len(str(deep_file)) > 260

    try:
        ins = vi.inspect_vault(target)
        assert ins.mode == "yeni_iskelet" and ins.can_write is True
        created = vi.init_skeleton(target, user_name="Deniz", lang="tr", today="2026-12-03")
        assert len(created) == len(EXPECTED_TR_RELS)
        assert os.path.isfile(vi._win_long_str(deep_file))
        assert vi.inspect_vault(target).mode == "taninan_vault"
    finally:
        # Windows uzun yol temizliği: pytest tmp_path temizleyicisi \\?\ olmadan takılmasın.
        for dirpath, dirnames, filenames in os.walk(vi._win_long_str(tmp_path), topdown=False):
            for fn in filenames:
                os.unlink(os.path.join(dirpath, fn))
            for dn in dirnames:
                os.rmdir(os.path.join(dirpath, dn))

