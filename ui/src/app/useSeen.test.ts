// @vitest-environment jsdom
import { cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AttentionItem } from "../lib/protocol.gen";
import { useStore } from "../lib/store";

const m = vi.hoisted(() => ({ seen: vi.fn() }));
vi.mock("./actions", () => ({
  focusTerminalAction: m.seen,
  liveLayout: () => ({ tabs: [{ id: "a", panes: ["t1", "t2"], focus: "t1" }, { id: "b", panes: ["t3"], focus: "t3" }] }),
}));
const { AWAY_MS, useSeenWatcher } = await import("./useSeen");

const item = (terminal_id: string, state: AttentionItem["state"] = "your_turn", since = 1): AttentionItem =>
  ({ session_id: `s-${terminal_id}`, state, since, terminal_id });
const move = () => window.dispatchEvent(new Event("pointermove"));
let focused = true;

beforeEach(() => {
  vi.useFakeTimers();
  focused = true;
  m.seen.mockClear();
  vi.spyOn(document, "hasFocus").mockImplementation(() => focused);
  useStore.setState({ view: "terminals", terminalId: "t1", attention: [], paletteOpen: false });
  renderHook(() => useSeenWatcher());
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

it("görünür sekmedeki sonuç bir kez okundu sayılır; başka sekmedeki ve izin isteği kalır", () => {
  move();
  useStore.setState({ attention: [item("t1"), item("t2", "permission"), item("t3")] });
  expect(m.seen.mock.calls).toEqual([["t1"]]);
  move();
  expect(m.seen).toHaveBeenCalledTimes(1);
  useStore.setState({ attention: [item("t1", "error", 2)] });
  expect(m.seen).toHaveBeenCalledTimes(2);
  useStore.setState({ attention: [item("t3")], terminalId: "t3" });
  expect(m.seen).toHaveBeenLastCalledWith("t3");
});

it("pencere odakta değilken, üst pencere açıkken ya da kullanıcı uzaktayken kalır; dönünce sayılır", () => {
  move();
  focused = false;
  useStore.setState({ attention: [item("t1")] });
  focused = true;
  useStore.setState({ paletteOpen: true });
  move();
  expect(m.seen).not.toHaveBeenCalled();
  useStore.setState({ paletteOpen: false });
  vi.advanceTimersByTime(AWAY_MS + 1);
  window.dispatchEvent(new Event("focus"));
  expect(m.seen).not.toHaveBeenCalled();
  move();
  expect(m.seen).toHaveBeenCalledWith("t1");
});
