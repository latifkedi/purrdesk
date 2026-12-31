// Ajanlar ve terminaller: sekme şeridi + gerçek xterm terminali; sekme başına 1-4 bölme. Görünmeyen sekmelerin
// soketi kapatılır, en son kullanılan 2'si açık tutulur (plan §4.5); geri dönülen terminal daemon'un tamponundan gelir.
import { EyeOff, Globe, History, SquarePlus, SquareTerminal, Undo2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Terminal } from "../../lib/protocol.gen";
import {
  activeTabOfPane, cancelSeal, cleanStart, closeBrowserPage, closePane, commitLayout, continuesElsewhere, focusPaneAction, focusTerminalAction, hasTerminalAttention,
  liveLayout, notifyActionError, openBrowserPage, renameTabAction, sealTerminal, setTerminalHidden, splitTab,
} from "../../app/actions";
import { BrowserPane } from "../../browser/BrowserPane";
import { notifyBrowserRelayout } from "../../browser/useBrowserBridge";
import { NextAccountButton } from "../../components/AccountBadge";
import { LimitResume } from "../../components/LimitResume";
import { limitResetAt, useLimitWait } from "../../terminal/limitWait";
import { ContextBadge } from "../../components/ContextBadge";
import { RestoreCard } from "../../components/RestoreCard";
import { TR } from "../../metin/tr";
import { contextLevel, contextText, SEAL_TEXT } from "../../lib/p27";
import { profileTool } from "../../lib/accounts";
import { LaunchPanel, NewMenu } from "../../components/Launch";
import { Button, Dot, Icon, TabBar } from "../../components/ui";
import { nextAccountForTerminal, showsLimit } from "../../lib/accounts";
import { boundAgent, terminalAgentDot } from "../../lib/agents";
import { AGENT_LABEL, ago } from "../../lib/format";
import { comboHint, comboOf, eventCombo, resolveShortcut } from "../../lib/shortcuts";
import { isAnyOverlayOpen, useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { branchBadge, useWorktreeDetails } from "../../lib/worktreeBadge";
import {
  currentLayout, cycleFocus, focusPane, isPagePane, MAX_PANES, pageIdOf, paneIdForPage, setShape, shapeOf, tabDisplayInfo,
} from "../../terminal/layout";
import { isCloseConfirmOpen, requestTerminalClose } from "../../terminal/closeGuard";
import { TerminalChanges } from "../../components/TerminalChanges";
import { TabContextMenu } from "../../terminal/TabContextMenu";
import type { TabMenuState } from "../../terminal/TabContextMenu";
import { TerminalCloseDialog } from "../../terminal/TerminalCloseDialog";
import { pruneTermPool } from "../../terminal/termPool";
import { TerminalView } from "../../terminal/TerminalView";
import { PaneDivider } from "../../terminal/PaneDivider";
import { PaneControls } from "../../terminal/PaneControls";
import { boxes, dividers, dropBox, setRatio } from "../../terminal/tiles";
import type { Box, Drop, Shape } from "../../terminal/tiles";
import { t as L } from "../../lib/dil";
import { ChatPane, ChatToggle } from "../../terminal/ChatPane";
import { chatViewEnabled, onChatPanesChange, openChatPanes } from "../../terminal/chatView";

/** Görünür sekme + arka planda açık tutulan son kullanılan 2 sekme. */
export const KEEP_ALIVE = 3;
/** P26: sekme kapatma 5 sn geri alınabilir (Notlar'daki kalıp). */
export const CLOSE_UNDO_MS = 5000;

const pct = (v: number) => `${Math.round(v * 100000) / 1000}%`;
/** Bölünmüş sekmede bölmelerin çevresinde pencere aralığı kalır (--bosluk, kontrast.css). */
const inset = (v: number) => `calc(${pct(v)} + var(--bosluk, 0px))`;
const span = (v: number) => `calc(${pct(v)} - 2 * var(--bosluk, 0px))`;
const place = (b: Box) => ({ left: inset(b.x), top: inset(b.y), width: span(b.w), height: span(b.h) });

export function Terminals() {
  const terminals = useStore((s) => s.terminals);
  const browserPages = useStore((s) => s.browserPages);
  const agents = useStore((s) => s.agents);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  // Deneysel sohbet görünümü: yalnız Ayarlar'dan açıldıysa; hangi bölmelerin sohbette olduğu bu oturumda tutulur.
  const chatOn = chatViewEnabled(settings);
  // Hangi bölmelerin sohbette olduğu sayfa değişiminde de korunur (uygulama açıkken; modül belleğinde).
  const [chatPanes, setChatPanesState] = useState<ReadonlySet<string>>(() => new Set(openChatPanes));
  const setChatPanes = (fn: (prev: ReadonlySet<string>) => ReadonlySet<string>) => setChatPanesState((prev) => {
    const next = fn(prev);
    openChatPanes.clear();
    for (const id of next) openChatPanes.add(id);
    return next;
  });
  useEffect(() => onChatPanesChange(() => setChatPanesState(new Set(openChatPanes))), []);
  const toggleChat = (id: string, on: boolean) => setChatPanes((prev) => {
    const next = new Set(prev);
    if (on) next.add(id); else next.delete(id);
    return next;
  });
  const selected = useStore((s) => s.terminalId);
  const recentTabs = useStore((s) => s.recentTabs);
  const touchTab = useStore((s) => s.touchTab);
  const go = useStore((s) => s.go);
  const setStore = useStore((s) => s.set);
  const accounts = useStore((s) => s.accounts);
  const accountSwitch = useStore((s) => s.accountSwitch);
  const now = useNow();
  const [error, setError] = useState("");
  const [pendingClose, setPendingClose] = useState<{ tabId: string; panes: string[]; label: string } | null>(null);
  const [selectedTabs, setSelectedTabs] = useState<string[]>([]);
  const [tabMenu, setTabMenu] = useState<TabMenuState | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  // Ayraç sürüklenirken dizilim yalnız burada değişir, bırakınca kaydedilir.
  const [liveShape, setLiveShape] = useState<{ tabId: string; shape: Shape } | null>(null);
  const [drop, setDrop] = useState<Drop | null>(null);
  const [maxPane, setMaxPane] = useState<string | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const aliveIds = useMemo(
    () => [...terminals.map((t) => t.id), ...browserPages.map((p) => paneIdForPage(p.id))],
    [terminals, browserPages],
  );
  const fullLayout = useMemo(() => currentLayout(settings, aliveIds), [settings, aliveIds]);
  // kapatılmayı bekleyen sekme görünmez ama terminali/sayfası 5 sn yaşar (Geri al)
  const layout = useMemo(() => (pendingClose
    ? { ...fullLayout, tabs: fullLayout.tabs.filter((t) => t.id !== pendingClose.tabId) }
    : fullLayout), [fullLayout, pendingClose]);
  const tab = layout.tabs.find((t) => t.panes.includes(selected ?? "")) ?? layout.tabs[0] ?? null;
  const activePane = tab ? (selected && tab.panes.includes(selected) ? selected : tab.focus) : null;
  const activePageId = activePane ? pageIdOf(activePane) : null;
  const current = activePane && !activePageId ? terminals.find((t) => t.id === activePane) ?? null : null;
  const currentPage = activePageId ? browserPages.find((p) => p.id === activePageId) ?? null : null;
  const validTabIds = useMemo(() => layout.tabs.map((t) => t.id), [layout.tabs]);
  const liveSelectedTabs = useMemo(
    () => selectedTabs.filter((id) => validTabIds.includes(id)),
    [selectedTabs, validTabIds],
  );
  const mounted = useMemo(() => {
    if (!tab) return [];
    const valid = new Set(validTabIds);
    return [tab.id, ...recentTabs.filter((id) => id !== tab.id && valid.has(id))].slice(0, KEEP_ALIVE);
  }, [tab, recentTabs, validTabIds]);
  const details = useWorktreeDetails(terminals);
  const tabInfo = useMemo(
    () => tabDisplayInfo(layout.tabs, terminals, browserPages, projects),
    [layout.tabs, terminals, browserPages, projects],
  );
  const paneLabels = useMemo(() => {
    const map = new Map<string, string>();
    for (const t of layout.tabs) {
      const info = tabInfo.get(t.id);
      for (const pid of t.panes) {
        if (t.panes.length === 1 && info?.label) {
          map.set(pid, info.label);
        } else {
          const term = terminals.find((x) => x.id === pid);
          map.set(pid, term?.title || info?.label || "Terminal");
        }
      }
    }
    return map;
  }, [layout.tabs, tabInfo, terminals]);
  // Bölmenin pencere başlığı: her bölme kendi adıyla (aynı adlılar klasör ya da sıra numarasıyla ayrışır).
  const paneNames = useMemo(() => tabDisplayInfo(
    layout.tabs.flatMap((t) => t.panes.map((id) => ({ id, name: "", dir: "cols" as const, panes: [id], focus: id }))), terminals, browserPages, projects,
  ), [layout.tabs, terminals, browserPages, projects]);
  const agent = current ? boundAgent(agents, current.id) : undefined;
  const tabDot = (t: (typeof terminals)[number] | undefined) => terminalAgentDot(t, agents);
  const closeOneDirect = (id: string) => {
    setError("");
    void closePane(id);
  };
  const commitPending = (p: { panes: string[] } | null) => p?.panes.forEach(closeOneDirect);
  const startSoftCloseTab = (tabId: string, panes: string[], label: string) => {
    clearTimeout(closeTimer.current);
    commitPending(pendingClose); // önceki bekleyen hemen kapanır
    const next = { tabId, panes: [...panes], label };
    setPendingClose(next);
    const other = layout.tabs.find((x) => x.id !== tabId);
    if (tab?.id === tabId && other) go("terminals", { terminalId: other.focus });
    closeTimer.current = setTimeout(() => {
      setPendingClose((cur) => (cur?.tabId === tabId ? null : cur));
      commitPending(next);
    }, CLOSE_UNDO_MS);
  };
  const requestClosePanes = (paneIds: string[], opts?: { softTabId?: string; softLabel?: string }) => {
    setError("");
    requestTerminalClose(paneIds, {
      labels: paneLabels,
      onDirectClose: opts?.softTabId
        ? (existing) => startSoftCloseTab(opts.softTabId!, existing, opts.softLabel ?? "Terminal")
        : undefined,
      onConfirmed: () => setSelectedTabs([]),
    });
  };
  const closeOne = (id: string) => {
    setError("");
    requestTerminalClose([id], { labels: paneLabels, onConfirmed: () => setSelectedTabs([]) });
  };
  const closeTabsList = (tabsToClose: typeof layout.tabs) => {
    if (tabsToClose.length === 0) return;
    if (tabsToClose.length === 1) {
      const only = tabsToClose[0];
      requestClosePanes(only.panes, { softTabId: only.id, softLabel: tabInfo.get(only.id)?.label ?? "Terminal" });
      return;
    }
    requestClosePanes(tabsToClose.flatMap((x) => x.panes));
  };
  const closeTab = (tabId: string) => {
    if (liveSelectedTabs.length > 1 && liveSelectedTabs.includes(tabId)) {
      closeTabsList(layout.tabs.filter((x) => liveSelectedTabs.includes(x.id)));
      return;
    }
    const t = layout.tabs.find((x) => x.id === tabId);
    if (!t) return;
    closeTabsList([t]);
  };
  const handleMultiSelect = (tabId: string, e: React.MouseEvent) => {
    if (e.shiftKey && tab) {
      const a = layout.tabs.findIndex((x) => x.id === tab.id);
      const b = layout.tabs.findIndex((x) => x.id === tabId);
      if (a !== -1 && b !== -1) {
        const [lo, hi] = a <= b ? [a, b] : [b, a];
        setSelectedTabs(layout.tabs.slice(lo, hi + 1).map((x) => x.id));
        return;
      }
    }
    setSelectedTabs((prev) => {
      const base = prev.filter((id) => validTabIds.includes(id));
      if (base.length === 0 && tab && tab.id !== tabId) return [tab.id, tabId];
      return base.includes(tabId) ? base.filter((id) => id !== tabId) : [...base, tabId];
    });
  };
  const undoClose = () => {
    clearTimeout(closeTimer.current);
    const p = pendingClose;
    setPendingClose(null);
    if (p) go("terminals", { terminalId: p.panes[0] });
  };
  const limitWaits = useLimitWait((s) => s.waits);
  const limited = terminals.filter((t) => t.status === "running" && !continuesElsewhere(t.id, terminals)
    && showsLimit(t, boundAgent(agents, t.id), accounts)
    && (limitWaits[t.id] !== undefined || nextAccountForTerminal(t, accounts, { sw: accountSwitch }) !== null || limitResetAt(t, accounts) !== null)).slice(0, 3);
  const split = () => {
    if (!tab) return;
    setError("");
    splitTab(tab.id).catch((e: Error) => setError(e.message || L("Terminal bölünemedi", "Could not split the terminal")));
  };
  const openPageSplit = () => {
    setError("");
    if (tab && tab.panes.length < MAX_PANES) {
      openBrowserPage("", { inTabId: tab.id, useHomepage: true });
    } else {
      openBrowserPage("", { newTab: true, useHomepage: true });
    }
  };
  const focusOn = focusPaneAction;
  // Aynı sekmede başka bölmeye geçildi (kısayol, yeni bölme): ekranı kaplama biter.
  if (maxPane !== null && activePane && activePane !== maxPane && tab?.panes.includes(maxPane)) setMaxPane(null);
  const currentId = current?.id ?? null;

  // Sayfadan çıkılırsa bekleyen kapatma hemen uygulanır (geri alma penceresi sayfaya bağlı).
  const pendingRef = useRef(pendingClose);
  useEffect(() => { pendingRef.current = pendingClose; }, [pendingClose]);
  useEffect(() => () => {
    clearTimeout(closeTimer.current);
    pendingRef.current?.panes.forEach((id) => void closePane(id));
  }, []);

  useEffect(() => {
    if (tab) touchTab(tab.id, validTabIds, KEEP_ALIVE);
  }, [tab, validTabIds, touchTab]);

  useEffect(() => {
    const keep = new Set<string>();
    for (const tabId of mounted) {
      const t = layout.tabs.find((x) => x.id === tabId);
      if (t) t.panes.forEach((p) => keep.add(p));
    }
    pruneTermPool(keep);
  }, [mounted, layout.tabs]);

  useEffect(() => { notifyBrowserRelayout(); }, [layout.tabs]);

  useEffect(() => {
    if (currentId) focusTerminalAction(currentId);
  }, [currentId]);

  // Terminal kısayolları: sekme/bölme geçişi, bölme, kapatma (xterm bunları pencereye bırakır).
  const keyCloseRef = useRef<{
    closeOne: (id: string) => void;
    closeTabsList: (tabsToClose: typeof layout.tabs) => void;
    liveSelectedTabs: string[];
    layout: typeof layout;
  } | null>(null);
  useEffect(() => {
    keyCloseRef.current = { closeOne, closeTabsList, liveSelectedTabs, layout };
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const combo = eventCombo(e);
      const isCtrlW = combo === "Ctrl+W";
      const hit = combo ? resolveShortcut(combo) : null;
      const s = useStore.getState();
      if ((!hit && !isCtrlW) || isAnyOverlayOpen(s) || s.quitConfirmOpen || isCloseConfirmOpen()
        || (s.terminals.length === 0 && s.browserPages.length === 0)) return;
      const live = liveLayout();
      // Kapatılmayı bekleyen (gizli) sekmeye geçilmez.
      const tabs = live.tabs.filter((t) => t.id !== pendingRef.current?.tabId);
      const at = Math.max(0, tabs.findIndex((t) => t.panes.includes(s.terminalId ?? "")));
      const found = tabs[at];
      if (!found) return;
      // Geri/ileri ile gelinen bölme düzendeki odaktan farklı olabilir: kısayol ekranda seçili görünene uygulanır.
      const cur = s.terminalId && found.panes.includes(s.terminalId) ? { ...found, focus: s.terminalId } : found;
      if (isCtrlW || hit?.id === "terminal.close") {
        const ref = keyCloseRef.current;
        if (ref && ref.liveSelectedTabs.length > 1) {
          ref.closeTabsList(ref.layout.tabs.filter((x) => ref.liveSelectedTabs.includes(x.id)));
        } else if (ref) {
          // Tarayıcı bölmesinde Ctrl+W yalnız etkin web sekmesini kapatır (sayfanın içindeyken olduğu gibi); bölmeyi Ctrl+Shift+W kapatır.
          const pid = isCtrlW ? pageIdOf(cur.focus) : null;
          const web = pid ? s.browserPages.find((p) => p.id === pid) : undefined;
          if (web) void closeBrowserPage(activeTabOfPane(web).id);
          else ref.closeOne(cur.focus);
        }
      } else if (hit?.id === "tab.next" || hit?.id === "tab.prev") {
        const step = hit.id === "tab.next" ? 1 : -1;
        s.go("terminals", { terminalId: tabs[(at + step + tabs.length) % tabs.length].focus });
      } else if (hit?.id === "split") {
        splitTab(cur.id).catch((err: Error) => setError(err.message || L("Terminal bölünemedi", "Could not split the terminal")));
      } else if (hit?.id === "pane.next" || hit?.id === "pane.prev") {
        commitLayout(cycleFocus(focusPane(live, cur.id, cur.focus), cur.id, hit.id === "pane.next" ? 1 : -1));
      } else if (hit?.id === "chat.toggle") {
        // Odaktaki bölmenin sohbet görünümünü açar/kapatır (yalnız Ayarlar'dan açıldıysa; tarayıcı sekmesinde değil).
        if (!chatViewEnabled(s.settings) || !s.terminals.some((x) => x.id === cur.focus)) return;
        const id = cur.focus;
        setChatPanes((prev) => {
          const next = new Set(prev);
          if (next.has(id)) next.delete(id); else next.add(id);
          return next;
        });
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="term-page">
      <div className="term-bar">
        {layout.tabs.length > 0 && (
          <TabBar label={L("Açık terminaller", "Open terminals")} active={tab?.id ?? null}
            onSelect={(id) => {
              const t = layout.tabs.find((x) => x.id === id);
              if (!t) return;
              setSelectedTabs([]);
              if (t.id === tab?.id && hasTerminalAttention(t.focus)) focusTerminalAction(t.focus);
              go("terminals", { terminalId: t.focus });
            }}
            onClose={closeTab} onRename={renameTabAction}
            onMultiSelect={handleMultiSelect}
            onContextMenu={(id, e) => setTabMenu({ tabId: id, x: e.clientX, y: e.clientY })}
            renamingId={renamingId}
            onRenameDone={() => setRenamingId(null)}
            tabs={layout.tabs.map((t) => {
              const dot = tabDot(terminals.find((x) => x.id === t.focus));
              // P27: sekmedeki en dolu Claude oturumunun bağlamı (%70 altı gösterilmez: sekme şeridi sakin kalsın)
              const ag = agents.filter((a) => a.terminal_id && t.panes.includes(a.terminal_id) && a.context_pct != null)
                .sort((x, y) => (y.context_pct ?? 0) - (x.context_pct ?? 0))[0];
              const level = contextLevel(ag?.context_pct);
              const text = contextText(ag);
              const badge = ag && text && level && level !== "ok" ? { text, level, title: `${L("Bağlam", "Context")} ${text}` } : undefined;
              // P30/P48: bölmelerden biri gizli terminal veya kayıtsız tarayıcıysa sekme rozeti
              const hasHiddenTerm = t.panes.some((id) => terminals.find((x) => x.id === id)?.hidden);
              const hasIncognitoPage = t.panes.some((id) => {
                const pid = pageIdOf(id);
                return pid ? browserPages.find((p) => p.id === pid)?.incognito : false;
              });
              const secret = hasHiddenTerm
                ? { text: TR.gizli.rozet, title: TR.gizli.rozetBaslik }
                : hasIncognitoPage
                  ? { text: TR.tarayici.kayitsizRozet, title: TR.tarayici.kayitsizIpucu }
                  : undefined;
              const focusTerm = isPagePane(t.focus) ? undefined : terminals.find((x) => x.id === t.focus);
              const focusDot = focusTerm ? dot : { tone: undefined, pulse: false, shape: undefined };
              const info = tabInfo.get(t.id);
              return {
                id: t.id,
                label: info?.label ?? "Terminal",
                title: info?.fullTitle ?? info?.label ?? "Terminal",
                selected: liveSelectedTabs.includes(t.id),
                tone: focusDot.tone,
                pulse: focusDot.pulse,
                shape: focusDot.shape,
                badge,
                secret,
                branch: branchBadge(focusTerm, details),
              };
            })} />
        )}
        {layout.tabs.length === 0 && <span className="meta faint term-bar-empty">{L("Açık terminal yok", "No open terminals")}</span>}
        <span className="term-bar-spacer" />
        <div className="pane-tools" role="group" aria-label={L("Bölme ve tarayıcı", "Split and browser")}>
          {tab && (
            <button type="button" className="btn pane-add-btn" data-variant="ghost" disabled={tab.panes.length >= MAX_PANES} onClick={split}
              title={tab.panes.length >= MAX_PANES ? L("Bir sekmede en çok 4 bölme olur", "A tab holds up to 4 panes") : `${L("Yeni bölme: yeri kendisi seçilir, sonra sürükleyip taşıyabilirsin", "New pane: placed for you, then drag it where you like")}${comboHint("split")}`}
              aria-label={L("Bölme ekle", "Add pane")}><Icon as={SquarePlus} size={14} /><span>{L("Bölme ekle", "Add pane")}</span></button>
          )}
          <button type="button" className="btn browser-open-btn" data-variant="ghost" onClick={openPageSplit}
            title={TR.tarayici.yeniBolme} aria-label={TR.tarayici.yeniBolme}>
            <Icon as={Globe} size={14} /><span>{TR.tarayici.yeniBolme}</span>
          </button>
          <button type="button" className="btn" data-variant="ghost" onClick={() => openBrowserPage("", { incognito: true, newTab: true })}
            title={TR.tarayici.kayitsizAc} aria-label={TR.tarayici.kayitsizAc}>
            <Icon as={EyeOff} size={14} />
          </button>
          <button type="button" className="btn" data-variant="ghost" onClick={() => setStore({ browserHistoryOpen: true })}
            title={TR.tarayici.gecmisBaslik} aria-label={TR.tarayici.gecmisBaslik}>
            <Icon as={History} size={14} />
          </button>
        </div>
        {terminals.length > 0 && <NewMenu />}
      </div>
      {liveSelectedTabs.length > 1 && (
        <div className="term-strip" role="region" aria-label={TR.terminal.seciliBilgi(liveSelectedTabs.length)}>
          <span className="meta"><b>{TR.terminal.seciliBilgi(liveSelectedTabs.length)}</b></span>
          <Button variant="ghost" onClick={() => closeTabsList(layout.tabs.filter((x) => liveSelectedTabs.includes(x.id)))}>
            {TR.terminal.menuSeciliKapat(liveSelectedTabs.length)}
          </Button>
          <Button variant="ghost" onClick={() => setSelectedTabs([])}>{TR.terminal.seciliTemizle}</Button>
        </div>
      )}
      {pendingClose && (
        <div className="term-strip" role="status">
          <span><b>{pendingClose.label}</b> {L("kapatılıyor…", "closing…")}</span>
          <Button variant="ghost" onClick={undoClose}><Icon as={Undo2} size={14} />{L("Geri al", "Undo")}</Button>
        </div>
      )}
      <RestoreCard />
      {limited.map((x) => (
        <div key={x.id} className="term-strip" role="region" aria-label={L("Limit geçişi", "Limit switch")}>
          <span className="meta"><b>{x.title}</b>{x.account_label ? ` (${x.account_label})` : ""} {L("limit doldu", "limit reached")}</span>
          <NextAccountButton terminal={x} agent={boundAgent(agents, x.id)} stay />
          <LimitResume terminal={x} />
        </div>
      ))}

      <div className="term-region" role="region" aria-label={L("Terminal alanı", "Terminal area")} data-live={current || currentPage ? "true" : "false"}>
        {tab ? (
          mounted.map((tabId) => {
            const t = layout.tabs.find((x) => x.id === tabId);
            if (!t) return null;
            const active = t.id === tab.id;
            const shape = liveShape?.tabId === t.id ? liveShape.shape : shapeOf(t);
            const areas = boxes(shape);
            const many = t.panes.length > 1;
            // Ekranı kaplayan bölme: ötekiler kapanmaz, yalnız gizlenir; odak başka bölmeye geçince eski düzene dönülür.
            const maxed = many && maxPane !== null && t.panes.includes(maxPane) ? maxPane : null;
            const resize = (path: string, ratio: number) => setRatio(shapeOf(t), path, ratio);
            return (
              <div key={t.id} className="pane-grid" hidden={!active} data-split={many}>
                {/* Çizim sırası taşımayla değişmez (yer yalnız stildendir): öğe yeniden takılsa klavye odağı ve kaydırma yeri kaybolurdu. */}
                {[...t.panes].sort().map((id) => {
                  const box = place(maxed === id ? { x: 0, y: 0, w: 1, h: 1 } : areas[t.panes.indexOf(id)]);
                  const shown = maxed === null || maxed === id;
                  const pid = pageIdOf(id);
                  const dot = pid ? null : tabDot(terminals.find((x) => x.id === id));
                  const controls = many && <PaneControls tabId={t.id} paneId={id} onClose={() => closeOne(id)} onPreview={setDrop}
                    maxed={maxed === id} onMax={() => setMaxPane(maxed === id ? null : id)}
                    {...(dot ? { name: paneNames.get(id)?.label ?? "Terminal", dot: <Dot tone={dot.tone} shape={dot.shape} pulse={dot.pulse} /> } : {})} />;
                  if (pid) {
                    return (
                      <div key={id} style={box} hidden={!shown} className="pane pane-browser" data-focus={activePane === id} data-pane={id}
                        onFocusCapture={() => focusOn(t.id, id)} onMouseDownCapture={() => focusOn(t.id, id)}>
                        <BrowserPane pageId={pid} visible={active && shown} focused={activePane === id} />
                        {controls}
                      </div>
                    );
                  }
                  const term = terminals.find((x) => x.id === id);
                  const ended = term?.status === "exited" ? { code: term.exit_code ?? null } : null;
                  return (
                    <div key={id} style={box} hidden={!shown} className="pane" data-focus={activePane === id} data-pane={id}
                      onFocusCapture={() => focusOn(t.id, id)} onMouseDownCapture={() => focusOn(t.id, id)}>
                      {controls}
                      <div className="pane-body">
                      <TerminalView id={id} visible={active && shown} focused={activePane === id && !(chatOn && chatPanes.has(id))} panes={t.panes.length} ended={ended} />
                      {chatOn && chatPanes.has(id) && <ChatPane terminalId={id} focused={active && activePane === id} onShowTerminal={() => toggleChat(id, false)} />}
                      {chatOn && !chatPanes.has(id) && (
                        <ChatToggle terminalId={id} onOpen={() => toggleChat(id, true)} />
                      )}
                      </div>
                    </div>
                  );
                })}
                {active && many && maxed === null && dividers(shape).map((d) => (
                  <PaneDivider key={d.path} at={d} onMove={(r) => setLiveShape({ tabId: t.id, shape: resize(d.path, r) })}
                    onDone={(r) => { setLiveShape(null); commitLayout(setShape(liveLayout(), t.id, resize(d.path, r))); }} />
                ))}
                {active && drop && drop.index < t.panes.length && <div className="pane-drop" data-swap={drop.side === "swap" || undefined} style={place(dropBox(shapeOf(t), drop))} aria-hidden="true" />}
              </div>
            );
          })
        ) : (
          <div className="term-hold">
            <span className="empty-ico" aria-hidden="true"><Icon as={SquareTerminal} size={22} /></span>
            <h1 className="card-title">{L("Henüz açık terminal yok", "No open terminals yet")}</h1>
            <span className="meta">{L("Bir ajan seç; terminal burada tam yükseklikte açılır.", "Pick an agent; the terminal opens here at full height.")}
              {comboOf("terminal.new") && L(` Sonra ${comboOf("terminal.new")} ile yenisini ekle.`, ` Then add another with ${comboOf("terminal.new")}.`)}</span>
            <LaunchPanel />
          </div>
        )}
      </div>

      <div className="term-status">
        {error && <span role="alert" className="error-text">{error}</span>}
        {current ? (
          <>
            <span>{current.profile}</span>
            <span>{projects.find((p) => p.id === current.project_id)?.name ?? L("Şef", "Chief")}</span>
            {agent && (
              <span className="state-chip" data-tone={AGENT_LABEL[agent.state]?.tone}>
                <Dot tone={AGENT_LABEL[agent.state]?.tone} shape={AGENT_LABEL[agent.state]?.shape} />
                <span className="agent-state">{AGENT_LABEL[agent.state]?.text}</span>
              </span>
            )}
            <ContextBadge agent={agent} />
            <SealControls term={current} />
            <HiddenToggle term={current} />
            <TerminalChanges term={current} />
            {(!agent || current.status === "exited") && <span>{current.status === "running" ? L("Çalışıyor", "Running") : `${L("Bitti", "Done")}${current.exit_code != null ? ` · ${L("çıkış", "exit")} ${current.exit_code}` : ""}`}</span>}
            <span className="mono term-path" title={current.cwd}><bdi dir="ltr">{current.cwd}</bdi></span>
            <span className="term-last">{L("Son etkinlik", "Last activity")} {ago(current.last_activity_at, now)}</span>
          </>
        ) : currentPage ? (
          <>
            <span>{L("Tarayıcı", "Browser")}</span>
            {currentPage.incognito && <span>{TR.tarayici.kayitsizRozet}</span>}
            {!currentPage.incognito && currentPage.excluded && <span>{TR.tarayici.haricRozet}</span>}
            {currentPage.shared && <span>{TR.tarayici.paylasiliyor}</span>}
            <span className="mono term-url" title={currentPage.url}>{currentPage.url || L("Boş sekme", "Empty tab")}</span>
          </>
        ) : <span>{terminals.length} terminal{browserPages.length > 0 ? ` · ${browserPages.length} ${L("sayfa", "pages")}` : ""}</span>}
      </div>
      <TabContextMenu
        menu={tabMenu}
        totalTabs={layout.tabs.length}
        hasRightTabs={tabMenu ? layout.tabs.findIndex((x) => x.id === tabMenu.tabId) < layout.tabs.length - 1 : false}
        selectedCount={liveSelectedTabs.length}
        inSelection={tabMenu ? liveSelectedTabs.includes(tabMenu.tabId) : false}
        onClose={() => setTabMenu(null)}
        onRename={(id) => setRenamingId(id)}
        onCloseTab={(id) => {
          const t = layout.tabs.find((x) => x.id === id);
          if (t) closeTabsList([t]);
        }}
        onCloseSelected={() => closeTabsList(layout.tabs.filter((x) => liveSelectedTabs.includes(x.id)))}
        onCloseOthers={(id) => closeTabsList(layout.tabs.filter((x) => x.id !== id))}
        onCloseRight={(id) => {
          const idx = layout.tabs.findIndex((x) => x.id === id);
          if (idx >= 0) closeTabsList(layout.tabs.slice(idx + 1));
        }}
        onCloseAll={() => closeTabsList(layout.tabs)}
      />
      <TerminalCloseDialog />
    </div>
  );
}

/** P30 (K21): gizli oturum bayrağını değiştirir; hata kullanıcıya üst çubukta gösterilir. */
export async function toggleTerminalHidden(id: string, nextHidden: boolean): Promise<void> {
  try {
    await setTerminalHidden(id, nextHidden);
  } catch (e) {
    notifyActionError(e, nextHidden ? L("Gizli oturum açılamadı", "Could not open private session") : L("Gizli oturum kapatılamadı", "Could not close private session"));
  }
}

/** P30 (K21): terminal başına gizli oturum anahtarı. */
function HiddenToggle({ term }: { term: Terminal }) {
  const [busy, setBusy] = useState(false);
  if (term.status !== "running") return term.hidden ? <span className="secret-badge">{TR.gizli.rozet}</span> : null;
  const on = !!term.hidden;
  return (
    <button type="button" className="btn hidden-toggle" data-variant="ghost" aria-pressed={on} disabled={busy}
      title={on ? TR.gizli.kapatIpucu : TR.gizli.acIpucu}
      onClick={() => { setBusy(true); void toggleTerminalHidden(term.id, !on).finally(() => setBusy(false)); }}>
      {on ? TR.gizli.kapat : TR.gizli.ac}
    </button>
  );
}

/** P27: mühürlenen terminali temiz oturumla yeniler; hata üst çubukta gösterilir. */
export async function runCleanStart(id: string): Promise<void> {
  try {
    await cleanStart(id);
  } catch (e) {
    notifyActionError(e, L("Temiz oturum başlatılamadı", "Could not start a clean session"));
  }
}

/**
 * P27 (Ö11): Mühürle ve kapat. Yalnız Claude terminali. Ajan çalışıyorsa daemon bitmesini bekler; izin istemi
 * çıkarsa dikkat satırı olarak görünür (mühür takılmaz, zaman aşımı var). Mühürlenince "Temiz başlat".
 */
function SealControls({ term }: { term: Terminal }) {
  const [busy, setBusy] = useState(false);
  if (profileTool(term.profile) !== "claude") return null;
  const seal = term.seal ?? null;
  if (seal === "done") {
    return (
      <span className="seal-ctl" data-seal="done">
        <span>{SEAL_TEXT.done}</span>
        <button type="button" className="btn" data-variant="primary" disabled={busy}
          onClick={() => { setBusy(true); void runCleanStart(term.id).finally(() => setBusy(false)); }}>{L("Temiz başlat", "Clean start")}</button>
      </span>
    );
  }
  if (term.status !== "running") return null;
  if (seal === "waiting" || seal === "sent") {
    return (
      <span className="seal-ctl" data-seal={seal}>
        <span>{SEAL_TEXT[seal]}</span>
        <button type="button" className="btn" data-variant="ghost" onClick={() => void cancelSeal(term.id)}>{L("Vazgeç", "Cancel")}</button>
      </span>
    );
  }
  return (
    <span className="seal-ctl" data-seal={seal ?? undefined}>
      {seal === "timeout" && <span>{SEAL_TEXT.timeout}</span>}
      <button type="button" className="btn" data-variant="ghost" disabled={busy}
        title={L("Devir notunu yazdırır; ajan bitirince terminal kapanır", "Has the agent write a handoff note; the terminal closes when it finishes")}
        onClick={() => { setBusy(true); void sealTerminal(term.id).finally(() => setBusy(false)); }}>{L("Mühürle ve kapat", "Seal and close")}</button>
    </span>
  );
}
