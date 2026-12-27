// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AccountSummary, Agent, Terminal } from "../lib/protocol.gen";
import { SWITCH_RUNNING_KEY } from "../lib/p27";
import { useStore } from "../lib/store";
import { noteTerminalInput, resetTerminalInput } from "../terminal/terminalInput";

const calls = vi.hoisted(() => ({ autoSwitchTerminal: vi.fn(async (): Promise<unknown> => null), closeTerminal: vi.fn(async (): Promise<unknown> => undefined) }));
vi.mock("./actions", () => calls);
const term = vi.hoisted(() => ({ send: vi.fn(async () => "sent") }));
vi.mock("../terminal/termPool", () => ({ pinTermInstance: () => undefined, sendPromptToTerminal: term.send, connectTermInstance: async () => true }));
const { useAutoSwitch } = await import("./useAutoSwitch");
const { openChatPanes, readDraft, saveDraft } = await import("../terminal/chatView");
const { enqueuePrompt, resetPromptQueue, SETTLE_MS, usePromptQueue } = await import("../terminal/promptQueue");

afterEach(() => resetTerminalInput());

it("eşikte geçiş, terminalde yarım yazı varken bekler; Enter'dan sonra geçer", async () => {
  const terminal = { id: "T", profile: "claude", status: "running", account_id: "a" } as Terminal;
  const agent = { session_id: "S", terminal_id: "T", tool: "claude", state: "your_turn", updated_at: 1 } as unknown as Agent;
  const full = { id: "a", tool: "claude", label: "A", logged_in: true, usage: { five_hour_pct: 96, weekly_pct: 10, measured_at: Date.now() } } as unknown as AccountSummary;
  useStore.setState({ terminals: [terminal], agents: [agent], accounts: [full], accountSwitch: { auto: false, threshold_pct: 90 } as never, settings: { [SWITCH_RUNNING_KEY]: true } });
  noteTerminalInput("T", "yarım");
  const hook = renderHook(() => useAutoSwitch());
  expect(calls.autoSwitchTerminal).not.toHaveBeenCalled();
  noteTerminalInput("T", "\r");
  await act(async () => useStore.setState({ agents: [{ ...agent, updated_at: 2 }] }));
  expect(calls.autoSwitchTerminal).toHaveBeenCalledWith("T", true);
  hook.unmount();
});

it("limit yazısı ekranda geçti diye süren tur bölünmez; tur limit hatasıyla biterse geçilir", async () => {
  calls.autoSwitchTerminal.mockClear();
  const terminal = { id: "T", profile: "claude", status: "running", account_id: "a", limit_reached: true } as Terminal;
  const agent = { session_id: "S", terminal_id: "T", tool: "claude", state: "tool", updated_at: 1 } as unknown as Agent;
  const acc = (pct: number) => ({ id: "a", tool: "claude", label: "A", logged_in: true, usage: { five_hour_pct: pct, weekly_pct: 10, measured_at: Date.now() } }) as unknown as AccountSummary;
  useStore.setState({ terminals: [terminal], agents: [agent], accounts: [acc(40)], accountSwitch: { auto: true, threshold_pct: 90 } as never, settings: {} });
  const hook = renderHook(() => useAutoSwitch());
  await act(async () => useStore.setState({ agents: [{ ...agent, state: "your_turn", updated_at: 2 }] })); // hesap dolu değil: yanlış alarm
  expect(calls.autoSwitchTerminal).not.toHaveBeenCalled();
  await act(async () => useStore.setState({ accounts: [acc(100)] }));
  expect(calls.autoSwitchTerminal).toHaveBeenCalledTimes(1);
  calls.autoSwitchTerminal.mockClear();
  await act(async () => useStore.setState({ accounts: [acc(40)], agents: [{ ...agent, state: "error", updated_at: 3 }] }));
  expect(calls.autoSwitchTerminal).toHaveBeenCalledWith("T");
  hook.unmount();
});

