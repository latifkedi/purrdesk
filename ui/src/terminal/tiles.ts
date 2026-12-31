// Bölme dizilimi: iç içe ikiye bölünen alanlar (Windows'ta pencere yaslama gibi). Yapraklar soldan sağa `Tab.panes` sırasındadır;
// dizilim yalnız biçimi tutar (kimlik yok), bu yüzden geri yüklenen ya da değişen terminallerde de geçerli kalır. Saf işlevler.
import type { SplitDir } from "./layout";

/** 0: tek bölme. Dal: `d` yönünde ikiye bölünür, `r` ilk parçanın payıdır. */
export type Shape = 0 | { d: SplitDir; r: number; a: Shape; b: Shape };
export type Side = "left" | "right" | "top" | "bottom";
export interface Box { x: number; y: number; w: number; h: number }
/** Ayraç: `path` dala giden yol ("a"/"b" harfleri), `box` bölünen alan. */
export interface Divider { path: string; dir: SplitDir; ratio: number; box: Box }

export const MIN_RATIO = 0.15;
const clampRatio = (r: number) => Math.round(Math.min(1 - MIN_RATIO, Math.max(MIN_RATIO, r)) * 1000) / 1000;

export function countLeaves(s: Shape): number {
  return s === 0 ? 1 : countLeaves(s.a) + countLeaves(s.b);
}

/** Aynı yönde eşit n bölme (eski düzenlerin biçimi). */
export function chain(d: SplitDir, n: number): Shape {
  return n <= 1 ? 0 : { d, r: Math.round(1000 / n) / 1000, a: 0, b: chain(d, n - 1) };
}

/** Kayıttan okur; bozuk ya da `n` bölmeye uymayan dizilim için null. */
export function parseShape(raw: unknown, n: number): Shape | null {
  const read = (v: unknown, depth: number): Shape | null => {
    if (v === 0) return 0;
    if (!v || typeof v !== "object" || depth > 4) return null;
    const o = v as Record<string, unknown>;
    if ((o.d !== "cols" && o.d !== "rows") || typeof o.r !== "number" || !Number.isFinite(o.r)) return null;
    const a = read(o.a, depth + 1);
    const b = read(o.b, depth + 1);
    return a === null || b === null ? null : { d: o.d, r: clampRatio(o.r), a, b };
  };
  const s = read(raw, 0);
  return s !== null && countLeaves(s) === n ? s : null;
}

const part = (box: Box, s: Exclude<Shape, 0>): [Box, Box] => (s.d === "cols"
  ? [{ ...box, w: box.w * s.r }, { ...box, x: box.x + box.w * s.r, w: box.w * (1 - s.r) }]
  : [{ ...box, h: box.h * s.r }, { ...box, y: box.y + box.h * s.r, h: box.h * (1 - s.r) }]);

const FULL: Box = { x: 0, y: 0, w: 1, h: 1 };
export function boxes(s: Shape, box: Box = FULL): Box[] {
  if (s === 0) return [box];
  const [a, b] = part(box, s);
  return [...boxes(s.a, a), ...boxes(s.b, b)];
}

export function dividers(s: Shape, box: Box = FULL, path = ""): Divider[] {
  if (s === 0) return [];
  const [a, b] = part(box, s);
  return [{ path, dir: s.d, ratio: s.r, box }, ...dividers(s.a, a, `${path}a`), ...dividers(s.b, b, `${path}b`)];
}

export function setRatio(s: Shape, path: string, r: number): Shape {
  if (s === 0) return s;
  if (!path) return { ...s, r: clampRatio(r) };
  return path[0] === "a" ? { ...s, a: setRatio(s.a, path.slice(1), r) } : { ...s, b: setRatio(s.b, path.slice(1), r) };
}

/** i. yaprağı kaldırır, komşusu yerini doldurur. */
export function removeLeaf(s: Shape, i: number): Shape {
  if (s === 0) return s;
  const n = countLeaves(s.a);
  if (i < n) return s.a === 0 ? s.b : { ...s, a: removeLeaf(s.a, i) };
  return s.b === 0 ? s.a : { ...s, b: removeLeaf(s.b, i - n) };
}

