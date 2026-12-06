import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { PANEL_VIEWS, panelView } from "../views/home/panelRegistry";
import { DAILY_BRIEF_PANEL, briefFromPanel, panelEntries, panelStale, upsertPanel } from "./dataPanels";
import type { DataPanel, Snapshot } from "./protocol.gen";
import { applyEvent, applySnapshot, emptyServerData } from "./store";

const NOW = Date.UTC(2026, 10, 17, 9, 0);
const panel = (over: Partial<DataPanel> = {}): DataPanel => ({
  name: "merhaba", title: "Merhaba", privacy: "E0", interval_s: 60, stale_after_s: 120,
  stale: false, generated_at: NOW - 10_000, last_error: null, last_error_at: null, problem: null,
  data: { mesaj: "Merhaba, Masa", sayac: 3 }, ...over,
});
const brief = {
  generated_at: "2026-11-17T09:00:00+00:00", expires_at: "2026-11-17T10:00:00+00:00", news: [],
  markets: ["a", "b", "c", "d"].map((k) => ({ key: k, label: k, value: 1, change_pct: 0, as_of: "x", stale: false })),
};

describe("F3-1 veri panelleri", () => {
  it("bayatlık: daemon bayrağı, veri yok ya da istemci saatine göre süre aşımı", () => {
    expect(panelStale(panel(), NOW)).toBe(false);
    expect(panelStale(panel({ stale: true }), NOW)).toBe(true);
    expect(panelStale(panel({ generated_at: null }), NOW)).toBe(true);
    expect(panelStale(panel(), NOW + 200_000)).toBe(true);
    expect(panelStale(panel({ stale: undefined }), NOW)).toBe(true);
  });

  it("snapshot ve panel.updated yalnız ilgili paneli değiştirir", () => {
    const snap = { projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {} } as unknown as Snapshot;
    let s = applySnapshot(emptyServerData(), snap);
    expect(s.panels).toEqual([]);
    s = applySnapshot(s, { ...snap, panels: [panel(), panel({ name: "iki" })] });
    s = applyEvent(s, "panel.updated", panel({ name: "iki", stale: true }));
    expect(s.panels.map((p) => [p.name, p.stale])).toEqual([["merhaba", false], ["iki", true]]);
    s = applyEvent(s, "panel.updated", panel({ name: "yeni" }));
    expect(s.panels).toHaveLength(3);
    expect(upsertPanel([], panel())).toHaveLength(1);
  });

  it("Günlük Bakış paneli olayı eski kartı tazeler; şekli tutmazsa dokunmaz", () => {
    const ok = panel({ name: DAILY_BRIEF_PANEL, data: brief });
    expect(briefFromPanel(ok)?.markets).toHaveLength(4);
    expect(briefFromPanel(panel({ name: DAILY_BRIEF_PANEL, stale: true, data: brief }))?.stale).toBe(true);
    expect(briefFromPanel(panel({ name: DAILY_BRIEF_PANEL, data: { ...brief, markets: [] } }))).toBeNull();
    expect(briefFromPanel(panel({ name: DAILY_BRIEF_PANEL, data: { ...brief, news: [{ title: 1 }] } }))).toBeNull();
    expect(briefFromPanel(panel({ data: brief }))).toBeNull(); // başka panel
    const s = applyEvent(emptyServerData(), "panel.updated", ok);
    expect(s.dailyBrief?.generated_at).toBe(brief.generated_at);
    const kept = applyEvent(s, "panel.updated", panel({ name: DAILY_BRIEF_PANEL, data: "bozuk" }));
    expect(kept.dailyBrief?.generated_at).toBe(brief.generated_at);
  });

  it("genel görünüm satırları kısa ve metin", () => {
    expect(panelEntries({ a: "x".repeat(500), b: 1234.5, c: [1, 2], d: { e: 1 }, f: null, g: true })).toEqual([
      ["a", `${"x".repeat(159)}…`], ["b", "1.234,5"], ["c", "2 öğe"], ["d", "1 alan"], ["f", "—"], ["g", "evet"],
    ]);
    expect(panelEntries([1, 2])).toEqual([]);
    expect(panelEntries(Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`k${i}`, i])))).toHaveLength(8);
  });

  it("kayıt: Günlük Bakış ayrı kartta, kayıtsız panel genel görünüme düşer", () => {
    expect(panelView(DAILY_BRIEF_PANEL)).toBeNull();
    expect(panelView("merhaba")).toBeUndefined();
    expect(panelView("constructor")).toBeUndefined(); // prototip anahtarı kayıt sayılmaz
    expect(Object.keys(PANEL_VIEWS)).toContain(DAILY_BRIEF_PANEL);
  });

  it("DataPanels.tsx HTML basmaz", () => {
    const code = readFileSync(new URL("../views/home/DataPanels.tsx", import.meta.url), "utf8");
    expect(code).not.toMatch(/dangerouslySetInnerHTML|innerHTML/);
  });
});
