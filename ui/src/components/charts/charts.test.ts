// F3-6: grafik ölçek/veri işlevlerinin uç nokta testleri (bileşenler ayrıca e2e galeri sayfasında sınanır).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  assignLanes, clamp, cleanSeries, dayIndex, dayKey, decimate, extentOf, formatNumber, formatTime, keyOfIndex, linear, niceTicks, quantize,
  textWidth, timeTicks, truncate, weekdayMon,
} from "./scale";

describe("cleanSeries", () => {
  it("boş girdi boş çıktı", () => expect(cleanSeries([])).toEqual([]));
  it("NaN/Infinity/null/undefined/dev değer boşluğa (null) dönüşür; geçersiz x atılır", () => {
    const out = cleanSeries([
      { x: 1, y: NaN }, { x: 2, y: Infinity }, { x: 3, y: null }, { x: 4, y: undefined }, { x: 5, y: -Infinity },
      { x: 6, y: 1e300 }, { x: NaN, y: 3 }, { x: Infinity, y: 3 }, { x: 7, y: 4 },
    ]);
    expect(out.map((p) => p.x)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(out.map((p) => p.y)).toEqual([null, null, null, null, null, null, 4]);
  });
  it("x'e göre kararlı sıralar", () => {
    const out = cleanSeries([{ x: 3, y: 1 }, { x: 1, y: 2 }, { x: 1, y: 3 }]);
    expect(out).toEqual([{ x: 1, y: 2 }, { x: 1, y: 3 }, { x: 3, y: 1 }]);
  });
  it("negatif değer korunur", () => expect(cleanSeries([{ x: 1, y: -5 }])[0].y).toBe(-5));
});

describe("decimate", () => {
  const big = Array.from({ length: 5000 }, (_, i) => ({ x: i, y: Math.sin(i / 40) * 10 }));
  it("5000 noktayı sınıra indirir, tepe noktaları korur", () => {
    const out = decimate(big, 200);
    expect(out.length).toBeLessThanOrEqual(200);
    expect(out.length).toBeGreaterThan(50);
    const [lo, hi] = extentOf(out.map((p) => p.y))!;
    const [rlo, rhi] = extentOf(big.map((p) => p.y))!;
    expect(hi).toBeCloseTo(rhi, 9);
    expect(lo).toBeCloseTo(rlo, 9);
    for (let i = 1; i < out.length; i++) expect(out[i].x).toBeGreaterThanOrEqual(out[i - 1].x);
  });
  it("küçük seriye dokunmaz", () => expect(decimate(big.slice(0, 10), 200)).toHaveLength(10));
  it("tamamen boş kovalar boşluk olarak kalır", () => {
    const pts = Array.from({ length: 1000 }, (_, i) => ({ x: i, y: i >= 300 && i < 700 ? null : i }));
    const out = decimate(pts, 40);
    expect(out.some((p) => p.y == null)).toBe(true);
    expect(out.length).toBeLessThanOrEqual(44);
  });
  it("saçma maxPoints (NaN, 0, negatif) çökmez", () => {
    for (const m of [NaN, 0, -5, Infinity]) expect(() => decimate(big, m)).not.toThrow();
  });
});

describe("niceTicks", () => {
  it("1/2/5 adımlı tikler veriyi kapsar", () => {
    const n = niceTicks(3, 97, 5);
    expect(n.lo).toBeLessThanOrEqual(3);
    expect(n.hi).toBeGreaterThanOrEqual(97);
    expect(n.ticks[0]).toBe(n.lo);
    expect(n.ticks[n.ticks.length - 1]).toBe(n.hi);
    const steps = n.ticks.slice(1).map((v, i) => +(v - n.ticks[i]).toFixed(9));
    expect(new Set(steps).size).toBe(1);
  });
  it("sıfır aralık (hepsi eşit) açılır, 0'a bölme yok", () => {
    for (const v of [0, 5, -5, 1e9]) {
      const n = niceTicks(v, v);
      expect(n.hi).toBeGreaterThan(n.lo);
      expect(n.ticks.every(Number.isFinite)).toBe(true);
    }
  });
  it("ters sıra ve geçersiz girdi", () => {
    expect(niceTicks(10, 0).lo).toBeLessThanOrEqual(0);
    expect(niceTicks(NaN, 1).ticks).toEqual([0, 1]);
    expect(niceTicks(0, Infinity).ticks).toEqual([0, 1]);
  });
  it("negatif aralık ve ondalık kayması yok", () => {
    const n = niceTicks(-0.3, 0.3, 4);
    expect(n.ticks).toContain(0);
    expect(n.ticks.every((v) => Math.abs(v * 10 - Math.round(v * 10)) < 1e-9)).toBe(true);
  });
  it("çok büyük ve çok küçük ölçekte sonlu", () => {
    for (const [a, b] of [[0, 1e14], [-1e14, 1e14], [0, 1e-9], [1e-12, 2e-12]] as const) {
      const n = niceTicks(a, b);
      expect(n.ticks.length).toBeGreaterThanOrEqual(2);
      expect(n.ticks.length).toBeLessThanOrEqual(13);
      expect(n.ticks.every(Number.isFinite)).toBe(true);
    }
  });
});

describe("linear", () => {
  it("eşler", () => {
    const f = linear(0, 10, 100, 0);
    expect(f(0)).toBe(100);
    expect(f(10)).toBe(0);
    expect(f(5)).toBe(50);
  });
  it("sıfır aralık orta noktaya düşer, NaN üretmez", () => {
    expect(linear(5, 5, 0, 100)(5)).toBe(50);
    expect(Number.isNaN(linear(5, 5, 0, 100)(7))).toBe(false);
  });
});

describe("extentOf / quantize / truncate", () => {
  it("extentOf geçersizleri yok sayar; hepsi geçersizse null", () => {
    expect(extentOf([NaN, null, undefined, Infinity])).toBeNull();
    expect(extentOf([3, NaN, -2, 8])).toEqual([-2, 8]);
    expect(extentOf([])).toBeNull();
  });
  it("quantize: 0 ve negatif düzey 0; en büyük en üst düzey", () => {
    expect(quantize(0, 10)).toBe(0);
    expect(quantize(-3, 10)).toBe(0);
    expect(quantize(NaN, 10)).toBe(0);
    expect(quantize(10, 10)).toBe(4);
    expect(quantize(0.0001, 10)).toBe(1);
    expect(quantize(5, 0)).toBe(0);
  });
  it("truncate kod noktasını bölmez, uzun/Türkçe/RTL etiketi kısaltır", () => {
    expect(truncate("İstanbul Şişli Çağlayan", 8)).toBe("İstanbu…");
    expect(truncate("kısa", 8)).toBe("kısa");
    expect(truncate("😀😀😀😀😀", 3)).toBe("😀😀…");
    const ar = truncate("مرحبا بالعالم الجميل", 6);
    expect(Array.from(ar).length).toBe(6);
    expect(truncate("x".repeat(10_000), 10)).toHaveLength(10);
    expect(Array.from(truncate("abc", 0)).length).toBeLessThanOrEqual(2);
  });
});

describe("tarih ve saat dilimi", () => {
  it("dayKey: geçerli/geçersiz günler", () => {
    expect(dayKey("2026-03-29")).toBe("2026-03-29");
    expect(dayKey("2026-03-29T10:00:00Z")).toBe("2026-03-29");
    expect(dayKey("2026-02-30")).toBeNull();
    expect(dayKey("2026-13-01")).toBeNull();
    expect(dayKey("yarın")).toBeNull();
    expect(dayKey(NaN)).toBeNull();
    expect(dayKey(8.7e15)).toBeNull();
  });
  it("gün sayısı DST'den bağımsız ardışık (28-30 Mart 2026, 24-26 Ekim 2026)", () => {
    for (const [a, b, c] of [["2026-03-28", "2026-03-29", "2026-03-30"], ["2026-10-24", "2026-10-25", "2026-10-26"]] as const) {
      expect(dayIndex(b) - dayIndex(a)).toBe(1);
      expect(dayIndex(c) - dayIndex(b)).toBe(1);
      expect(keyOfIndex(dayIndex(b))).toBe(b);
    }
  });
  it("keyOfIndex/dayIndex gidiş dönüş ve artık yıl", () => {
    for (const k of ["2024-02-29", "2026-12-31", "2027-01-01", "1999-12-31"]) expect(keyOfIndex(dayIndex(k))).toBe(k);
  });
  it("weekdayMon: 2026-11-16 pazartesi, 2026-11-15 pazar", () => {
    expect(weekdayMon(dayIndex("2026-11-16"))).toBe(0);
    expect(weekdayMon(dayIndex("2026-11-15"))).toBe(6);
    expect(weekdayMon(dayIndex("1969-12-31"))).toBe(2);
  });
  it("timeTicks: yerel gece yarısı, ardışık günler (yerel saat dilimi ne olursa olsun yinelenmez)", () => {
    const a = new Date(2026, 2, 25, 13, 0).getTime();
    const b = new Date(2026, 3, 3, 9, 0).getTime();
    const ticks = timeTicks(a, b, 10);
    expect(ticks.length).toBeGreaterThan(3);
    for (const t of ticks) {
      const d = new Date(t);
      expect([d.getHours(), d.getMinutes()]).toEqual([0, 0]);
      expect(t).toBeGreaterThanOrEqual(a);
      expect(t).toBeLessThanOrEqual(b);
    }
    expect(new Set(ticks).size).toBe(ticks.length);
  });
  it("timeTicks: kısa aralık tam saat; sıfır aralık ve geçersiz girdi", () => {
    const a = new Date(2026, 5, 1, 9, 20).getTime();
    const ticks = timeTicks(a, a + 5 * 3_600_000, 5);
    expect(ticks.every((t) => new Date(t).getMinutes() === 0)).toBe(true);
    expect(timeTicks(a, a)).toEqual([a]);
    expect(timeTicks(NaN, 5)).toEqual([]);
    expect(timeTicks(0, 9e15)).toEqual([]);
  });
  it("formatTime geçersiz tarihte çökmez", () => {
    expect(formatTime(NaN)).toBe("–");
    expect(formatTime(9e15)).toBe("–");
    expect(formatTime(new Date(2026, 10, 17).getTime())).toMatch(/17/);
  });
});

describe("formatNumber / assignLanes", () => {
  it("geçersiz sayı tire; Türkçe ondalık", () => {
    expect(formatNumber(NaN)).toBe("–");
    expect(formatNumber(null)).toBe("–");
    expect(formatNumber(1234.5)).toMatch(/1\.?234,5/);
  });
  it("assignLanes: çakışan etiket sonraki şeride, sığmayan gizlenir", () => {
    const r = assignLanes([{ x: 50, w: 60 }, { x: 60, w: 60 }, { x: 70, w: 60 }, { x: 80, w: 60 }], 3);
    expect(r.map((l) => l.lane).slice(0, 3)).toEqual([0, 1, 2]);
    expect(r[3].hidden).toBe(true);
  });
  it("aynı x'te çok olay çökmez", () => {
    const r = assignLanes(Array.from({ length: 500 }, () => ({ x: 10, w: 40 })), 3);
    expect(r.filter((l) => !l.hidden)).toHaveLength(3);
  });
});

describe("token uyumu: bileşenlerde sabit renk yok, infinite yok", () => {
  const dir = new URL("./", import.meta.url);
  const src = ["charts.css", "LineChart.tsx", "BarChart.tsx", "HeatGrid.tsx", "TimelineChart.tsx", "kit.tsx"].map((f) => readFileSync(new URL(f, dir), "utf8")).join("\n");
  it("hex/rgb/hsl renk yok", () => {
    const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    expect(noComments).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(noComments).not.toMatch(/\b(rgb|rgba|hsl|hsla)\(/i);
  });
  it("sonsuz animasyon ve html enjeksiyonu yok", () => {
    expect(src).not.toMatch(/\binfinite\b/);
    expect(src).not.toMatch(/dangerouslySetInnerHTML|\.innerHTML\b/);
  });
});

describe("denetçi regresyonları (F3-6 denetim)", () => {
  it("dayKey: 0-9999 dışı yıl (bozuk zaman damgası) null; dönen her anahtar dayIndex'te çözülür", () => {
    expect(dayKey(1e15)).toBeNull();
    expect(dayKey(-1e14)).toBeNull();
    for (const v of [0, Date.UTC(9999, 11, 30), Date.UTC(1, 0, 2), Date.now()]) {
      const k = dayKey(v);
      expect(k).not.toBeNull();
      expect(Number.isFinite(dayIndex(k!))).toBe(true);
    }
  });
  it("niceTicks: kayan nokta gürültüsü kadar aralık eşit sayılır, tikler yinelenmez (React anahtarı çakışmaz)", () => {
    for (const [a, b] of [[0.3, 0.1 + 0.2], [1, 1 + 1e-13], [1e-12, 2e-12], [0, 1e-14], [1e9, 1e9 + 1e-6]] as const) {
      const n = niceTicks(a, b);
      expect(new Set(n.ticks).size).toBe(n.ticks.length);
      expect(n.hi).toBeGreaterThan(n.lo);
      expect(n.lo).toBeLessThanOrEqual(Math.min(a, b));
      expect(n.hi).toBeGreaterThanOrEqual(Math.max(a, b));
    }
  });
  it("decimate: kova başındaki ya da ortasındaki boşluk korunur, x sırası bozulmaz", () => {
    for (const gap of [100, 112, 124]) {
      const pts = Array.from({ length: 1000 }, (_, i) => ({ x: i, y: i === gap ? null : i % 7 }));
      const out = decimate(pts, 40);
      expect(out.some((p) => p.y == null)).toBe(true);
      for (let i = 1; i < out.length; i++) expect(out[i].x).toBeGreaterThanOrEqual(out[i - 1].x);
    }
  });
  it("truncate/textWidth: ZWJ emoji, bayrak ve birleşik aksan bölünmez", () => {
    const fam = "👨‍👩‍👧‍👦";
    expect(truncate(fam + fam + fam, 2)).toBe(fam + "…");
    expect(truncate("🇹🇷🇹🇷🇹🇷", 2)).toBe("🇹🇷…");
    expect(truncate("ééé", 2)).toBe("é…");
    expect(textWidth(fam, 10)).toBe(6);
  });
  it("clamp: NaN alt sınıra düşer", () => {
    expect(clamp(NaN, 1, 53)).toBe(1);
    expect(clamp(99, 1, 53)).toBe(53);
  });
  it("bileşenler NaN/Infinity prop'u varsayılana indirir (kaynak denetimi)", () => {
    const dir = new URL("./", import.meta.url);
    const read = (f: string) => readFileSync(new URL(f, dir), "utf8");
    expect(read("HeatGrid.tsx")).not.toMatch(/props\.(weeks|levels) \?\?/);
    expect(read("TimelineChart.tsx")).not.toMatch(/props\.(maxLanes|maxEvents|maxLabelChars) \?\?/);
    expect(read("BarChart.tsx")).not.toMatch(/props\.(height|maxLabelChars) \?\?|maxBars = 60,/);
    expect(read("LineChart.tsx")).not.toMatch(/props\.height \?\?/);
  });
});
