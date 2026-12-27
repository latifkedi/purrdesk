import { afterEach, beforeEach, expect, it, vi } from "vitest";
const m = vi.hoisted(() => ({ send: vi.fn() }));
vi.mock("./termPool", () => ({ pinTermInstance: () => undefined, sendPromptToTerminal: m.send, connectTermInstance: async () => true }));
import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { carryOn, READY_MS } from "./carryOn";
import { enqueuePrompt, resetPromptQueue, SETTLE_MS, usePromptQueue } from "./promptQueue";
import { noteTerminalInput, resetTerminalInput } from "./terminalInput";

const agent = (over: Partial<Agent>) => ({ session_id: "s1", provider: "claude", state: "error", turns_done: 3, terminal_id: "old", started_at: 1, updated_at: 1, ...over }) as Agent;
const term = (id: string) => ({ id, status: "running", profile: "claude" }) as Terminal;
const ready = (over: Partial<Agent> = {}) => useStore.setState({ agents: [agent({ terminal_id: "new", state: "your_turn", ...over })] });
const settle = () => vi.advanceTimersByTimeAsync(SETTLE_MS + 50);

beforeEach(() => {
  vi.useFakeTimers();
  m.send.mockReset().mockResolvedValue("sent");
  resetPromptQueue(); resetTerminalInput();
  useStore.setState({ loaded: true, terminals: [term("old"), term("new")], agents: [agent({})] });
});
afterEach(() => { vi.advanceTimersByTime(READY_MS + 10_000); resetPromptQueue(); vi.useRealTimers(); });

it("oturum öteki hesapta hazır olunca bir kez sürdürülür; ondan önce yazılmaz", async () => {
  carryOn("old", "new"); carryOn("old", "new");
  await settle();
  ready({ state: "starting" });
  await settle();
  expect(m.send).not.toHaveBeenCalled();
  ready();
  await settle();
  expect(m.send).toHaveBeenCalledTimes(1);
  expect(m.send).toHaveBeenCalledWith("new", expect.stringContaining("devam et"));
});

it("limit yazısı hata olayından önce gelse de sürer; tur hatasız bittiyse yazılmaz", async () => {
  useStore.setState({ agents: [agent({ state: "running" })] });
  carryOn("old", "new");
  useStore.setState({ agents: [agent({ state: "error" })] });
  ready();
  await settle();
  expect(m.send).toHaveBeenCalledTimes(1);
  useStore.setState({ agents: [agent({ state: "your_turn" })] });
  carryOn("old", "new");
  ready({ turns_done: 9 });
  await settle();
  expect(m.send).toHaveBeenCalledTimes(1);
});

it("öteki hesapta yeni bir oturum açıldıysa (ör. Codex) yazılmaz; sıradaki istemler eski terminalde kalır", async () => {
  enqueuePrompt("old", "bir");
  carryOn("old", "new");
  ready({ session_id: "s2", provider: "codex" });
  await settle();
  expect(m.send).not.toHaveBeenCalled();
  expect(usePromptQueue.getState().queues.old?.items).toHaveLength(1);
});

it("eski terminalin istem kuyruğu taşınır ve ilk istem gider", async () => {
  enqueuePrompt("old", "bir"); enqueuePrompt("old", "iki");
  carryOn("old", "new");
  ready();
  await settle();
  expect(m.send.mock.calls).toEqual([["new", "bir"]]);
});

it("boşta geçen terminalin sıradaki istemleri öteki hesapta sürer; kuyruk yoksa bir şey yazılmaz", async () => {
  useStore.setState({ agents: [agent({ state: "your_turn" })] });
  enqueuePrompt("old", "bir");
  carryOn("old", "new", true);
  useStore.setState({ terminals: [term("new")] }); // eski terminal kapandı
  ready();
  await settle();
  expect(m.send.mock.calls).toEqual([["new", "bir"]]);
  m.send.mockClear(); resetPromptQueue();
  useStore.setState({ terminals: [term("old"), term("new2")], agents: [agent({ state: "your_turn" })] });
  carryOn("old", "new2", true);
  useStore.setState({ agents: [agent({ terminal_id: "new2", state: "your_turn" })] });
  await settle();
  expect(m.send).not.toHaveBeenCalled();
});

it("kullanıcı kendisi yazmaya başladıysa ya da sürdürdüyse karışılmaz", async () => {
  carryOn("old", "new");
  noteTerminalInput("new", "ben yazıyorum");
  ready();
  await settle();
  resetTerminalInput();
  useStore.setState({ agents: [agent({})] });
  carryOn("old", "new");
  ready({ state: "running" });
  ready();
  await settle();
  expect(m.send).not.toHaveBeenCalled();
});
