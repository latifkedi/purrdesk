import { describe, expect, it } from "vitest";
import { boundAgent, terminalAgentDot } from "./agents";
import { AGENT_LABEL } from "./format";
import type { Agent } from "./protocol.gen";

const agent = (session_id: string, state: Agent["state"], updated_at: number, terminal_id = "T"): Agent => ({
  session_id, provider: "claude", state, attention: false, started_at: 1, updated_at,
  confidence: "certain", subagents: 0, terminal_id,
});
const term = { id: "T", status: "running" } as const;

it("boundAgent: /clear sonrası eski oturum yenisini gölgelemez", () => {
  const list = [agent("S1", "ended", 100), agent("S3", "running", 500, "U"), agent("S2", "error", 90)];
  expect(boundAgent(list, "T")?.session_id).toBe("S2");
  expect(boundAgent(list, "yok")).toBeUndefined();
});

describe("terminalAgentDot: biten oturum yeni oturumun durumunu gizlemez", () => {
  it("aynı terminalde biten S1'den sonra izin bekleyen S2'yi gösterir", () => {
    const dot = terminalAgentDot(term, [agent("S1", "ended", 100), agent("S2", "permission", 200)]);
    expect(dot).toEqual({ tone: AGENT_LABEL.permission.tone, pulse: AGENT_LABEL.permission.pulse, shape: AGENT_LABEL.permission.shape });
  });

  it("listede önce gelse de bitmemiş oturum bitmiş olandan önceliklidir", () => {
    const dot = terminalAgentDot(term, [agent("S2", "running", 50), agent("S1", "interrupted", 300)]);
    expect(dot.tone).toBe(AGENT_LABEL.running.tone);
  });

  it("yalnız bitmiş oturumlar varsa en yenisinin durumu, bağlı oturum yoksa yeşil", () => {
    expect(terminalAgentDot(term, [agent("S1", "ended", 100)]).tone).toBe(AGENT_LABEL.ended.tone);
    expect(terminalAgentDot(term, [agent("X", "running", 1, "U")])).toEqual({ tone: "green", pulse: false, shape: "circle" });
  });
});
