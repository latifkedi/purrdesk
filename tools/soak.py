"""S1 PTY dayanıklılık denemesi (ölçüm aracı, üretim kodu değil).

Alt komutlar:  soak (N terminal, süre) · split (bölünmüş çok baytlı karakter) · job (Job Object ağacı)
PTY erişimi yalnız spawn/read/write/resize/close arayüzünden geçer; ikinci tur için BACKENDS'e
ctypes ConPTY sınıfı eklenir. Terminal içeriği loglanmaz: yalnız sayaçlar ve ölçümler yazılır.
"""
from __future__ import annotations

import argparse
import ctypes
import itertools
import json
import os
import random
import re
import shutil
import statistics
import sys
import threading
import time
import zlib
from ctypes import wintypes as W
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
FAKE = ROOT / "tools" / "fake_load.py"
PY = getattr(sys, "_base_executable", sys.executable)  # venv başlatıcısı ağaca ek süreç katmasın
PWSH = shutil.which("pwsh") or "powershell.exe"
HOSTS = {"openconsole.exe", "conhost.exe"}


# ---------------------------------------------------------------- PTY arayüzü
class WinptyBackend:
    """pywinpty (PtyProcess). read() metin döndürür (D2); EOF'ta EOFError."""
    name = "pywinpty"

    def spawn(self, argv: list[str], cwd: str, env: dict, cols: int, rows: int) -> int:
        from winpty import PtyProcess
        self.p = PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))
        return self.p.pid

    def read(self, size: int) -> str:
        return self.p.read(size)

    def write(self, data: str) -> None:
        self.p.write(data)

    def resize(self, cols: int, rows: int) -> None:
        self.p.setwinsize(rows, cols)

    def close(self) -> list[str]:
        """Kapatır; karşılaşılan hataların adlarını döndürür (sayılır, yutulmaz)."""
        errs = []
        try:
            self.p.terminate(force=True)  # v1 böyle kapatıyor
        except Exception as e:  # noqa: BLE001
            errs.append(f"terminate:{type(e).__name__}")
            try:
                psutil.Process(self.p.pid).kill()
            except psutil.Error:
                pass
        try:
            self.p.close(force=True)
        except Exception as e:  # noqa: BLE001
            errs.append(f"close:{type(e).__name__}")
        return errs


BACKENDS = {"pywinpty": WinptyBackend}


# ---------------------------------------------------------------- Job Object (ctypes)
class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]


