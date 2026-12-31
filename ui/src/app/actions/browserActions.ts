// P48 / P49: dahili tarayıcı sayfaları, gezinme kaydı ve ajanla sayfa paylaşımı eylemleri.
import { client } from "../connection";
import { insideTauri, isLocalPageUrl, isSafeHttpUrl } from "../../lib/daemon";
import type { BrowserAgentPrompt, BrowserExclusions, BrowserVisitClearParams } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import type { BrowserPageState } from "../../lib/store";
import {
  addPane, MAX_PANES, nearestTerminalId, pageIdOf, paneIdForPage, removePane,
} from "../../terminal/layout";
import { invokeBrowser, isPageMounted, markPageMounted, notePendingUrl, tryInvokeBrowser } from "../../browser/bridge";
import { BROWSER_CLOSED_BY_PAGE, BROWSER_SHARE_TTL_MS, BROWSER_UNRESPONSIVE, MAX_BROWSER_TABS } from "../../browser/ipc";
import type { BrowserEvents } from "../../browser/ipc";
import { lastTabNumber } from "../../browser/reloadTabs";
import { dropSessionTabs, forgetSessionTabs, pushClosed, saveSessionPanes, saveSessionTabs, takeLastSession } from "../../browser/closedTabs";
import { BROWSER_BOOKMARKS_KEY, BOOKMARK_MAX, readBookmarks, toggledBookmarks } from "../../browser/bookmarks";
import { faviconFor, forgetFavicons, isFaviconData, rememberFavicon } from "../../browser/favicons";
import { forgetSiteZoom, rememberSiteZoom, siteZoom } from "../../browser/siteZoom";
import { isLoopbackUrl, loopbackMessage, resolveAddressInput } from "../../browser/search";
import {
  containsForbiddenLocalPath, isAuthPath, isHostExcluded, normalizeAddressInput, originOf, sanitizeSharedText,
  sanitizeTitle, historyUrl, stripQueryFragment,
} from "../../browser/url";
import { TR } from "../../metin/tr";
import { setSetting } from "./sessionActions";
import { closeTerminal, commitLayout, liveLayout, paneAspect, resetLayoutPersistCache } from "./terminalActions";
import { t } from "../../lib/dil";

// --- P48 / P49 / v0.3: Dahili Tarayıcı, Gezinme Kaydı, H2 ve Sayfa Paylaşımı ---

export const DEFAULT_BROWSER_HOMEPAGE = "https://www.google.com";
export const BROWSER_HOMEPAGE_KEY = "browser_homepage";
/** Yeni sekmede ne açılır: "home" (ana sayfa, varsayılan) ya da "start" (Purrdesk başlangıç sayfası). */
export const BROWSER_NEW_TAB_KEY = "browser_new_tab";
export const BROWSER_SHARE_AUTO_OFF_KEY = "browser_share_auto_off_on_nav";
export const BROWSER_AGENT_CONTROL_KEY = "browser_agent_control_enabled";

let browserPageSeq = lastTabNumber(useStore.getState().browserPages);
let hadSyncedTabs = false;
let agentAbortGen = 0;
const lastRecordedUrlByPage = new Map<string, string>();

/** Ayarlardan tarayıcı ana sayfasını okur; bozuk/yasaklıysa varsayılan Google'a döner. */
export function getBrowserHomepage(settings: Record<string, unknown> = useStore.getState().settings): string {
  const raw = settings[BROWSER_HOMEPAGE_KEY];
  if (typeof raw === "string" && raw.trim()) {
    const norm = normalizeAddressInput(raw);
    if (norm.ok) return norm.url;
  }
  return DEFAULT_BROWSER_HOMEPAGE;
}

export const getNewTabStartPage = (settings: Record<string, unknown> = useStore.getState().settings): boolean =>
  settings[BROWSER_NEW_TAB_KEY] === "start";

/** Ayarlardan sayfa değişince "Ajanla paylaş"ın otomatik kapanma tercihini okur (varsayılan: false). */
export function getShareAutoOffOnNav(settings: Record<string, unknown> = useStore.getState().settings): boolean {
  return settings[BROWSER_SHARE_AUTO_OFF_KEY] === true;
}

/** Ayarlardan ajanın tarayıcıda işlem yapma iznini okur (varsayılan: false / KAPALI). */
export function getBrowserAgentControlEnabled(settings: Record<string, unknown> = useStore.getState().settings): boolean {
  return settings[BROWSER_AGENT_CONTROL_KEY] === true;
}

/** Bir tarayıcı bölmesindeki tüm sekmeleri döndürür (tek sekmeli geriye uyum dahil). */
export function paneTabs(pane: BrowserPageState): BrowserPageState[] {
  return pane.tabs && pane.tabs.length > 0 ? pane.tabs : [pane];
}

/** Tüm tarayıcı bölmelerindeki bütün sekmeleri düz liste olarak döndürür. */
export function allBrowserTabs(pages: readonly BrowserPageState[]): BrowserPageState[] {
  const out: BrowserPageState[] = [];
  for (const pane of pages) out.push(...paneTabs(pane));
  return out;
}

/** Bir bölmedeki etkin sekmeyi döndürür. */
export function activeTabOfPane(pane: BrowserPageState): BrowserPageState {
  const tabs = paneTabs(pane);
  const want = pane.activeTabId ?? pane.id;
  return tabs.find((t) => t.id === want) ?? tabs[0];
}

/** Sekme kimliğine göre (üst bölme, sekme) çiftini bulur. */
export function findBrowserTab(
  pages: readonly BrowserPageState[],
  tabId: string,
): { pane: BrowserPageState; tab: BrowserPageState } | null {
  for (const pane of pages) {
    for (const tab of paneTabs(pane)) {
      if (tab.id === tabId) return { pane, tab };
    }
  }
  return null;
}

function mirrorActiveTabOnPane(
  pane: BrowserPageState,
  nextTabs: BrowserPageState[],
  nextActiveId: string,
): BrowserPageState {
  const active = nextTabs.find((t) => t.id === nextActiveId) ?? nextTabs[0];
  return {
    ...active,
    id: pane.id,
    activeTabId: active.id,
    tabs: nextTabs,
  };
}

/** Kullanıcının baktığı tarayıcı bölmesi: odaktaki; odak terminaldeyse aynı ekranda duran; o da yoksa ilk bölme. */
function currentBrowserPane(): BrowserPageState | null {
  const s = useStore.getState();
  const focused = s.terminalId ? pageIdOf(s.terminalId) : null;
  return s.browserPages.find((p) => p.id === focused) ?? shownBrowserPanes()[0] ?? s.browserPages[0] ?? null;
}

/** Bakılan terminal sekmesinde duran tarayıcı bölmeleri. */
function shownBrowserPanes(): BrowserPageState[] {
  const s = useStore.getState();
  const panes = liveLayout().tabs.find((x) => x.panes.includes(s.terminalId ?? ""))?.panes ?? [];
  return panes.flatMap((id) => s.browserPages.filter((p) => p.id === pageIdOf(id)));
}

/** Ajanın sekmesi (null: herhangi bir tarayıcı bölmesi) kullanıcının şu an gördüğü ekranda mı? */
export function agentTabOnScreen(tabId: string | null): boolean {
  return useStore.getState().view === "terminals" && shownBrowserPanes().some((p) => tabId === null || activeTabOfPane(p).id === tabId);
}

/** Ajan için: bölme zaten ekrandaysa ya da sayfa yüklüyse kullanıcının ekranı ve klavye odağı yerinde bırakılır. */
const canStayInPlace = (paneId: string, tabId: string) =>
  isPageMounted(tabId) || (useStore.getState().view === "terminals" && shownBrowserPanes().some((p) => p.id === paneId));

/** Açık (kayıtsız olmayan) tarayıcı sekmelerini daemon RAM'ine eşitler; kayıtsız sekme asla gönderilmez. */
export function syncOpenBrowserTabs(): void {
  const s = useStore.getState();
  const focusedPanePageId = currentBrowserPane()?.id ?? null;
  const tabs: Array<{ page_id: string; url: string; title: string; active: boolean; has_password_field: boolean }> = [];
  for (const pane of s.browserPages) {
    const activeTab = activeTabOfPane(pane);
    const paneFocused = pane.id === focusedPanePageId;
    for (const p of paneTabs(pane)) {
      if (p.incognito || p.crashed) continue;
      tabs.push({
        page_id: p.id,
        url: p.url && isSafeHttpUrl(p.url) && !containsForbiddenLocalPath(p.url) ? stripQueryFragment(p.url) : "",
        title: sanitizeTitle(p.title),
        active: paneFocused && p.id === activeTab.id,
        has_password_field: Boolean(p.hasPasswordField),
      });
    }
  }
  saveSessionPanes(s.browserPages);
  if (tabs.length === 0 && !hadSyncedTabs) return;
  hadSyncedTabs = tabs.length > 0;
  saveSessionTabs(allBrowserTabs(s.browserPages));
  void client.request("browser.tabs.sync", { tabs }).catch(() => undefined);
}

/** B2: kasa doldurması yapılan sekmeyi navigasyona kadar şifre alanlı işaretler (ajan screenshot yasağı). */
export function markBrowserPagePasswordField(pageId: string): void {
  updateBrowserPage(pageId, { hasPasswordField: true });
  syncOpenBrowserTabs();
}

function updateBrowserPage(pageId: string, patch: Partial<BrowserPageState> | ((cur: BrowserPageState) => BrowserPageState)): void {
  useStore.setState((s) => ({
    browserPages: s.browserPages.map((pane) => {
      const tabs = paneTabs(pane);
      if (!tabs.some((t) => t.id === pageId)) return pane;
      const nextTabs = tabs.map((t) => {
        if (t.id !== pageId) return t;
        const updated = typeof patch === "function" ? patch(t) : { ...t, ...patch };
        const { tabs: _dropTabs, activeTabId: _dropActive, ...clean } = updated;
        void _dropTabs;
        void _dropActive;
        return clean;
      });
      return mirrorActiveTabOnPane(pane, nextTabs, pane.activeTabId ?? pane.id);
    }),
  }));
}

/** Hariç tutma listesini daemon'dan okur ve açık sayfaların `excluded` durumunu günceller. */
export async function refreshBrowserExclusions(): Promise<BrowserExclusions | null> {
  try {
    const ex = await client.request("browser.exclusions.get", {});
    useStore.setState({ browserExclusions: ex });
    for (const p of allBrowserTabs(useStore.getState().browserPages)) {
      if (!p.url) continue;
      const excluded = isHostExcluded(p.url, ex);
      if (excluded !== p.excluded) {
        updateBrowserPage(p.id, { excluded });
        if (excluded && p.shared) void unshareBrowserPage(p.id, !p.incognito);
      }
    }
    return ex;
  } catch {
    return null;
  }
}

