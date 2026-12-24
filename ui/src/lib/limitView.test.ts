// 24.11 paket D: üst çubuk ve Limit sayfası aynı kaynaktan; Antigravity ve havuz dürüst "bilinmiyor".
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, AccountUsage, Limit } from "./protocol.gen";
import { useStore } from "./store";
import type { Store } from "./store";
import { limitSummary } from "./limitView";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { LimitPill } = await import("../components/LimitPill");
const { LimitPage } = await import("../views/panel/LimitPage");

const NOW = Date.now();
const use = (o: Partial<AccountUsage>): AccountUsage => ({ stale: false, measured_at: NOW, ...o });
const acc = (id: string, label: string, usage: AccountUsage | null, tool: AccountSummary["tool"] = "claude", def = false): AccountSummary => ({
  id, label, tool, order: 1, uses_home_config: false, launch_default: def, logged_in: true, email: null, usage,
});
const fileLimit = (o: Partial<Limit> = {}): Limit => ({ five_hour_pct: 12, weekly_pct: 80, measured_at: Math.floor(NOW / 1000), stale: false, certainty: "measured", ...o });
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ accounts: [], limit: null, quota: null, selectedAccounts: {}, settings: {}, profiles: [] } as Partial<Store>);
});

describe("limitSummary", () => {
  it("hesap kullanımı varsa o, yoksa limit.json, ikisi de yoksa none", () => {
    const accs = [acc("a", "Ana", use({ five_hour_pct: 41, weekly_pct: 7, five_hour_certainty: "official" }), "claude", true)];
    expect(limitSummary(accs, {}, fileLimit(), NOW)).toMatchObject({ source: "accounts", who: "Ana", fivePct: 41 });
    expect(limitSummary([], {}, fileLimit(), NOW)).toMatchObject({ source: "file", fivePct: 12, weekPct: 80 });
    expect(limitSummary([], {}, null, NOW).source).toBe("none");
    expect(limitSummary([], {}, fileLimit({ five_hour_pct: null, weekly_pct: null }), NOW).source).toBe("none");
  });
  it("limit.json saniye zaman damgası milisaniyeye çevrilir; eski ölçüm bayat", () => {
    const old = fileLimit({ measured_at: Math.floor((NOW - 2 * 3600_000) / 1000), stale: false });
    const s = limitSummary([], {}, old, NOW);
    expect(s.measuredAt).toBeGreaterThan(1e12);
    expect(s.stale).toBe(true);
  });
});

describe("limit-duzelt (04.12): bayat hesap önbelleği taze limit.json'u ezmez", () => {
  const H = 3600_000;
  const staleUse = use({ five_hour_pct: 0, weekly_pct: 0, measured_at: NOW - 10 * H, stale: true, five_hour_certainty: "estimated" });
  it("ana hesap önbelleği bayat, limit.json taze: dosya seçilir ve bu söylenir", () => {
    const s = limitSummary([acc("a", "Ana", staleUse, "claude", true)], {}, fileLimit({ five_hour_pct: 53, weekly_pct: 32 }), NOW);
    expect(s).toMatchObject({ source: "file", fivePct: 53, weekPct: 32, stale: false, accountsStale: true, mainId: "a" });
  });
  it("hesap verisi güncelse dosyaya rağmen hesap kullanılır", () => {
    const s = limitSummary([acc("a", "Ana", use({ five_hour_pct: 41, weekly_pct: 7 }), "claude", true)], {}, fileLimit(), NOW);
    expect(s).toMatchObject({ source: "accounts", fivePct: 41, accountsStale: false });
  });
  it("stale bayrağı yanlış olsa da ölçüm 30 dk'dan eskiyse hesap bayat sayılır", () => {
    const s = limitSummary([acc("a", "Ana", use({ five_hour_pct: 5, measured_at: NOW - 2 * H, stale: false }), "claude", true)], {}, fileLimit(), NOW);
    expect(s.source).toBe("file");
  });
  it("ikisi de bayatsa daha yeni ölçüm; dosya yoksa bayat hesap 'eski' etiketiyle", () => {
    const oldFile = (ago: number) => fileLimit({ measured_at: Math.floor((NOW - ago) / 1000), stale: true });
    const accs = [acc("a", "Ana", staleUse, "claude", true)];
    expect(limitSummary(accs, {}, oldFile(20 * H), NOW)).toMatchObject({ source: "accounts", stale: true });
    expect(limitSummary(accs, {}, oldFile(1 * H), NOW)).toMatchObject({ source: "file", stale: true });
    expect(limitSummary(accs, {}, null, NOW)).toMatchObject({ source: "accounts", stale: true });
  });
  it("ana hesapta veri yok, başka hesapta var: dosya varsa dosya, yoksa hesap görünümü 'bilinmiyor'", () => {
    const accs = [acc("a", "Ana", null, "claude", true), acc("b", "Yan", use({ five_hour_pct: 9 }))];
    expect(limitSummary(accs, {}, fileLimit(), NOW)).toMatchObject({ source: "file", fivePct: 12, accountsStale: false });
    const s = limitSummary(accs, {}, null, NOW);
    expect(s).toMatchObject({ source: "accounts", who: "Ana", fivePct: null });
    expect(s.five.unknown).toBe(true);
  });
  it("sayfa ve üst şerit taze dosya yüzdesini gösterir; bayat önbellekten '%0' uydurmaz", () => {
    syncStore({ accounts: [acc("a", "Ana", staleUse, "claude", true)], limit: fileLimit({ five_hour_pct: 53, weekly_pct: 32 }) } as Partial<Store>);
    const pill = renderToStaticMarkup(createElement(LimitPill));
    const page = renderToStaticMarkup(createElement(LimitPage));
    expect(pill).toContain("%53");
    expect(pill).not.toContain("eski ölçüm");
    expect(page).toContain("%53");
    expect(page).toContain("%32");
    expect(page).toContain("limit-hesap-eski");
    expect(page).toContain("Vault ölçümü (.runtime/limit.json");
  });
});

