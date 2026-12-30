// Site başına yakınlaştırma (yalnız %100'den farklı olanlar, bu bilgisayarda). Kayıtsız sekme okumaz da yazmaz da.
import { normalizeHost } from "./url";

const KEY = "masa.tarayici_yakinlastirma";
const MAX = 200;

function read(): Record<string, number> {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw as Record<string, number> : {};
  } catch {
    return {};
  }
}

export function siteZoom(url: string): number {
  const z = read()[normalizeHost(url)];
  return typeof z === "number" && z >= 0.5 && z <= 3 ? z : 1;
}

export function rememberSiteZoom(url: string, zoom: number): void {
  const host = normalizeHost(url);
  if (!host) return;
  const all = read();
  delete all[host];
  if (zoom !== 1) all[host] = zoom;
  const keys = Object.keys(all);
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX))) delete all[k];
  try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* depo kapalı */ }
}

export function forgetSiteZoom(excluded?: (host: string) => boolean): void {
  try {
    if (!excluded) return localStorage.removeItem(KEY);
    localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(Object.entries(read()).filter(([h]) => !excluded(h)))));
  } catch { /* depo kapalı */ }
}
