import { describe, expect, it } from "vitest";
import { forgetTerminal, isSlashCommand, openChatPanes, readDraft, reducedScrollBehavior, resumeCommand, saveDraft, slashSuggestions } from "./chatView";

describe("sohbet görünümü yazma yardımcıları", () => {
  it("taslak terminal başına saklanır, boş taslak silinir", () => {
    saveDraft("t1", "yarım istem");
    saveDraft("t2", "başka");
    expect(readDraft("t1")).toBe("yarım istem");
    expect(readDraft("t2")).toBe("başka");
    saveDraft("t1", "");
    expect(readDraft("t1")).toBe("");
  });

  it("/ önerileri ajana göre, yalnız boşluksuz komut taslağında", () => {
    expect(slashSuggestions("claude", "/co").map((c) => c.cmd)).toEqual(["/compact", "/context", "/cost"]);
    expect(slashSuggestions("codex", "/n").map((c) => c.cmd)).toEqual(["/new"]);
    expect(slashSuggestions("claude", "/compact")).toEqual([]);
    expect(slashSuggestions("claude", "/compact şimdi")).toEqual([]);
    expect(slashSuggestions("claude", "merhaba")).toEqual([]);
    expect(slashSuggestions("claude", "/")).toHaveLength(10);
    const own = [
      { cmd: "/yayin-notu", scope: "project" as const, description: "Notları yaz", args: "[sürüm]" },
      { cmd: "/review", scope: "user" as const, description: "Benim incelemem" },
      { cmd: "/Şablon.v2", scope: "user" as const },
    ];
    expect(slashSuggestions("claude", "/re", own).map((c) => [c.cmd, c.tr])).toEqual([["/review", "Benim incelemem"]]);
    expect(slashSuggestions("claude", "/not", own)).toEqual([{ cmd: "/yayin-notu", tr: "Notları yaz", en: "Notları yaz", args: "[sürüm]" }]);
    expect(slashSuggestions("claude", "/yayin-notu", own)).toEqual([]);
    // Tam yazılmış komutta Enter yazılanı gönderir; benzer adlı öneri ("/pr-review") onun yerine geçmez.
    expect(isSlashCommand("claude", "/Yayin-notu", own)).toBe(true);
    expect(isSlashCommand("claude", "/compact")).toBe(true);
    expect(isSlashCommand("claude", "/yayin", own)).toBe(false);
    expect(slashSuggestions("claude", "/şab", own).map((c) => c.cmd)).toEqual(["/Şablon.v2"]);
    expect(slashSuggestions("claude", "/", own).slice(-3).map((c) => c.cmd)).toEqual(own.map((c) => c.cmd));
    expect(slashSuggestions("claude", "/ex")).toEqual([]);
  });
});

import { rememberPrompt, stepPromptHistory } from "./chatView";

describe("istem geçmişi", () => {
  it("↑ eskiye, ↓ yeniye gider; sonda taslağa döner; tekrarlar tekilleşir", () => {
    expect(stepPromptHistory("h1", -1, -1)).toBeNull();
    rememberPrompt("h1", "bir");
    rememberPrompt("h1", "iki");
    rememberPrompt("h1", "bir");
    const a = stepPromptHistory("h1", -1, -1);
    expect(a).toEqual({ pos: 1, text: "bir" });
    const b = stepPromptHistory("h1", a!.pos, -1);
    expect(b).toEqual({ pos: 0, text: "iki" });
    expect(stepPromptHistory("h1", 0, -1)).toBeNull();
    expect(stepPromptHistory("h1", 0, 1)).toEqual({ pos: 1, text: "bir" });
    expect(stepPromptHistory("h1", 1, 1)).toEqual({ pos: -1, text: "" });
    expect(stepPromptHistory("h1", -1, 1)).toBeNull();
  });

  it("terminal kapanınca o terminalin taslağı, istem geçmişi ve açık sohbet bölmesi silinir", () => {
    saveDraft("kapanacak", "yarım");
    rememberPrompt("kapanacak", "gönderilen");
    openChatPanes.add("kapanacak");
    forgetTerminal("kapanacak");
    expect(readDraft("kapanacak")).toBe("");
    expect(stepPromptHistory("kapanacak", -1, -1)).toBeNull();
    expect(openChatPanes.has("kapanacak")).toBe(false);
  });

  it("hareketi azalt açıkken sohbet kaydırması yumuşak değil anidir", () => {
    expect(reducedScrollBehavior(true)).toBe("auto");
    expect(reducedScrollBehavior(false)).toBe("smooth");
  });
});

import { cleanUserText } from "./chatView";

describe("kullanıcı mesajı temizliği", () => {
  it("komut etiketlerini komuta, hatırlatma ve boş çıktıyı yoka çevirir", () => {
    expect(cleanUserText("<command-message>compact</command-message>\n<command-name>/compact</command-name>\n<command-args></command-args>")).toBe("/compact");
    expect(cleanUserText('bak:\n<pasted_content id="8943">\nbir\niki\n</pasted_content id="8943">')).toBe("bak:\nbir\niki");
    expect(cleanUserText("<bash-input>npm test</bash-input>")).toBe("! npm test");
    expect(cleanUserText("<bash-stdout>tamam</bash-stdout><bash-stderr></bash-stderr>")).toBe("tamam");
    expect(cleanUserText("<command-name>/model</command-name><command-args>opus</command-args>")).toBe("/model opus");
    expect(cleanUserText("<local-command-stdout></local-command-stdout>")).toBe("");
    expect(cleanUserText("<local-command-stdout>Compacted</local-command-stdout>")).toBe("Compacted");
    expect(cleanUserText("selam <system-reminder>gizli</system-reminder>")).toBe("selam");
    expect(cleanUserText("düz metin")).toBe("düz metin");
  });
});

