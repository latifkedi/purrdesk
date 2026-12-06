"""P32: kalıcı terminal kaydı. Ham PTY çıktısı `data/terminal-log/<terminal>/<seq>-<ms>.zst` dosyalarına yazılır.

- Çerçeve: her parça bağımsız bir zstd (Python 3.14 `compression.zstd`; yoksa zlib) çerçevesidir. Daemon çökerse
  yalnız son çerçeve yarım kalır; okuyucu yarım/bozuk çerçevede durur ve öncekileri verir.
- Performans: `feed` olay döngüsünden çağrılır ve ASLA bloklamaz; veri sınırlı bir kuyruğa girer, tek yazıcı iş
  parçacığı sıkıştırıp yazar. Kuyruk (bayt sınırı) dolarsa parça düşer ve `dropped` sayacı artar.
- Döndürme: dosya başına 8 MiB ham ya da 60 sn (tekdüze saat: duvar saati geri alınsa da sıra `seq` ile korunur).
- Saklama: 14 gün ve toplam kota (varsayılan 2 GB); aşılınca en eski kapalı dosya silinir. Açık dosya kotaya sayılır
  ama silinmez. Yaş, dosya adındaki başlangıç zamanından hesaplanır (geleceğe düşen dosya silinmez).
- Gizlilik (K21): gizli terminal hiç yazılmaz; sonradan gizlenirse `purge` klasörü siler ve terminal bloklanır.
- UTF-8: çerçeve ve dosya sınırları çok baytlı karakteri bölmez (yarım karakter sonraki çerçeveye taşınır).
Terminal içeriği loglanmaz; uyarı iletilerinde içerik ve yol yoktur.
"""

import logging
import os
import queue
import re
import shutil
import threading
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

try:  # Python 3.14+
    from compression import zstd
except ImportError:  # pragma: no cover - 3.14 öncesi
    zstd = None

LOG = logging.getLogger("masa.termlog")
FRAME_BYTES = 128 * 1024
_TID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NAME = re.compile(r"^(\d{6,})-(\d{10,})\.(zst|zlib)$")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]")
_STOP = object()


class BadId(ValueError):
    """Geçersiz terminal kimliği (yol gezinmesi vb.)."""


class NoSuchSegment(LookupError):
    pass


@dataclass(frozen=True)
class Segment:
    seq: int
    start_ms: int
    end_ms: int
    disk_bytes: int
    path: Path


@dataclass(frozen=True)
class Hit:
    terminal_id: str
    seq: int
    start_ms: int
    line: str


def fold(text: str) -> str:
    """history.ingest.fold ile aynı: İ/I/ı → i, sonra casefold."""
    return text.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()


def complete_len(b: bytes | bytearray) -> int:
    """Sondaki tamamlanmamış çok baytlı UTF-8 karakter hariç uzunluk."""
    for k in range(1, min(3, len(b)) + 1):
        c = b[-k]
        if c & 0xC0 == 0x80:
            continue
        need = 1 if c < 0xC0 else 2 if c < 0xE0 else 3 if c < 0xF0 else 4
        return len(b) - k if k < need else len(b)
    return len(b)


def _cut(b: bytes, n: int) -> int:
    if len(b) <= n:
        return len(b)
    cut = n
    while cut > 0 and b[cut] & 0xC0 == 0x80:
        cut -= 1
    return cut or n


def _tid(tid: str) -> str:
    if not isinstance(tid, str) or not _TID.fullmatch(tid):
        raise BadId("geçersiz terminal kimliği")
    return tid


def _decoder(ext: str):
    if ext == ".zst":
        return zstd.ZstdDecompressor() if zstd is not None else None
    return zlib.decompressobj()


def decode_file(path: Path) -> bytes:
    """Tüm sağlam çerçeveleri birleştirir; yarım/bozuk çerçevede durur (daemon çökmesi)."""
    try:
        blob = path.read_bytes()
    except OSError:
        return b""
    mv, pos, out = memoryview(blob), 0, []
    while pos < len(mv):
        d = _decoder(path.suffix)
        if d is None:
            break
        try:
            chunk = d.decompress(mv[pos:])
        except Exception:  # noqa: BLE001 - zstd/zlib hata türleri farklı; bozuk çerçeve = dur
            break
        if not d.eof:
            break
        out.append(chunk)
        new = len(mv) - len(d.unused_data)
        if new <= pos:
            break
        pos = new
    return b"".join(out)


