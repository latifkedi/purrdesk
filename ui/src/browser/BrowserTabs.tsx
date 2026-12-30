// Tarayıcı bölmesinin sekme şeridi: site simgesi, yükleniyor halkası, ses düğmesi; ok tuşları, orta tuşla kapatma.
import { Bot, Plus, Volume2, VolumeX, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent, PointerEvent } from "react";
import {
  closeBrowserPage, focusBrowserPageSoon, getNewTabStartPage, moveBrowserTab, openBrowserTab, selectBrowserTab, toggleBrowserMute,
} from "../app/actions";
import { Icon, stepIndexByKey } from "../components/ui";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { BrowserTabMenu } from "./BrowserTabMenu";
import { SiteIcon } from "./SiteIcon";

export function tabLabel(tab: BrowserPageState): string {
  if (tab.title && tab.title.trim()) return tab.title.trim();
  if (tab.url) {
    try {
      return new URL(tab.url).hostname.replace(/^www\./, "") || tab.url;
    } catch {
      return tab.url;
    }
  }
  return tab.incognito ? TR.tarayici.kayitsizRozet : TR.tarayici.yeniSekme;
}

export function BrowserTabs({ paneId, tabs, activeId }: { paneId: string; tabs: BrowserPageState[]; activeId: string }) {
  const prompts = useStore((s) => s.kasaFillPrompts);
  const strip = useRef<HTMLDivElement>(null);
  const count = tabs.length;

  // Taşan şeritte etkin sekme hep görünür kalsın
  useEffect(() => {
    strip.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [activeId, count]);

  const agentTabId = useStore((s) => s.browserAgentActivity?.pageId ?? s.browserAgentSession?.pageId ?? null);
  const [menu, setMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const closeMenu = useCallback(() => setMenu(null), []);
  const menuTab = menu && tabs.find((p) => p.id === menu.id);

  // Sürükleyerek sıralama: işaretçi komşunun ortasını geçince yer değişir. HTML sürükle-bırak kabukta kapalıdır, bu yüzden işaretçi olayları.
  const drag = useRef<{ id: string; x: number; on: boolean } | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const onDragMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    if (!d.on) {
      if (Math.abs(e.clientX - d.x) < 6) return;
      d.on = true;
      setDragging(d.id);
      e.currentTarget.setPointerCapture?.(e.pointerId);
    }
    const at = tabs.findIndex((p) => p.id === d.id);
    const mid = (i: number) => {
      const box = strip.current?.querySelectorAll<HTMLElement>(".browser-tab-item")[i]?.getBoundingClientRect();
      return box ? box.left + box.width / 2 : null;
    };
    const left = at > 0 ? mid(at - 1) : null;
    const right = at < tabs.length - 1 ? mid(at + 1) : null;
    if (left !== null && e.clientX < left) moveBrowserTab(d.id, at - 1);
    else if (right !== null && e.clientX > right) moveBrowserTab(d.id, at + 1);
  };
  const endDrag = () => {
    const moved = drag.current?.on === true;
    drag.current = null;
    if (moved) setDragging(null);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!(e.target as HTMLElement).closest("[role='tab']")) return;
    const at = tabs.findIndex((p) => p.id === activeId);
    if (e.key === "Delete") {
      e.preventDefault();
      void closeBrowserPage(activeId);
      return;
    }
    const next = stepIndexByKey(e.key, at, tabs.length);
    if (next === null || next === at || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    selectBrowserTab(tabs[next].id);
    strip.current?.querySelectorAll<HTMLElement>("[role='tab']")[next]?.focus();
  };

  return (
    <div ref={strip} className="browser-tabs" role="tablist" aria-label={TR.tarayici.sekmeSeridi} data-testid="browser-tab-strip"
      onKeyDown={onKeyDown}
      onWheel={(e) => { if (e.deltaY && !e.shiftKey) e.currentTarget.scrollLeft += e.deltaY; }}>
      {tabs.map((tab) => {
        const isActive = tab.id === activeId;
        const label = tabLabel(tab);
        const hasPrompt = prompts.some((pr) => pr.page_id === tab.id);
        const sound = tab.audible || tab.muted;
        return (
          <div key={tab.id} className="browser-tab-item" data-active={isActive || undefined} data-incognito={tab.incognito || undefined} data-dragging={dragging === tab.id || undefined}
            onPointerDown={(e) => { if (e.button === 0 && !(e.target as HTMLElement).closest(".browser-tab-close")) drag.current = { id: tab.id, x: e.clientX, on: false }; }}
            onPointerMove={onDragMove} onPointerUp={endDrag} onPointerCancel={endDrag}
            onContextMenu={(e) => { e.preventDefault(); drag.current = null; setMenu({ id: tab.id, x: e.clientX, y: e.clientY }); }}
            onMouseDown={(e) => { if (e.button === 1) e.preventDefault(); }}
            onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); void closeBrowserPage(tab.id); } }}>
            <button
              type="button"
              role="tab"
              className="browser-tab-btn"
              aria-selected={isActive}
              tabIndex={isActive ? 0 : -1}
              title={tab.url ? `${label}\n${tab.url}` : label}
              onClick={(e) => {
                selectBrowserTab(tab.id);
                // Fareyle seçilince klavye sayfaya geçer (tekrar tıklamadan kaydırılabilsin); klavyeyle seçimde şeritte kalır.
                if (e.detail > 0 && tab.url) focusBrowserPageSoon(tab.id);
              }}
            >
              <span className="browser-tab-icon">
                {tab.loading ? <span className="browser-spin" data-testid="browser-tab-loading" aria-hidden="true" />
                  : <SiteIcon url={tab.url} favicon={tab.favicon} incognito={tab.incognito} />}
              </span>
              <span className="browser-tab-title">{label}</span>
              {agentTabId === tab.id && <span className="browser-tab-agent" title={TR.tarayici.ajanSekmesi} role="img" aria-label={TR.tarayici.ajanSekmesi}><Icon as={Bot} size={12} /></span>}
              {hasPrompt && <span className="browser-tab-dot" aria-hidden="true" />}
            </button>
            {sound && (
              <button type="button" className="browser-tab-close" aria-pressed={tab.muted}
                aria-label={`${tab.muted ? t("Sesi aç", "Unmute") : t("Sesi kapat", "Mute")}: ${label}`}
                title={tab.muted ? t("Sesi aç", "Unmute") : t("Sesi kapat", "Mute")}
                onClick={() => toggleBrowserMute(tab.id)}>
                <Icon as={tab.muted ? VolumeX : Volume2} size={12} />
              </button>
            )}
            <button
              type="button"
              className="browser-tab-close"
              aria-label={`${TR.tarayici.sekmeKapat}: ${label}`}
              title={`${TR.tarayici.sekmeKapat} (Ctrl+W)`}
              onClick={() => void closeBrowserPage(tab.id)}
            >
              <Icon as={X} size={12} />
            </button>
          </div>
        );
      })}
      <button
        type="button"
        className="btn browser-tab-add"
        data-variant="ghost"
        aria-label={TR.tarayici.yeniSekme}
        title={`${TR.tarayici.yeniSekme} (Ctrl+T)`}
        onClick={() => openBrowserTab(paneId, "", { useHomepage: !getNewTabStartPage() })}
      >
        <Icon as={Plus} size={14} />
      </button>
      {menu && menuTab && <BrowserTabMenu at={menu} tab={menuTab} tabs={tabs} paneId={paneId} onClose={closeMenu} />}
    </div>
  );
}
