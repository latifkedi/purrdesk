// Zustand deposu: sunucu verisi `snapshot` + olaylarla, arayüz durumu yerelde.
import { flushSync } from "react-dom";
import { create } from "zustand";
import { runViewTransition } from "./gecis";
import type { ViewTransitionLike } from "./gecis";
import type {
  AccountSummary, AccountSwitch, ActivityItem, Agent, AttentionItem, BrowserExclusions, Events, Limit, ProfileSummary, Project, ProjectDetail, QuotaLocalResult, QuotaState, RestoreOffer, SkippedCards, Snapshot, Task, Terminal,
} from "./protocol.gen";
import type { BrowserBlockedKind } from "../browser/ipc";
import { openingPanes } from "../browser/closedTabs";
import { sortAttention } from "./agents";
import type {
  BrowserAgentPrompt, ComponentInfo, DataPanel, KasaFillPrompt, KasaStatus, SetupProgress, SetupStatus,
} from "./protocol.gen";
import { applyProgress } from "./setup";
import type { WizardStepId } from "./setup";
import { upsertPanel } from "./dataPanels";
import type { TermlogViewerTarget } from "./termlog";
import { TR } from "../metin/tr";
import { hashToRoute, readUiState, routeToHash } from "./route";
import type { Route, ViewId } from "./route";
import type { StartError } from "./daemon";
import type { ConnState } from "./socket";
import { currentLayout, ephemeralPaneIds, focusPane, keepLiveLayout, LAYOUT_KEY, nearestTerminalId, paneIdForPage, parseLayout } from "../terminal/layout";

export interface BrowserBlockedInfo {
  kind: BrowserBlockedKind;
  url: string;
  reason: string;
  at: number;
}

/** P48/P49: bellekteki dahili tarayıcı sekme/bölme durumu. `incognito` oluşturulduktan sonra değişmez. */
export interface BrowserPageState {
  id: string;
  url: string;
  title: string;
  loading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  readonly incognito: boolean;
  excluded: boolean;
  shared: boolean;
  shareDesired?: boolean;
  hasKasaEntry?: boolean;
  hasPasswordField?: boolean;
  /** B2-R2: gerçek belge navigasyonu başladı; commit (loading false + hatasız) gelince şifre bayrağı sıfırlanır. */
  pendingDocumentChange?: boolean;
  sharedOrigin: string | null;
  sharedExpiresAt: number | null;
  muted: boolean;
  crashed: string | null;
  blocked: BrowserBlockedInfo | null;
  error: string | null;
  visitId: number | null;
  visitStartedAt: number | null;
  redirectChain: string[];
  /** Site simgesi (data:image/png); kabuk bildirir. */
  favicon?: string | null;
  /** Sayfa ses çıkarıyor (susturulmuş olsa da). */
  audible?: boolean;
  /** Yakınlaştırma oranı; 1 = %100. */
  zoom?: number;
  /** Tek bölmede Chrome tarzı çoklu sekme: bu bölmedeki etkin sekmenin kimliği. */
  activeTabId?: string;
  /** Tek bölmede Chrome tarzı çoklu sekme: bu bölmedeki tüm sekmeler (yoksa yalnız kendisi). */
  tabs?: BrowserPageState[];
}

export type { ViewId } from "./route";
const ACTIVITY_CAP = 100;

