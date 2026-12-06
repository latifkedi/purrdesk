"""v0.4 P3: Tanışma Sihirbazı daemon, E3/E4 ayrımı, güvenlik, log sızıntısı ve RPC testleri."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import re
from pathlib import Path

import pytest

from masa_daemon import auth
from masa_daemon import protocol as p
from masa_daemon.config import load_config
from masa_daemon.setup import tanisma, vault_init
from masa_daemon.setup.service import SetupService
from masa_daemon.vault import gate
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
    root.mkdir(parents=True, exist_ok=True)
    (root / "masa.toml").write_text(
        f'[paths]\nvault_root = "{vault}"\ncode_root = "{code}"\ndata_dir = "data"\n',
        encoding="utf-8",
    )
    cfg = load_config(root)
    return SetupService(
        _Hub(),
        cfg.data_dir,
        detect=lambda _t: {"state": "yok", "version": None, "path": None},
        config=cfg,
    )


def test_tr_en_question_banks_exact_parity_and_schema() -> None:
    """Kabul ölçütü (1): TR ve EN veri dosyaları aynı 50 id, kategori, tip, hızlı ve E4 yapısını taşır."""
    tr = tanisma.load_question_bank("tr")
    en = tanisma.load_question_bank("en")

    assert len(tr.categories) == 8
    assert len(en.categories) == 8
    assert [c.id for c in tr.categories] == [c.id for c in en.categories]
    assert [c.hassas_e4 for c in tr.categories] == [c.hassas_e4 for c in en.categories]
    assert [c.id for c in tr.categories if c.hassas_e4] == ["hassas_baglam"]

    assert len(tr.questions) == 50
    assert len(en.questions) == 50
    assert [q.id for q in tr.questions] == [q.id for q in en.questions]
    assert len(tr.quick_ids) == 6
    assert tr.quick_ids == en.quick_ids

    e4_qs = [q for q in tr.questions if q.hassas_e4]
    assert len(e4_qs) == 6
    assert all(q.kategori == "hassas_baglam" for q in e4_qs)

    for q_tr, q_en in zip(tr.questions, en.questions, strict=True):
        assert q_tr.kategori == q_en.kategori
        assert q_tr.tip == q_en.tip
        assert q_tr.hizli == q_en.hizli
        assert q_tr.hassas_e4 == q_en.hassas_e4
        assert q_tr.soru and q_en.soru
        assert q_tr.ipucu and q_en.ipucu
        assert len(q_tr.secenekler) == len(q_en.secenekler)
        if q_tr.tip in ("single", "multi"):
            assert len(q_tr.secenekler) >= 2
        else:
            assert len(q_tr.secenekler) == 0


def test_finish_with_zero_answers_writes_valid_e3_template(tmp_path: Path) -> None:
    """Kabul ölçütü (2): 0 cevapla bitirmek geçerli E3 profil şablonu üretir; ozel/ dosyası gerekmez."""
    for lang, expected_rel in (("tr", "00-ozet/Beni tanı.md"), ("en", "00-ozet/About me.md")):
        v = tmp_path / f"vault_{lang}"
        data_dir = tmp_path / f"data_{lang}"
        vault_init.init_skeleton(v, user_name="", lang=lang)
        svc = _make_svc(tmp_path / f"app_{lang}", vault=v.as_posix())
        res = tanisma.finish_tanisma(data_dir, svc.config, lang=lang, answers={}, skipped=["q01_hitap", "q02_dil_ton"])
        assert res["state"]["status"] == "tamamlandi"
        assert res["profile_written"] is True
        assert res["private_written"] is False
        assert res["profile_protected"] is False

        prof = v / Path(*expected_rel.split("/"))
        assert prof.is_file()
        text = prof.read_text(encoding="utf-8")
        assert "sensitivity: E3" in text
        assert "allow_external_ai: false" in text
        assert tanisma.TANISMA_PROFILE_MARKER in text
        assert not (v / "ozel" / "tanisma-cevaplari.md").exists()


def test_pause_and_resume_preserves_index_answers_and_skipped(tmp_path: Path) -> None:
    """Kabul ölçütü (3): yarım bırakılıp yeniden başlatınca kaldığı sorudan ve cevaplardan sürer."""
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())

    draft = tanisma.save_draft(
        svc.data_dir,
        svc.config,
        lang="tr",
        mode="tam",
        current_index=17,
        answers={"q01_hitap": "Deniz", "q13_ana_ugras": "Araştırmacı / akademisyen"},
        skipped=["q02_dil_ton", "q03_saat_dilimi"],
    )
    assert draft["state"]["status"] == "devam_ediyor"
    assert draft["state"]["current_index"] == 17
    assert draft["state"]["answered_count"] == 2
    assert tanisma.state_file(svc.data_dir).is_file()

    # Yeniden okuma (yeniden başlatma benzetimi)
    loaded = tanisma.get_tanisma(svc.data_dir, svc.config)
    st = loaded["state"]
    assert st["status"] == "devam_ediyor"
    assert st["mode"] == "tam"
    assert st["current_index"] == 17
    assert st["answers"] == {"q01_hitap": "Deniz", "q13_ana_ugras": "Araştırmacı / akademisyen"}
    assert st["skipped"] == ["q02_dil_ton", "q03_saat_dilimi"]

    # Bozuk taslak dosyası çökmeden temiz varsayılana düşer
    tanisma.state_file(svc.data_dir).write_text("{bozuk-json", encoding="utf-8")
    recovered = tanisma.get_tanisma(svc.data_dir, svc.config)
    assert recovered["state"]["status"] == "baslamadi"
    assert recovered["state"]["answers"] == {}


def test_e4_sensitive_answers_never_leak_to_profile_note_or_preview(tmp_path: Path) -> None:
    """Kabul ölçütü (4): hassas_e4: true cevaplar ASLA Beni tanı.md / About me.md veya önizlemeye sızmaz."""
    e4_markers = {
        "q45_temel_degerler": "E4_SENTINEL_DEGER_45",
        "q46_inanc_felsefe": "E4_SENTINEL_INANC_46",
        "q47_yasam_duzeni": "E4_SENTINEL_AILE_47",
        "q48_butce_hassasiyeti": "E4_SENTINEL_BUTCE_48",
        "q49_saglik_sinir": "E4_SENTINEL_SAGLIK_49",
        "q50_kirmizi_cizgiler": "E4_SENTINEL_SINIR_50",
    }
    answers = {
        "q01_hitap": "Deniz",
        "q20_aktif_projeler": "Yerel not aracı ve belge düzenleme",
        **e4_markers,
    }

    for lang, prof_rel in (("tr", "00-ozet/Beni tanı.md"), ("en", "00-ozet/About me.md")):
        v = tmp_path / f"v_{lang}"
        vault_init.init_skeleton(v, lang=lang)
        svc = _make_svc(tmp_path / f"app_{lang}", vault=v.as_posix())

        draft = tanisma.save_draft(svc.data_dir, svc.config, lang=lang, answers=answers)
        for secret in e4_markers.values():
            assert secret not in draft["profile_preview"]

        res = tanisma.finish_tanisma(svc.data_dir, svc.config, lang=lang, answers=answers)
        assert res["profile_written"] is True
        assert res["private_written"] is True

        prof_path = v / Path(*prof_rel.split("/"))
        priv_path = v / "ozel" / "tanisma-cevaplari.md"
        prof_text = prof_path.read_text(encoding="utf-8")
        priv_text = priv_path.read_text(encoding="utf-8")

        assert "sensitivity: E3" in prof_text
        assert "allow_external_ai: false" in prof_text
        assert "Deniz" in prof_text
        assert "Yerel not aracı" in prof_text
        for secret in e4_markers.values():
            assert secret not in prof_text
            assert secret not in res["profile_preview"]
            assert secret in priv_text

        assert "sensitivity: E4" in priv_text
        assert "allow_external_ai: false" in priv_text

        # Gerçek daemon E4 kapısıyla doğrulama: ozel/tanisma-cevaplari.md gizli (yol + YAML E4), profil E3 görünür
        assert gate.evaluate_file(prof_path, vault_root=v).visible is True
        assert gate.is_closed(v, priv_path) is True
        assert gate.is_visible(priv_text) is False


def test_taninan_vault_manual_profile_is_protected_and_never_overwritten(tmp_path: Path) -> None:
    """Uç nokta: mevcut taninan_vault içindeki elle yazılmış profil notu korunur; yalnız önizleme + ozel/ yazılır."""
    v = tmp_path / "mevcut_vault"
    (v / "00-ozet").mkdir(parents=True)
    (v / "projeler").mkdir(parents=True)
    (v / "AGENTS.md").write_text("# Mevcut Vault\n", encoding="utf-8")
    manual_profile = v / "00-ozet" / "BENİ-TANI.md"
    original_text = "---\ntype: profil\nsensitivity: E2\n---\n# Elle yazılmış kişisel not\nDokunma!\n"
    manual_profile.write_text(original_text, encoding="utf-8")
    before_sha = snapshot_sha256(v)

    svc = _make_svc(tmp_path, vault=v.as_posix())
    res = tanisma.finish_tanisma(
        svc.data_dir,
        svc.config,
        lang="tr",
        answers={"q01_hitap": "Deniz", "q48_butce_hassasiyeti": "Sadece ücretsiz araçlar"},
    )
    assert res["profile_written"] is False
    assert res["profile_protected"] is True
    assert res["private_written"] is True
    assert "Deniz" in res["profile_preview"]
    assert "Sadece ücretsiz araçlar" not in res["profile_preview"]

    # Elle yazılmış profil notu bayt bayt aynı kalmalı
    assert manual_profile.read_text(encoding="utf-8") == original_text
    assert snapshot_sha256(v)["00-ozet/BENİ-TANI.md"] == before_sha["00-ozet/BENİ-TANI.md"]
    # Cevaplar ozel/tanisma-cevaplari.md dosyasına E4 olarak yazılmalı
    priv = v / "ozel" / "tanisma-cevaplari.md"
    assert priv.is_file()
    assert "sensitivity: E4" in priv.read_text(encoding="utf-8")


def test_sanitize_4kib_cap_and_control_bidi_stripping(tmp_path: Path) -> None:
    """Uç nokta: 4 KiB UTF-8 sınır + NUL/kontrol/bidi karakteri temizliği + bilinmeyen soru reddi."""
    dirty = "Baş\x00langıç\x1b[31m\u202e\u2066\ufeff\tOrta\r\n" + ("ğüşıöç" * 900)
    cleaned = tanisma.sanitize_answer(dirty)
    assert len(cleaned.encode("utf-8")) <= tanisma.MAX_ANSWER_BYTES
    assert "\x00" not in cleaned
    assert "\x1b" not in cleaned
    assert "\u202e" not in cleaned
    assert "\u2066" not in cleaned
    assert "\ufeff" not in cleaned
    assert "\r" not in cleaned
    assert cleaned.startswith("Başlangıç[31m Orta\n")

    svc = _make_svc(tmp_path)
    with pytest.raises(tanisma.TanismaError, match="Bilinmeyen soru"):
        tanisma.save_draft(svc.data_dir, svc.config, answers={"q99_sahte": "değer"})


@arun
async def test_vault_not_selected_holds_draft_then_syncs_on_new_skeleton(tmp_path: Path) -> None:
    """Uç nokta: vault seçilmeden tamamlanan taslak data/kurulum/ altında tutulur, yeni vault kurulunca aktarılır."""
    svc = _make_svc(tmp_path, vault="yok-vault", code="yok-kod")

    got = await svc.cmd_tanisma_get(p.TanismaGetParams(lang="tr"))
    assert got.state.vault_ready is False

    finished = await svc.cmd_tanisma_finish(
        p.TanismaFinishParams(
            lang="tr",
            answers={"q01_hitap": "Deniz", "q45_temel_degerler": "Dürüstlük"},
        )
    )
    assert finished.state.status == "tamamlandi"
    assert finished.state.vault_synced is False
    assert finished.profile_written is False
    assert finished.private_written is False
    assert "Deniz" in finished.profile_preview
    assert "Dürüstlük" not in finished.profile_preview

    # Şimdi kullanıcı yeni boş vault seçip kurulum sihirbazını tamamlasın
    new_vault = tmp_path / "yeni_vault"
    new_vault.mkdir()
    await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr",
            user_name="Deniz",
            vault_root=str(new_vault),
            selected_tools=[],
            skill_profile="minimal",
        )
    )
    prof = (new_vault / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")
    priv = (new_vault / "ozel" / "tanisma-cevaplari.md").read_text(encoding="utf-8")
    assert tanisma.TANISMA_PROFILE_MARKER in prof
    assert "Deniz" in prof
    assert "Dürüstlük" not in prof
    assert "Dürüstlük" in priv
    assert "sensitivity: E4" in priv

    after = await svc.cmd_tanisma_get(p.TanismaGetParams())
    assert after.state.vault_synced is True


@arun
async def test_pending_draft_does_not_touch_taninan_vault_on_wizard_submit(tmp_path: Path) -> None:
    """P1 garantisi korunur: bekleyen tanışma taslağı olsa bile wizard_submit taninan_vault'a 0 bayt yazar."""
    svc = _make_svc(tmp_path, vault="yok-vault", code="yok-kod")
    await svc.cmd_tanisma_finish(p.TanismaFinishParams(lang="tr", answers={"q01_hitap": "Deniz"}))

    existing = tmp_path / "existing_vault"
    (existing / "projeler").mkdir(parents=True)
    (existing / "AGENTS.md").write_text("# Var Olan\n", encoding="utf-8")
    before = snapshot_sha256(existing)

    await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr",
            user_name="Deniz",
            vault_root=str(existing),
            selected_tools=[],
            skill_profile="minimal",
        )
    )
    assert snapshot_sha256(existing) == before


