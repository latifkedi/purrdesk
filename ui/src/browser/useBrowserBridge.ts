// P48/P49 uygulama seviyesi tarayıcı köprüsü:
// 1) `masa://browser-*` Tauri olaylarını dinler (durum, yeni sekme, engelleme, çökme, kısayol, relayout).
// 2) Herhangi bir modal/menü/açılır pencere açıldığında veya `#/terminaller` dışına çıkıldığında
//    tüm native WebView2 çocuklarını `browser_set_visible(false)` ile gizler (Airspace §2.5).
// 3) 15 dakikalık "Ajanla paylaş" TTL süresini izler ve süresi dolan paylaşımı sıfırlar (G10.2).
import { useEffect } from "react";
import {
  abortAgentBrowserAction, activeTabOfPane, allBrowserTabs, applyBrowserBlockedEvent, applyBrowserCrashedEvent, applyBrowserDetailEvent,
  applyBrowserStateEvent, BROWSER_AGENT_CONTROL_KEY, closeBrowserPage, cycleBrowserTab, evaluateBrowserSharePolicy,
  executeAgentBrowserRequest, findBrowserTab, flushBrowserVisits, pauseAgentBrowser, syncOpenBrowserTabs, focusBrowserPage, focusBrowserPageSoon, getNewTabStartPage, openBrowserPage, openBrowserTab,
  refreshBrowserExclusions, resyncBrowserAfterReconnect, toggleBookmark, unshareBrowserPage,
} from "../app/actions";
import { isAnyOverlayOpen, useStore } from "../lib/store";
import { paneIdForPage } from "../terminal/layout";
import { stashTabs, takeDroppedTabs } from "./reloadTabs";
import { listMountedPages, listenBrowserEvent, tryInvokeBrowser } from "./bridge";
import {
  BROWSER_EVENT_BLOCKED, BROWSER_EVENT_CRASHED, BROWSER_EVENT_DETAIL, BROWSER_EVENT_NEW_TAB, BROWSER_EVENT_RELAYOUT,
  BROWSER_EVENT_SHORTCUT, BROWSER_EVENT_SHUTDOWN, BROWSER_EVENT_STATE,
} from "./ipc";

const OVERLAY_SELECTOR = ".overlay, [role='dialog'], [role='menu'], .limit-pop, .new-pop, .launch-menu, .bildirimler[data-acik]";
/** Menü açılınca sayfanın resmi en çok bu kadar beklenir; sonra sayfa resimsiz de olsa gizlenir. */
export const STILL_WAIT_MS = 140;
const SHARE_TTL_POLL_MS = 30_000;

/** DOM'da herhangi bir üst katman (modal/açılır menü) açık mı? */
export function detectDomOverlay(root: ParentNode | null = typeof document !== "undefined" ? document.body : null): boolean {
  if (!root) return false;
  // Kapanış kopyası (data-cikis) 120 ms solarken asıl katman kapanmış sayılır; kısayolları kilitlemez.
  return Array.from(root.querySelectorAll(OVERLAY_SELECTOR)).some((el) => !el.closest("[data-cikis]"));
}

/** Sayfanın içindeyken kısayolla açılan pencere (palet, geçmiş, başlatma): kapanınca klavye bu sayfaya döner. */
let returnFocusTo: string | null = null;
/** Klavye odağı bu sayfada (kabuk bildirir); arayüz odağı alınca boşalır. */
let keyboardInPage: string | null = null;

/** Klavyeyi sayfaya geri verir; arada bir yere gidildiyse (terminal seçildi, yazı kutusu odak aldı) dokunmaz. */
function giveKeyboardBack(pageId: string): void {
  const s = useStore.getState();
  const pane = findBrowserTab(s.browserPages, pageId)?.pane;
  const idle = !document.activeElement || document.activeElement === document.body;
  if (idle && pane && s.view === "terminals" && s.terminalId === paneIdForPage(pane.id) && !isAnyOverlayOpen(s)) focusBrowserPage(pageId);
}

