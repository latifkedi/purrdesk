import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sent: [string, string][] = [];
let online = true;
let noEnter = false;
let connectable = false;
const pins = new Map<string, boolean>();
vi.mock("./termPool", () => ({
  connectTermInstance: async () => { if (connectable) online = true; return online; },
  pinTermInstance: (tid: string, on: boolean) => { pins.set(tid, on); },
  sendPromptToTerminal: async (tid: string, text: string) => {
    if (!online) return "failed";
    if (noEnter) return "no-enter";
    sent.push([tid, text]);
    return "sent";
  },
}));

import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { hasUnsentInput, noteTerminalInput, resetTerminalInput } from "./terminalInput";
import {
  adoptQueue, enqueuePrompt, holdQueue, noteDirectSend, QUEUE_LIMIT, removeQueued, resetPromptQueue, resumeQueue,
  saveQueued, sendQueuedNow, setEditing, SETTLE_MS, usePromptQueue,
} from "./promptQueue";

const agent = (state: Agent["state"], turns: number, over: Partial<Agent> = {}): Agent => ({
  session_id: "s1", provider: "claude", state, turns_done: turns, attention: false, confidence: "certain",
  subagents: 0, terminal_id: "t1", started_at: 1, updated_at: 1, ...over,
});
const term = (over: Partial<Terminal> = {}) => ({ id: "t1", status: "running", ...over }) as Terminal;
const now = (state: Agent["state"], turns: number, over: Partial<Agent> = {}) => useStore.setState({ agents: [agent(state, turns, over)] });
const wait = (ms = SETTLE_MS) => vi.advanceTimersByTimeAsync(ms);
const texts = () => sent.map((x) => x[1]);
const queue = (tid = "t1") => usePromptQueue.getState().queues[tid];

