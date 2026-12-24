// P48/P49 dahili tarayıcı bölmesi:
// - Araç çubuğu: Geri, İleri, Yenile/Durdur, yalnız http(s) adres çubuğu, Kayıtsız / Kayıt dışı alan adı rozetleri,
//   Ajanla paylaş (aria-pressed), Geçmiş, Kayıtsız sekme aç, Dış tarayıcıda aç.
// - Tauri kipinde ResizeObserver + rAF coalescing ile browser_set_bounds, üst katman/sekme dışı gizlemede browser_set_visible.
// - Tauri dışı (5173 web) kipinde iframe KULLANMADAN güvenli yer tutucu + "Dış tarayıcıda aç" düğmesi.
import {
  AlertTriangle, ArrowLeft, ArrowRight, ExternalLink, EyeOff, Globe, History, KeyRound, Plus, RefreshCw, Share2, ShieldAlert, X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  abortAgentBrowserAction, activeTabOfPane, closeBrowserPage, findBrowserTab, navigateBrowserPage,
  openBrowserTab, paneTabs, selectBrowserTab, toggleBrowserShare,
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
  beginPageMount, endPageMount, invokeBrowser, isPageMounted, isPageMounting, markPageMounted, tryInvokeBrowser,
} from "./bridge";
import "./browserTabs.css";
import type { BrowserBounds } from "./ipc";
import { subscribeBrowserRelayout } from "./useBrowserBridge";
import { t } from "../lib/dil";

const MIN_VIEWPORT_PX = 10;

function hostOfUrl(url: string): string {
  try {
    return new URL(url).host || url;
  } catch {
    return url;
  }
}

