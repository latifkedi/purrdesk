import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ControlClient, jitteredDelay, STABLE_MS } from "../lib/socket";
import { terminalKey } from "./keys";
import { createFitController } from "./fitController";
import { binaryStringBytes, TermSocket } from "./termSocket";
import type { TermState } from "./termSocket";
import {
  createWebglLruPool, dropWebglSlot, MAX_WEBGL_CONTEXTS, pickWebglEvictionId, stepWebglLru,
} from "./webglPool";
import type { WebglAddonLike, WebglFallbackReason, WebglSlot } from "./webglPool";
import { WRITE_CHUNK, WriteQueue } from "./writeQueue";

/** Tarayıcı WebSocket'inin sahte karşılığı: sunucu tarafını test sürer. */
class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  readyState = 0;
  binaryType = "blob";
  sent: (string | Uint8Array)[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(readonly url: string) { FakeWS.all.push(this); }
  send(d: string | Uint8Array) { this.sent.push(d); }
  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    queueMicrotask(() => this.onclose?.());
  }
  // sunucu tarafı
  open() { this.readyState = 1; this.onopen?.(); }
  text(obj: object) { this.onmessage?.({ data: JSON.stringify(obj) }); }
  bytes(b: Uint8Array) { this.onmessage?.({ data: b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) }); }
  drop() { this.readyState = 3; this.onclose?.(); }
  static live() { return FakeWS.all.filter((w) => w.readyState !== 3); }
}

const INFO = { port: 8780, token: "tok" };
const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };

