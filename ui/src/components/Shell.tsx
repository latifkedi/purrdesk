// Ana yerleşim (v0.3 "Katman"): yüzen sol panel (tam / yalnız ikon / gizli) ve üst çubuk (sürükleme alanı, geri,
// ekmek kırıntısı, limit, palet). Panel durumu side/sideMode.ts'te (localStorage), Ctrl+B ile gizlenir/gösterilir.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Clock, FolderKanban, House, MessageSquareText, PanelLeft, PanelLeftClose, PanelLeftOpen, Search, Settings, SquareTerminal, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import logoDark from "../assets/logo-beyaz.png";
import logoLight from "../assets/logo-siyah.png";
import { panelById } from "../lib/panels";
import { comboHint, comboOf } from "../lib/shortcuts";
import { useStore } from "../lib/store";
import type { ViewId } from "../lib/store";
import { TR } from "../metin/tr";
import { Button, Dot, Icon, Kbd } from "./ui";
import { SideNewButton } from "./Launch";
import { AgentBrowserPill } from "../browser/AgentBrowserPill";
import { LimitPill } from "./LimitPill";
import { openTaskCount, SideSections } from "./side/SideSections";
import { useSideMode } from "./side/sideMode";
import { useNow } from "../lib/useNow";
import { t } from "../lib/dil";

const NAV: { id: ViewId; label: string; icon: LucideIcon }[] = [
  { id: "home", label: t("Ana ekran", "Home"), icon: House },
  { id: "terminals", label: t("Terminaller", "Terminals"), icon: SquareTerminal },
  { id: "projects", label: t("Projeler", "Projects"), icon: FolderKanban },
  { id: "chiefs", label: t("Şefler", "Chiefs"), icon: Users },
  { id: "sohbet", label: t("Sohbet Geçmişi", "Chat history"), icon: MessageSquareText },
  { id: "routines", label: t("Rutinler", "Routines"), icon: Clock },
];

const VIEW_LABEL: Record<ViewId, string> = {
  ...Object.fromEntries(NAV.map((n) => [n.id, n.label])) as Record<ViewId, string>,
  terminals: t("Ajanlar ve terminaller", "Agents and terminals"),
  project: t("Projeler", "Projects"), panel: t("Ana ekran", "Home"), panels: t("Ana ekran", "Home"), settings: t("Ayarlar", "Settings"),
};

/** Kendi büyük başlığı olan sayfalar: üst çubuktaki ad yalnız o başlık kayıp gidince belirir (aynı söz iki kez yazmaz). */
const HAS_H1: ReadonlySet<ViewId> = new Set<ViewId>(["home", "projects", "chiefs", "sohbet", "routines", "settings"]);

/** Marka: orijinal logo (koyu temada beyaz, açık temada siyah sürüm; yeniden çizim yok) + "Masa". */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <span className="brand-mark" aria-hidden="true" style={{ width: size, height: size }}>
      <img className="brand-logo logo-on-dark" src={logoDark} alt="" width={size} height={size} draggable={false} />
      <img className="brand-logo logo-on-light" src={logoLight} alt="" width={size} height={size} draggable={false} />
    </span>
  );
}

/** v3: etkin sayfanın dolgusu ve çizgisi sayfalar arasında kayar. Ölçüm DOM'dan; ilk çizimde ve panel genişliği
 *  değişince animasyonsuz yerleşir (data-instant), yalnız sayfa değişiminde kayar. */
function NavIndicator({ active }: { active: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ y: number; h: number; on: boolean; instant: boolean }>({ y: 0, h: 0, on: false, instant: true });
  const first = useRef(true);
  useLayoutEffect(() => {
    const nav = ref.current?.parentElement;
    if (!nav) return;
    const place = (instant: boolean) => {
      const cur = nav.querySelector<HTMLElement>(':scope > .side-btn[aria-current="page"]');
      setPos(cur ? { y: cur.offsetTop, h: cur.offsetHeight, on: true, instant } : (p) => ({ ...p, on: false, instant }));
    };
    place(first.current);
    first.current = false;
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => place(true));
    ro.observe(nav);
    return () => ro.disconnect();
  }, [active]);
  return (
    <span ref={ref} className="side-nav-ind" aria-hidden="true" data-on={pos.on} data-instant={pos.instant || undefined}
      style={{ "--ind-y": `${pos.y}px`, "--ind-h": `${pos.h}px` } as React.CSSProperties} />
  );
}