@arun
async def test_taninan_vault_receives_pending_answers_only_with_explicit_consent(tmp_path: Path) -> None:
    """saha(a): tanınan vault'a yalnız `tanisma_aktar=True` ile ve yalnız iki tanışma dosyası yazılır."""
    svc = _make_svc(tmp_path, vault="yok-vault", code="yok-kod")
    await svc.cmd_tanisma_finish(
        p.TanismaFinishParams(lang="tr", answers={"q01_hitap": "Deniz", "q45_temel_degerler": "E4_ONAYLI"})
    )
    ws = await svc.cmd_wizard_status(None)
    assert ws.tanisma_bekliyor is True

    existing = tmp_path / "Çalışma Vault"  # Türkçe karakter + boşluklu yol
    (existing / "projeler").mkdir(parents=True)
    (existing / "AGENTS.md").write_text("# Var Olan\n", encoding="utf-8")
    (existing / "ozel").mkdir()
    (existing / "ozel" / "tanisma-cevaplari.md").write_text("ESKI_ELLE", encoding="utf-8")
    before = snapshot_sha256(existing)

    await svc.cmd_wizard_submit(
        p.SetupWizardSubmitParams(
            lang="tr", user_name="Deniz", vault_root=str(existing), selected_tools=[],
            skill_profile="minimal", tanisma_aktar=True,
        )
    )
    after = snapshot_sha256(existing)
    changed = {k for k in after if before.get(k) != after[k]}
    assert all(k.startswith(("ozel/tanisma-cevaplari", "00-ozet/Beni tan")) for k in changed), changed
    priv = (existing / "ozel" / "tanisma-cevaplari.md").read_text(encoding="utf-8")
    assert "E4_ONAYLI" in priv
    backups = list((existing / "ozel").glob("tanisma-cevaplari.*.md"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == "ESKI_ELLE"
    assert "E4_ONAYLI" not in (existing / "00-ozet" / "Beni tanı.md").read_text(encoding="utf-8")

    state_raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert "E4_ONAYLI" not in state_raw and tanisma.E4_DPAPI_KEY not in state_raw  # aktarım sonrası silindi
    assert (await svc.cmd_wizard_status(None)).tanisma_bekliyor is False


@arun
async def test_tanisma_aktar_yalniz_taninan_vaultta_gecerli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Denetim: istemci tanisma_aktar=True gönderse de sunucu vault kipini denetler; tanınmayan dolu klasöre yazmaz."""
    from masa_daemon.setup import service as svc_mod

    svc = _make_svc(tmp_path, vault="yok-vault", code="yok-kod")
    calls: list[str | None] = []
    monkeypatch.setattr(svc_mod.tanisma, "sync_pending_to_vault",
                        lambda *a, vault_mode=None, **k: calls.append(vault_mode))
    monkeypatch.setattr(svc, "_schedule_self_restart", lambda: False)
    for mode, expected in (("taninmayan_dolu", []), ("taninan_vault", ["taninan_vault"])):
        calls.clear()
        monkeypatch.setattr(svc_mod.wizard, "submit_wizard",
                            lambda *a, _m=mode, **k: (tmp_path / "v", _m, []))
        await svc.cmd_wizard_submit(p.SetupWizardSubmitParams(vault_root=str(tmp_path / "v"), tanisma_aktar=True))
        assert calls == expected, mode
    calls.clear()
    await svc.cmd_wizard_submit(p.SetupWizardSubmitParams(vault_root=str(tmp_path / "v"), tanisma_aktar=False))
    assert calls == [], "onay yoksa tanınan vault'a da yazılmaz"


def test_e4_draft_never_plaintext_on_disk_and_survives_restart(tmp_path: Path) -> None:
    """saha(a): E4 taslak diskte düz metin değil; yeniden okunca (daemon yeniden başlasa da) geri gelir."""
    svc = _make_svc(tmp_path)
    secret = "E4_DISK_SENTINEL_ğüşİ"
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Deniz", "q45_temel_degerler": secret})
    raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert secret not in raw and "Deniz" in raw
    got = tanisma.get_tanisma(svc.data_dir, svc.config)
    assert got["state"]["answers"]["q45_temel_degerler"] == secret


def test_e4_not_persisted_when_dpapi_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """saha(a): DPAPI yoksa E4 cevabı diske hiç yazılmaz (düz metne düşmez); E3 cevaplar yazılır."""
    def _fail(_data: bytes) -> bytes:
        raise tanisma.DpapiError("yok")
    monkeypatch.setattr(tanisma, "dpapi_protect", _fail)
    svc = _make_svc(tmp_path)
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Deniz", "q45_temel_degerler": "E4_YOK"})
    raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert "E4_YOK" not in raw and tanisma.E4_DPAPI_KEY not in raw and "Deniz" in raw


def test_legacy_plaintext_e4_draft_is_migrated_on_read(tmp_path: Path) -> None:
    """saha(a): 0.4.1 taslağındaki düz metin E4 cevabı ilk okumada şifreli bloğa taşınır."""
    svc = _make_svc(tmp_path)
    path = tanisma.state_file(svc.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "tamamlandi", "lang": "tr", "answers": {"q45_temel_degerler": "ESKI_DUZ"}}), encoding="utf-8")
    # Kilitsiz okuyucu (ör. wizard has_pending_sync) dosyayı yeniden yazmaz; taşıma yalnız kilit altındaki get'te
    doc = tanisma._read_state_doc(svc.data_dir)
    assert doc["answers"]["q45_temel_degerler"] == "ESKI_DUZ" and doc["e4_uyari"] is True
    assert tanisma.has_pending_sync(svc.data_dir) is True
    assert "ESKI_DUZ" in path.read_text(encoding="utf-8")
    got = tanisma.get_tanisma(svc.data_dir, svc.config)
    assert got["state"]["answers"]["q45_temel_degerler"] == "ESKI_DUZ" and got["state"]["e4_uyari"] is False
    assert "ESKI_DUZ" not in path.read_text(encoding="utf-8")


def _dpapi_bozuk(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(_data: bytes) -> bytes:
        raise tanisma.DpapiError("yok")
    monkeypatch.setattr(tanisma, "dpapi_protect", _fail)


def test_dpapi_bozukken_eski_duz_e4_silinmez_ve_uyarilir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Denetim: DPAPI çalışmazsa eski biçim taşıması eski düz metin E4'ü sessizce silmez; kullanıcı uyarılır, yeni E4
    düz metin yazılmaz."""
    _dpapi_bozuk(monkeypatch)
    svc = _make_svc(tmp_path)
    path = tanisma.state_file(svc.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "devam_ediyor", "lang": "tr",
                                "answers": {"q01_hitap": "Deniz", "q45_temel_degerler": "ESKI_DUZ"}}), encoding="utf-8")
    got = tanisma.get_tanisma(svc.data_dir, svc.config)
    assert got["state"]["e4_uyari"] is True and got["state"]["answers"]["q45_temel_degerler"] == "ESKI_DUZ"
    assert "ESKI_DUZ" in path.read_text(encoding="utf-8")
    e4_ids = [q.id for q in tanisma.load_question_bank("tr").questions if q.hassas_e4 and q.id != "q45_temel_degerler"]
    res = tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={e4_ids[0]: "YENI_E4", "q01_hitap": "Ada"})
    assert res["state"]["e4_uyari"] is True
    raw_disk = path.read_text(encoding="utf-8")
    assert "ESKI_DUZ" in raw_disk and "YENI_E4" not in raw_disk and "Ada" in raw_disk
    assert p.TanismaSaveDraftResult.model_validate(res).state.e4_uyari is True


