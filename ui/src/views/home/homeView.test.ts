// v0.3 tasarım denetim regresyon testleri: Ana sayfa B düzeni, halka göstergesi, Ayarlar sekmeleri, taşma ve hareket.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";
import { parseSettingsTab, Settings } from "../settings/Settings";
import { UsageRing } from "./HomeHero";
import { activityText, homeCounts, liveSentence, ringValue, todayTimeline } from "./homeView";

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

describe("v0.3 Home B yardımcıları ve UsageRing", () => {
  it("ringValue null/NaN/sınır değerlerini güvenle işler", () => {
    expect(ringValue(null)).toEqual({ frac: null, level: "none" });
    expect(ringValue(undefined)).toEqual({ frac: null, level: "none" });
    expect(ringValue(Number.NaN)).toEqual({ frac: null, level: "none" });
    expect(ringValue(Number.POSITIVE_INFINITY)).toEqual({ frac: null, level: "none" });
    expect(ringValue(-10)).toEqual({ frac: 0, level: "low" });
    expect(ringValue(0)).toEqual({ frac: 0, level: "low" });
    expect(ringValue(70)).toEqual({ frac: 0.7, level: "mid" });
    expect(ringValue(95)).toEqual({ frac: 0.95, level: "high" });
    expect(ringValue(140)).toEqual({ frac: 1, level: "high" });
  });

  it("UsageRing boş limit ve %0 kullanımda çökmez, %0 iken halka yayı çizmez, pozitifte çizer", () => {
    syncStore({ accounts: [], selectedAccounts: {}, limit: null });
    const emptyHtml = renderToStaticMarkup(createElement(UsageRing));
    expect(emptyHtml).toContain("Ölçüm yok");
    expect(emptyHtml).not.toContain("ring-arc");

    syncStore({
      accounts: [],
      selectedAccounts: {},
      limit: { five_hour_pct: 0, weekly_pct: 0, measured_at: Math.floor(Date.now() / 1000), stale: false },
    });
    const zeroHtml = renderToStaticMarkup(createElement(UsageRing));
    expect(zeroHtml).toContain("%0");
    expect(zeroHtml).not.toContain("ring-arc");

    syncStore({
      accounts: [],
      selectedAccounts: {},
      limit: { five_hour_pct: 45, weekly_pct: 75, measured_at: Math.floor(Date.now() / 1000), stale: false },
    });
    const activeHtml = renderToStaticMarkup(createElement(UsageRing));
    expect(activeHtml).toContain("%45");
    expect(activeHtml).toContain("ring-arc ring-five");
    expect(activeHtml).toContain('data-level="mid"');
  });

  it("liveSentence, homeCounts ve todayTimeline boş/karma girdide tutarlıdır", () => {
    expect(liveSentence({ waiting: 0, working: 0 })).toContain("Purrdesk sakin");
    expect(liveSentence({ waiting: 1, working: 2 })).toBe("Bir ajan seni bekliyor, iki ajan işinde");
    expect(liveSentence({ waiting: 0, working: 12 })).toBe("12 ajan çalışıyor, sıra sende değil");
    expect(homeCounts([], [])).toEqual({ waiting: 0, working: 0 });
    expect(activityText({ kind: "permission.request", detail: { tool_name: "Bash" } })).toContain("izin istiyor");
    const now = Date.now();
    expect(todayTimeline([{ id: "e1", ts: now - 1000, kind: "session.start", session_id: "s1", project_id: "p1", terminal_id: null, detail: {} }], now)).toHaveLength(1);
  });
});

describe("v0.3 Ayarlar sekmeleri ve CSS taşma/hareket korumaları", () => {
  it("parseSettingsTab bilinmeyen değerleri genel sekmesine düşürür", () => {
    for (const id of ["genel", "gorunum", "hesaplar", "kasa", "gelismis"] as const) expect(parseSettingsTab(id)).toBe(id);
    for (const bad of ["", "bilinmeyen", null, undefined, 42, "haber"]) expect(parseSettingsTab(bad)).toBe("genel");
  });

  it("Settings history.state'i korur ve popstate/hashchange dinler; her sekme çökmeden çizilir", () => {
    const src = readFileSync(new URL("../settings/Settings.tsx", import.meta.url), "utf8");
    expect(src).toMatch(/replaceState\(window\.history\.state,\s*""/);
    expect(src).toContain('addEventListener("popstate"');
    expect(src).toContain('addEventListener("hashchange"');
    for (const tab of ["genel", "gorunum", "hesaplar", "kasa", "gelismis"] as const) {
      const html = renderToStaticMarkup(createElement(Settings, { tab }));
      expect(html).toContain('role="tabpanel"');
    }
  });

  it("home.css ve layout.css: kontrol merkezi ızgarası, proje sütunları hizalı, reduced-motion halkayı durdurur", () => {
    const homeCss = readFileSync(new URL("./home.css", import.meta.url), "utf8");
    // Ajanlar, Projeler ve Açık görevler: eşit en (minmax(0, 1fr)) ve eşit boy (stretch) kartlar.
    const kontrast = readFileSync(new URL("../../design/kontrast.css", import.meta.url), "utf8");
    expect(kontrast).toMatch(/\.home-cards\s*\{[^}]*grid-auto-columns: minmax\(0, 1fr\);[^}]*align-items: stretch;/);
    expect(homeCss).toMatch(/\.needs-you-main\s*\{[^}]*grid-template-columns:/);
    expect(homeCss).toMatch(/\.home-pad\s+\.proj-row-chevron\s*\{\s*grid-column:\s*6;/);
    expect(homeCss).toMatch(/@media \(prefers-reduced-motion: reduce\)\s*\{\s*\.ring-arc\s*\{\s*animation:\s*none;/);
    const layoutCss = readFileSync(new URL("../../design/layout.css", import.meta.url), "utf8");
    expect(layoutCss).toMatch(/@media \(max-width: 980px\)\s*\{\s*\.side-collapse\s*\{\s*display:\s*none;/);
  });
});