beforeEach(() => {
  FakeWS.all = [];
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeWS);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("jitteredDelay", () => {
  it("[taban/2, taban] aralığında kalır ve 5 sn'yi aşmaz", () => {
    expect(jitteredDelay(0, () => 0)).toBe(250);
    expect(jitteredDelay(0, () => 1)).toBe(500);
    expect(jitteredDelay(30, () => 1)).toBe(5000);
    expect(jitteredDelay(30, () => 0)).toBe(2500);
  });
});

describe("ControlClient sönümleme", () => {
  it("hello'dan hemen sonra kopan daemon her seferinde daha geç denenir", async () => {
    const states: string[] = [];
    const c = new ControlClient(async () => INFO, { onState: (s) => states.push(s), onSnapshot() {}, onEvent() {} });
    vi.spyOn(Math, "random").mockReturnValue(1);
    c.start();
    const gaps: number[] = [];
    for (let round = 0; round < 5; round++) {
      await flush();
      const ws = FakeWS.all.at(-1)!;
      ws.open();
      const hello = JSON.parse(ws.sent[0] as string);
      ws.text({ v: 1, id: hello.id, ok: true, data: { protocol_version: 1, daemon_version: "t" } });
      await flush();
      ws.drop();
      const before = FakeWS.all.length;
      let waited = 0;
      while (FakeWS.all.length === before) { await vi.advanceTimersByTimeAsync(100); waited += 100; }
      gaps.push(waited);
    }
    expect(gaps).toEqual([500, 1000, 2000, 4000, 5000]);
    expect(FakeWS.live().length).toBe(1);
    c.stop();
  });

  it("STABLE_MS ayakta kalan bağlantıdan sonra sayaç sıfırlanır", async () => {
    const c = new ControlClient(async () => INFO, { onState() {}, onSnapshot() {}, onEvent() {} });
    vi.spyOn(Math, "random").mockReturnValue(1);
    c.start();
    for (let round = 0; round < 3; round++) {
      await flush();
      const ws = FakeWS.all.at(-1)!;
      ws.open();
      ws.text({ v: 1, id: JSON.parse(ws.sent[0] as string).id, ok: true, data: { protocol_version: 1, daemon_version: "t" } });
      await flush();
      if (round === 2) await vi.advanceTimersByTimeAsync(STABLE_MS + 1);
      ws.drop();
      await vi.advanceTimersByTimeAsync(round === 2 ? 0 : 5000);
    }
    const before = FakeWS.all.length;
    await vi.advanceTimersByTimeAsync(500);
    expect(FakeWS.all.length).toBe(before + 1);
    c.stop();
  });
});

function makeSocket(info: typeof INFO | null = INFO) {
  const log = { data: [] as Uint8Array[], states: [] as TermState[], resets: 0, exits: [] as (number | null)[] };
  const s = new TermSocket("t 1", async () => info, {
    onData: (b) => log.data.push(b),
    onReset: () => { log.resets++; },
    onState: (st) => log.states.push(st),
    onExit: (c) => log.exits.push(c),
  }, { cols: 80, rows: 24 });
  return { s, log };
}

describe("TermSocket", () => {
  it("attach çerçevesi token ve boyutla gider; çıktı gelince online olur", async () => {
    const { s, log } = makeSocket();
    s.start();
    await flush();
    const ws = FakeWS.all[0];
    expect(ws.url).toBe("ws://127.0.0.1:8780/ws/term/t%201");
    expect(ws.binaryType).toBe("arraybuffer");
    ws.open();
    expect(JSON.parse(ws.sent[0] as string)).toEqual({ type: "attach", token: "tok", cols: 80, rows: 24 });
    ws.bytes(new TextEncoder().encode("\x1bcmerhaba"));
    expect(log.states.at(-1)).toBe("online");
    expect(new TextDecoder().decode(log.data[0])).toBe("\x1bcmerhaba");
    s.dispose();
  });

  it("Türkçe girdi UTF-8 ikili çerçeve olarak gider", async () => {
    const { s } = makeSocket();
    s.start();
    await flush();
    const ws = FakeWS.all[0];
    ws.open();
    ws.bytes(new Uint8Array([0x1b, 0x63]));
    s.write("echo ğüşiöç İ ı\r");
    const sent = ws.sent[1] as Uint8Array;
    expect(sent).toBeInstanceOf(Uint8Array);
    expect(new TextDecoder().decode(sent)).toBe("echo ğüşiöç İ ı\r");
    expect(Array.from(binaryStringBytes("\x80\xff"))).toEqual([0x80, 0xff]);
    s.dispose();
  });

  it("yanlış token: unauthorized, kapanınca yeniden bağlanmaz", async () => {
    const { s, log } = makeSocket();
    s.start();
    await flush();
    const ws = FakeWS.all[0];
    ws.open();
    ws.text({ type: "error", code: "unauthorized", message: "token geçersiz" });
    ws.drop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(log.states.at(-1)).toBe("unauthorized");
    expect(FakeWS.all.length).toBe(1);
    s.write("x");
    expect(ws.sent.length).toBe(1);
  });

  it("terminal yok: not_found, yeniden bağlanmaz", async () => {
    const { s, log } = makeSocket();
    s.start();
    await flush();
    FakeWS.all[0].open();
    FakeWS.all[0].text({ type: "error", code: "not_found", message: "terminal yok" });
    FakeWS.all[0].drop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(log.states.at(-1)).toBe("not_found");
    expect(FakeWS.all.length).toBe(1);
  });

  it("token yoksa soket açılmaz, beklemeyle yeniden sorulur", async () => {
    const { s, log } = makeSocket(null);
    s.start();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(FakeWS.all.length).toBe(0);
    expect(log.states).toContain("offline");
    s.dispose();
  });

  it("daemon kopunca yeniden bağlanır; aynı anda tek soket; dispose sonrası bağlanmaz", async () => {
    vi.spyOn(Math, "random").mockReturnValue(1);
    const { s, log } = makeSocket();
    s.start();
    await flush();
    for (let i = 0; i < 4; i++) {
      const ws = FakeWS.all.at(-1)!;
      ws.open();
      ws.bytes(new Uint8Array([0x41]));
      ws.drop();
      expect(log.states.at(-1)).toBe("offline");
      await vi.advanceTimersByTimeAsync(5000);
      expect(FakeWS.live().length).toBe(1);
    }
    expect(FakeWS.all.length).toBe(5);
    s.dispose();
    await flush();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(FakeWS.live().length).toBe(0);
    expect(FakeWS.all.length).toBe(5);
  });

  it("exit çerçevesi: çıkış kodu bildirilir, kopunca yeniden bağlanmaz", async () => {
    const { s, log } = makeSocket();
    s.start();
    await flush();
    const ws = FakeWS.all[0];
    ws.open();
    ws.bytes(new Uint8Array([0x41]));
    ws.text({ type: "exit", exit_code: 3 });
    ws.drop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(log.exits).toEqual([3]);
    expect(log.states.at(-1)).toBe("exited");
    expect(FakeWS.all.length).toBe(1);
  });

  it("resync ekranı sıfırlatır; resize yalnız değişince gider; reattach eski soketi bırakır", async () => {
    const { s, log } = makeSocket();
    s.start();
    await flush();
    const ws = FakeWS.all[0];
    ws.open();
    ws.bytes(new Uint8Array([0x41]));
    ws.text({ type: "resync" });
    expect(log.resets).toBe(1);
    s.resize(80, 24);
    s.resize(120, 40);
    s.resize(0, 40);
    expect(ws.sent.slice(1).map((x) => JSON.parse(x as string))).toEqual([{ type: "resize", cols: 120, rows: 40 }]);
    s.reattach();
    await flush();
    expect(FakeWS.live().length).toBe(1);
    expect(FakeWS.all.length).toBe(2);
    s.dispose();
  });
});

describe("TermSocket yarışı", () => {
  it("ilk connect getInfo beklerken reattach çağrılırsa tek soket açılır", async () => {
    let release: (v: typeof INFO) => void = () => undefined;
    let calls = 0;
    const gate = new Promise<typeof INFO>((r) => { release = r; });
    const s = new TermSocket("t 1", () => { calls++; return gate; }, {
      onData: () => undefined, onReset: () => undefined, onState: () => undefined, onExit: () => undefined,
    }, { cols: 80, rows: 24 });
    s.start();
    s.reattach(); // ilk connect hâlâ bekliyor
    release(INFO);
    await flush();
    expect(calls).toBe(2);
    expect(FakeWS.all.length).toBe(1);
    expect(FakeWS.live().length).toBe(1);
    s.dispose();
  });
});

describe("WriteQueue", () => {
  it("tek yazma uçuşta; parçalar birleşir; 5 MB dilimlerle akar", () => {
    const writes: number[] = [];
    let done: (() => void) | null = null;
    const q = new WriteQueue((d, cb) => { writes.push(d.length); done = cb; }, () => { throw new Error("taşmamalı"); });
    const piece = new Uint8Array(64 * 1024);
    for (let i = 0; i < 80; i++) q.push(piece); // 5 MiB
    expect(writes).toEqual([piece.length]);
    while (done) { const d: () => void = done; done = null; d(); }
    expect(writes.reduce((a, b) => a + b, 0)).toBe(80 * piece.length);
    expect(Math.max(...writes)).toBeLessThanOrEqual(WRITE_CHUNK);
    expect(q.pending).toBe(0);
  });

  it("sınır aşılınca kuyruk atılır ve onOverflow çağrılır", () => {
    let overflow = 0;
    const q = new WriteQueue(() => undefined, () => { overflow++; }, 1000);
    q.push(new Uint8Array(10));
    q.push(new Uint8Array(2000));
    expect(overflow).toBe(1);
    expect(q.pending).toBe(0);
  });
});

describe("terminalKey", () => {
  const k = (key: string, mods: Partial<KeyboardEvent> = {}) =>
    ({ key, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, ...mods });
  it("uygulama kısayolu xterm'e gitmez; Ctrl+C seçime göre; Ctrl+V yapıştırır", () => {
    expect(terminalKey(k("k", { ctrlKey: true }), false)).toBe("app");
    expect(terminalKey(k("T", { ctrlKey: true, shiftKey: true }), false)).toBe("app");
    expect(terminalKey(k("c", { ctrlKey: true }), false)).toBe("term");
    expect(terminalKey(k("c", { ctrlKey: true }), true)).toBe("copy");
    expect(terminalKey(k("v", { ctrlKey: true }), false)).toBe("paste");
    expect(terminalKey(k("V", { ctrlKey: true, shiftKey: true }), false)).toBe("paste");
    expect(terminalKey(k("a"), false)).toBe("term");
    expect(terminalKey(k("r", { ctrlKey: true }), false)).toBe("term");
  });
});

describe("createFitController", () => {
  function setupFit(opts?: {
    visible?: boolean;
    width?: number;
    height?: number;
    hasRects?: boolean;
    hiddenAncestor?: boolean;
    cols?: number;
    rows?: number;
    proposed?: { cols: number; rows: number } | undefined;
  }) {
    let visible = opts?.visible ?? true;
    const el = {
      clientWidth: opts?.width ?? 800,
      clientHeight: opts?.height ?? 600,
      getClientRects: () => ({ length: opts?.hasRects === false ? 0 : 1 }),
      closest: () => (opts?.hiddenAncestor ? {} : null),
    };
    const term = { cols: opts?.cols ?? 80, rows: opts?.rows ?? 24 };
    let proposed = opts && "proposed" in opts ? opts.proposed : { cols: 120, rows: 40 };
    let fitCalls = 0;
    let afterCalls = 0;
    let focusCalls = 0;
    let nextId = 1;
    const queue = new Map<number, () => void>();
    const ctrl = createFitController({
      isVisible: () => visible,
      getElement: () => el,
      fitAddon: {
        proposeDimensions: () => proposed,
        fit: () => {
          fitCalls++;
          if (proposed) {
            term.cols = proposed.cols;
            term.rows = proposed.rows;
          }
        },
      },
      term,
      onAfterFit: () => { afterCalls++; },
      onFocus: () => { focusCalls++; },
      scheduleRaf: (cb) => {
        const id = nextId++;
        queue.set(id, cb);
        return id;
      },
      cancelRaf: (id) => { queue.delete(id); },
    });
    const flushRaf = () => {
      for (const [id, cb] of Array.from(queue.entries())) {
        queue.delete(id);
        cb();
      }
    };
    return {
      ctrl,
      el,
      term,
      setVisible: (v: boolean) => { visible = v; },
      setProposed: (p: { cols: number; rows: number } | undefined) => { proposed = p; },
      stats: () => ({ fitCalls, afterCalls, focusCalls, pending: queue.size }),
      flushRaf,
    };
  }

  it("gizliyken veya boyutu sıfırken fit/resize göndermez", () => {
    const h1 = setupFit({ visible: false });
    expect(h1.ctrl.fitIfNeeded()).toBe(false);
    h1.ctrl.scheduleFit(true);
    h1.flushRaf();
    expect(h1.stats()).toEqual({ fitCalls: 0, afterCalls: 0, focusCalls: 0, pending: 0 });

    const h2 = setupFit({ visible: true, width: 0, height: 600 });
    expect(h2.ctrl.fitIfNeeded()).toBe(false);
    expect(h2.stats().fitCalls).toBe(0);

    const h3 = setupFit({ visible: true, hasRects: false });
    expect(h3.ctrl.fitIfNeeded()).toBe(false);
    expect(h3.stats().fitCalls).toBe(0);

    const h4 = setupFit({ visible: true, hiddenAncestor: true });
    expect(h4.ctrl.fitIfNeeded()).toBe(false);
    expect(h4.stats().fitCalls).toBe(0);
  });

  it("satır/sütun değişmediyse fit çağırmaz", () => {
    const h = setupFit({ visible: true, cols: 100, rows: 30, proposed: { cols: 100, rows: 30 } });
    expect(h.ctrl.fitIfNeeded()).toBe(false);
    expect(h.stats().fitCalls).toBe(0);
  });

  it("görünürken ve boyut değiştiyse rAF içinde birleştirip fit ve odak uygular", () => {
    const h = setupFit({ visible: true, cols: 80, rows: 24, proposed: { cols: 120, rows: 40 } });
    h.ctrl.scheduleFit(false);
    h.ctrl.scheduleFit(true);
    h.ctrl.scheduleFit(false);
    expect(h.stats().pending).toBe(1);
    h.flushRaf();
    expect(h.stats()).toEqual({ fitCalls: 1, afterCalls: 1, focusCalls: 1, pending: 0 });
    expect(h.term).toEqual({ cols: 120, rows: 40 });
  });

  it("rAF beklemeden gizlenirse bekleyen fit iptal edilir", () => {
    const h = setupFit({ visible: true });
    h.ctrl.scheduleFit(true);
    expect(h.stats().pending).toBe(1);
    h.setVisible(false);
    h.flushRaf();
    expect(h.stats()).toEqual({ fitCalls: 0, afterCalls: 0, focusCalls: 0, pending: 0 });
  });
});

describe("WebGL LRU havuzu (saf fonksiyonlar ve denetleyici)", () => {
  it("MAX_WEBGL_CONTEXTS 4-6 aralığındadır; sekme gizlenince sınır aşılmadıysa bağlam korunur", () => {
    expect(MAX_WEBGL_CONTEXTS).toBeGreaterThanOrEqual(4);
    expect(MAX_WEBGL_CONTEXTS).toBeLessThanOrEqual(6);

    let slots: readonly WebglSlot[] = [];
    const s1 = stepWebglLru(slots, "t1", true, 4);
    expect(s1).toEqual({ slots: [{ id: "t1", visible: true }], created: true, evicted: [] });
    slots = s1.slots;

    // t1 gizlenince WebGL kapatılmaz (titreme önlenir)
    const s2 = stepWebglLru(slots, "t1", false, 4);
    expect(s2).toEqual({ slots: [{ id: "t1", visible: false }], created: false, evicted: [] });
    slots = s2.slots;

    // gizli yeni terminal (t0) WebGL açmaz
    const sHidden = stepWebglLru(slots, "t0", false, 4);
    expect(sHidden).toEqual({ slots: [{ id: "t1", visible: false }], created: false, evicted: [] });

    // t1 tekrar görünür olunca yeniden oluşturulmadan MRU sonuna taşınır
    const s3 = stepWebglLru(slots, "t1", true, 4);
    expect(s3).toEqual({ slots: [{ id: "t1", visible: true }], created: false, evicted: [] });
  });

  it("sınır aşılınca görünür terminalleri korur ve en eski görünmeyeni düşürür", () => {
    // t1 görünür (en eski), t2 görünmez (daha eski gizli), t3 görünmez (daha yeni gizli), t4 görünür
    const initial: WebglSlot[] = [
      { id: "t1", visible: true },
      { id: "t2", visible: false },
      { id: "t3", visible: false },
      { id: "t4", visible: true },
    ];
    expect(pickWebglEvictionId(initial)).toBe("t2");

    // 5. terminal (t5) görünür açılınca t1 (en eski ama görünür) korunur, t2 (en eski görünmeyen) düşer
    const res1 = stepWebglLru(initial, "t5", true, 4);
    expect(res1.created).toBe(true);
    expect(res1.evicted).toEqual(["t2"]);
    expect(res1.slots).toEqual([
      { id: "t1", visible: true },
      { id: "t3", visible: false },
      { id: "t4", visible: true },
      { id: "t5", visible: true },
    ]);

    // 6. terminal (t6) görünür açılınca kalan tek görünmeyen t3 düşer
    const res2 = stepWebglLru(res1.slots, "t6", true, 4);
    expect(res2.evicted).toEqual(["t3"]);
    expect(res2.slots.map((s) => s.id)).toEqual(["t1", "t4", "t5", "t6"]);

    // dropWebglSlot contextlost/dispose durumunda yuvayı temizler
    expect(dropWebglSlot(res2.slots, "t4")).toEqual({
      slots: [
        { id: "t1", visible: true },
        { id: "t5", visible: true },
        { id: "t6", visible: true },
      ],
      removed: true,
    });
    expect(dropWebglSlot(res2.slots, "yok").removed).toBe(false);
  });

  it("createWebglLruPool: sınır aşımı, sekme geçişi ve webglcontextlost DOM geri düşüşünü yönetir", () => {
    interface FakeAddon extends WebglAddonLike {
      id: string;
      disposed: boolean;
      triggerLoss(): void;
    }
    const created: FakeAddon[] = [];
    const attached: string[] = [];
    const fallbacks: { id: string; reason: WebglFallbackReason }[] = [];

    const pool = createWebglLruPool<FakeAddon>({
      maxContexts: 4,
      createAddon: (id) => {
        let lossCb: (() => void) | null = null;
        const addon: FakeAddon = {
          id,
          disposed: false,
          dispose() { this.disposed = true; },
          onContextLoss(cb) {
            lossCb = cb;
            return { dispose: () => { lossCb = null; } };
          },
          triggerLoss() { lossCb?.(); },
        };
        created.push(addon);
        return addon;
      },
      onAttach: (id) => { attached.push(id); },
      onFallBackToDom: (id, reason) => { fallbacks.push({ id, reason }); },
    });

    // 4 sekme sırayla açılıp önceki gizleniyor: sınır (4) aşılmadığı için hiçbiri dispose edilmez
    pool.touch("t1", true);
    pool.touch("t1", false);
    pool.touch("t2", true);
    pool.touch("t2", false);
    pool.touch("t3", true);
    pool.touch("t3", false);
    pool.touch("t4", true);
    expect(pool.size()).toBe(4);
    expect(created.length).toBe(4);
    expect(fallbacks).toEqual([]);

    // t2'ye geri dönülünce yeniden WebglAddon oluşturulmaz, yalnız MRU güncellenir
    pool.touch("t4", false);
    pool.touch("t2", true);
    expect(created.length).toBe(4);
    expect(fallbacks).toEqual([]);
    expect(pool.snapshot().map((s) => s.id)).toEqual(["t1", "t3", "t4", "t2"]);

    // t5 açılınca en eski görünmeyen t1 dispose edilir ve DOM'a düşer
    pool.touch("t2", false);
    pool.touch("t5", true);
    expect(pool.size()).toBe(4);
    expect(pool.has("t1")).toBe(false);
    expect(created[0].disposed).toBe(true);
    expect(fallbacks).toEqual([{ id: "t1", reason: "evicted" }]);

    // t5 üzerinde webglcontextlost olunca WebglAddon dispose edilir ve DOM işleyicisine düşer
    const t5Addon = pool.get("t5")!;
    t5Addon.triggerLoss();
    expect(t5Addon.disposed).toBe(true);
    expect(pool.has("t5")).toBe(false);
    expect(pool.size()).toBe(3);
    expect(fallbacks.at(-1)).toEqual({ id: "t5", reason: "contextlost" });

    // ikinci kez contextloss tetiklenirse idempotent kalır
    t5Addon.triggerLoss();
    expect(fallbacks.length).toBe(2);
  });
});