export interface ServerData {
  projects: Project[];
  /** Alanı eksik olduğu için listede olmayan proje kartlarının sayıları; yoksa (ve eski daemon'da) null. */
  skippedCards: SkippedCards | null;
  terminals: Terminal[];
  agents: Agent[];
  tasks: Task[];
  attention: AttentionItem[];
  limit: Limit | null;
  quota: QuotaState | null;
  settings: Record<string, unknown>;
  vaultRoot: string;
  codeRoot: string;
  profiles: ProfileSummary[];
  accounts: AccountSummary[];
  /** P26: otomatik hesap geçişi ayarı (masa.local.toml); eski daemon'da null. */
  accountSwitch: AccountSwitch | null;
  safeMode: boolean;
  /** P27: önceki çalışmanın son düzeni (geri yükleme önerisi); yoksa null. */
  restore: RestoreOffer | null;
  details: Record<string, ProjectDetail>;
  activity: ActivityItem[];
  loaded: boolean;
  /** Her hello/snapshot alındığında artar; yeniden bağlanma sonrası setup durumu tazelenir. */
  snapshotSeq: number;
  /** F3-1: toplayıcı panelleri (data/panels); eski daemon'da boş. */
  panels: DataPanel[];
  /** U7: sistem bileşenleri (Asistan vb.); eski daemon'da boş. */
  components: ComponentInfo[];
  /** K4: Claude/Antigravity kurulum durumu (setup.status ile yüklenir, setup.progress ile güncellenir). */
  setup: SetupStatus | null;
  /** W2-H: kasa durumu (kasa.status ile yüklenir, kasa.changed ile güncellenir); içerik/şifre burada yok. */
  kasa: KasaStatus | null;
  /** H2: ajanların gönderdiği onay bekleyen form doldurma istemleri (yalnız meta). */
  kasaFillPrompts: KasaFillPrompt[];
  /** v0.3 (6): ajan tarayıcı işlem izni açıkken gelen tek seferlik işlem isteği. */
  /** Yürütülmeyi bekleyen ajan istekleri; aynı anda gelen iki istekten biri kaybolmasın diye sıra. */
  browserAgentRequests: BrowserAgentPrompt[];
}

export const emptyServerData = (): ServerData => ({
  projects: [], skippedCards: null, terminals: [], agents: [], tasks: [], attention: [], limit: null, quota: null,
  settings: {}, vaultRoot: "", codeRoot: "", profiles: [], accounts: [], accountSwitch: null, safeMode: false, restore: null, details: {}, activity: [], loaded: false, snapshotSeq: 0,
  panels: [], components: [], setup: null, kasa: null, kasaFillPrompts: [], browserAgentRequests: [],
});

const upsert = <T>(list: T[], item: T, key: (x: T) => string): T[] => {
  const k = key(item);
  return list.some((x) => key(x) === k) ? list.map((x) => (key(x) === k ? item : x)) : [...list, item];
};

export function applySnapshot(s: ServerData, snap: Snapshot): ServerData {
  return {
    ...s,
    projects: snap.projects, skippedCards: snap.skipped_cards ?? null, terminals: snap.terminals, agents: snap.agents, tasks: snap.tasks,
    attention: snap.attention, limit: snap.limit ?? null, quota: snap.quota ?? null,
    settings: snap.settings,
    vaultRoot: snap.vault_root ?? s.vaultRoot,
    codeRoot: snap.code_root ?? s.codeRoot,
    profiles: snap.profiles ?? s.profiles,
    accounts: snap.accounts ?? s.accounts,
    accountSwitch: snap.account_switch ?? s.accountSwitch,
    safeMode: snap.safe_mode ?? false,
    restore: snap.restore ?? null,
    panels: snap.panels ?? [],
    components: snap.components ?? [],
    loaded: true,
    snapshotSeq: s.snapshotSeq + 1,
  };
}

