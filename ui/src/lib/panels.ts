// Paneller sayfasındaki kısayol kartları: kimlik, başlık, hedef sayfa ve henüz bağlı olmayanlar için açıklama.
// Piyasa, haber ve hava gerçek veri panelleridir (toplayıcı; views/home/DataPanels.tsx), burada iskelet kartları yok.
import type { Route } from "./route";

export type PanelId =
  | "agents" | "projects" | "tasks" | "today" | "inbox" | "automation" | "limit" | "ideas";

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
  { id: "ideas", title: "Fikirler", live: true, caption: "Proje fikirleri: demleniyor, plana alındı, bırakıldı", route: { view: "panel", panelId: "ideas" } },
  { id: "today", title: "Bugün", live: false, caption: "Günün planı ve yaklaşan tarihler", route: { view: "panel", panelId: "today" } },
  { id: "inbox", title: "Inbox ve notlar", live: true, caption: "Vault inbox hızlı notu ve açık ajan notları", route: { view: "panel", panelId: "inbox" } },
  { id: "automation", title: "Otomasyon sağlığı", live: false, caption: "Zamanlanmış işlerin son durumu", route: { view: "panel", panelId: "automation" } },
];

export const panelById = (id: string | null | undefined): PanelDef | undefined => PANELS.find((p) => p.id === id);

/**
 * W1-C: toplayıcı panellerinin kendi sayfaları (#/paneller/<id>/<sekme>). `panel` = daemon'daki panel adı;
 * sekmeler veriden gelir (haber kategorileri, piyasa grupları), panel.toml'da düzenlenir.
 */
export interface DataPageDef { id: string; title: string; panel: string; caption: string }
export const DATA_PAGES: DataPageDef[] = [
  { id: "haber", title: "Haberler", panel: "haber", caption: "Kategorilere göre güncel başlıklar" },
  { id: "piyasa", title: "Piyasa", panel: "piyasa", caption: "BIST, S&P 500, kripto, döviz ve emtia" },
  { id: "hava", title: "Hava", panel: "hava", caption: "Bugün ve önümüzdeki günler" },
];
export const dataPageById = (id: string | null | undefined): DataPageDef | undefined => DATA_PAGES.find((d) => d.id === id);
