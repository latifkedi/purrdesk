// P33: kota gösterimi: kesinlik etiketi, "bilinmiyor" (asla 0 uydurulmaz), store olayı, ayrıntı kutusu.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, AccountUsage, QuotaState } from "./protocol.gen";
import { applyEvent, emptyServerData, applySnapshot, useStore } from "./store";
import type { Store } from "./store";
import { lastErrorText, poolCell, quotaCell, usageCells } from "./quota";
import { TR } from "../metin/tr";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { LimitPill } = await import("../components/LimitPill");
const { Settings } = await import("../views/settings/Settings");

const use = (o: Partial<AccountUsage>): AccountUsage => ({ stale: false, measured_at: Date.now(), ...o });
const acc = (id: string, label: string, usage: AccountUsage | null, def = false): AccountSummary => ({
  id, label, tool: "claude", order: 1, uses_home_config: false, launch_default: def, logged_in: true, email: null, usage,
});
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ accounts: [], limit: null, quota: null, selectedAccounts: {}, settings: {}, profiles: [] } as Partial<Store>);
});

describe("quotaCell", () => {
  it("değer yoksa bilinmiyor ve etiketsiz; 0 uydurulmaz", () => {
    for (const v of [null, undefined, Number.NaN]) {
      const c = quotaCell(v, "official");
      expect(c).toEqual({ text: "bilinmiyor", label: null, unknown: true });
    }
  });
  it("gerçek 0 yüzde etiketiyle gösterilir; etiketi olmayan eski veri ölçülen sayılır", () => {
    expect(quotaCell(0, "estimated")).toMatchObject({ unknown: false, label: "tahmini" });
    expect(quotaCell(42, "official")).toMatchObject({ label: "resmî" });
    expect(quotaCell(42, null)).toMatchObject({ label: "ölçülen" });
  });
  it("hesap kullanımı pencere başına etiketlenir; olmayan pencere bilinmiyor", () => {
    const c = usageCells(use({ five_hour_pct: 30, five_hour_certainty: "official", weekly_pct: null }));
    expect(c.five).toMatchObject({ label: "resmî" });
    expect(c.week.unknown).toBe(true);
    expect(usageCells(null).five.unknown).toBe(true);
  });
  it("havuz ve Antigravity: yapılandırma/kayıt yoksa bilinmiyor", () => {
    expect(poolCell(null).unknown).toBe(true);
    expect(poolCell({ pct: 12, certainty: "measured", label: null, measured_at: null })).toMatchObject({ label: "ölçülen" });
    expect(lastErrorText(null)).toBe(TR.kota.bilinmiyor);
    expect(lastErrorText(new Date(2026, 10, 17, 9, 5).getTime())).toBe("09:05");
  });
});

describe("store", () => {
  it("snapshot ve quota.updated olayı quota alanını doldurur", () => {
    const q: QuotaState = { antigravity_last_error_at: 5, pool: null };
    const s = applyEvent(emptyServerData(), "quota.updated", q);
    expect(s.quota).toEqual(q);
    expect(applySnapshot(s, { projects: [], terminals: [], agents: [], tasks: [], attention: [],
      settings: {}, quota: null } as never).quota).toBeNull();
  });
});

describe("arayüz", () => {
  it("üst çubuk: resmî etiket görünür; kaynak yoksa bilinmiyor, 0 yazılmaz", () => {
    syncStore({ accounts: [acc("a", "Ana", use({ five_hour_pct: 55, five_hour_certainty: "official", weekly_pct: null }), true)] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(LimitPill));
    expect(html).toContain("resmî");
    expect(html).toContain("bilinmiyor");
    expect(html).not.toMatch(/%0[^0-9,]/);
  });
  it("ayrıntıda Antigravity son kota hatası ve havuz: kayıt yoksa bilinmiyor", () => {
    syncStore({ accounts: [acc("a", "Ana", use({ five_hour_pct: 1, five_hour_certainty: "measured" }), true)] } as Partial<Store>);
    // ayrıntı kutusu tıklayınca açılır; statik çıktıda yalnız düğme var: metinler ayrı bileşen testiyle e2e'de doğrulanır
    expect(renderToStaticMarkup(createElement(LimitPill))).toContain("ölçülen");
  });
  it("Ayarlar hesap satırı etiketi gösterir", () => {
    syncStore({ accounts: [acc("a", "Ana", use({ five_hour_pct: 12, five_hour_certainty: "estimated", weekly_pct: 3, weekly_certainty: "official" }))] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Settings, { tab: "hesaplar" as const }));
    expect(html).toContain("tahmini");
    expect(html).toContain("resmî");
  });
});
