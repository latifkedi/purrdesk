// P48/P49 dahili tarayıcı bölmesi:
// - Araç çubuğu: Geri, İleri, Yenile/Durdur, adres ve arama kutusu (BrowserAddress), rozetler, Ajanla paylaş (aria-pressed),
//   Kasadan doldur, Geçmiş ve "⋯" menüsü (BrowserMore). Sekme şeridi BrowserTabs, boş sekme BrowserStart.
// - Üst katman ya da öneri listesi açılınca sayfanın o anki resmi yerinde kalır; native görünüm HTML'in üstünde çizildiği için gizlenir.
// - Tauri kipinde ResizeObserver + rAF coalescing ile browser_set_bounds, üst katman/sekme dışı gizlemede browser_set_visible.
// - Tauri dışı (5173 web) kipinde iframe KULLANMADAN güvenli yer tutucu + "Dış tarayıcıda aç" düğmesi.
import {
  AlertTriangle, ArrowLeft, ArrowRight, Bot, ExternalLink, Globe, History, KeyRound, Pause, RefreshCw, Share2, ShieldAlert, X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import {
  activeTabOfPane, answerAgentAsk, closeBrowserPage, cycleBrowserTab, findBrowserTab, focusBrowserPage, focusBrowserPageSoon,
  getNewTabStartPage, navigateBrowserPage, openBrowserTab, paneTabs, pauseAgentBrowser, resumeAgentBrowser, toggleBookmark, toggleBrowserShare, zoomBrowserPage,
} from "../app/actions";
import {
  dismissKasaFillPrompt, kasaErrorText, kasaFillBrowserPage, kasaFillCandidates,
} from "../app/actions/kasaActions";
import { Icon } from "../components/ui";
import { insideTauri, isSafeHttpUrl, openExternalUrl } from "../lib/daemon";
import type { KasaFillCandidate } from "../lib/protocol.gen";
import { isAnyOverlayOpen, useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { ajanEylem, tarayiciDugme, tarayiciHataKarti, tarayiciNeden, tarayiciSayfaHatasi, tarayiciText, WEBVIEW2_INDIRME_URL } from "../metin/tarayici";
import {
  beginPageMount, endPageMount, isPageMounted, isPageMounting, markPageMounted, mountBrowserPage, tryInvokeBrowser,
} from "./bridge";
import { BrowserAddress } from "./BrowserAddress";
import { BrowserMore } from "./BrowserMore";
import { BrowserStart } from "./BrowserStart";
import { BrowserTabs } from "./BrowserTabs";
import "./browserTabs.css";
import type { BrowserBounds } from "./ipc";
import { STILL_WAIT_MS, subscribeBrowserRelayout } from "./useBrowserBridge";
import { t } from "../lib/dil";

const MIN_VIEWPORT_PX = 10;
/** Yalnız sunucu https'te hiç yanıt vermediyse; sertifika hatasında şifresiz yol önerilmez. */
const HTTP_DENENIR = new Set(["baglanilamadi", "sunucu-erisilemez", "baglanti-sifirlandi", "baglanti-kesildi", "zaman-asimi"]);

function hostOfUrl(url: string): string {
  try {
    return new URL(url).host || url;
  } catch {
    return url;
  }
}

function readLogicalBounds(el: HTMLElement | null): BrowserBounds | null {
  if (!el || !el.isConnected) return null;
  const r = el.getBoundingClientRect();
  const x = Math.round(r.left);
  const y = Math.round(r.top);
  const width = Math.round(r.width);
  const height = Math.round(r.height);
  if (width < MIN_VIEWPORT_PX || height < MIN_VIEWPORT_PX) return null;
  return { x, y, width, height };
}

function sameBounds(a: BrowserBounds | null, b: BrowserBounds | null): boolean {
  if (!a || !b) return false;
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

export function BrowserPane({
  pageId,
  visible,
  focused,
  pageOverride,
}: {
  pageId: string;
  visible: boolean;
  focused: boolean;
  /** Yalnız SSR/birim test enjeksiyonu; normal çalışmada store'dan okunur. */
  pageOverride?: BrowserPageState;
}) {
  const storePane = useStore((s) => s.browserPages.find((p) => p.id === pageId));
  const pane = pageOverride ?? storePane;
  const tabs = pane ? paneTabs(pane) : [];
  const page = pane ? activeTabOfPane(pane) : undefined;
  const activeTabId = page?.id ?? pageId;
  const allPrompts = useStore((s) => s.kasaFillPrompts);
  const fillPrompt = allPrompts.find((p) => p.page_id === activeTabId) ?? null;
  const agentActivity = useStore((s) => s.browserAgentActivity);
  const showAgentBanner = Boolean(agentActivity && (!agentActivity.pageId || agentActivity.pageId === activeTabId));
  const agentPaused = useStore((s) => s.browserAgentPaused);
  const agentAsk = useStore((s) => (s.browserAgentAsk?.pageId === activeTabId ? s.browserAgentAsk : null));
  const agentSession = useStore((s) => (s.browserAgentSession?.pageId === activeTabId ? s.browserAgentSession : null));
  const agentAction = (showAgentBanner ? agentActivity?.action : null) ?? agentSession?.action ?? null;
  const overlayOpen = useStore((s) => isAnyOverlayOpen(s));
  const view = useStore((s) => s.view);
  const setStore = useStore((s) => s.set);

  const [suggestOpen, setSuggestOpen] = useState(false);
  const [coverReady, setCoverReady] = useState(false);
  const [still, setStill] = useState<{ tabId: string; url: string; src: string } | null>(null);
  const [formErrorState, setFormErrorState] = useState<{ tabId: string; msg: string }>({ tabId: "", msg: "" });
  const [fillNoticeState, setFillNoticeState] = useState<{ tabId: string; msg: string }>({ tabId: "", msg: "" });
  const [fillBusy, setFillBusy] = useState(false);
  const [fillChoicesState, setFillChoicesState] = useState<{ tabId: string; items: KasaFillCandidate[] } | null>(null);
  const [shareBusy, setShareBusy] = useState(false);

  const formError = formErrorState.tabId === activeTabId ? formErrorState.msg : "";
  const fillNotice = fillNoticeState.tabId === activeTabId ? fillNoticeState.msg : "";
  const fillChoices = fillChoicesState && fillChoicesState.tabId === activeTabId ? fillChoicesState.items : null;
  const setFormError = (msg: string) => setFormErrorState({ tabId: activeTabId, msg });
  const setFillNotice = (msg: string) => setFillNoticeState({ tabId: activeTabId, msg });
  const setFillChoices = (items: KasaFillCandidate[] | null) =>
    setFillChoicesState(items ? { tabId: activeTabId, items } : null);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastBoundsRef = useRef<BrowserBounds | null>(null);
  const lastVisibleRef = useRef<boolean | null>(null);

  const tauriMode = insideTauri();
  const loadFailed = useMemo(() => Boolean(tarayiciSayfaHatasi(page?.error ?? "")), [page?.error]);
  // Üst katman (menü, pencere) ya da adres önerileri: sayfa resmi alınana dek en çok STILL_WAIT_MS yerinde kalır.
  const wantCover = overlayOpen || suggestOpen;
  const covered = wantCover && coverReady;
  const activeNative = tauriMode && view === "terminals" && visible && !covered && Boolean(page?.url) && !page?.crashed && !loadFailed;

  // Ajanın kasa isteği: bu sitede bu açılışta onaylandıysa sorulmadan doldurulur, yoksa şerit çıkar.
  const triedFill = useRef("");
  useEffect(() => {
    if (!fillPrompt || triedFill.current === fillPrompt.request_id) return;
    triedFill.current = fillPrompt.request_id;
    void kasaFillBrowserPage(activeTabId, fillPrompt.entry_id, fillPrompt.entry_host, fillPrompt.entry_name || fillPrompt.site, true)
      .then((res) => {
        if (!res.filledPassword) return;
        dismissKasaFillPrompt(fillPrompt.request_id);
        setFillNoticeState({ tabId: activeTabId, msg: TR.tarayici.kasadanDoldurTamam });
      })
      .catch(() => undefined); // şerit durur: nedeni kullanıcı basınca yazar
  }, [fillPrompt, activeTabId]);

  const pageUrl = page?.url ?? "";

  // Örtü açıkken sekme ya da adres değişse de sayfa pencerenin üstüne çıkmasın diye bunlar bağımlılık değil, ref'tir.
  const onScreenRef = useRef({ id: activeTabId, url: pageUrl });
  useEffect(() => { onScreenRef.current = { id: activeTabId, url: pageUrl }; }, [activeTabId, pageUrl]);
  useEffect(() => {
    if (!wantCover) return;
    const { id: tabId, url } = onScreenRef.current;
    let gone = false;
    const ready = () => { if (!gone) setCoverReady(true); };
    // Yalnız o anda görünen sayfanın resmi alınır; gelmezse (şifre alanı, eski kabuk) sayfa resimsiz gizlenir.
    if (tauriMode && lastVisibleRef.current && isPageMounted(tabId)) {
      void tryInvokeBrowser("browser_still", { pageId: tabId }).then((data) => {
        if (gone) return;
        setStill(data && /^[A-Za-z0-9+/=]+$/.test(data) ? { tabId, url, src: `data:image/jpeg;base64,${data}` } : null);
        ready();
      });
    }
    const id = setTimeout(ready, tauriMode && lastVisibleRef.current ? STILL_WAIT_MS : 0);
    return () => {
      gone = true;
      clearTimeout(id);
      setCoverReady(false);
    };
  }, [wantCover, tauriMode]);

  // Aktif sekme değiştiğinde yalnız dış sistem ref'lerini sıfırla (setState kullanılmaz)
  useEffect(() => {
    lastBoundsRef.current = null;
    lastVisibleRef.current = null;
  }, [activeTabId]);

  // Bounds + mount/visible senkronizasyonu (ResizeObserver + window.resize + relayout, rAF birleştirmeli)
  const syncNativeLayoutRef = useRef<() => void>(() => {});
  const scheduleSync = useCallback(() => {
    if (!tauriMode) return;
    if (rafRef.current !== null) return;
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      syncNativeLayoutRef.current();
    });
  }, [tauriMode]);

  const syncNativeLayout = useCallback(() => {
    if (!tauriMode || !page) return;
    const bounds = readLogicalBounds(viewportRef.current);
    const shouldShow = view === "terminals" && visible && !covered && Boolean(page.url) && !page.crashed && !loadFailed && bounds !== null;

    if (!page.url || page.crashed || loadFailed) {
      if (isPageMounted(activeTabId) && lastVisibleRef.current !== false) {
        lastVisibleRef.current = false;
        void tryInvokeBrowser("browser_set_visible", { pageId: activeTabId, visible: false });
      }
      return;
    }

    if (!isPageMounted(activeTabId)) {
      if (!bounds || isPageMounting(activeTabId)) return;
      beginPageMount(activeTabId);
      lastBoundsRef.current = bounds;
      lastVisibleRef.current = shouldShow;
      void mountBrowserPage({
        pageId: activeTabId,
        url: page.url,
        incognito: page.incognito,
        x: bounds.x,
        y: bounds.y,
        width: bounds.width,
        height: bounds.height,
        visible: shouldShow,
      })
        .then(() => {
          const typed = endPageMount(activeTabId);
          // Mount sürerken sekme kapandıysa yetim WebView2 bırakma: hemen kapat.
          if (findBrowserTab(useStore.getState().browserPages, activeTabId)) {
            markPageMounted(activeTabId, true);
            // B4: mount sırasında gelen NavigationCompleted hatası kart görünürken WebView2'yi gizlesin.
            scheduleSync();
            const fresh = findBrowserTab(useStore.getState().browserPages, activeTabId)?.tab;
            // Yeniden açılan (çökme sonrası) sekme sessizliğini ve yakınlaştırmasını korur.
            if (fresh?.muted) void tryInvokeBrowser("browser_set_muted", { pageId: activeTabId, muted: true });
            if (fresh?.zoom && fresh.zoom !== 1) void tryInvokeBrowser("browser_set_zoom", { pageId: activeTabId, factor: fresh.zoom });
            // Açılan sayfa klavyeyi alır; yalnız adres yazılıyorsa ya da üstte pencere varsa beklenir.
            if (lastVisibleRef.current && !document.activeElement?.matches?.(".browser-url-input")) focusBrowserPage(activeTabId);
            if (typed) void tryInvokeBrowser("browser_navigate", { pageId: activeTabId, url: typed });
            // Bölme bu arada başka sekmeye geçtiyse kendi eşitlemesi bu sekmeyi bilmez: üstte kalmasın.
            const pane = findBrowserTab(useStore.getState().browserPages, activeTabId)?.pane;
            if (pane && activeTabOfPane(pane).id !== activeTabId) {
              void tryInvokeBrowser("browser_set_visible", { pageId: activeTabId, visible: false });
            }
          } else void tryInvokeBrowser("browser_close", { pageId: activeTabId });
        })
        .catch((e: unknown) => {
          endPageMount(activeTabId);
          const msg = e instanceof Error ? e.message : String(e || t("Tarayıcı başlatılamadı", "Could not start the browser"));
          useStore.setState((s) => ({
            browserPages: s.browserPages.map((p) => {
              const list = paneTabs(p);
              if (!list.some((t) => t.id === activeTabId)) return p;
              const nextTabs = list.map((t) => (t.id === activeTabId ? { ...t, loading: false, error: msg } : t));
              const active = nextTabs.find((t) => t.id === (p.activeTabId ?? p.id)) ?? nextTabs[0];
              return { ...active, id: p.id, activeTabId: active.id, tabs: nextTabs };
            }),
          }));
        });
      return;
    }

    if (bounds && !sameBounds(bounds, lastBoundsRef.current)) {
      lastBoundsRef.current = bounds;
      void tryInvokeBrowser("browser_set_bounds", { pageId: activeTabId, ...bounds });
    }
    if (lastVisibleRef.current !== shouldShow) {
      lastVisibleRef.current = shouldShow;
      void tryInvokeBrowser("browser_set_visible", { pageId: activeTabId, visible: shouldShow });
    }
  }, [tauriMode, page, activeTabId, view, visible, covered, loadFailed, scheduleSync]);

  useEffect(() => {
    syncNativeLayoutRef.current = syncNativeLayout;
  }, [syncNativeLayout]);

  useEffect(() => {
    if (!tauriMode) return;
    scheduleSync();
    const el = viewportRef.current;
    const ro = el && typeof ResizeObserver === "function" ? new ResizeObserver(scheduleSync) : null;
    if (el) ro?.observe(el);
    window.addEventListener("resize", scheduleSync);
    const unRelayout = subscribeBrowserRelayout(scheduleSync);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", scheduleSync);
      unRelayout();
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [tauriMode, scheduleSync]);

  // Görünürlük/üst katman değişiminde beklemeden senkronize et (modal altında WebView2 kalmasın)
  useEffect(() => {
    if (!tauriMode) return;
    if (!activeNative && isPageMounted(activeTabId) && lastVisibleRef.current !== false) {
      lastVisibleRef.current = false;
      void tryInvokeBrowser("browser_set_visible", { pageId: activeTabId, visible: false });
      return;
    }
    scheduleSync();
  }, [tauriMode, activeNative, activeTabId, scheduleSync]);

  // Sekme değiştiğinde veya bileşen ayrıldığında önceki sekmenin webview'ını hemen gizle
  useEffect(() => () => {
    if (tauriMode && isPageMounted(activeTabId)) {
      void tryInvokeBrowser("browser_set_visible", { pageId: activeTabId, visible: false });
    }
  }, [tauriMode, activeTabId]);

  if (!pane || !page) return null;

  const patchActiveTab = (patch: Partial<BrowserPageState>) => {
    useStore.setState((s) => ({
      browserPages: s.browserPages.map((p) => {
        const list = paneTabs(p);
        if (!list.some((t) => t.id === activeTabId)) return p;
        const nextTabs = list.map((t) => (t.id === activeTabId ? { ...t, ...patch } : t));
        const active = nextTabs.find((t) => t.id === (p.activeTabId ?? p.id)) ?? nextTabs[0];
        return { ...active, id: p.id, activeTabId: active.id, tabs: nextTabs };
      }),
    }));
  };

  const onGo = async (raw: string) => {
    const res = await navigateBrowserPage(activeTabId, raw);
    if (!res.ok) setFormError(res.error ?? t("Geçersiz adres.", "Invalid address."));
    return res.ok;
  };

  /** Bölmenin içindeyken (sekme şeridi, araç çubuğu) tarayıcı kısayolları; sayfanın içinden gelenler useBrowserBridge'de. */
  const onPaneKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.defaultPrevented) return;
    const ctrl = e.ctrlKey && !e.altKey && !e.metaKey;
    const key = e.key.toLowerCase();
    let run: (() => void) | null = null;
    if (ctrl && !e.shiftKey && key === "w") run = () => void closeBrowserPage(activeTabId);
    else if (ctrl && !e.shiftKey && key === "t") run = () => { openBrowserTab(pane.id, "", { incognito: page.incognito, useHomepage: !page.incognito && !getNewTabStartPage() }); };
    else if (ctrl && !e.shiftKey && key === "l") run = () => {
      const input = e.currentTarget?.querySelector<HTMLInputElement>(".browser-url-input");
      input?.focus();
      input?.select();
    };
    else if (ctrl && !e.shiftKey && key === "d") run = () => { if (page.url) void toggleBookmark(page.url, page.title); };
    else if (ctrl && !e.shiftKey && key === "h") run = () => setStore({ browserHistoryOpen: true });
    else if (ctrl && e.key === "Tab") { if (cycleBrowserTab(activeTabId, e.shiftKey ? -1 : 1)) run = () => undefined; }
    else if (ctrl && (key === "+" || key === "=")) run = () => zoomBrowserPage(activeTabId, 1);
    else if (ctrl && key === "-") run = () => zoomBrowserPage(activeTabId, -1);
    else if (ctrl && key === "0") run = () => zoomBrowserPage(activeTabId, 0);
    else if (e.key === "F5" || (ctrl && !e.shiftKey && key === "r")) run = () => { if (!page.loading) onReloadOrStop(); };
    else if (e.altKey && !e.ctrlKey && e.key === "ArrowLeft") run = () => { if (page.canGoBack) void tryInvokeBrowser("browser_go_back", { pageId: activeTabId }); };
    else if (e.altKey && !e.ctrlKey && e.key === "ArrowRight") run = () => { if (page.canGoForward) void tryInvokeBrowser("browser_go_forward", { pageId: activeTabId }); };
    if (!run) return;
    e.preventDefault();
    e.stopPropagation();
    run();
  };

  const onShareToggle = async () => {
    if (shareBusy) return;
    setShareBusy(true);
    setFormError("");
    try {
      const res = await toggleBrowserShare(activeTabId);
      if (!res.ok && res.error) setFormError(res.error);
    } finally {
      setShareBusy(false);
    }
  };

  const runKasaFill = async (entryId: string, entryHost: string, label: string, requestId?: string) => {
    if (fillBusy) return;
    setFillBusy(true);
    setFormError("");
    setFillNotice("");
    try {
      const res = await kasaFillBrowserPage(activeTabId, entryId, entryHost, label);
      setFillChoices(null);
      if (requestId) dismissKasaFillPrompt(requestId);
      setFillNotice(res.cancelled ? TR.tarayici.kasadanDoldurIptal : TR.tarayici.kasadanDoldurTamam);
    } catch (e) {
      setFormError(kasaErrorText(e, t("Form doldurulamadı.", "Could not fill the form.")));
    } finally {
      setFillBusy(false);
    }
  };

  const onKasaFillClick = async () => {
    if (fillBusy || !page.url) return;
    if (!page.url.toLowerCase().startsWith("https://")) {
      setFormError(TR.tarayici.kasadanDoldurHttpYasak);
      return;
    }
    setFillBusy(true);
    setFormError("");
    setFillNotice("");
    try {
      const res = await kasaFillCandidates(page.url);
      if (res.locked) {
        setFormError(TR.tarayici.kasadanDoldurKilitli);
        return;
      }
      if (!res.https) {
        setFormError(TR.tarayici.kasadanDoldurHttpYasak);
        return;
      }
      if (res.candidates.length === 0) {
        setFormError(TR.tarayici.kasadanDoldurKayitYok);
        return;
      }
      if (res.candidates.length === 1) {
        const c = res.candidates[0];
        setFillBusy(false);
        await runKasaFill(c.id, c.host, c.name || c.site);
        return;
      }
      setFillChoices(res.candidates);
    } catch (e) {
      setFormError(kasaErrorText(e, t("Kasa kayıtları okunamadı.", "Could not read password safe entries.")));
    } finally {
      setFillBusy(false);
    }
  };

  const onReloadOrStop = () => {
    setFormError("");
    if (page.loading) {
      patchActiveTab({ loading: false });
      // Yalnız simgeyi değiştirmek yetmez: sayfa arkada yüklenmeyi sürdürüp az sonra yeniden "yükleniyor" oluyordu.
      if (tauriMode && isPageMounted(activeTabId)) void tryInvokeBrowser("browser_stop", { pageId: activeTabId });
      return;
    }
    if (tauriMode && isPageMounted(activeTabId)) {
      void tryInvokeBrowser("browser_reload", { pageId: activeTabId });
    } else if (page.url) {
      void navigateBrowserPage(activeTabId, page.url);
    }
  };

  const onRecoverCrash = () => {
    patchActiveTab({ crashed: null, error: null, loading: tauriMode });
    lastBoundsRef.current = null;
    lastVisibleRef.current = null;
    scheduleSync();
  };

  const dismissBlocked = () => {
    patchActiveTab({ blocked: null });
  };

  const shareDisabled = page.incognito || page.excluded || !page.url || shareBusy;
  const shareTitle = page.incognito
    ? TR.tarayici.paylasYasakKayitsiz
    : page.excluded
      ? TR.tarayici.paylasYasakHaric
      : TR.tarayici.paylasIpucu;
  const isHttpsPage = page.url.toLowerCase().startsWith("https://");
  const safeExternal = isSafeHttpUrl(page.url);
  const navError = page.error ? tarayiciSayfaHatasi(page.error) : null;
  const navErrorHost = navError ? hostOfUrl(page.url) : "";
  const inlineError = formError || (page.error && !navError ? (tarayiciText(page.error) ?? page.error) : "");
  // saha(e): sekme açılamadıysa (WebView2 eski/yok, ilk profil zaman aşımı) yönlendirme düğmeleri.
  const mountNeden = !formError && page.error ? tarayiciNeden(page.error) : null;
  const dugme = tarayiciDugme();
  const hataKarti = tarayiciHataKarti();

  const blockedMessage = page.blocked
    ? page.blocked.kind === "download"
      ? TR.tarayici.indirmeEngelli
      : page.blocked.kind === "external_scheme"
        ? TR.tarayici.hariciSemaEngelli
        : page.blocked.kind === "popup"
          ? TR.tarayici.popupEngelli
          : TR.tarayici.gezinmeEngelli
    : null;

  // Resim native görünümün altında durur; menü kapanınca görünüm geri gelene dek de boşluk olmaz.
  const shownStill = still && still.tabId === activeTabId && still.url === page.url ? still.src : null;
  const blockedHost = page.blocked && page.blocked.url && page.blocked.kind !== "external_scheme" ? hostOfUrl(page.blocked.url) : "";

  return (
    <div className="browser-pane" data-page-id={activeTabId} data-pane-id={pane.id} data-incognito={page.incognito || undefined}
      onKeyDown={onPaneKeyDown}>
      <BrowserTabs paneId={pane.id} tabs={tabs} activeId={activeTabId} />
      <div className="browser-bar" role="toolbar" aria-label={t("Tarayıcı araç çubuğu", "Browser toolbar")}>
        <div className="browser-nav">
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            disabled={!tauriMode || !page.canGoBack}
            aria-label={TR.tarayici.geri}
            title={`${TR.tarayici.geri} (Alt+←)`}
            onClick={() => void tryInvokeBrowser("browser_go_back", { pageId: activeTabId })}
          >
            <Icon as={ArrowLeft} size={14} />
          </button>
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            disabled={!tauriMode || !page.canGoForward}
            aria-label={TR.tarayici.ileri}
            title={`${TR.tarayici.ileri} (Alt+→)`}
            onClick={() => void tryInvokeBrowser("browser_go_forward", { pageId: activeTabId })}
          >
            <Icon as={ArrowRight} size={14} />
          </button>
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            disabled={!page.url}
            aria-label={page.loading ? TR.tarayici.durdur : TR.tarayici.yenile}
            title={page.loading ? TR.tarayici.durdur : `${TR.tarayici.yenile} (F5)`}
            onClick={onReloadOrStop}
          >
            <Icon as={page.loading ? X : RefreshCw} size={14} />
          </button>
        </div>

        <BrowserAddress
          page={page}
          focusKey={focused && visible && !pageUrl ? activeTabId : null}
          onGo={onGo}
          onError={setFormError}
          onSuggest={setSuggestOpen}
          onLeave={() => focusBrowserPageSoon(activeTabId)}
          badges={(
        <div className="browser-badges">
          {page.url && Math.round((page.zoom ?? 1) * 100) !== 100 && (
            <button type="button" className="browser-badge" data-testid="browser-zoom-badge" title={t("Yüzde 100'e dön (Ctrl+0)", "Reset to 100% (Ctrl+0)")}
              onClick={() => zoomBrowserPage(activeTabId, 0)}>
              {t(`%${Math.round((page.zoom ?? 1) * 100)}`, `${Math.round((page.zoom ?? 1) * 100)}%`)}
            </button>
          )}
          {page.incognito && (
            <span className="browser-badge" data-tone="incognito" title={TR.tarayici.kayitsizIpucu}>
              {TR.tarayici.kayitsizRozet}
            </span>
          )}
          {!page.incognito && page.excluded && (
            <span className="browser-badge" data-tone="excluded" title={TR.tarayici.haricIpucu}>
              {TR.tarayici.haricRozet}
            </span>
          )}
          {!page.incognito && !page.excluded && page.hasKasaEntry && (
            <span className="browser-badge" data-tone="info" data-testid="browser-kasa-badge" title={TR.tarayici.kasaRozetIpucu}>
              {TR.tarayici.kasaRozet}
            </span>
          )}
          {!page.incognito && !page.excluded && page.hasPasswordField && (
            <span className="browser-badge" data-tone="info" data-testid="browser-password-badge" title={TR.tarayici.sifreAlaniIpucu}>
              {TR.tarayici.sifreAlaniRozet}
            </span>
          )}
        </div>
          )}
        />

        <div className="browser-actions">
          <button
            type="button"
            className="btn browser-icon-btn browser-wide-only"
            data-variant="ghost"
            disabled={!isHttpsPage || fillBusy}
            aria-label={TR.tarayici.kasadanDoldur}
            title={isHttpsPage ? TR.tarayici.kasadanDoldurIpucu : TR.tarayici.kasadanDoldurHttpYasak}
            onClick={() => void onKasaFillClick()}
          >
            <Icon as={KeyRound} size={14} />
          </button>
          <button
            type="button"
            className="btn browser-share-btn"
            aria-label={page.shared ? TR.tarayici.paylasiliyor : TR.tarayici.paylas}
            data-variant={page.shared ? "primary" : "ghost"}
            aria-pressed={page.shared}
            disabled={shareDisabled}
            title={shareTitle}
            onClick={() => void onShareToggle()}
          >
            <Icon as={Share2} size={14} />
            <span>{page.shared ? TR.tarayici.paylasiliyor : TR.tarayici.paylas}</span>
          </button>
          <button
            type="button"
            className="btn browser-icon-btn browser-wide-only"
            data-variant="ghost"
            aria-label={TR.tarayici.gecmis}
            title={`${TR.tarayici.gecmis} (Ctrl+H)`}
            onClick={() => setStore({ browserHistoryOpen: true })}
          >
            <Icon as={History} size={14} />
          </button>
          <BrowserMore page={page} paneId={pane.id} fillDisabled={!isHttpsPage || fillBusy} onFill={() => void onKasaFillClick()} />
        </div>
      </div>

      <div className="browser-progress" data-on={page.loading || undefined} aria-hidden="true">{page.loading && <i key={activeTabId + pageUrl} />}</div>

      {agentAsk && (
        <div className="browser-banner" data-tone="warn" role="alertdialog" aria-label={TR.tarayici.ajanSoruIzin} data-testid="browser-agent-ask">
          <Icon as={Bot} size={14} />
          <span className="browser-banner-text">{TR.tarayici.ajanSoru(agentAsk.kind, agentAsk.label, agentAsk.host)}</span>
          <button type="button" className="btn" data-variant="primary" onClick={() => answerAgentAsk(true)}>{TR.tarayici.ajanSoruIzin}</button>
          <button type="button" className="btn" onClick={() => answerAgentAsk(false)}>{TR.tarayici.ajanSoruHayir}</button>
        </div>
      )}

      {!agentAsk && (agentPaused || agentAction) && (
        <div className="browser-banner" data-tone="warn" role="status" data-testid="browser-agent-banner">
          <Icon as={agentPaused ? Pause : Bot} size={14} />
          <span className="browser-banner-text">
            {agentPaused ? TR.tarayici.ajanKontrolDurdu
              : agentSession && !showAgentBanner ? TR.tarayici.ajanKontrolOturum(ajanEylem(agentSession.action), agentSession.steps)
                : TR.tarayici.ajanKontrolSerit(ajanEylem(agentAction ?? ""))}
          </span>
          <button type="button" className="btn" data-variant="primary" onClick={agentPaused ? resumeAgentBrowser : pauseAgentBrowser}>
            {agentPaused ? TR.tarayici.ajanKontrolDevam : showAgentBanner ? TR.tarayici.ajanKontrolDurdur : t("Durdur", "Stop")}
          </button>
        </div>
      )}

      {fillPrompt && (
        <div className="browser-banner" data-tone="warn" role="status" data-testid="browser-kasa-prompt">
          <Icon as={KeyRound} size={14} />
          <span className="browser-banner-text">
            {TR.tarayici.ajanDoldurIste(fillPrompt.entry_name || fillPrompt.site, fillPrompt.site)}
            {fillPrompt.username ? ` (${fillPrompt.username})` : ""}
          </span>
          <button
            type="button"
            className="btn"
            data-variant="primary"
            disabled={fillBusy || !isHttpsPage}
            onClick={() => void runKasaFill(
              fillPrompt.entry_id,
              fillPrompt.entry_host,
              fillPrompt.entry_name || fillPrompt.site,
              fillPrompt.request_id,
            )}
          >
            {TR.tarayici.onaylaDoldur}
          </button>
          <button
            type="button"
            className="btn"
            data-variant="ghost"
            onClick={() => dismissKasaFillPrompt(fillPrompt.request_id)}
          >
            {TR.tarayici.reddet}
          </button>
        </div>
      )}

      {fillChoices && fillChoices.length > 0 && (
        <div className="browser-banner" data-tone="info" role="region" aria-label={TR.tarayici.kasadanDoldurSec}>
          <Icon as={KeyRound} size={14} />
          <span className="browser-banner-text">{TR.tarayici.kasadanDoldurSec}:</span>
          {fillChoices.slice(0, 5).map((c) => (
            <button
              key={c.id}
              type="button"
              className="btn"
              data-variant="default"
              disabled={fillBusy}
              onClick={() => void runKasaFill(c.id, c.host, c.name || c.site)}
            >
              {c.name}{c.username ? ` (${c.username})` : ""}
            </button>
          ))}
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={TR.yazma.kapat}
            onClick={() => setFillChoices(null)}
          >
            <Icon as={X} size={12} />
          </button>
        </div>
      )}

      {fillNotice && !inlineError && (
        <div className="browser-banner" data-tone="info" role="status">
          <Icon as={KeyRound} size={14} />
          <span className="browser-banner-text">{fillNotice}</span>
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={TR.yazma.kapat}
            onClick={() => setFillNotice("")}
          >
            <Icon as={X} size={12} />
          </button>
        </div>
      )}

      {inlineError && (
        <div className="browser-banner" data-tone="error" role="alert">
          <Icon as={ShieldAlert} size={14} />
          <span className="browser-banner-text">{inlineError}</span>
          {(mountNeden === "webview2-eski" || mountNeden === "webview2-yok") && (
            <button type="button" className="btn" data-variant="ghost" onClick={() => void openExternalUrl(WEBVIEW2_INDIRME_URL)}>
              {dugme.indir}
            </button>
          )}
          {mountNeden && (
            <button type="button" className="btn" data-variant="ghost" data-testid="browser-mount-retry" onClick={onRecoverCrash}>
              {dugme.tekrar}
            </button>
          )}
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={t("Hata bildirimini kapat", "Dismiss error")}
            onClick={() => {
              setFormError("");
              patchActiveTab({ error: null });
            }}
          >
            <Icon as={X} size={12} />
          </button>
        </div>
      )}

      {page.blocked && blockedMessage && (
        <div className="browser-banner" data-tone="warn" role="status" data-testid="browser-blocked-banner">
          <Icon as={AlertTriangle} size={14} />
          <span className="browser-banner-text" title={page.blocked.reason || undefined}>
            {blockedMessage}
            {blockedHost && <em>{blockedHost}</em>}
          </span>
          {page.blocked.kind === "popup" && isSafeHttpUrl(page.blocked.url) && (
            <button type="button" className="btn" data-variant="default" onClick={() => {
              const url = page.blocked!.url;
              dismissBlocked();
              openBrowserTab(pane.id, url, { incognito: page.incognito, afterTabId: activeTabId });
            }}>
              {t("Sekmede aç", "Open in a tab")}
            </button>
          )}
          {page.blocked.kind === "download" && isSafeHttpUrl(page.blocked.url) && (
            <button
              type="button"
              className="btn"
              data-variant="default"
              onClick={() => void openExternalUrl(page.blocked!.url)}
            >
              <Icon as={ExternalLink} size={14} />
              {TR.tarayici.disTarayici}
            </button>
          )}
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={t("Bildirimi kapat", "Dismiss notice")}
            onClick={dismissBlocked}
          >
            <Icon as={X} size={12} />
          </button>
        </div>
      )}

      <div ref={viewportRef} className="browser-viewport" data-testid="browser-viewport">
        {shownStill && !page.crashed && !navError && (
          <img className="browser-still" data-testid="browser-still" src={shownStill} alt="" aria-hidden="true" draggable={false} />
        )}
        {page.crashed ? (
          <div className="browser-card" role="alert" data-testid="browser-crash-card" title={page.crashed}>
            <Icon as={AlertTriangle} size={20} />
            <h2 className="card-title">{TR.tarayici.cokmeBaslik}</h2>
            <p className="meta">{TR.tarayici.cokmeAciklama}</p>
            <button type="button" className="btn" data-variant="primary" onClick={onRecoverCrash}>
              <Icon as={RefreshCw} size={14} />
              {TR.tarayici.yenile}
            </button>
          </div>
        ) : !page.url ? (
          <BrowserStart key={activeTabId} page={page} paneId={pane.id} />
        ) : !tauriMode ? (
          <div className="browser-web-fallback" data-testid="browser-web-fallback">
            <Icon as={Globe} size={20} />
            <span className="browser-badge" data-tone="info">{TR.tarayici.webOnizleme}</span>
            {page.title && <strong className="browser-fallback-title">{page.title}</strong>}
            <p className="meta mono browser-fallback-url">{page.url}</p>
            <p className="meta faint">{TR.tarayici.webOnizlemeAciklama}</p>
            <button
              type="button"
              className="btn"
              data-variant="primary"
              disabled={!safeExternal}
              onClick={() => {
                if (safeExternal) void openExternalUrl(page.url);
              }}
            >
              <Icon as={ExternalLink} size={14} />
              {TR.tarayici.disTarayici}
            </button>
          </div>
        ) : covered && !shownStill && !navError ? (
          <div className="browser-overlay-hold" data-testid="browser-overlay-hold">
            <span className="meta faint">{TR.tarayici.ustKatmanAcik}</span>
          </div>
        ) : navError ? (
          <div className="browser-card browser-error-card" role="alert" data-testid="browser-error-card" data-error-kind={navError.tur}>
            <Icon as={ShieldAlert} size={20} />
            <h2 className="card-title">{hataKarti.baslik}</h2>
            {navErrorHost && (
              <p className="meta faint" data-testid="browser-error-host">
                {hataKarti.adres}: <span className="mono">{navErrorHost}</span>
              </p>
            )}
            <p className="meta" data-testid="browser-error-reason">{navError.neden}</p>
            <p className="meta faint" data-testid="browser-error-hint">{navError.ipucu}</p>
            <div className="browser-error-actions">
              <button
                type="button"
                className="btn"
                data-variant="primary"
                data-testid="browser-error-retry"
                onClick={() => { void navigateBrowserPage(activeTabId, page.url); }}
              >
                <Icon as={RefreshCw} size={14} />
                {hataKarti.yenidenDene}
              </button>
              {isHttpsPage && HTTP_DENENIR.has(navError.tur) && (
                <button type="button" className="btn" data-variant="ghost" title={t("Bağlantı şifrelenmez: parola yazma.", "The connection won't be encrypted: don't type passwords.")}
                  onClick={() => { void navigateBrowserPage(activeTabId, page.url.replace(/^https:/i, "http:")); }}>
                  {t("Şifresiz (http) dene", "Try without encryption (http)")}
                </button>
              )}
              {safeExternal && (
                <button type="button" className="btn" data-variant="ghost" onClick={() => void openExternalUrl(page.url)}>
                  <Icon as={ExternalLink} size={14} />
                  {hataKarti.disTarayicidaAc}
                </button>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
