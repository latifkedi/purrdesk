"""v0.3 madde 14: canlı vault fikirleri, alt madde ayrıştırma, izin listeli E4 kapısı, birleştirme ve uç noktalar."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, ideas
from masa_daemon.app import create_app
from masa_daemon.vault import gate
from masa_daemon.vault.ideas_source import (
    MAX_IDEA_FILE_BYTES,
    MAX_ITEMS_PER_FILE,
    VaultIdeasIndex,
    fold_tr,
    parse_inbox_ideas,
    parse_note_ideas,
    scan_vault_ideas,
)

HOST = "127.0.0.1:8770"
TOKEN = "v03-fikir-test"


def _ws_connect(client: TestClient):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": TOKEN, "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def _ws_call(ws, cmd: str, data: dict, rid: str = "1") -> dict:
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if "event" in msg:
            continue
        assert msg["id"] == rid
        return msg


def test_proje_fikirleri_alt_maddeler_ve_baslik_hiyerarsisi():
    md = """# Proje fikirleri

> Kısa açıklama.

## 1. Hayata Geçen veya Aktif Projeye Dönüşenler
1. **Sözlük dizini:** Çevrimdışı arama aracı olarak hayata geçti.

## 2. Yapay Zekâ ve Ses İşleme
11. **El yazması OCR modeli:** Eski metinleri okuyan derin öğrenme aracı.
12. **Doğrudan sesli model**: Metin katmanı olmadan çalışan yerel model.
  - Düşük gecikme hedefi

### Mobil Oyunlar
- [ ] **Kervan simülasyonu** — Ticaret rotaları ve kaynak yönetimi.
- [x] **Yılan roguelike:** 50 seviyeli özel elmalar.

## 3. Bırakılan Fikirler
- Eski masaüstü aracı: artık gerek yok.
"""
    items = parse_note_ideas(md, name="Proje fikirleri", rel_path="02-notlar/Proje fikirleri.md", mtime_ms=1_700_000_000_000)
    assert len(items) == 6
    by_title = {i["title"]: i for i in items}
    assert by_title["Sözlük dizini"]["status"] == "plana_alindi"
    assert by_title["Sözlük dizini"]["category"] == "Hayata Geçen veya Aktif Projeye Dönüşenler"
    assert by_title["El yazması OCR modeli"]["status"] == "demleniyor"
    assert by_title["El yazması OCR modeli"]["category"] == "Yapay Zekâ ve Ses İşleme"
    assert "Düşük gecikme hedefi" in by_title["Doğrudan sesli model"]["note"]
    assert by_title["Kervan simülasyonu"]["category"] == "Yapay Zekâ ve Ses İşleme / Mobil Oyunlar"
    assert by_title["Kervan simülasyonu"]["status"] == "demleniyor"
    assert by_title["Yılan roguelike"]["status"] == "plana_alindi"
    assert by_title["Eski masaüstü aracı"]["status"] == "birakildi"
    assert all(i["source"] == "vault_not" and i["file"] == "02-notlar/Proje fikirleri.md" for i in items)


def test_inbox_fikir_sarti_olmadan_tum_maddeler_ve_tarihler():
    md = """# Inbox
