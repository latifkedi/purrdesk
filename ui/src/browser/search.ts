// Adres çubuğu aynı zamanda arama kutusudur: yazılan şey adrese benzemiyorsa seçili arama motorunda aranır.
// Saf işlevler. Yerel yol, kimlik bilgisi taşıyan ya da desteklenmeyen şemalı girdi ASLA arama motoruna gitmez.
import { t } from "../lib/dil";
import { containsForbiddenLocalPath, normalizeAddressInput } from "./url";

export const BROWSER_SEARCH_ENGINE_KEY = "browser_search_engine";

export const SEARCH_ENGINES = [
  { id: "google", label: "Google", inTr: "Google'da", base: "https://www.google.com/search?q=" },
  { id: "duckduckgo", label: "DuckDuckGo", inTr: "DuckDuckGo'da", base: "https://duckduckgo.com/?q=" },
  { id: "bing", label: "Bing", inTr: "Bing'de", base: "https://www.bing.com/search?q=" },
] as const;
export type SearchEngineId = (typeof SEARCH_ENGINES)[number]["id"];

export function getSearchEngine(settings: Record<string, unknown>): (typeof SEARCH_ENGINES)[number] {
  return SEARCH_ENGINES.find((e) => e.id === settings[BROWSER_SEARCH_ENGINE_KEY]) ?? SEARCH_ENGINES[0];
}

const SEARCH_MAX = 400;
const HOST_PORT = /^(?:[a-z0-9-]+\.[a-z0-9.-]*|localhost):\d+(?:[/?#]|$)/i;

/** Girdi arama sorgusu mu? Değilse adres olarak doğrulanır (ve gerekirse adres hatası verir). */
export function isSearchInput(raw: string): boolean {
  const s = raw.trim();
  if (!s) return false;
  if (containsForbiddenLocalPath(s) || /[\\]/.test(s)) return false;
  if (s.startsWith("?")) return s.length > 1;
  if (/^https?:/i.test(s) || s.startsWith("/")) return false;
  const hasSpace = /\s/.test(s);
  // `kullanıcı:parola@site` arama motoruna sızmasın.
  if (/^[^\s/]+:[^\s/]+@/.test(s)) return false;
  if (hasSpace) return true;
  if (HOST_PORT.test(s) || /^localhost(?:[/?#]|$)/i.test(s) || s.startsWith("[")) return false;
  if (/^[a-z][a-z0-9+.-]*:/i.test(s)) return false; // şema: desteklenmeyenler adres hatası verir
  const host = s.split(/[/?#]/, 1)[0];
  if (/^\d+(?:[.,]\d+)*$/.test(host)) return host.split(".").length !== 4; // 3.14 arama, 1.2.3.4 adres
  return !/^[^\s.]+(?:\.[^\s.]+)+\.?$/.test(host);
}

export function searchUrl(query: string, base: string = SEARCH_ENGINES[0].base): string {
  return base + encodeURIComponent(query.trim().replace(/^\?\s*/, "").slice(0, SEARCH_MAX));
}

/** Adres çubuğuna yazılanı gidilecek adrese çevirir. */
export function resolveAddressInput(raw: string, settings: Record<string, unknown>): ReturnType<typeof normalizeAddressInput> {
  if (isSearchInput(raw)) return { ok: true, url: searchUrl(raw, getSearchEngine(settings).base) };
  return normalizeAddressInput(raw);
}

/** http://localhost:5173 gibi bu bilgisayarın adresi mi? Uygulama içinde açılmaz; kullanıcıya nedeni söylenir. */
export function isLoopbackUrl(raw: string): boolean {
  const s = raw.trim();
  try {
    const u = new URL(/^https?:\/\//i.test(s) ? s : `http://${s}`);
    const h = u.hostname.toLowerCase();
    return h === "localhost" || h.endsWith(".localhost") || /^127\.\d+\.\d+\.\d+$/.test(h) || h === "[::1]" || h === "0.0.0.0";
  } catch {
    return false;
  }
}

export const loopbackMessage = (copied = false) => copied
  ? t("Bu bilgisayardaki adresler (localhost) güvenlik için Purrdesk içinde açılmaz. Adres panoya kopyalandı; kendi tarayıcına yapıştır.",
    "Addresses on this computer (localhost) aren't opened inside Purrdesk for safety. The address was copied; paste it into your own browser.")
  : t("Bu bilgisayardaki adresler (localhost) güvenlik için Purrdesk içinde açılmaz; kendi tarayıcında aç.",
    "Addresses on this computer (localhost) aren't opened inside Purrdesk for safety; open it in your own browser.");