export function applyEvent<K extends keyof Events>(s: ServerData, name: K, data: Events[K]): ServerData {
  const d = data as Events[keyof Events];
  switch (name) {
    case "projects.changed": {
      const e = d as Events["projects.changed"];
      return { ...s, projects: e.projects, skippedCards: e.skipped_cards ?? null };
    }
    case "project.updated": {
      const detail = d as ProjectDetail;
      return {
        ...s,
        projects: upsert(s.projects, detail.project, (p) => p.id),
        details: { ...s.details, [detail.project.id]: detail },
      };
    }
    case "terminal.opened":
    case "terminal.updated": return { ...s, terminals: upsert(s.terminals, d as Terminal, (t) => t.id) };
    case "terminal.exited": {
      const e = d as Events["terminal.exited"];
      return {
        ...s,
        terminals: s.terminals.map((t) => (t.id === e.id ? { ...t, status: "exited", exit_code: e.exit_code ?? null } : t)),
      };
    }
    case "agent.updated": return { ...s, agents: upsert(s.agents, d as Agent, (a) => a.session_id) };
    case "attention.changed": return { ...s, attention: (d as Events["attention.changed"]).items };
    case "tasks.changed": return { ...s, tasks: (d as Events["tasks.changed"]).tasks };
    case "limit.updated": return { ...s, limit: d as Limit };
    case "component.changed": return { ...s, components: upsert(s.components, d as ComponentInfo, (c) => c.name) };
    case "quota.updated": return { ...s, quota: d as QuotaState };
    case "kasa.changed": return { ...s, kasa: d as KasaStatus };
    case "kasa.fill.requested": {
      const prompt = d as KasaFillPrompt;
      return {
        ...s,
        kasaFillPrompts: [...s.kasaFillPrompts.filter((x) => x.page_id !== prompt.page_id), prompt],
      };
    }
    case "browser.agent.request":
      return { ...s, browserAgentRequests: [...s.browserAgentRequests, d as BrowserAgentPrompt] };
    case "accounts.changed": {
      const e = d as Events["accounts.changed"];
      return { ...s, accounts: e.accounts, accountSwitch: e.switch ?? s.accountSwitch };
    }
    case "activity.appended": {
      const item = d as ActivityItem;
      if (s.activity.some((x) => x.id === item.id)) return s;
      return { ...s, activity: [item, ...s.activity].slice(0, ACTIVITY_CAP) };
    }
    case "setup.progress": return { ...s, setup: applyProgress(s.setup, d as SetupProgress) };
    case "restore.changed": return { ...s, restore: (d as Events["restore.changed"]).offer ?? null };
    case "panel.updated": {
      const panel = d as DataPanel;
      return { ...s, panels: upsertPanel(s.panels, panel) };
    }
    default: return s;
  }
}

export type LaunchTarget = { kind: "chief" } | { kind: "project"; projectId: string };

const TARGET_KEY = "masa.launchTarget";

/** P26: son başlatma hedefi bu tarayıcıda hatırlanır (kolaylık; okunamazsa Şef). */
export function readLaunchTarget(): LaunchTarget {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(TARGET_KEY) : null;
    const v = raw ? (JSON.parse(raw) as Partial<{ kind: string; projectId: unknown }>) : null;
    if (v?.kind === "project" && typeof v.projectId === "string" && v.projectId) return { kind: "project", projectId: v.projectId };
  } catch {
    // erişim yok / bozuk kayıt: varsayılan
  }
  return { kind: "chief" };
}

function writeLaunchTarget(t: LaunchTarget): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(TARGET_KEY, JSON.stringify(t));
  } catch {
    // özel pencere / engelli depolama: yalnız bellekte
  }
}

