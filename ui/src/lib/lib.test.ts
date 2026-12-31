import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetLangCache } from "./dil";
import { ago, formatPct } from "./format";
import { fuzzyFilter, fuzzyScore } from "./fuzzy";
import type { Snapshot } from "./protocol.gen";
import { eventCombo, resolveShortcut, SHORTCUTS } from "./shortcuts";
import { backoffDelay, isSnapshot } from "./socket";
import { applyEvent, applySnapshot, emptyServerData, nextAttention } from "./store";

const fixture = <T>(name: string): T =>
  JSON.parse(readFileSync(new URL(`../../../protocol/fixtures/valid/${name}.json`, import.meta.url), "utf8"));

describe("backoffDelay", () => {
  it("0,5 sn'den 5 sn'ye artar ve orada durur", () => {
    expect([0, 1, 2, 3, 4, 5, 20].map(backoffDelay)).toEqual([500, 1000, 2000, 4000, 5000, 5000, 5000]);
  });
});

describe("fuzzy", () => {
  it("Türkçe karakterleri katlar", () => {
    expect(fuzzyScore("yonetim", "Yönetim")).not.toBeNull();
    expect(fuzzyScore("sef", "Şefler")).not.toBeNull();
  });
  it("sırasız harfi eşleştirmez", () => {
    expect(fuzzyScore("xz", "Masa")).toBeNull();
  });
  it("ardışık ve sözcük başı eşleşmeyi öne alır", () => {
    const out = fuzzyFilter(["Proje Alfa", "Proje Beta", "Masa"], "mas", (x) => x);
    expect(out[0]).toBe("Masa");
  });
  it("boş sorguda sırayı korur", () => {
    expect(fuzzyFilter(["b", "a"], " ", (x) => x)).toEqual(["b", "a"]);
  });
});

describe("shortcuts", () => {
  it("varsayılan kısayol kimliklerini ve birleşimlerini benzersiz tutar", () => {
    const ids = SHORTCUTS.map(({ id }) => id);
    const combos = SHORTCUTS.flatMap(({ combo, also }) => (also ? [combo, also] : [combo]));
    expect(new Set(ids).size).toBe(ids.length);
    expect(new Set(combos).size).toBe(combos.length);
  });
  it("Ctrl+Shift+T birleşimini çözer", () => {
    const combo = eventCombo({ ctrlKey: true, shiftKey: true, altKey: false, metaKey: false, key: "t" });
    expect(resolveShortcut(combo!)).toEqual({ id: "terminal.new" });
  });
  it("Ctrl+3 projeye gider", () => {
    expect(resolveShortcut("Ctrl+3")).toEqual({ id: "project", arg: 3 });
  });
  it("Ctrl'suz tuşu yok sayar", () => {
    expect(eventCombo({ ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, key: "k" })).toBeNull();
  });
});

describe("formatPct", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    resetLangCache();
  });

  it.each([
    ["tr-TR", ["?", "?", "%0", "%42", "%12,5", "%12,4"]],
    ["en-GB", ["?", "?", "0%", "42%", "12.5%", "12.4%"]],
  ] as const)("formats percentages for %s", (language, expected) => {
    vi.stubGlobal("navigator", { language });
    resetLangCache();
    expect([null, undefined, 0, 42, 12.5, 12.36].map(formatPct)).toEqual(expected);
  });
});

describe("ago", () => {
  it.each([
    [-1, "şimdi"],
    [4, "şimdi"],
    [5, "5 sn"],
    [59, "59 sn"],
    [60, "1 dk"],
    [3599, "59 dk"],
    [3600, "1 sa"],
    [86399, "23 sa"],
    [86400, "1 g"],
  ] as const)("formats an age of %i seconds", (seconds, expected) => {
    const now = 1_000_000_000;
    expect(ago(now - seconds * 1000, now)).toBe(expected);
  });

  it("kısa Türkçe süre üretir", () => {
    const now = 1_000_000_000;
    expect([2, 42, 180, 7300, 90000].map((s) => ago(now - s * 1000, now))).toEqual(["şimdi", "42 sn", "3 dk", "2 sa", "1 g"]);
  });
});

describe("store", () => {
  const snap = fixture<{ data: Snapshot }>("response.snapshot").data;
  const base = applySnapshot(emptyServerData(), snap);

  it("snapshot depoyu doldurur", () => {
    expect(base.loaded).toBe(true);
    expect(base.projects.length).toBe(snap.projects.length);
  });
  it("terminal.exited durumu ve çıkış kodunu günceller", () => {
    const next = applyEvent(base, "terminal.exited", { id: "t1", exit_code: 3 });
    expect(next.terminals.find((t) => t.id === "t1")).toMatchObject({ status: "exited", exit_code: 3 });
  });
  it("attention.changed listeyi değiştirir", () => {
    const ev = fixture<{ data: { items: Snapshot["attention"] } }>("event.attention.changed");
    expect(applyEvent(base, "attention.changed", ev.data).attention).toHaveLength(ev.data.items.length);
  });
  it("project.updated hem listeyi hem ayrıntıyı günceller", () => {
    const ev = fixture<{ data: Parameters<typeof applyEvent<"project.updated">>[2] }>("event.project.updated");
    const next = applyEvent(base, "project.updated", ev.data);
    expect(next.details[ev.data.project.id]).toBeDefined();
    expect(next.projects.filter((p) => p.id === ev.data.project.id)).toHaveLength(1);
  });
  it("etkinlik listesi sınırlıdır", () => {
    const item = fixture<{ data: Parameters<typeof applyEvent<"activity.appended">>[2] }>("event.activity.appended").data;
    let s = base;
    for (let i = 0; i < 150; i++) s = applyEvent(s, "activity.appended", { ...item, id: `${item.id}-${i}` });
    expect(s.activity).toHaveLength(100);
    // Aynı kimlikli tekrar olay yeni dizi üretmez.
    expect(applyEvent(s, "activity.appended", s.activity[0])).toBe(s);
  });
  it("nextAttention izin > hata > sıra sende sırasıyla döner", () => {
    const items = [
      { session_id: "b", state: "your_turn" as const, since: 10, project_id: "p1" },
      { session_id: "a", state: "permission" as const, since: 20, project_id: "p2" },
    ];
    expect(nextAttention(items, null)?.session_id).toBe("a");
    expect(nextAttention(items, "p2")?.session_id).toBe("b");
    expect(nextAttention(items, "p1")?.session_id).toBe("a");
    // terminal sayfasında: aynı projedeki BAŞKA terminalin izin isteği atlanmaz
    expect(nextAttention(items, "p2", "baska-terminal")?.session_id).toBe("a");
    expect(nextAttention([], null)).toBeNull();
  });
});

describe("isSnapshot", () => {
  it("bozuk yükü reddeder, gerçek snapshot fixture'ını kabul eder", () => {
    expect(isSnapshot({ weird: 1 })).toBe(false);
    expect(isSnapshot(null)).toBe(false);
    expect(isSnapshot({ projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: [] })).toBe(false);
    expect(isSnapshot({ projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {} })).toBe(true);
  });
});
