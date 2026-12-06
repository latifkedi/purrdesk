"""v0.4 P4 servis ve WS RPC testleri: 0-yazma önizleme, ham-veri/vault ayrımı, idempotency, ağsız işlem, log sızıntısı."""

from __future__ import annotations

import json
import logging
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from masa_daemon import config as cfg_mod
from masa_daemon.app import create_app
from masa_daemon.importer import guvenlik as sec
from masa_daemon.importer import servis
from masa_daemon.setup import vault_init


def _make_new_vault(tmp_path: Path) -> tuple[Path, Path, Path]:
    data_dir = tmp_path / "data"
    vault_root = tmp_path / "vault"
    raw_dir = tmp_path / "purrdesk-veri" / "ham-veri"
    vault_init.init_skeleton(vault_root, user_name="Test", lang="tr", raw_data_dir=raw_dir)
    (data_dir / "kurulum").mkdir(parents=True, exist_ok=True)
    (data_dir / "kurulum" / "durum.json").write_text(
        json.dumps({
            "sihirbaz": {
                "lang": "tr",
                "vault_root": str(vault_root),
                "vault_mode": "yeni_iskelet",
                "raw_data_dir": str(raw_dir),
            }
        }),
        encoding="utf-8",
    )
    return data_dir, vault_root, raw_dir


