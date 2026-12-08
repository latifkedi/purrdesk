import { describe, expect, it } from "vitest";
import type { Project, Terminal } from "./protocol.gen";
import { describeAgentRow } from "./agents";

const term = (over: Partial<Terminal> = {}): Terminal => ({
  id: "t1", launch_id: "l1", profile: "agy", title: "agy", cwd: "C:\\kod", status: "running",
  started_at: 0, last_activity_at: 0, ...over,
});
const none = new Map<string, Project>();

describe("P28 Antigravity satırı", () => {
  it("Masa dışı agy oturumu 'Antigravity' rozetiyle", () => {
    const r = describeAgentRow({ session_id: "c1", state: "running", provider: "antigravity" }, new Map(), none);
    expect(r.badge).toBe("Antigravity");
    expect(r.external).toBe(true);
  });
  it("Masa dışı Claude oturumu eskisi gibi 'Purrdesk dışı'", () => {
    const r = describeAgentRow({ session_id: "s1", state: "running", provider: "claude" }, new Map(), none);
    expect(r.badge).toBe("Purrdesk dışı");
  });
  it("Masa terminalindeki agy aynı durum dilini kullanır", () => {
    const terms = new Map([["t1", term()]]);
    const states = ["running", "your_turn", "permission", "error", "ended"] as const;
    const claude = states.map((s) => describeAgentRow({ session_id: "s", state: s, terminal_id: "t1" }, terms, none).stateText);
    const agy = states.map((s) => describeAgentRow({ session_id: "c", state: s, terminal_id: "t1", provider: "antigravity" },
      terms, none));
    expect(agy.map((r) => r.stateText)).toEqual(claude);
    expect(agy[0].badge).toBe("Antigravity");
  });
  it("Codex dış oturumu 'Codex' rozetiyle", () => {
    expect(describeAgentRow({ session_id: "x", state: "your_turn", provider: "codex" }, new Map(), none).badge).toBe("Codex");
  });
});
