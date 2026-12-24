import { expect, it } from "vitest";
import { liveTerminalOf } from "./history";
import type { Agent, Terminal } from "./protocol.gen";

it("oturumun açık terminali: süren ajan ve çalışan terminal gerekir; sohbet kimliğindeki önek ve harf farkı sayılmaz", () => {
  const s = (state: Agent["state"], status: Terminal["status"]) => ({
    agents: [{ session_id: "ABC-1", terminal_id: "t1", state }, { session_id: "x", terminal_id: null, state: "running" }] as Agent[],
    terminals: [{ id: "t1", status }] as Terminal[],
  });
  expect(liveTerminalOf("claude:abc-1", s("your_turn", "running"))).toBe("t1");
  expect(liveTerminalOf("abc-1", s("running", "running"))).toBe("t1");
  expect(liveTerminalOf("abc-1", s("ended", "running"))).toBeNull();
  expect(liveTerminalOf("abc-1", s("your_turn", "exited"))).toBeNull();
  expect(liveTerminalOf("x", s("your_turn", "running"))).toBeNull();
});
