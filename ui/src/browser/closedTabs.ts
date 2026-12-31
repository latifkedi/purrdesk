// Kapanan sekmeler (bellekte) ve son oturumun sekmeleri (yerel depoda). Kayıtsız, hariç tutulan ve giriş sayfası
// hiçbirine girmez; adresler geçmişteki gibi ?sorgu ve #parça olmadan saklanır.
import { isSafeHttpUrl } from "../lib/daemon";
import type { BrowserPageState } from "../lib/store";
import { faviconFor } from "./favicons";
import { MAX_BROWSER_TABS } from "./ipc";
import { takeTabs } from "./reloadTabs";
import { containsForbiddenLocalPath, isAuthPath, sanitizeTitle, stripQueryFragment } from "./url";

export interface SavedTab { url: string; title: string }

export const CLOSED_MAX = 12;
export const LAST_SESSION_KEY = "masa.tarayici_son_oturum";

const saveable = (p: Pick<BrowserPageState, "url" | "incognito" | "excluded">) =>
  Boolean(p.url) && !p.incognito && !p.excluded && isSafeHttpUrl(p.url) && !containsForbiddenLocalPath(p.url) && !isAuthPath(p.url);

/** Kapanan sekme (tam adresiyle, yalnız bellekte) listenin başına geçer; aynı adres bir kez durur. */
export function pushClosed(list: readonly SavedTab[], p: BrowserPageState): SavedTab[] {
  if (!saveable(p)) return [...list];
  return [{ url: p.url, title: sanitizeTitle(p.title) }, ...list.filter((x) => x.url !== p.url)].slice(0, CLOSED_MAX);
}

let previous: SavedTab[] | null = null;
/** Bu açılıştan önceki oturumun sekmeleri; ilk okumadan sonra bellekte durur (yeni yazımlar onu ezmez). */
export function lastSessionTabs(): SavedTab[] {
  if (previous) return previous;
  previous = [];
  try {
    const text = sessionStorage.getItem(LAST_SESSION_KEY) ?? localStorage.getItem(LAST_SESSION_KEY) ?? "[]";
    sessionStorage.setItem(LAST_SESSION_KEY, text); // pencere yenilenirse açık sekmeler "önceki oturum" sanılmasın
    const raw: unknown = JSON.parse(text);
    if (Array.isArray(raw)) {
      previous = raw.filter((x): x is SavedTab => typeof x?.url === "string" && typeof x?.title === "string")
        .filter((x) => saveable({ url: x.url, incognito: false, excluded: false })).slice(0, 10);
    }
  } catch { /* depo kapalı ya da bozuk: öneri çıkmaz */ }
  return previous;
}

/** Önceki oturum bir kez geri açılır; açılınca öneri kalkar. */
export function takeLastSession(): SavedTab[] {
  const out = lastSessionTabs();
  previous = [];
  try { sessionStorage.setItem(LAST_SESSION_KEY, "[]"); } catch { /* depo kapalı */ }
  return out;
}

export function saveSessionTabs(tabs: readonly BrowserPageState[]): void {
  lastSessionTabs(); // önce eskisi okunsun
  try {
    const out = tabs.filter(saveable).map((p) => ({ url: stripQueryFragment(p.url), title: sanitizeTitle(p.title) }));
    // Son sekme de kapatıldıysa eski liste durur: "geri aç" bir sonraki açılışta da işe yarasın.
    if (out.length > 0) localStorage.setItem(LAST_SESSION_KEY, JSON.stringify(out));
  } catch { /* depo kapalı */ }
}

/** Açık tarayıcı bölmeleri, kimlikleriyle: uygulama yeniden açılınca düzendeki yerlerine dönerler. Kapanan bölme kayıttan da çıkar. */
export const PANES_KEY = "masa.tarayici_bolmeler";
type SavedPane = { id: string; active: string; tabs: (SavedTab & { id: string })[] };