class _ExtLimit(ctypes.Structure):
    _fields_ = [("Basic", _BasicLimit), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


K32 = ctypes.WinDLL("kernel32", use_last_error=True)
K32.CreateJobObjectW.restype = W.HANDLE
K32.OpenProcess.restype = W.HANDLE
K32.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
K32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
K32.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
K32.CloseHandle.argtypes = [W.HANDLE]


class Job:
    """KILL_ON_JOB_CLOSE bayraklı Job: tutamak kapanınca içindeki tüm süreçler ölür."""

    def __init__(self):
        self.h = K32.CreateJobObjectW(None, None)
        info = _ExtLimit()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not K32.SetInformationJobObject(self.h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())

    def _proc(self, pid: int, access: int):
        return K32.OpenProcess(access, False, pid)

    def assign(self, pid: int) -> bool:
        hp = self._proc(pid, 0x0001 | 0x0100)  # TERMINATE | SET_QUOTA
        ok = bool(hp) and bool(K32.AssignProcessToJobObject(self.h, hp))
        if hp:
            K32.CloseHandle(hp)
        return ok

    def contains(self, pid: int, any_job: bool = False) -> bool | None:
        hp = self._proc(pid, 0x1000)  # QUERY_LIMITED_INFORMATION
        if not hp:
            return None
        res = W.BOOL()
        ok = K32.IsProcessInJob(hp, None if any_job else self.h, ctypes.byref(res))
        K32.CloseHandle(hp)
        return bool(res.value) if ok else None

    def close(self) -> None:
        if self.h:
            K32.CloseHandle(self.h)
            self.h = None


# ---------------------------------------------------------------- Çıktı doğrulama
SEP_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[HfdABEFJ]")  # imleç konumlama satır ayırıcı sayılır
ESC_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
LOAD_RE = re.compile(r"L(\d+)\|(\d+)\|(.*)\|([0-9a-f]{8})")
PREFIX_RE = re.compile(r"L\d+\|\d+\|")
ECHO_RE = re.compile(r"@@E(\d+)@@")
CONTROL_RE = re.compile(r"(?:@@E\d+@@|@@DONE \d+@@)+")  # eşik dışı "gurultu"


_diger_seen = [0]
DIGER_SAMPLES: list | None = None  # --diger-ornek açıkken (tid, temiz parça, ham parça) listesi; en çok 200


class Checker:
    """Sıra + CRC denetimi. bozuk: CRC tutmuyor · kayıp: sıra boşluğu · tekrar: yeniden çizim (hata değil)
    · kırpık: önek var, satır sonu yok · yabancı: başka terminalin satırı · fffd: U+FFFD sayısı
    · gurultu: yalnız @@E<n>@@ / @@DONE@@ işareti (yankı tokenı zaten ayrıca sayılır), eşik dışı."""

    def __init__(self, tid: int):
        self.tid, self.expect, self.rest, self.done = tid, 0, "", False
        self.c = dict(ok=0, bozuk=0, kayip=0, tekrar=0, kirpik=0, yabanci=0, fffd=0, diger=0, gurultu=0)
        self.lock = threading.RLock()  # okuyucu thread (feed) ile kapanış (finish) aynı durumu paylaşır

    def finish(self) -> None:
        """Akış kapanınca satır sonsuz kalan son parçayı sınıflandır (boşsa sayaç değişmez)."""
        with self.lock:
            if self.rest.strip():
                self.feed("\n")
            self.rest = ""

    def feed(self, text: str) -> list[int]:
        with self.lock:
            return self._feed(text)

    def _feed(self, text: str) -> list[int]:
        self.c["fffd"] += text.count("�")
        buf = self.rest + text
        cut = buf.rfind("\n")
        if cut < 0:
            self.rest = buf[-65536:]
            return []
        self.rest, tokens = buf[cut + 1:], []
        for raw in buf[:cut].split("\n"):
            for seg in SEP_RE.split(raw):
                rawseg = seg
                seg = ESC_RE.sub("", seg).replace("\r", "").strip()
                if not seg:
                    continue
                tokens += [int(t) for t in ECHO_RE.findall(seg)]
                if "@@DONE" in seg:
                    self.done = True
                m = LOAD_RE.fullmatch(seg)
                if not m:
                    if CONTROL_RE.fullmatch(seg):  # yalnız yankı/bitiş işareti: ölçüm aracının kendi çıktısı
                        self.c["gurultu"] += 1
                        continue
                    self.c["kirpik" if PREFIX_RE.search(seg) else "diger"] += 1
                    if DIGER_SAMPLES is not None and not PREFIX_RE.search(seg):
                        _diger_seen[0] += 1  # rezervuar örnekleme: başlangıç afişine yanlı olmasın
                        j = random.randrange(_diger_seen[0])
                        if len(DIGER_SAMPLES) < 200:
                            DIGER_SAMPLES.append((self.tid, seg[:120], rawseg[:120]))
                        elif j < 200:
                            DIGER_SAMPLES[j] = (self.tid, seg[:120], rawseg[:120])
                    continue
                tid, seq, payload, crc = int(m[1]), int(m[2]), m[3], m[4]
                if tid != self.tid:
                    self.c["yabanci"] += 1
                elif f"{zlib.crc32(f'{tid}|{seq}|{payload}'.encode()):08x}" != crc:
                    self.c["bozuk"] += 1
                elif seq < self.expect:
                    self.c["tekrar"] += 1
                else:
                    self.c["kayip"] += seq - self.expect
                    self.c["ok"] += 1
                    self.expect = seq + 1
        return tokens


# ---------------------------------------------------------------- Terminal
ENV = dict(os.environ, PYTHONUTF8="1", TERM="xterm-256color")


class Term:
    def __init__(self, tid: int, argv: list[str], a, parse: bool = True, job: bool = False, read_size: int = 4096):
        self.tid, self.a, self.parse, self.read_size = tid, a, parse, read_size
        self.pty = BACKENDS[a.backend]()
        t0 = time.perf_counter()
        self.pid = self.pty.spawn(argv, str(ROOT), ENV, a.cols, a.rows)
        self.t_spawned = time.perf_counter()
        self.spawn_ms = (self.t_spawned - t0) * 1000
        self.job = Job() if job else None
        self.job_ok = self.job.assign(self.pid) if job else None
        self.chk, self.lat, self.lat_drain, self.pending = Checker(tid), [], [], {}
        self.paused_until, self.nudge_at, self.drain_until, self.drops, self.chars = 0.0, 0.0, 0.0, 0, 0
        self.crash, self.closing, self.close_errs = None, False, []
        self.kapanis_yarim = False
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()

    def _loop(self) -> None:
        while True:
            wait = self.paused_until - time.monotonic()
            if wait > 0:  # "istemci kopması": okuyucu durur, PTY tarafı geri basınç görür
                time.sleep(min(wait, 0.2))
                continue
            try:
                data = self.pty.read(self.read_size)
            except EOFError:
                break
            except Exception as e:  # noqa: BLE001
                self.crash = f"okuma:{type(e).__name__}"
                break
            now = time.monotonic()
            self.chars += len(data)
            if self.parse:
                for tok in self.chk.feed(data):
                    sent, drain = self.pending.pop(tok, (None, False))
                    if sent is not None:  # kopma sonrası birikmiş çıktı boşalırken ölçülenler ayrı tutulur
                        (self.lat_drain if drain else self.lat).append((now - sent) * 1000)
        if not self.closing and not self.crash:
            self.crash = "erken EOF"

    def close(self) -> None:
        self.closing = True
        self.close_errs = self.pty.close()
        self.th.join(2)
        self.kapanis_yarim = self.th.is_alive()  # okuyucu hâlâ yaşıyor: son parça sınıflanmaz, sayaçta görünür
        if not self.kapanis_yarim:
            self.chk.finish()
        if self.job:
            self.job.close()


def load_argv(i: int, a) -> list[str]:
    cmd = [PY, str(FAKE), "--id", str(i), "--rate-kb", str(a.rate_kb), "--seed", str(a.seed)]
    if a.direct:
        return cmd
    return [PWSH, "-NoLogo", "-NoProfile", "-Command", "& " + " ".join(f"'{c}'" for c in cmd)]


# ---------------------------------------------------------------- Süreç ölçümü
class Sampler:
    def __init__(self):
        self.me, self.cache, self.seen = psutil.Process(), {}, {}
        self.ncpu = psutil.cpu_count() or 1
        self.me.cpu_percent(None)

    def descendants(self) -> list[psutil.Process]:
        try:
            return self.me.children(recursive=True)
        except psutil.Error:
            return []

    def sample(self, t0: float) -> dict:
        rss, cpu = dict(daemon=0.0, host=0.0, load=0.0), dict(daemon=0.0, host=0.0, load=0.0)
        for p in [self.me] + self.descendants():
            p = self.cache.setdefault(p.pid, p)
            try:
                name = p.name().lower()
                grp = "daemon" if p.pid == self.me.pid else ("host" if name in HOSTS else "load")
                self.seen[p.pid] = (name, p.create_time())
                c = p.cpu_percent(None) / self.ncpu
                rss[grp] += p.memory_info().rss / 2**20
                cpu[grp] += c
            except psutil.Error:
                continue
        return {"t": round(time.monotonic() - t0, 1), "rss_mb": {k: round(v, 1) for k, v in rss.items()},
                "cpu_pct": {k: round(v, 2) for k, v in cpu.items()}}

    def leftovers(self) -> list[psutil.Process]:
        """Başlattığımız (gördüğümüz) süreçlerden hâlâ yaşayanlar (pid yeniden kullanımına karşı create_time)."""
        out = {p.pid: p for p in self.descendants()}
        for pid, (_, ct) in self.seen.items():
            try:
                p = psutil.Process(pid)
                if p.create_time() == ct and pid != self.me.pid:
                    out[pid] = p
            except psutil.Error:
                pass
        return list(out.values())


def reap(procs: list[psutil.Process]) -> list[str]:
    names = []
    for p in procs:
        try:
            names.append(p.name())
            p.kill()
        except psutil.Error:
            pass
    return names


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 2)