/** Özel hariç tutma listesini daemon'a kaydeder; daemon eşleşen eski kayıtları da siler (G9.6). */
export async function saveBrowserExclusions(custom: string[]): Promise<BrowserExclusions> {
  const ex = await client.request("browser.exclusions.set", { custom });
  useStore.setState((cur) => ({ browserExclusions: ex, browserClosed: cur.browserClosed.filter((x) => !isHostExcluded(x.url, ex)) }));
  dropSessionTabs((url) => isHostExcluded(url, ex));
  forgetSiteZoom((host) => isHostExcluded(`https://${host}`, ex));
  for (const p of allBrowserTabs(useStore.getState().browserPages)) {
    if (!p.url) continue;
    const excluded = isHostExcluded(p.url, ex);
    if (excluded !== p.excluded) {
      updateBrowserPage(p.id, { excluded });
      if (excluded && p.shared) void unshareBrowserPage(p.id, !p.incognito);
    }
  }
  return ex;
}

/** Tarayıcı geçmişini (tek kayıt, alan adı veya tümü) temizler. */
export async function clearBrowserVisits(params: BrowserVisitClearParams): Promise<void> {
  await client.request("browser.visit.clear", params);
  if (params.all) {
    // "Tümünü temizle" yalnız daemon kaydını değil, buradaki izleri de siler.
    forgetSessionTabs();
    forgetFavicons();
    forgetSiteZoom();
    useStore.setState({ browserClosed: [] });
  }
}

/**
 * Normal (kayıtsız ve hariç tutulmamış) sayfanın gezinmesini daemon'a kaydeder.
 * Kayıtsız sekmelerde daemon'a HİÇ istek atılmaz (§0.4).
 */
export async function recordBrowserVisit(
  pageId: string,
  rawUrl: string,
  title = "",
  opts?: { isDurationUpdate?: boolean },
): Promise<void> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;
  if (!page || page.incognito) return; // Çift katmanlı sıfır kayıt: kayıtsız sekmede 0 istek
  if (!isSafeHttpUrl(rawUrl) || containsForbiddenLocalPath(rawUrl)) return;
  if (isHostExcluded(rawUrl, s.browserExclusions) || isAuthPath(rawUrl)) {
    if (!page.excluded && isHostExcluded(rawUrl, s.browserExclusions)) {
      updateBrowserPage(pageId, { excluded: true });
    }
    return;
  }
  const cleanUrl = historyUrl(rawUrl);
  if (!cleanUrl) return;
  const cleanTitle = sanitizeTitle(title);

  if (opts?.isDurationUpdate) {
    if (page.visitId == null || page.visitStartedAt == null) return;
    const duration = Math.max(0, Date.now() - page.visitStartedAt);
    try {
      await client.request("browser.visit.record", {
        visit_id: page.visitId,
        url: cleanUrl,
        title: cleanTitle || page.title,
        duration_ms: duration,
        incognito: false,
        page_id: pageId,
      });
    } catch {
      // daemon çevrimdışı/eski: sessizce yoksay
    }
    return;
  }

  lastRecordedUrlByPage.set(pageId, cleanUrl);
  const now = Date.now();
  try {
    const res = await client.request("browser.visit.record", {
      url: cleanUrl,
      title: cleanTitle,
      visited_at: now,
      duration_ms: 0,
      incognito: false,
      page_id: pageId,
      redirect_chain: page.redirectChain.map(stripQueryFragment).filter(Boolean),
    });
    if (res.recorded && res.visit) {
      updateBrowserPage(pageId, { visitId: res.visit.id, visitStartedAt: now, excluded: false });
    } else if (res.reason === "excluded") {
      updateBrowserPage(pageId, { excluded: true, visitId: null, visitStartedAt: null });
    }
  } catch {
    // eski daemon veya geçici kopma: sayfa çalışmaya devam eder
  }
}

/** Sayfa metni paylaşımını kapatır (origin değişimi, sekme kapanışı veya 15 dk TTL). */
export async function unshareBrowserPage(pageId: string, notifyDaemon = true): Promise<void> {
  const page = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
  if (!page) return;
  const wasShared = page.shared;
  if (wasShared || page.sharedOrigin !== null || page.sharedExpiresAt !== null) {
    updateBrowserPage(pageId, { shared: false, sharedOrigin: null, sharedExpiresAt: null });
  }
  if (!notifyDaemon || page.incognito || !wasShared) return;
  try {
    await client.request("browser.page.share", { page_id: pageId, shared: false, incognito: false });
  } catch {
    // daemon çevrimdışı: yerel bayrak zaten kapalı
  }
}

/**
 * Yeni bağlantıda çağrılır: daemon açık sekmeleri ve paylaşımları yalnız RAM'de tutar, yeniden başlayınca unutur.
 * Sekmeler yeniden bildirilir; daemon'da kalmayan paylaşım süresi dolmadıysa baştan kurulur.
 */
export async function resyncBrowserAfterReconnect(): Promise<void> {
  if (useStore.getState().browserAgentPaused) syncAgentPaused();
  syncOpenBrowserTabs();
  const shared = allBrowserTabs(useStore.getState().browserPages).filter((p) => p.shared && !p.incognito);
  if (shared.length === 0) return;
  let alive: Set<string>;
  try {
    const res = await client.request("browser.page.shared", {});
    alive = new Set(res.pages.map((p) => p.page_id));
  } catch {
    return; // yeniden koptu: sonraki bağlantı dener
  }
  for (const p of shared) {
    const cur = findBrowserTab(useStore.getState().browserPages, p.id)?.tab;
    if (alive.has(p.id) || !cur?.shared || cur.url !== p.url) continue;
    updateBrowserPage(p.id, { shared: false, sharedOrigin: null, sharedExpiresAt: null });
    if (p.sharedExpiresAt == null || Date.now() < p.sharedExpiresAt) void evaluateBrowserSharePolicy(p.id);
  }
}

const sharingPages = new Set<string>();

async function shareBrowserPageNow(pageId: string): Promise<{ ok: boolean; error?: string }> {
  if (sharingPages.has(pageId)) return { ok: false, error: t("Sayfa paylaşımı zaten sürüyor.", "A page share is already in progress.") };
  sharingPages.add(pageId);
  try {
    return await shareBrowserPageNowInner(pageId);
  } finally {
    sharingPages.delete(pageId);
  }
}

async function shareBrowserPageNowInner(pageId: string): Promise<{ ok: boolean; error?: string }> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;
  if (!page) return { ok: false, error: t("Sayfa bulunamadı.", "Page not found.") };
  if (page.incognito) return { ok: false, error: TR.tarayici.paylasYasakKayitsiz };
  if (page.excluded || isHostExcluded(page.url, s.browserExclusions)) {
    return { ok: false, error: TR.tarayici.paylasYasakHaric };
  }
  if (!page.url || !isSafeHttpUrl(page.url) || containsForbiddenLocalPath(page.url)) {
    return { ok: false, error: t("Paylaşmak için geçerli bir http(s) sayfası açık olmalıdır.", "Open a valid http(s) page to share it.") };
  }

  let extracted: string;
  if (insideTauri()) {
    try {
      const raw = await invokeBrowser("browser_extract_text", { pageId });
      extracted = sanitizeSharedText(raw ?? "");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e || t("Sayfa metni okunamadı", "Couldn't read the page text"));
      return { ok: false, error: msg };
    }
  } else {
    const cleanUrl = stripQueryFragment(page.url);
    extracted = sanitizeSharedText(page.title ? `${page.title}\n${cleanUrl}` : cleanUrl);
  }

  // Metin çıkarılırken sayfa değiştiyse/kapandıysa eski URL ile yeni sayfanın metni paylaşılmasın (G10.2 yarışı).
  const after = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
  if (!after || after.url !== page.url || after.incognito || after.excluded) {
    return { ok: false, error: t("Sayfa değişti; paylaşım iptal edildi.", "The page changed; sharing was cancelled.") };
  }

  if (containsForbiddenLocalPath(extracted)) {
    return { ok: false, error: t("Sayfa içeriğinde yasaklı yerel dosya yolu tespit edildi.", "The page contains a blocked local file path.") };
  }

  try {
    await client.request("browser.page.share", {
      page_id: pageId,
      shared: true,
      url: stripQueryFragment(page.url),
      title: sanitizeTitle(page.title),
      text: extracted,
      incognito: false,
      has_password_field: Boolean(page.hasPasswordField),
    });
    const now = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
    if (!now || now.url !== page.url) {
      // İstek sürerken sayfa değişti/kapandı: daemon'daki eski metni hemen geri al.
      void client.request("browser.page.share", { page_id: pageId, shared: false, incognito: false }).catch(() => undefined);
      return { ok: false, error: t("Sayfa değişti; paylaşım iptal edildi.", "The page changed; sharing was cancelled.") };
    }
    updateBrowserPage(pageId, {
      shared: true,
      sharedOrigin: originOf(page.url),
      sharedExpiresAt: Date.now() + BROWSER_SHARE_TTL_MS,
      error: null,
    });
    return { ok: true };
  } catch (e) {
    const msg = (e as Error).message || t("Sayfa metni paylaşılamadı", "Couldn't share the page text");
    return { ok: false, error: msg };
  }
}

/**
 * Sayfa yüklendikten sonra güvenlik kapılarını (kayıtsız, hariç, auth yolu) denetler:
 * herhangi biri eşleşirse paylaşımı otomatik kapatır; hepsi temizse ve kullanıcı kapatmadıysa varsayılan olarak paylaşır.
 * Kasa kaydı ve şifre alanı artık paylaşımı engellemez; yalnız bilgi rozeti için işaretlenir.
 */
export async function evaluateBrowserSharePolicy(pageId: string): Promise<void> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;
  if (!page || page.incognito) return;
  const targetUrl = page.url;
  if (!targetUrl || !isSafeHttpUrl(targetUrl) || containsForbiddenLocalPath(targetUrl)) return;

  if (page.excluded || isHostExcluded(targetUrl, s.browserExclusions)) {
    if (page.shared) await unshareBrowserPage(pageId, true);
    return;
  }

  let hasKasaEntry = false;
  if (s.kasa?.unlocked) {
    try {
      const cand = await client.request("kasa.fill.candidates", { url: stripQueryFragment(targetUrl) });
      hasKasaEntry = Boolean(cand?.has_entry || (cand?.candidates?.length ?? 0) > 0);
    } catch {
      hasKasaEntry = false;
    }
  }

  let pwDetected = false;
  if (insideTauri() && isPageMounted(pageId)) {
    const pw = await tryInvokeBrowser("browser_has_password_field", { pageId });
    if (typeof pw === "boolean") pwDetected = pw;
  }

  const cur = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
  if (!cur || cur.url !== targetUrl || cur.incognito) return;
  // B2-R1: aynı belge boyunca tek yönlü — "Şifreyi göster" (type=text) bayrağı düşüremez.
  const hasPasswordField = Boolean(cur.hasPasswordField) || pwDetected;
  if (cur.hasKasaEntry !== hasKasaEntry || cur.hasPasswordField !== hasPasswordField) {
    updateBrowserPage(pageId, { hasKasaEntry, hasPasswordField });
  }
  syncOpenBrowserTabs();

  // Şifre alanı artık paylaşımı engellemez; alan değeri shell çıkarımında okunmaz/maskelenir (SSO giriş formu).
  if (cur.shareDesired !== false && !cur.shared) {
    await shareBrowserPageNow(pageId);
  }
}

