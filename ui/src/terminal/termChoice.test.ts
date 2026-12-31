// Terminaldeki izin sorusunun okunması: seçenekler olduğu gibi, eksik ya da kuşkulu ekranda null.
import { describe, expect, it } from "vitest";
import { asksOnScreen, dialogOnScreen, readTermChoice, sameEdit } from "./termChoice";

const rule = "─".repeat(60);
const bash = (cmd: string, mark = 1) => [
  "● Testleri çalıştırıyorum.", "", rule, " Bash command", "", `   ${cmd}`, "   Run the tests", "",
  " Do you want to proceed?",
  ` ${mark === 1 ? "❯" : " "} 1. Yes`,
  ` ${mark === 2 ? "❯" : " "} 2. Yes, and don't ask again for npm run test commands in`,
  "      C:\\kod\\proje-alfa",
  ` ${mark === 3 ? "❯" : " "} 3. No, and tell Claude what to do differently (esc)`,
  "", " Esc to cancel · Tab to amend", "",
];

describe("readTermChoice", () => {
  it("Claude Code izin kutusu: soru, sarılan seçenek, işaret ve komut", () => {
    expect(readTermChoice(bash("npm run test", 2))).toMatchObject({
      question: "Do you want to proceed?", selected: 1,
      options: ["Yes", "Yes, and don't ask again for npm run test commands in C:\\kod\\proje-alfa", "No, and tell Claude what to do differently (esc)"],
      context: ["Bash command", "", "  npm run test", "  Run the tests"],
    });
  });
  it("aynı soru başka komut içinse anahtar değişir; yalnız işaret değişince değişmez", () => {
    expect(readTermChoice(bash("rm -rf x"))!.key).not.toBe(readTermChoice(bash("npm run test"))!.key);
    expect(readTermChoice(bash("npm run test", 3))!.key).toBe(readTermChoice(bash("npm run test"))!.key);
  });
  it("eski çerçeveli kutu ve Codex düzeni", () => {
    const boxed = ["╭──────────────────────────╮", "│ Edit file                │", "│ Do you want to make this edit to a.ts? │", "│ ❯ 1. Yes                 │", "│   2. No (esc)            │", "╰──────────────────────────╯"];
    expect(readTermChoice(boxed)).toMatchObject({ question: "Do you want to make this edit to a.ts?", options: ["Yes", "No (esc)"], selected: 0, context: ["Edit file"] });
    const codex = ["", "  Would you like to run the following command?", "", "  $ git push", "", "› 1. Yes, proceed (y)", "  2. Yes, and don't ask again for this command (p)", "  3. No, and tell Codex what to do differently (esc)", "", "  Press enter to confirm or esc to cancel"];
    const c = readTermChoice(codex)!;
    expect(c).toMatchObject({ question: "Would you like to run the following command?", selected: 0, context: ["$ git push"] });
    expect(c.options).toHaveLength(3);
    expect(readTermChoice(codex.map((l) => l.replace("git push", "git pull")))!.key).not.toBe(c.key);
    // Üstte dönen süre sayacı kutusuz düzende kartı yenileyip durmaz.
    expect(readTermChoice(["• Working (12s)", ...codex])!.key).toBe(readTermChoice(["• Working (13s)", ...codex])!.key);
  });
  it("kuşkulu ekranda yanıt terminale kalır", () => {
    const ok = bash("npm run test");
    expect(readTermChoice([])).toBeNull();
    expect(readTermChoice(ok.map((l) => l.replace("❯", " ")))).toBeNull();                 // işaret yok
    expect(readTermChoice(ok.filter((l) => !l.includes("1. Yes")))).toBeNull();            // baştaki seçenek görünmüyor
    expect(readTermChoice(ok.map((l) => l.replace("proceed?", "proceed")))).toBeNull();    // soru yok
    expect(readTermChoice([...ok, "a", "b", "c", "d", "e", "f"])).toBeNull();              // liste ekranda yukarıda kalmış
    expect(readTermChoice(ok.map((l) => l.replace("1. Yes", "1. [ ] Yes")))).toBeNull();   // çoklu seçim
    expect(readTermChoice(["Hangisi?", "1. bir", "2. iki"])).toBeNull();                   // ajan metnindeki düz liste
  });

  it("fark yalnız terminalde sorulan değişiklikse gösterilir", () => {
    const ask = (body: string[], top = true) => readTermChoice([...(top ? ["─".repeat(60), " Edit file", " src/App.tsx"] : []), ...body,
      " Do you want to make this edit to App.tsx?", " ❯ 1. Yes", "   2. No (esc)"])!;
    const first = [" 12 -  const a = 1;", " 12 +  const a = 2;"];
    expect(sameEdit(ask(first), "src/App.tsx", ["const a = 1;", "  const a = 2;"])).toBe(true);
    expect(sameEdit(ask(first), "src/App.tsx", ["  const b = 1;", "  const b = 2;"])).toBe(false);   // aynı dosya, başka değişiklik
    expect(sameEdit(ask(first), "src/Baska.tsx", ["  const a = 1;", "  const a = 2;"])).toBe(false);
    // Kutunun başı ekrana sığmıyor: görünen son satırlar tutmalı.
    const long = Array.from({ length: 9 }, (_, i) => `satir ${i}`);
    expect(sameEdit(ask(long.slice(3).map((l, i) => ` ${i} + ${l}`), false), "src/App.tsx", long)).toBe(true);
    expect(sameEdit(ask(long.slice(3).map((l, i) => ` ${i} + ${l}`), false), "src/App.tsx", [...long, "son"])).toBe(false);
    expect(sameEdit(ask(first), "src/App.tsx", [])).toBe(false);
  });
});

