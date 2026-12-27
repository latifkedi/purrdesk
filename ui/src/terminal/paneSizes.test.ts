// @vitest-environment jsdom
// v3 bölme boyutları: normalleştirme, ayraç kaydırma sınırları, ızgara şablonu.
import { describe, expect, it } from "vitest";
import { MIN_SHARE, gridTemplate, moveDivider, movePaneSizes, normalizeSizes, onPaneSizesMoved, readPaneSizes, writePaneSizes } from "./paneSizes";

describe("bölme oranları", () => {
  it("uymayan kayıt eşit dağılıma döner, uyan kayıt bölme sayısına ölçeklenir", () => {
    expect(normalizeSizes(undefined, 3)).toEqual([1, 1, 1]);
    expect(normalizeSizes([1, 2], 3)).toEqual([1, 1, 1]);
    expect(normalizeSizes([1, -1], 2)).toEqual([1, 1]);
    expect(normalizeSizes([1, 3], 2)).toEqual([0.5, 1.5]);
  });
  it("ayraç kaydırma toplamı korur ve en küçük payın altına inmez", () => {
    expect(moveDivider([1, 1], 0, 0.5)).toEqual([1.5, 0.5]);
    expect(moveDivider([1, 1], 0, 5)).toEqual([2 - MIN_SHARE, MIN_SHARE]);
    expect(moveDivider([1, 1], 0, -5)).toEqual([MIN_SHARE, 2 - MIN_SHARE]);
    const three = moveDivider([1, 1, 1], 1, 0.25);
    expect(three[0]).toBe(1);
    expect(three[1] + three[2]).toBeCloseTo(2);
  });
  it("geçersiz ayraç ya da sayı değiştirmez", () => {
    expect(moveDivider([1, 1], 1, 0.3)).toEqual([1, 1]);
    expect(moveDivider([1, 1], 0, Number.NaN)).toEqual([1, 1]);
  });
  it("ızgara şablonu bölmeler arasına 1 px ayraç izi koyar", () => {
    expect(gridTemplate([1])).toBe("minmax(0, 1fr)");
    expect(gridTemplate([0.5, 1.5])).toBe("minmax(0, 0.5fr) var(--hairline) minmax(0, 1.5fr)");
  });
});

describe("geri yüklenen sekmelerin oranları", () => {
  it("kapanmış sekmenin oranı saklı kalır ve yeni kimliğe taşınır", () => {
    writePaneSizes({ eski: [0.5, 1.5], acik: [1.2, 0.8] }, ["acik"]); // uygulama yeniden açıldı, "eski" henüz geri gelmedi
    const got: Record<string, number[]>[] = [];
    const off = onPaneSizesMoved((m) => got.push(m));
    movePaneSizes({ tabs: [{ id: "tab-r-A", old_id: "eski", panes: ["A", "B"] }, { id: "tab-r-C", old_id: "yok", panes: ["C"] }] });
    off();
    expect(readPaneSizes()["tab-r-A"]).toEqual([0.5, 1.5]);
    expect(readPaneSizes().acik).toEqual([1.2, 0.8]);
    expect(got).toEqual([{ "tab-r-A": [0.5, 1.5] }]);
    movePaneSizes(null);
    expect(got).toHaveLength(1);
  });
  it("kapanan sekmelerin kaydı sınırsız büyümez", () => {
    writePaneSizes(Object.fromEntries(Array.from({ length: 80 }, (_, i) => [`s${i}`, [1, 1]])), ["s0"]);
    const kept = Object.keys(readPaneSizes());
    expect(kept).toHaveLength(31);
    expect(kept).toContain("s0");
    expect(kept).toContain("s79");
  });
});