/** Araç çubuğundaki "Ajanla paylaş" düğmesini açar/kapatır (G10). */
export async function toggleBrowserShare(pageId: string): Promise<{ ok: boolean; error?: string }> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;
  if (!page) return { ok: false, error: t("Sayfa bulunamadı.", "Page not found.") };
  if (page.incognito) return { ok: false, error: TR.tarayici.paylasYasakKayitsiz };
  if (page.excluded || isHostExcluded(page.url, s.browserExclusions)) {
    return { ok: false, error: TR.tarayici.paylasYasakHaric };
  }
  if (page.shared) {
    updateBrowserPage(pageId, { shareDesired: false });
    await unshareBrowserPage(pageId, true);
    return { ok: true };
  }
  updateBrowserPage(pageId, { shareDesired: true });
  return shareBrowserPageNow(pageId);
}

/** Yeni bir dahili tarayıcı bölmesi veya mevcut bölme içinde Chrome tarzı yeni sekme açar. */
export function openBrowserPage(
  rawUrl = "",
  opts?: {
    incognito?: boolean;
    inTabId?: string;
    inPaneId?: string;
    newTab?: boolean;
    preferSplit?: boolean;
    useHomepage?: boolean;
    /** Sekme bu sekmenin hemen sağında açılır (bağlantıdan açılanlar). */
    afterTabId?: string;
    /** Sekme arkada açılır: etkin sekme değişmez, sayfa seçilince yüklenir. */
    background?: boolean;
    /** Ajan açıyor: sekme bölmesinde öne gelir ama kullanıcının bulunduğu bölme ve klavye odağı değişmez. */
    keepFocus?: boolean;
  },
): string | null {
  const s = useStore.getState();
  if (allBrowserTabs(s.browserPages).length >= MAX_BROWSER_TABS) {
    s.set({ notice: TR.tarayici.sekmeLimiti });
    return null;
  }

  const incognito = Boolean(opts?.incognito);
  let cleanUrl = "";
  const effectiveRaw = rawUrl.trim() || (opts?.useHomepage && !incognito ? getBrowserHomepage(s.settings) : "");
  if (effectiveRaw) {
    const norm = normalizeAddressInput(effectiveRaw);
    if (!norm.ok) {
      s.set({ notice: norm.error });
      return null;
    }
    cleanUrl = norm.url;
  }

  const excluded = cleanUrl ? isHostExcluded(cleanUrl, s.browserExclusions) : false;
  const id = `p${++browserPageSeq}`;
  const tab: BrowserPageState = {
    id,
    url: cleanUrl,
    title: "",
    loading: Boolean(cleanUrl && insideTauri() && !opts?.background),
    canGoBack: false,
    canGoForward: false,
    incognito,
    excluded,
    shared: false,
    shareDesired: !incognito,
    hasKasaEntry: false,
    hasPasswordField: false,
    sharedOrigin: null,
    sharedExpiresAt: null,
    muted: false,
    crashed: null,
    blocked: null,
    error: null,
    visitId: null,
    visitStartedAt: null,
    redirectChain: [],
    favicon: cleanUrl ? faviconFor(cleanUrl) : null,
  };

  // Mevcut bir tarayıcı bölmesinin içine Chrome tarzı yeni sekme ekleme
  if (opts?.inPaneId) {
    const targetPane = s.browserPages.find((p) => p.id === opts.inPaneId);
    if (targetPane) {
      const prevActive = activeTabOfPane(targetPane);
      const list = paneTabs(targetPane);
      const after = opts.afterTabId ? list.findIndex((p) => p.id === opts.afterTabId) : -1;
      const nextTabs = after < 0 ? [...list, tab] : [...list.slice(0, after + 1), tab, ...list.slice(after + 1)];
      if (opts.background) {
        useStore.setState((cur) => ({
          browserPages: cur.browserPages.map((p) => (p.id === targetPane.id ? mirrorActiveTabOnPane(p, nextTabs, prevActive.id) : p)),
        }));
        if (!incognito) syncOpenBrowserTabs();
        return id;
      }
      if (insideTauri() && isPageMounted(prevActive.id)) {
        void tryInvokeBrowser("browser_set_visible", { pageId: prevActive.id, visible: false });
      }
      useStore.setState((cur) => ({
        browserPages: cur.browserPages.map((p) => (p.id === targetPane.id ? mirrorActiveTabOnPane(p, nextTabs, id) : p)),
      }));
      if (!opts.keepFocus || !canStayInPlace(targetPane.id, id)) {
        useStore.getState().go("terminals", { terminalId: paneIdForPage(targetPane.id) });
      }
      if (!incognito) syncOpenBrowserTabs();
      if (!insideTauri() && cleanUrl && !incognito && !excluded) {
        void recordBrowserVisit(id, cleanUrl, "");
        void evaluateBrowserSharePolicy(id);
      }
      return id;
    }
  }

  const paneId = paneIdForPage(id);
  const paneEntry: BrowserPageState = { ...tab, activeTabId: id, tabs: [tab] };
  useStore.setState((cur) => ({ browserPages: [...cur.browserPages, paneEntry] }));

  let next = liveLayout();
  const targetTabId = opts?.inTabId
    ?? (opts?.preferSplit
      ? next.tabs.find((t) => t.panes.includes(s.terminalId ?? ""))?.id ?? next.tabs[0]?.id
      : undefined);

  if (!opts?.newTab && targetTabId) {
    const targetTab = next.tabs.find((t) => t.id === targetTabId);
    if (targetTab && targetTab.panes.length < MAX_PANES) {
      next = addPane(next, targetTabId, paneId, paneAspect());
    }
  }

  commitLayout(next, { skipPersist: incognito || excluded });
  const beside = next.tabs.find((x) => x.panes.includes(paneId))?.panes.includes(s.terminalId ?? "");
  if (!opts?.keepFocus || s.view !== "terminals" || !beside) useStore.getState().go("terminals", { terminalId: paneId });

  if (!incognito) syncOpenBrowserTabs();

  // Tauri dışı (5173 web) kipinde sayfa yükleme olayı gelmeyeceğinden ziyareti ve varsayılan paylaşımı hemen işlet
  if (!insideTauri() && cleanUrl && !incognito && !excluded) {
    void recordBrowserVisit(id, cleanUrl, "");
    void evaluateBrowserSharePolicy(id);
  }
  return id;
}

/** Var olan bir tarayıcı bölmesinde yeni Chrome tarzı sekme açar (bölme yoksa yeni bölme açar). */
export function openBrowserTab(
  paneId: string,
  rawUrl = "",
  opts?: { incognito?: boolean; useHomepage?: boolean; afterTabId?: string; background?: boolean; keepFocus?: boolean },
): string | null {
  return openBrowserPage(rawUrl, { ...opts, inPaneId: paneId });
}

/** Çok sekmeli bölmede hedef sekmeye geçer: önceki sekmenin WebView2'sini gizler, daemon'a etkin sekmeyi bildirir. */
export function selectBrowserTab(tabId: string, opts?: { keepFocus?: boolean }): boolean {
  const s = useStore.getState();
  const found = findBrowserTab(s.browserPages, tabId);
  if (!found) return false;
  const { pane, tab } = found;
  const prevActive = activeTabOfPane(pane);
  if (prevActive.id !== tab.id && insideTauri() && isPageMounted(prevActive.id)) {
    void tryInvokeBrowser("browser_set_visible", { pageId: prevActive.id, visible: false });
  }
  const tabs = paneTabs(pane);
  useStore.setState((cur) => ({
    browserPages: cur.browserPages.map((p) => (p.id === pane.id ? mirrorActiveTabOnPane(p, tabs, tab.id) : p)),
  }));
  const paneDomId = paneIdForPage(pane.id);
  if ((useStore.getState().terminalId !== paneDomId || useStore.getState().view !== "terminals")
    && !(opts?.keepFocus && canStayInPlace(pane.id, tab.id))) {
    useStore.getState().go("terminals", { terminalId: paneDomId });
  }
  syncOpenBrowserTabs();
  return true;
}

/** Bakılan terminal sekmesinde zaten duran (kayıtsız olmayan) tarayıcı bölmesi: bağlantı yeni bölme açmak yerine oraya gider. */
function visibleBrowserPane(): BrowserPageState | null {
  const s = useStore.getState();
  const tab = liveLayout().tabs.find((x) => x.panes.includes(s.terminalId ?? ""));
  for (const paneId of tab?.panes ?? []) {
    const pid = pageIdOf(paneId);
    const pane = pid ? s.browserPages.find((p) => p.id === pid) : undefined;
    if (pane && !activeTabOfPane(pane).incognito) return pane;
  }
  return null;
}

/** Geçmişten ya da önerilerden seçilen adres: görünen tarayıcı bölmesinde sekme olarak, yoksa yeni sekmede açılır. */
export function openBrowserVisit(url: string): string | null {
  const pane = visibleBrowserPane();
  if (!pane) return openBrowserPage(url, { newTab: true });
  const active = activeTabOfPane(pane);
  if (!active.url) {
    void navigateBrowserPage(active.id, url);
    return active.id;
  }
  return openBrowserTab(pane.id, url, { afterTabId: active.id });
}

/** Son kapanan sekmeyi (ya da listeden seçileni) geri açar. */
export function reopenClosedBrowserTab(paneId: string, url?: string): string | null {
  const list = useStore.getState().browserClosed;
  const hit = url ? list.find((x) => x.url === url) : list[0];
  if (!hit) return null;
  const pane = useStore.getState().browserPages.find((p) => p.id === paneId);
  const active = pane ? activeTabOfPane(pane) : null;
  let id: string | null;
  if (active && !active.url && !active.incognito) {
    void navigateBrowserPage(active.id, hit.url);
    id = active.id;
  } else id = openBrowserTab(paneId, hit.url);
  if (id) useStore.setState((cur) => ({ browserClosed: cur.browserClosed.filter((x) => x.url !== hit.url) }));
  return id;
}

/** Önceki oturumun sekmelerini bu bölmede geri açar: ilki öne gelir, kalanlar seçilince yüklenir. */
export function reopenLastSession(paneId: string): void {
  const [first, ...rest] = takeLastSession();
  if (!first) return;
  const pane = useStore.getState().browserPages.find((p) => p.id === paneId);
  const active = pane ? activeTabOfPane(pane) : null;
  if (active && !active.url && !active.incognito) void navigateBrowserPage(active.id, first.url);
  else openBrowserTab(paneId, first.url);
  for (const x of rest) if (openBrowserTab(paneId, x.url, { background: true }) === null) break;
}

