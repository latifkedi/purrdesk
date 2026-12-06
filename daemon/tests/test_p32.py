"""P32: kalıcı terminal kaydı (K21 gizlilik, S1 performans). Yazıcı birim testleri + gerçek pwsh uçtan uca."""

import base64
import json
import os
import threading
import time
from pathlib import Path

import pytest

from conftest import TERM_TOKEN, Live, free_port, ready, write_term_toml
from masa_daemon.terminal import recorder as rec
from masa_daemon.terminal.recorder import TermLog

MIB = 1024 * 1024


class Clock:
    """Sahte saat: duvar saati (geri alınabilir) ve tekdüze saat ayrı."""

    def __init__(self, wall: float = 1_800_000_000.0) -> None:
        self.wall, self.mono = wall, 1000.0

    def advance(self, s: float) -> None:
        self.wall += s
        self.mono += s


@pytest.fixture
def clk() -> Clock:
    return Clock()


def make(tmp_path: Path, clk: Clock | None = None, **kw) -> TermLog:
    clk = clk or Clock()
    kw.setdefault("flush_s", 0.0)
    kw.setdefault("codec", "zstd")
    log = TermLog(tmp_path / "log", clock=lambda: clk.wall, mono=lambda: clk.mono, **kw)
    return log


def raw(log: TermLog, tid: str) -> bytes:
    return b"".join(log.read(tid, s.seq) for s in log.segments(tid))


def test_gidis_donus_ve_zstd_uzantisi(tmp_path):
    log = make(tmp_path)
    for part in (b"merhaba ", b"d\xc3\xbcnya\r\n", b"\x1b[31mkirmizi\x1b[0m"):
        log.feed("t1", part)
    log.flush()
    segs = log.segments("t1")
    assert len(segs) == 1 and segs[0].path.suffix == ".zst"
    assert raw(log, "t1") == b"merhaba d\xc3\xbcnya\r\n\x1b[31mkirmizi\x1b[0m"
    assert segs[0].disk_bytes == segs[0].path.stat().st_size
    log.close()


def test_zlib_yedegi_ve_zstd_yoksa_otomatik(tmp_path, monkeypatch):
    log = make(tmp_path, codec="zlib")
    log.feed("t1", b"abc" * 1000)
    log.flush()
    assert log.segments("t1")[0].path.suffix == ".zlib" and raw(log, "t1") == b"abc" * 1000
    log.close()
    monkeypatch.setattr(rec, "zstd", None)  # Python 3.14 öncesi: yerleşik zstd yok
    log2 = TermLog(tmp_path / "log2", flush_s=0.0)
    assert log2.codec == "zlib"
    log2.feed("t2", b"x")
    log2.flush()
    assert log2.segments("t2")[0].path.suffix == ".zlib"
    log2.close()


def test_okuyucu_her_iki_bicimi_birlikte_okur(tmp_path):
    a = make(tmp_path, codec="zlib")
    a.feed("t1", b"bir-")
    a.flush()
    a.close()
    b = make(tmp_path, codec="zstd")  # aynı klasör, farklı biçim (zstd sonradan geldi)
    b.feed("t1", b"iki")
    b.flush()
    assert raw(b, "t1") == b"bir-iki"
    assert [s.path.suffix for s in b.segments("t1")] == [".zlib", ".zst"]
    b.close()


def test_boyuta_gore_dondurme_ve_sira(tmp_path):
    log = make(tmp_path, max_file_bytes=1000)
    chunks = [bytes([65 + i]) * 400 for i in range(6)]
    for c in chunks:
        log.feed("t1", c)
    log.flush()
    segs = log.segments("t1")
    assert len(segs) >= 3 and [s.seq for s in segs] == sorted(s.seq for s in segs)
    assert all(len(log.read("t1", s.seq)) <= 1000 for s in segs)
    assert raw(log, "t1") == b"".join(chunks)
    log.close()


