import { Component, Suspense, useEffect, useRef, useState } from "react";
import type { ErrorInfo, ReactNode } from "react";
import { TriangleAlert } from "lucide-react";
import { lazyWithRetry, resetLazyRetries } from "../lib/lazyWithRetry";
import { ConnectingScreen, MismatchScreen, OfflineScreen } from "../components/ConnectionScreens";
import { BrowserHistoryDialog } from "../browser/BrowserHistoryDialog";
import { useBrowserBridge } from "../browser/useBrowserBridge";
import { HistoryDialog } from "../components/History";
import { TermLogViewer } from "../components/TermLogViewer";
import { NoteDialog } from "../components/NoteDialog";
import { SetupDialog } from "../components/SetupDialog";
import { Palette } from "../components/Palette";
import { LaunchDialog } from "../components/Launch";
import { PlainQuitDialog, QuitDialog } from "../components/QuitDialog";
import { Bildirimler } from "../components/Bildirimler";
import { Sidebar, TopBar } from "../components/Shell";
import { useSideMode } from "../components/side/sideMode";
import { Button, Dialog, EmptyState } from "../components/ui";
import { insideTauri } from "../lib/daemon";
import { installGlobalErrorHandlers, reportUiError } from "../lib/hataRaporu";
import { isStarting, STARTUP_GRACE_MS } from "../lib/startup";
import { useStore } from "../lib/store";
import { FONT_SIZE_KEY, GLASS_KEY, THEME_KEY, parseFontSize, useTheme } from "../lib/theme";
import { Home } from "../views/home/Home";
import { persistUiState, refreshSetup, restoreLayout } from "./actions";
import { RESTORE_AUTO_KEY, restoreCount } from "../lib/p27";
import { client } from "./connection";
import { shouldAutoOpen } from "../lib/setup";
import { NotificationWatcher } from "./useNotifications";
import { useFileDrop } from "./useFileDrop";
import { usePlainQuit, useQuitListener } from "./useQuitListener";
import { useShortcuts } from "./useShortcuts";
import { AutoSwitchWatcher } from "./useAutoSwitch";
import { useSeenWatcher } from "./useSeen";
import { ApiBudgetWatcher } from "../views/home/BudgetStrip";
import { Onboarding } from "../onboarding/Onboarding";
import { t } from "../lib/dil";

const Chiefs = lazyWithRetry(() => import("../views/chiefs/Chiefs").then((m) => ({ default: m.Chiefs })));
const Sohbet = lazyWithRetry(() => import("../views/sohbet/Sohbet").then((m) => ({ default: m.Sohbet })));
const Routines = lazyWithRetry(() => import("../views/routines/Routines").then((m) => ({ default: m.Routines })));
const PanelPage = lazyWithRetry(() => import("../views/panel/PanelPage").then((m) => ({ default: m.PanelPage })));
const ProjectPage = lazyWithRetry(() => import("../views/projects/ProjectPage").then((m) => ({ default: m.ProjectPage })));
const Projects = lazyWithRetry(() => import("../views/projects/Projects").then((m) => ({ default: m.Projects })));
const Settings = lazyWithRetry(() => import("../views/settings/Settings").then((m) => ({ default: m.Settings })));
const Terminals = lazyWithRetry(() => import("../views/terminals/Terminals").then((m) => ({ default: m.Terminals })));
const TanismaDialog = lazyWithRetry(() => import("../components/tanisma/TanismaWizard").then((m) => ({ default: m.TanismaDialog })));
const ImportGuideDialog = lazyWithRetry(() => import("../components/importer/ImportGuideDialog").then((m) => ({ default: m.ImportGuideDialog })));

/** Görünüm hata sınırı anahtarı: aynı görünüm içinde proje ya da panel değişimi de sınırı sıfırlar. */
export function viewResetKey(view: string, projectId: string | null, panelId: string | null): string {
  return `${view}:${projectId ?? ""}:${panelId ?? ""}`;
}

