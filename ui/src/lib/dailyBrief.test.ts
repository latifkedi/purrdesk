import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DailyBrief as DailyBriefView,
  formatBriefTime,
  formatChangePct,
  formatMarketValue,
  isBriefStale,
} from "../views/home/DailyBrief";
import { isSafeHttpUrl, openExternalUrl } from "./daemon";
import type { DailyBrief, Snapshot } from "./protocol.gen";
import { applySnapshot, emptyServerData, useStore } from "./store";

const sampleBrief = (over: Partial<DailyBrief> = {}): DailyBrief => ({
  generated_at: "2026-11-14T08:05:00+03:00",
  expires_at: "2026-11-14T16:05:00+03:00",
  stale: false,
  news: [
    {
      title: "Nöromorfik algılayıcılarda yeni mimari",
      source: "Ahbar",
      url: "https://example.org/haber/1",
      published_at: "2026-11-14T07:30:00+03:00",
    },
    {
      title: "Merkez Bankası faiz kararını açıkladı",
      source: "TRT Haber",
      url: "https://www.trthaber.com/haber/ekonomi/1",
      published_at: "2026-11-14T07:45:00+03:00",
    },
    {
      title: "Açık kaynak derleyici araç zinciri güncellendi",
      source: "Hacker News",
      url: "https://news.ycombinator.com/item?id=1",
      published_at: "2026-11-14T07:50:00+03:00",
    },
  ],
  markets: [
    { key: "XU100", label: "BIST 100", value: 9850.25, change_pct: 1.42, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "USDTRY", label: "USD/TRY", value: 34.52, change_pct: 0.15, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "GAUTRY", label: "Gram Altın", value: 3025.8, change_pct: -0.35, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "BTCUSD", label: "BTC/USD", value: 89400, change_pct: 3.1, as_of: "2026-11-14T08:00:00+03:00", stale: false },
  ],
  ...over,
});

describe("isSafeHttpUrl ve openExternalUrl şema güvenliği", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (globalThis as { window?: unknown }).window;
  });

  it("yalnız http ve https adreslerini kabul eder", () => {
    expect(isSafeHttpUrl("https://example.org/haber/1")).toBe(true);
    expect(isSafeHttpUrl("http://example.com/haber?id=1#top")).toBe(true);
    expect(isSafeHttpUrl("  HTTPS://news.ycombinator.com/item?id=42  ")).toBe(true);
  });

  it("javascript:, file:, data: ve diğer şemaları reddeder", () => {
    for (const bad of [
      "",
      "   ",
      "javascript:alert(1)",
      "JAVASCRIPT:alert(document.cookie)",
      "file:///C:/Windows/System32/calc.exe",
      "data:text/html,<script>alert(1)</script>",
      "vbscript:msgbox(1)",
      "mailto:test@example.com",
      "ftp://example.com/dosya",
      "//example.com/sema-yok",
      "/yerel/yol",
      "https://",
      "https://kullanici:sifre@example.com/",
      "https://example.com/bosluk var",
      "https://example.com/satir\nsonu",
    ]) {
      expect(isSafeHttpUrl(bad)).toBe(false);
    }
  });

  it("openExternalUrl tehlikeli şemaları çağrı yapmadan reddeder, http(s) için çağrı yapar", async () => {
    const openSpy = vi.fn();
    const invokeSpy = vi.fn().mockResolvedValue(undefined);
    (globalThis as { window?: unknown }).window = {
      open: openSpy,
      __TAURI_INTERNALS__: { invoke: invokeSpy },
    };

    expect(await openExternalUrl("javascript:alert(1)")).toBe(false);
    expect(await openExternalUrl("file:///C:/Windows/win.ini")).toBe(false);
    expect(await openExternalUrl("data:text/html,<h1>x</h1>")).toBe(false);
    expect(invokeSpy).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();

    expect(await openExternalUrl("https://example.org/haber/1")).toBe(true);
    expect(invokeSpy).toHaveBeenCalledWith("open_url", { url: "https://example.org/haber/1" });
  });
});

describe("Günlük Bakış bayatlık ve biçimlendirme", () => {
  const t0 = Date.parse("2026-11-14T10:00:00+03:00");
  const tExp = Date.parse("2026-11-14T16:05:00+03:00");

  it("taze, süresi geçmiş ve tüm piyasaları bayat durumları ayırt eder", () => {
    const fresh = sampleBrief();
    expect(isBriefStale(fresh, t0)).toBe(false);
    expect(isBriefStale(fresh, tExp)).toBe(true);
    expect(isBriefStale(sampleBrief({ stale: true }), t0)).toBe(true);
    expect(
      isBriefStale(
        sampleBrief({ markets: fresh.markets.map((m) => ({ ...m, stale: true })) }),
        t0,
      ),
    ).toBe(true);
  });

  it("üretim saatini ve piyasa değerlerini biçimlendirir", () => {
    expect(formatBriefTime("2026-11-14T08:05:00+03:00")).toMatch(/^\d{2}:\d{2}$/);
    expect(formatBriefTime("bozuk")).toBe("");
    expect(formatMarketValue(34.52)).toBe("34,52");
    expect(formatMarketValue(89400)).toBe("89.400");
    expect(formatMarketValue(0)).toBe("—");
    expect(formatChangePct(1.42)).toBe("+%1,42");
    expect(formatChangePct(-0.35)).toBe("-%0,35");
  });

  it("snapshot daily_brief alanını depoya uygular", () => {
    const snap = JSON.parse(
      readFileSync(new URL("../../../protocol/fixtures/valid/response.snapshot.json", import.meta.url), "utf8"),
    ).data as Snapshot;
    expect(applySnapshot(emptyServerData(), snap).dailyBrief).toBeNull();
    const withBrief = applySnapshot(emptyServerData(), { ...snap, daily_brief: sampleBrief() });
    expect(withBrief.dailyBrief?.markets).toHaveLength(4);
    expect(withBrief.dailyBrief?.news).toHaveLength(3);
  });

  it("DailyBrief HTML/betik girdisini düz metin olarak kaçar, tehlikeli adresi devre dışı bırakır ve sabit hex renk basmaz", () => {
    const xssBrief = sampleBrief({
      markets: [
        { key: "XU100", label: "<b>BIST</b>", value: 9850, change_pct: 1.5, as_of: "", stale: false },
      ],
      news: [
        {
          title: '<img src=x onerror=alert(1)>Haber',
          source: "<script>evil()</script>",
          url: "javascript:alert(1)",
          published_at: "",
        },
      ],
    });
    useStore.setState({ dailyBrief: xssBrief });
    Object.assign(useStore.getInitialState(), useStore.getState());
    try {
      const html = renderToStaticMarkup(createElement(DailyBriefView));
      expect(html).not.toMatch(/<img\b|<script\b|<b>/i);
      expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;Haber");
      expect(html).toContain("&lt;script&gt;evil()&lt;/script&gt;");
      expect(html).toContain('disabled=""');
      expect(html).not.toMatch(/\bstyle="/);
      expect(html).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    } finally {
      useStore.setState({ dailyBrief: null });
      Object.assign(useStore.getInitialState(), useStore.getState());
    }
  });
});