class _T:
    """Yazıcı iş parçacığına ait terminal durumu."""

    def __init__(self, tid: str) -> None:
        self.tid = tid
        self.buf = bytearray()
        self.since = 0.0  # tamponun ilk baytının (tekdüze) zamanı
        self.fh = None
        self.path: Path | None = None
        self.seq: int | None = None
        self.raw = 0
        self.opened = 0.0


class TermLog:
    def __init__(self, root: Path, *, enabled: bool = True, max_file_bytes: int = 8 * 1024 * 1024,
                 max_file_s: float = 60.0, retention_days: float = 14, quota_bytes: int = 2 * 1024 ** 3,
                 queue_bytes: int = 32 * 1024 * 1024, codec: str | None = None, flush_s: float = 1.0,
                 sweep_s: float = 30.0, retry_s: float = 30.0, clock: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic,
                 on_state: Callable[[str, str], None] | None = None,
                 on_gone: Callable[[str], None] | None = None) -> None:
        self.root = Path(root)
        self.max_file_bytes, self.max_file_s = max(1, int(max_file_bytes)), float(max_file_s)
        self.retention_s, self.quota = retention_days * 86400.0, int(quota_bytes)
        self.queue_cap, self.flush_s, self.sweep_s, self.retry_s = int(queue_bytes), flush_s, sweep_s, retry_s
        self.clock, self.mono = clock, mono
        self.on_state, self.on_gone = on_state, on_gone
        want = codec or ("zstd" if zstd is not None else "zlib")
        self.codec = "zlib" if want == "zstd" and zstd is None else want
        self.ext = ".zst" if self.codec == "zstd" else ".zlib"
        self.state = "ok" if enabled else "disabled"
        self.dropped = 0
        self._q: queue.Queue = queue.Queue()
        self._qbytes = 0
        self._lock = threading.Lock()
        self._blocked: set[str] = set()
        self._terms: dict[str, _T] = {}
        self._thread: threading.Thread | None = None
        self._failed_at = 0.0
        self._last_sweep = self._last_rot_sweep = mono() - sweep_s  # ilk tickte tara
        self._cache: tuple[tuple, bytes] | None = None
        # denetim: silinemeyen gizli dosyalar (Windows'ta başka süreç/okuyucu açık tutuyorsa) yeniden denenir
        self._pending: dict[str, set[Path]] = {}
        self._last_retry = 0.0
        self._cache_lock = threading.Lock()

    # --- olay döngüsü tarafı (bloklamaz) ---
    def feed(self, tid: str, data: bytes) -> None:
        if self.state == "disabled" or not data or not _TID.fullmatch(tid or ""):
            return
        with self._lock:
            if tid in self._blocked:
                return
            if self._qbytes + len(data) > self.queue_cap:
                self.dropped += len(data)
                return
            self._qbytes += len(data)
            self._ensure()
        self._q.put(("d", tid, data))

    def finish(self, tid: str) -> None:
        if self._thread is not None and _TID.fullmatch(tid or ""):
            self._q.put(("f", tid))

    def purge(self, tid: str) -> None:
        """Gizlendi: bekleyen veri dahil her şeyi sil ve `unblock`a kadar yazma."""
        if not _TID.fullmatch(tid or ""):
            return
        with self._lock:
            self._blocked.add(tid)
            self._ensure()
        self._q.put(("p", tid))

    def unblock(self, tid: str) -> None:
        with self._lock:
            self._blocked.discard(tid)

    def flush(self, timeout: float = 10.0) -> None:
        self._barrier("b", timeout)

    def sweep_now(self, timeout: float = 30.0) -> None:
        self._barrier("s", timeout)

    def close(self) -> None:
        t = self._thread
        if t is not None:
            self._q.put(_STOP)
            t.join(10)
            self._thread = None

    def _barrier(self, kind: str, timeout: float) -> None:
        if self.state == "disabled" and kind == "b":
            return
        with self._lock:
            if self._thread is None and kind == "b":
                return
            self._ensure()
        ev = threading.Event()
        self._q.put((kind, ev))
        ev.wait(timeout)

    def _ensure(self) -> None:  # _lock altında
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="termlog", daemon=True)
            self._thread.start()

    # --- okuma ---
    def segments(self, tid: str) -> list[Segment]:
        if not _TID.fullmatch(tid or ""):
            return []
        out = []
        try:
            with os.scandir(self.root / tid) as it:
                for e in it:
                    m = _NAME.match(e.name)
                    if m is None or not e.is_file():
                        continue
                    st = os.stat(e.path)  # DirEntry.stat Windows'ta açık dosyada bayat boyut verir
                    out.append(Segment(int(m[1]), int(m[2]), int(st.st_mtime * 1000), st.st_size, Path(e.path)))
        except OSError:
            return []
        return sorted(out, key=lambda s: s.seq)

    def _segment(self, tid: str, seq: int) -> Segment:
        _tid(tid)
        for s in self.segments(tid):
            if s.seq == seq:
                return s
        raise NoSuchSegment(seq)

    def read(self, tid: str, seq: int) -> bytes:
        seg = self._segment(tid, seq)
        st = seg.path.stat() if seg.path.exists() else None
        key = (str(seg.path), st.st_size if st else 0, st.st_mtime_ns if st else 0)
        with self._cache_lock:
            if self._cache is not None and self._cache[0] == key:
                return self._cache[1]
        data = decode_file(seg.path)
        with self._cache_lock:
            self._cache = (key, data)
        return data

    def read_page(self, tid: str, seq: int, offset: int, limit: int) -> tuple[bytes, int | None, int]:
        data = self.read(tid, seq)
        offset = max(0, offset)
        end = offset + max(0, limit)
        return data[offset:end], (end if end < len(data) else None), len(data)

    def search(self, tids: list[str], query: str, limit: int = 50, budget_s: float = 3.0) -> list[Hit]:
        q = fold(query.strip())
        if not q:
            return []
        deadline, hits = time.monotonic() + budget_s, []
        for tid in tids:
            for seg in reversed(self.segments(tid)):
                if time.monotonic() > deadline:
                    return hits
                text = _ANSI.sub("", self.read(tid, seg.seq).decode("utf-8", errors="replace"))
                for line in re.split(r"[\r\n]+", text):
                    if q in fold(line):
                        hits.append(Hit(tid, seg.seq, seg.start_ms, line.strip()[:240]))
                        if len(hits) >= limit:
                            return hits
        return hits

    def status(self) -> dict:
        return {"state": self.state, "dropped": self.dropped}

    def pending_purges(self) -> int:
        return len(self._pending)

    # --- yazıcı iş parçacığı ---
    def _run(self) -> None:
        while True:
            try:
                item = self._q.get(timeout=0.25)
            except queue.Empty:
                item = None
            if item is _STOP:
                for t in list(self._terms.values()):
                    self._flush_term(t)
                    self._close_file(t)
                return
            try:
                if item is not None:
                    self._handle(item)
                self._tick()
            except Exception:  # noqa: BLE001 - yazıcı ölmesin; içerik loglanmaz
                LOG.exception("terminal kaydı yazıcısı hata verdi")

    def _handle(self, item: tuple) -> None:
        kind = item[0]
        if kind == "d":
            _, tid, data = item
            with self._lock:
                self._qbytes -= len(data)
                blocked = tid in self._blocked
            if blocked:
                return
            t = self._terms.get(tid)
            if t is None:
                t = self._terms[tid] = _T(tid)
            if not t.buf:
                t.since = self.mono()
            t.buf += data
            if self.flush_s <= 0 or len(t.buf) >= FRAME_BYTES:
                self._flush_term(t)
        elif kind == "f":
            t = self._terms.pop(item[1], None)
            if t is not None:
                self._flush_term(t)
                self._close_file(t)
        elif kind == "p":
            t = self._terms.pop(item[1], None)
            if t is not None:
                self._close_file(t)
            self._purge_dir(item[1])
        elif kind == "b":
            for t in self._terms.values():
                self._flush_term(t)
            item[1].set()
        elif kind == "s":
            self._sweep()
            item[1].set()

    def _purge_dir(self, tid: str, *, retry: bool = False) -> None:
        """Gizlendi: o andaki tüm dosyaları sil. Silinemeyenler (Windows'ta başka süreç açık tutuyorsa) bekleyen listeye
        girer ve yeniden denenir. Yeniden denemede klasör YENİDEN taranmaz: gizlilik kalkınca yazılan yeni dosyalar
        silinmez."""
        d = self.root / tid
        files = set(self._pending.pop(tid, set()))
        if not retry:
            try:
                with os.scandir(d) as it:
                    files |= {Path(e.path) for e in it if e.is_file()}
            except OSError:
                pass
        left = {f for f in files if not self._rm(f) and f.exists()}
        if left:
            self._pending[tid] = left
            if not retry:
                LOG.warning("gizli terminal kaydı tam silinemedi, yeniden denenecek")
        elif not self._has_files(d) and tid not in self._terms:
            shutil.rmtree(d, ignore_errors=True)

    @staticmethod
    def _has_files(d: Path) -> bool:
        try:
            with os.scandir(d) as it:
                return any(True for _ in it)
        except OSError:
            return False

    def _tick(self) -> None:
        now = self.mono()
        if self._pending and now - self._last_retry >= 1.0:
            self._last_retry = now
            for tid in list(self._pending):
                self._purge_dir(tid, retry=True)
        for t in self._terms.values():
            if t.buf and now - t.since >= self.flush_s:
                self._flush_term(t)
            if t.fh is not None and now - t.opened >= self.max_file_s:
                self._close_file(t)
        if now - self._last_sweep >= self.sweep_s:
            self._sweep()

    def _flush_term(self, t: _T) -> None:
        n = complete_len(t.buf)
        if n == 0:
            return
        view = bytes(t.buf[:n])
        del t.buf[:n]
        t.since = self.mono()
        while view:
            k = _cut(view, min(FRAME_BYTES, self.max_file_bytes))
            piece, view = view[:k], view[k:]
            self._write_piece(t, piece)

    def _write_piece(self, t: _T, piece: bytes) -> None:
        now = self.mono()
        if self.state == "failed":
            if now - self._failed_at < self.retry_s:
                self.dropped += len(piece)
                return
        if t.fh is not None and t.raw > 0 and (t.raw + len(piece) > self.max_file_bytes
                                               or now - t.opened >= self.max_file_s):
            self._close_file(t)
            if now - self._last_rot_sweep >= 1.0:
                self._last_rot_sweep = now
                self._sweep()
        try:
            if t.fh is None:
                self._open_file(t)
            self._write_frame(t, piece)
        except OSError as e:
            self.dropped += len(piece)
            self._fail(t, e)
            return
        if self.state == "failed":
            self.state = "ok"
            self._notify("ok", "terminal kaydı yeniden başladı")

    def _open_file(self, t: _T) -> None:
        d = self.root / t.tid
        d.mkdir(parents=True, exist_ok=True)
        if t.seq is None:
            t.seq = max((s.seq for s in self.segments(d.name)), default=-1) + 1
        path = d / f"{t.seq:06d}-{int(self.clock() * 1000)}{self.ext}"
        t.fh, t.path, t.raw, t.opened = open(path, "ab"), path, 0, self.mono()  # noqa: SIM115
        t.seq += 1

    def _compress(self, data: bytes) -> bytes:
        return zstd.compress(data, level=3) if self.codec == "zstd" else zlib.compress(data, 3)

    def _write_frame(self, t: _T, piece: bytes) -> None:
        t.fh.write(self._compress(piece))
        t.fh.flush()
        t.raw += len(piece)

    def _close_file(self, t: _T) -> None:
        fh, t.fh, t.path = t.fh, None, None
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def _fail(self, t: _T, e: OSError) -> None:
        self._close_file(t)
        self._failed_at = self.mono()
        if self.state != "failed":
            self.state = "failed"
            self._notify("failed", e.strerror or type(e).__name__)

    def _notify(self, state: str, message: str) -> None:
        if self.on_state is not None:
            try:
                self.on_state(state, message)
            except Exception:  # noqa: BLE001
                LOG.exception("terminal kaydı durum bildirimi başarısız")

    def _sweep(self) -> None:
        """Yaş ve kota: açık dosya kotaya sayılır, silinmez."""
        self._last_sweep = self.mono()
        files: list[tuple[int, int, str, Path, int]] = []
        try:
            with os.scandir(self.root) as it:
                dirs = [e for e in it if e.is_dir() and _TID.fullmatch(e.name)]
        except OSError:
            return
        for d in dirs:
            try:
                with os.scandir(d.path) as it:
                    for e in it:
                        m = _NAME.match(e.name)
                        if m is not None and e.is_file():
                            files.append((int(m[2]), int(m[1]), d.name, Path(e.path), os.stat(e.path).st_size))
            except OSError:
                continue
        files.sort()
        opened = {t.path for t in self._terms.values() if t.path is not None}
        total, now, kept = sum(f[4] for f in files), self.clock(), []
        for f in files:
            if f[3] not in opened and now - f[0] / 1000.0 > self.retention_s and self._rm(f[3]):
                total -= f[4]
            else:
                kept.append(f)
        for f in kept:
            if total <= self.quota:
                break
            if f[3] not in opened and self._rm(f[3]):
                total -= f[4]
        for d in dirs:
            if d.name in self._terms:
                continue
            try:
                if not any(os.scandir(d.path)):
                    os.rmdir(d.path)
                    if self.on_gone is not None:
                        self.on_gone(d.name)
            except OSError:
                pass

    @staticmethod
    def _rm(path: Path) -> bool:
        try:
            path.unlink()
            return True
        except OSError:  # başka süreç açmış olabilir: bir sonraki taramada denenir
            return False