/** Bölmede şimdi görünen sekmenin sayfasına klavyeyi verir. */
function focusShownTab(paneOrTabId: string): void {
  const pages = useStore.getState().browserPages;
  const pane = pages.find((p) => p.id === paneOrTabId) ?? findBrowserTab(pages, paneOrTabId)?.pane;
  if (pane) focusBrowserPageSoon(activeTabOfPane(pane).id);
}

/** Relayout olayı geldiğinde mounted `<BrowserPane>` bileşenlerini bilgilendirir. */
const relayoutListeners = new Set<() => void>();
export function subscribeBrowserRelayout(fn: () => void): () => void {
  relayoutListeners.add(fn);
  return () => { relayoutListeners.delete(fn); };
}
/** Bölme boyu değişmeden yeri değiştiyse (ok tuşuyla yer değiştirme) ResizeObserver susar; sayfa yeni yerine böyle taşınır. */
export function notifyBrowserRelayout(): void {
  for (const fn of relayoutListeners) fn();
}

export function useBrowserBridge(): void {
  const loaded = useStore((s) => s.loaded);
  const snapshotSeq = useStore((s) => s.snapshotSeq);
  const view = useStore((s) => s.view);
  const overlayOpen = useStore((s) => isAnyOverlayOpen(s));
  const kasaUnlocked = useStore((s) => s.kasa?.unlocked === true);
  const kasaCount = useStore((s) => s.kasa?.entry_count ?? 0);
  const agentRequests = useStore((s) => s.browserAgentRequests);
  const where = useStore((s) => (s.browserPages.length ? s.terminalId : null));
  const agentActivity = useStore((s) => s.browserAgentActivity);
  const agentControlEnabled = useStore((s) => s.settings[BROWSER_AGENT_CONTROL_KEY] === true);

  // Pencere yenilenirse (dil değişimi) açık sekmeler geri gelsin; geri gelmeyenler kabukta sahipsiz kalmasın
  useEffect(() => {
    for (const pageId of takeDroppedTabs()) void tryInvokeBrowser("browser_close", { pageId });
    const onHide = () => stashTabs(useStore.getState().browserPages);
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, []);

  // v0.3 (6): Daemon'dan gelen ajan tarayıcı işlem isteğini yürüt
  useEffect(() => {
    if (agentRequests.length === 0) return;
    useStore.setState({ browserAgentRequests: [] });
    for (const req of agentRequests) void executeAgentBrowserRequest(req);
  }, [agentRequests]);

  // Kullanıcı başka bölmeye geçince "etkin sekme" de değişir: ajan sekme vermeden okursa bakılan sayfayı okur
  useEffect(() => {
    if (where) syncOpenBrowserTabs();
  }, [where]);

  // v0.3 (6): İzin kapatıldığında süren ajan tarayıcı işlemini hemen durdur
  useEffect(() => {
    if (!agentControlEnabled) {
      useStore.setState({ browserAgentSession: null });
      if (agentActivity) abortAgentBrowserAction("izin kapatıldı");
    }
  }, [agentControlEnabled, agentActivity]);

  // v0.3 (6): Ajan tarayıcı işlemi sürerken Esc tuşu ile anında durdur
  useEffect(() => {
    if (!agentActivity || typeof window === "undefined") return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        pauseAgentBrowser();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [agentActivity]);

  // Snapshot yüklendiğinde hariç tutma listesini çek
  useEffect(() => {
    if (!loaded) return;
    void refreshBrowserExclusions();
  }, [loaded]);

  // Her yeni bağlantıda (daemon yeniden başlamış olabilir) açık sekmeleri ve paylaşımları yeniden bildir
  useEffect(() => {
    if (snapshotSeq > 0) void resyncBrowserAfterReconnect();
  }, [snapshotSeq]);

  // Kasa açıldığında veya kayıt eklendiğinde açık sekmelerin paylaşım korumasını yeniden denetle
  useEffect(() => {
    if (!kasaUnlocked) return;
    for (const p of allBrowserTabs(useStore.getState().browserPages)) {
      if (!p.incognito && p.url) void evaluateBrowserSharePolicy(p.id);
    }
  }, [kasaUnlocked, kasaCount]);

  // DOM üst katman gözlemcisi (LimitPill, VaultWriteDialog, LaunchButton menüsü vb. dahil)
  useEffect(() => {
    if (typeof document === "undefined" || typeof MutationObserver === "undefined") return;
    const sync = () => {
      const open = detectDomOverlay(document.body);
      if (useStore.getState().browserDomOverlay !== open) {
        useStore.setState({ browserDomOverlay: open });
      }
    };
    sync();
    const mo = new MutationObserver(sync);
    mo.observe(document.body, { childList: true, subtree: true });
    return () => mo.disconnect();
  }, []);

  // Herhangi bir üst katman açıkken veya Terminaller görünümü dışındayken tüm native webview'ları hemen gizle
  useEffect(() => {
    if (view === "terminals" && !overlayOpen) return;
    const hideAll = () => {
      const pages = allBrowserTabs(useStore.getState().browserPages);
      const ids = new Set([...pages.map((p) => p.id), ...listMountedPages()]);
      for (const pageId of ids) {
        void tryInvokeBrowser("browser_set_visible", { pageId, visible: false });
      }
    };
    if (view !== "terminals") {
      hideAll();
      return;
    }
    // Üst katman: görünen bölme önce sayfanın resmini alıp kendisi gizler (BrowserPane); burası emniyet ağıdır.
    const id = setTimeout(hideAll, STILL_WAIT_MS + 60);
    return () => clearTimeout(id);
  }, [view, overlayOpen]);

  // Başka uygulamadan Purrdesk'e dönülünce Windows klavyeyi arayüze verir; en son sayfada yazılıyorduysa oraya geri verilir.
  useEffect(() => {
    let id: ReturnType<typeof setTimeout> | undefined;
    const onFocus = () => {
      const pageId = keyboardInPage;
      keyboardInPage = null;
      clearTimeout(id);
      if (pageId) id = setTimeout(() => giveKeyboardBack(pageId), 90);
    };
    // Arayüze tıklanarak ya da tuşa basılarak gelindiyse klavye arayüzde kalır.
    const stay = () => { keyboardInPage = null; clearTimeout(id); };
    window.addEventListener("focus", onFocus);
    window.addEventListener("pointerdown", stay, true);
    window.addEventListener("keydown", stay, true);
    return () => {
      clearTimeout(id);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("pointerdown", stay, true);
      window.removeEventListener("keydown", stay, true);
    };
  }, []);

  useEffect(() => {
    if (overlayOpen || !returnFocusTo) return;
    const pageId = returnFocusTo;
    const id = setTimeout(() => {
      returnFocusTo = null;
      giveKeyboardBack(pageId);
    }, 150);
    return () => clearTimeout(id);
  }, [overlayOpen]);

  // 15 dakikalık paylaşım süresi dolan sayfaları otomatik sıfırla
  useEffect(() => {
    const id = setInterval(() => {
      const now = Date.now();
      for (const p of allBrowserTabs(useStore.getState().browserPages)) {
        if (p.shared && p.sharedExpiresAt != null && now >= p.sharedExpiresAt) {
          void unshareBrowserPage(p.id, !p.incognito);
        }
      }
    }, SHARE_TTL_POLL_MS);
    return () => clearInterval(id);
  }, []);

  // Rust → "main" Tauri olayları
  useEffect(() => {
    let gone = false;
    const unsubs: Array<() => void> = [];
    const bind = <T extends Promise<() => void>>(p: T) => {
      void p.then((un) => {
        if (gone) un();
        else unsubs.push(un);
      });
    };

    bind(listenBrowserEvent(BROWSER_EVENT_STATE, (ev) => applyBrowserStateEvent(ev)));
    bind(listenBrowserEvent(BROWSER_EVENT_DETAIL, (ev) => {
      if (ev.focused) {
        keyboardInPage = ev.pageId;
        // Klavye artık sayfada: arayüzdeki yazı imleci (terminal, adres kutusu) odaklı görünmesin.
        (document.activeElement as HTMLElement | null)?.blur?.();
      }
      applyBrowserDetailEvent(ev);
    }));
    bind(listenBrowserEvent(BROWSER_EVENT_BLOCKED, (ev) => applyBrowserBlockedEvent(ev)));
    bind(listenBrowserEvent(BROWSER_EVENT_CRASHED, (ev) => applyBrowserCrashedEvent(ev)));
    bind(listenBrowserEvent(BROWSER_EVENT_NEW_TAB, (ev) => {
      const found = findBrowserTab(useStore.getState().browserPages, ev.fromPageId);
      if (found) {
        openBrowserTab(found.pane.id, ev.url, {
          incognito: found.tab.incognito, afterTabId: found.tab.id, background: ev.background === true,
        });
      } else {
        openBrowserPage(ev.url, { newTab: true, incognito: false });
      }
    }));
    bind(listenBrowserEvent(BROWSER_EVENT_SHUTDOWN, () => { void flushBrowserVisits(); }));
    bind(listenBrowserEvent(BROWSER_EVENT_RELAYOUT, notifyBrowserRelayout));
    bind(listenBrowserEvent(BROWSER_EVENT_SHORTCUT, (ev) => {
      const s = useStore.getState();
      if (ev.key === "Ctrl+K" || ev.key === "Ctrl+H" || ev.key === "Ctrl+Shift+T") returnFocusTo = ev.pageId;
      switch (ev.key) {
        case "Ctrl+K":
          s.set({ paletteOpen: !s.paletteOpen });
          break;
        case "Ctrl+L": {
          const input = document.querySelector<HTMLInputElement>(`input[data-page-url="${CSS.escape(ev.pageId)}"]`);
          input?.focus();
          input?.select();
          break;
        }
        case "Ctrl+T": {
          const found = findBrowserTab(s.browserPages, ev.pageId);
          const nextId = found
            ? openBrowserTab(found.pane.id, "", { incognito: found.tab.incognito, useHomepage: !found.tab.incognito && !getNewTabStartPage() })
            : openBrowserPage("", { newTab: true, useHomepage: true });
          if (nextId && typeof requestAnimationFrame === "function") {
            requestAnimationFrame(() => {
              const input = document.querySelector<HTMLInputElement>(`input[data-page-url="${CSS.escape(nextId)}"]`);
              input?.focus();
              input?.select();
            });
          }
          break;
        }
        case "Ctrl+W":
          {
            const paneId = findBrowserTab(s.browserPages, ev.pageId)?.pane.id;
            // Sayfanın içinden kapatılınca klavye sıradaki sekmenin sayfasında sürer.
            void closeBrowserPage(ev.pageId).then(() => { if (paneId) focusShownTab(paneId); });
          }
          break;
        case "Ctrl+Tab":
        case "Ctrl+Shift+Tab": {
          const step = ev.key === "Ctrl+Tab" ? 1 : -1;
          if (cycleBrowserTab(ev.pageId, step)) {
            focusShownTab(ev.pageId);
            break;
          }
          // Tek sekmeli bölmede kısayol uygulamanın sekmelerine kalır (sayfa odağı alsa da).
          window.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", ctrlKey: true, shiftKey: step < 0 }));
          break;
        }
        case "Ctrl+D": {
          const tab = findBrowserTab(s.browserPages, ev.pageId)?.tab;
          if (tab?.url) void toggleBookmark(tab.url, tab.title);
          break;
        }
        case "Ctrl+H":
          s.set({ browserHistoryOpen: true });
          break;
        case "Ctrl+Shift+T":
          s.set({ launchOpen: true });
          break;
        case "Alt+Left":
          void tryInvokeBrowser("browser_go_back", { pageId: ev.pageId });
          break;
        case "Alt+Right":
          void tryInvokeBrowser("browser_go_forward", { pageId: ev.pageId });
          break;
        case "F5":
          void tryInvokeBrowser("browser_reload", { pageId: ev.pageId });
          break;
      }
    }));

    return () => {
      gone = true;
      for (const un of unsubs) un();
    };
  }, []);
}
