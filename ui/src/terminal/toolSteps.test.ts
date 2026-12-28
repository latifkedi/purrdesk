// Araç adımları: dosya farkı, Codex yaması, çıktı durumu, grup anlatımı.
import { describe, expect, it } from "vitest";
import { commandText, editsOf, editView, groupText, lineDiff, outputState, outputText, patchEdits, stepName } from "./toolSteps";

const marks = (rows: { kind: string; text: string }[]) => rows.map((r) => `${{ ctx: " ", add: "+", del: "-", gap: "~" }[r.kind]}${r.text}`);

describe("lineDiff", () => {
  it("yalnız değişen satırları işaretler, uzak değişmeyenleri katlar", () => {
    const old = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l"].join("\n");
    expect(marks(lineDiff(old, old.replace("b", "B").replace("l", "L")))).toEqual([" a", "-b", "+B", " c", " d", " e", "~", " i", " j", " k", "-l", "+L"]);
  });
  it("boş metinden yazma hep ekleme, boşa silme hep silme", () => {
    expect(marks(lineDiff("", "x\ny\n"))).toEqual(["+x", "+y"]);
    expect(marks(lineDiff("x", ""))).toEqual(["-x"]);
  });
  it("çok büyük değişiklikte donmaz", () => {
    const big = (p: string) => Array.from({ length: 5000 }, (_, i) => `${p}${i}`).join("\n");
    const t0 = Date.now();
    expect(lineDiff(big("a"), big("b"))).toHaveLength(10_000);
    expect(Date.now() - t0).toBeLessThan(2000);
  });
});

describe("editsOf", () => {
  it("Edit, MultiEdit ve Write girdisini okur; başka araçta boş", () => {
    const e = editsOf("Edit", JSON.stringify({ file_path: "C:\\kod\\a.ts", old_string: "x", new_string: "y\nz" }))!;
    expect(editView(e[0])).toMatchObject({ path: "C:\\kod\\a.ts", mode: "edit", add: 2, del: 1 });
    expect(editsOf("MultiEdit", JSON.stringify({ file_path: "a", edits: [{ old_string: "1", new_string: "2" }, { old_string: "3", new_string: "4" }] }))![0].parts).toHaveLength(2);
    expect(editsOf("Write", JSON.stringify({ file_path: "b", content: "bir\niki" }))![0]).toMatchObject({ mode: "new" });
    expect(editsOf("Read", JSON.stringify({ file_path: "b" }))).toBeUndefined();
    expect(editsOf("Edit", "{bozuk")).toBeUndefined();
  });
  it("Codex apply_patch yamasını dosyalara ayırır", () => {
    const patch = "*** Begin Patch\n*** Update File: src/a.ts\n@@\n ortak\n-eski\n+yeni\n*** Add File: b.md\n+# not\n*** Delete File: c.txt\n*** End Patch";
    expect(patchEdits(patch).map((e) => [e.path, e.mode, e.parts.length])).toEqual([["src/a.ts", "edit", 1], ["b.md", "new", 1], ["c.txt", "delete", 0]]);
    expect(editsOf("apply_patch", patch)).toHaveLength(3);
    expect(editView(editsOf("shell", JSON.stringify({ command: ["apply_patch", patch] }))![0])).toMatchObject({ add: 1, del: 1 });
  });
});

it("Codex kabuk dizisi ve JSON çıktısı okunur hâle gelir", () => {
  expect(commandText(["bash", "-lc", "npm test"])).toBe("npm test");
  expect(commandText(["git", "status"])).toBe("git status");
  expect(outputText('{"output":"boom","metadata":{"exit_code":2}}')).toBe("Exit code 2\nboom");
  expect(outputText('{"output":"iyi","metadata":{"exit_code":0}}')).toBe("iyi");
  expect(outputText("<tool_use_error>File not found</tool_use_error>")).toBe("Error: File not found");
});

it("Codex'in düz metin başlığı atılır, çıkış kodu kalır", () => {
  expect(outputText("Exit code: 0\nWall time: 0.3 seconds\nOutput:\nOutput:\niyi")).toBe("Output:\niyi");
  expect(outputText("Exit code: 0\nWall time: 0 seconds\nTotal output lines: 900\nOutput:\nsatır")).toBe("satır");
  const bad = outputText("Chunk ID: a1b2\nWall time: 1.2000 seconds\nProcess exited with code 2\nOriginal token count: 9\nOutput:\nboom");
  expect(bad).toBe("Exit code 2\nboom");
  expect(outputState(bad)).toBe("error");
  expect(outputText("Chunk ID: a1b2\nWall time: 10.0 seconds\nProcess running with session ID 7\nOutput:\nhazır")).toBe("hazır");
  expect(outputText("Wall time: benim çıktım")).toBe("Wall time: benim çıktım");
  expect(outputState("exec command rejected by user")).toBe("denied");
  expect(outputState("patch rejected by user")).toBe("denied");
});

it("çıktı durumu yalnız ajanın kendi kalıplarından okunur", () => {
  expect(outputState(undefined)).toBe("none");
  expect(outputState("Exit code 1\nx")).toBe("error");
  expect(outputState("Exit code 0\nx")).toBe("ok");
  expect(outputState("0 errors, Error: yok")).toBe("ok");
  expect(outputState("The user doesn't want to proceed with this tool use.")).toBe("denied");
});

it("grup anlatımı türleri sayar; aynı dosyadaki iki değişiklik bir dosyadır", () => {
  const e = [{ path: "a", mode: "edit" as const, parts: [] }];
  expect(groupText([{ name: "Edit", edits: e }, { name: "Edit", edits: e }, { name: "Bash" }, { name: "Read" }, { name: "Read" }])).toMatch(/^1 (?:dosya değişti, 1 komut, 2 dosya okundu|file changed, 1 command, 2 files read)$/);
  expect(stepName("mcp__github__list_issues")).toBe("github · list_issues");
});