def test_dpapi_bozukken_eski_sifreli_blok_korunur(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _make_svc(tmp_path)
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q45_temel_degerler": "SIFRELI"})
    blob = json.loads(tanisma.state_file(svc.data_dir).read_text(encoding="utf-8"))[tanisma.E4_DPAPI_KEY]
    _dpapi_bozuk(monkeypatch)
    res = tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Deniz"})
    assert res["state"]["e4_uyari"] is True
    on_disk = json.loads(tanisma.state_file(svc.data_dir).read_text(encoding="utf-8"))
    assert on_disk[tanisma.E4_DPAPI_KEY] == blob and "SIFRELI" not in json.dumps(on_disk)
    assert "e4_uyari" not in on_disk


def test_cozulemeyen_eski_blok_save_draftta_silinmez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Denetim2: başka kullanıcının/bozuk DPAPI bloğu çözülemese de save_draft onu silmez; DPAPI sonradan çözebilirse
    cevap geri gelir. Yeni E4 kendi bloğunda saklanır."""
    svc = _make_svc(tmp_path)
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q45_temel_degerler": "ESKI_SIFRELI"})
    path = tanisma.state_file(svc.data_dir)
    eski_blob = json.loads(path.read_text(encoding="utf-8"))[tanisma.E4_DPAPI_KEY]
    gercek = tanisma.dpapi_unprotect
    monkeypatch.setattr(tanisma, "dpapi_unprotect", lambda _b: (_ for _ in ()).throw(tanisma.DpapiError("yok")))
    e4_ids = [q.id for q in tanisma.load_question_bank("tr").questions if q.hassas_e4 and q.id != "q45_temel_degerler"]
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Deniz"})
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={e4_ids[0]: "YENI_E4"})
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk[tanisma.E4_UNREADABLE_KEY] == [eski_blob] and "YENI_E4" not in json.dumps(on_disk)
    monkeypatch.setattr(tanisma, "dpapi_unprotect", gercek)  # DPAPI geri geldi
    got = tanisma.get_tanisma(svc.data_dir, svc.config)["state"]["answers"]
    assert got["q45_temel_degerler"] == "ESKI_SIFRELI" and got[e4_ids[0]] == "YENI_E4" and got["q01_hitap"] == "Deniz"
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Ada"})
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert tanisma.E4_UNREADABLE_KEY not in on_disk, "çözülünce yeni bloğa katılır, eski liste kalkar"


def test_dpapi_bozukken_degistirilen_e4_eski_degere_donmez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dpapi_bozuk(monkeypatch)
    svc = _make_svc(tmp_path)
    path = tanisma.state_file(svc.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    e4 = [q.id for q in tanisma.load_question_bank("tr").questions if q.hassas_e4][:2]
    path.write_text(json.dumps({"status": "devam_ediyor", "lang": "tr",
                                "answers": {e4[0]: "ESKI_A", e4[1]: "ESKI_B"}}), encoding="utf-8")
    res = tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={e4[0]: "YENI_A"})
    assert res["state"]["e4_uyari"] is True
    disk = path.read_text(encoding="utf-8")
    assert "ESKI_A" not in disk and "YENI_A" not in disk, "değiştirilen cevap eskiye dönmez, yenisi düz yazılmaz"
    assert "ESKI_B" in disk, "dokunulmayan eski cevap korunur"


def test_corrupt_or_foreign_e4_blob_is_ignored(tmp_path: Path) -> None:
    svc = _make_svc(tmp_path)
    path = tanisma.state_file(svc.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "devam_ediyor", "lang": "tr", "answers": {}, tanisma.E4_DPAPI_KEY: "@@bozuk@@"}), encoding="utf-8")
    assert tanisma._read_state_doc(svc.data_dir)["answers"] == {}


@arun
async def test_no_answer_leakage_in_logs_repr_or_read_commands(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Kabul ölçütü (5): cevap metni daemon loglarına, repr'a sızmaz; read_token tüm tanisma.* komutlarında yasaktır."""
    secret = "GIZLI_CEVAP_SIZINTI_9981"
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())

    with caplog.at_level(logging.DEBUG):
        draft_params = p.TanismaSaveDraftParams(lang="tr", answers={"q01_hitap": secret, "q45_temel_degerler": secret})
        assert secret not in repr(draft_params)
        dres = await svc.cmd_tanisma_save_draft(draft_params)
        assert secret not in repr(dres)

        fparams = p.TanismaFinishParams(lang="tr", answers={"q01_hitap": secret, "q45_temel_degerler": secret})
        assert secret not in repr(fparams)
        fres = await svc.cmd_tanisma_finish(fparams)
        assert secret not in repr(fres)

        with pytest.raises(ControlError) as exc:
            await svc.cmd_tanisma_save_draft(p.TanismaSaveDraftParams(answers={"q99_bad": secret}))
        assert secret not in str(exc.value)

        await svc.cmd_tanisma_dismiss(p.TanismaDismissParams(reason="sonra"))

    assert secret not in caplog.text

    # read_token (MCP) hiçbir tanisma komutunu çağıramaz
    for cmd in ("tanisma.get", "tanisma.save_draft", "tanisma.finish", "tanisma.dismiss"):
        assert cmd in p.COMMANDS
        assert cmd not in auth.READ_COMMANDS