/** i. yaprağın `side` yanına yeni yaprak açar. */
export function splitLeaf(s: Shape, i: number, side: Side): Shape {
  if (s === 0) return { d: side === "left" || side === "right" ? "cols" : "rows", r: 0.5, a: 0, b: 0 };
  const n = countLeaves(s.a);
  return i < n ? { ...s, a: splitLeaf(s.a, i, side) } : { ...s, b: splitLeaf(s.b, i - n, side) };
}

/** Bütün alanın kenarına yaslar: yeni yaprak ilk ya da son sıradadır. */
export function dockLeaf(s: Shape, side: Side): Shape {
  const first = side === "left" || side === "top";
  const r = first ? 1 / (countLeaves(s) + 1) : 1 - 1 / (countLeaves(s) + 1);
  return { d: side === "left" || side === "right" ? "cols" : "rows", r: clampRatio(r), a: first ? 0 : s, b: first ? s : 0 };
}

/** Yeni bölmenin en uygun yeri: en geniş bölme uzun kenarından ikiye bölünür (eşitse sondaki). `aspect`: alanın eni / boyu. */
export function bestSplit(s: Shape, aspect: number): { index: number; side: Side } {
  const all = boxes(s);
  let index = 0;
  all.forEach((b, i) => { if (b.w * b.h >= all[index].w * all[index].h - 0.001) index = i; });
  // Terminal satırı geniş ister: yalnız belirgin biçimde yatay olan bölme yan yana ayrılır.
  return { index, side: (all[index].w * aspect) / all[index].h > 1.2 ? "right" : "bottom" };
}

/** Sürüklenen bölmenin bırakılacağı yer: bölmenin kenarı, ortası (yer değiştirme) ya da bütün alanın kenarı. */
export type Drop = { index: number; side: Side | "swap" } | { index: -1; side: Side };
export function dropAt(s: Shape, x: number, y: number, w: number, h: number): Drop | null {
  if (x < 0 || y < 0 || x > w || y > h) return null;
  const rim = 14;
  if (x < rim) return { index: -1, side: "left" };
  if (x > w - rim) return { index: -1, side: "right" };
  if (y < rim) return { index: -1, side: "top" };
  if (y > h - rim) return { index: -1, side: "bottom" };
  const all = boxes(s);
  const index = all.findIndex((b) => x >= b.x * w && x <= (b.x + b.w) * w && y >= b.y * h && y <= (b.y + b.h) * h);
  if (index < 0) return null;
  const b = all[index];
  const fx = (x / w - b.x) / b.w;
  const fy = (y / h - b.y) / b.h;
  const near: [number, Side][] = [[fx, "left"], [1 - fx, "right"], [fy, "top"], [1 - fy, "bottom"]];
  const [dist, side] = near.reduce((m, c) => (c[0] < m[0] ? c : m));
  return { index, side: dist < 0.28 ? side : "swap" };
}

/** Bırakınca kaplanacak alan (önizleme). */
export function dropBox(s: Shape, drop: Drop): Box {
  if (drop.index < 0) {
    const r = 1 / (countLeaves(s) + 1);
    return drop.side === "left" ? { x: 0, y: 0, w: r, h: 1 } : drop.side === "right" ? { x: 1 - r, y: 0, w: r, h: 1 }
      : drop.side === "top" ? { x: 0, y: 0, w: 1, h: r } : { x: 0, y: 1 - r, w: 1, h: r };
  }
  const b = boxes(s)[drop.index];
  return drop.side === "left" ? { ...b, w: b.w / 2 } : drop.side === "right" ? { ...b, x: b.x + b.w / 2, w: b.w / 2 }
    : drop.side === "top" ? { ...b, h: b.h / 2 } : drop.side === "bottom" ? { ...b, y: b.y + b.h / 2, h: b.h / 2 } : b;
}