def test_sekizmib_varsayilan_siniri(tmp_path):
    log = make(tmp_path)
    block = b"abcdefghijklmnopqrstuvwxyz0123456789\n" * 1000  # 37 KB
    total = 0
    while total < 9 * MIB:
        log.feed("t1", block)
        total += len(block)
    log.flush()
    segs = log.segments("t1")
    assert len(segs) == 2
    assert max(len(log.read("t1", s.seq)) for s in segs) <= 8 * MIB
    assert len(raw(log, "t1")) == total
    log.close()


def test_altmis_saniyeye_gore_dondurme_saat_geri_alinsa_da(tmp_path, clk):
    log = make(tmp_path, clk)
    log.feed("t1", b"bir")
    log.flush()
    clk.mono += 59
    log.feed("t1", b"iki")
    log.flush()
    assert len(log.segments("t1")) == 1
    clk.mono += 2  # 61 sn
    log.feed("t1", b"uc")
    log.flush()
    assert len(log.segments("t1")) == 2
    clk.wall -= 3 * 86400  # saat geri alındı: tekdüze saat ilerler, sıra seq ile korunur
    clk.mono += 61
    log.feed("t1", b"dort")
    log.flush()
    segs = log.segments("t1")
    assert len(segs) == 3 and [s.seq for s in segs] == [0, 1, 2]
    assert raw(log, "t1") == b"biriki" b"uc" b"dort"
    log.sweep_now()
    assert len(log.segments("t1")) == 3  # geri alınan saat hiçbir şeyi sildirmez
    log.close()


@pytest.mark.parametrize("cap", [1000, 7, 3])
def test_utf8_cok_baytli_karakter_parca_sinirinda_bolunmez(tmp_path, cap):
    text = ("çğışöü€😀" * 40).encode("utf-8")
    log = make(tmp_path, max_file_bytes=cap if cap > 10 else 40)
    for i in range(0, len(text), 3):  # her 3 baytta bir kes: karakterler çoğunlukla bölünür
        log.feed("t1", text[i:i + 3])
    log.flush()
    out = b""
    for s in log.segments("t1"):
        piece = log.read("t1", s.seq)
        piece.decode("utf-8")  # katı: hiçbir parça yarım karakterle bitmez/başlamaz
        out += piece
    assert out == text
    log.close()


