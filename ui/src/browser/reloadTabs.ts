// Dil değişince (ya da arayüz dosyası yeniden yüklenince) pencere yenilenir ve açık tarayıcı sekmeleri yalnız bellekte
// durduğu için kaybolurdu; kabuktaki görünümleri de sahipsiz kalırdı. Yenilenmeden hemen önce sekmeler bu pencerenin
// oturum deposuna yazılır, açılışta aynı kimlik ve düzenle geri alınıp silinir. Kayıtsız sekmenin adresi yazılmaz.
import type { BrowserPageState } from "../lib/store";

const KEY = "masa.sekme_yenileme";
/** Bundan eski kayıt yenilemeden kalmamıştır. */
const MAX_AGE_MS = 60_000;

type Stash = { at: number; panes: { id: string; active: string; tabs: BrowserPageState[] }[]; dropped: string[] };

const tabsOf = (pane: BrowserPageState): BrowserPageState[] => (pane.tabs?.length ? pane.tabs : [pane]);

export function stashTabs(pages: readonly BrowserPageState[], now = Date.now()): void {
  try {
    if (pages.length === 0) return;
    const stash: Stash = { at: now, panes: [], dropped: [] };
    for (const pane of pages) {
      const all = tabsOf(pane);
      const keep = all.filter((p) => !p.incognito);
      stash.dropped.push(...all.filter((p) => p.incognito).map((p) => p.id));
      if (keep.length === 0) continue;
      const want = pane.activeTabId ?? pane.id;
      stash.panes.push({ id: pane.id, active: keep.some((p) => p.id === want) ? want : keep[0].id,
        tabs: keep.map((p) => { const { tabs: _t, activeTabId: _a, ...rest } = p; void _t; void _a; return rest; }) });
    }
    sessionStorage.setItem(KEY, JSON.stringify(stash));
  } catch { /* depo kapalı: sekmeler eskisi gibi kapanır */ }
}

let dropped: string[] = [];
/** Yenilenmeden önce kabukta kalan ama geri açılmayan (kayıtsız) sekmeler; kabuktan kapatılmaları için bir kez verilir. */
export function takeDroppedTabs(): string[] {
  const out = dropped;
  dropped = [];
  return out;
}

const isTab = (x: unknown): x is BrowserPageState => {
  const p = x as Partial<BrowserPageState> | null;
  return !!p && typeof p.id === "string" && /^p\d+$/.test(p.id) && typeof p.url === "string" && p.incognito === false;
};

export function takeTabs(now = Date.now()): BrowserPageState[] {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return [];
    sessionStorage.removeItem(KEY);
    const stash = JSON.parse(raw) as Stash;
    if (!stash || typeof stash.at !== "number" || Math.abs(now - stash.at) > MAX_AGE_MS || !Array.isArray(stash.panes)) return [];
    dropped = (Array.isArray(stash.dropped) ? stash.dropped : []).filter((x) => typeof x === "string");
    const out: BrowserPageState[] = [];
    for (const pane of stash.panes) {
      const tabs = (Array.isArray(pane?.tabs) ? pane.tabs : []).filter(isTab)
        .map((p) => ({ ...p, loading: false, canGoBack: false, canGoForward: false, blocked: null, error: null, redirectChain: [] }));
      const active = tabs.find((p) => p.id === pane.active) ?? tabs[0];
      if (active && typeof pane.id === "string") out.push({ ...active, id: pane.id, activeTabId: active.id, tabs });
    }
    return out;
  } catch {
    return [];
  }
}

/** Sekme kimlikleri yenilemeden sonra 1'den başlar: geri gelen en büyük sıradan devam edilir. */
export function lastTabNumber(pages: readonly BrowserPageState[]): number {
  return Math.max(0, ...pages.flatMap((pane) => [pane.id, ...tabsOf(pane).map((p) => p.id)]).map((id) => Number(/^p(\d+)$/.exec(id)?.[1] ?? 0)));
}
