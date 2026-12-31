import { describe, expect, it } from "vitest";
import { addPane, movePane, nudgePane, parseLayout, reconcile, removePane, setShape, shapeOf } from "./layout";
import type { Layout } from "./layout";
import { bestSplit, boxes, chain, countLeaves, dividers, dropAt, dropBox, parseShape, setRatio } from "./tiles";
import type { Shape } from "./tiles";

const one = (panes = ["a"]): Layout => ({ tabs: [{ id: "t", name: "", dir: "cols", panes, focus: panes[0] }] });
const areas = (l: Layout) => Object.fromEntries(boxes(shapeOf(l.tabs[0])).map((b, i) => [l.tabs[0].panes[i], [b.x, b.y, b.w, b.h].map((v) => Math.round(v * 100))]));

describe("bölme dizilimi", () => {
  it("yeni bölme yerini kendi seçer: yan yana, sonra alt alta, sonra 2x2; dar alanda alt alta başlar", () => {
    let l = one();
    for (const id of ["b", "c", "d"]) l = addPane(l, "t", id);
    expect(areas(l)).toEqual({ a: [0, 0, 50, 50], d: [0, 50, 50, 50], b: [50, 0, 50, 50], c: [50, 50, 50, 50] });
    expect(areas(addPane(one(), "t", "b", 0.7))).toEqual({ a: [0, 0, 100, 50], b: [0, 50, 100, 50] });
    expect(bestSplit(0, 1.7)).toEqual({ index: 0, side: "right" });
  });

  it("sürükleyip kenara bırakınca oraya yaslanır, ortaya bırakınca yer değiştirir, dış kenarda bütün boyu kaplar", () => {
    let l = one();
    for (const id of ["b", "c"]) l = addPane(l, "t", id);
    expect(areas(l)).toEqual({ a: [0, 0, 50, 100], b: [50, 0, 50, 50], c: [50, 50, 50, 50] });
    expect(areas(movePane(l, "t", "a", { index: 2, side: "bottom" }))).toEqual({ b: [0, 0, 100, 50], c: [0, 50, 100, 25], a: [0, 75, 100, 25] });
    expect(areas(movePane(l, "t", "a", { index: 1, side: "swap" }))).toEqual({ b: [0, 0, 50, 100], a: [50, 0, 50, 50], c: [50, 50, 50, 50] });
    expect(areas(movePane(l, "t", "c", { index: -1, side: "top" }))).toEqual({ c: [0, 0, 100, 33], a: [0, 33, 50, 67], b: [50, 33, 50, 67] });
    expect(movePane(l, "t", "a", { index: 0, side: "left" })).toBe(l);
    expect(areas(nudgePane(l, "t", "a", "right")).a).toEqual([50, 0, 50, 50]);
    expect(nudgePane(l, "t", "a", "left")).toBe(l);
  });

  it("bölme kapanınca komşusu yerini doldurur; oranlar ve dizilim kayıttan döner, bozuk kayıt eşit dizilir", () => {
    let l = one();
    for (const id of ["b", "c"]) l = addPane(l, "t", id);
    l = setShape(l, "t", setRatio(shapeOf(l.tabs[0]), "", 0.7));
    expect(areas(l).a).toEqual([0, 0, 70, 100]);
    expect(parseLayout(JSON.parse(JSON.stringify(l)))).toEqual(l);
    expect(areas(removePane(l, "b"))).toEqual({ a: [0, 0, 70, 100], c: [70, 0, 30, 100] });
    expect(areas(reconcile(l, ["b", "c"]))).toEqual({ b: [0, 0, 100, 50], c: [0, 50, 100, 50] });
    for (const bad of [{ d: "x" }, 5, "a", { d: "cols", r: 0.5, a: 0, b: 0 }]) {
      expect(parseLayout({ tabs: [{ id: "t", dir: "rows", panes: ["a", "b", "c"], shape: bad }] }).tabs[0].shape).toBeUndefined();
    }
    expect(boxes(chain("rows", 3)).map((b) => Math.round(b.h * 100))).toEqual([33, 33, 33]);
    expect(parseShape({ d: "cols", r: 9, a: 0, b: 0 }, 2)).toMatchObject({ r: 0.85 });
  });

  it("sürüklerken kapanan bölmenin yerine bırakmak düzeni bozmaz", () => {
    const l = addPane(one(), "t", "b");
    expect(movePane(l, "t", "a", { index: 2, side: "swap" })).toBe(l);
    expect(movePane(l, "t", "a", { index: 3, side: "left" })).toBe(l);
  });

  it("bırakma yeri: kenar, orta, dış kenar ve alan dışı; önizleme kaplayacağı yerdir", () => {
    const s: Shape = { d: "cols", r: 0.5, a: 0, b: 0 };
    expect(countLeaves(s)).toBe(2);
    expect(dropAt(s, 250, 300, 1000, 600)).toEqual({ index: 0, side: "swap" });
    expect(dropAt(s, 520, 300, 1000, 600)).toEqual({ index: 1, side: "left" });
    expect(dropAt(s, 750, 560, 1000, 600)).toEqual({ index: 1, side: "bottom" });
    expect(dropAt(s, 5, 300, 1000, 600)).toEqual({ index: -1, side: "left" });
    expect(dropAt(s, -4, 300, 1000, 600)).toBeNull();
    expect(dropBox(s, { index: 1, side: "bottom" })).toEqual({ x: 0.5, y: 0.5, w: 0.5, h: 0.5 });
    expect(dividers({ d: "cols", r: 0.5, a: 0, b: { d: "rows", r: 0.4, a: 0, b: 0 } }).map((d) => [d.path, d.dir])).toEqual([["", "cols"], ["b", "rows"]]);
  });
});