def test_yarim_ve_bozuk_cerceve_atlanir(tmp_path):
    log = make(tmp_path)
    log.feed("t1", b"saglam-1 ")
    log.flush()
    log.feed("t1", b"saglam-2")
    log.flush()
    path = log.segments("t1")[0].path
    log.close()
    full = path.read_bytes()
    for cut in (1, 5, len(full) // 2 + 1):  # daemon çökmesi: son çerçeve yarım
        path.write_bytes(full[:-cut])
        r = make(tmp_path)
        data = r.read("t1", 0)
        assert data in (b"", b"saglam-1 ", b"saglam-1 saglam-2")
        r.close()
    path.write_bytes(full + b"\x00\x01garbage")  # sonda çöp
    r = make(tmp_path)
    assert r.read("t1", 0) == b"saglam-1 saglam-2"
    r.close()
    path.write_bytes(b"")  # boş dosya
    r = make(tmp_path)
    assert r.read("t1", 0) == b""
    r.close()


def test_kota_en_eskiyi_siler_acik_dosya_sayilir_silinmez(tmp_path, clk):
    log = make(tmp_path, clk, quota_bytes=6000, max_file_bytes=1000)
    rng = __import__("random").Random(1)
    for i in range(12):
        clk.advance(1)
        log.feed("a" if i % 2 else "b", bytes(rng.randrange(256) for _ in range(900)))  # sıkışmaz
    log.flush()
    log.sweep_now()
    files = sorted(Path(log.root).glob("*/*.zst"), key=lambda p: p.stat().st_size)
    total = sum(f.stat().st_size for f in files)
    assert total <= 6000 + 1000  # açık dosya(lar) silinemez; üst sınır en çok açık dosya kadar aşabilir
    survivors = {(s.seq) for t in ("a", "b") for s in log.segments(t)}
    assert survivors  # hepsi silinmedi
    # silinenler en eskiler: kalan en eski başlangıç, silinen en yeni başlangıçtan küçük değil
    for t in ("a", "b"):
        segs = log.segments(t)
        assert segs and segs[-1].path.exists()  # her terminalin açık/son dosyası yerinde
    log.close()


def test_kota_eski_dosyalar_once_gider(tmp_path, clk):
    log = make(tmp_path, clk, quota_bytes=2500, max_file_bytes=1000)
    rng = __import__("random").Random(2)
    for i in range(8):
        clk.advance(10)
        log.feed("t1", bytes(rng.randrange(256) for _ in range(950)))
    log.flush()
    log.sweep_now()
    seqs = [s.seq for s in log.segments("t1")]
    assert seqs and seqs == sorted(seqs) and seqs[-1] == 7  # kalanlar en yenilerdir
    assert 0 not in seqs
    log.close()


def test_14_gun_saklama(tmp_path, clk):
    log = make(tmp_path, clk, retention_days=14)
    log.feed("eski", b"x" * 100)
    log.flush()
    log.finish("eski")
    log.flush()
    old = log.segments("eski")[0].path
    clk.advance(15 * 86400)
    log.feed("yeni", b"y" * 100)
    log.flush()
    log.sweep_now()
    assert not old.exists() and log.segments("yeni")
    assert not (log.root / "eski").exists()  # boş klasör de gider
    log.close()


def test_kuyruk_dolunca_parca_dusurur_ve_bloklamaz(tmp_path):
    log = make(tmp_path, queue_bytes=1000)
    gate = threading.Event()
    orig = log._write_frame
    log._write_frame = lambda *a, **k: (gate.wait(10), orig(*a, **k))[1]  # yazıcı takıldı
    log.feed("t1", b"a" * 100)
    time.sleep(0.2)
    t0 = time.perf_counter()
    for _ in range(2000):
        log.feed("t1", b"b" * 100)
    assert time.perf_counter() - t0 < 0.5  # asla bloklamaz
    assert log.dropped > 0
    gate.set()
    log.flush()
    assert len(raw(log, "t1")) + log.dropped == 100 + 2000 * 100
    log.close()


def test_cok_hizli_cikti_yes_benzeri_sayim_tutar(tmp_path):
    log = make(tmp_path, flush_s=1.0)
    block = b"y\n" * 32768  # 64 KiB (oturum demeti)
    n = 400  # ~25 MiB
    t0 = time.perf_counter()
    for _ in range(n):
        log.feed("t1", block)
    feed_s = time.perf_counter() - t0
    log.flush(60)
    assert feed_s < 2.0  # PTY okuma döngüsü yazıcıyı beklemez
    assert len(raw(log, "t1")) + log.dropped == n * len(block)
    log.close()


def test_disk_hatasi_sessiz_durur_bir_kez_uyarir(tmp_path):
    states: list[tuple[str, str]] = []
    blocker = tmp_path / "log"
    blocker.write_bytes(b"dosya")  # kayıt klasörü bir dosya: mkdir başarısız
    log = TermLog(blocker, flush_s=0.0, codec="zstd", on_state=lambda s, m: states.append((s, m)))
    for _ in range(50):
        log.feed("t1", b"veri")
    log.flush()
    assert log.state == "failed" and len(states) == 1 and states[0][0] == "failed"
    assert "veri" not in states[0][1]  # uyarıda terminal içeriği yok
    log.feed("t1", b"daha")  # hata atmaz
    log.flush()
    assert len(states) == 1
    log.close()


def test_yazma_izni_hatasi_sonra_toparlar(tmp_path, clk):
    states: list[str] = []
    log = make(tmp_path, clk, on_state=lambda s, m: states.append(s), retry_s=30)
    real = log._write_frame
    fail = {"on": True}

    def flaky(*a, **k):
        if fail["on"]:
            raise PermissionError(13, "izin yok")
        return real(*a, **k)

    log._write_frame = flaky
    log.feed("t1", b"kayip")
    log.flush()
    assert log.state == "failed" and states == ["failed"]
    fail["on"] = False
    log.feed("t1", b"hala-dusuyor")
    log.flush()
    assert log.state == "failed"  # bekleme süresi dolmadan yeniden denemez
    clk.advance(31)
    log.feed("t1", b"geri-geldi")
    log.flush()
    assert log.state == "ok" and states == ["failed", "ok"]
    assert b"geri-geldi" in raw(log, "t1") and b"kayip" not in raw(log, "t1")
    log.close()


def test_kapali_kayit_hicbir_sey_yazmaz(tmp_path):
    log = make(tmp_path, enabled=False)
    log.feed("t1", b"x")
    log.flush()
    assert log.state == "disabled" and not (tmp_path / "log").exists()
    log.close()


def test_gizlenince_kayit_silinir_ve_yeniden_yazilmaz(tmp_path):
    gone: list[str] = []
    log = make(tmp_path, on_gone=gone.append)
    log.feed("t1", b"gizli olacak")
    log.flush()
    log.feed("t1", b"kuyrukta bekleyen")  # purge ondan sonra: diriltemez
    log.purge("t1")
    log.flush()
    assert not (log.root / "t1").exists() and log.segments("t1") == []
    log.feed("t1", b"gizliyken gelen")
    log.flush()
    assert not (log.root / "t1").exists()
    log.unblock("t1")
    log.feed("t1", b"gizlilik kalkti")
    log.flush()
    assert raw(log, "t1") == b"gizlilik kalkti"
    log.close()


@pytest.mark.parametrize("bad", ["", "..", "../x", "a/b", "a\\b", "C:x", "x" * 65, "a.b", "t 1", "t\x00"])
def test_gecersiz_terminal_kimligi_yok_sayilir(tmp_path, bad):
    log = make(tmp_path)
    log.feed(bad, b"x")
    log.flush()
    assert log.segments(bad) == []
    with pytest.raises(rec.BadId):
        log.read(bad, 0)
    assert not any((tmp_path / "log").rglob("*")) if (tmp_path / "log").exists() else True
    log.close()


def test_yirmi_terminal_ayni_anda_veri_karismaz(tmp_path):
    log = make(tmp_path, flush_s=0.05)
    errs: list[Exception] = []

    def work(i: int) -> None:
        try:
            for j in range(100):
                log.feed(f"t{i}", f"[{i}:{j}]ç".encode())
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ths = [threading.Thread(target=work, args=(i,)) for i in range(20)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    log.flush()
    assert not errs
    for i in range(20):
        assert raw(log, f"t{i}") == "".join(f"[{i}:{j}]ç" for j in range(100)).encode()
    log.close()


def test_ara_ansi_temizler_turkce_buyuk_kucuk_ve_sinir(tmp_path):
    log = make(tmp_path, max_file_bytes=200)
    log.feed("t1", "\x1b[31mIŞIK\x1b[0m yandı\r\nİstanbul'da hava\r\nilerleme %10\rilerleme %50\r\n".encode())
    for i in range(30):
        log.feed("t1", f"satir {i} sıradan\r\n".encode())
    log.flush()
    hits = log.search(["t1"], "ışık")
    assert hits and hits[0].line == "IŞIK yandı"
    assert log.search(["t1"], "istanbul")  # İ/i katlaması
    assert [h.line for h in log.search(["t1"], "ilerleme %50")] == ["ilerleme %50"]  # \r ile ezilen satır da aranır
    assert len(log.search(["t1"], "satir", limit=5)) == 5
    assert log.search(["t1"], "yok-böyle-bir-şey") == []
    assert log.search(["t1"], "") == []
    log.close()


def test_oku_sayfali_ve_sinirli(tmp_path):
    log = make(tmp_path)
    log.feed("t1", b"0123456789" * 100)
    log.flush()
    seg = log.segments("t1")[0]
    data, nxt, total = log.read_page("t1", seg.seq, 0, 300)
    assert (len(data), nxt, total) == (300, 300, 1000)
    data, nxt, total = log.read_page("t1", seg.seq, 900, 300)
    assert (len(data), nxt) == (100, None)
    assert log.read_page("t1", seg.seq, 5000, 10)[0] == b""
    with pytest.raises(rec.NoSuchSegment):
        log.read_page("t1", 99, 0, 10)
    log.close()


# --- uçtan uca: gerçek pwsh + daemon ---

def _call(live: Live, cmd: str, data: dict | None = None) -> dict:
    return live.call(cmd, data or {})


def _wait(pred, timeout: float = 15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("beklenen durum oluşmadı")


def _recorded(live: Live, tid: str) -> bytes:
    segs = _call(live, "termlog.segments", {"terminal_id": tid})["data"]["segments"]
    out = b""
    for s in segs:
        off = 0
        while off is not None:
            r = _call(live, "termlog.read", {"terminal_id": tid, "seq": s["seq"], "offset": off, "limit": 4096})["data"]
            out += base64.b64decode(r["data_b64"])
            off = r["next_offset"]
    return out


def test_uctan_uca_kayit_okuma_gizleme_ve_yetki(live):
    tid = live.open()
    screen = live.attach(tid)
    ready(screen)
    screen.type("Write-Output ('KAYIT'+'LI-çğş')\r")
    screen.until_text("KAYITLI-çğş")
    _wait(lambda: b"KAYITLI" in _recorded(live, tid))
    listing = _call(live, "termlog.list", {})["data"]
    row = next(r for r in listing["recordings"] if r["terminal_id"] == tid)
    assert row["live"] is True and row["segments"] >= 1 and listing["state"] == "ok"
    hits = _call(live, "termlog.search", {"terminal_id": tid, "query": "KAYITLI-ÇĞŞ"})["data"]["hits"]
    assert hits and "KAYITLI-çğş" in hits[0]["line"]
    # saldırgan: yol gezinme ve olmayan kimlik
    bad = _call(live, "termlog.read", {"terminal_id": "..", "seq": 0, "offset": 0, "limit": 10})
    assert bad["ok"] is False
    # gizle: kayıt silinir, liste boş, yeni çıktı yazılmaz
    assert _call(live, "terminal.set_hidden", {"id": tid, "hidden": True})["ok"]
    # silme yazıcı iş parçacığında (eşzamansız); satır hemen silindiği için arada okunamaz
    _wait(lambda: not (live.cfg.data_dir / "terminal-log" / tid).exists(), 5)
    assert all(r["terminal_id"] != tid for r in _call(live, "termlog.list", {})["data"]["recordings"])
    screen.type("Write-Output ('GIZLI'+'DEVAM')\r")
    screen.until_text("GIZLIDEVAM")
    time.sleep(1.5)
    assert not (live.cfg.data_dir / "terminal-log" / tid).exists()


def test_gizli_oturum_hic_kaydedilmez_ve_read_token_kapsami(live):
    tid = live.open(hidden=True)
    screen = live.attach(tid)
    ready(screen)
    time.sleep(1.5)
    assert not (live.cfg.data_dir / "terminal-log" / tid).exists()
    live.app.state.hub.read_token = "oku"
    r = live.connect("/ws/control")
    r.send(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "oku", "protocol_version": 1}}))
    assert json.loads(r.recv(timeout=5))["ok"]
    for cmd, data in (("termlog.list", {}), ("termlog.read", {"terminal_id": tid, "seq": 0, "offset": 0, "limit": 1}),
                      ("termlog.search", {"query": "x"}), ("termlog.segments", {"terminal_id": tid})):
        r.send(json.dumps({"v": 1, "id": "x", "cmd": cmd, "data": data}))
        reply = json.loads(r.recv(timeout=5))
        assert reply["ok"] is False and reply["error"]["code"] == "unauthorized", (cmd, reply)


