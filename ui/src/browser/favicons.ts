// Site simgeleri yalnız bellekte durur (alan adı → data:image/png). Sekme, öneri, geçmiş ve başlangıç sayfası paylaşır.
import { normalizeHost } from "./url";

const MAX = 120;
const icons = new Map<string, string>();

export const isFaviconData = (v: unknown): v is string =>
  typeof v === "string" && v.length <= 90_000 && /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(v);

export function rememberFavicon(url: string, data: string): void {
  const host = normalizeHost(url);
  if (!host || !isFaviconData(data)) return;
  icons.delete(host);
  icons.set(host, data);
  if (icons.size > MAX) icons.delete(icons.keys().next().value as string);
}

export const faviconFor = (url: string): string | null => icons.get(normalizeHost(url)) ?? null;
export const forgetFavicons = () => icons.clear();