- 2026-11-23 · fırsat · Staj başvurusu son gün 15.01.2027
- 2026-11-27 04:27 · Tarayıcı paylaşım testi yapıldı
- [x] 2026-12-01 · Araçlar · Yer imi temizliği tamamlandı
* Sade madde (tarihsiz)
```markdown
- kod bloğu içindeki madde yok sayılır
```
Düz paragraf satırı yok sayılır.
"""
    items = parse_inbox_ideas(md, rel_path="inbox.md", mtime_ms=1_700_000_000_000)
    assert len(items) == 4
    assert items[0]["title"].startswith("fırsat · Staj başvurusu")
    assert items[0]["created_at"] != 1_700_000_000_000
    assert items[1]["title"] == "Tarayıcı paylaşım testi yapıldı"
    assert items[2]["status"] == "plana_alindi"
    assert items[3]["title"] == "Sade madde (tarihsiz)"
    assert all(i["source"] == "vault_inbox" and i["category"] == "Gelen kutusu" for i in items)


def test_izin_listesi_istisnasi_ve_fail_closed_korunur(tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "02-notlar").mkdir(parents=True)
    (vault / "ozel").mkdir()
    (vault / ".depolar").mkdir()

    # İzin listesinde, frontmatter YOK -> okunabilir
    (vault / "inbox.md").write_text("- 2026-12-01 · Yeni gelen madde\n", encoding="utf-8")
    # İzin listesinde, frontmatter var ama sensitivity yok (E4 de yok) -> okunabilir
    (vault / "02-notlar" / "Proje fikirleri.md").write_text(
        "---\ntags: [genel]\n---\n## Web\n1. **Harita aracı:** açıklama\n",
        encoding="utf-8",
    )
    # İzin listesinde DEĞİL ve frontmatter yok -> GİZLİ (fail-closed bozulmadı)
    (vault / "02-notlar" / "Frontmattersiz.md").write_text("- Gizli kalması gereken satır\n", encoding="utf-8")
    # İzin listesinde DEĞİL ve sensitivity eksik -> GİZLİ
    (vault / "02-notlar" / "Duyarliliksiz.md").write_text("---\ntype: fikir\n---\n- Sızmamalı\n", encoding="utf-8")
    # İzin listesinde DEĞİL, E1 + type: FİKİR (Türkçe büyük harf) -> okunabilir
    (vault / "02-notlar" / "Fikir Notu.md").write_text(
        "---\nsensitivity: E1\ntype: FİKİR\n---\n## Oyun\n- **Bulmaca:** kısa not\n",
        encoding="utf-8",
    )
    # Kapalı klasörler: ASLA okunmaz
    (vault / "ozel" / "Gizli.md").write_text("---\nsensitivity: E1\ntype: fikir\n---\n- Özel sır\n", encoding="utf-8")
    (vault / ".depolar" / "Depo.md").write_text("---\nsensitivity: E1\ntype: fikir\n---\n- Depo sırrı\n", encoding="utf-8")

    # Ortak gate.is_visible hâlâ fail-closed
    assert gate.is_visible("- frontmatter yok\n") is False
    assert gate.is_visible("---\ntags: [genel]\n---\nmetin\n") is False

    found = scan_vault_ideas(vault)
    titles = {i["title"] for i in found}
    assert titles == {"Yeni gelen madde", "Harita aracı", "Bulmaca"}

    # İzin listeli dosyaya E4 eklenirse ANINDA gizlenir
    for bad_fm in (
        "---\nsensitivity: E4\n---\n- Sızmamalı\n",
        "---\ngizlilik: E4\n---\n- Sızmamalı\n",
        "---\ntags: [e4]\n---\n- Sızmamalı\n",
        "---\nsensitivity: E2\n---\nbozuk\rcr\n",
    ):
        (vault / "inbox.md").write_bytes(bad_fm.encode("utf-8"))
        assert not any(i["file"] == "inbox.md" for i in scan_vault_ideas(vault))


def test_config_ideas_sources_ozel_ve_kacisi_reddeder(tmp_path: Path):
    (tmp_path / "masa.local.toml").write_text(
        '[ideas]\nsources = ["ozel/a.md", ".depolar/b.md", "../disari.md", "C:/x.md", "Özel/c.md", "02-notlar/Havuz.md"]\n',
        encoding="utf-8",
    )
    cfg = config.load_config(tmp_path, 8770)
    assert cfg.idea_sources == ("02-notlar/Havuz.md",)

    (tmp_path / "masa.local.toml").write_text("[ideas]\nsources = []\n", encoding="utf-8")
    assert config.load_config(tmp_path, 8770).idea_sources == ()


def test_uc_noktalar_crlf_bom_buyuk_dosya_bozuk_md_ve_turkce(tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "02-notlar").mkdir(parents=True)

    # BOM + karışık CRLF/LF + satır sonu olmayan dosya
    bom_crlf = "\ufeff---\r\nsensitivity: E2\r\n---\r\n## IŞIK VE İLETİŞİM\r\n1. **İstanbul haritası:** İlk satır\r\n2. **Işık sensörü:** Son satır"
    (vault / "02-notlar" / "Proje fikirleri.md").write_bytes(bom_crlf.encode("utf-8"))
    found = scan_vault_ideas(vault)
    assert [i["title"] for i in found] == ["İstanbul haritası", "Işık sensörü"]
    assert found[0]["category"] == "IŞIK VE İLETİŞİM"

    # Türkçe büyük/küçük harf katlaması (İ/I/ı/i)
    assert fold_tr("İSTANBUL") == fold_tr("istanbul")
    assert fold_tr("IŞIK") == fold_tr("ışık")
    assert fold_tr("FİKİR") == fold_tr("fikir")

    # Bozuk markdown (kapanmamış bold, wikilink, boş başlık, denetim karakteri)
    broken = "##   \n- **Kapanmamış başlık \x07 [[yarım\n- **Normal:** açıklama\n```\n- kod içinde\n"
    parsed = parse_note_ideas(broken, name="Bozuk", rel_path="02-notlar/Bozuk.md")
    assert len(parsed) == 2
    assert "\x07" not in parsed[0]["title"]

    # Bozuk UTF-8 baytları -> fail-closed boş
    (vault / "inbox.md").write_bytes(b"\xff\xfe- gecersiz utf8\n")
    assert not any(i["file"] == "inbox.md" for i in scan_vault_ideas(vault))

    # Büyük dosya (> MAX_IDEA_FILE_BYTES) + çok-baytlı Türkçe karakter sınırda: çökmez, üst sınıra uyar
    line = "- **Örnek büyük fikir satırı şğüöçı:** " + ("ş" * 120) + "\n"
    big_count = (MAX_IDEA_FILE_BYTES // len(line.encode("utf-8"))) + 50
    (vault / "inbox.md").write_bytes((line * big_count).encode("utf-8"))
    big_items = [i for i in scan_vault_ideas(vault) if i["file"] == "inbox.md"]
    assert 1 <= len(big_items) <= MAX_ITEMS_PER_FILE


def test_yinelenen_birlesir_yerel_ve_iki_vault_kaynagi():
    local = [
        {"id": 7, "title": "Işık Sensörü", "note": "", "status": "plana_alindi",
         "source": "masa", "origin": None, "created_at": 2000, "updated_at": 2000},
    ]
    vault = [
        {"origin": "inbox:111", "title": "IŞIK SENSÖRÜ", "note": "Gelen kutusu notu", "status": "demleniyor",
         "source": "vault_inbox", "file": "inbox.md", "category": "Gelen kutusu", "created_at": 1500, "updated_at": 1500},
        {"origin": "inbox:222", "title": "Çevrimdışı Sözlük", "note": "kısa", "status": "demleniyor",
         "source": "vault_inbox", "file": "inbox.md", "category": "Gelen kutusu", "created_at": 1000, "updated_at": 1000},
        {"origin": "not:proje:333", "title": "Çevrimdışı sözlük", "note": "Ayrıntılı not açıklaması", "status": "demleniyor",
         "source": "vault_not", "file": "02-notlar/Proje fikirleri.md", "category": "Araçlar", "created_at": 1200, "updated_at": 1200},
    ]
    merged = ideas.merge_ideas(local, vault)
    assert len(merged) == 2
    # Yerel + vault eşleşmesi: yerel kayıt düzenlenebilir kalır, vault notu ve kaynakları birleşir
    first = next(x for x in merged if x["id"] == 7)
    assert first["readonly"] is False
    assert first["status"] == "plana_alindi"
    assert first["note"] == "Gelen kutusu notu"
    assert first["file"] == "inbox.md"
    assert set(first["sources"]) == {"masa", "vault_inbox"}
    # İki vault dosyasında yinelenen fikir: vault_not tercih edilir, iki kaynak rozeti birden saklanır
    second = next(x for x in merged if x["id"] == 0)
    assert second["readonly"] is True
    assert second["source"] == "vault_not"
    assert second["category"] == "Araçlar"
    assert set(second["sources"]) == {"vault_inbox", "vault_not"}

    # Türkçe arama + kaynak süzgeci
    assert len(ideas.merge_ideas(local, vault, query="isik")) == 1
    assert len(ideas.merge_ideas(local, vault, source="vault_inbox")) == 2
    assert len(ideas.merge_ideas(local, vault, source="masa")) == 1


def test_poller_canli_tazeleme_silinen_satir_ve_ws_olayi(tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "02-notlar").mkdir(parents=True)
    inbox = vault / "inbox.md"
    ideas_md = vault / "02-notlar" / "Proje fikirleri.md"
    inbox.write_text("- 2026-12-01 · İlk gelen fikir\n- 2026-12-02 · Silinecek satır\n", encoding="utf-8")
    ideas_md.write_text("## Oyun\n1. **Harita oyunu:** strateji\n", encoding="utf-8")
    (tmp_path / "masa.local.toml").write_text(f'[paths]\nvault_root = "{vault.as_posix()}"\n', encoding="utf-8")

    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    vault_before = {p: p.read_bytes() for p in vault.rglob("*.md")}

    with TestClient(app, base_url=f"http://{HOST}") as client:
        ws = _ws_connect(client)
        # Otomatik ve canlı liste: elle içe aktarmadan 3 vault fikri gelir
        res = _ws_call(ws, "idea.list", {}, "1")
        assert res["ok"] is True
        titles = {i["title"] for i in res["data"]["ideas"]}
        assert titles == {"İlk gelen fikir", "Silinecek satır", "Harita oyunu"}

        # Yerel ekleme -> SQLite'ta durur, vault'a DOKUNMAZ
        add_r = _ws_call(ws, "idea.add", {"title": "Yerel fikir", "note": "sadece masa"}, "2")
        assert add_r["ok"] is True and add_r["data"]["readonly"] is False
        assert {p: p.read_bytes() for p in vault.rglob("*.md")} == vault_before

        # Vault dosyasında satır sil + yeni satır ekle -> Poller refresh ideas.changed yayar
        inbox.write_text("- 2026-12-01 · İlk gelen fikir\n- 2026-12-02 · Yeni eklenen satır\n", encoding="utf-8")
        # mtime farkı garanti (Windows dosya sistemi granülaritesi)
        st = inbox.stat()
        os.utime(inbox, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        app.state.vault.refresh(publish=True)

        seen_evt = None
        for _ in range(10):
            msg = ws.receive_json()
            if msg.get("event") == "ideas.changed":
                seen_evt = msg
                break
        assert seen_evt is not None
        evt_titles = {i["title"] for i in seen_evt["data"]["ideas"]}
        assert "Yeni eklenen satır" in evt_titles
        assert "Silinecek satır" not in evt_titles
        assert "Yerel fikir" in evt_titles

        # Sorgu ve kaynak süzgeci WS üzerinden çalışır
        qres = _ws_call(ws, "idea.list", {"query": "HARİTA", "source": "vault_not"}, "3")
        assert [i["title"] for i in qres["data"]["ideas"]] == ["Harita oyunu"]
        ws.__exit__(None, None, None)


def test_index_dosya_silinince_temizlenir(tmp_path: Path):
    vault = tmp_path / "vault"
    vault.mkdir()
    inbox = vault / "inbox.md"
    inbox.write_text("- Geçici madde\n", encoding="utf-8")
    idx = VaultIdeasIndex(vault)
    assert len(idx.items()) == 1
    assert idx.refresh() is False  # değişiklik yoksa False
    inbox.unlink()
    assert idx.refresh() is True
    assert idx.items() == []