/** Tarayıcı bölmesiyle aynı sekmede duran ilk terminal ("Adresi terminale yaz" buraya yazar). */
export function terminalBesidePane(paneId: string): string | null {
  const s = useStore.getState();
  const own = paneIdForPage(paneId);
  const tab = liveLayout().tabs.find((x) => x.panes.includes(own));
  return tab?.panes.find((id) => s.terminals.some((x) => x.id === id && x.status === "running")) ?? null;
}

/** Aynı bölmede sonraki/önceki sekme; tek sekmede false (kısayol uygulamaya kalır). */
export function cycleBrowserTab(tabId: string, step: 1 | -1): boolean {
  const found = findBrowserTab(useStore.getState().browserPages, tabId);
  if (!found) return false;
  const tabs = paneTabs(found.pane);
  if (tabs.length < 2) return false;
  const at = tabs.findIndex((p) => p.id === tabId);
  return selectBrowserTab(tabs[(at + step + tabs.length) % tabs.length].id);
}

/** Sekmeyi aynı bölmede yeni sıraya taşır (şeritte sürükleme); etkin sekme değişmez. */
export function moveBrowserTab(tabId: string, to: number): boolean {
  const pane = findBrowserTab(useStore.getState().browserPages, tabId)?.pane;
  if (!pane) return false;
  const tabs = paneTabs(pane);
  const from = tabs.findIndex((p) => p.id === tabId);
  if (to === from || to < 0 || to >= tabs.length) return false;
  const next = tabs.filter((p) => p.id !== tabId);
  next.splice(to, 0, tabs[from]);
  useStore.setState((cur) => ({
    browserPages: cur.browserPages.map((p) => (p.id === pane.id ? mirrorActiveTabOnPane(p, next, activeTabOfPane(pane).id) : p)),
  }));
  return true;
}

export const ZOOM_STEPS = [0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3] as const;
const keepSiteZoom = (page: BrowserPageState, zoom: number) => {
  if (!page.incognito && !page.excluded && page.url) rememberSiteZoom(page.url, zoom);
};

/** Yakınlaştırma basamağı: +1 büyüt, -1 küçült, 0 %100. */
export function zoomBrowserPage(pageId: string, step: 1 | -1 | 0): void {
  const page = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
  if (!page) return;
  const cur = page.zoom ?? 1;
  const next = step === 0 ? 1
    : step > 0 ? ZOOM_STEPS.find((z) => z > cur + 0.005) ?? cur
      : [...ZOOM_STEPS].reverse().find((z) => z < cur - 0.005) ?? cur;
  if (next === cur) return;
  updateBrowserPage(pageId, { zoom: next });
  keepSiteZoom(page, next);
  void tryInvokeBrowser("browser_set_zoom", { pageId, factor: next });
}

/** Yıldız: sayfayı yer imlerine ekler ya da çıkarır (ayarlarda saklanır). */
export async function toggleBookmark(url: string, title: string): Promise<void> {
  const s = useStore.getState();
  const next = toggledBookmarks(readBookmarks(s.settings), url, title);
  if (!next) {
    s.set({ notice: t(`Yer imi eklenemedi (en çok ${BOOKMARK_MAX} tane).`, `Couldn't add the bookmark (${BOOKMARK_MAX} at most).`) });
    return;
  }
  try {
    await setSetting(BROWSER_BOOKMARKS_KEY, next.map((b) => ({ ...b })));
  } catch (e) {
    s.set({ notice: (e as Error).message || t("Yer imi kaydedilemedi.", "Couldn't save the bookmark.") });
  }
}

export function toggleBrowserMute(pageId: string): void {
  const page = findBrowserTab(useStore.getState().browserPages, pageId)?.tab;
  if (!page) return;
  updateBrowserPage(pageId, { muted: !page.muted });
  void tryInvokeBrowser("browser_set_muted", { pageId, muted: !page.muted });
}

/** Klavye odağı sayfaya geçer (adres girilince, sekme seçilince). */
export function focusBrowserPage(pageId: string): void {
  if (insideTauri() && isPageMounted(pageId)) void tryInvokeBrowser("browser_focus", { pageId });
}

/** Sekme değişince ya da öneri listesi kapanınca: sayfa görünür olduktan sonra odak verilir (gizli sayfa odak almaz). */
export function focusBrowserPageSoon(pageId: string): void {
  setTimeout(() => {
    const found = findBrowserTab(useStore.getState().browserPages, pageId);
    if (found && activeTabOfPane(found.pane).id === pageId) focusBrowserPage(pageId);
  }, 80);
}

/** Günlük Bakış, Notlar ve terminal içi http(s) bağlantılarını dahili tarayıcıda açar. */
export function openBrowserUrl(url: string, opts?: { preferSplit?: boolean }): boolean {
  if ((!isSafeHttpUrl(url) && !isLocalPageUrl(url)) || containsForbiddenLocalPath(url)) {
    if (isLoopbackUrl(url)) useStore.getState().set({ notice: loopbackMessage() });
    return false;
  }
  const pane = opts?.preferSplit ? visibleBrowserPane() : null;
  if (pane) {
    const same = paneTabs(pane).find((p) => p.url === url);
    return same ? selectBrowserTab(same.id) : openBrowserTab(pane.id, url) !== null;
  }
  return openBrowserPage(url, { preferSplit: opts?.preferSplit, newTab: !opts?.preferSplit }) !== null;
}

/** Var olan bir tarayıcı bölmesinde yeni adrese gider (G3/G4/G10.2). */
export async function navigateBrowserPage(pageId: string, rawUrl: string): Promise<{ ok: boolean; error?: string }> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;
  if (!page) return { ok: false, error: t("Sayfa bulunamadı.", "Page not found.") };

  const norm = resolveAddressInput(rawUrl, s.settings);
  // Yazım hatası sayfanın durumu değildir: açık sayfa olduğu gibi kalır, uyarıyı yazan yer gösterir.
  if (!norm.ok) return { ok: false, error: isLoopbackUrl(rawUrl) ? loopbackMessage() : norm.error };

  // Önceki normal ziyaretin süresini güncelle
  if (!page.incognito && !page.excluded && page.visitId != null && page.url) {
    void recordBrowserVisit(pageId, page.url, page.title, { isDurationUpdate: true });
  }

  // G10(2): URL veya origin değiştiğinde mevcut sayfanın paylaşımı anında sıfırlanır (bayat metin kalmasın).
  // Ayar "sayfa değişince paylaşımı kapat" açıksa yeni sayfada kendiliğinden yeniden açılmaz.
  const nextOrigin = originOf(norm.url);
  const navChanged = norm.url !== page.url || nextOrigin !== page.sharedOrigin;
  if (page.shared && navChanged) {
    await unshareBrowserPage(pageId, !page.incognito);
  }
  const autoOff = getShareAutoOffOnNav(s.settings);

  const excluded = isHostExcluded(norm.url, s.browserExclusions);
  const baseChanged = stripQueryFragment(norm.url) !== stripQueryFragment(page.url);
  updateBrowserPage(pageId, {
    url: norm.url,
    excluded,
    shareDesired: navChanged && autoOff ? false : page.shareDesired,
    hasKasaEntry: false,
    // B2-R2: hash-only adreste (…/login#show) şifre bayrağı korunur; yalnız belge/URL tabanı değişince sıfırlanır.
    hasPasswordField: baseChanged ? false : page.hasPasswordField,
    pendingDocumentChange: false,
    loading: insideTauri(),
    error: null,
    crashed: null,
    blocked: null,
    visitId: null,
    visitStartedAt: null,
    redirectChain: [],
    favicon: nextOrigin === originOf(page.url) ? page.favicon : faviconFor(norm.url),
  });
  useStore.setState((cur) => ({
    kasaFillPrompts: cur.kasaFillPrompts.filter((p) => p.page_id !== pageId),
  }));
  if (!page.incognito) syncOpenBrowserTabs();

  if (insideTauri()) {
    // Yerel (localhost) ve genel sayfalar ayrı ortamda açılır: tür değişince sekme kapatılıp yenisiyle yüklenir.
    const swap = isPageMounted(pageId) && isLocalPageUrl(norm.url) !== isLocalPageUrl(page.url) && Boolean(page.url);
    if (swap) {
      await tryInvokeBrowser("browser_close", { pageId });
      markPageMounted(pageId, false);
      updateBrowserPage(pageId, { canGoBack: false, canGoForward: false });
      useStore.setState((cur) => ({ browserPages: [...cur.browserPages] }));
    }
    if (isPageMounted(pageId)) {
      try {
        await invokeBrowser("browser_navigate", { pageId, url: norm.url });
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e || t("Sayfa açılamadı", "Couldn't open the page"));
        updateBrowserPage(pageId, { loading: false, error: msg });
        return { ok: false, error: msg };
      }
    } else notePendingUrl(pageId, norm.url);
  } else if (!page.incognito && !excluded) {
    void recordBrowserVisit(pageId, norm.url, "");
    void evaluateBrowserSharePolicy(pageId);
  }

  return { ok: true };
}

function rememberClosed(tabs: readonly BrowserPageState[]): void {
  useStore.setState((cur) => ({ browserClosed: tabs.reduce(pushClosed, cur.browserClosed) }));
}

/** Tarayıcı sekmesini kapatır; bölmede başka sekme kalıyorsa yalnız bu sekmeyi kapatıp komşuya geçer. */
export async function closeBrowserPage(pageId: string): Promise<void> {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, pageId)?.tab;

  if (page) {
    if (page.shared) await unshareBrowserPage(pageId, !page.incognito);
    if (!page.incognito && !page.excluded && page.visitId != null && page.url) {
      void recordBrowserVisit(pageId, page.url, page.title, { isDurationUpdate: true });
    }
  }

  if (page) rememberClosed([page]);
  lastRecordedUrlByPage.delete(pageId);
  markPageMounted(pageId, false);
  void tryInvokeBrowser("browser_close", { pageId });

  // Bölme beklemeden sonra okunur: bu arada kapanan sekme geri gelmesin, açılan sekme silinmesin.
  const parentPane = findBrowserTab(useStore.getState().browserPages, pageId)?.pane;
  if (page && !parentPane) return; // aynı sekmenin ikinci kapatması
  if (parentPane) {
    const siblings = paneTabs(parentPane);
    if (siblings.length > 1) {
      const idx = siblings.findIndex((t) => t.id === pageId);
      const remaining = siblings.filter((t) => t.id !== pageId);
      const wasActive = activeTabOfPane(parentPane).id === pageId;
      const nextActiveId = wasActive
        ? remaining[Math.min(Math.max(0, idx), remaining.length - 1)].id
        : activeTabOfPane(parentPane).id;
      useStore.setState((cur) => ({
        browserPages: cur.browserPages.map((p) =>
          (p.id === parentPane.id ? mirrorActiveTabOnPane(p, remaining, nextActiveId) : p),
        ),
        kasaFillPrompts: cur.kasaFillPrompts.filter((p) => p.page_id !== pageId),
      }));
      if (!page?.incognito) syncOpenBrowserTabs();
      return;
    }
  }

  const paneKey = parentPane?.id ?? pageId;
  const paneId = paneIdForPage(paneKey);
  const before = liveLayout();
  const remainingPages = useStore.getState().browserPages.filter((p) => p.id !== paneKey);
  const next = removePane(before, paneId);
  const curId = useStore.getState().terminalId;
  const aliveAfter = [...useStore.getState().terminals.map((t) => t.id), ...remainingPages.map((p) => paneIdForPage(p.id))];
  const nextSelected = curId === paneId ? nearestTerminalId(before, paneId, aliveAfter) : curId;

  useStore.setState((cur) => ({
    browserPages: remainingPages,
    terminalId: nextSelected,
    kasaFillPrompts: cur.kasaFillPrompts.filter((p) => p.page_id !== pageId),
  }));
  commitLayout(next, { skipPersist: Boolean(page?.incognito || page?.excluded) });
  if (!page?.incognito) syncOpenBrowserTabs();
}

