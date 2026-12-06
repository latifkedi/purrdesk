"""Terminal oturumu: okuma iş parçacığı → demet (8 ms / 64 KiB) → halka tampon (2 MiB) → istemci kuyrukları.

Plan §4.5, D3, D4. Okuma iş parçacığından olay döngüsüne yalnız call_soon_threadsafe ile geçilir;
tampon ve kuyruklar yalnız döngüde değişir. İstemci kopması oturumu öldürmez. Terminal içeriği loglanmaz.
"""

import asyncio
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .job import Job
from .pty import Pty

LOG = logging.getLogger("masa.terminal")
BATCH_S = 0.008
BATCH_BYTES = 64 * 1024
RING_BYTES = 2 * 1024 * 1024
CLIENT_BYTES = 4 * 1024 * 1024
RESET = b"\x1bc"  # yeniden oynatmanın başı: tam sıfırlama (tampon kaçış dizisinin ortasından başlayabilir)
RESYNC = object()


def now_ms() -> int:
    return int(time.time() * 1000)


class Ring:
    """Bayt bazlı halka tampon: en son `cap` bayt."""

    def __init__(self, cap: int = RING_BYTES) -> None:
        self.cap, self.size, self._chunks = cap, 0, deque[bytes]()

    def append(self, data: bytes) -> None:
        self._chunks.append(data)
        self.size += len(data)
        if self.size <= self.cap:
            return
        while self.size > self.cap:
            extra, first = self.size - self.cap, self._chunks[0]
            if len(first) <= extra:
                self._chunks.popleft()
                self.size -= len(first)
            else:
                self._chunks[0] = first[extra:]
                self.size -= extra
        self._align()

    def _align(self) -> None:
        """Kesilen baş çok baytlı UTF-8 karakterin ortasına düştüyse devam baytlarını (10xxxxxx) atar."""
        while self._chunks:
            first = self._chunks[0]
            i = 0
            while i < len(first) and first[i] & 0xC0 == 0x80:
                i += 1
            self.size -= i
            if i < len(first):
                self._chunks[0] = first[i:]
                return
            self._chunks.popleft()

    def get(self) -> bytes:
        return b"".join(self._chunks)


class Client:
    """Bir terminal soketinin sınırlı kuyruğu. Taşarsa boşaltılır, yerine RESYNC konur."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.bytes = 0
        self.overflow = False

    def push(self, item) -> None:
        if isinstance(item, bytes):
            if self.overflow:
                return
            if self.bytes + len(item) > CLIENT_BYTES:
                self.overflow, self.bytes = True, 0
                while not self.queue.empty():
                    self.queue.get_nowait()
                self.queue.put_nowait(RESYNC)
                return
            self.bytes += len(item)
        self.queue.put_nowait(item)

    async def get(self):
        item = await self.queue.get()
        if isinstance(item, bytes):
            self.bytes -= len(item)
        return item


class Session:
    def __init__(self, pty: Pty, job: Job, loop: asyncio.AbstractEventLoop,
                 on_exit: Callable[["Session"], None], cols: int, rows: int,
                 on_output: Callable[[bytes], None] | None = None) -> None:
        self.pty, self.job, self.loop, self.on_exit = pty, job, loop, on_exit
        self.cols, self.rows = cols, rows
        self._on_output = on_output
        self.ring = Ring()
        self.clients: set[Client] = set()
        self.exited = False
        self.exit_code: int | None = None
        self.last_activity_at = now_ms()
        self.resyncs = 0  # test ve tanı için sayaç
        self._pending = bytearray()
        self._lock = threading.Lock()
        self._scheduled = False
        self._done = asyncio.Event()
        self._input = ThreadPoolExecutor(1, thread_name_prefix="pty-in")  # girdi sırası korunur
        self._reader = threading.Thread(target=self._read_loop, name="pty-out", daemon=True)
        self._reader.start()

    # --- okuma iş parçacığı ---
    def _read_loop(self) -> None:
        while True:
            try:
                data = self.pty.read()
            except (EOFError, OSError):
                break
            if not data:
                continue
            with self._lock:
                self._pending += data
                big, first = len(self._pending) >= BATCH_BYTES, not self._scheduled
                self._scheduled = self._scheduled or big or first
            if big:
                self._threadsafe(self._flush)
            elif first:
                self._threadsafe(self.loop.call_later, BATCH_S, self._flush)
        code = self.pty.wait(2)
        self._threadsafe(self._finish, code)

    def _threadsafe(self, fn, *args) -> None:
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:  # döngü kapanmış: daemon iniyor
            pass

    # --- olay döngüsü ---
    def _flush(self) -> None:
        with self._lock:
            data, self._pending, self._scheduled = bytes(self._pending), bytearray(), False
        if not data:
            return
        self.ring.append(data)
        self.last_activity_at = now_ms()
        if self._on_output is not None:
            self._on_output(data)
        for c in self.clients:
            c.push(data)

    def _finish(self, code: int | None) -> None:
        self._flush()
        self.exited, self.exit_code = True, code
        self.job.close()  # kabuk çıktıysa geride kalan alt süreçler de ölür
        self.pty.close()
        self._input.shutdown(wait=False)
        for c in self.clients:
            c.push(("exit", code))
        self._done.set()
        self.on_exit(self)

    def attach(self) -> tuple[Client, bytes]:
        """İstemciyi ekler; yeniden oynatılacak baytı (sıfırlama + tampon) aynı anda döndürür."""
        client = Client()
        self.clients.add(client)
        if self.exited:
            client.push(("exit", self.exit_code))
        return client, self.replay()

    def replay(self) -> bytes:
        return RESET + self.ring.get()

    def detach(self, client: Client) -> None:
        self.clients.discard(client)

    async def write(self, text: str) -> None:
        if not self.exited:
            try:
                await self.loop.run_in_executor(self._input, self.pty.write, text)
            except (EOFError, OSError, RuntimeError):  # süreç az önce öldü
                pass

    def resize(self, cols: int, rows: int) -> None:
        if not self.exited:
            self.cols, self.rows = cols, rows
            self.pty.resize(cols, rows)

    def nudge(self) -> None:
        """Boyut dürtmesi (D3): sütun −1, sonra geri; TUI kendini baştan çizer."""
        if not self.exited and self.cols > 1:
            self.pty.resize(self.cols - 1, self.rows)
            self.pty.resize(self.cols, self.rows)

    async def close(self, force: bool, grace: float = 2.0) -> None:
        """Nazik (Ctrl+C, exit) → en çok `grace` sn → Job'u kapat (ağaç ölür)."""
        if not self.exited and not force:
            await self.write("\x03")
            await self.write("exit\r")
            try:
                await asyncio.wait_for(self._done.wait(), grace)
            except TimeoutError:
                pass
        if not self.exited:
            await asyncio.to_thread(self.job.close)
        try:
            await asyncio.wait_for(self._done.wait(), 5)
        except TimeoutError:  # okuyucu EOF görmediyse tutamağı kapatıp uyandır
            await asyncio.to_thread(self.pty.close)
            await self._done.wait()
