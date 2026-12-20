// Deneysel sohbet görünümü: ajan eşleme, arşiv kimliği, baloncuk dönüşümü ve gönderme durumu.
import { describe, expect, it } from "vitest";
import type { Agent, SohbetMessage } from "../lib/protocol.gen";
import { agentForTerminal, archiveIdFor, chatViewEnabled, composerState, mergeByIdx, toChatItems } from "./chatView";

const ag = (over: Partial<Agent>): Agent => ({
  session_id: "ABC-1", provider: "claude", state: "your_turn", attention: false, confidence: "certain",
  subagents: 0, started_at: 1, updated_at: 1, terminal_id: "t1", ...over,
});
const msg = (over: Partial<SohbetMessage>): SohbetMessage => ({ idx: 0, role: "assistant", kind: "text", text: "", ...over });

describe("sohbet görünümü", () => {
  it("varsayılan kapalı; yalnız ayar true ise açık", () => {
    expect(chatViewEnabled({})).toBe(false);
    expect(chatViewEnabled({ experimental_chat_view: "true" })).toBe(false);
    expect(chatViewEnabled({ experimental_chat_view: true })).toBe(true);
  });

  it("terminaldeki en güncel Claude/Codex ajanını seçer", () => {
    const list = [ag({ updated_at: 1 }), ag({ session_id: "B", updated_at: 5 }), ag({ session_id: "C", provider: "antigravity", updated_at: 9 }), ag({ session_id: "D", terminal_id: "t2", updated_at: 9 })];
    expect(agentForTerminal(list, "t1")?.session_id).toBe("B");
    expect(agentForTerminal(list, "yok")).toBeNull();
  });

  it("arşiv kimliği sağlayıcı:küçük harf", () => {
    expect(archiveIdFor(ag({ session_id: " ABC-1 " }))).toBe("claude:abc-1");
  });

  it("mesajları baloncuğa çevirir: düşünme gizli, araçlar gruplanır, çıktı ilk çağrıya bağlanır", () => {
    const items = toChatItems([
      msg({ idx: 0, role: "user", text: "selam" }),
      msg({ idx: 1, kind: "thinking", text: "..." }),
      msg({ idx: 2, kind: "tool_call", tool_name: "Bash", tool_input_json: '{"command":"ls -la\\npwd"}' }),
      msg({ idx: 3, kind: "tool_result", tool_output_text: "a.txt" }),
      msg({ idx: 4, kind: "tool_call", tool_name: "Read", tool_input_json: '{"file_path":"/x"}' }),
      msg({ idx: 5, text: "  bitti  " }),
      msg({ idx: 6, text: "   " }),
    ]);
    expect(items.map((i) => i.kind)).toEqual(["user", "tools", "assistant"]);
    const tools = items[1];
    if (tools.kind !== "tools") throw new Error("araç grubu yok");
    expect(tools.calls).toEqual([{ name: "Bash", summary: "ls -la", output: "a.txt" }, { name: "Read", summary: "/x" }]);
    expect(items[2]).toMatchObject({ text: "bitti" });
  });

  it("sayfaları idx'e göre tekil birleştirir", () => {
    const a = [msg({ idx: 0, text: "a" }), msg({ idx: 1, text: "b" })];
    const b = [msg({ idx: 1, text: "b2" }), msg({ idx: 2, text: "c" })];
    expect(mergeByIdx(a, b).map((m) => m.text)).toEqual(["a", "b2", "c"]);
  });

  it("izin isteğinde gönderme kapalı", () => {
    expect(composerState(null)).toBe("none");
    expect(composerState(ag({ state: "permission" }))).toBe("permission");
    expect(composerState(ag({ state: "tool" }))).toBe("busy");
    expect(composerState(ag({ state: "your_turn" }))).toBe("ready");
  });
});
