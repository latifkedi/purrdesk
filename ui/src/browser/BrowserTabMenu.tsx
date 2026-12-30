// Web sekmesinin sağ tık menüsü.
import { useRef } from "react";
import { createPortal } from "react-dom";
import {
  closeBrowserPage, navigateBrowserPage, openBrowserTab, selectBrowserTab, toggleBookmark, toggleBrowserMute,
} from "../app/actions";
import { copyText } from "../lib/buildInfo";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { readBookmarks } from "./bookmarks";
import { isPageMounted, tryInvokeBrowser } from "./bridge";
import { useMenuKeys } from "./useMenuKeys";

export function BrowserTabMenu({ at, tab, tabs, paneId, onClose }: {
  at: { x: number; y: number }; tab: BrowserPageState; tabs: BrowserPageState[]; paneId: string; onClose(): void;
}) {
  const menu = useRef<HTMLDivElement>(null);
  useMenuKeys(true, menu, onClose);
  const saved = useStore((s) => readBookmarks(s.settings).some((b) => b.url === tab.url));
  const index = tabs.findIndex((p) => p.id === tab.id);
  const others = tabs.filter((p) => p.id !== tab.id);
  const right = tabs.slice(index + 1);
  const closeAll = async (list: BrowserPageState[]) => {
    selectBrowserTab(tab.id);
    for (const p of list) await closeBrowserPage(p.id);
  };
  const item = (label: string, run: () => void, disabled = false) => (
    <button type="button" role="menuitem" className="tab-ctx-item" disabled={disabled} onClick={() => { onClose(); run(); }}>{label}</button>
  );
  const sep = <div className="tab-ctx-sep" role="separator" />;
  return createPortal(
    <div ref={menu} className="tab-ctx-menu" role="menu" aria-label={t("Web sekmesi işlemleri", "Web tab actions")}
      style={{ left: Math.max(8, Math.min(at.x, window.innerWidth - 232)), top: Math.max(8, Math.min(at.y, window.innerHeight - 330)) }}>
      {item(TR.tarayici.yenile, () => {
        if (isPageMounted(tab.id)) void tryInvokeBrowser("browser_reload", { pageId: tab.id });
        else void navigateBrowserPage(tab.id, tab.url);
      }, !tab.url)}
      {item(t("Çoğalt", "Duplicate"), () => { openBrowserTab(paneId, tab.url, { incognito: tab.incognito, afterTabId: tab.id }); }, !tab.url)}
      {item(tab.muted ? t("Sesi aç", "Unmute") : t("Sesi kapat", "Mute"), () => toggleBrowserMute(tab.id), !tab.url)}
      {item(saved ? t("Yer imlerinden çıkar", "Remove bookmark") : t("Yer imlerine ekle", "Add bookmark"), () => void toggleBookmark(tab.url, tab.title), !tab.url)}
      {item(t("Adresi kopyala", "Copy address"), () => void copyText(tab.url), !tab.url)}
      {sep}
      {item(TR.tarayici.sekmeKapat, () => void closeBrowserPage(tab.id))}
      {item(TR.terminal.menuDigerleriniKapat, () => void closeAll(others), others.length === 0)}
      {item(TR.terminal.menuSagidakileriKapat, () => void closeAll(right), right.length === 0)}
    </div>,
    document.body,
  );
}
