// Yer imleri: kullanıcı yıldıza basınca eklenir; Purrdesk ayarlarında (bu bilgisayarda) durur, ajanla paylaşılmaz.
import { isLocalPageUrl, isSafeHttpUrl } from "../lib/daemon";
import { containsForbiddenLocalPath, sanitizeTitle } from "./url";

export const BROWSER_BOOKMARKS_KEY = "browser_bookmarks";
export const BOOKMARK_MAX = 100;
export interface Bookmark { url: string; title: string }

const valid = (url: unknown): url is string =>
  typeof url === "string" && url.length <= 2048 && (isSafeHttpUrl(url) || isLocalPageUrl(url)) && !containsForbiddenLocalPath(url);

/** Ayardaki liste; bozuk ya da açılamayacak satır atlanır. */
export function readBookmarks(settings: Record<string, unknown>): Bookmark[] {
  const raw = settings[BROWSER_BOOKMARKS_KEY];
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: Bookmark[] = [];
  for (const x of raw as Partial<Bookmark>[]) {
    if (!x || !valid(x.url) || seen.has(x.url)) continue;
    seen.add(x.url);
    out.push({ url: x.url, title: sanitizeTitle(typeof x.title === "string" ? x.title : "") });
    if (out.length >= BOOKMARK_MAX) break;
  }
  return out;
}

/** Varsa çıkarır, yoksa sona ekler; liste doluysa null. */
export function toggledBookmarks(list: readonly Bookmark[], url: string, title: string): Bookmark[] | null {
  if (list.some((b) => b.url === url)) return list.filter((b) => b.url !== url);
  if (!valid(url) || list.length >= BOOKMARK_MAX) return null;
  return [...list, { url, title: sanitizeTitle(title) }];
}
