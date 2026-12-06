"""S1 yük üreteci: PTY içinde koşar, sağlamalı satırlar basar, yankı isteklerine cevap verir.

Satır biçimi: L<id>|<sıra>|<yük>|<crc32 hex>. CRC, ANSI dizileri ayıklanmış görünür metin üzerindedir
("<id>|<sıra>|<görünür yük>"); ConPTY renkleri yeniden çizdiği için ham baytlar karşılaştırılamaz.
Yankı: stdin'e "E<n>" satırı gelirse hemen "@@E<n>@@" basar. Yalnız stdlib (ölçülen tarafı şişirmesin).
"""
from __future__ import annotations

import argparse
import ctypes
import random
import re
import subprocess
import sys
import threading
import time
import zlib

TR = "çğıöşüÇĞİÖŞÜ"
BOX = "─│┌┐└┘├┤┬┴┼═║╔╗╚╝"
WIDE4 = "😀🚀𝄞🐍𠀋🌙"  # UTF-8'de 4 bayt
ASCII = "abcdefghijklmnopqrstuvwxyz0123456789"
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
LOCK = threading.Lock()


def visible(s: str) -> str:
    return ANSI_RE.sub("", s)


def make_line(tid: int, seq: int, payload: str) -> str:
    crc = zlib.crc32(f"{tid}|{seq}|{visible(payload)}".encode("utf-8"))
    return f"L{tid}|{seq}|{payload}|{crc:08x}\n"


def mix_payload(rng: random.Random) -> str:
    """Türkçe, kutu çizim, 4 baytlı karakter ve ANSI renkli kelimeler; çift boşluk yok."""
    words = []
    for _ in range(rng.randint(4, 9)):
        pool = rng.choice((TR, BOX, WIDE4, ASCII, ASCII))
        w = "".join(rng.choice(pool) for _ in range(rng.randint(2, 7)))
        if rng.random() < 0.3:
            w = f"\x1b[3{rng.randint(1, 7)}m{w}\x1b[0m"
        words.append(w)
    return " ".join(words)


def split_payload(rng: random.Random, seq: int) -> str:
    """Neredeyse tamamı çok baytlı; baştaki ASCII dolgu 0-3 arası döner, sınırlar her kalana denk gelir."""
    pad = "x" * (seq % 4)
    return pad + "".join(rng.choice(WIDE4 + TR + BOX) for _ in range(rng.randint(20, 40)))


def disable_echo() -> None:
    """Konsol yankısını kapat: yazılan girdi yük satırlarının arasına karışmasın."""
    k32 = ctypes.windll.kernel32
    h = k32.GetStdHandle(-10)
    mode = ctypes.c_uint32()
    if k32.GetConsoleMode(h, ctypes.byref(mode)):
        k32.SetConsoleMode(h, mode.value & ~0x0004)  # ENABLE_ECHO_INPUT


def echo_loop() -> None:
    for line in sys.stdin:
        line = line.strip()
        if line.startswith("E") and line[1:].isdigit():
            with LOCK:
                sys.stdout.write(f"@@{line}@@\n")
                sys.stdout.flush()


def tree(depth: int, detach: bool) -> None:
    """Job Object denemesi için python → python zinciri. detach: çocuk konsoldan kopuk (DETACHED_PROCESS)."""
    if depth > 0:
        subprocess.Popen([sys.executable, __file__, "--tree", str(depth - 1)], creationflags=0x8 if detach else 0)
    print(f"@@TREE {depth}@@", flush=True)
    while True:
        time.sleep(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=int, default=0)
    ap.add_argument("--rate-kb", type=float, default=100.0, help="saniyede KiB (yaklaşık)")
    ap.add_argument("--profile", choices=("mix", "split"), default="mix")
    ap.add_argument("--count", type=int, default=0, help="bu kadar satırdan sonra @@DONE@@ bas ve çık (0=sonsuz)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tree", type=int, default=-1)
    ap.add_argument("--detach", action="store_true")
    a = ap.parse_args()
    if a.tree >= 0:
        return tree(a.tree, a.detach)
    disable_echo()
    threading.Thread(target=echo_loop, daemon=True).start()
    rng = random.Random(a.seed * 1000 + a.id)
    seq, cum, tick, aligned, aligning = 0, 0, 0.02, 0, False
    per_tick = max(1, int(a.rate_kb * 1024 * tick))
    nxt = time.perf_counter()
    while not a.count or seq < a.count:
        out, size = [], 0
        while size < per_tick and (not a.count or seq < a.count):
            aligning = aligning or (a.profile == "split" and seq % 50 == 0)
            if aligning:
                # 4096 bayt sınırına hizalı satır: 4 baytlı karakter sınırı 1-3 bayt aşar.
                # Konum, satır sonunu ConPTY'nin verdiği gibi CRLF (2 bayt) sayar. Uzaksa dolgu satırı.
                d, pos = 1 + aligned % 3, cum + size
                prefix = len(f"L{a.id}|{seq}|".encode())
                need = pos // 4096 * 4096 + 4096 - d - pos - prefix
                need += 4096 if need < 0 else 0
                if need <= 120:
                    line = make_line(a.id, seq, "y" * need + "🚀z")
                    aligning, aligned = False, aligned + 1
                else:
                    line = make_line(a.id, seq, "f" * min(100, need - 90))
            elif a.profile == "split":
                line = make_line(a.id, seq, split_payload(rng, seq))
            else:
                line = make_line(a.id, seq, mix_payload(rng))
            out.append(line)
            size += len(line.encode()) + 1
            seq += 1
        cum += size
        with LOCK:
            sys.stdout.write("".join(out))
            sys.stdout.flush()
        nxt += tick
        time.sleep(max(0.0, nxt - time.perf_counter()))
    with LOCK:
        sys.stdout.write(f"@@DONE {seq}@@\n")
        sys.stdout.flush()
    time.sleep(0.5)


if __name__ == "__main__":
    main()