function tabLabel(tab: BrowserPageState): string {
  if (tab.title && tab.title.trim()) return tab.title.trim();
  if (tab.url) {
    try {
      return new URL(tab.url).hostname || tab.url;
    } catch {
      return tab.url;
    }
  }
  return tab.incognito ? TR.tarayici.kayitsizRozet : TR.tarayici.yeniSekme;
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
  const overlayOpen = useStore((s) => isAnyOverlayOpen(s));
  const view = useStore((s) => s.view);
  const setStore = useStore((s) => s.set);

  const [draftUrl, setDraftUrl] = useState(page?.url ?? "");
  const [urlFocusTab, setUrlFocusTab] = useState<string | null>(null);
  const [formErrorState, setFormErrorState] = useState<{ tabId: string; msg: string }>({ tabId: "", msg: "" });
  const [fillNoticeState, setFillNoticeState] = useState<{ tabId: string; msg: string }>({ tabId: "", msg: "" });
  const [fillBusy, setFillBusy] = useState(false);
  const [fillChoicesState, setFillChoicesState] = useState<{ tabId: string; items: KasaFillCandidate[] } | null>(null);
  const [shareBusy, setShareBusy] = useState(false);

  const urlFocused = urlFocusTab === activeTabId;
  const formError = formErrorState.tabId === activeTabId ? formErrorState.msg : "";
  const fillNotice = fillNoticeState.tabId === activeTabId ? fillNoticeState.msg : "";
  const fillChoices = fillChoicesState && fillChoicesState.tabId === activeTabId ? fillChoicesState.items : null;
  const setUrlFocused = (v: boolean) => setUrlFocusTab(v ? activeTabId : null);
  const setFormError = (msg: string) => setFormErrorState({ tabId: activeTabId, msg });
  const setFillNotice = (msg: string) => setFillNoticeState({ tabId: activeTabId, msg });
  const setFillChoices = (items: KasaFillCandidate[] | null) =>
    setFillChoicesState(items ? { tabId: activeTabId, items } : null);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastBoundsRef = useRef<BrowserBounds | null>(null);
  const lastVisibleRef = useRef<boolean | null>(null);

  const tauriMode = insideTauri();
  const loadFailed = useMemo(() => Boolean(tarayiciSayfaHatasi(page?.error ?? "")), [page?.error]);
  const activeNative = tauriMode && view === "terminals" && visible && !overlayOpen && Boolean(page?.url) && !page?.crashed && !loadFailed;

  // Dışarıdan sayfa URL'si değiştiğinde (odakta değilken) adres çubuğunu eşitle
  const pageUrl = page?.url ?? "";
  const shownUrl = urlFocused ? draftUrl : pageUrl;

  // Aktif sekme değiştiğinde yalnız dış sistem ref'lerini sıfırla (setState kullanılmaz)
  useEffect(() => {
    lastBoundsRef.current = null;
    lastVisibleRef.current = null;
  }, [activeTabId]);

  // Boş yeni sekme açıldığında adres çubuğuna odaklan
  useEffect(() => {
    if (focused && visible && !pageUrl) {
      inputRef.current?.focus();
    }
  }, [focused, visible, pageUrl]);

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
    const shouldShow = view === "terminals" && visible && !overlayOpen && Boolean(page.url) && !page.crashed && !loadFailed && bounds !== null;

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
      void invokeBrowser("browser_mount", {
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
  }, [tauriMode, page, activeTabId, view, visible, overlayOpen, loadFailed, scheduleSync]);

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

  const onSubmitUrl = async (e: FormEvent) => {
    e.preventDefault();
    setFormError("");
    const res = await navigateBrowserPage(activeTabId, shownUrl);
    if (!res.ok) {
      setFormError(res.error ?? t("Geçersiz adres.", "Invalid address."));
      return;
    }
    setUrlFocused(false);
    inputRef.current?.blur();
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

  return (
    <div className="browser-pane" data-page-id={activeTabId} data-pane-id={pane.id} data-incognito={page.incognito || undefined}>
      <div className="browser-tabs" role="tablist" aria-label={TR.tarayici.sekmeSeridi} data-testid="browser-tab-strip">
        {tabs.map((t) => {
          const isActive = t.id === activeTabId;
          const label = tabLabel(t);
          const hasPrompt = allPrompts.some((pr) => pr.page_id === t.id);
          return (
            <div
              key={t.id}
              className="browser-tab-item"
              data-active={isActive || undefined}
              data-incognito={t.incognito || undefined}
            >
              <button
                type="button"
                role="tab"
                className="browser-tab-btn"
                aria-selected={isActive}
                title={t.url ? `${label} — ${t.url}` : label}
                onClick={() => selectBrowserTab(t.id)}
              >
                <Icon as={t.incognito ? EyeOff : Globe} size={12} />
                <span className="browser-tab-title">{label}</span>
                {hasPrompt && <span className="browser-tab-dot" aria-hidden="true" />}
              </button>
              <button
                type="button"
                className="browser-tab-close"
                aria-label={`${TR.tarayici.sekmeKapat}: ${label}`}
                title={TR.tarayici.sekmeKapat}
                onClick={() => void closeBrowserPage(t.id)}
              >
                <Icon as={X} size={11} />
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
          onClick={() => openBrowserTab(pane.id, "", { useHomepage: true })}
        >
          <Icon as={Plus} size={13} />
        </button>
      </div>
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

        <form className="browser-url-form" onSubmit={(e) => void onSubmitUrl(e)}>
          <input
            ref={inputRef}
            type="text"
            className="input browser-url-input"
            aria-label={TR.tarayici.adresEtiket}
            data-page-url={activeTabId}
            placeholder={TR.tarayici.adresYer}
            value={shownUrl}
            autoComplete="off"
            spellCheck={false}
            onFocus={(e) => {
              setUrlFocused(true);
              setDraftUrl(pageUrl);
              e.currentTarget.select();
            }}
            onBlur={() => setUrlFocused(false)}
            onChange={(e) => {
              // Odak kutudayken sekme değişirse onFocus yeniden gelmez; yazılanın görünmesi için burada da işaretlenir.
              if (!urlFocused) setUrlFocused(true);
              setDraftUrl(e.target.value);
              if (formError) setFormError("");
            }}
          />
        </form>

        <div className="browser-badges">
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

        <div className="browser-actions">
          <button
            type="button"
            className="btn browser-icon-btn"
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
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={TR.tarayici.gecmis}
            title={TR.tarayici.gecmis}
            onClick={() => setStore({ browserHistoryOpen: true })}
          >
            <Icon as={History} size={14} />
          </button>
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            aria-label={TR.tarayici.kayitsizAc}
            title={TR.tarayici.kayitsizAc}
            onClick={() => openBrowserTab(pane.id, "", { incognito: true })}
          >
            <Icon as={EyeOff} size={14} />
          </button>
          <button
            type="button"
            className="btn browser-icon-btn"
            data-variant="ghost"
            disabled={!safeExternal}
            aria-label={TR.tarayici.disTarayici}
            title={TR.tarayici.disTarayici}
            onClick={() => {
              if (safeExternal) void openExternalUrl(page.url);
            }}
          >
            <Icon as={ExternalLink} size={14} />
          </button>
        </div>
      </div>

      {showAgentBanner && agentActivity && (
        <div className="browser-banner" data-tone="warn" role="status" data-testid="browser-agent-banner">
          <Icon as={AlertTriangle} size={14} />
          <span className="browser-banner-text">{TR.tarayici.ajanKontrolSerit(ajanEylem(agentActivity.action))}</span>
          <button
            type="button"
            className="btn"
            data-variant="primary"
            onClick={() => abortAgentBrowserAction("kullanıcı durdurdu (Esc)")}
          >
            {TR.tarayici.ajanKontrolDurdur}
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
          <span className="browser-banner-text">
            {blockedMessage}
            {page.blocked.reason ? ` (${page.blocked.reason})` : ""}
          </span>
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
        {page.crashed ? (
          <div className="browser-card" role="alert" data-testid="browser-crash-card">
            <Icon as={AlertTriangle} size={20} />
            <h2 className="card-title">{TR.tarayici.cokmeBaslik}</h2>
            <p className="meta">{TR.tarayici.cokmeAciklama}</p>
            <p className="meta faint mono">{page.crashed}</p>
            <button type="button" className="btn" data-variant="primary" onClick={onRecoverCrash}>
              <Icon as={RefreshCw} size={14} />
              {TR.tarayici.yenile}
            </button>
          </div>
        ) : !page.url ? (
          <div className="browser-card" data-testid="browser-empty-card">
            <Icon as={page.incognito ? EyeOff : Globe} size={20} />
            <h2 className="card-title">
              {page.incognito ? TR.tarayici.kayitsizRozet : TR.tarayici.bosSekmeBaslik}
            </h2>
            <p className="meta">
              {page.incognito ? TR.tarayici.kayitsizIpucu : TR.tarayici.bosSekmeAciklama}
            </p>
          </div>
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
        ) : overlayOpen ? (
          <div className="browser-card browser-overlay-hold" data-testid="browser-overlay-hold">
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