import { toChatItems } from "./chatView";

describe("kesilen tur", () => {
  it("[Request interrupted by user] baloncuk değil not olur", () => {
    const items = toChatItems([
      { idx: 1, role: "user", kind: "text", text: "yap" },
      { idx: 2, role: "user", kind: "text", text: "[Request interrupted by user for tool use]" },
    ] as never);
    expect(items.map((i) => i.kind)).toEqual(["user", "note"]);
  });
});

describe("araç özeti", () => {
  it("dosya yolunun son iki parçası, yapılacaklar sayısı, komutun ilk satırı", () => {
    const items = toChatItems([
      { idx: 1, role: "assistant", kind: "tool_call", tool_name: "Edit", tool_input_json: JSON.stringify({ file_path: "C:\\\\code\\\\masa\\\\ui\\\\src\\\\App.tsx" }) },
      { idx: 2, role: "assistant", kind: "tool_call", tool_name: "TodoWrite", tool_input_json: JSON.stringify({ todos: [{ status: "completed" }, { status: "pending" }] }) },
      { idx: 3, role: "assistant", kind: "tool_call", tool_name: "Bash", tool_input_json: JSON.stringify({ command: "npm test\necho x" }) },
    ] as never);
    const calls = items[0].kind === "tools" ? items[0].calls.map((c) => c.summary) : [];
    expect(calls).toEqual(["src/App.tsx", "1/2", "npm test"]);
  });
});

import { latestTodos } from "./chatView";
import { chatItemMatches } from "./chatView";

describe("ajan planı", () => {
  it("son TodoWrite ya da update_plan listesini okur", () => {
    const msgs = [
      { idx: 1, kind: "tool_call", tool_name: "TodoWrite", tool_input_json: JSON.stringify({ todos: [{ content: "eski", status: "pending" }] }) },
      { idx: 2, kind: "tool_call", tool_name: "update_plan", tool_input_json: JSON.stringify({ plan: [{ step: "a", status: "completed" }, { step: "b", status: "in_progress" }] }) },
      { idx: 3, kind: "text", role: "assistant", text: "tamam" },
    ] as never;
    expect(latestTodos(msgs)).toEqual([{ text: "a", status: "completed" }, { text: "b", status: "in_progress" }]);
    expect(latestTodos([] as never)).toBeNull();
  });
});

describe("chatItemMatches", () => {
  it("metinde ı/i ve büyük harf farkı gözetmeden bulur", () => {
    expect(chatItemMatches({ kind: "assistant", idx: 1, text: "Testleri ÇALIŞTIRDIM" }, "çalıştır")).toBe(true);
    expect(chatItemMatches({ kind: "user", idx: 2, text: "merhaba" }, "dünya")).toBe(false);
  });
  it("araç adı, özeti ve çıktısında arar; boş sorgu her şeyi gösterir", () => {
    const it = { kind: "tools" as const, idx: 3, calls: [{ name: "Bash", summary: "npm test", output: "2 failed" }] };
    expect(chatItemMatches(it, "failed")).toBe(true);
    expect(chatItemMatches(it, "bash")).toBe(true);
    expect(chatItemMatches(it, "  ")).toBe(true);
    expect(chatItemMatches({ kind: "note", idx: 4, note: "interrupted" }, "x")).toBe(false);
  });
});

import { chatToMarkdown } from "./chatView";
describe("chatToMarkdown", () => {
  it("konuşmayı ve araç özetlerini sırayla yazar, notları atlar", () => {
    const md = chatToMarkdown([
      { kind: "user", idx: 1, text: "testleri koş" },
      { kind: "tools", idx: 2, calls: [{ name: "Bash", summary: "npm test" }, { name: "Read", summary: "" }] },
      { kind: "note", idx: 3, note: "interrupted" },
      { kind: "assistant", idx: 4, text: "Hepsi geçti." },
    ], "Claude", "Sen");
    expect(md).toBe("**Sen:**\n\ntestleri koş\n\n- `Bash` npm test\n- `Read`\n\n**Claude:**\n\nHepsi geçti.\n");
    expect(chatToMarkdown([], "Claude", "Sen")).toBe("");
  });
});

describe("resumeCommand", () => {
  it("yalnız Claude/Codex ve UUID kimlikte komut verir", () => {
    const sid = "0199a111-2222-7333-8444-555555555555";
    expect(resumeCommand({ provider: "claude", session_id: sid })).toBe(`claude --resume ${sid}`);
    expect(resumeCommand({ provider: "codex", session_id: ` ${sid} ` })).toBe(`codex resume ${sid}`);
    expect(resumeCommand({ provider: "claude", session_id: `${sid}; rm -rf .` })).toBeNull();
    expect(resumeCommand({ provider: "opencode", session_id: sid })).toBeNull();
  });
});