@arun
async def test_dismiss_preserves_partial_answers_and_sets_status(tmp_path: Path) -> None:
    """P5 kancası: dismiss status='reddedildi' yazar ama önceki taslak cevapları silmez."""
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())

    await svc.cmd_tanisma_save_draft(p.TanismaSaveDraftParams(answers={"q01_hitap": "Deniz"}, current_index=2))
    dis = await svc.cmd_tanisma_dismiss(p.TanismaDismissParams(reason="simdi_degil"))
    assert dis.state.status == "reddedildi"
    assert dis.state.dismissed_at is not None
    assert dis.state.answers == {"q01_hitap": "Deniz"}

    # Yeniden açılıp devam edildiğinde status devam_ediyor olur
    resumed = await svc.cmd_tanisma_save_draft(p.TanismaSaveDraftParams(current_index=3))
    assert resumed.state.status == "devam_ediyor"
    assert resumed.state.current_index == 3


def test_hardlink_target_rejected_for_private_file(tmp_path: Path) -> None:
    """Güvenlik: hedef ozel/tanisma-cevaplari.md hardlink ise yazma reddedilir."""
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())

    decoy = tmp_path / "decoy.md"
    decoy.write_text("orijinal", encoding="utf-8")
    priv = v / "ozel" / "tanisma-cevaplari.md"
    try:
        os.link(decoy, priv)
    except OSError:
        pytest.skip("Bu dosya sisteminde hardlink desteklenmiyor")

    with pytest.raises(tanisma.TanismaError, match="hardlink"):
        tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr", answers={"q45_temel_degerler": "Gizli"})
    assert decoy.read_text(encoding="utf-8") == "orijinal"


