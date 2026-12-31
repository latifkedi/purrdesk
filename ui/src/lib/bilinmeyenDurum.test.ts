// Daemon daha yeni bir durum yollarsa (arayüzün tanımadığı) ana ekran ve Projeler çökmez, "Bilinmiyor" görünür.
import { expect, it } from "vitest";
import { projectAgentDots } from "./agents";
import { AGENT_LABEL } from "./format";
import type { Agent, AttentionItem } from "./protocol.gen";

it("tanınmayan ajan durumu bilinmeyen sayılır", () => {
  const state = "gelecekteki_durum" as Agent["state"];
  const agent = { session_id: "s1", project_id: "p", state } as Agent;
  const wait = { session_id: "s2", project_id: "p", state } as unknown as AttentionItem;
  expect(projectAgentDots("p", [agent], [])[0]).toMatchObject({ tone: AGENT_LABEL.unknown.tone, sessionId: "s1" });
  expect(projectAgentDots("p", [], [wait])[0]).toMatchObject({ tone: AGENT_LABEL.unknown.tone, sessionId: "s2" });
});