it("eşikte geçiş sürerken sıradaki istem kapanacak terminale gitmez, öteki hesapta sürer", async () => {
  vi.useFakeTimers();
  const T = (id: string, account_id: string) => ({ id, profile: "claude", status: "running", account_id }) as Terminal;
  const agent = { session_id: "S", terminal_id: "T", provider: "claude", state: "running", turns_done: 1, updated_at: 1 } as unknown as Agent;
  const full = { id: "a", tool: "claude", label: "A", logged_in: true, usage: { five_hour_pct: 96, weekly_pct: 10, measured_at: Date.now() } } as unknown as AccountSummary;
  useStore.setState({ loaded: true, terminals: [T("T", "a")], agents: [agent], accounts: [full], accountSwitch: { auto: false, threshold_pct: 90 } as never, settings: { [SWITCH_RUNNING_KEY]: true } });
  enqueuePrompt("T", "sıradaki");
  let open: (t: Terminal) => void = () => undefined;
  calls.autoSwitchTerminal.mockReset().mockImplementationOnce(() => new Promise((r) => { open = r; })).mockResolvedValue(null);
  calls.closeTerminal.mockReset().mockImplementation(async () => useStore.setState((s) => ({ terminals: s.terminals.filter((x) => x.id !== "T") })));
  const hook = renderHook(() => useAutoSwitch());
  await act(async () => useStore.setState({ agents: [{ ...agent, state: "your_turn", turns_done: 2, updated_at: 2 }] }));
  await act(async () => { await vi.advanceTimersByTimeAsync(SETTLE_MS * 3); });
  expect(term.send).not.toHaveBeenCalled(); // hesap değişimi sürüyor
  await act(async () => { useStore.setState((s) => ({ terminals: [...s.terminals, T("N", "b")] })); open(T("N", "b")); await vi.advanceTimersByTimeAsync(0); });
  expect(calls.closeTerminal).toHaveBeenCalledWith("T");
  await act(async () => { useStore.setState({ agents: [{ ...agent, terminal_id: "N", state: "your_turn", turns_done: 2, updated_at: 3 }] }); await vi.advanceTimersByTimeAsync(SETTLE_MS * 3); });
  expect(term.send.mock.calls).toEqual([["N", "sıradaki"]]);
  hook.unmount(); resetPromptQueue(); vi.useRealTimers();
});

it("eşikte geçiş sürerken eski terminalde yeni tur başladıysa o terminal kapatılmaz", async () => {
  const agent = { session_id: "S", terminal_id: "T", tool: "claude", state: "your_turn", turns_done: 1, updated_at: 1 } as unknown as Agent;
  const full = { id: "a", tool: "claude", label: "A", logged_in: true, usage: { five_hour_pct: 96, weekly_pct: 10, measured_at: Date.now() } } as unknown as AccountSummary;
  let open: (t: unknown) => void = () => undefined;
  calls.autoSwitchTerminal.mockReset().mockImplementationOnce(() => new Promise((r) => { open = r; })).mockResolvedValue(null);
  calls.closeTerminal.mockClear();
  useStore.setState({ terminals: [{ id: "T", profile: "claude", status: "running", account_id: "a" } as Terminal], agents: [agent], accounts: [full], accountSwitch: { auto: false, threshold_pct: 90 } as never, settings: { [SWITCH_RUNNING_KEY]: true } });
  const hook = renderHook(() => useAutoSwitch());
  await act(async () => useStore.setState({ agents: [{ ...agent, state: "running", updated_at: 2 }] }));
  await act(async () => open({ id: "N" }));
  expect(calls.closeTerminal).not.toHaveBeenCalled();
  expect(usePromptQueue.getState().queues).toEqual({});
  hook.unmount();
});

it("eşikte geçince sohbet kutusundaki yarım istem ve sohbet görünümü yeni terminale geçer", async () => {
  const agent = { session_id: "S", terminal_id: "T", tool: "claude", state: "your_turn", turns_done: 1, updated_at: 1 } as unknown as Agent;
  const full = { id: "a", tool: "claude", label: "A", logged_in: true, usage: { five_hour_pct: 96, weekly_pct: 10, measured_at: Date.now() } } as unknown as AccountSummary;
  calls.autoSwitchTerminal.mockReset().mockResolvedValueOnce({ id: "N" }).mockResolvedValue(null);
  calls.closeTerminal.mockReset().mockResolvedValue(undefined);
  saveDraft("T", "yarım istem");
  openChatPanes.add("T");
  useStore.setState({ terminals: [{ id: "T", profile: "claude", status: "running", account_id: "a" } as Terminal], agents: [agent], accounts: [full], accountSwitch: { auto: false, threshold_pct: 90 } as never, settings: { [SWITCH_RUNNING_KEY]: true } });
  const hook = renderHook(() => useAutoSwitch());
  await act(async () => undefined);
  expect(calls.closeTerminal).toHaveBeenCalledWith("T");
  expect(readDraft("N")).toBe("yarım istem");
  expect(openChatPanes.has("N")).toBe(true);
  hook.unmount();
});