def test_finish_strips_e4_answers_from_local_draft_after_vault_write(tmp_path: Path) -> None:
    """Vault'a yazıldıktan sonra yerel taslaktan E4 cevapları silinir; durum ve E3 cevaplar kalır."""
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())
    answers = {"q01_hitap": "Deniz", "q45_temel_degerler": "E4_TASLAK_SENTINEL"}

    res = tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr", answers=answers)

    assert res["private_written"] is True
    raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert "E4_TASLAK_SENTINEL" not in raw
    doc = json.loads(raw)
    assert doc["status"] == "tamamlandi"
    assert doc["answers"]["q01_hitap"] == "Deniz"
    assert "q45_temel_degerler" not in doc["answers"]
    assert "E4_TASLAK_SENTINEL" in (v / "ozel" / "tanisma-cevaplari.md").read_text(encoding="utf-8")


def test_finish_keeps_e4_draft_when_vault_write_fails(tmp_path: Path) -> None:
    """Yazma başarısızsa taslaktaki E4 cevabı silinmez (veri kaybı yok)."""
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())
    tanisma.save_draft(svc.data_dir, svc.config, lang="tr", answers={"q45_temel_degerler": "E4_KALSIN"})
    ozel = v / "ozel"
    for child in ozel.iterdir():
        if child.is_file():
            child.unlink()
    ozel.rmdir()
    ozel.write_text("dosya", encoding="utf-8")  # ozel klasör yerine dosya: yazma başarısız

    with pytest.raises(Exception):
        tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr")

    raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert "E4_KALSIN" not in raw  # saha(a): bekleyen E4 diskte düz metin değil, DPAPI bloğunda
    assert tanisma._read_state_doc(svc.data_dir)["answers"].get("q45_temel_degerler") == "E4_KALSIN"