# ---------------------------------------------------------------- soak
def cmd_soak(a) -> dict:
    rnd, smp, tok = random.Random(a.seed), Sampler(), itertools.count(1)
    t0 = time.monotonic()
    terms = [Term(i, load_argv(i, a), a, job=a.job, read_size=a.read_size) for i in range(a.terminals)]
    tuis = [Term(100 + i, [PWSH, "-NoLogo", "-NoExit", "-Command", "claude"], a, parse=False, job=a.job)
            for i in range(2 if a.tui else 0)]
    for t in terms:
        t.next_echo = t0 + 3 + rnd.random()
        t.next_drop = t0 + rnd.uniform(a.drop_min, a.drop_max)
    samples, next_sample, end = [], t0 + a.sample_s, t0 + a.duration
    while time.monotonic() < end:
        now = time.monotonic()
        for t in terms:
            if now < t.paused_until:
                continue
            if t.nudge_at and now >= t.nudge_at:  # yeniden bağlanma: boyut dürtmesi (D3)
                t.pty.resize(a.cols - 1, a.rows)
                time.sleep(0.05)
                t.pty.resize(a.cols, a.rows)
                t.nudge_at, t.drain_until = 0.0, now + a.drain_s
            if now >= t.next_drop:
                t.pending.clear()
                t.paused_until = now + rnd.uniform(1, 4)
                t.nudge_at, t.drops = t.paused_until, t.drops + 1
                t.next_drop = now + rnd.uniform(a.drop_min, a.drop_max)
            elif now >= t.next_echo:
                k = next(tok)
                t.pending[k] = (time.monotonic(), now < t.drain_until)
                t.pty.write(f"E{k}\r")
                t.next_echo = now + a.echo_s
        if now >= next_sample:
            samples.append(smp.sample(t0))
            print(f"[{samples[-1]['t']:>7}s] RSS(d+h)={samples[-1]['rss_mb']['daemon'] + samples[-1]['rss_mb']['host']:.1f} MB "
                  f"CPU(d+h)={samples[-1]['cpu_pct']['daemon'] + samples[-1]['cpu_pct']['host']:.2f}%", flush=True)
            next_sample += a.sample_s
        time.sleep(0.05)
    tui_res = []
    for t in tuis:  # prompt gönderilmez: yalnız boyut dürtmesine yeniden çizimle cevap veriyor mu
        b0, alive = t.chars, psutil.pid_exists(t.pid)
        t.pty.resize(a.cols - 1, a.rows)
        time.sleep(0.2)
        t.pty.resize(a.cols, a.rows)
        dl = time.monotonic() + 10
        while t.chars == b0 and time.monotonic() < dl:
            time.sleep(0.1)
        tui_res.append({"tid": t.tid, "alive": alive, "redraw_chars": t.chars - b0, "chars_total": t.chars})
    early = [t.tid for t in terms + tuis if t.crash]
    for t in terms + tuis:
        t.close()
    time.sleep(3)
    left = smp.leftovers()
    res = {
        "terminals": [{"tid": t.tid, **t.chk.c, "drops": t.drops, "chars": t.chars, "echo_n": len(t.lat),
                       "spawn_ms": round(t.spawn_ms, 1), "job_assigned": t.job_ok, "crash": t.crash,
                       "close_errs": t.close_errs, "kapanis_yarim": t.kapanis_yarim} for t in terms],
        "samples": samples, "tui": tui_res,
        "echo_ms": {"n": sum(len(t.lat) for t in terms), "p50": pct([x for t in terms for x in t.lat], .5),
                    "p95": pct([x for t in terms for x in t.lat], .95), "max": pct([x for t in terms for x in t.lat], 1),
                    "kopma_sonrasi_n": sum(len(t.lat_drain) for t in terms),
                    "kopma_sonrasi_p95": pct([x for t in terms for x in t.lat_drain], .95)},
        "crashes": len(early), "crashed_tids": early,
        "zombies": len(left), "zombie_names": reap(left),
    }
    return res