/** Bölmenin kendisi kapatıldığında içindeki tüm sekmeleri temizleyerek bölmeyi kaldırır. */
export async function closeBrowserPaneAll(paneKey: string): Promise<void> {
  const pane = useStore.getState().browserPages.find((p) => p.id === paneKey);
  if (!pane) {
    await closeBrowserPage(paneKey);
    return;
  }
  const tabs = paneTabs(pane);
  const tabIds = new Set(tabs.map((t) => t.id));
  let anyEphemeral = false;
  rememberClosed(tabs);
  for (const t of tabs) {
    if (t.incognito || t.excluded) anyEphemeral = true;
    if (t.shared) await unshareBrowserPage(t.id, !t.incognito);
    if (!t.incognito && !t.excluded && t.visitId != null && t.url) {
      void recordBrowserVisit(t.id, t.url, t.title, { isDurationUpdate: true });
    }
    lastRecordedUrlByPage.delete(t.id);
    markPageMounted(t.id, false);
    void tryInvokeBrowser("browser_close", { pageId: t.id });
  }
  const paneId = paneIdForPage(paneKey);
  const before = liveLayout();
  const remainingPages = useStore.getState().browserPages.filter((p) => p.id !== paneKey);
  const next = removePane(before, paneId);
  const curId = useStore.getState().terminalId;
  const aliveAfter = [...useStore.getState().terminals.map((t) => t.id), ...remainingPages.map((p) => paneIdForPage(p.id))];
  const nextSelected = curId === paneId ? nearestTerminalId(before, paneId, aliveAfter) : curId;
  useStore.setState((cur) => ({
    browserPages: remainingPages,
    terminalId: nextSelected,
    kasaFillPrompts: cur.kasaFillPrompts.filter((p) => !tabIds.has(p.page_id)),
  }));
  commitLayout(next, { skipPersist: anyEphemeral });
  syncOpenBrowserTabs();
}

/** Birleşik bölme kapatıcı: terminal veya `page:<id>` bölmesini kapatır. */
export function closePane(paneId: string): Promise<void> {
  const pid = pageIdOf(paneId);
  if (pid) return closeBrowserPaneAll(pid);
  return closeTerminal(paneId);
}

/** Rust `masa://browser-state` olayını depoya uygular (origin değişiminde paylaşım sıfırlama + gezinme kaydı). */
export function applyBrowserStateEvent(ev: BrowserEvents["masa://browser-state"]): void {
  const s = useStore.getState();
  const page = findBrowserTab(s.browserPages, ev.pageId)?.tab;
  if (!page) return;

  const nextUrl = ev.url || page.url;
  const urlChanged = Boolean(ev.url && ev.url !== page.url);
  // B2-R2: şifre bayrağı yalnız gerçek belge commit'inde (loading true ile başlayan taban değişimi →
  // hatasız loading false) sıfırlanır; #fragment ve SPA pushState (loading false) bayrağı düşürmez.
  const baseChanged = Boolean(ev.url && stripQueryFragment(ev.url) !== stripQueryFragment(page.url));
  const documentCommitted = !ev.loading && !ev.error && Boolean(page.pendingDocumentChange);
  const nextPendingDocumentChange = ev.loading ? Boolean(page.pendingDocumentChange) || baseChanged : false;
  const nextOrigin = nextUrl ? originOf(nextUrl) : null;
  const originChanged = Boolean(nextOrigin && page.sharedOrigin && nextOrigin !== page.sharedOrigin);

  // G10(2): origin veya URL değiştiğinde önceki sayfanın paylaşımı anında kapanır.
  const autoOff = getShareAutoOffOnNav(s.settings);
  if (page.shared && (urlChanged || originChanged)) {
    void unshareBrowserPage(page.id, !page.incognito);
  }
  if (urlChanged) {
    useStore.setState((cur) => ({
      kasaFillPrompts: cur.kasaFillPrompts.filter((p) => p.page_id !== page.id),
    }));
  }

  const excluded = nextUrl ? isHostExcluded(nextUrl, s.browserExclusions) : page.excluded;
  const cleanTitle = ev.title ? sanitizeTitle(ev.title) : page.title;
  const nextChain = urlChanged && page.loading && page.url
    ? [...page.redirectChain, page.url].slice(-12)
    : (!ev.loading ? [] : page.redirectChain);

  updateBrowserPage(page.id, {
    url: nextUrl,
    title: cleanTitle,
    loading: ev.loading,
    canGoBack: ev.canGoBack,
    canGoForward: ev.canGoForward,
    excluded,
    shareDesired: (urlChanged || originChanged) && autoOff ? false : page.shareDesired,
    hasKasaEntry: urlChanged ? false : page.hasKasaEntry,
    hasPasswordField: documentCommitted ? false : page.hasPasswordField,
    pendingDocumentChange: nextPendingDocumentChange,
    error: ev.error,
    // Yeni belge açılıyor: önceki sayfanın "engellendi" şeridi artık bu sayfayı anlatmaz.
    blocked: ev.loading && baseChanged ? null : page.blocked,
    // Yeni sitenin simgesi gelene dek eskisi durmasın.
    favicon: urlChanged && originOf(nextUrl) !== originOf(page.url) ? faviconFor(nextUrl) : page.favicon,
    redirectChain: nextChain,
  });
  // Site başına yakınlaştırma: başka siteye geçince o sitenin oranı uygulanır (yoksa %100).
  if (!ev.loading && nextUrl && !page.incognito) {
    const want = siteZoom(nextUrl);
    if (want !== (page.zoom ?? 1)) {
      updateBrowserPage(page.id, { zoom: want });
      void tryInvokeBrowser("browser_set_zoom", { pageId: page.id, factor: want });
    }
  }

  if (!ev.loading && !ev.error && nextUrl && isSafeHttpUrl(nextUrl)) {
    const clean = historyUrl(nextUrl);
    if (!page.incognito && !excluded && clean && lastRecordedUrlByPage.get(page.id) !== clean) {
      void recordBrowserVisit(page.id, nextUrl, cleanTitle);
    }
    if (!page.incognito) {
      syncOpenBrowserTabs();
      void evaluateBrowserSharePolicy(page.id);
    }
  }
}

/** Rust `masa://browser-detail`: site simgesi, ses, yakınlaştırma ve klavye odağı. */
export function applyBrowserDetailEvent(ev: BrowserEvents["masa://browser-detail"]): void {
  const s = useStore.getState();
  const found = findBrowserTab(s.browserPages, ev.pageId);
  if (!found) return;
  const patch: Partial<BrowserPageState> = {};
  if (typeof ev.favicon === "string") {
    patch.favicon = isFaviconData(ev.favicon) ? ev.favicon : null;
    if (patch.favicon && !found.tab.incognito) rememberFavicon(found.tab.url, patch.favicon);
  }
  if (typeof ev.audible === "boolean") patch.audible = ev.audible;
  if (typeof ev.muted === "boolean") patch.muted = ev.muted;
  if (typeof ev.zoom === "number" && ev.zoom > 0) {
    patch.zoom = Math.round(ev.zoom * 100) / 100;
    // Ctrl + tekerlek: siteye yazılır. Sayfa değişirken gelen değer eski sitenindir, yazılmaz.
    if (!found.tab.loading) keepSiteZoom(found.tab, patch.zoom);
  }
  if (Object.keys(patch).length > 0) updateBrowserPage(ev.pageId, patch);
  // Sayfaya tıklanınca bölme de odaklanır: sonraki kısayol ve "Böl" doğru bölmeye gider.
  if (ev.focused) {
    const paneId = paneIdForPage(found.pane.id);
    if (s.view === "terminals" && s.terminalId !== paneId) s.go("terminals", { terminalId: paneId });
  }
}

/** Rust `masa://browser-blocked` olayını uygular (indirme / gezinme / dış şema / popup). */
export function applyBrowserBlockedEvent(ev: BrowserEvents["masa://browser-blocked"]): void {
  // Sayfanın içindeki bir çerçevenin (reklam, izleyici) engellenmesi kullanıcıyı ilgilendirmez: sayfa çalışmaya devam eder.
  if (ev.kind === "navigation" && ev.reason.includes("çerçeve")) return;
  updateBrowserPage(ev.pageId, {
    blocked: { kind: ev.kind, url: ev.url, reason: ev.reason, at: Date.now() },
  });
}

/** Rust `masa://browser-crashed` olayını uygular (çökme kartı; terminaller etkilenmez). */
export function applyBrowserCrashedEvent(ev: BrowserEvents["masa://browser-crashed"]): void {
  // Sayfa window.close() dedi: kabuk kaydı zaten sildi; çökme kartı yerine bölme normal kapanışla kaldırılır.
  if (ev.reason === BROWSER_CLOSED_BY_PAGE) {
    void closeBrowserPage(ev.pageId);
    return;
  }
  // Takılan sayfanın süreci yaşar ve kendine gelebilir: kapatılmaz, yalnız bildirilir (sonraki durum olayı siler).
  if (ev.reason === BROWSER_UNRESPONSIVE) {
    updateBrowserPage(ev.pageId, {
      error: t("Sayfa yanıt vermiyor. Biraz bekle ya da sayfayı yenile.", "The page isn't responding. Wait a moment or reload it."),
    });
    return;
  }
  markPageMounted(ev.pageId, false);
  // Kabuk çöken görünümü tutar: kapatılmazsa çökme kartının üstünde kalır, "Yenile" de onu olduğu gibi geri getirir.
  void tryInvokeBrowser("browser_close", { pageId: ev.pageId });
  const page = findBrowserTab(useStore.getState().browserPages, ev.pageId)?.tab;
  if (page?.shared) void unshareBrowserPage(ev.pageId, !page.incognito);
  updateBrowserPage(ev.pageId, { crashed: ev.reason || t("Tarayıcı süreci kapandı.", "The browser process closed."), loading: false });
}

