// Adres çubuğu önerileri: açık sekmeler + geçmiş + "ara" satırı. Saf sıralama; ağ yok.
import type { BrowserPageState } from "../lib/store";
import type { BrowserVisit } from "../lib/protocol.gen";
import { isSearchInput } from "./search";
import { normalizeAddressInput, normalizeHost, historyUrl } from "./url";

export type Suggestion =
  | { kind: "tab"; tabId: string; url: string; title: string }
  | { kind: "visit"; url: string; title: string; saved?: boolean }
  | { kind: "go"; url: string; title: string }
  | { kind: "search"; query: string };

export const SUGGEST_MAX = 7;

export const foldText = (s: string) => s.toLocaleLowerCase("tr-TR").replace(/ı/g, "i").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
/** Gösterim: şema ve sondaki / olmadan. */
export const shortUrl = (url: string) => url.replace(/^https?:\/\/(?:www\.)?/i, "").replace(/\/$/, "");

function score(words: string[], url: string, title: string): number {
  const short = foldText(shortUrl(url));
  const name = foldText(title);
  let total = 0;
  for (const w of words) {
    if (short.startsWith(w)) total += 6;
    else if (short.split("/", 1)[0].includes(w)) total += 4;
    else if (name.split(/\s+/).some((x) => x.startsWith(w))) total += 3;
    else if (short.includes(w) || name.includes(w)) total += 1;
    else return 0;
  }
  return total;
}

export function buildSuggestions(
  raw: string,
  tabs: readonly Pick<BrowserPageState, "id" | "url" | "title">[],
  visits: readonly Pick<BrowserVisit, "url" | "title">[],
  currentTabId = "",
  saved: ReadonlySet<string> = new Set(),
): Suggestion[] {
  const query = raw.trim();
  const words = foldText(query.replace(/^https?:\/\/(?:www\.)?/i, "")).split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const seen = new Set<string>();
  const key = (url: string) => { const u = historyUrl(url) || url; return u.includes("?v=") ? shortUrl(u) : shortUrl(u).toLowerCase(); };
  const found: { s: number; item: Suggestion }[] = [];
  for (const p of tabs) {
    if (p.id === currentTabId || !p.url) continue;
    const s = score(words, p.url, p.title);
    if (s > 0 && !seen.has(key(p.url))) {
      seen.add(key(p.url));
      found.push({ s: s + 2, item: { kind: "tab", tabId: p.id, url: p.url, title: p.title } });
    }
  }
  const visitCount = new Map<string, number>();
  for (const v of visits) visitCount.set(key(v.url), (visitCount.get(key(v.url)) ?? 0) + 1);
  for (const v of visits) {
    if (seen.has(key(v.url))) continue;
    const s = score(words, v.url, v.title);
    if (s <= 0) continue;
    seen.add(key(v.url));
    const star = saved.has(v.url);
    found.push({
      s: s + (star ? 3 : Math.min(2, (visitCount.get(key(v.url)) ?? 1) * 0.5)),
      item: { kind: "visit", url: v.url, title: v.title, ...(star ? { saved: true } : {}) },
    });
  }
  found.sort((a, b) => b.s - a.s);
  const search = isSearchInput(query);
  const head: Suggestion[] = [];
  if (search) head.push({ kind: "search", query });
  else {
    const norm = normalizeAddressInput(query);
    if (norm.ok) head.push({ kind: "go", url: norm.url, title: normalizeHost(norm.url) });
  }
  const tail: Suggestion[] = search || /[/:@\\]/.test(query) ? [] : [{ kind: "search", query }];
  const rest = found.map((f) => f.item).filter((i) => head[0]?.kind !== "go" || i.kind === "tab" || key((i as { url: string }).url) !== key(head[0].url));
  return [...head, ...rest.slice(0, SUGGEST_MAX - head.length - tail.length), ...tail];
}
