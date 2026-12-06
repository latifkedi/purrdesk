// Sınır/çizgi token'ları arka plana karşı en az 3:1 (WCAG 1.4.11); durum noktası şekille de ayrışır.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { AGENT_LABEL } from "./format";

const css = readFileSync(new URL("../design/tokens.css", import.meta.url), "utf8");
const token = (name: string): string => {
  const m = css.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
  if (!m) throw new Error(`token yok: --${name}`);
  return m[1];
};

function luminance(hex: string): number {
  const ch = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("kontrast", () => {
  it("hesaplama bilinen değerleri verir", () => {
    expect(contrast("#000000", "#ffffff")).toBeCloseTo(21, 1);
    expect(contrast("#777777", "#777777")).toBe(1);
  });

  it("--line zemin ve yüzeye karşı en az 3:1", () => {
    for (const bg of ["bg", "surface"]) expect(contrast(token("line"), token(bg)), bg).toBeGreaterThanOrEqual(3);
  });

  it("--line-strong yüzey ve yükseltiye karşı en az 3:1", () => {
    for (const bg of ["surface", "raised"]) expect(contrast(token("line-strong"), token(bg)), bg).toBeGreaterThanOrEqual(3);
  });

  it("metin kontrastı bozulmadı (ikincil metin yüzeyde 4.5:1)", () => {
    expect(contrast(token("text-2"), token("surface"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(token("text-3"), token("surface"))).toBeGreaterThanOrEqual(4.5);
  });

  it("izin, sıra sende, hata ve çalışıyor farklı şekillerde", () => {
    const shapes = ["permission", "your_turn", "error", "running"].map((s) => AGENT_LABEL[s as keyof typeof AGENT_LABEL].shape);
    expect(new Set(shapes).size).toBe(4);
  });

  it("izin bekleyen nokta 6 px'ten büyük", () => {
    const m = css.match(/--dot-size-attn:\s*(\d+)px/);
    expect(Number(m?.[1])).toBeGreaterThan(6);
  });
});