/** Kapanışta (`masa://browser-shutdown`) açık normal sekmelerin kalış sürelerini daemon'a yazar; kayıtsız/hariç sekmeye istek atılmaz. */
export async function flushBrowserVisits(): Promise<void> {
  const pages = allBrowserTabs(useStore.getState().browserPages)
    .filter((p) => !p.incognito && !p.excluded && p.visitId != null && p.url);
  await Promise.all(pages.map((p) => recordBrowserVisit(p.id, p.url, p.title, { isDurationUpdate: true })));
}

/** v0.3 (6): Süren ajan tarayıcı işlemini anında durdurur (Esc veya izin kapatma). */
export function abortAgentBrowserAction(reason = "kullanıcı durdurdu (Esc)", paused?: boolean): void {
  agentAbortGen += 1;
  answerAgentAsk(false);
  if (agentSessionTimer) clearTimeout(agentSessionTimer);
  useStore.setState({ browserAgentActivity: null, browserAgentRequests: [], browserAgentSession: null });
  void client.request("browser.agent.stop", paused === undefined ? { reason } : { reason, paused }).catch(() => undefined);
}

/** Durdur düğmesi ve Esc: süren adımı keser, kullanıcı Devam et diyene kadar yeni isteği de yürütmez. */
export function pauseAgentBrowser(): void {
  setAgentPaused(true);
  abortAgentBrowserAction("kullanıcı durdurdu; Devam et diyene kadar tarayıcıyı kullanma", true);
}

/** Durdur uygulama yeniden açılınca da geçerlidir; daemon da bilir, paylaşılan sayfa metni de kapanır. */
function setAgentPaused(paused: boolean): void {
  useStore.setState({ browserAgentPaused: paused });
  try {
    if (paused) localStorage.setItem(AGENT_PAUSED_STORE, "1"); else localStorage.removeItem(AGENT_PAUSED_STORE);
  } catch { /* depo kapalı */ }
}

/** Bağlantı kurulunca daemon'a son durumu bildirir (daemon yeniden başlamışsa Durdur'u unutmuştur). */
function syncAgentPaused(): void {
  const paused = useStore.getState().browserAgentPaused;
  void client.request("browser.agent.stop", { reason: "bağlantı yenilendi", paused }).catch(() => undefined);
}

export function resumeAgentBrowser(): void {
  setAgentPaused(false);
  syncAgentPaused();
}

/** Ajanın sorulan adımı (para, kalıcı silme, kart, yanlış yere gidiyor olabilecek şifre): kullanıcı tek tuşla yanıtlar; Durdur ve süre dolması "hayır"dır. */
const AGENT_PAUSED_STORE = "masa.ajan_tarayicida_durdu";
const AGENT_ASK_MS = 60_000;
let askDone: ((ok: boolean) => void) | null = null;
/** Kart izni aynı sayfadaki öteki alanlar için de geçerlidir (form her kutuda sormasın); ödeme ve silme her seferinde sorulur. */
let secretOk: { page: string; until: number } | null = null;

/** Ajanın yazdığı şifreler: hangi sitede kullanıldı. Şifre tutulmaz, yalnız bu açılışa özgü tuzla özeti; Purrdesk kapanınca biter. */
const passwordSites = new Map<string, string>();
const salt = crypto.randomUUID();
async function passwordKey(text: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(salt + text));
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
}
/** Şifre her seferinde sorulmaz (Cebrail, 31.12.2026); yalnız yanlış yere gidiyor olabilecekse sorulur. Sorulacaksa nedeni. */
function passwordDoubt(key: string, site: string, sendsTo: string): string {
  const before = passwordSites.get(key);
  return sendsTo ? t(`form onu başka bir siteye gönderiyor (${sendsTo})`, `the form sends it to another site (${sendsTo})`)
    : before && before !== site ? t(`aynı şifre az önce ${before} sitesinde kullanıldı`, `the same password was just used on ${before}`) : "";
}

export function answerAgentAsk(ok: boolean): void {
  askDone?.(ok);
}

const hostOf = (url: string) => { try { return new URL(url).host; } catch { return ""; } };

async function askAgentStep(tab: BrowserPageState, kind: string, label: string): Promise<boolean> {
  const page = `${tab.id} ${stripQueryFragment(tab.url)}`;
  if (kind === "secret" && secretOk?.page === page && Date.now() < secretOk.until) return true;
  const ok = await new Promise<boolean>((resolve) => {
    const timer = setTimeout(() => askDone?.(false), AGENT_ASK_MS);
    // Sorulan sekme kapanır, çöker, başka siteye geçer ya da ajan izni kapanırsa soru da biter; ajanın sırası boşuna beklemez.
    const host = hostOf(tab.url);
    const unwatch = useStore.subscribe((s) => {
      const cur = findBrowserTab(s.browserPages, tab.id)?.tab;
      if (!cur || cur.crashed || hostOf(cur.url) !== host || !getBrowserAgentControlEnabled(s.settings)) askDone?.(false);
    });
    askDone = (v) => { clearTimeout(timer); unwatch(); askDone = null; useStore.setState({ browserAgentAsk: null }); resolve(v); };
    useStore.setState({ browserAgentAsk: { pageId: tab.id, kind, label: sanitizeTitle(label), host } });
  });
  if (ok && kind === "secret") secretOk = { page, until: Date.now() + 5 * 60_000 };
  return ok;
}

const AGENT_SESSION_MS = 20_000;
const AGENT_LOAD_MS = 8_000;
let agentSessionTimer: ReturnType<typeof setTimeout> | null = null;

/** Adımın bittiğini şeride yazar; ajan 20 sn yeni istek göndermezse şerit kalkar. */
function noteAgentStep(pageId: string, action: string): void {
  const cur = useStore.getState().browserAgentSession;
  useStore.setState({ browserAgentSession: { pageId, action, steps: cur?.pageId === pageId ? cur.steps + 1 : 1 } });
  if (agentSessionTimer) clearTimeout(agentSessionTimer);
  agentSessionTimer = setTimeout(() => useStore.setState({ browserAgentSession: null }), AGENT_SESSION_MS);
}

/** Ajanın dokunamayacağı adres: hariç tutulan site. Bu bilgisayardaki sayfa, kullanıcı kendisi hariç tutmadıysa açıktır. */
function agentBlocked(url: string): boolean {
  const ex = useStore.getState().browserExclusions;
  if (!url) return false;
  if (isLocalPageUrl(url)) return (ex?.custom ?? []).includes(new URL(url).hostname.replace(/^\[|\]$/g, ""));
  return isHostExcluded(url, ex);
}
const agentTabBlocked = (tab: BrowserPageState) => (tab.excluded && !isLocalPageUrl(tab.url)) || agentBlocked(tab.url);

const agentAct = (pageId: string, action: string, refId = "", text = "", deltaY = 0) =>
  invokeBrowser("browser_agent_act", { pageId, action, refId, text, deltaY });
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * Sayfanın okunabilir olmasını bekler: belge açılmış, adımın başlattığı istekler bitmiş ("net", en çok 2,5 sn) ve sayfa
 * 80 ms'dir değişmiyor. Görsellerin, reklamların bitmesi beklenmez.
 * `expectNew`: gezinme başladı, eski belge gidene kadar beklenir. Hep oynayan sayfada (sayaç, animasyon) yarım saniye, yeni sayfada 1,2 sn sonra bırakılır.
 */
async function settleAgentPage(tabId: string, aborted: () => boolean, deadline: number, expectNew = false): Promise<{ tab: BrowserPageState | null; fresh: boolean }> {
  const find = () => findBrowserTab(useStore.getState().browserPages, tabId)?.tab ?? null;
  if (!insideTauri()) return { tab: find(), fresh: false };
  const endAt = Math.min(deadline, Date.now() + AGENT_LOAD_MS);
  const startedAt = Date.now();
  let cap = startedAt + (expectNew ? 1200 : 500);
  let fresh = false;
  while (!aborted() && Date.now() < endAt) {
    const tab = find();
    if (!tab || tab.crashed || tab.error) return { tab, fresh };
    if (isPageMounted(tabId)) {
      const st = /^ok:(same|new):(quiet|busy|loading|net|wait)$/.exec((await agentAct(tabId, "state").catch(() => "")) ?? "");
      if (!st && !tab.loading) return { tab, fresh };
      if (st) {
        if (st[1] === "new" && !fresh) { fresh = true; cap = Date.now() + 1200; }
        if (st[2] === "net") cap = Math.max(cap, Date.now() + 150);
        const calm = st[2] === "quiet" || (st[2] === "busy" && Date.now() > cap);
        // Aynı sayfanın içinde gezinme (#bölüm) belgeyi değiştirmez: yükleme bittiyse beklenmez.
        if (calm && (fresh || (!tab.loading && (!expectNew || Date.now() - startedAt > 600)))) return { tab: find(), fresh };
      }
    }
    await pause(20);
  }
  return { tab: find(), fresh };
}

type AgentStep = Pick<BrowserAgentPrompt, "ref" | "text" | "delta_y" | "wait_ms" | "submit"> & { action: string };
interface AgentRun { aborted: () => boolean; deadline: number; asking: () => Promise<void> }

/** Sayfa hazırlanırken geçici olan engeller: öğe birazdan açılır, etkinleşir ya da önündeki kapanır. */
const NOT_YET = /üstünü başka bir şey|görünür değil|şu an kullanılamıyor/;
const NOT_YET_BATCH = /üstünü başka bir şey|görünür değil|şu an kullanılamıyor|böyle bir seçenek yok/;

/** Tek ajan adımı. Olmazsa nedenini hata olarak fırlatır. `changed`: sayfa değişti, öğe numaraları geçersiz.
 *  `more`: ardından adım var; sayfa bir şey yüklemiyorsa durulması beklenmez, sıradaki adım engele takılırsa kısa süre yeniden denenir. */