describe("denetim (04.12): gelecek/NaN ölçüm saati güvenilmez", () => {
  const H = 3600_000;
  it("gelecek tarihli hesap önbelleği taze limit.json'u ezmez", () => {
    const fut = use({ five_hour_pct: 1, weekly_pct: 1, measured_at: NOW + 3 * H, stale: false });
    const s = limitSummary([acc("a", "Ana", fut, "claude", true)], {}, fileLimit({ five_hour_pct: 53 }), NOW);
    expect(s).toMatchObject({ source: "file", fivePct: 53, stale: false, accountsStale: true });
  });
  it("NaN ölçüm saatli hesap önbelleği taze dosyayı ezmez", () => {
    const bad = use({ five_hour_pct: 1, measured_at: Number.NaN, stale: false });
    expect(limitSummary([acc("a", "Ana", bad, "claude", true)], {}, fileLimit({ five_hour_pct: 53 }), NOW))
      .toMatchObject({ source: "file", fivePct: 53 });
  });
  it("gelecek tarihli dosya bayat sayılır; ikisi de bayatken gelecek saat 'daha yeni' kazanmaz", () => {
    const futFile = fileLimit({ measured_at: Math.floor((NOW + 5 * H) / 1000), stale: false });
    expect(limitSummary([], {}, futFile, NOW)).toMatchObject({ source: "file", stale: true });
    const oldAcc = use({ five_hour_pct: 7, measured_at: NOW - 2 * H, stale: true });
    expect(limitSummary([acc("a", "Ana", oldAcc, "claude", true)], {}, futFile, NOW)).toMatchObject({ source: "accounts", fivePct: 7 });
    const futAcc = use({ five_hour_pct: 9, measured_at: NOW + 5 * H, stale: false });
    const oldFile = fileLimit({ five_hour_pct: 44, measured_at: Math.floor((NOW - 2 * H) / 1000), stale: true });
    expect(limitSummary([acc("a", "Ana", futAcc, "claude", true)], {}, oldFile, NOW)).toMatchObject({ source: "file", fivePct: 44 });
  });
  it("'hesap önbelleği eski' iletisi yalnız ana hesabın önbelleği geçildiyse", () => {
    const yan = [acc("a", "Ana", null, "claude", true), acc("b", "Yan", use({ five_hour_pct: 9, measured_at: NOW - 3 * H }))];
    expect(limitSummary(yan, {}, fileLimit(), NOW).accountsStale).toBe(false);
  });
});

