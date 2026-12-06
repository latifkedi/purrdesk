// Paket B (piyasa, haber, hava): panel verisini güvenle okuyan saf yardımcılar. Veri `unknown` gelir; şekil tutmayan
// alan düşer, değer uydurulmaz. Metinler düz metin düğümü olarak basılır (HTML yok), bağlantı yalnız http/https.
import { isSafeHttpUrl } from "./daemon";

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
const num = (x: unknown): number | null => (typeof x === "number" && Number.isFinite(x) ? x : null);
const str = (x: unknown, cap: number): string => (typeof x === "string" ? x.slice(0, cap) : "");
const list = (x: unknown): unknown[] => (Array.isArray(x) ? x : []);

export interface MarketItem { key: string; label: string; name: string; value: number; change: number | null; spark: number[]; asOf: string; stale: boolean }
export interface MarketGroup { id: string; label: string; note: string; items: MarketItem[] }
export interface NewsItem { title: string; source: string; url: string; publishedAt: string; cat: string; stale: boolean }
export interface NewsSource { name: string; cat: string; ok: boolean; error: string }
export interface NewsCategory { id: string; label: string }
/** Haber toplayıcısının kategorisiz (eski) öğelerinin kategorisi; toplayıcıyla aynı. */
export const DEFAULT_NEWS_CAT = "genel";
export interface WeatherDay { date: string; code: number; tmax: number; tmin: number; precip: number | null }
export interface Weather { location: string; temp: number; code: number; wind: number | null; days: WeatherDay[] }

function parseMarketItems(raw: unknown, cap: number): MarketItem[] {
  const items: MarketItem[] = [];
  for (const r of list(raw).slice(0, cap)) {
    if (!isObj(r)) continue;
    const value = num(r.value);
    const key = str(r.key, 20);
    if (value === null || value <= 0 || !key) continue;
    items.push({
      key, label: str(r.label, 30) || key, name: str(r.name, 40), value, change: num(r.change_pct),
      spark: list(r.spark).map(num).filter((v): v is number => v !== null).slice(-40), asOf: str(r.as_of, 64), stale: r.stale !== false,
    });
  }
  return items;
}

export function parseMarkets(data: unknown): { items: MarketItem[]; notes: string[] } {
  const d = isObj(data) ? data : {};
  return { items: parseMarketItems(d.items, 12), notes: list(d.notes).map((n) => str(n, 120)).filter(Boolean).slice(0, 12) };
}

/** Piyasa sekmeleri (BIST, S&P 500, Kripto, Döviz/Emtia): her grup kendi kalemleriyle; şekil tutmayan grup düşer. */
export function parseMarketGroups(data: unknown): MarketGroup[] {
  const d = isObj(data) ? data : {};
  const out: MarketGroup[] = [];
  for (const g of list(d.groups).slice(0, 6)) {
    if (!isObj(g)) continue;
    const id = str(g.id, 20);
    if (!id || out.some((o) => o.id === id)) continue;
    out.push({ id, label: str(g.label, 24) || id, note: str(g.note, 40), items: parseMarketItems(g.items, 40) });
  }
  return out;
}

export function parseNews(data: unknown): { items: NewsItem[]; sources: NewsSource[]; categories: NewsCategory[] } {
  const d = isObj(data) ? data : {};
  const items: NewsItem[] = [];
  for (const raw of list(d.items).slice(0, 240)) {
    if (!isObj(raw)) continue;
    const title = str(raw.title, 240).trim();
    const url = str(raw.url, 2000);
    if (!title || !isSafeHttpUrl(url)) continue;
    items.push({
      title, source: str(raw.source, 40), url, publishedAt: str(raw.published_at, 40),
      cat: str(raw.cat, 20) || DEFAULT_NEWS_CAT, stale: raw.stale === true,
    });
  }
  const sources = list(d.sources).filter(isObj).slice(0, 30)
    .map((s) => ({ name: str(s.name, 40), cat: str(s.cat, 20) || DEFAULT_NEWS_CAT, ok: s.ok === true, error: str(s.error, 120) }));
  const categories: NewsCategory[] = [];
  for (const c of list(d.categories).slice(0, 8)) {
    const id = isObj(c) ? str(c.id, 20) : "";
    if (id && !categories.some((x) => x.id === id) && isObj(c)) categories.push({ id, label: str(c.label, 24) || id });
  }
  return { items, sources, categories };
}

export function parseWeather(data: unknown): Weather | null {
  const d = isObj(data) ? data : null;
  const cur = d && isObj(d.current) ? d.current : null;
  const temp = cur ? num(cur.temp) : null;
  const code = cur ? num(cur.code) : null;
  if (!d || !cur || temp === null || code === null) return null;
  const days: WeatherDay[] = [];
  for (const raw of list(d.days).slice(0, 4)) {
    if (!isObj(raw)) continue;
    const tmax = num(raw.tmax), tmin = num(raw.tmin), c = num(raw.code);
    if (tmax === null || tmin === null || c === null || typeof raw.date !== "string") continue;
    days.push({ date: raw.date.slice(0, 10), code: c, tmax, tmin, precip: num(raw.precip) });
  }
  if (days.length === 0) return null;
  return { location: str(d.location, 60), temp, code, wind: num(cur.wind), days };
}

/** WMO hava kodu → kısa Türkçe metin; bilinmeyen kod "—" (uydurma yok). */
export function weatherText(code: number): string {
  if (code === 0) return "Açık";
  if (code === 1 || code === 2) return "Az bulutlu";
  if (code === 3) return "Kapalı";
  if (code === 45 || code === 48) return "Sisli";
  if (code >= 51 && code <= 57) return "Çisenti";
  if (code >= 61 && code <= 67) return "Yağmurlu";
  if (code >= 71 && code <= 77) return "Karlı";
  if (code >= 80 && code <= 82) return "Sağanak";
  if (code === 85 || code === 86) return "Kar sağanağı";
  if (code >= 95 && code <= 99) return "Gök gürültülü";
  return "—";
}

export const formatTemp = (t: number): string => `${Math.round(t)}°`;

/** "2026-11-24" → "Sal" (UTC öğle: yerel saat dilimi günü kaydırmaz). Geçersiz → "". */
export function weekdayShort(date: string): string {
  const ms = Date.parse(`${date}T12:00:00Z`);
  if (!Number.isFinite(ms)) return "";
  return new Intl.DateTimeFormat("tr-TR", { weekday: "short", timeZone: "UTC" }).format(new Date(ms));
}

/** Haber saati: bugünse "14:05", değilse "24 Kas 14:05"; yok ya da geçersizse "". */
export function formatNewsTime(iso: string, nowMs: number): string {
  const ms = Date.parse(iso);
  if (!iso || !Number.isFinite(ms)) return "";
  const day = (t: number) => new Date(t).toDateString();
  const hm = new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(ms));
  if (day(ms) === day(nowMs)) return hm;
  return `${new Intl.DateTimeFormat("tr-TR", { day: "numeric", month: "short" }).format(new Date(ms))} ${hm}`;
}

/** Mini çizgi: noktalar 0..w × 0..h kutusunda; en az 2 nokta gerekir, düz seri ortada çizilir. */
export function sparkPoints(values: number[], w = 72, h = 20): string {
  if (values.length < 2) return "";
  const lo = Math.min(...values), hi = Math.max(...values);
  const span = hi - lo;
  return values
    .map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(span === 0 ? h / 2 : h - ((v - lo) / span) * h).toFixed(1)}`)
    .join(" ");
}