def test_sync_pending_strips_e4_after_successful_sync(tmp_path: Path) -> None:
    svc = _make_svc(tmp_path)  # vault yok: taslak yerelde kalır
    tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr", answers={"q01_hitap": "Deniz", "q45_temel_degerler": "E4_SYNC"})
    assert "E4_SYNC" not in tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")  # şifreli bekler
    assert tanisma._read_state_doc(svc.data_dir)["answers"]["q45_temel_degerler"] == "E4_SYNC"

    v = tmp_path / "vault2"
    vault_init.init_skeleton(v, lang="tr")
    assert tanisma.sync_pending_to_vault(svc.data_dir, v) is True

    raw = tanisma.state_file(svc.data_dir).read_text(encoding="utf-8")
    assert "E4_SYNC" not in raw
    assert json.loads(raw)["answers"]["q01_hitap"] == "Deniz"
    assert "E4_SYNC" in (v / "ozel" / "tanisma-cevaplari.md").read_text(encoding="utf-8")


def test_existing_private_answers_file_is_backed_up_not_silently_overwritten(tmp_path: Path) -> None:
    v = tmp_path / "vault"
    vault_init.init_skeleton(v, lang="tr")
    svc = _make_svc(tmp_path, vault=v.as_posix())
    priv = v / "ozel" / "tanisma-cevaplari.md"
    priv.parent.mkdir(parents=True, exist_ok=True)
    priv.write_text("ELLE_YAZILMIS_ESKI_ICERIK", encoding="utf-8")

    tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr", answers={"q45_temel_degerler": "Yeni"})

    backups = [p for p in priv.parent.glob("tanisma-cevaplari.*.md")]
    assert len(backups) == 1
    assert re.fullmatch(r"tanisma-cevaplari\.\d{8}-\d{6}(-\d+)?\.md", backups[0].name)
    assert backups[0].read_text(encoding="utf-8") == "ELLE_YAZILMIS_ESKI_ICERIK"
    assert "Yeni" in priv.read_text(encoding="utf-8")

    # İkinci yazma da yeni bir yedek üretir, eskisini ezmez.
    tanisma.finish_tanisma(svc.data_dir, svc.config, lang="tr", answers={"q46_inanc_felsefe": "Ikinci"})
    assert len(list(priv.parent.glob("tanisma-cevaplari.*.md"))) == 2
