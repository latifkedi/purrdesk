import { describe, expect, it } from "vitest";
import { PANEL_VIEWS } from "../views/home/panelRegistry";
import {
  formatNewsTime, parseMarkets, parseNews, parseWeather, sparkPoints, weatherText, weekdayShort,
} from "./panelData";

describe("paket B panel verisi", () => {
  it("üç panel kayıtlı", () => {
    for (const n of ["piyasa", "haber", "hava"]) expect(PANEL_VIEWS[n]).toBeTypeOf("function");
  });

  it("piyasa: geçersiz kalem düşer, değer uydurulmaz", () => {
    const r = parseMarkets({
      items: [
        { key: "A", label: "A", value: 10, change_pct: 1.5, spark: [1, 2, "x", null, 3], stale: false },
        { key: "B", label: "B", value: 0, change_pct: 0, spark: [], stale: false },
        { key: "C", label: "C", value: "5", change_pct: 0, spark: [], stale: false },
        { key: "D", label: "D", value: 7, change_pct: null, spark: "yok", stale: true },
        "bozuk", null,
      ],
      notes: ["bir", 5],
    });
    expect(r.items.map((i) => i.key)).toEqual(["A", "D"]);
    expect(r.items[0].spark).toEqual([1, 2, 3]);
    expect(r.items[1]).toMatchObject({ change: null, spark: [], stale: true });
    expect(r.notes).toEqual(["bir"]);
    expect(parseMarkets(null)).toEqual({ items: [], notes: [] });
    expect(parseMarkets({ items: "x" }).items).toEqual([]);
  });

  it("haber: yalnız http/https bağlantı, düz metin, bozuk satır düşer", () => {
    const r = parseNews({
      items: [
        { title: "<img src=x onerror=alert(1)>", source: "S", url: "https://a.example/x", published_at: "", stale: false },
        { title: "js", source: "S", url: "javascript:alert(1)", published_at: "", stale: false },
        { title: "dosya", source: "S", url: "file:///c:/x", published_at: "", stale: false },
        { title: "", source: "S", url: "https://a.example/bos", published_at: "", stale: false },
        { title: "eski", source: "S", url: "http://a.example/e", published_at: "", stale: true },
        42,
      ],
      sources: [{ name: "S", ok: false }, "x"],
    });
    expect(r.items.map((i) => i.url)).toEqual(["https://a.example/x", "http://a.example/e"]);
    expect(r.items[0].title).toBe("<img src=x onerror=alert(1)>"); // metin olarak kalır; DOM'a metin düğümü basılır
    expect(r.items[1].stale).toBe(true);
    expect(r.sources).toEqual([{ name: "S", cat: "genel", ok: false, error: "" }]);
    expect(parseNews(undefined)).toEqual({ items: [], sources: [], categories: [] });
  });

  it("hava: şekil bozuksa null, geçerli günler kalır", () => {
    const ok = {
      location: "X", current: { temp: 5.4, code: 3, wind: null },
      days: [{ date: "2026-11-24", code: 3, tmax: 8, tmin: 2, precip: null }, { date: "2026-11-25", code: "x", tmax: 1, tmin: 0, precip: 5 }],
    };
    const w = parseWeather(ok);
    expect(w?.days).toHaveLength(1);
    expect(w?.wind).toBeNull();
    expect(parseWeather({ ...ok, current: { temp: "sıcak", code: 3 } })).toBeNull();
    expect(parseWeather({ ...ok, days: [] })).toBeNull();
    expect(parseWeather(null)).toBeNull();
    expect(parseWeather([])).toBeNull();
  });

  it("hava kodu metni ve gün adı", () => {
    expect(weatherText(0)).toBe("Açık");
    expect(weatherText(61)).toBe("Yağmurlu");
    expect(weatherText(95)).toBe("Gök gürültülü");
    expect(weatherText(4)).toBe("—");
    expect(weekdayShort("2026-11-24")).toBe("Sal");
    expect(weekdayShort("bozuk")).toBe("");
  });

  it("haber saati: bugün HH:MM, başka gün tarihli, geçersiz boş", () => {
    const now = Date.UTC(2026, 10, 24, 12, 0);
    expect(formatNewsTime("", now)).toBe("");
    expect(formatNewsTime("bozuk", now)).toBe("");
    expect(formatNewsTime(new Date(now - 3_600_000).toISOString(), now)).toMatch(/^\d{2}:\d{2}$/);
    expect(formatNewsTime(new Date(now - 5 * 86_400_000).toISOString(), now)).toMatch(/\d{2}:\d{2}$/);
    expect(formatNewsTime(new Date(now - 5 * 86_400_000).toISOString(), now).length).toBeGreaterThan(5);
  });

  it("mini çizgi: <2 nokta boş, düz seri ortada, aralık kutuda", () => {
    expect(sparkPoints([])).toBe("");
    expect(sparkPoints([5])).toBe("");
    expect(sparkPoints([3, 3, 3])).toBe("0.0,10.0 36.0,10.0 72.0,10.0");
    const pts = sparkPoints([1, 2, 3]).split(" ").map((p) => p.split(",").map(Number));
    expect(pts[0]).toEqual([0, 20]);
    expect(pts[2]).toEqual([72, 0]);
  });
});