// Claude Code 2.1.358'in gerçek açılış sorusu: numarasız, "No, exit" işaretli gelir.
describe("numarasız seçim kutusu", () => {
  const trust = (at: 0 | 1) => ["─".repeat(80), " Trust this folder?", "", " C:\\kod\\alfa", "",
    " Files here can run code without asking. Learn more: https://code.claude.com/docs/en/permissions", "",
    at ? "   No, exit" : " ❯ No, exit", at ? " ❯ Yes, I trust this folder" : "   Yes, I trust this folder", "", " enter to confirm · esc to cancel"];

  it("soru, seçenekler ve klasör okunur; işaret değişince anahtar aynı kalır", () => {
    const c = readTermChoice(trust(0))!;
    expect(c).toMatchObject({ question: "Trust this folder?", options: ["No, exit", "Yes, I trust this folder"], selected: 0 });
    expect(c.context!.join("\n")).toContain("C:\\kod\\alfa");
    expect(readTermChoice(trust(1))).toMatchObject({ selected: 1, key: c.key });
    expect(asksOnScreen(trust(0))).toBe(true);
  });

  it("kapanmış kutu, işaretsiz liste ve çoklu seçim yanıtlanmaz", () => {
    expect(readTermChoice([...trust(0), "", "Claude Code didn't start because this folder isn't trusted."])).toBeNull();
    expect(readTermChoice(trust(0).map((l) => l.replace("❯", " ")))).toBeNull();
    expect(readTermChoice(trust(0).map((l) => l.replace("Yes,", "[ ] Yes,")))).toBeNull();
  });

  it("açık pencere alt satırından tanınır; çalışan tur, boş kutu ve konuşmadaki sözler pencere değildir", () => {
    expect(dialogOnScreen(["  Select model", "  ❯ 1. Default", "  ↑/↓ to navigate · s to use this session only · enter to save · esc to cancel"])).toBe(true);
    expect(dialogOnScreen(["  Settings  Status", "  ↓ to navigate · ↑ to switch tabs · esc to go back"])).toBe(true);
    expect(dialogOnScreen(["✻ Working… (12s · esc to interrupt)", "", "❯ ", "  ⏸ manual mode on"])).toBe(false);
    expect(dialogOnScreen(["● Press esc to cancel the dialog.", "", "❯ ", "  ⏸ manual mode on"])).toBe(false);
  });

  it("sorusu okunamayan kutu da soru sayılır, sıradan ekran sayılmaz", () => {
    expect(asksOnScreen(["WARNING: Bypass Permissions mode", "", " ❯ No, exit", "   Yes, I accept", "", " enter to confirm · esc to cancel"])).toBe(true);
    expect(asksOnScreen(["● press enter to confirm the form", "", "❯ ", "  ? for shortcuts", "  ← for agents"])).toBe(false);
  });
});
