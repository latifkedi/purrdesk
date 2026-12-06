// Küçük hash yönlendirici: kütüphane yok. Adres `#/panel/limit` biçimindedir; geri dönüş History API ile.
import { dataPageById, panelById } from "./panels";

export type ViewId = "home" | "projects" | "project" | "terminals" | "panels" | "panel" | "chiefs" | "notes" | "settings";

export interface Route {
  view: ViewId;
  projectId?: string | null;
  panelId?: string | null;
  terminalId?: string | null;
  /** W1-C: veri paneli sayfasının sekmesi (#/paneller/haber/yurtici → panelId "haber", sub "yurtici"). */
  sub?: string | null;
}

/** Paket D: eski iskelet paneller gerçek veri paneli oldu; W1-C'den beri eski bağlantılar panelin kendi sayfasına gider. */
const LEGACY_PANELS: Record<string, string> = { markets: "piyasa", news: "haber", weather: "hava" };

const seg = (s: string | undefined) => (s ? decodeURIComponent(s) : null);

export function routeToHash(r: Route): string {
  switch (r.view) {
    case "home": return "#/";
    case "projects": return "#/projeler";
    case "project": return r.projectId ? `#/proje/${encodeURIComponent(r.projectId)}` : "#/projeler";
    case "terminals": return r.terminalId ? `#/terminaller/${encodeURIComponent(r.terminalId)}` : "#/terminaller";
    case "panels": {
      if (!r.panelId || !dataPageById(r.panelId)) return "#/paneller";
      const base = `#/paneller/${encodeURIComponent(r.panelId)}`;
      return r.sub ? `${base}/${encodeURIComponent(r.sub)}` : base;
    }
    case "panel": return r.panelId ? `#/panel/${encodeURIComponent(r.panelId)}` : "#/paneller";
    case "chiefs": return "#/sefler";
    case "notes": return "#/notlar";
    // Ayarlar sekmesi (#/ayarlar/<sekme>) Settings görünümünde replaceState ile yazılır: store'daki panelSub paneller
    // sayfasına ait olduğundan burada kullanılmaz (bayat alt sekme ayarlar adresine taşınmasın).
    case "settings": return "#/ayarlar";
  }
}

export function hashToRoute(hash: string): Route {
  const [head, arg, arg2] = hash.replace(/^#\/?/, "").split("/");
  try {
    switch (head) {
      case "projeler": return { view: "projects" };
      case "proje": return arg ? { view: "project", projectId: seg(arg) } : { view: "projects" };
      case "terminaller": return { view: "terminals", terminalId: seg(arg) };
      case "paneller": {
        const id = seg(arg);
        return id && dataPageById(id) ? { view: "panels", panelId: id, sub: seg(arg2) } : { view: "panels" };
      }
      case "panel": {
        const id = seg(arg);
        if (id && LEGACY_PANELS[id]) return { view: "panels", panelId: LEGACY_PANELS[id] };
        return id ? { view: "panel", panelId: id } : { view: "panels" };
      }
      case "sefler": return { view: "chiefs" };
      case "notlar": return { view: "notes" };
      // v0.3: Worktree sekmesi kalktı; eski bağlantı projenin sayfasına (worktree listesi orada) ya da Projelere düşer.
      case "worktree": return arg ? { view: "project", projectId: seg(arg) } : { view: "projects" };
      case "ayarlar": return arg ? { view: "settings", sub: seg(arg) } : { view: "settings" };
      default: return { view: "home" };
    }
  } catch {
    return { view: "home" };
  }
}

export const UI_STATE_KEY = "ui_state";
const VALID_VIEWS = new Set<ViewId>(["home", "projects", "project", "terminals", "panels", "panel", "chiefs", "notes", "settings"]);

export interface PersistedUiState {
  view: ViewId;
  projectId: string | null;
  panelId: string | null;
}

export function toUiState(r: Pick<Route, "view" | "projectId" | "panelId">): PersistedUiState {
  return {
    view: r.view,
    projectId: r.projectId ?? null,
    panelId: r.panelId ?? null,
  };
}

export function readUiState(settings: Record<string, unknown>, projectIds: readonly string[]): Route | null {
  const raw = settings[UI_STATE_KEY];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  if (typeof obj.view !== "string" || !VALID_VIEWS.has(obj.view as ViewId)) return null;
  const view = obj.view as ViewId;
  const projectId = typeof obj.projectId === "string" && obj.projectId.length > 0 ? obj.projectId : null;
  const panelId = typeof obj.panelId === "string" && obj.panelId.length > 0 ? obj.panelId : null;
  if (view === "project") {
    if (!projectId || !projectIds.includes(projectId)) return { view: "projects" };
    return { view: "project", projectId, panelId };
  }
  if (view === "panel" && panelId && LEGACY_PANELS[panelId]) return { view: "panels", panelId: LEGACY_PANELS[panelId] };
  if (view === "panel" && !panelById(panelId)) return { view: "home" };
  if (view === "panels") return { view, projectId: null, panelId: panelId && dataPageById(panelId) ? panelId : null };
  return {
    view,
    projectId: projectId && projectIds.includes(projectId) ? projectId : null,
    panelId,
  };
}
