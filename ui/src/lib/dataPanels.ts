// F3-1: toplayıcı panelleri (data/panels/<ad>.json) için saf yardımcılar. Sözleşme: docs/gelistirici/paneller.md.
import type { DailyBrief, DataPanel } from "./protocol.gen";

export const DAILY_BRIEF_PANEL = "gunluk-bakis";
const ROW_CAP = 8;
const TEXT_CAP = 160;

/** Daemon bayatlığı olayla bildirir; olay gelmese de istemci saatine göre bayatlar (Ö14: yalnız o kart). */
export function panelStale(panel: DataPanel, nowMs: number): boolean {
  if (panel.stale !== false || panel.generated_at == null) return true;
  return nowMs - panel.generated_at > panel.stale_after_s * 1000;
}

export function upsertPanel(list: DataPanel[], panel: DataPanel): DataPanel[] {
  return list.some((p) => p.name === panel.name) ? list.map((p) => (p.name === panel.name ? panel : p)) : [...list, panel];
}

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);

/** Günlük Bakış paneli olayı eski kartı da tazeler; şekil tutmazsa dokunulmaz. */
export function briefFromPanel(panel: DataPanel): DailyBrief | null {
  const d = panel.data;
  if (panel.name !== DAILY_BRIEF_PANEL || !isObj(d)) return null;
  if (typeof d.generated_at !== "string" || typeof d.expires_at !== "string") return null;
  if (!Array.isArray(d.news) || d.news.length > 3 || !Array.isArray(d.markets) || d.markets.length !== 4) return null;
  const marketOk = (m: unknown) => isObj(m) && typeof m.key === "string" && typeof m.label === "string"
    && typeof m.value === "number" && typeof m.change_pct === "number" && typeof m.stale === "boolean";
  const newsOk = (n: unknown) => isObj(n) && typeof n.title === "string" && typeof n.url === "string" && typeof n.source === "string";
  if (!d.markets.every(marketOk) || !d.news.every(newsOk)) return null;
  return { ...(d as unknown as DailyBrief), stale: panel.stale !== false };
}

function short(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value.length > TEXT_CAP ? `${value.slice(0, TEXT_CAP - 1)}…` : value;
  if (typeof value === "number") return Number.isFinite(value) ? new Intl.NumberFormat("tr-TR").format(value) : "—";
  if (typeof value === "boolean") return value ? "evet" : "hayır";
  if (Array.isArray(value)) return `${value.length} öğe`;
  return `${Object.keys(value as object).length} alan`;
}

/** Görünümü kayıtlı olmayan panel için düz anahtar/değer satırları (en çok 8). Metin olarak basılır, HTML değil. */
export function panelEntries(data: unknown): Array<[string, string]> {
  if (!isObj(data)) return [];
  return Object.entries(data).slice(0, ROW_CAP).map(([k, v]) => [k, short(v)]);
}

export function formatPanelTime(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return "";
  return new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(ms));
}