INTEGRITY_KEYS = ("bozuk", "kayip", "fffd", "kirpik", "yabanci", "diger")  # tekrar hata değil; yankı ayrı


def verdict(res: dict, a) -> list[tuple]:
    tot = {k: sum(t[k] for t in res["terminals"]) for k in INTEGRITY_KEYS}
    yarim = sum(1 for t in res["terminals"] if t.get("kapanis_yarim"))
    s = res["samples"][1:] or res["samples"]  # ilk örnek CPU'yu ısıtır
    dh_rss = [x["rss_mb"]["daemon"] + x["rss_mb"]["host"] for x in res["samples"]]
    dh_cpu = [x["cpu_pct"]["daemon"] + x["cpu_pct"]["host"] for x in s]
    rss = round(max(dh_rss), 1) if dh_rss else None
    cpu = round(statistics.mean(dh_cpu), 2) if dh_cpu else None
    p95 = res["echo_ms"]["p95"]
    rows = [("çökme", res["crashes"], "= 0", res["crashes"] == 0),
            ("sağlama hatası (bozuk+kayıp+FFFD+kırpık+yabancı+diğer)", sum(tot.values()), "= 0", sum(tot.values()) == 0),
            ("zombi", res["zombies"], "= 0", res["zombies"] == 0),
            ("yarım kapanış (okuyucu yaşıyor)", yarim, "= 0", yarim == 0),
            ("RSS daemon+host MB (en yüksek)", rss, "< 350 @10 terminal",
             None if rss is None or a.terminals < 10 else rss < 350),
            ("CPU daemon+host % (ortalama)", cpu, "< 15", None if cpu is None else cpu < 15),
            ("yankı p95 ms", p95, "< 50", None if p95 is None else p95 < 50)]
    if a.tui:
        ok = all(t["alive"] and t["redraw_chars"] > 0 for t in res["tui"])
        rows.append(("TUI yanıt veriyor", ok, "evet", ok))
    return rows


