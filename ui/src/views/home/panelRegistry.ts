// F3-1 (Dk6) panel görünümü kaydı. Yeni panel: `panels/<ad>/` + (isterse) buraya tek satır `"<ad>": Görünüm`.
// Kayıtsız panel genel anahtar/değer görünümüyle çalışır (Ö15: kayıt zorunlu değil). `null` = ana ekranda ayrı kartı var.
import type { ComponentType } from "react";
import type { DataPanel } from "../../lib/protocol.gen";
import { DAILY_BRIEF_PANEL } from "../../lib/dataPanels";
import { HaberView } from "./panels/Haber";
import { HavaView } from "./panels/Hava";
import { PiyasaView } from "./panels/Piyasa";

export type PanelView = ComponentType<{ panel: DataPanel; stale: boolean }>;

export const PANEL_VIEWS: Record<string, PanelView | null> = {
  [DAILY_BRIEF_PANEL]: null, // DailyBrief.tsx
  piyasa: PiyasaView,
  haber: HaberView,
  hava: HavaView,
};

export const panelView = (name: string): PanelView | null | undefined =>
  Object.prototype.hasOwnProperty.call(PANEL_VIEWS, name) ? PANEL_VIEWS[name] : undefined;
