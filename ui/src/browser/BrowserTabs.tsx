// Tarayıcı bölmesinin sekme şeridi: site simgesi, yükleniyor halkası, ses düğmesi; ok tuşları, orta tuşla kapatma.
import { Plus, Volume2, VolumeX, X } from "lucide-react";
import { useEffect, useRef } from "react";
import type { KeyboardEvent } from "react";
import {
  closeBrowserPage, focusBrowserPage, getNewTabStartPage, openBrowserTab, selectBrowserTab, toggleBrowserMute,
} from "../app/actions";
import { Icon, stepIndexByKey } from "../components/ui";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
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
          <div key={tab.id} className="browser-tab-item" data-active={isActive || undefined} data-incognito={tab.incognito || undefined}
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
                if (e.detail > 0 && tab.url) requestAnimationFrame(() => focusBrowserPage(tab.id));
              }}
            >
              <span className="browser-tab-icon">
                {tab.loading ? <span className="browser-spin" data-testid="browser-tab-loading" aria-hidden="true" />
                  : <SiteIcon url={tab.url} favicon={tab.favicon} incognito={tab.incognito} />}
              </span>
              <span className="browser-tab-title">{label}</span>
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
    </div>
  );
}