/** Beklenmeyen bir görünüm hatası pencereyi boşaltmasın: hata loglanır, gösterilir, yeniden denenebilir. */
export class ViewBoundary extends Component<
  { children: ReactNode; resetKey: string; compact?: string; label?: string },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[Purrdesk] ${this.props.label ?? t("Görünüm", "View")} hatası:`, error, info.componentStack);
    void reportUiError(error, { component: this.props.label ?? t("Görünüm", "View"), stack: info.componentStack || undefined, kind: "boundary" });
  }
  componentDidUpdate(prev: { resetKey: string }) {
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }
  private retry = () => {
    resetLazyRetries();
    this.setState({ failed: false });
  };
  render() {
    if (!this.state.failed) return this.props.children;
    if (this.props.compact) {
      return (
        <div className={`boundary-compact ${this.props.compact}`} role="alert">
          <button type="button" className="btn" onClick={this.retry}>{t("Hata · yeniden dene", "Error · try again")}</button>
        </div>
      );
    }
    return (
      <div className="view-pad" role="alert">
        <EmptyState icon={TriangleAlert} tone="error" title={t("Bu görünüm açılamadı", "This view could not open")}
          hint={t("Beklenmeyen veri geldi. Başka bir görünüme geçip dönebilirsin.", "Unexpected data arrived. You can switch to another view and come back.")}
          action={<button type="button" className="btn" onClick={this.retry}>{t("Yeniden dene", "Try again")}</button>} />
      </div>
    );
  }
}

/** Diyalog hata sınırı: tek bir penceredeki render hatası tüm uygulamayı boşaltmaz; kapatılıp sıfırlanabilir. */
export class DialogBoundary extends Component<
  { children: ReactNode; label: string; onClose(): void },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[Purrdesk] Diyalog hatası (${this.props.label}):`, error, info.componentStack);
    void reportUiError(error, { component: `Diyalog:${this.props.label}`, stack: info.componentStack || undefined, kind: "dialog" });
  }
  private dismiss = () => {
    this.setState({ failed: false });
    this.props.onClose();
  };
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <Dialog open onClose={this.dismiss} title={t(`${this.props.label} açılamadı`, `Couldn't open ${this.props.label}`)}>
        <div className="dialog-body stack" role="alert">
          <span className="meta">{t("Beklenmeyen bir hata oluştu. Pencereyi kapatıp çalışmaya devam edebilirsin.", "Something unexpected went wrong. You can close the window and keep working.")}</span>
        </div>
        <div className="dialog-actions">
          <Button variant="primary" onClick={this.dismiss}>{t("Kapat", "Close")}</Button>
        </div>
      </Dialog>
    );
  }
}

function ViewFallback() {
  return (
    <div className="view-pad">
      <div className="skeleton" aria-busy="true" aria-label={t("Görünüm yükleniyor", "Loading view")}><i /><i /><i /></div>
    </div>
  );
}

function View() {
  const view = useStore((s) => s.view);
  let node: ReactNode;
  switch (view) {
    case "home": return <Home />;
    case "project": node = <ProjectPage />; break;
    case "projects": node = <Projects />; break;
    // v3: Paneller sayfası kalktı; eski kayıtlı görünüm ana ekrana düşer.
    case "panels": return <Home />;
    case "panel": node = <PanelPage />; break;
    case "terminals": node = <Terminals />; break;
    case "chiefs": node = <Chiefs />; break;
    case "sohbet": node = <Sohbet />; break;
    case "routines": node = <Routines />; break;
    case "settings": node = <Settings />; break;
  }
  return <Suspense fallback={<ViewFallback />}>{node}</Suspense>;
}

const APP_START = Date.now();
let autoRestoreTried = false;

