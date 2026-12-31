import { afterEach, beforeEach, expect, it, vi } from "vitest";
const m = vi.hoisted(() => ({ send: vi.fn(), pins: new Map<string, boolean>() }));
vi.mock("./termPool", () => ({  closeLimitMenu: async () => undefined,
 pinTermInstance: (id: string, on: boolean, owner = "queue") => { if (owner === "limit") m.pins.set(id, on); }, sendPromptToTerminal: m.send, connectTermInstance: async () => true }));

const elsewhere = vi.hoisted(() => ({ on: false }));
vi.mock("../app/actions/accountActions", () => ({ continuesElsewhere: () => elsewhere.on }));
import type { AccountSummary, Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { autoWaitForLimit, cancelLimitWait, CHECK_MS, declineLimitWait, checkLimitWaits, GRACE_MS, limitResetAt, QUEUE_RESUME_MS, useLimitWait, WAKE_WAIT_MS, waitForLimit } from "./limitWait";
import { enqueuePrompt, resetPromptQueue, usePromptQueue } from "./promptQueue";
import { noteTerminalInput, resetTerminalInput } from "./terminalInput";

const T0 = 1_800_000_000_000;
const AT = T0 + 3_600_000;
const agent = (over: Partial<Agent> = {}) => ({ session_id: "s1", provider: "claude", state: "error", error_reason: "rate_limit", turns_done: 3, terminal_id: "t1", started_at: 1, updated_at: 1, ...over }) as Agent;
const term = (over: Partial<Terminal> = {}) => ({ id: "t1", status: "running", profile: "claude", limit_reached: true, ...over }) as Terminal;
const acc = (usage: object | null, over: Partial<AccountSummary> = {}) => ({ id: "a", tool: "claude", label: "Ana", uses_home_config: true, usage, ...over }) as AccountSummary;
const wait = () => useLimitWait.getState().waits.t1;
const set = (a: Partial<Agent>, t: Partial<Terminal> = {}) => useStore.setState({ agents: [agent(a)], terminals: [term(t)] });

beforeEach(() => {
  vi.useFakeTimers({ now: T0 });
  m.send.mockReset().mockResolvedValue("sent");
  m.pins.clear();
  resetPromptQueue();
  resetTerminalInput();
  useLimitWait.setState({ waits: {} });
  useStore.setState({ loaded: true, terminals: [term()], agents: [agent()] });
});
afterEach(() => { cancelLimitWait("t1"); resetPromptQueue(); vi.useRealTimers(); });

it("sıfırlanma saati: dolu pencerenin saati, ikisi doluysa geç olan; bilinmiyorsa yok", () => {
  const u = (h: number | null, ha: number | null, w: number | null, wa: number | null) => [acc({ five_hour_pct: h, five_hour_resets_at: ha, weekly_pct: w, weekly_resets_at: wa })];
  expect(limitResetAt(term(), u(100, AT, 40, AT + 9))).toBe(AT);
  expect(limitResetAt(term(), u(99, AT, 100, AT + 9))).toBe(AT + 9);
  expect(limitResetAt(term(), u(99, AT, 100, null))).toBeNull(); // hafta da dolu, saati belli değil
  expect(limitResetAt(term(), u(100, AT, 92, AT + 4 * 86_400_000))).toBe(AT); // dolan 5 saatlik; hafta dolmadı, günlerce beklenmez
  expect(limitResetAt(term(), u(100, AT, 92, null))).toBe(AT);
  expect(limitResetAt(term(), u(100, AT, 100, AT + 9))).toBe(AT + 9);
  expect(limitResetAt(term(), u(60, AT, 40, AT))).toBeNull();
  expect(limitResetAt(term(), u(100, T0 - 1, 40, AT))).toBe(T0 - 1);
  expect(limitResetAt(term({ account_id: "b" }), u(100, AT, 1, AT))).toBeNull(); // başka hesabın ölçümü kullanılmaz
  expect(limitResetAt(term(), [])).toBeNull();
});

it("saat gelince bir kez sürdürür, erken göndermez", async () => {
  expect(waitForLimit("t1", AT)).toBe(true);
  expect(m.pins.get("t1")).toBe(true);
  await vi.advanceTimersByTimeAsync(AT - T0 + GRACE_MS - CHECK_MS);
  expect(m.send).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(CHECK_MS * 4);
  expect(m.send.mock.calls).toEqual([["t1", "Limit sıfırlandı, kaldığın yerden devam et."]]);
  expect(wait()).toBeUndefined();
  expect(m.pins.get("t1")).toBe(false);
});

it("sırada istem varsa o gider, kalanı tur bitince sürer", async () => {
  set({ state: "running", turns_done: 3 }, { limit_reached: false });
  enqueuePrompt("t1", "bir");
  enqueuePrompt("t1", "iki");
  set({});
  expect(usePromptQueue.getState().queues.t1.held).toBe("limit");
  waitForLimit("t1", AT);
  await checkLimitWaits(AT + GRACE_MS);
  expect(m.send.mock.calls).toEqual([["t1", "bir"]]);
  set({ state: "running" }, { limit_reached: false });
  await vi.advanceTimersByTimeAsync(QUEUE_RESUME_MS);
  expect(usePromptQueue.getState().queues.t1.held).toBeNull();
  set({ state: "your_turn", turns_done: 4 }, { limit_reached: false });
  await vi.advanceTimersByTimeAsync(2000);
  expect(m.send.mock.calls.at(-1)).toEqual(["t1", "iki"]);
});

it("kullanıcı kendisi sürdürdüyse, oturum değiştiyse ya da terminal kapandıysa bekleme düşer", async () => {
  for (const [a, t] of [[{ state: "running" }, {}], [{ state: "your_turn", turns_done: 4 }, {}], [{ session_id: "s2" }, {}], [{}, { status: "exited" }]] as const) {
    set({});
    waitForLimit("t1", AT);
    set(a, t);
    await checkLimitWaits(AT + GRACE_MS);
    expect(wait()).toBeUndefined();
  }
  // Öteki hesapta sürdürülen oturum burada ikinci kez sürdürülmez.
  set({});
  waitForLimit("t1", AT);
  elsewhere.on = true;
  await checkLimitWaits(AT + GRACE_MS);
  elsewhere.on = false;
  expect(wait()).toBeUndefined();
  expect(m.send).not.toHaveBeenCalled();
});

it("yarım yazı varken yazmaz, söyler; terminale ulaşılamazsa yineler, sonra söyler", async () => {
  waitForLimit("t1", AT);
  noteTerminalInput("t1", "yarım");
  await checkLimitWaits(AT + GRACE_MS);
  expect(m.send).not.toHaveBeenCalled();
  expect(wait()?.problem).toContain("göndermediğin metin");
  resetTerminalInput();
  waitForLimit("t1", AT);
  m.send.mockResolvedValue("failed");
  for (let i = 0; i < 20; i++) await checkLimitWaits(AT + GRACE_MS);
  expect(m.send).toHaveBeenCalledTimes(8);
  expect(wait()?.problem).toContain("Terminale yazılamadı");
});

it("ayar açıkken kendiliğinden kurulur; vazgeçilen aynı saat için yeniden kurulmaz", () => {
  const list = (at: number) => [acc({ five_hour_pct: 100, five_hour_resets_at: at, weekly_pct: 1, weekly_resets_at: at })];
  autoWaitForLimit(term(), list(T0 - 1)); // sıfırlanmış: sorulmadan yazılmaz
  expect(wait()).toBeUndefined();
  autoWaitForLimit(term(), list(AT));
  expect(wait()?.at).toBe(AT);
  cancelLimitWait("t1");
  set({ state: "your_turn" });
  autoWaitForLimit(term(), list(AT)); // limit cümlesi yalnız çıktıda geçti
  expect(wait()).toBeUndefined();
  set({});
  autoWaitForLimit(term(), list(AT));
  declineLimitWait("t1");
  autoWaitForLimit(term(), list(AT));
  expect(wait()).toBeUndefined();
  autoWaitForLimit(term(), list(AT - 57)); // aynı pencere, başka kaynaktan ölçüm: saat milisaniye oynar
  expect(wait()).toBeUndefined();
  autoWaitForLimit(term(), list(AT + 5 * 3_600_000)); // sonraki pencere
  expect(wait()?.at).toBe(AT + 5 * 3_600_000);
  cancelLimitWait("t1");
  elsewhere.on = true;
  autoWaitForLimit(term(), list(AT + 2));
  elsewhere.on = false;
  expect(wait()).toBeUndefined();
});

it("uykudan uyanınca ağ için kısa bir süre bekler", async () => {
  waitForLimit("t1", AT);
  await vi.advanceTimersByTimeAsync(CHECK_MS);
  vi.setSystemTime(AT + 8 * 3_600_000); // bilgisayar uyudu
  await vi.advanceTimersByTimeAsync(CHECK_MS);
  expect(m.send).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(WAKE_WAIT_MS + CHECK_MS);
  expect(m.send).toHaveBeenCalledTimes(1);
});

it("hata olayından hemen önce kurulan bekleme düşmez; tur sürmeye devam ederse düşer", async () => {
  set({ state: "running" });
  waitForLimit("t1", AT);
  await vi.advanceTimersByTimeAsync(2_000);
  expect(wait()).toBeDefined();
  set({ state: "error" });
  await vi.advanceTimersByTimeAsync(60_000);
  expect(wait()).toBeDefined();
  cancelLimitWait("t1");
  set({ state: "running" });
  waitForLimit("t1", AT);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(wait()).toBeUndefined();
});

it("öteki hesapta biten iş: oradaki terminal kapatılınca eski oturum kendiliğinden kurulmaz, sonraki limitte kurulur", () => {
  const at = AT + 86_400_000;
  const list = (x: number) => [acc({ five_hour_pct: 100, five_hour_resets_at: x, weekly_pct: 1, weekly_resets_at: x })];
  autoWaitForLimit(term(), list(at));
  expect(wait()?.at).toBe(at);
  elsewhere.on = true; // kullanıcı "sıradaki hesapla sürdür"e bastı
  autoWaitForLimit(term(), list(at));
  cancelLimitWait("t1"); // sıradaki denetim beklemeyi düşürür
  elsewhere.on = false; // iş bitti, yeni terminal kapatıldı
  autoWaitForLimit(term(), list(at));
  expect(wait()).toBeUndefined();
  autoWaitForLimit(term(), list(at + 5 * 3_600_000));
  expect(wait()?.at).toBe(at + 5 * 3_600_000);
});
