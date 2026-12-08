// Ana yerleşim (v0.3 "Katman"): yüzen sol panel (tam / yalnız ikon / gizli) ve üst çubuk (sürükleme alanı, geri,
// ekmek kırıntısı, limit, palet). Panel durumu side/sideMode.ts'te (localStorage), Ctrl+B ile gizlenir/gösterilir.
import { ArrowLeft, FolderKanban, House, LayoutGrid, PanelLeft, PanelLeftClose, PanelLeftOpen, Search, Settings, SquareTerminal, StickyNote, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import logoDark from "../assets/logo-beyaz.png";
import logoLight from "../assets/logo-siyah.png";
import { panelById } from "../lib/panels";
import { comboOf } from "../lib/shortcuts";
import { useStore } from "../lib/store";
import type { ViewId } from "../lib/store";
import { TR } from "../metin/tr";
import { Button, Dot, Icon, Kbd } from "./ui";
import { SideNewButton } from "./Launch";
import { LimitPill } from "./LimitPill";
import { SideSections } from "./side/SideSections";
import { useSideMode } from "./side/sideMode";

const NAV: { id: ViewId; label: string; icon: LucideIcon }[] = [
  { id: "home", label: "Ana ekran", icon: House },
  { id: "terminals", label: "Ajanlar ve terminaller", icon: SquareTerminal },
  { id: "projects", label: "Projeler", icon: FolderKanban },
  { id: "panels", label: "Paneller", icon: LayoutGrid },
  { id: "chiefs", label: "Şefler", icon: Users },
  { id: "notes", label: "Notlar", icon: StickyNote },
];

const VIEW_LABEL: Record<ViewId, string> = {
  ...Object.fromEntries(NAV.map((n) => [n.id, n.label])) as Record<ViewId, string>,
  project: "Projeler", panel: "Paneller", settings: "Ayarlar",
};

/** Marka: orijinal logo (koyu temada beyaz, açık temada siyah sürüm; yeniden çizim yok) + "Masa". */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <span className="brand-mark" aria-hidden="true" style={{ width: size, height: size }}>
      <img className="brand-logo logo-on-dark" src={logoDark} alt="" width={size} height={size} draggable={false} />
      <img className="brand-logo logo-on-light" src={logoLight} alt="" width={size} height={size} draggable={false} />
    </span>
  );
}

export function Sidebar() {
  const view = useStore((s) => s.view);
  const go = useStore((s) => s.go);
  const conn = useStore((s) => s.conn);
  const everOnline = useStore((s) => s.everOnline);
  const attnCount = useStore((s) => s.attention.length);
  const mode = useSideMode((s) => s.mode);
  const toggleRail = useSideMode((s) => s.toggleRail);
  const hidden = mode === "hidden";
  const current = (id: ViewId) => view === id || (id === "projects" && view === "project") || (id === "panels" && view === "panel");
  const item = (id: ViewId, label: string, icon: LucideIcon) => (
    <button key={id} type="button" className="side-btn" data-tour={`nav-${id}`} title={label} aria-label={label}
      aria-current={current(id) ? "page" : undefined} onClick={() => go(id)} tabIndex={hidden ? -1 : undefined}
      data-dot={id === "terminals" && attnCount > 0 ? "attn" : undefined}>
      <Icon as={icon} size={18} /><span className="side-label">{label}</span>
      {id === "terminals" && attnCount > 0 && (
        <span className="side-badge" data-tone="attn" aria-label={TR.kabuk.dikkatSayisi(attnCount)}>{attnCount}</span>
      )}
    </button>
  );
  return (
    <nav className="side" aria-label="Görünümler" data-tour="sidebar" aria-hidden={hidden || undefined} inert={hidden || undefined}>
      <div className="side-top" data-tauri-drag-region>
        {/* Marka düğme değil: sürükleme bölgesi kalır, "Ana ekran"/"Masa" adlı düğmelerle karışmaz (e2e adları). */}
        <div className="side-brand" data-tauri-drag-region>
          <BrandMark /><span className="side-brand-name" data-tauri-drag-region>Purrdesk</span>
        </div>
        <button type="button" className="icon-btn side-collapse" onClick={toggleRail}
          aria-label={mode === "rail" ? TR.kabuk.paneliGenislet : TR.kabuk.paneliDaralt}
          title={mode === "rail" ? TR.kabuk.paneliGenislet : TR.kabuk.paneliDaralt}>
          <Icon as={mode === "rail" ? PanelLeftOpen : PanelLeftClose} size={17} />
        </button>
      </div>
      <div className="side-scroll">
        <SideNewButton />
        <div className="side-nav">{NAV.map((n) => item(n.id, n.label, n.icon))}</div>
        <SideSections />
      </div>
      <div className="side-foot">
        {item("settings", "Ayarlar", Settings)}
        <div className="side-status" role="status">
          <Dot tone={conn === "online" ? "green" : conn === "connecting" ? "gray" : "red"} pulse={conn === "connecting"} />
          {/* P26: kopma iletisi tek yerde (burada); üst çubuk ayrıca yazmaz */}
          <span className="side-label">
            {conn === "online" ? "Daemon bağlı" : everOnline ? "Bağlantı koptu · yeniden bağlanıyor" : conn === "connecting" ? "Bağlanıyor" : "Daemon bağlı değil"}
          </span>
        </div>
      </div>
    </nav>
  );
}