interface UiState {
  conn: ConnState;
  connDetail: string;
  everOnline: boolean;
  /** P24: kabuğun daemon başlatma hatası (yalnız Tauri); başarılı bilgi gelince null. */
  startError: StartError | null;
  view: ViewId;
  projectId: string | null;
  terminalId: string | null;
  recentTabs: string[];
  recentProjectTerms: string[];
  panelId: string | null;
  panelSub: string | null;
  launchOpen: boolean;
  launchOwner: "menu" | "dialog" | null;
  /** Arka plan işlemi (ör. palet kapandıktan sonra terminal açma) hatası; üst çubukta görünür. */
  notice: string;
  launchTarget: LaunchTarget;
  selectedAccounts: Record<string, string>;
  asideOpen: boolean;
  paletteOpen: boolean;
  noteOpen: boolean;
  /** K4: ilk açılış kurulum penceresi. */
  setupOpen: boolean;
  /** v0.4 P5: ilk kurulum denetimi tamamlandı mı (Intro → Setup → Tanışma zinciri yarış koruması). */
  setupReady: boolean;
  /** v0.4 P5: Kurulum sihirbazı belirli bir adıma (ör. "vault") yönlendirilerek açıldığında başlangıç adımı. */
  setupInitialStep: WizardStepId | null;
  /** Tanışma'dan yönlendirmede sihirbaz aynı dilde açılır. */
  setupInitialLang: "tr" | "en" | null;
  /** v0.4 P3 + P5: Tanışma Sihirbazı penceresi, açılış niyeti ve son bilinen durumu. */
  tanismaOpen: boolean;
  tanismaIntent: "resume" | "restart" | "review";
  tanismaAutoOpened: boolean;
  tanismaDismissWarningOpen: boolean;
  tanismaStatus: "baslamadi" | "devam_ediyor" | "tamamlandi" | "reddedildi" | null;
  /** v0.4 P4: Veri Kaynakları Rehberi ve Yerel İçe Aktarma penceresi. */
  importerOpen: boolean;
  /** Paket 1/2: tepsi "Çık ve terminalleri kapat" onay penceresi. */
  quitConfirmOpen: boolean;
  /** P29: açık geçmiş oturumu (tur listesi penceresi). */
  historySession: string | null;
  /** 0.6.0 #14: küresel aramadan açılan oturumda vurgulanıp kaydırılacak tur sırası. */
  historySeq: number | null;
  /** 0.6.0 #14: küresel aramadan sohbet arşivine atlama hedefi (oturum + mesaj sırası). */
  sohbetTarget: { sessionId: string; idx: number } | null;
  /** P32: terminal kaydı görüntüleyici hedefi (Ctrl+F çubuğundan açılır); kapalıyken null. */
  termlogViewer: TermlogViewerTarget | null;
  /** P48/P49: dahili tarayıcı sekmeleri, geçmiş diyaloğu, hariç tutma listesi ve üst katman izleyici. */
  browserPages: BrowserPageState[];
  browserHistoryOpen: boolean;
  /** Kapanan tarayıcı sekmeleri (yalnız bellekte; kayıtsız ve hariç tutulanlar girmez). */
  browserClosed: { url: string; title: string }[];
  browserExclusions: BrowserExclusions | null;
  browserDomOverlay: boolean;
  /** v0.3 (6): ajan tarayıcıda işlem yürütürken görünür şerit + Esc durdurma durumu. */
  browserAgentActivity: { requestId: string; pageId: string | null; action: string } | null;
  /** Ajanın üzerinde çalıştığı sekme: adımlar arasında da görünür, son adımdan 20 sn sonra silinir. */
  browserAgentSession: { pageId: string; action: string; steps: number } | null;
  /** Kullanıcı Durdur dedi: Devam et diyene kadar ajanın hiçbir tarayıcı isteği yürütülmez. */
  browserAgentPaused: boolean;
  /** Bölme sürükleniyor: tarayıcı sayfası resmiyle değişir ki bırakma yeri üstünde görünsün. */
  paneDrag: boolean;
  /** Ajanın izin bekleyen adımı: ödeme ("pay"), kalıcı silme ("delete"), şifre/kart ("secret"). */
  browserAgentAsk: { pageId: string; kind: string; label: string; host: string } | null;
  /** Ayarlar > Sürüm: hello yanıtından; bağlanmadan önce null. */
  daemonVersion: { daemon: string; protocol: number } | null;
  /** Paket C: yerel medya HTTP URL'leri için daemon portu; bağlanmadan önce null. */
  daemonPort: number | null;
}

/** P48 §2.5: herhangi bir modal, palet, menü veya açılır pencere açık mı? */
export function isAnyOverlayOpen(
  s: Pick<UiState, "paletteOpen" | "launchOpen" | "setupOpen" | "noteOpen" | "historySession" | "termlogViewer" | "browserHistoryOpen" | "browserDomOverlay"> & Partial<Pick<UiState, "tanismaOpen" | "tanismaDismissWarningOpen" | "importerOpen" | "quitConfirmOpen" | "paneDrag">>,
): boolean {
  return s.paletteOpen
    || s.launchOpen
    || s.setupOpen
    || Boolean(s.tanismaOpen)
    || Boolean(s.tanismaDismissWarningOpen)
    || Boolean(s.importerOpen)
    || Boolean(s.quitConfirmOpen)
    || Boolean(s.paneDrag)
    || s.noteOpen
    || s.historySession !== null
    || s.termlogViewer !== null
    || s.browserHistoryOpen
    || s.browserDomOverlay;
}

