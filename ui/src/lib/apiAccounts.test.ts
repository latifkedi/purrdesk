import { describe, expect, it } from "vitest";
import {
  agyStatusText, alertText, apiAccounts, budgetAlerts, maskedKey, newAlerts, poolStatusText, spendText, USAGE_LIMITATION,
} from "./apiAccounts";
import type { AccountSummary, ApiInfo } from "./protocol.gen";

const info = (over: Partial<ApiInfo> = {}): ApiInfo => ({
  provider: "openai", base_url: null, key_present: true, key_hint: "WXYZ", budget_usd: 20, month_cost_usd: 3.5, month_calls: 2,
  month_input_tokens: 10, month_output_tokens: 5, unpriced_calls: 0, budget_state: "ok", budget_pct: 17.5, paused: false,
  auto_pause: false, paid_ack: true, calls_total: 2, last_ok_at: null, last_error_at: null, last_error: null, ...over,
});
const acc = (id: string, api: ApiInfo | null, tool: AccountSummary["tool"] = "api"): AccountSummary => ({
  id, label: id.toUpperCase(), tool, order: 1, uses_home_config: false, launch_default: false, api,
});

describe("apiAccounts", () => {
  it("yalnız API hesaplarını süzer", () => {
    const list = apiAccounts([acc("a", info()), acc("c", null, "claude"), acc("x", null)]);
    expect(list.map((a) => a.id)).toEqual(["a"]);
  });

  it("anahtarı maskeler: yalnız son 4 karakter", () => {
    expect(maskedKey({ key_present: true, key_hint: "WXYZ" })).toBe("••••••••WXYZ");
    expect(maskedKey({ key_present: true, key_hint: null })).toBe("••••••••");
    expect(maskedKey({ key_present: false, key_hint: null })).toContain("anahtar yok");
  });

  it("harcama metni bütçe yüzdesi ve bilinmeyen maliyeti açıkça yazar", () => {
    expect(spendText(info())).toContain("17,5");
    expect(spendText(info({ budget_usd: null, budget_pct: null }))).toContain("bu ay");
    expect(spendText(info({ unpriced_calls: 3 }))).toContain("3 çağrının maliyeti bilinmiyor");
  });

  it("%80 ve %100 uyarıları üretir; bütçesiz/içinde olan hesap uyarmaz", () => {
    const accounts = [
      acc("a", info({ budget_state: "warn", budget_pct: 85 })),
      acc("b", info({ budget_state: "over", budget_pct: 120, paused: true })),
      acc("c", info()),
      acc("d", info({ budget_state: "none", budget_usd: null, budget_pct: null })),
    ];
    const alerts = budgetAlerts(accounts);
    expect(alerts.map((a) => [a.id, a.state])).toEqual([["a", "warn"], ["b", "over"]]);
    expect(alertText(alerts[1]!)).toContain("duraklatıldı");
    expect(alertText(alerts[0]!)).toContain("85");
  });

  it("bildirim yalnız eşik yükselince bir kez gelir, düşünce yeniden gelir", () => {
    const seen = new Map<string, number>();
    const warn = [acc("a", info({ budget_state: "warn", budget_pct: 85 }))];
    expect(newAlerts(warn, seen)).toHaveLength(1);
    expect(newAlerts(warn, seen)).toHaveLength(0);
    const over = [acc("a", info({ budget_state: "over", budget_pct: 101 }))];
    expect(newAlerts(over, seen).map((a) => a.state)).toEqual(["over"]);
    expect(newAlerts([acc("a", info())], seen)).toHaveLength(0);
    expect(newAlerts(warn, seen)).toHaveLength(1);
    expect(newAlerts([], seen)).toHaveLength(0);
    expect(seen.size).toBe(0);
  });

  it("Antigravity durumu uydurma yüzde vermez; kaynak yoksa nedenini söyler", () => {
    const now = 1_800_000_000_000;
    const r = agyStatusText({ status: "limit_reached", checked_at: now, last_error_at: now - 3_600_000, resets_at: now + 7_200_000, reason: "kota doldu" }, now);
    expect(r.tone).toBe("bad");
    expect(r.headline).toBe("Kota doldu");
    expect(r.detail).toContain("Sıfırlanma");
    expect(agyStatusText({ status: "no_source", checked_at: now, reason: "günlük yok" }, now).detail).toContain("günlük yok");
    expect(agyStatusText(null, now).tone).toBe("unknown");
    expect(r.detail).not.toMatch(/%\d/);
  });

  it("havuz durumu nedeni ve yoklama sayısını gösterir", () => {
    const now = 1_800_000_000_000;
    expect(poolStatusText(null, now)).toBe("Durum bilinmiyor");
    expect(poolStatusText({ source: "none", reason: "veri yok: kaynak tanımlı değil" }, now)).toContain("kaynak tanımlı değil");
    const t = poolStatusText({ source: "url", reachable: false, requests: 4, last_error_at: now - 60_000, reason: "bağlanılamadı" }, now);
    expect(t).toContain("4 yoklama");
    expect(t).toContain("bağlanılamadı");
  });

  it("sınırlama metni yerel sayımı ve bilinmeyen maliyeti açıkça söyler", () => {
    expect(USAGE_LIMITATION).toContain("yerel olarak sayılır");
    expect(USAGE_LIMITATION).toContain("bilinmiyor");
  });
});
