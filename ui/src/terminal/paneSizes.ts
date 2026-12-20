// v3 bölme boyutları: sekme başına bölme oranları (fr). Sürükleme ve klavye aynı saf hesaplamayı kullanır;
// her bölme en az MIN_SHARE kadar yer tutar, toplam bölme sayısına eşit kalır. Oranlar yerelde saklanır.
export const MIN_SHARE = 0.18;
export const PANE_SIZES_KEY = "masa.bolme_oranlari";

/** n bölme için geçerli oranlar; kayıtlı dizi uymuyorsa eşit dağılım. */
export function normalizeSizes(saved: readonly number[] | undefined, n: number): number[] {
  if (!saved || saved.length !== n || saved.some((x) => !Number.isFinite(x) || x <= 0)) return Array.from({ length: n }, () => 1);
  const sum = saved.reduce((a, b) => a + b, 0);
  return saved.map((x) => (x / sum) * n);
}

/** i. ayracı `delta` (bölme biriminde: 1 = bir eşit bölme genişliği) kadar kaydırır. */
export function moveDivider(sizes: readonly number[], i: number, delta: number): number[] {
  if (i < 0 || i >= sizes.length - 1 || !Number.isFinite(delta)) return [...sizes];
  const a = sizes[i];
  const b = sizes[i + 1];
  const pair = a + b;
  const min = Math.min(MIN_SHARE, pair / 2);
  const nextA = Math.min(pair - min, Math.max(min, a + delta));
  const out = [...sizes];
  out[i] = Math.round(nextA * 1000) / 1000;
  out[i + 1] = Math.round((pair - nextA) * 1000) / 1000;
  return out;
}

/** Izgara şablonu: bölme izleri arasına 1 px ayraç izi. */
export function gridTemplate(sizes: readonly number[]): string {
  return sizes.map((f) => `minmax(0, ${f}fr)`).join(" var(--hairline) ");
}

export function readPaneSizes(): Record<string, number[]> {
  try {
    const raw = typeof localStorage === "undefined" ? null : localStorage.getItem(PANE_SIZES_KEY);
    const v = raw ? (JSON.parse(raw) as unknown) : null;
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    const out: Record<string, number[]> = {};
    for (const [k, arr] of Object.entries(v as Record<string, unknown>)) {
      if (Array.isArray(arr) && arr.every((x) => typeof x === "number")) out[k] = arr as number[];
    }
    return out;
  } catch {
    return {};
  }
}

export function writePaneSizes(all: Record<string, number[]>, liveTabs: readonly string[]): void {
  try {
    const keep = Object.fromEntries(Object.entries(all).filter(([k]) => liveTabs.includes(k)));
    if (typeof localStorage !== "undefined") localStorage.setItem(PANE_SIZES_KEY, JSON.stringify(keep));
  } catch {
    /* özel kip ya da dolu: oranlar yalnız bu oturumda kalır */
  }
}