const alivePaneIds = (terminals: readonly Terminal[], browserPages: readonly BrowserPageState[]): string[] => [
  ...terminals.map((t) => t.id),
  ...browserPages.map((p) => paneIdForPage(p.id)),
];

export interface Store extends ServerData, UiState {
  setConn(conn: ConnState, detail?: string): void;
  setSnapshot(snap: Snapshot): void;
  pushEvent<K extends keyof Events>(name: K, data: Events[K]): void;
  /** 0.5.0 Fırsat #4: quota.local yanıtını mevcut kota durumunu bozmadan birleştirir. */
  applyQuotaLocal(res: QuotaLocalResult): void;
  go(view: ViewId, opts?: { projectId?: string; terminalId?: string; panelId?: string; sub?: string }): void;
  back(): void;
  touchTab(tabId: string, validTabIds: readonly string[], cap?: number): void;
  touchProjectTerm(termId: string, validTermIds: readonly string[], cap?: number): void;
  set(patch: Partial<UiState>): void;
}

/** Sıradaki geçişin yönü; yalnız geçiş anında <html data-yon> olur (erken yazılırsa eski sayfa girişini yeniden oynatır). */
let yon: "ileri" | "geri" = "ileri";

/** Sayfa geçişi: destekleyen WebView'da kısa çapraz geçiş, desteklemeyende doğrudan. */
export function transition(apply: () => void): void {
  const dir = yon;
  yon = "ileri";
  const fn = () => {
    if (document.documentElement?.dataset) document.documentElement.dataset.yon = dir;
    apply();
  };
  const doc = document as Document & { startViewTransition?: (cb: () => void) => ViewTransitionLike };
  const start = doc.startViewTransition;
  const reduce = document.documentElement.dataset.reduceMotion === "true";
  if (start && !reduce) {
    runViewTransition({ startViewTransition: start.bind(doc) }, () => flushSync(fn));
  } else fn();
}

const routeOf = (s: Pick<UiState, "view" | "projectId" | "panelId" | "terminalId" | "panelSub">): Route =>
  ({ view: s.view, projectId: s.projectId, panelId: s.panelId, terminalId: s.terminalId, sub: s.panelSub });

const initialHashExplicit =
  typeof window !== "undefined" && window.location.hash !== "" && window.location.hash !== "#/";
const initial: Route = typeof window === "undefined" ? { view: "home" } : hashToRoute(window.location.hash);

const agentWasPaused = () => {
  try { return localStorage.getItem("masa.ajan_tarayicida_durdu") === "1"; } catch { return false; }
};