# ---------------------------------------------------------------- split
def cmd_split(a) -> dict:
    out = []
    for rs in (4096, 4095, 4094, 4093, 1000, 1):
        n = 1500 if rs == 1 else a.lines
        argv = [PY, str(FAKE), "--id", "7", "--profile", "split", "--count", str(n), "--rate-kb", "4000"]
        t, smp = Term(7, argv, a, read_size=rs), Sampler()
        dl = time.monotonic() + 180
        while not t.chk.done and not t.crash and time.monotonic() < dl:
            time.sleep(0.1)
        t.close()
        time.sleep(1)
        out.append({"read_size": rs, "lines": n, "done": t.chk.done, **t.chk.c, "crash": t.crash,
                    "leftover": reap([p for p in smp.leftovers()])})
        print(out[-1], flush=True)
    return {"cases": out}


# ---------------------------------------------------------------- job
def tree_of(pid: int) -> list[psutil.Process]:
    try:
        root = psutil.Process(pid)
        return [root] + root.children(recursive=True)
    except psutil.Error:
        return []


def cmd_job(a) -> dict:
    pw = [PWSH, "-NoLogo", "-NoProfile", "-Command", f"& '{PY}' '{FAKE}' --tree 1"]  # pwsh → python → python
    py = [PY, str(FAKE), "--tree", "1"]  # pwsh'siz: python → python
    dt = py + ["--detach"]  # çocuk konsoldan kopuk: konsol kapanışı onu öldürmez
    cases = []
    for argv, late, label in ((pw, False, "pwsh, spawn'dan hemen sonra ata"), (pw, True, "pwsh, ağaç kurulunca ata"),
                              (py, True, "pwsh'siz, ağaç kurulunca ata"), (dt, False, "kopuk çocuk, hemen ata"),
                              (dt, True, "kopuk çocuk, ağaç kurulunca ata")):
        t = Term(0, argv, a, parse=False)
        job, kids_at_assign = Job(), None
        if not late:
            kids_at_assign = len(tree_of(t.pid)) - 1
            assigned = job.assign(t.pid)
            assign_ms = (time.perf_counter() - t.t_spawned) * 1000  # spawn dönüşünden atamaya
        dl = time.monotonic() + 20
        while sum("python" in p.name().lower() for p in tree_of(t.pid)) < 2 and time.monotonic() < dl:
            time.sleep(0.1)
        if late:  # yarış: ağaç kurulduktan sonra atama → çocuklar Job dışında kalır
            kids_at_assign = len(tree_of(t.pid)) - 1
            assigned = job.assign(t.pid)
            assign_ms = (time.perf_counter() - t.t_spawned) * 1000
        procs = tree_of(t.pid)
        names = [p.name() for p in procs]
        in_job = [job.contains(p.pid) for p in procs]
        in_any = [job.contains(p.pid, any_job=True) for p in procs]
        job.close()
        time.sleep(2)
        survivors = [p for p in procs if p.is_running()]
        cases.append({"case": label, "in_any_job": in_any,
                      "spawn_ms": round(t.spawn_ms, 1), "assign_after_spawn_ms": round(assign_ms, 2),
                      "children_at_assign": kids_at_assign, "assigned": assigned, "tree": names,
                      "in_job": in_job, "alive_after_job_close": [p.name() for p in survivors]})
        reap(survivors)
        t.close()
        time.sleep(0.5)
        print(cases[-1], flush=True)
    return {"cases": cases}