export function Sidebar() {
  const view = useStore((s) => s.view);
  const go = useStore((s) => s.go);
  const conn = useStore((s) => s.conn);
  const everOnline = useStore((s) => s.everOnline);
  const attnCount = useStore((s) => s.attention.length);
  const tasks = useStore((s) => s.tasks);
  const now = useNow();
  const openTasks = useMemo(() => openTaskCount(tasks, now), [tasks, now]);
  const mode = useSideMode((s) => s.mode);
  const toggleRail = useSideMode((s) => s.toggleRail);
  const hidden = mode === "hidden";
  const current = (id: ViewId) => view === id || (id === "projects" && view === "project") || (id === "home" && (view === "panel" || view === "panels"));
  const item = (id: ViewId, label: string, icon: LucideIcon) => (
    <button key={id} type="button" className="side-btn" data-tour={`nav-${id}`} title={label} aria-label={label}
      aria-current={current(id) ? "page" : undefined} onClick={() => go(id)} tabIndex={hidden ? -1 : undefined}
      data-dot={id === "terminals" && attnCount > 0 ? "attn" : undefined}>
      <Icon as={icon} size={18} /><span className="side-label">{label}</span>
      {id === "terminals" && attnCount > 0 && (
        <span className="side-badge" data-tone="attn" aria-label={TR.kabuk.dikkatSayisi(attnCount)}>{attnCount}</span>
      )}
      {id === "chiefs" && openTasks.open > 0 && (
        <span className="side-badge" aria-label={openTasks.label} title={openTasks.label}>{openTasks.open}</span>
      )}
    </button>
  );
  return (
    <nav className="side" data-conn={conn} aria-label={t("Görünümler", "Views")} data-tour="sidebar" aria-hidden={hidden || undefined} inert={hidden || undefined}>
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
        <div className="side-nav"><NavIndicator active={view} />{NAV.map((n) => item(n.id, n.label, n.icon))}</div>
        <SideSections />
      </div>
      <div className="side-foot">
        {item("settings", t("Ayarlar", "Settings"), Settings)}
        {/* Bağlantı iyiyken yazı yok (Cebrail, 31.12.2026); koparsa ya da kurulurken burada söylenir. */}
        {conn !== "online" && <div className="side-status" role="status">
          <Dot tone={conn === "connecting" ? "gray" : "red"} pulse={conn === "connecting"} />
          {/* P26: kopma iletisi tek yerde (burada); üst çubuk ayrıca yazmaz */}
          <span className="side-label">
            {everOnline ? t("Bağlantı koptu · yeniden bağlanıyor", "Connection lost · reconnecting") : conn === "connecting" ? t("Bağlanıyor", "Connecting") : t("Daemon bağlı değil", "Daemon not connected")}
          </span>
        </div>}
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
  const sideHidden = useSideMode((s) => s.mode === "hidden");
  const toggleHidden = useSideMode((s) => s.toggleHidden);
  const lost = everOnline && conn !== "online";
  const trail = view === "project" ? project?.name : view === "panel" ? panelById(panelId)?.title : undefined;
  const parent = view === "project" ? VIEW_LABEL.projects : view === "panel" ? VIEW_LABEL.home : VIEW_LABEL[view];
  return (
    <header className="topbar" data-title={!trail && HAS_H1.has(view) ? "scroll" : undefined} data-tauri-drag-region>
      <button type="button" className="icon-btn topbar-side" onClick={toggleHidden} aria-pressed={!sideHidden}
        aria-label={sideHidden ? TR.kabuk.paneliGoster : TR.kabuk.paneliGizle} title={`${sideHidden ? TR.kabuk.paneliGoster : TR.kabuk.paneliGizle}${comboHint("aside")}`}>
        <Icon as={PanelLeft} size={17} />
      </button>
      {view !== "home" && (
        <Button variant="ghost" className="topbar-back" onClick={back} aria-label={t("Geri", "Back")} title={t("Geri (Alt+←)", "Back (Alt+←)")}><Icon as={ArrowLeft} /></Button>
      )}
      <span className="crumbs" data-tauri-drag-region>
        {/* Bulunulan sayfa üst çubukta da yazar: yan çubuk dar (yalnız ikon) olsa bile yer belli olur */}
        {trail ? <><span>{parent}</span><span aria-hidden="true" className="crumb-sep">/</span><b title={trail}>{trail}</b></> : <b title={parent}>{parent}</b>}
      </span>
      <span className="topbar-spacer" data-tauri-drag-region />
      {lost && <span className="sr-only" role="status">{t("Bağlantı koptu", "Connection lost")}</span>}
      <AgentBrowserPill />
      <LimitPill />
      <Button className="palette-trigger" onClick={() => set({ paletteOpen: true })} aria-label={t("Komut paletini aç", "Open command palette")}>
        <span className="row"><Icon as={Search} size={15} /><span className="palette-trigger-text">{t("Ara ya da komut", "Search or run")}</span></span>
        {comboOf("palette") && <Kbd>{comboOf("palette")}</Kbd>}
      </Button>
    </header>
  );
}