export const useStore = create<Store>((set) => ({
  ...emptyServerData(),
  conn: "connecting", connDetail: "", everOnline: false, startError: null,
  view: initial.view, projectId: initial.projectId ?? null, terminalId: initial.terminalId ?? null, recentTabs: [], recentProjectTerms: [], panelId: initial.panelId ?? null, panelSub: initial.sub ?? null,
  launchOpen: false, launchOwner: null, notice: "", launchTarget: readLaunchTarget(), selectedAccounts: {},
  asideOpen: true, paletteOpen: false, noteOpen: false, setupOpen: false, setupReady: false, setupInitialStep: null, setupInitialLang: null, tanismaOpen: false, tanismaIntent: "resume", tanismaAutoOpened: false, tanismaDismissWarningOpen: false, tanismaStatus: null, importerOpen: false, quitConfirmOpen: false, historySession: null, historySeq: null, sohbetTarget: null, termlogViewer: null, browserPages: openingPanes(), browserHistoryOpen: false, browserClosed: [], browserExclusions: null, browserDomOverlay: false, browserAgentActivity: null, browserAgentSession: null, browserAgentPaused: agentWasPaused(), browserAgentAsk: null, paneDrag: false, daemonVersion: null, daemonPort: null,
  setConn: (conn, connDetail = "") =>
    set((s) => ({ conn, connDetail, everOnline: s.everOnline || conn === "online" })),
  setSnapshot: (snap) => set((s) => {
    const base = applySnapshot(s, snap);
    if (s.loaded && keepLiveLayout(s.settings[LAYOUT_KEY], snap.settings[LAYOUT_KEY], ephemeralPaneIds(s.browserPages))) {
      base.settings = { ...base.settings, [LAYOUT_KEY]: s.settings[LAYOUT_KEY] };
    }
    const aliveIds = alivePaneIds(snap.terminals, s.browserPages);
    const nextTerminalId = s.terminalId && !aliveIds.includes(s.terminalId)
      ? nearestTerminalId(parseLayout(base.settings[LAYOUT_KEY] ?? s.settings[LAYOUT_KEY]), s.terminalId, aliveIds)
      : s.terminalId;
    if (s.loaded || initialHashExplicit) {
      return nextTerminalId === s.terminalId ? base : { ...base, terminalId: nextTerminalId };
    }
    const restored = readUiState(snap.settings, snap.projects.map((p) => p.id));
    if (!restored || restored.view === "home") {
      return nextTerminalId === s.terminalId ? base : { ...base, terminalId: nextTerminalId };
    }
    const hash = routeToHash(restored);
    if (typeof window !== "undefined" && hash !== window.location.hash) {
      window.history.replaceState(window.history.state ?? { i: 0 }, "", hash);
    }
    return {
      ...base,
      view: restored.view,
      projectId: restored.projectId ?? s.projectId,
      panelId: restored.view === "panels" ? restored.panelId ?? null : restored.panelId ?? s.panelId,
      panelSub: null,
      terminalId: nextTerminalId,
    };
  }),
  pushEvent: (name, data) => {
    // Sunucu olayları görünüm geçişi (VT) kullanmaz: geçiş ~200 ms tıklamayı yutar, olaylar ise sık gelir.
    set((s) => applyEvent(s, name, data));
    if (name === "termlog.state") {
      const d = data as Events["termlog.state"];
      if (d.state === "failed") set({ notice: TR.kayit.durdu(d.message ?? "disk") });  // daemon bir kez yollar
    }
  },
  applyQuotaLocal: (res) => set((s) => ({
    quota: {
      ...(s.quota ?? { antigravity_last_error_at: null }),
      local_usage: res.local_usage ?? [],
      local_usage_note: res.local_usage_note ?? null,
    },
  })),
  go: (view, opts) => {
    const cur = useStore.getState();
    let nextTerminalId = cur.terminalId;
    let focusLayout: ((settings: Record<string, unknown>) => Record<string, unknown>) | null = null;
    if (view === "terminals") {
      const aliveIds = alivePaneIds(cur.terminals, cur.browserPages);
      const requested = opts?.terminalId ?? cur.terminalId;
      nextTerminalId = nearestTerminalId(parseLayout(cur.settings[LAYOUT_KEY]), requested, aliveIds);
      if (nextTerminalId) {
        const live = currentLayout(cur.settings, aliveIds);
        const tab = live.tabs.find((t) => t.panes.includes(nextTerminalId!));
        if (tab && tab.focus !== nextTerminalId) {
          const target = nextTerminalId;
          focusLayout = (settings) => {
            const layout = currentLayout(settings, aliveIds);
            const at = layout.tabs.find((t) => t.panes.includes(target));
            return at ? { ...settings, [LAYOUT_KEY]: focusPane(layout, at.id, target) } : settings;
          };
        }
      }
    }
    const next = {
      view, paletteOpen: false, launchOpen: false, launchOwner: null,
      projectId: opts?.projectId ?? cur.projectId,
      terminalId: nextTerminalId,
      // #/paneller liste sayfasına dönüş eski panel seçimini taşımaz (aksi halde bayat panelId alt sayfayı açardı)
      panelId: view === "panels" ? opts?.panelId ?? null : opts?.panelId ?? cur.panelId,
      panelSub: view === "panels" ? opts?.sub ?? null : cur.panelSub,
    };
    const hash = routeToHash(routeOf(next));
    const keepSettingsSub = view === "settings" && cur.view === "settings" && !opts?.sub
      && typeof window !== "undefined" && window.location.hash.startsWith("#/ayarlar/");
    if (typeof window !== "undefined" && !keepSettingsSub && hash !== window.location.hash && !(hash === "#/" && window.location.hash === "")) {
      const i = ((window.history.state as { i?: number } | null)?.i ?? 0) + 1;
      window.history.pushState({ i }, "", hash);
    }
    // Geçiş `set`i sonraki kareye bırakır: ayarlar o anki hâlinden türetilir, arada değişen ayar eskisine dönmez.
    const apply = () => set((s) => (focusLayout ? { ...next, settings: focusLayout(s.settings) } : next));
    if (typeof document !== "undefined") transition(apply);
    else apply();
  },
  back: () => {
    yon = "geri";
    if (typeof window !== "undefined" && ((window.history.state as { i?: number } | null)?.i ?? 0) > 0) window.history.back();
    else useStore.getState().go("home");
  },
  touchTab: (tabId, validTabIds, cap = 3) => set((s) => {
    const valid = new Set(validTabIds);
    const next = [tabId, ...s.recentTabs.filter((id) => id !== tabId && valid.has(id))].slice(0, cap);
    if (next.length === s.recentTabs.length && next.every((id, i) => id === s.recentTabs[i])) return s;
    return { recentTabs: next };
  }),
  touchProjectTerm: (termId, validTermIds, cap = 3) => set((s) => {
    const valid = new Set(validTermIds);
    const next = [termId, ...s.recentProjectTerms.filter((id) => id !== termId && valid.has(id))].slice(0, cap);
    if (next.length === s.recentProjectTerms.length && next.every((id, i) => id === s.recentProjectTerms[i])) return s;
    return { recentProjectTerms: next };
  }),
  set: (patch) => {
    if (patch.launchTarget) writeLaunchTarget(patch.launchTarget);
    set((s) => {
      if (patch.launchOpen === true && !s.launchOpen && patch.launchOwner === undefined) {
        return { ...patch, launchOwner: s.view === "terminals" && s.terminals.length > 0 ? "menu" : "dialog" };
      }
      if (patch.launchOpen === false && patch.launchOwner === undefined) {
        return { ...patch, launchOwner: null };
      }
      return patch;
    });
  },
}));