# ---------------------------------------------------------------- giriş
def seconds(s: str) -> float:
    m = {"s": 1, "m": 60, "h": 3600}
    return float(s[:-1]) * m[s[-1]] if s[-1] in m else float(s)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("soak", "split", "job"))
    ap.add_argument("-n", "--terminals", type=int, default=3)
    ap.add_argument("-d", "--duration", type=seconds, default=90.0, help="90s · 10m · 2h")
    ap.add_argument("--rate-kb", type=float, default=100.0, help="terminal başına KiB/sn")
    ap.add_argument("--backend", choices=sorted(BACKENDS), default="pywinpty")
    ap.add_argument("--read-size", type=int, default=4096)
    ap.add_argument("--cols", type=int, default=200)
    ap.add_argument("--rows", type=int, default=50)
    ap.add_argument("--echo-s", type=float, default=2.0)
    ap.add_argument("--drop-min", type=float, default=20.0, help="istemci kopmaları arası en az sn")
    ap.add_argument("--drop-max", type=float, default=60.0)
    ap.add_argument("--drain-s", type=float, default=2.0, help="kopma sonrası bu kadar sn yankı ayrı sayılır")
    ap.add_argument("--sample-s", type=float, default=10.0)
    ap.add_argument("--lines", type=int, default=20000, help="split: okuma boyutu başına satır")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-job", dest="job", action="store_false", help="terminalleri Job'a atama")
    ap.add_argument("--direct", action="store_true", help="yükü pwsh'siz doğrudan başlat")
    ap.add_argument("--tui", action="store_true", help="2 terminalde claude boşta (prompt yok)")
    ap.add_argument("--diger-ornek", action="store_true", help="'diger' parçalarının ham örneğini data/soak/ altına yaz")
    a = ap.parse_args()
    global DIGER_SAMPLES
    DIGER_SAMPLES = [] if a.diger_ornek else None
    t0, stamp = time.time(), time.strftime("%Y%m%d-%H%M%S")
    res = {"split": cmd_split, "job": cmd_job, "soak": cmd_soak}[a.cmd](a)
    res.update(cmd=a.cmd, config={k: v for k, v in vars(a).items()}, backend=a.backend,
               wall_s=round(time.time() - t0, 1), python=sys.version.split()[0])
    rc = 0
    if a.cmd == "soak":
        rows = verdict(res, a)
        res["verdict"] = [dict(olcut=r[0], deger=r[1], esik=r[2], sonuc=r[3]) for r in rows]
        print(f"\n{'ölçüt':<36}{'değer':>12}  {'eşik':<20}sonuç")
        for name, val, thr, ok in rows:
            print(f"{name:<36}{str(val):>12}  {thr:<20}{'ölçülemedi' if ok is None else ('GEÇTİ' if ok else 'KALDI')}")
        rc = 1 if any(r[3] is False for r in rows) else 0
    elif a.cmd == "split":
        bad = sum(c["bozuk"] + c["kayip"] + c["fffd"] + c["kirpik"] for c in res["cases"])
        rc = 1 if bad or not all(c["done"] for c in res["cases"]) else 0
    else:
        rc = 0 if res["cases"][0]["alive_after_job_close"] == [] else 1
    out = ROOT / "data" / "soak" / f"{a.cmd}-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if DIGER_SAMPLES is not None:
        (out.parent / f"diger-{stamp}.txt").write_text(
            "\n".join(f"{t}\t{c!r}\t{r!r}" for t, c, r in DIGER_SAMPLES), encoding="utf-8")
    print(f"\nsonuç: {out}  çıkış kodu: {rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