export function TopBar() {
  const conn = useStore((s) => s.conn);
  const everOnline = useStore((s) => s.everOnline);
  const view = useStore((s) => s.view);
  const panelId = useStore((s) => s.panelId);
  const project = useStore((s) => s.projects.find((p) => p.id === s.projectId));
  const set = useStore((s) => s.set);
  const back = useStore((s) => s.back);
  const notice = useStore((s) => s.notice);
  const sideHidden = useSideMode((s) => s.mode === "hidden");
  const toggleHidden = useSideMode((s) => s.toggleHidden);
  const lost = everOnline && conn !== "online";
  const trail = view === "project" ? project?.name : view === "panel" ? panelById(panelId)?.title : undefined;
  const parent = view === "project" ? VIEW_LABEL.projects : view === "panel" ? VIEW_LABEL.panels : VIEW_LABEL[view];
  return (
    <header className="topbar" data-tauri-drag-region>
      <button type="button" className="icon-btn topbar-side" onClick={toggleHidden} aria-pressed={!sideHidden}
        aria-label={sideHidden ? TR.kabuk.paneliGoster : TR.kabuk.paneliGizle} title={`${sideHidden ? TR.kabuk.paneliGoster : TR.kabuk.paneliGizle} (Ctrl+B)`}>
        <Icon as={PanelLeft} size={17} />
      </button>
      {view !== "home" && (
        <Button variant="ghost" className="topbar-back" onClick={back} aria-label="Geri" title="Geri (Alt+←)"><Icon as={ArrowLeft} /></Button>
      )}
      <span className="crumbs" data-tauri-drag-region>
        {/* Bulunulan sayfa üst çubukta da yazar: yan çubuk dar (yalnız ikon) olsa bile yer belli olur */}
        {trail ? <><span>{parent}</span><span aria-hidden="true" className="crumb-sep">/</span><b>{trail}</b></> : <b>{parent}</b>}
      </span>
      <span className="topbar-spacer" data-tauri-drag-region />
      {notice && (
        <button type="button" className="btn" data-variant="ghost" role="alert" title="Kapatmak için tıkla"
          onClick={() => set({ notice: "" })}><span className="error-text">{notice}</span></button>
      )}
      {lost && <span className="sr-only" role="status">Bağlantı koptu</span>}
      <LimitPill />
      <Button className="palette-trigger" onClick={() => set({ paletteOpen: true })} aria-label="Komut paletini aç">
        <span className="row"><Icon as={Search} size={15} /><span className="palette-trigger-text">Ara ya da komut</span></span>
        <Kbd>{comboOf("palette")}</Kbd>
      </Button>
    </header>
  );
}