if (typeof window !== "undefined") {
  window.history.replaceState({ i: 0 }, "", window.location.hash || "#/");
  window.addEventListener("popstate", () => {
    const cur = useStore.getState();
    const r = hashToRoute(window.location.hash);
    const nextTerminalId = r.terminalId ?? (
      r.view === "terminals"
        ? nearestTerminalId(parseLayout(cur.settings[LAYOUT_KEY]), cur.terminalId, alivePaneIds(cur.terminals, cur.browserPages))
        : cur.terminalId
    );
    transition(() => useStore.setState({
      view: r.view, projectId: r.projectId ?? cur.projectId,
      panelId: r.view === "panels" ? r.panelId ?? null : r.panelId ?? cur.panelId,
      panelSub: r.view === "panels" ? r.sub ?? null : cur.panelSub, terminalId: nextTerminalId,
    }));
  });
}

/** Ctrl+Shift+A: dikkat isteyen bir sonraki ajan (izin > hata > sıra sende; aynı türde en eski önce). */
export function nextAttention(
  items: AttentionItem[],
  currentProjectId: string | null,
  currentTerminalId: string | null = null,
): AttentionItem | null {
  if (items.length === 0) return null;
  const sorted = sortAttention(items);
  let i = currentTerminalId ? sorted.findIndex((x) => x.terminal_id === currentTerminalId) : -1;
  // açık terminal dikkat istemiyorsa sıradaki en öncelikli iştir; aynı projedeki başka terminal atlanmaz
  if (i === -1 && !currentTerminalId && currentProjectId) i = sorted.findIndex((x) => x.project_id === currentProjectId);
  return sorted[(i + 1) % sorted.length];
}