describe("istem kuyruğu", () => {
  afterEach(() => useStore.setState({ accounts: [] }));
  beforeEach(() => {
    vi.useFakeTimers();
    sent.length = 0;
    online = true;
    noEnter = false;
    connectable = false;
    pins.clear();
    resetPromptQueue();
    resetTerminalInput();
    useStore.setState({ loaded: true, terminals: [term()], agents: [agent("running", 0)] });
  });
  afterEach(() => { resetPromptQueue(); vi.useRealTimers(); });

  it("ajanın okuduğu metinde geçen limit cümlesi sırayı durdurmaz", async () => {
    useStore.setState({ accounts: [{ id: "a", tool: "claude", label: "A", usage: { five_hour_pct: 30, weekly_pct: 10 } }] as never });
    enqueuePrompt("t1", "bir");
    useStore.setState({ terminals: [term({ limit_reached: true, account_id: "a" })] });
    expect(queue()?.held).toBeNull();
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it("tur bitince birer birer gönderir", async () => {
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki\nsatır ğ");
    await wait(60_000);
    expect(sent).toEqual([]);
    now("your_turn", 1);
    await wait(SETTLE_MS - 1);
    expect(sent).toEqual([]);
    await wait(1);
    expect(texts()).toEqual(["bir"]);
    now("running", 1);
    now("your_turn", 2);
    await wait();
    expect(texts()).toEqual(["bir", "iki\nsatır ğ"]);
    expect(queue()).toBeUndefined();
  });

  it("yeni oturumun ilk istemi, oturum hazır olunca gider; ikincisi o turun bitmesini bekler", async () => {
    now("starting", 0);
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    await wait(60_000);
    expect(sent).toEqual([]);
    now("your_turn", 0);
    await wait();
    expect(texts()).toEqual(["bir"]);
    await wait(60_000);
    expect(texts()).toEqual(["bir"]);
    now("running", 0);
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["bir", "iki"]);
  });

  it("durum titremesi aynı tur bitişiyle ikinci istemi göndermez", async () => {
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    now("your_turn", 1);
    await wait();
    for (let i = 0; i < 20; i++) {
      now(i % 2 ? "your_turn" : "starting", 1, { updated_at: 10 + i });
      await wait(i % 3 ? 10 : SETTLE_MS * 2);
    }
    now("your_turn", 1);
    await wait(60_000);
    expect(texts()).toEqual(["bir"]);
  });

  it("bekleme süresinde durum değişirse gönderim iptal olur", async () => {
    enqueuePrompt("t1", "bir");
    now("your_turn", 1);
    await wait(SETTLE_MS / 2);
    now("running", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
    now("your_turn", 2);
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it("tur bitmeden gelen 'sıra sende' (diyalog, Esc) göndermez", async () => {
    enqueuePrompt("t1", "bir");
    now("your_turn", 0);
    await wait(60_000);
    expect(sent).toEqual([]);
    expect(queue().held).toBe("stopped");
  });

  it("izin beklerken gönderilmez; izinden sonra tur bitince gider", async () => {
    enqueuePrompt("t1", "bir");
    now("permission", 1);
    await wait(60_000);
    expect(await sendQueuedNow("t1", queue().items[0].id)).toBe(false);
    expect(sent).toEqual([]);
    now("running", 0);
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it.each([
    ["hata", "error", () => now("error", 0)],
    ["oturum bitişi", "ended", () => now("ended", 0)],
    ["oturum değişimi", "session", () => now("your_turn", 5, { session_id: "s2" })],
    ["terminal kapanışı", "terminal", () => useStore.setState({ terminals: [] })],
    ["terminal çıkışı", "ended", () => useStore.setState({ terminals: [term({ status: "exited" })] })],
    ["limit", "limit", () => { useStore.setState({ terminals: [term({ limit_reached: true })] }); now("error", 0); }],
  ])("%s kuyruğu tutar; istem kaybolmaz, sonradan düzelse de kendiliğinden gitmez", async (_ad, neden, olay) => {
    enqueuePrompt("t1", "bir");
    olay();
    expect(queue().held).toBe(neden);
    useStore.setState({ terminals: [term()] });
    now("your_turn", 9);
    await wait(60_000);
    expect(sent).toEqual([]);
    expect(queue().items.map((x) => x.text)).toEqual(["bir"]);
  });

  it("Durdur tutar; Devam et ile sıra sendeyken gider", async () => {
    enqueuePrompt("t1", "bir");
    holdQueue("t1", "stopped");
    now("your_turn", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
    resumeQueue("t1");
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it("oturum başlarken sürdürülen kuyruk ilk hazır olduğunda gönderilir", async () => {
    enqueuePrompt("t1", "bir");
    holdQueue("t1", "stopped");
    now("starting", 1);
    resumeQueue("t1");
    await wait(60_000);
    expect(sent).toEqual([]);
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it("bağlantı kopukken ve mühürlemede bekler", async () => {
    enqueuePrompt("t1", "bir");
    useStore.setState({ loaded: false, terminals: [] });
    await wait(60_000);
    expect(queue().held).toBeNull();
    useStore.setState({ loaded: true, terminals: [term({ seal: "waiting" })] });
    now("your_turn", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
  });

  it("soket yazamazsa istem sırada kalır ve sonra bir kez gider", async () => {
    online = false;
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    now("your_turn", 1);
    await wait();
    expect(queue().items.map((x) => x.text)).toEqual(["bir", "iki"]);
    online = true;
    await wait(60_000);
    expect(texts()).toEqual(["bir"]);
  });

  it("ekranda olmayan terminale kendisi bağlanır, istem bir kez gider", async () => {
    online = false; // havuzda örneği yok (proje sayfasından sıraya girdi)
    connectable = true;
    enqueuePrompt("t1", "bir");
    now("your_turn", 1);
    await wait(60_000);
    expect(texts()).toEqual(["bir"]);
    expect(queue()).toBeUndefined();
  });

  it("düzenlerken gitmez; kaydedilen metin gider, silinen gitmez, boş kayıt eskiyi korur", async () => {
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    const [a, b] = queue().items;
    setEditing("t1", a.id);
    now("your_turn", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
    saveQueued("t1", b.id, "   ");
    removeQueued("t1", b.id);
    saveQueued("t1", a.id, "bir (düzeltildi)");
    await wait();
    expect(texts()).toEqual(["bir (düzeltildi)"]);
    expect(queue()).toBeUndefined();
  });

  it("şimdi gönder ve kutudan doğrudan gönderim sıradakini bir sonraki tur sonuna erteler", async () => {
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    enqueuePrompt("t1", "üç");
    expect(await sendQueuedNow("t1", queue().items[1].id)).toBe(true);
    expect(texts()).toEqual(["iki"]);
    now("your_turn", 1);
    noteDirectSend("t1");
    await wait(60_000);
    expect(texts()).toEqual(["iki"]);
    now("your_turn", 2);
    await wait();
    expect(texts()).toEqual(["iki", "bir"]);
  });

  it("kapanan terminalin istemleri taşınır ve Devam et'e kadar tutulur", async () => {
    enqueuePrompt("t1", "bir");
    useStore.setState({ terminals: [term({ id: "t2" })], agents: [agent("your_turn", 4, { terminal_id: "t2", session_id: "s2" })] });
    adoptQueue("t1", "t2");
    await wait(60_000);
    expect(sent).toEqual([]);
    expect(queue()).toBeUndefined();
    resumeQueue("t2");
    await wait();
    expect(sent).toEqual([["t2", "bir"]]);
  });

  it.each(["\x1b", "\x03"])("terminalde Esc / Ctrl+C (%j) duraklatır; sonraki tur sonu da göndermez", async (tus) => {
    enqueuePrompt("t1", "bir");
    noteTerminalInput("t1", tus);
    expect(queue().held).toBe("stopped");
    now("running", 0);
    now("your_turn", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
    resumeQueue("t1");
    await wait();
    expect(texts()).toEqual(["bir"]);
  });

  it("terminalde gönderilmemiş girdi varken duraklar; Enter ile gönderilmişse ve otomatik yanıtta duraklamaz", async () => {
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    noteTerminalInput("t1", "yarım");
    now("your_turn", 1);
    await wait(60_000);
    expect(sent).toEqual([]);
    expect(queue().held).toBe("input");
    resumeQueue("t1");
    await wait();
    expect(texts()).toEqual(["bir"]);
    now("running", 1);
    noteTerminalInput("t1", "tamam");
    noteTerminalInput("t1", "\r");
    noteTerminalInput("t1", "\x1b[I\x1b[12;3R");
    now("your_turn", 2);
    await wait();
    expect(texts()).toEqual(["bir", "iki"]);
  });

  it.each(["\x1b[Z", "\x0f", "\x14"])("kip ve görünüm tuşu (%j) gönderilmemiş girdi sayılmaz, var olan yarım yazıyı da silmez", async (tus) => {
    noteTerminalInput("t1", tus);
    enqueuePrompt("t1", "bir");
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["bir"]);
    noteTerminalInput("t1", "yarım");
    noteTerminalInput("t1", tus);
    expect(hasUnsentInput("t1")).toBe(true);
  });

  it("bekleme süresinde yazmaya başlanırsa gönderilmez; izin tuşu girdi sayılmaz", async () => {
    enqueuePrompt("t1", "bir");
    now("permission", 0);
    noteTerminalInput("t1", "1");
    now("running", 0);
    now("your_turn", 1);
    await wait(SETTLE_MS / 2);
    noteTerminalInput("t1", "d");
    await wait(60_000);
    expect(sent).toEqual([]);
    expect(queue().held).toBe("input");
  });

  it("istem metni hiçbir tarayıcı deposuna yazılmaz", async () => {
    const setItem = vi.fn();
    vi.stubGlobal("localStorage", { setItem, getItem: () => null, removeItem: () => undefined });
    vi.stubGlobal("sessionStorage", { setItem, getItem: () => null, removeItem: () => undefined });
    enqueuePrompt("t1", "gizli istem");
    now("your_turn", 1);
    await wait();
    expect(texts()).toEqual(["gizli istem"]);
    expect(JSON.stringify(setItem.mock.calls)).not.toContain("gizli istem");
    vi.unstubAllGlobals();
  });

  it("kuyruk doluyken terminal budanmaz, boşalınca bırakılır", async () => {
    enqueuePrompt("t1", "bir");
    expect(pins.get("t1")).toBe(true);
    now("your_turn", 1);
    await wait();
    expect(pins.get("t1")).toBe(false);
  });

  it("Enter gitmezse istem kuyrukta kalır, duraklar ve kendiliğinden yinelenmez", async () => {
    noEnter = true;
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    now("your_turn", 1);
    await wait();
    expect(queue().held).toBe("enter");
    expect(queue().items.map((x) => x.text)).toEqual(["bir", "iki"]);
    noEnter = false;
    await wait(60_000);
    expect(sent).toEqual([]);
  });

  it("Enter gitmeyen istemi kullanıcı terminalde gönderirse sıradan düşer; Ctrl+C ile silerse kuyruk durur", async () => {
    noEnter = true;
    enqueuePrompt("t1", "bir");
    enqueuePrompt("t1", "iki");
    now("your_turn", 1);
    await wait();
    noEnter = false;
    noteTerminalInput("t1", "\r");
    expect(queue().held).toBeNull();
    expect(queue().items.map((x) => x.text)).toEqual(["iki"]);
    now("running", 1);
    now("your_turn", 2);
    await wait();
    expect(texts()).toEqual(["iki"]);

    noEnter = true;
    now("running", 2);
    enqueuePrompt("t1", "üç");
    now("your_turn", 3);
    await wait();
    expect(queue().held).toBe("enter");
    noteTerminalInput("t1", "\x03");
    expect(queue().held).toBe("stopped");
    expect(queue().items.map((x) => x.text)).toEqual(["üç"]);
  });

  it("boş istem ve sınır üstü reddedilir", async () => {
    expect(enqueuePrompt("t1", "  \n ")).toBe(false);
    expect(enqueuePrompt("yok", "x")).toBe(false);
    for (let i = 0; i < QUEUE_LIMIT; i++) expect(enqueuePrompt("t1", `i${i}`)).toBe(true);
    expect(enqueuePrompt("t1", "fazla")).toBe(false);
  });
});
