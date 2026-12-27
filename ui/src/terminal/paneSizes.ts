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

/** Kapanan sekmelerin en yeni oranları da durur: "Son düzeni geri yükle" onları yeni sekmelere taşır. */
const KEEP_CLOSED = 30;
export function writePaneSizes(all: Record<string, number[]>, liveTabs: readonly string[]): void {
  try {
    const entries = Object.entries(all);
    const closed = entries.filter(([k]) => !liveTabs.includes(k)).slice(-KEEP_CLOSED);
    const keep = Object.fromEntries([...closed, ...entries.filter(([k]) => liveTabs.includes(k))]);
    if (typeof localStorage !== "undefined") localStorage.setItem(PANE_SIZES_KEY, JSON.stringify(keep));
  } catch {
    /* özel kip ya da dolu: oranlar yalnız bu oturumda kalır */
  }
}

const listeners = new Set<(moved: Record<string, number[]>) => void>();
/** Geri yüklenen sekmelerin oranları (açık Terminaller sayfası da alsın). */
export function onPaneSizesMoved(fn: (moved: Record<string, number[]>) => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** `restore.run` sekmelere yeni kimlik verir (`old_id` eskisidir): kullanıcının ayarladığı bölme oranları yenisine geçer. */
export function movePaneSizes(restored: unknown): void {
  const tabs = (restored as { tabs?: unknown } | null)?.tabs;
  if (!Array.isArray(tabs)) return;
  const all = readPaneSizes();
  const moved: Record<string, number[]> = {};
  for (const x of tabs as { id?: unknown; old_id?: unknown }[]) {
    if (typeof x?.id === "string" && typeof x.old_id === "string" && all[x.old_id]) moved[x.id] = all[x.old_id];
  }
  if (!Object.keys(moved).length) return;
  writePaneSizes({ ...all, ...moved }, Object.keys(moved));
  for (const fn of listeners) fn(moved);
}
