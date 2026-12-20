// Durum sayfaları (ana ekrandan açılan görev panosu, limit, otomasyon). v3 (20.12.2026): ayrı "Paneller" sayfası
// kalktı; uygulama yalnız kodlama/ajan işine odaklı. "Bugün" ve "Vault inbox" panelleri çıkarıldı (inbox notu kısayolla açılır).
import type { Route } from "./route";

export type PanelId =
  | "agents" | "projects" | "tasks" | "automation" | "limit";

export interface PanelDef {
  id: PanelId;
  title: string;
  /** Daemon'dan bugün veri gelen paneller canlıdır; diğerleri "henüz bağlı değil". */
  live: boolean;
  caption: string;
  route: Route;
}

export const PANELS: PanelDef[] = [
  { id: "agents", title: "Ajanlar ve terminaller", live: true, caption: "Çalışan ajanlar, açık terminaller", route: { view: "terminals" } },
  { id: "projects", title: "Projeler", live: true, caption: "Aktif ve pasif projeler", route: { view: "projects" } },
  { id: "tasks", title: "Görev panosu", live: true, caption: "Ajanlara verilmiş açık işler", route: { view: "panel", panelId: "tasks" } },
  { id: "limit", title: "Limit durumu", live: true, caption: "Beş saatlik ve haftalık kullanım", route: { view: "panel", panelId: "limit" } },
  { id: "automation", title: "Otomasyon sağlığı", live: true, caption: "Zamanlanmış rutinlerin son durumu", route: { view: "routines" } },
];

export const panelById = (id: string | null | undefined): PanelDef | undefined => PANELS.find((p) => p.id === id);

/**
 * W1-C: toplayıcı panellerinin kendi sayfaları (#/paneller/<id>/<sekme>). `panel` = daemon'daki panel adı;
 * sekmeler veriden gelir (haber kategorileri, piyasa grupları), panel.toml'da düzenlenir.
 */
export interface DataPageDef { id: string; title: string; panel: string; caption: string }
export const DATA_PAGES: DataPageDef[] = [];
export const dataPageById = (id: string | null | undefined): DataPageDef | undefined => DATA_PAGES.find((d) => d.id === id);
