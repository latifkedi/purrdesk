"""Paket C: Notlara resim ve video ekleme — sihirli bayt, akış/sınır, imzalı URL, Range 206, GC, yarış ve güvenlik."""

from __future__ import annotations

import dataclasses
import errno
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from urllib.parse import quote

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, note_media, notes
from masa_daemon.app import create_app


def _no_grace(app) -> None:
    """Eski GC testleri: yükleme sonrası GC muafiyetini kapat (muafiyet ayrı testte)."""
    store = app.state.note_media
    store.cfg = dataclasses.replace(store.cfg, gc_grace_s=0)

TOKEN = "medya-test-gizli-token"
HOST = "127.0.0.1:8770"
ORIGIN = "http://tauri.localhost"

# Minimal geçerli sihirli bayt dizileri (gerçek kişi adı/yolu yok)
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x000\x01\x00\x9d\x01*\x01\x00\x01\x00\x02\x004%\xa4\x00"
MP4_BYTES = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 100
WEBM_BYTES = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm\x42\x87\x81\x02" + b"\x00" * 64


def _ws_connect(client: TestClient):
    ws = client.websocket_connect("/ws/control", headers={"origin": ORIGIN, "host": HOST})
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


def _upload(client: TestClient, payload: bytes, name: str = "ornek.png", *, token: str | None = TOKEN,
            origin: str | None = ORIGIN):
    headers = {"host": HOST}
    if token is not None:
        headers["x-masa-token"] = token
    if origin is not None:
        headers["origin"] = origin
    if name:
        headers["x-masa-filename"] = quote(name)
    return client.post("/api/notes/media", content=payload, headers=headers)


# --- 1. Sihirli bayt doğrulama + XSS/SVG/HTML reddi ---

@pytest.mark.parametrize("payload,mime,ext,kind", [
    (PNG_BYTES, "image/png", "png", "image"),
    (JPEG_BYTES, "image/jpeg", "jpg", "image"),
    (GIF_BYTES, "image/gif", "gif", "image"),
    (WEBP_BYTES, "image/webp", "webp", "image"),
    (MP4_BYTES, "video/mp4", "mp4", "video"),
    (WEBM_BYTES, "video/webm", "webm", "video"),
])
def test_izinli_turler_sihirli_baytla_taninir(tmp_path, payload, mime, ext, kind):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        # Uzantı kasten yanlış (.txt): sihirli bayta güvenilir
        res = _upload(client, payload, "dosya.txt")
        assert res.status_code == 201, res.text
        body = res.json()
        sha = hashlib.sha256(payload).hexdigest()
        assert body["sha256"] == sha
        assert body["mime"] == mime
        assert body["kind"] == kind
        assert body["size_bytes"] == len(payload)
        disk_path = tmp_path / "data" / "notes-media" / sha[:2] / f"{sha}.{ext}"
        assert disk_path.is_file() and disk_path.read_bytes() == payload

        # İmzalı URL ile sunum + güvenlik başlıkları
        assert TOKEN not in body["url"]
        get_res = client.get(body["url"], headers={"host": HOST, "origin": ORIGIN})
        assert get_res.status_code == 200
        assert get_res.content == payload
        assert get_res.headers["content-type"].startswith(mime)
        assert get_res.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in get_res.headers["content-security-policy"]
        assert get_res.headers["accept-ranges"] == "bytes"