def test_kapatilan_terminal_kaydi_kalir_ve_listelenir(live):
    tid = live.open()
    screen = live.attach(tid)
    ready(screen)
    _wait(lambda: _recorded(live, tid))
    assert _call(live, "terminal.close", {"id": tid, "force": True})["ok"]
    time.sleep(1.0)
    listing = _call(live, "termlog.list", {})["data"]
    row = next(r for r in listing["recordings"] if r["terminal_id"] == tid)
    assert row["live"] is False and row["profile"] == "pwsh"
    assert b"HAZ" in _recorded(live, tid)


def test_ayar_kayit_kapali(tmp_path):
    write_term_toml(tmp_path)
    with (tmp_path / "masa.toml").open("a", encoding="utf-8") as f:
        f.write("[terminal_log]\nenabled = false\n")
    srv = Live(tmp_path)
    try:
        tid = srv.open()
        screen = srv.attach(tid)
        ready(screen)
        time.sleep(1.2)
        assert not (srv.cfg.data_dir / "terminal-log").exists()
        assert _call(srv, "termlog.list", {})["data"]["state"] == "disabled"
    finally:
        srv.stop()


# --- denetçi (17.11): gizlilik sızıntıları ---

def test_denetim_kilitli_dosya_gizlenince_yeniden_denenir(tmp_path, clk):
    log = make(tmp_path, clk)
    try:
        log.feed("g1", b"GIZLI-1")
        log.flush()
        log.finish("g1")
        log.flush()
        f = next((log.root / "g1").iterdir())
        held = open(f, "rb")  # noqa: SIM115 - Windows: açık dosya silinemez (okuyucu, antivirüs)
        try:
            log.purge("g1")
            log.flush()
            if os.name == "nt":
                assert log.pending_purges() == 1
            log.unblock("g1")  # gizlilik kalktı: yeni kayıt korunmalı
            log.feed("g1", b"ACIK")
            log.flush()
        finally:
            held.close()
        clk.advance(2)
        _wait(lambda: log.pending_purges() == 0, 5)
        log.finish("g1")
        log.flush()
        data = b"".join(log.read("g1", s.seq) for s in log.segments("g1"))
        assert data == b"ACIK"
    finally:
        log.close()


def test_denetim_cokme_sonrasi_gizli_klasor_okunmaz_ve_silinir(live):
    tid = live.open()
    screen = live.attach(tid)
    ready(screen)
    _wait(lambda: _recorded(live, tid))
    svc = live.app.state.termlog
    svc.log.flush()
    # çökme benzetimi: gizlenince satır silindi + işaret yazıldı ama dosyalar silinemeden daemon öldü
    assert _call(live, "terminal.close", {"id": tid, "force": True})["ok"]
    svc.log.flush()
    live.app.state.db.add_hidden_mark("terminal", tid)
    live.app.state.db.delete_terminal_log(tid)
    folder = live.cfg.data_dir / "terminal-log" / tid
    assert folder.is_dir()
    for cmd, data in (("termlog.segments", {"terminal_id": tid}),
                      ("termlog.read", {"terminal_id": tid, "seq": 0, "offset": 0, "limit": 10})):
        reply = _call(live, cmd, data)
        assert reply["ok"] is False and reply["error"]["code"] == "not_found", (cmd, reply)
    assert not _call(live, "termlog.search", {"query": "HAZ"})["data"]["hits"]
    svc.purge_orphans()
    _wait(lambda: not folder.exists(), 5)
