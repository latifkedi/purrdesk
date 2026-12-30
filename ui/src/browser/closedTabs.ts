// Kapanan sekmeler (bellekte) ve son oturumun sekmeleri (yerel depoda). Kayıtsız, hariç tutulan ve giriş sayfası
// hiçbirine girmez; adresler geçmişteki gibi ?sorgu ve #parça olmadan saklanır.
import { isSafeHttpUrl } from "../lib/daemon";
import type { BrowserPageState } from "../lib/store";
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

export function forgetSessionTabs(): void {
  previous = [];
  try { localStorage.removeItem(LAST_SESSION_KEY); sessionStorage.setItem(LAST_SESSION_KEY, "[]"); } catch { /* depo kapalı */ }
}

/** Alan adı hariç tutulunca eski izleri de silinir (geçmiş kayıtları gibi). */
export function dropSessionTabs(excluded: (url: string) => boolean): void {
  previous = lastSessionTabs().filter((x) => !excluded(x.url));
  try {
    sessionStorage.setItem(LAST_SESSION_KEY, JSON.stringify(previous));
    const raw: unknown = JSON.parse(localStorage.getItem(LAST_SESSION_KEY) ?? "[]");
    if (Array.isArray(raw)) localStorage.setItem(LAST_SESSION_KEY, JSON.stringify(raw.filter((x) => !excluded(String(x?.url ?? "")))));
  } catch { /* depo kapalı */ }
}

export const resetSessionTabsForTest = () => { previous = null; sessionStorage.removeItem(LAST_SESSION_KEY); };