@pytest.mark.parametrize("bad_name,bad_payload,expected_status", [
    ("vektor.svg", b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>', 415),
    ("xml.svg", b'<?xml version="1.0"?><svg></svg>', 415),
    ("sahte.png", b"<!DOCTYPE html><html><script>alert(1)</script></html>", 415),
    ("sayfa.html", b"<html><body>merhaba</body></html>", 415),
    ("sahte.mp4", b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00avif", 415),
    ("matroska.webm", b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x88matroska", 415),
    ("bos.png", b"", 400),
])
def test_svg_html_sahte_uzanti_ve_bos_dosya_reddedilir(tmp_path, bad_name, bad_payload, expected_status):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        res = _upload(client, bad_payload, bad_name)
        assert res.status_code == expected_status, res.text
        tmp_dir = tmp_path / "data" / "notes-media" / ".tmp"
        assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


# --- 2. Boyut sınırı (masa.toml), akışla yazma ve yarım dosya kalmaması ---

def test_boyut_siniri_masa_toml_ve_yarim_dosya_yok(tmp_path, monkeypatch):
    (tmp_path / "masa.toml").write_text("[notes]\nmax_image_mb = 1\nmax_video_mb = 2\n", encoding="utf-8")
    cfg = config.load_config(tmp_path, 8770)
    assert cfg.note_media.max_image_mb == 1 and cfg.note_media.max_video_mb == 2

    # Hızlı akış testi için sınırları küçük değerlere indirelim (resim 1 KiB, video 2 KiB)
    monkeypatch.setattr(config.NoteMediaConfig, "max_image_bytes", property(lambda _s: 1024))
    monkeypatch.setattr(config.NoteMediaConfig, "max_video_bytes", property(lambda _s: 2048))

    app = create_app(cfg, TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        big_png = PNG_BYTES + (b"x" * 1200)
        res = _upload(client, big_png, "buyuk.png")
        assert res.status_code == 413
        assert "resim çok büyük" in res.json()["detail"]

        big_mp4 = MP4_BYTES + (b"\x00" * 2100)
        res2 = _upload(client, big_mp4, "buyuk.mp4")
        assert res2.status_code == 413
        assert "video çok büyük" in res2.json()["detail"]

        # Küçük video kabul edilir (sınır içinde)
        ok_mp4 = MP4_BYTES + (b"\x01" * 500)
        assert _upload(client, ok_mp4, "kucuk.mp4").status_code == 201

        # Yarım dosya hiç kalmamış olmalı
        tmp_dir = tmp_path / "data" / "notes-media" / ".tmp"
        assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


def test_akista_content_length_olmadan_sinir_asimi_yarim_dosya_birakmaz(tmp_path):
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    store: note_media.NoteMediaStore = app.state.note_media
    # 512 bayt sınırı ile akışlı doğrulama
    store.cfg = config.NoteMediaConfig(max_image_mb=1, max_video_mb=1)

    async def big_chunks():
        yield PNG_BYTES
        for _ in range(32):
            yield b"a" * 64 * 1024  # 2 MiB > 1 MiB

    import asyncio
    with pytest.raises(note_media.MediaError) as exc:
        asyncio.run(store.save_stream(big_chunks(), original_name="akis.png", content_length=None))
    assert exc.value.status_code == 413
    assert list((tmp_path / "data" / "notes-media" / ".tmp").iterdir()) == []


# --- 3. İmzalı URL güvenliği, süre dolumu ve yol geçişi ---

def test_imza_suresi_oynanmis_url_ve_yol_gecisi_403(tmp_path):
    now = [1_700_000_000]
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.note_media.signer._now = lambda: now[0]

    with TestClient(app, base_url=f"http://{HOST}") as client:
        res = _upload(client, PNG_BYTES, "kedi.png")
        assert res.status_code == 201
        sha = res.json()["sha256"]
        url = res.json()["url"]

        # Geçerli anda 200
        assert client.get(url, headers={"host": HOST}).status_code == 200

        # Oynanmış imza -> 403
        tampered = url[:-1] + ("0" if url[-1] != "0" else "1")
        assert client.get(tampered, headers={"host": HOST}).status_code == 403

        # İmzasız -> 403
        assert client.get(f"/media/notes/{sha}", headers={"host": HOST}).status_code == 403

        # Başka sha256 ile aynı exp/sig -> 403
        qs = url.split("?", 1)[1]
        other_sha = "0" * 64
        assert client.get(f"/media/notes/{other_sha}?{qs}", headers={"host": HOST}).status_code == 403

        # Yol geçişi denemeleri -> 403 (veya router 404, asla 200 değil)
        for evil in (
            f"/media/notes/..%2F..%2Fmasa.toml?{qs}",
            f"/media/notes/..\\..\\masa.toml?{qs}",
            f"/media/notes/C:/Windows/win.ini?{qs}",
            f"/media/notes/{sha.upper()}?{qs}",
        ):
            r = client.get(evil, headers={"host": HOST})
            assert r.status_code in (400, 403, 404), (evil, r.status_code)

        # Süre dolunca 403
        now[0] += note_media.SIGN_TTL_S + 1
        assert client.get(url, headers={"host": HOST}).status_code == 403

        # WS note.media_sign ile yeni imzalı URL alınır ve 200 verir
        ws = _ws_connect(client)
        signed = _ws_call(ws, "note.media_sign", {"sha256": sha}, "s1")
        assert signed["ok"] is True
        assert client.get(signed["data"]["url"], headers={"host": HOST}).status_code == 200
        ws.__exit__(None, None, None)


def test_yukleme_kimlik_ve_cors_siniri(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        assert _upload(client, PNG_BYTES, token=None).status_code == 401
        assert _upload(client, PNG_BYTES, token="yanlis").status_code == 401
        assert _upload(client, PNG_BYTES, origin="https://saldirgan.example").status_code == 403

        opt = client.options("/api/notes/media", headers={"host": HOST, "origin": ORIGIN})
        assert opt.status_code == 204
        assert opt.headers["access-control-allow-origin"] == ORIGIN


# --- 4. Video HTTP Range (206) desteği ---

def test_video_http_range_206_ve_416(tmp_path):
    video = MP4_BYTES + bytes(range(256)) * 4
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        url = _upload(client, video, "deneme klip.mp4").json()["url"]

        # İlk aralık: 0-63
        r1 = client.get(url, headers={"host": HOST, "range": "bytes=0-63"})
        assert r1.status_code == 206
        assert r1.content == video[:64]
        assert r1.headers["content-range"] == f"bytes 0-63/{len(video)}"
        assert r1.headers["content-length"] == "64"
        assert r1.headers["content-type"].startswith("video/mp4")

        # Açık uçlu aralık: 100-
        r2 = client.get(url, headers={"host": HOST, "range": "bytes=100-"})
        assert r2.status_code == 206
        assert r2.content == video[100:]
        assert r2.headers["content-range"] == f"bytes 100-{len(video) - 1}/{len(video)}"

        # Sondan aralık (suffix): -32
        r3 = client.get(url, headers={"host": HOST, "range": "bytes=-32"})
        assert r3.status_code == 206
        assert r3.content == video[-32:]
        assert r3.headers["content-range"] == f"bytes {len(video) - 32}-{len(video) - 1}/{len(video)}"

        # HEAD + Range
        h = client.head(url, headers={"host": HOST, "range": "bytes=0-15"})
        assert h.status_code == 206 and h.content == b"" and h.headers["content-length"] == "16"

        # Sınır dışı Range -> 416
        bad = client.get(url, headers={"host": HOST, "range": f"bytes={len(video) + 10}-"})
        assert bad.status_code == 416
        assert bad.headers["content-range"] == f"bytes */{len(video)}"


# --- 5. Türkçe/boşluklu özgün ad, tek kopya (dedup), çoktan-çoğa, GC ---

def test_turkce_ad_tek_kopya_coktan_coga_ve_cop_toplayici(tmp_path):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    _no_grace(app)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        up1 = _upload(client, PNG_BYTES, "Çalışma ödevi ş.png")
        up2 = _upload(client, PNG_BYTES, "ikinci kopya.png")
        assert up1.status_code == 201 and up2.status_code == 201
        sha = up1.json()["sha256"]
        assert up2.json()["sha256"] == sha
        assert up1.json()["original_name"] == "Çalışma ödevi ş.png"

        # Yol geçişli dosya adı yalnız taban ad olarak saklanır
        up3 = _upload(client, JPEG_BYTES, "..\\..\\gizli\\foto 1.jpg")
        assert up3.json()["original_name"] == "foto 1.jpg"
        sha_jpg = up3.json()["sha256"]

        # Diskte aynı PNG için yalnız tek dosya var
        bucket = tmp_path / "data" / "notes-media" / sha[:2]
        assert list(bucket.iterdir()) == [bucket / f"{sha}.png"]

        ws = _ws_connect(client)
        # Aynı sha256 bir notta iki kez verilse de tek ilişki oluşur; yalnız medya (boş metin) kabul edilir
        n1 = _ws_call(ws, "note.add", {
            "text": "",
            "media": [
                {"sha256": sha, "original_name": "Çalışma ödevi ş.png"},
                {"sha256": sha, "original_name": "tekrar.png"},
            ],
        }, "1")
        assert n1["ok"] is True
        assert len(n1["data"]["media"]) == 1
        assert n1["data"]["media"][0]["original_name"] == "Çalışma ödevi ş.png"
        n1_id = n1["data"]["id"]

        # İkinci nota da aynı PNG bağlanır (çoktan-çoğa)
        n2 = _ws_call(ws, "note.add", {
            "text": "ikinci not",
            "media": [{"sha256": sha, "original_name": "ortak.png"}],
        }, "2")
        n2_id = n2["data"]["id"]

        # Mevcut nota JPEG bağla, tekrar bağlama idempotent tek kopya
        att = _ws_call(ws, "note.media_attach", {"note_id": n2_id, "sha256": sha_jpg, "original_name": "foto 1.jpg"}, "3")
        assert len(att["data"]["media"]) == 2
        att2 = _ws_call(ws, "note.media_attach", {"note_id": n2_id, "sha256": sha_jpg, "original_name": "foto 1.jpg"}, "4")
        assert len(att2["data"]["media"]) == 2

        # n2'den JPEG kaldırılınca başka başvuru yok -> JPEG dosyası silinir
        det = _ws_call(ws, "note.media_detach", {"note_id": n2_id, "sha256": sha_jpg}, "5")
        assert det["ok"] is True and len(det["data"]["media"]) == 1
        assert not (tmp_path / "data" / "notes-media" / sha_jpg[:2] / f"{sha_jpg}.jpg").exists()

        # n1 silinince PNG hâlâ n2 tarafından kullanıldığı için SİLİNMEZ
        assert _ws_call(ws, "note.delete", {"id": n1_id}, "6")["ok"] is True
        assert (bucket / f"{sha}.png").is_file()

        # n2 de silinince artık başvuru yok -> PNG dosyası ve boş alt klasör silinir
        assert _ws_call(ws, "note.delete", {"id": n2_id}, "7")["ok"] is True
        assert not (bucket / f"{sha}.png").exists()
        assert not bucket.exists()
        ws.__exit__(None, None, None)


def test_acilis_cop_toplayicisi_yetim_dosya_ve_tmp_temizler(tmp_path):
    cfg = config.load_config(tmp_path, 8770)
    app1 = create_app(cfg, TOKEN)
    _no_grace(app1)
    with TestClient(app1, base_url=f"http://{HOST}") as client:
        # 1) Nota bağlı PNG (korunmalı)
        sha_keep = _upload(client, PNG_BYTES, "korunur.png").json()["sha256"]
        ws = _ws_connect(client)
        assert _ws_call(ws, "note.add", {"text": "kal", "media": [{"sha256": sha_keep, "original_name": "korunur.png"}]})["ok"]
        ws.__exit__(None, None, None)
        # 2) Yüklenip hiçbir nota bağlanmamış JPEG (açılışta silinmeli)
        sha_orphan = _upload(client, JPEG_BYTES, "sahipsiz.jpg").json()["sha256"]

    # 3) Yarım .part ve DB'de olmayan disk yetimi
    tmp_part = tmp_path / "data" / "notes-media" / ".tmp" / "yarim.part"
    tmp_part.parent.mkdir(parents=True, exist_ok=True)
    tmp_part.write_bytes(b"yarim")
    ghost_sha = "f" * 64
    ghost = tmp_path / "data" / "notes-media" / "ff" / f"{ghost_sha}.png"
    ghost.parent.mkdir(parents=True, exist_ok=True)
    ghost.write_bytes(PNG_BYTES)

    # Yeniden açılış -> startup GC çalışır
    app2 = create_app(cfg, TOKEN)
    _no_grace(app2)
    with TestClient(app2, base_url=f"http://{HOST}"):
        pass

    assert (tmp_path / "data" / "notes-media" / sha_keep[:2] / f"{sha_keep}.png").is_file()
    assert not (tmp_path / "data" / "notes-media" / sha_orphan[:2] / f"{sha_orphan}.jpg").exists()
    assert not tmp_part.exists()
    assert not ghost.exists()


# --- 6. Eşzamanlı aynı içerik yükleme yarışı ---

def test_eszamanli_ayni_icerik_yukleme_yarisi_bozulmasiz_tek_dosya(tmp_path):
    payload = PNG_BYTES + (b"Z" * 16384)
    expected_sha = hashlib.sha256(payload).hexdigest()
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    results: list[tuple[int, str]] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    with TestClient(app, base_url=f"http://{HOST}") as client:
        def worker(i: int):
            try:
                barrier.wait(timeout=10)
                r = _upload(client, payload, f"yaris {i}.png")
                results.append((r.status_code, r.json().get("sha256", "")))
            except BaseException as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)

    assert not errors
    assert len(results) == 6
    assert all(code == 201 and sha == expected_sha for code, sha in results)
    disk = tmp_path / "data" / "notes-media" / expected_sha[:2] / f"{expected_sha}.png"
    assert disk.is_file() and disk.read_bytes() == payload
    tmp_dir = tmp_path / "data" / "notes-media" / ".tmp"
    assert not tmp_dir.exists() or list(tmp_dir.iterdir()) == []


# --- 7. Disk dolu (ENOSPC) / yazma hatası ---

def test_disk_dolu_hatasinda_turkce_mesaj_ve_yarim_dosya_yok(tmp_path, monkeypatch):
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    store: note_media.NoteMediaStore = app.state.note_media

    def fake_write(_self, _fh, _data):
        raise note_media.NoteMediaStore._os_error(OSError(errno.ENOSPC, "No space left on device"))

    monkeypatch.setattr(note_media.NoteMediaStore, "_write_chunk", fake_write)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        res = _upload(client, PNG_BYTES, "doludisk.png")
        assert res.status_code == 507
        assert "disk dolu" in res.json()["detail"].lower()
        assert list(store.tmp_dir.iterdir()) == []


# --- 8. Vault sınırı (notlar.py vault'a medya yazmaz) ---

def test_notlar_cli_medya_ozeti_yazar_vaulta_dokunmaz(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ndata_dir = "data"\n', encoding="utf-8")
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        sha = _upload(client, PNG_BYTES, "ekran.png").json()["sha256"]
        ws = _ws_connect(client)
        assert _ws_call(ws, "note.add", {"text": "ekli not", "media": [{"sha256": sha, "original_name": "ekran.png"}]})["ok"]
        ws.__exit__(None, None, None)

    import subprocess
    import sys
    cli = Path(__file__).resolve().parents[2] / "tools" / "notlar.py"
    r = subprocess.run([sys.executable, str(cli), "--root", str(tmp_path), "liste"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0
    assert "ekran.png (image/png)" in r.stdout
    assert list(vault.rglob("*")) == []


# --- 9. Denetim 1 Tur 1/3 regresyon testleri ---

def test_gc_bekleme_suresi_yukleme_penceresinde_blobu_korur(tmp_path):
    """YÜKSEK-1: Yeniden yükleme sonrası bekleme süresi (10 dk) dolmadan detach/delete/startup GC blobu silmemeli."""
    clock_ms = [1_700_000_000_000]
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    store: note_media.NoteMediaStore = app.state.note_media
    store._now_ms = lambda: clock_ms[0]

    with TestClient(app, base_url=f"http://{HOST}") as client:
        # 1) İlk yükleme + n1'e ekle
        up1 = _upload(client, PNG_BYTES, "ornek.png")
        assert up1.status_code == 201
        sha = up1.json()["sha256"]
        disk = tmp_path / "data" / "notes-media" / sha[:2] / f"{sha}.png"
        ws = _ws_connect(client)
        n1 = _ws_call(ws, "note.add", {"text": "not 1", "media": [{"sha256": sha, "original_name": "ornek.png"}]}, "1")
        assert n1["ok"] is True
        n1_id = n1["data"]["id"]

        # 2) 15 dakika geçti (ilk yüklemenin bekleme süresi doldu)
        clock_ms[0] += 15 * 60 * 1000

        # 3) Aynı içerik n2 için yeniden yüklendi (henüz ilişki yazılmadı) -> last_uploaded_at tazelenmeli
        up2 = _upload(client, PNG_BYTES, "kopya.png")
        assert up2.status_code == 201 and up2.json()["sha256"] == sha

        # 4) Pencere açıkken n1'den ek kaldırılıyor ve n1 siliniyor; startup GC de koşsa blob SİLİNMEMELİ
        det = _ws_call(ws, "note.media_detach", {"note_id": n1_id, "sha256": sha}, "2")
        assert det["ok"] is True
        assert disk.is_file(), "bekleme süresi dolmadan detach GC dosyayı sildi"
        assert store.gc_startup() == 0
        assert disk.is_file(), "bekleme süresi dolmadan startup GC dosyayı sildi"

        # 5) n2'ye bağlama başarılı olmalı (eskiden 'medya bulunamadı' ile düşüyordu)
        n2 = _ws_call(ws, "note.add", {"text": "not 2"}, "3")
        assert n2["ok"] is True
        n2_id = n2["data"]["id"]
        att = _ws_call(ws, "note.media_attach", {"note_id": n2_id, "sha256": sha, "original_name": "kopya.png"}, "4")
        assert att["ok"] is True and len(att["data"]["media"]) == 1

        # 6) n2 silinir; süre dolmadan hâlâ korunur, 10 dk dolunca GC temizler
        assert _ws_call(ws, "note.delete", {"id": n2_id}, "5")["ok"] is True
        assert disk.is_file()
        clock_ms[0] += (cfg.note_media.gc_grace_s + 1) * 1000
        assert store.gc_candidates([sha]) == 1
        assert not disk.exists()
        ws.__exit__(None, None, None)


@pytest.mark.parametrize("bad_exp", [
    "²",
    "٣",
    "9" * 5000,
    "-1",
    "1234567890123",  # 13 hane (>12)
    "1e5",
])
def test_imzali_url_unicode_ve_asiri_uzun_exp_403_doner(tmp_path, bad_exp):
    """ORTA-2: exp yalnız ASCII [0-9]{1,12}; Unicode rakam veya aşırı uzun sayı 500 değil 403."""
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}", raise_server_exceptions=True) as client:
        sha = _upload(client, PNG_BYTES, "a.png").json()["sha256"]
        sig = "a" * 64
        r = client.get(f"/media/notes/{sha}", params={"exp": bad_exp, "sig": sig}, headers={"host": HOST})
        assert r.status_code == 403


@pytest.mark.parametrize("bad_range", [
    f"bytes=0-{'9' * 5000}",
    f"bytes={'9' * 5000}-",
    f"bytes=-{'9' * 5000}",
    "bytes=0-1234567890123456",  # 16 hane (>15)
    "bytes=²-5",
    "bytes=0-٣",
])
def test_range_asiri_uzun_ve_unicode_sayilar_416_doner(tmp_path, bad_range):
    """ORTA-3: parse_range sayıları ASCII [0-9]{1,15}; aksi 500 değil 416."""
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}", raise_server_exceptions=True) as client:
        url = _upload(client, MP4_BYTES, "v.mp4").json()["url"]
        r = client.get(url, headers={"host": HOST, "range": bad_range.encode("utf-8")})
        assert r.status_code == 416


def test_akis_acik_dosya_tutamagi_ve_gc_kilitli_dosyada_cokmez(tmp_path):
    """DÜŞÜK-4: Akış yanıt başlamadan açılan dosya tutamağıyla yürür; açık dosyada GC çökmez, sonra siler."""
    clock_ms = [1_700_000_000_000]
    cfg = config.load_config(tmp_path, 8770)
    app = create_app(cfg, TOKEN)
    store: note_media.NoteMediaStore = app.state.note_media
    store._now_ms = lambda: clock_ms[0]

    with TestClient(app, base_url=f"http://{HOST}", raise_server_exceptions=True) as client:
        up = _upload(client, PNG_BYTES, "akis.png")
        sha = up.json()["sha256"]
        url = up.json()["url"]
        disk = tmp_path / "data" / "notes-media" / sha[:2] / f"{sha}.png"

        # 1) open_blob dosyayı yanıt başlamadan açar; dosya önceden yok edildiyse GET 404 (500/FileNotFoundError değil)
        assert hasattr(store, "open_blob")
        fh_info = store.open_blob(sha)
        assert fh_info is not None
        fh, mime, size = fh_info
        assert mime == "image/png" and size == len(PNG_BYTES)
        try:
            # 2) Dosya tutamağı açıkken süre dolmuş GC çağrılırsa Windows'ta silme hatası yutulur, çökmez
            clock_ms[0] += (cfg.note_media.gc_grace_s + 1) * 1000
            store.gc_candidates([sha])
            # Açık tutamaktan içerik hâlâ okunabilir
            assert fh.read() == PNG_BYTES
        finally:
            fh.close()

        # 3) Tutamak kapandıktan sonra sonraki açılış GC'si yetim dosyayı temizler
        store.gc_startup()
        assert not disk.exists()
        assert client.get(url, headers={"host": HOST}).status_code == 404


@pytest.mark.parametrize("bad_name,bad_payload", [
    ("kesik10.png", b"\x89PNG\r\n\x1a\n\x00\x00"),
    ("ihdr_yok.png", b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rXXXX" + b"\x00" * 20),
    ("sifir_boyut.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 17),
    ("kesik.jpg", b"\xff\xd8\xff\xe0\x00\x10"),
    ("kesik.gif", b"GIF89a\x01\x00"),
    ("kesik.webp", b"RIFF\x10\x00\x00\x00WEBP"),
])
def test_kesik_goruntu_dosyalari_415_ile_reddedilir(tmp_path, bad_name, bad_payload):
    """DÜŞÜK-6: Kesik PNG (IHDR/boyut eksik) ve kesik JPEG/GIF/WEBP 415 ile reddedilir."""
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    with TestClient(app, base_url=f"http://{HOST}") as client:
        res = _upload(client, bad_payload, bad_name)
        assert res.status_code == 415, (bad_name, res.status_code, res.text)