def _snapshot_tree(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_preview_sifir_yazma_ve_ag_yok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir, vault_root, raw_dir = _make_new_vault(tmp_path)
    bm = tmp_path / "downloads" / "bookmarks.html"
    bm.parent.mkdir(parents=True)
    bm.write_text('<DL><DT><H3>Work</H3><DL><DT><A HREF="https://docs.example.org">Docs</A></DL></DL>', encoding="utf-8")

    # Ağ çağrısı tamamen yasak
    def _deny_net(*_args, **_kwargs):
        raise AssertionError("yerel ayrıştırıcı ağa çıkamaz")

    monkeypatch.setattr(socket, "create_connection", _deny_net)

    before_vault = _snapshot_tree(vault_root)
    assert not raw_dir.exists()

    res = servis.preview_import(data_dir, source_id="bookmarks", file_path=str(bm), lang="tr", today="2026-12-03")
    assert res["sensitivity"] == "E3"
    assert res["allow_external_ai"] is False
    assert res["target_vault_rel"].startswith("03-kaynaklar/")
    assert res["item_count"] == 1
    assert "allow_external_ai: false" in res["markdown_preview"]

    # 0 bayt yazma garantisi
    assert _snapshot_tree(vault_root) == before_vault
    assert not raw_dir.exists()


def test_commit_ham_dosya_vault_disinda_ozet_vaultta_ve_idempotent(tmp_path: Path) -> None:
    data_dir, vault_root, raw_dir = _make_new_vault(tmp_path)
    bm = tmp_path / "downloads" / "bookmarks.html"
    bm.parent.mkdir(parents=True)
    bm.write_text('<DL><DT><H3>Dev</H3><DL><DT><A HREF="https://api.example.com/v1">API</A></DL></DL>', encoding="utf-8")

    c1 = servis.commit_import(data_dir, source_id="bookmarks", file_path=str(bm), lang="tr", today="2026-12-03")
    assert c1["raw_copied"] is True
    assert c1["vault_written"] is True
    assert c1["duplicate"] is False
    assert c1["sensitivity"] == "E3"

    raw_arch = Path(c1["raw_archive_path"])
    assert raw_arch.is_file()
    assert not str(raw_arch).startswith(str(vault_root))
    assert Path(c1["manifest_path"]).is_file()

    # Vault içinde hiçbir .html ham dosya yok; yalnız .md özet var
    assert list(vault_root.rglob("*.html")) == []
    vault_note = vault_root / c1["vault_note_rel"]
    assert vault_note.is_file()
    note_txt = vault_note.read_text(encoding="utf-8")
    assert "sensitivity: E3" in note_txt
    assert "allow_external_ai: false" in note_txt

    # Yinelenen içe aktarma idempotent
    c2 = servis.commit_import(data_dir, source_id="bookmarks", file_path=str(bm), lang="tr", today="2026-12-03")
    assert c2["duplicate"] is True
    assert c2["raw_copied"] is False
    assert c2["vault_written"] is False
    assert c2["raw_archive_path"] == c1["raw_archive_path"]
    assert c2["vault_note_rel"] == c1["vault_note_rel"]


def test_commit_whatsapp_e4_yalniz_ozel_altina_ve_log_sizintisi_yok(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    data_dir, vault_root, _ = _make_new_vault(tmp_path)
    wa = tmp_path / "downloads" / "chat.txt"
    wa.parent.mkdir(parents=True)
    wa.write_text(
        "15.11.2026 10:00 - Alex: PRIVATE_LINE_TOKEN_98123\n"
        "15.11.2026 10:01 - Jordan: THIRD_PARTY_LINE_77654\n",
        encoding="utf-8",
    )

    with caplog.at_level(logging.DEBUG):
        res = servis.commit_import(
            data_dir,
            source_id="whatsapp",
            file_path=str(wa),
            selected_sender="Alex",
            include_messages=False,
            today="2026-12-03",
        )
    assert res["sensitivity"] == "E4"
    assert res["vault_note_rel"].startswith("ozel/")
    note_txt = (vault_root / res["vault_note_rel"]).read_text(encoding="utf-8")
    assert "sensitivity: E4" in note_txt
    assert "allow_external_ai: false" in note_txt
    assert "PRIVATE_LINE_TOKEN_98123" not in note_txt
    assert "THIRD_PARTY_LINE_77654" not in note_txt
    assert "PRIVATE_LINE_TOKEN_98123" not in caplog.text
    assert "THIRD_PARTY_LINE_77654" not in caplog.text


def test_taninan_vault_onaysiz_yazmaz_ve_vault_ici_raw_dir_reddedilir(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    vault_root = tmp_path / "existing-vault"
    (vault_root / "projeler").mkdir(parents=True)
    (vault_root / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    raw_dir = tmp_path / "external-raw"
    (data_dir / "kurulum").mkdir(parents=True, exist_ok=True)
    (data_dir / "kurulum" / "durum.json").write_text(
        json.dumps({
            "sihirbaz": {
                "lang": "tr",
                "vault_root": str(vault_root),
                "vault_mode": "taninan_vault",
                "raw_data_dir": str(raw_dir),
            }
        }),
        encoding="utf-8",
    )
    bm = tmp_path / "bookmarks.html"
    bm.write_text('<A HREF="https://example.org">Ex</A>', encoding="utf-8")

    # Vault içi ham-veri klasörü reddedilir
    with pytest.raises(sec.ImporterError, match="vault klasörünün içinde"):
        servis.preview_import(data_dir, source_id="bookmarks", file_path=str(bm), raw_data_dir=str(vault_root / "ham"))

    # taninan_vault: confirm_vault_write=False iken reddedilir ve vault'a 0 bayt yazılır
    before = _snapshot_tree(vault_root)
    with pytest.raises(sec.ImporterError, match="confirm_vault_write"):
        servis.commit_import(data_dir, source_id="bookmarks", file_path=str(bm), confirm_vault_write=False)
    assert _snapshot_tree(vault_root) == before

    # Açık onayla yazar
    ok = servis.commit_import(data_dir, source_id="bookmarks", file_path=str(bm), confirm_vault_write=True)
    assert ok["vault_written"] is True


def test_ws_rpc_icerial_sources_preview_commit(tmp_path: Path) -> None:
    data_dir, vault_root, raw_dir = _make_new_vault(tmp_path)
    code_root = tmp_path / "code"
    code_root.mkdir()
    cfg = cfg_mod.Config(
        root=tmp_path,
        host="127.0.0.1",
        port=8770,
        vault_root=vault_root,
        code_root=code_root,
        data_dir=data_dir,
        max_terminals=2,
        profiles={},
        accounts=(),
    )
    app = create_app(cfg, "test-token-123456")

    bm = tmp_path / "bookmarks.html"
    bm.write_text('<DL><DT><A HREF="https://docs.example.org">Docs</A></DL>', encoding="utf-8")

    with TestClient(app, base_url="http://127.0.0.1:8770") as client:
        with client.websocket_connect(
            "/ws/control",
            headers={"host": "127.0.0.1:8770", "origin": "http://127.0.0.1:5173"},
        ) as ws:
            ws.send_json({"v": 1, "id": "1", "cmd": "hello", "data": {"token": "test-token-123456", "protocol_version": 1}})
            hello = ws.receive_json()
            assert hello["ok"] is True

            ws.send_json({"v": 1, "id": "2", "cmd": "icerial.sources", "data": {"lang": "en"}})
            src_resp = ws.receive_json()
            assert src_resp["ok"] is True
            assert len(src_resp["data"]["sources"]) == 13
            assert src_resp["data"]["lang"] == "en"

            ws.send_json({
                "v": 1,
                "id": "3",
                "cmd": "icerial.preview",
                "data": {"source_id": "bookmarks", "file_path": str(bm), "lang": "en"},
            })
            prev_resp = ws.receive_json()
            assert prev_resp["ok"] is True
            assert prev_resp["data"]["item_count"] == 1
            assert not raw_dir.exists()

            ws.send_json({
                "v": 1,
                "id": "4",
                "cmd": "icerial.commit",
                "data": {"source_id": "bookmarks", "file_path": str(bm), "lang": "en", "write_to_vault": True},
            })
            com_resp = ws.receive_json()
            assert com_resp["ok"] is True
            assert com_resp["data"]["vault_written"] is True
            assert com_resp["data"]["raw_copied"] is True

            # Kötü yol -> bad_request (içerik sızdırmaz)
            ws.send_json({
                "v": 1,
                "id": "5",
                "cmd": "icerial.preview",
                "data": {"source_id": "bookmarks", "file_path": str(vault_root / "ozel" / "nope.html")},
            })
            err_resp = ws.receive_json()
            assert err_resp["ok"] is False
            assert err_resp["error"]["code"] == "bad_request"
