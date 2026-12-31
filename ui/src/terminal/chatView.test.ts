// Deneysel sohbet görünümü: ajan eşleme, arşiv kimliği, baloncuk dönüşümü ve gönderme durumu.
import { describe, expect, it } from "vitest";
import type { Agent, SohbetMessage } from "../lib/protocol.gen";
import { latestTodos, trimCount, agentForTerminal, archiveIdFor, chatViewEnabled, composerState, keepItems, mergeByIdx, stillWaiting, toChatItems } from "./chatView";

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
    expect(tools.calls).toEqual([{ name: "Bash", summary: "ls -la", output: "a.txt" }, { name: "Read", summary: "x" }]);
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
    expect(composerState(ag({ state: "ended" }))).toBe("ended");
    expect(composerState(ag({ state: "interrupted" }))).toBe("ended");
  });
});

describe("yeniden çizim ve bekleyen istem", () => {
  const rows = [msg({ idx: 0, role: "user", text: "a" }), msg({ idx: 1, kind: "tool_call", tool_name: "Bash", tool_input_json: "{}" }), msg({ idx: 3, text: "b" })];
  it("değişmeyen öğe aynı nesne kalır, çıktısı gelen adım yenilenir", () => {
    const first = keepItems([], toChatItems(rows));
    expect(keepItems(first, toChatItems(rows))).toBe(first);
    const next = keepItems(first, toChatItems([rows[0], rows[1], msg({ idx: 2, kind: "tool_result", tool_output_text: "tamam" }), rows[2], msg({ idx: 4, text: "c" })]));
    expect(next.map((x, i) => x === first[i])).toEqual([true, false, true, false]);
  });
  it("aynı metin iki kez gönderildiyse her biri ayrı satırla eşleşir; önceki satırlar sayılmaz", () => {
    const sent = [{ text: "x", sid: "s", after: 5, at: 1 }, { text: "x", sid: "s", after: 5, at: 2 }];
    const user = (idx: number) => ({ kind: "user" as const, idx, text: "x" });
    expect(stillWaiting(sent, [user(3)])).toHaveLength(2);
    expect(stillWaiting(sent, [user(3), user(6)])).toEqual([sent[1]]);
    expect(stillWaiting(sent, [user(6), user(8)])).toEqual([]);
  });
});

it("çok uzayan oturumda eski satırlar bir istemin başından düşer", () => {
  const rows = (n: number) => Array.from({ length: n }, (_, i) => ({ idx: i + 40, role: i % 7 ? "assistant" : "user", kind: "text", text: "x" })) as SohbetMessage[];
  expect(trimCount(rows(1500))).toBe(0);
  const many = rows(1501);
  const cut = trimCount(many);
  expect(many[cut].role).toBe("user");
  expect(many.length - cut).toBeGreaterThanOrEqual(800);
  expect(many.length - cut).toBeLessThan(808);
  expect(trimCount(Array.from({ length: 2000 }, (_, i) => ({ idx: i, role: "assistant", kind: "text", text: "x" })) as SohbetMessage[])).toBe(1200);
});

describe("/rewind", () => {
  const u = (idx: number, text: string) => msg({ idx, role: "user", text });
  const back = (idx: number, to: number) => msg({ idx, role: "system", tool_name: "rewind", text: String(to) });

  it("geri alınan mesajlar sohbette kalmaz; art arda geri sarmada ilk dönülen yer geçerlidir", () => {
    const rows = [u(0, "bir"), msg({ idx: 1, text: "yanıt 1" }), u(2, "iki"), msg({ idx: 3, text: "yanıt 2" }), back(4, 2), u(5, "üç"), msg({ idx: 6, text: "yanıt 3" })];
    const texts = (r: SohbetMessage[]) => toChatItems(r).map((x) => ("text" in x ? x.text : x.kind));
    expect(texts(rows)).toEqual(["bir", "yanıt 1", "üç", "yanıt 3"]);
    expect(texts([...rows, back(7, 0), u(8, "baştan")])).toEqual(["baştan"]);
    expect(texts(rows.slice(3))).toEqual(["üç", "yanıt 3"]); // eskisi yüklenmemiş sayfa
  });

  it("geri alınan turun yapılacaklar listesi de kalkar", () => {
    const todo = msg({ idx: 1, kind: "tool_call", tool_name: "TodoWrite", tool_input_json: JSON.stringify({ todos: [{ content: "eski iş", status: "pending" }] }) });
    expect(latestTodos([u(0, "bir"), todo])).toHaveLength(1);
    expect(latestTodos([u(0, "bir"), todo, back(2, 0), u(3, "iki")])).toBeNull();
  });
});