describe("Limit sayfası (kök neden: sayfa yalnız limit.json okuyordu)", () => {
  it("yalnız hesap verisi varken üst çubuk ve sayfa aynı yüzdeyi gösterir", () => {
    syncStore({ accounts: [acc("a", "Ana", use({ five_hour_pct: 41, weekly_pct: 7, five_hour_certainty: "official", weekly_certainty: "official" }), "claude", true)] } as Partial<Store>);
    const pill = renderToStaticMarkup(createElement(LimitPill));
    const page = renderToStaticMarkup(createElement(LimitPage));
    expect(pill).toContain("%41");
    expect(page).toContain("%41");
    expect(page).toContain("%7");
    expect(page).not.toContain("Henüz limit ölçümü yok");
  });
  it("veri yokken boş durum; Antigravity ve havuz bilinmiyor, 0 uydurulmaz", () => {
    const page = renderToStaticMarkup(createElement(LimitPage));
    expect(page).toContain("Henüz limit ölçümü yok");
    expect(page).toContain("Antigravity (Gemini)");
    expect(page).toContain("Ücretsiz havuz");
    expect(page).toContain("Kaynak tanımlı değil");
    expect(page).not.toMatch(/%0[^0-9,]/);
  });
  it("havuz yapılandırılmış ama okunamıyorsa bunu söyler; varsa yüzde ve etiket", () => {
    syncStore({ quota: { antigravity_last_error_at: null, pool: null, pool_configured: true } } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(LimitPage))).toContain("tanımlı ama dosya yok");
    syncStore({ quota: { antigravity_last_error_at: NOW - 60_000, pool: { pct: 33, label: "Havuz", measured_at: NOW, certainty: "measured" }, pool_configured: true } } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(LimitPage));
    expect(html).toContain("%33");
    expect(html).toContain("Havuz");
    expect(html).not.toContain("kayıt yok");
  });
  it("havuz verisinde zaman yoksa 'zaman bilinmiyor'", () => {
    syncStore({ quota: { antigravity_last_error_at: null, pool: { pct: 5, label: null, measured_at: null, certainty: "measured" }, pool_configured: true } } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(LimitPage))).toContain("zaman bilinmiyor");
  });
  it("W1-D: Antigravity günlük durumu, havuz durumu ve API hesapları sayfada dürüst görünür", () => {
    const api = { provider: "openai", base_url: null, key_present: true, key_hint: "WXYZ", budget_usd: 10, month_cost_usd: 8.5,
      month_calls: 3, month_input_tokens: 1, month_output_tokens: 1, unpriced_calls: 1, budget_state: "warn", budget_pct: 85,
      paused: false, auto_pause: false, paid_ack: true, calls_total: 3, last_ok_at: null, last_error_at: null, last_error: null };
    syncStore({
      accounts: [{ id: "api1", label: "Okul", tool: "api", order: 1, uses_home_config: false, launch_default: true, api }],
      quota: { antigravity_last_error_at: NOW - 3_600_000, pool: null, pool_configured: false,
        antigravity: { status: "limit_reached", checked_at: NOW, last_error_at: NOW - 3_600_000, resets_at: NOW + 7_200_000, reason: "kota doldu (sunucu iletisi)" },
        pool_status: { source: "url", reachable: false, requests: 2, last_error_at: NOW, reason: "bağlanılamadı: havuz sunucusu (FreeLLMAPI) kapalı olabilir" } },
    } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(LimitPage));
    expect(html).toContain("Kota doldu");
    expect(html).toContain("FreeLLMAPI) kapalı olabilir");
    expect(html).toContain("••••••••WXYZ");
    expect(html).toContain("1 çağrının maliyeti bilinmiyor");
    expect(html).not.toContain("sk-");
  });
  it("Antigravity hesapları listelenir; yüzde bilinmiyor", () => {
    syncStore({ accounts: [acc("g", "Gemini ana", null, "agy")] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(LimitPage));
    expect(html).toContain("Gemini ana");
    expect(html).toContain("bildirmiyor");
  });
});

describe("limit.json'a birden çok hesap yazınca", () => {
  const RESET = NOW + 3 * 24 * 3600_000;
  const two = (own: number | null) => [acc("a", "Ana", { stale: true, measured_at: NOW - 3 * 3600_000, five_hour_pct: 5, weekly_resets_at: own }, "claude", true), acc("b", "İki", null)];
  it("başka hesabın ölçümü ana hesabın sayılmaz; aynı hesabınki (önceki haftadan bilinse de) kullanılır", () => {
    const file = fileLimit({ weekly_resets_at: RESET });
    expect(limitSummary(two(RESET + 26 * 3600_000), {}, file, NOW)).toMatchObject({ source: "accounts", fivePct: 5, stale: true });
    expect(limitSummary(two(RESET - 7 * 24 * 3600_000 + 60_000), {}, file, NOW)).toMatchObject({ source: "file", fivePct: 12, ownerUnknown: false });
    expect(limitSummary(two(null), {}, file, NOW)).toMatchObject({ source: "file", ownerUnknown: true });
    expect(limitSummary(two(RESET + 26 * 3600_000).slice(0, 1), {}, file, NOW)).toMatchObject({ source: "file", ownerUnknown: false }); // tek hesap
  });
  it("sıfırlanma saati geçen pencerenin yüzdesi gösterilmez", () => {
    expect(limitSummary([], {}, fileLimit({ five_hour_resets_at: NOW - 1000, weekly_resets_at: RESET }), NOW)).toMatchObject({ source: "file", fivePct: null, weekPct: 80 });
  });
});
