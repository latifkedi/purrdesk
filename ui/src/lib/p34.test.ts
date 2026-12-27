import { describe, expect, it } from "vitest";
import type { LaunchTemplate, WorktreeInfo } from "./protocol.gen";
import { refreshKey, removedText, removeHint, templatesFor, wtFlags, wtMeta, wtTitle } from "./worktrees";

const NOW = 1_794_380_400_000;
const wt = (over: Partial<WorktreeInfo> = {}): WorktreeInfo => ({
  id: "a1", path: "C:\\code\\masa\\.claude\\worktrees\\p34", branch: "paket/p34-worktree", detached: false, is_main: false,
  missing: false, prunable: false, locked: false, changed: 0, merged: true, terminals: [], removable: true,
  commit: { hash: "3fed2d6", subject: "P30 denetim", ts: NOW - 5 * 60_000 }, ...over,
});

describe("P34 worktree satırı", () => {
  it("başlık: dal, ayrık HEAD (kısa commit ile)", () => {
    expect(wtTitle(wt())).toBe("paket/p34-worktree");
    expect(wtTitle(wt({ branch: null, detached: true }))).toBe("ayrık HEAD (3fed2d6)");
    expect(wtTitle(wt({ branch: null, detached: true, commit: null }))).toBe("ayrık HEAD");
  });

  it("meta: değişen sayısı, son commit, zaman; eksik klasör tek satır", () => {
    expect(wtMeta(wt(), NOW)).toEqual(["temiz", "3fed2d6 P30 denetim", "5 dk önce"]);
    expect(wtMeta(wt({ changed: 3 }), NOW)[0]).toBe("3 değişen");
    expect(wtMeta(wt({ changed: null }), NOW)[0]).toBe("durum okunamadı");
    expect(wtMeta(wt({ missing: true, changed: null }), NOW)).toEqual(["klasör diskte yok"]);
    const long = wtMeta(wt({ commit: { hash: "abc1234", subject: "x".repeat(80), ts: NOW } }), NOW)[1];
    expect(long.length).toBeLessThan(60);
    expect(long.endsWith("…")).toBe(true);
  });

  it("rozetler: ana klasör birleşme göstermez; kilit, birleşme, terminal", () => {
    const ids = (w: WorktreeInfo) => wtFlags(w).map((f) => f.id);
    expect(ids(wt({ is_main: true }))).toEqual(["main"]);
    expect(ids(wt())).toEqual(["merged"]);
    expect(ids(wt({ merged: false, locked: true, terminals: ["t1", "t2"] }))).toEqual(["locked", "unmerged", "term"]);
    expect(ids(wt({ merged: null }))).toEqual([]);
    expect(ids(wt({ prunable: true, missing: true }))).toEqual(["prunable", "merged"]);
  });

  it("Sil ipucu: silinebilirse açıklama, değilse daemon'un nedeni", () => {
    expect(removeHint(wt())).toContain("silinebilir");
    expect(removeHint(wt({ removable: false, blocked_reason: "Değişiklik var (2)" }))).toBe("Değişiklik var (2)");
    expect(removeHint(wt({ removable: false, blocked_reason: null }))).toBe("Silinemez");
    expect(removedText({ removed: true, branch_deleted: true, message: "Worktree ve dal silindi" })).toBe("Worktree ve dal silindi");
    expect(removedText({ removed: true, branch_deleted: false, message: "Worktree silindi; dal silinemedi (error: x)" })).toContain("(error: x)");
    const kalan = "; klasörün tamamı silinemedi (bir program kullanıyor), kalanı elle silinebilir: C:\\kod\\w";
    const metin = removedText({ removed: true, branch_deleted: true, message: `Worktree ve dal silindi${kalan}` });
    expect(metin).toMatch(/^Worktree ve dal silindi\. .*: C:\\kod\\w$/);
    expect(removedText({ removed: true, branch_deleted: false, message: `Worktree silindi; dal silinemedi (error: x)${kalan}` })).toMatch(/\(error: x\)\. .*: C:\\kod\\w$/);
  });

  it("yenileme anahtarı git ve terminal imzasından oluşur", () => {
    expect(refreshKey("a", "b")).not.toBe(refreshKey("a", "c"));
  });
});

describe("P34 şablon süzgeci", () => {
  const items: LaunchTemplate[] = [
    { id: "sef-ac", label: "Bu projede şef aç", profile: "claude-ilk", where: "project", builtin: true },
    { id: "u-1", label: "Şef klasörü", profile: "claude", where: "chief" },
  ];
  it("proje hedefinde proje şablonları, şef hedefinde şef şablonları", () => {
    expect(templatesFor(items, { kind: "project", projectId: "masa" }).map((t) => t.id)).toEqual(["sef-ac"]);
    expect(templatesFor(items, { kind: "chief" }).map((t) => t.id)).toEqual(["u-1"]);
    expect(templatesFor([], { kind: "chief" })).toEqual([]);
  });
});