async function runAgentStep(tab: BrowserPageState, step: AgentStep, run: AgentRun, more = false, after = false): Promise<{ note: string; changed: boolean }> {
  if (step.action === "wait") {
    const endAt = Math.min(run.deadline, Date.now() + Math.max(50, Math.min(10_000, step.wait_ms ?? 500)));
    while (Date.now() < endAt && !run.aborted()) {
      if (step.text && await agentAct(tab.id, "find", "", step.text) === "ok:found") return { note: "metin göründü", changed: false };
      await pause(Math.min(50, Math.max(5, endAt - Date.now())));
    }
    if (step.text && !run.aborted()) throw new Error("beklenen metin görünmedi");
    return { note: "beklendi", changed: false };
  }
  noteAgentStep(tab.id, step.action);
  let res: string | null;
  if (step.action === "back") {
    if (!tab.canGoBack) throw new Error("geri gidilecek sayfa yok");
    await agentAct(tab.id, "mark").catch(() => "");
    await invokeBrowser("browser_go_back", { pageId: tab.id });
    res = "önceki sayfaya dönüldü";
  } else {
    const action = step.action === "type" && step.submit ? "submit" : step.action;
    const act = (flag: string) => agentAct(tab.id, action + flag, step.ref ?? "", step.text ?? "", step.delta_y ?? 0);
    const allow = async (kind: string, label: string) => {
      await run.asking();
      if (!await askAgentStep(tab, kind, label)) throw new Error("kullanıcı bu adıma izin vermedi; yeniden deneme, ona sor");
      run.deadline = Date.now() + 12_000;
      if (run.aborted()) throw new Error("işlem durduruldu");
    };
    const triedAt = Date.now();
    for (;;) {
      try { res = await act(""); break; } catch (e) {
        const late = Date.now() - triedAt > (after ? 1500 : 800) || Date.now() > run.deadline || run.aborted();
        if (late || !(after ? NOT_YET_BATCH : NOT_YET).test(e instanceof Error ? e.message : String(e))) throw e;
        await pause(50);
      }
    }
    // Şifre kutusu: "pw:site:başka hedef". Yeri doğruysa sorulmadan yazılır; "~" yalnız bu kapıyı açar.
    let flag = "";
    const pw = /^pw:([^:]*):(.*)$/.exec(res ?? "");
    if (pw) {
      const key = await passwordKey(step.text ?? "");
      const doubt = passwordDoubt(key, pw[1], pw[2]);
      if (doubt) await allow("password", doubt);
      flag = "~";
      // Soru beklerken form değiştiyse denetim yeni hâliyle yinelenir.
      if (doubt && await act("") !== res) throw new Error("soru beklerken sayfa değişti; yeniden özetle");
      res = await act(flag);
      passwordSites.set(key, pw[1]);
    }
    const asked = /^ask:(\w+):(.*)$/s.exec(res ?? "");
    if (asked) {
      await allow(asked[1], asked[2]);
      // Soru beklerken düğme değiştiyse izin ona geçmez.
      const again = await act(flag);
      if (again !== res) {
        if (!again?.startsWith("ok:")) throw new Error("soru beklerken sayfa değişti; yeniden özetle");
        res = again;
      } else res = await act("!");
    }
    res = res?.replace(/:said$/, "; sayfa bir kutu gösterdi, metni özetin başında") ?? res;
    if (action === "type") return { note: res || "tamam", changed: false };
    if (action === "scroll") return { note: res === "ok:scroll_end" ? "sayfanın sonu, daha kaymıyor" : res || "tamam", changed: false };
  }
  if (more && step.action !== "back" && /^ok:same:(?:quiet|busy)$/.test(await agentAct(tab.id, "state").catch(() => "") ?? "")) {
    const cur = findBrowserTab(useStore.getState().browserPages, tab.id)?.tab;
    if (cur && !cur.loading && stripQueryFragment(cur.url) === stripQueryFragment(tab.url)) return { note: res || "tamam", changed: false };
  }
  const { tab: now, fresh } = await settleAgentPage(tab.id, run.aborted, run.deadline);
  if (!now) return { note: `${res}; sekme kapandı`, changed: true };
  const changed = fresh || stripQueryFragment(now.url) !== stripQueryFragment(tab.url);
  return {
    note: [res || "tamam", changed ? "sayfa değişti" : "", now.error ? `sayfa açılamadı: ${now.error}` : ""].filter(Boolean).join("; "),
    changed,
  };
}

/** Yerel dosya yolu geçen satır gizlenir, gerisi okunur (ozel/ ve .depolar/ geçen sayfa yine verilmez). */
const maskLocalLines = (text: string) => text.split("\n")
  .map((ln) => (containsForbiddenLocalPath(ln) && !/(?:ozel|özel|\.depolar)/i.test(ln) ? "[yerel yol geçen satır gizlendi]" : ln)).join("\n");

/** Ajana en son verilen özet (sekme başına): aynı belgede bir sonraki adımın yanıtı yalnız değişen satırlar olur. */
const lastRead = new Map<string, { doc: string; lines: string[] }>();
const refIn = (line: string) => /^\[ref=(e\d+)\]/.exec(line)?.[1];