/** P27: "Açılışta otomatik geri yükle" açıksa öneri gelince bir kez (pencere başına) sormadan geri yükler. */
function AutoRestoreWatcher(): null {
  const loaded = useStore((s) => s.loaded);
  const offer = useStore((s) => s.restore);
  const auto = useStore((s) => s.settings[RESTORE_AUTO_KEY] === true);
  useEffect(() => {
    if (!loaded || autoRestoreTried || !offer) return;
    autoRestoreTried = true;
    if (auto && restoreCount(offer) > 0) void restoreLayout();
  }, [loaded, offer, auto]);
  return null;
}

let setupChecked = false;
const LATE_MS = 5000;
/** Yoklama geç bitti ve o arada terminalde çalışılıyor. */
const late = (asked: number) => Date.now() - asked > LATE_MS && useStore.getState().terminals.some((x) => x.status === "running");

/** K4: eksik araç varsa ve kullanıcı daha önce kapatmadıysa ilk açılış kurulum penceresi bir kez (pencere başına) açılır.
 * Yeniden bağlanmalarda (yeni snapshot) `refreshSetup()` tekrar koşarak bayat `restart_needed` / klasör durumunu tazeler. */
function FirstRunSetupWatcher(): null {
  const loaded = useStore((s) => s.loaded);
  const snapshotSeq = useStore((s) => s.snapshotSeq);
  const lastSeqRef = useRef(-1);
  useEffect(() => {
    if (!loaded || snapshotSeq === lastSeqRef.current) return;
    lastSeqRef.current = snapshotSeq;
    const isFirst = !setupChecked;
    setupChecked = true;
    const asked = Date.now();
    void refreshSetup().then((st) => {
      if (!isFirst) return;
      // v0.4 P5: kurulum denetimi bitti; Tanışma otomatik açılışı bu bayraktan SONRA karar verir (Kurulum → Tanışma → Tur sırası).
      useStore.getState().set({
        setupReady: true,
        ...(shouldAutoOpen(st, useStore.getState().settings, late(asked)) ? { setupOpen: true } : {}),
      });
    });
  }, [loaded, snapshotSeq]);
  return null;
}

