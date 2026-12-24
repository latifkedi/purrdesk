// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AccountSummary, Agent, Terminal } from "../lib/protocol.gen";
import { SWITCH_RUNNING_KEY } from "../lib/p27";
import { useStore } from "../lib/store";
import { noteTerminalInput, resetTerminalInput } from "../terminal/terminalInput";

const calls = vi.hoisted(() => ({ autoSwitchTerminal: vi.fn(async () => null), closeTerminal: vi.fn(async () => undefined) }));
vi.mock("./actions", () => calls);
const { useAutoSwitch } = await import("./useAutoSwitch");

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