/** Yeni özetin öncekine göre yeni ya da değişen satırları; fark özetin yarısını geçiyorsa null (tamamı verilir). */
export function pageChanges(before: readonly string[], now: readonly string[]): string | null {
  const had = new Map<string, number>();
  for (const l of before) had.set(l, (had.get(l) ?? 0) + 1);
  const fresh = now.filter((l) => {
    const n = had.get(l) ?? 0;
    if (n) had.set(l, n - 1);
    return !n && l.trim() !== "";
  }).filter((l) => !/^(?:URL: |--- sayfa metni|\(ekranın dışında)/.test(l));
  const listed = new Set(now.map(refIn));
  const gone = before.map(refIn).filter((x): x is string => x !== undefined && !listed.has(x));
  const text = [now[0] ?? "", "(Yalnız yeni ya da değişen satırlar; öteki öğe numaraları geçerli. Tamamı için masa_tarayici_ozet.)",
    ...(fresh.length ? fresh : ["Sayfada görünen bir değişiklik yok."]),
    ...(gone.length ? [`Listeden çıkanlar: ${gone.slice(0, 20).join(", ")}${gone.length > 20 ? ` ve ${gone.length - 20} öğe daha` : ""}`] : [])].join("\n");
  return text.length * 2 > now.join("\n").length && now.length > 12 ? null : text;
}

/** Sayfanın ajana verilecek özeti; verilemiyorsa nedeni. `changes`: aynı belgenin önceki özeti verildiyse yalnız farkı. */
async function readAgentPage(tabId: string, changes = false): Promise<{ text: string; tab: BrowserPageState } | { error: string }> {
  const raw = await invokeBrowser("browser_agent_snapshot", { pageId: tabId });
  const doc = /^#belge (\w+)$/m.exec(raw ?? "")?.[1] ?? "";
  const snap = raw?.replace(/^#belge \w+\n/m, "");
  // Beklerken sayfa hariç tutulan bir siteye geçtiyse içeriği verilmez.
  const tab = findBrowserTab(useStore.getState().browserPages, tabId)?.tab;
  const real = /^URL: (\S+)/.exec(snap ?? "")?.[1] ?? "";
  if (!tab || agentTabBlocked(tab) || agentBlocked(real)) {
    return { error: "hariç tutulan sitede ajan işlemi yasak" };
  }
  if (!snap) return { error: tab.error ? `sayfa açılamadı: ${tab.error}` : "sayfa okunamadı; bekleyip yeniden dene" };
  const text = maskLocalLines(sanitizeSharedText(snap));
  if (containsForbiddenLocalPath(text)) return { error: "sayfa özetinde yasaklı yerel yol tespit edildi" };
  const lines = text.split("\n");
  const old = lastRead.get(tabId);
  if (doc) lastRead.set(tabId, { doc, lines }); else lastRead.delete(tabId);
  return { text: (changes && doc && old?.doc === doc ? pageChanges(old.lines, lines) : null) ?? text, tab };
}

/** Ajan hedef sekme vermediğinde: odaktaki tarayıcı bölmesinin (odak terminaldeyse ilk bölmenin) etkin normal sekmesi. */
function focusedBrowserTab(): BrowserPageState | null {
  const pane = currentBrowserPane();
  const tab = pane ? activeTabOfPane(pane) : null;
  return tab && !tab.incognito && !tab.crashed ? tab : null;
}

let agentChain: Promise<void> = Promise.resolve();

/** Daemon'dan gelen ajan isteğini sıraya koyar: iki ajan aynı anda istese de adımlar birbirine karışmaz. */
export function executeAgentBrowserRequest(req: BrowserAgentPrompt): Promise<void> {
  const gen = agentAbortGen;
  const at = Date.now();
  const run = agentChain.then(() => runAgentBrowserRequest(req, gen, at));
  agentChain = run.catch(() => undefined);
  return run;
}

/** v0.3 (6): Ajan tarayıcı isteğini güvenlik kapılarıyla yürütüp yanıtlar. */
async function runAgentBrowserRequest(req: BrowserAgentPrompt, gen: number, at: number): Promise<void> {
  const reply = async (payload: {
    ok: boolean;
    page_id?: string | null;
    url?: string;
    title?: string;
    snapshot?: string;
    image_b64?: string;
    message?: string;
    pending?: boolean;
  }) => {
    try {
      await client.request("browser.agent.reply", {
        request_id: req.request_id,
        ok: payload.ok,
        page_id: payload.page_id ?? null,
        url: payload.url ?? "",
        title: payload.title ?? "",
        snapshot: payload.snapshot ?? "",
        image_b64: payload.image_b64 ?? "",
        message: payload.message ?? "",
        ...(payload.pending ? { pending: true } : {}),
      });
    } catch {
      // daemon kapandı / zaman aşımı
    }
  };

  if (!getBrowserAgentControlEnabled()) {
    useStore.setState({ browserAgentActivity: null });
    await reply({ ok: false, message: "ajan tarayıcı işlemi ayarlardan kapalı" });
    return;
  }

  if (useStore.getState().browserAgentPaused) {
    await reply({ ok: false, message: "kullanıcı ajanı tarayıcıda durdurdu; Purrdesk'te Devam et demeden yeniden deneme, kullanıcıya sor" });
    return;
  }
  const aborted = () => gen !== agentAbortGen || !getBrowserAgentControlEnabled();
  if (aborted()) {
    await reply({ ok: false, message: "işlem durduruldu" });
    return;
  }
  // Sırada beklerken daemon zaman aşımına uğradıysa ajan hata aldı: geç kalan tıklama yapılmaz.
  // Çok adımlı istek daha uzun beklenir: sırada 14 sn geçti diye yanıtsız bırakılırsa ajan boşuna süre dolana dek beklerdi.
  const budget = req.action === "batch" ? 38_000 : 13_500;
  if (Date.now() - at > budget) return;
  const run: AgentRun = {
    aborted, deadline: at + budget, asking: () => reply({ ok: true, page_id: req.page_id, pending: true }),
  };
  useStore.setState({
    browserAgentActivity: { requestId: req.request_id, pageId: req.page_id ?? null, action: req.action },
  });

  try {
    const s = useStore.getState();

    if (req.action === "navigate") {
      const rawUrl = req.url ?? "";
      const norm = normalizeAddressInput(rawUrl);
      // Sır taşıyan ?sorgu ve #parça bölümünü daemon ayıklar (_agent_url_tail); arama ve sayfa numarası kalır.
      const cleanUrl = norm.ok && stripQueryFragment(norm.url) ? norm.url : "";
      if (!norm.ok || !cleanUrl || agentBlocked(cleanUrl)) {
        await reply({ ok: false, message: "bu adrese ajanla gidilemez" });
        return;
      }
      if (aborted()) {
        await reply({ ok: false, message: "işlem durduruldu" });
        return;
      }
      let targetId: string | null = null;
      if (req.new_tab || s.browserPages.length === 0) {
        const firstPane = currentBrowserPane();
        // Bölme yoksa terminalin yanında açılır; kullanıcı yazdığı yerden kopmaz.
        targetId = firstPane
          ? openBrowserTab(firstPane.id, cleanUrl, { incognito: false, keepFocus: true })
          : openBrowserPage(cleanUrl, { preferSplit: true, incognito: false, keepFocus: true });
        if (!targetId) {
          await reply({ ok: false, message: "yeni sekme açılamadı" });
          return;
        }
      } else {
        const picked = req.page_id ? null : focusedBrowserTab();
        const found = req.page_id ? findBrowserTab(s.browserPages, req.page_id) : null;
        if (req.page_id && (!found || found.tab.incognito)) {
          await reply({ ok: false, message: "hedef sekme açık değil veya kayıtsız sekme" });
          return;
        }
        // Kimlik verilmediyse ajanın öteki eylemleri gibi etkin sekme; o kullanılamıyorsa ilk normal sekme.
        const tab = found?.tab ?? picked ?? allBrowserTabs(s.browserPages).find((t) => !t.incognito && !t.crashed && !agentTabBlocked(t));
        if (!tab) {
          await reply({ ok: false, message: "açık normal tarayıcı sekmesi yok" });
          return;
        }
        if (agentTabBlocked(tab)) {
          // Bakılan sayfa hariç tutulan bir site (banka gibi): ajan onu değiştirmez, yanında yeni sekme açar.
          targetId = openBrowserTab(findBrowserTab(s.browserPages, tab.id)!.pane.id, cleanUrl, { incognito: false, keepFocus: true });
          if (!targetId) {
            await reply({ ok: false, message: "yeni sekme açılamadı" });
            return;
          }
        } else {
          selectBrowserTab(tab.id, { keepFocus: true });
          if (isPageMounted(tab.id)) await agentAct(tab.id, "mark").catch(() => "");
          const navRes = await navigateBrowserPage(tab.id, cleanUrl);
          if (!navRes.ok) {
            await reply({ ok: false, page_id: tab.id, message: navRes.error ?? "gezinme başarısız" });
            return;
          }
          targetId = tab.id;
        }
      }
      if (aborted()) {
        await reply({ ok: false, message: "işlem durduruldu" });
        return;
      }
      noteAgentStep(targetId, req.action);
      const { tab: after, fresh } = await settleAgentPage(targetId, aborted, run.deadline, true);
      if (aborted()) {
        await reply({ ok: false, message: "işlem durduruldu" });
        return;
      }
      if (after?.error || after?.crashed) {
        await reply({ ok: false, page_id: targetId, message: `sayfa açılamadı: ${after.error ?? after.crashed}` });
        return;
      }
      const read = req.snapshot && (fresh || !after?.loading) ? await readAgentPage(targetId) : null;
      if (aborted()) {
        await reply({ ok: false, message: "işlem durduruldu" });
        return;
      }
      await reply({
        ok: true,
        page_id: targetId,
        url: after?.url ?? cleanUrl,
        title: after?.title ?? "",
        snapshot: read && "text" in read ? read.text : "",
        message: [!fresh && after?.loading && insideTauri() ? "sayfa hâlâ yükleniyor; masa_tarayici_ozet ile oku" : "sayfaya gidildi",
          read && "error" in read ? read.error : ""].filter(Boolean).join("; "),
      });
      return;
    }

    // Hedef sekmeyi sıkı doğrula: yanlış sekme veya kayıtsız sekmede işlem yasak
    const resolveTarget = (): BrowserPageState | null => {
      const cur = useStore.getState();
      if (req.page_id) {
        const hit = findBrowserTab(cur.browserPages, req.page_id)?.tab ?? null;
        return hit && !hit.incognito && !hit.crashed ? hit : null;
      }
      return focusedBrowserTab();
    };

    const tab = resolveTarget();
    if (!tab) {
      await reply({ ok: false, message: "hedef sekme açık değil veya kayıtsız sekme" });
      return;
    }
    if (agentTabBlocked(tab)) {
      await reply({ ok: false, page_id: tab.id, message: "hariç tutulan sitede ajan işlemi yasak" });
      return;
    }
    // B2: şifre alanlı / kasa doldurulmuş sekmede ekran görüntüsü şifreyi açığa çıkarabilir
    if (req.action === "screenshot" && tab.hasPasswordField) {
      await reply({ ok: false, page_id: tab.id, message: "şifre alanı içeren sayfada ajan ekran görüntüsü yasak" });
      return;
    }

    if (req.action === "wait" && !req.text) {
      await runAgentStep(tab, req, run);
      await reply(aborted() ? { ok: false, page_id: tab.id, message: "işlem durduruldu" }
        : { ok: true, page_id: tab.id, url: tab.url, title: tab.title, message: `${req.wait_ms ?? 500} ms beklendi` });
      return;
    }

    if (!insideTauri()) {
      if (req.action === "snapshot") {
        const cleanUrl = tab.url ? stripQueryFragment(tab.url) : "";
        await reply({
          ok: true,
          page_id: tab.id,
          url: cleanUrl,
          title: tab.title,
          snapshot: sanitizeSharedText(`URL: ${cleanUrl}\nBaşlık: ${tab.title}`),
          message: "web önizleme özeti",
        });
        return;
      }
      await reply({ ok: false, page_id: tab.id, message: "bu işlem Tauri masaüstü kabuğunda çalışır" });
      return;
    }

    if (req.action === "snapshot") {
      // Arkada açılmış sekme ancak öne gelince yüklenir; yüklenen sayfa yarım okunmaz.
      if (!isPageMounted(tab.id)) selectBrowserTab(tab.id, { keepFocus: true });
      if (!isPageMounted(tab.id) || tab.loading) await settleAgentPage(tab.id, aborted, run.deadline);
      const read = await readAgentPage(tab.id);
      if (aborted() || "error" in read) {
        await reply({ ok: false, page_id: tab.id, message: "error" in read && !aborted() ? read.error : "işlem durduruldu" });
        return;
      }
      noteAgentStep(tab.id, req.action);
      await reply({ ok: true, page_id: tab.id, url: read.tab.url, title: read.tab.title, snapshot: read.text, message: "özet alındı" });
      return;
    }

    if (["batch", "back", "click", "type", "key", "scroll", "wait"].includes(req.action)) {
      const known = new Set(allBrowserTabs(s.browserPages).map((p) => p.id));
      const steps: AgentStep[] = req.action === "batch" ? req.steps ?? [] : [req];
      const last = () => findBrowserTab(useStore.getState().browserPages, tab.id)?.tab ?? null;
      let note = "", done = 0, changed = false;
      for (const [n, step] of steps.entries()) {
        // Durdur her adımın arasında geçerlidir.
        if (aborted()) break;
        const cur = last();
        const stop = !cur ? "sekme kapandı"
          : agentTabBlocked(cur) ? "sayfa hariç tutulan siteye geçti"
            : changed && step.ref ? "sayfa değişti, numaralar geçersiz"
              : Date.now() > run.deadline ? "süre doldu" : "";
        if (stop) { note = stop; break; }
        try {
          const out = await runAgentStep(cur!, step, run, n < steps.length - 1, n > 0);
          note = out.note;
          changed ||= out.changed;
          done += 1;
        } catch (e) {
          note = e instanceof Error ? e.message : String(e);
          if (req.action !== "batch") throw e;
          break;
        }
      }
      if (aborted()) {
        await reply({ ok: false, page_id: tab.id, message: "işlem durduruldu" });
        return;
      }
      if (req.action === "batch") {
        note = done === steps.length ? `${done} adımın hepsi yapıldı; ${note}` : `${done}/${steps.length} adım yapıldı, ${done + 1}. adımda durdu: ${note}`;
        await settleAgentPage(tab.id, aborted, run.deadline);
      }
      const opened = allBrowserTabs(useStore.getState().browserPages).filter((p) => !p.incognito && !known.has(p.id)).map((p) => p.id);
      const after = last();
      const blocked = after?.blocked && after.blocked !== tab.blocked ? after.blocked.kind : null;
      const read = after && (req.snapshot || changed) ? await readAgentPage(tab.id, true) : null;
      if (aborted()) {
        await reply({ ok: false, page_id: tab.id, message: "işlem durduruldu" });
        return;
      }
      await reply({
        ok: true, page_id: tab.id, url: after?.url ?? tab.url, title: after?.title ?? tab.title,
        snapshot: read && "text" in read ? read.text : "",
        message: [note, opened.length ? `yeni sekme: ${opened.join(", ")}` : "", blocked ? `Purrdesk engelledi: ${blocked}` : "",
          read && "error" in read ? read.error : ""].filter(Boolean).join("; "),
      });
      return;
    }

    if (req.action === "screenshot") {
      // Arkadaki sekmenin görüntüsü alınamaz: bölmesinde öne gelir (klavye odağı değişmez).
      if (!isPageMounted(tab.id) || activeTabOfPane(findBrowserTab(s.browserPages, tab.id)!.pane).id !== tab.id) {
        selectBrowserTab(tab.id, { keepFocus: true });
        await settleAgentPage(tab.id, aborted, run.deadline);
      }
      if (aborted()) {
        await reply({ ok: false, page_id: tab.id, message: "işlem durduruldu" });
        return;
      }
      noteAgentStep(tab.id, req.action);
      // Ekranda çizilmeyen sayfanın görüntüsü gelmez; ajan boşuna beklemesin.
      if (!agentTabOnScreen(tab.id)) {
        await reply({ ok: false, page_id: tab.id, message: "sayfa şu an ekranda değil, görüntüsü alınamaz; masa_tarayici_ozet ile oku" });
        return;
      }
      const b64 = await invokeBrowser("browser_agent_screenshot", { pageId: tab.id });
      if (aborted()) {
        await reply({ ok: false, page_id: tab.id, message: "işlem durduruldu" });
        return;
      }
      await reply({ ok: true, page_id: tab.id, url: tab.url, title: tab.title, image_b64: b64 ?? "", message: "ekran görüntüsü alındı" });
      return;
    }

    await reply({ ok: false, page_id: tab.id, message: "desteklenmeyen ajan işlemi" });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e || "tarayıcı işlemi başarısız");
    await reply({ ok: false, page_id: req.page_id ?? null, message: msg.slice(0, 300) });
  } finally {
    useStore.setState((cur) => (
      cur.browserAgentActivity?.requestId === req.request_id ? { browserAgentActivity: null } : {}
    ));
  }
}

/** Testler için dahili tarayıcı sayaç ve önbelleklerini sıfırlar. */
export function resetBrowserActionState(): void {
  browserPageSeq = 0;
  hadSyncedTabs = false;
  agentAbortGen = 0;
  agentChain = Promise.resolve();
  askDone = null;
  secretOk = null;
  passwordSites.clear();
  lastRead.clear();
  if (agentSessionTimer) clearTimeout(agentSessionTimer);
  sharingPages.clear();
  lastRecordedUrlByPage.clear();
  resetLayoutPersistCache();
}