export function App() {
  const conn = useStore((s) => s.conn);
  const loaded = useStore((s) => s.loaded);
  const everOnline = useStore((s) => s.everOnline);
  const view = useStore((s) => s.view);
  const projectId = useStore((s) => s.projectId);
  const panelId = useStore((s) => s.panelId);
  const reduce = useStore((s) => s.settings["reduce_motion"] === true);
  const fontSize = useStore((s) => s.settings[FONT_SIZE_KEY]);
  const glassOff = useStore((s) => s.settings[GLASS_KEY] === false);
  const sideMode = useSideMode((s) => s.mode);
  useTheme(useStore((s) => s.settings[THEME_KEY]));
  const lastSyncedRef = useRef<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const startFailed = useStore((s) => s.startError !== null);
  const starting = isStarting(conn, everOnline, now - APP_START, insideTauri(), startFailed);
  useShortcuts();
  useQuitListener();
  useFileDrop();
  useSeenWatcher();
  useBrowserBridge();
  useEffect(() => {
    client.start();
    return () => client.stop();
  }, []);
  useEffect(() => installGlobalErrorHandlers(), []);
  useEffect(() => {
    // Başlatılıyor süresi dolunca hata ekranına geçmek için bir kez yeniden çiz.
    if (everOnline) return;
    const left = STARTUP_GRACE_MS - (Date.now() - APP_START);
    if (left <= 0) return;
    const t = setTimeout(() => setNow(Date.now()), left + 50);
    return () => clearTimeout(t);
  }, [everOnline]);
  useEffect(() => {
    document.documentElement.dataset.reduceMotion = String(reduce);
  }, [reduce]);
  useEffect(() => {
    // v0.3 Görünüm: yazı boyutu (14/15/16) ve cam efekti; geçersiz değer varsayılana (15, cam açık) düşer.
    const root = document.documentElement;
    root.dataset.fontSize = String(parseFontSize(fontSize));
    if (glassOff) root.dataset.glass = "off";
    else delete root.dataset.glass;
  }, [fontSize, glassOff]);
  useEffect(() => {
    if (!loaded) { lastSyncedRef.current = null; return; }
    const key = JSON.stringify({ view, projectId, panelId });
    if (lastSyncedRef.current === null) {
      lastSyncedRef.current = key;
      return;
    }
    if (lastSyncedRef.current !== key) {
      lastSyncedRef.current = key;
      persistUiState({ view, projectId, panelId });
    }
  }, [loaded, view, projectId, panelId]);

  // Bir kez bağlandıktan sonra kopma olsa da son veri ekranda kalır; pencere boşalmaz.
  let body;
  if (conn === "mismatch") body = <MismatchScreen />;
  else if (starting) body = <ConnectingScreen starting />;
  else if (!everOnline && conn === "connecting") body = <ConnectingScreen />;
  else if (!everOnline) body = <OfflineScreen />;
  else if (!loaded) body = <ConnectingScreen />;
  else body = <ViewBoundary resetKey={viewResetKey(view, projectId, panelId)} label={t("Görünüm", "View")}><View /></ViewBoundary>;

  const setUi = useStore.getState().set;

  return (
    <div className="app" data-side={sideMode}>
      <NotificationWatcher />
      <AutoSwitchWatcher />
      <ApiBudgetWatcher />
      <AutoRestoreWatcher />
      <FirstRunSetupWatcher />
      <Onboarding />
      <Bildirimler />
      <ViewBoundary resetKey={view} compact="side" label={t("Yan çubuk", "Sidebar")}><Sidebar /></ViewBoundary>
      <div className="main">
        <ViewBoundary resetKey={view} compact="topbar" label={t("Üst çubuk", "Top bar")}><TopBar /></ViewBoundary>
        <main className="view" id="view">{body}</main>
      </div>
      <DialogBoundary label={t("Komut paleti", "Command palette")} onClose={() => setUi({ paletteOpen: false })}><Palette /></DialogBoundary>
      <DialogBoundary label={t("Hızlı not", "Quick note")} onClose={() => setUi({ noteOpen: false })}><NoteDialog /></DialogBoundary>
      <DialogBoundary label={t("İlk kurulum", "First setup")} onClose={() => setUi({ setupOpen: false })}><SetupDialog /></DialogBoundary>
      <DialogBoundary label={t("Tanışma Sihirbazı", "Welcome wizard")} onClose={() => setUi({ tanismaOpen: false, tanismaDismissWarningOpen: false })}><Suspense fallback={null}><TanismaDialog /></Suspense></DialogBoundary>
      <DialogBoundary label={t("Veri İçe Aktarma", "Data import")} onClose={() => setUi({ importerOpen: false })}><Suspense fallback={null}><ImportGuideDialog /></Suspense></DialogBoundary>
      <DialogBoundary label={t("Oturum geçmişi", "Session history")} onClose={() => setUi({ historySession: null, historySeq: null })}><HistoryDialog /></DialogBoundary>
      <DialogBoundary label={t("Tarayıcı geçmişi", "Browser history")} onClose={() => setUi({ browserHistoryOpen: false })}><BrowserHistoryDialog /></DialogBoundary>
      <DialogBoundary label={t("Terminal kaydı", "Terminal log")} onClose={() => setUi({ termlogViewer: null })}><TermLogViewer /></DialogBoundary>
      <DialogBoundary label={t("Ajan başlat", "Start agent")} onClose={() => setUi({ launchOpen: false })}><LaunchDialog /></DialogBoundary>
      <DialogBoundary label={t("Çıkış onayı", "Quit confirmation")} onClose={() => setUi({ quitConfirmOpen: false })}><QuitDialog /></DialogBoundary>
      <DialogBoundary label={t("Çıkış onayı", "Quit confirmation")} onClose={() => usePlainQuit.setState({ open: false })}><PlainQuitDialog /></DialogBoundary>
    </div>
  );
}
