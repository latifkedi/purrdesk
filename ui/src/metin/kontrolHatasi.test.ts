import { describe, expect, it } from "vitest";
import { controlErrorText } from "./daemon";

describe("kodlu daemon hataları TR/EN", () => {
  const kodlar: [string, Record<string, string> | null][] = [
    ["worktree_creating", null], ["worktree_busy", null], ["worktree_check_running", null], ["worktree_check_empty", null],
    ["worktree_remove_blocked", { why: "Kilitli: x" }], ["worktree_locked", null], ["worktree_missing", null],
    ["project_missing", null], ["project_outside_code_root", null], ["git_unreadable", null],
    ["worktree_remove_failed", { why: "git zaman aşımı" }], ["worktree_prune_failed", { why: "kayıtlar bu sırada değişti, temizlik yapılmadı" }],
  ];

  it("bilinen her kodun iki dilde metni var; parametreler yerine oturur", () => {
    for (const [kod, params] of kodlar) {
      const tr = controlErrorText(kod, params, "yedek", "tr");
      const en = controlErrorText(kod, params, "yedek", "en");
      expect(tr).not.toBe("yedek");
      expect(en).not.toBe("yedek");
      expect(en).not.toBe(tr);
      expect(en).not.toMatch(/Kilitli|tekrar|siliniyor/);
    }
  });

  it("bilinmeyen kodda ve kodsuz hatada daemon metni kalır", () => {
    expect(controlErrorText("yeni_kod", null, "Ham ileti", "en")).toBe("Ham ileti");
    expect(controlErrorText(null, null, "Ham ileti", "en")).toBe("Ham ileti");
  });
});