export function saveSessionPanes(pages: readonly BrowserPageState[]): void {
  try {
    const out: SavedPane[] = pages.map((pane) => ({
      id: pane.id, active: pane.activeTabId ?? pane.id,
      tabs: (pane.tabs?.length ? pane.tabs : [pane]).filter(saveable).map((p) => ({ id: p.id, url: stripQueryFragment(p.url), title: sanitizeTitle(p.title) })),
    })).filter((pane) => pane.tabs.length > 0);
    localStorage.setItem(PANES_KEY, JSON.stringify(out));
  } catch { /* depo kapalı */ }
}

const PAGE_ID = /^p\d+$/;
/** Pencere açılırken: yenilenen pencerenin sekmeleri, yoksa önceki açılışın bölmeleri. Sayfa ancak bölme ekrana gelince yüklenir. */
export function openingPanes(): BrowserPageState[] {
  const kept = takeTabs();
  if (kept.length > 0) return kept;
  const out: BrowserPageState[] = [];
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(PANES_KEY) ?? "[]");
    const seen = new Set<string>();
    let count = 0;
    for (const pane of Array.isArray(raw) ? raw as Partial<SavedPane>[] : []) {
      if (typeof pane?.id !== "string" || !PAGE_ID.test(pane.id) || out.some((p) => p.id === pane.id)) continue;
      const tabs: BrowserPageState[] = [];
      for (const x of Array.isArray(pane.tabs) ? pane.tabs : []) {
        if (typeof x?.id !== "string" || !PAGE_ID.test(x.id) || seen.has(x.id) || typeof x.url !== "string" || typeof x.title !== "string") continue;
        if (count >= MAX_BROWSER_TABS || !saveable({ url: x.url, incognito: false, excluded: false })) continue;
        seen.add(x.id);
        count += 1;
        tabs.push({
          id: x.id, url: x.url, title: x.title, loading: false, canGoBack: false, canGoForward: false, incognito: false, excluded: false,
          shared: false, shareDesired: true, hasKasaEntry: false, hasPasswordField: false, sharedOrigin: null, sharedExpiresAt: null,
          muted: false, crashed: null, blocked: null, error: null, visitId: null, visitStartedAt: null, redirectChain: [], favicon: faviconFor(x.url),
        });
      }
      const active = tabs.find((p) => p.id === pane.active) ?? tabs[0];
      if (active) out.push({ ...active, id: pane.id, activeTabId: active.id, tabs });
    }
  } catch { return []; }
  if (out.length > 0) takeLastSession(); // zaten açıldılar: "son oturum" diye bir daha önerilmez
  return out;
}

export function forgetSessionTabs(): void {
  previous = [];
  try { localStorage.removeItem(PANES_KEY); localStorage.removeItem(LAST_SESSION_KEY); sessionStorage.setItem(LAST_SESSION_KEY, "[]"); } catch { /* depo kapalı */ }
}

/** Alan adı hariç tutulunca eski izleri de silinir (geçmiş kayıtları gibi). */
export function dropSessionTabs(excluded: (url: string) => boolean): void {
  previous = lastSessionTabs().filter((x) => !excluded(x.url));
  try {
    sessionStorage.setItem(LAST_SESSION_KEY, JSON.stringify(previous));
    const raw: unknown = JSON.parse(localStorage.getItem(LAST_SESSION_KEY) ?? "[]");
    if (Array.isArray(raw)) localStorage.setItem(LAST_SESSION_KEY, JSON.stringify(raw.filter((x) => !excluded(String(x?.url ?? "")))));
    const panes: unknown = JSON.parse(localStorage.getItem(PANES_KEY) ?? "[]");
    if (Array.isArray(panes)) {
      localStorage.setItem(PANES_KEY, JSON.stringify((panes as SavedPane[]).map((p) => ({ ...p, tabs: (p?.tabs ?? []).filter((x) => !excluded(String(x?.url ?? ""))) }))));
    }
  } catch { /* depo kapalı */ }
}

export const resetSessionTabsForTest = () => { previous = null; sessionStorage.removeItem(LAST_SESSION_KEY); };
