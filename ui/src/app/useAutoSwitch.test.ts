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
