// Paket 2: performans, kararlılık (ErrorBoundary, lazy), odak tuzağı, ARIA, store durumu ve paylaşılan saat davranış testleri.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Project, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { Store } from "../lib/store";
import { activeClockCount, subscribeClock, useNow } from "../lib/useNow";
import {
  Dialog, DIALOG_BASE_Z, dialogLayerZ, FOCUSABLE, focusTopDialog, getDialogDepth, getDialogPortalTarget,
  handleDialogKeyDown, handleWindowDialogEscape, isDialogHostInert, registerDialogToken, restoreDialogFocus, subscribeDialogStack,
} from "../components/ui";
import { DailyBrief } from "../views/home/DailyBrief";
import { Chiefs } from "../views/chiefs/Chiefs";

vi.mock("./connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})), start: vi.fn(), stop: vi.fn() } }));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { DialogBoundary, ViewBoundary } = await import("./App");
const { LaunchDialog, NewMenu } = await import("../components/Launch");
const { Palette } = await import("../components/Palette");
const { TermLogViewer } = await import("../components/TermLogViewer");
const { ProjectPage } = await import("../views/projects/ProjectPage");

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

const mkProj = (id: string): Project => ({
  id, name: "Masa", status: "aktif", phase: "P2", next_action: null, updated: "2026-11-25", folder: "C:/code/masa", workers: [],
});
const mkTerm = (id: string, project_id: string | null = "masa"): Terminal => ({
  id, launch_id: "l1", project_id, profile: "claude", title: `term-${id}`, cwd: "C:/code/masa",
  status: "running", started_at: Date.now() - 60_000, last_activity_at: Date.now(),
});

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} }, activeElement: null });
  syncStore({
    projects: [mkProj("masa")],
    terminals: [mkTerm("t1")],
    agents: [],
    attention: [],
    tasks: [],
    accounts: [],
    profiles: [{ name: "claude", label: "Claude" }],
    settings: {},
    view: "home",
    projectId: "masa",
    terminalId: "t1",
    recentProjectTerms: [],
    launchOpen: false,
    launchOwner: null,
    paletteOpen: false,
    termlogViewer: null,
    dailyBrief: null,
  } as Partial<Store>);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Paket 2: ViewBoundary ve DialogBoundary hata yakalama + sıfırlama", () => {
  it("ViewBoundary hatayı yakalar, konsola loglar ve resetKey değişince sıfırlar", () => {
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);

    expect(ViewBoundary.getDerivedStateFromError()).toEqual({ failed: true });
    const vb = new ViewBoundary({ children: createElement("p", null, "Canlı içerik"), resetKey: "home", label: "Görünüm" });
    expect(renderToStaticMarkup(vb.render() as React.ReactElement)).toContain("Canlı içerik");

    vb.componentDidCatch(new Error("boom-view"), { componentStack: "at View" });
    expect(errSpy).toHaveBeenCalledWith(expect.stringContaining("Görünüm"), expect.any(Error), "at View");

    vb.state = { failed: true };
    const fallbackHtml = renderToStaticMarkup(vb.render() as React.ReactElement);
    expect(fallbackHtml).toContain("Bu görünüm açılamadı");
    expect(fallbackHtml).toContain("Yeniden dene");

    const setStateSpy = vi.spyOn(vb, "setState").mockImplementation((next) => {
      vb.state = { ...vb.state, ...(typeof next === "function" ? next(vb.state, vb.props) : next) };
    });
    // resetKey aynıyken sıfırlamaz
    vb.componentDidUpdate({ resetKey: "home" });
    expect(setStateSpy).not.toHaveBeenCalled();
    // resetKey değişince failed=false olur
    vb.componentDidUpdate({ resetKey: "projects" });
    expect(setStateSpy).toHaveBeenCalledWith({ failed: false });
    expect(vb.state.failed).toBe(false);
  });

  it("DialogBoundary hatayı yakalar, Kapat aksiyonuyla hem kendini sıfırlar hem onClose çağırır", () => {
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const closed = vi.fn();

    expect(DialogBoundary.getDerivedStateFromError()).toEqual({ failed: true });
    const db = new DialogBoundary({ children: createElement("span", null, "İçerik"), label: "Komut paleti", onClose: closed });
    db.componentDidCatch(new Error("boom-dlg"), { componentStack: "at Palette" });
    expect(errSpy).toHaveBeenCalledWith(expect.stringContaining("Komut paleti"), expect.any(Error), "at Palette");

    db.state = { failed: true };
    const dialogEl = db.render() as React.ReactElement<{ onClose: () => void; title: string }>;
    const fallbackHtml = renderToStaticMarkup(dialogEl);
    expect(fallbackHtml).toContain("Komut paleti açılamadı");
    expect(fallbackHtml).toContain("Kapat");

    const setStateSpy = vi.spyOn(db, "setState").mockImplementation((next) => {
      db.state = { ...db.state, ...(typeof next === "function" ? next(db.state, db.props) : next) };
    });
    dialogEl.props.onClose();
    expect(setStateSpy).toHaveBeenCalledWith({ failed: false });
    expect(db.state.failed).toBe(false);
    expect(closed).toHaveBeenCalledTimes(1);
  });
});

describe("Paket 2: Dialog odak tuzağı, Escape ve tabIndex davranışı", () => {
  const mkEl = (name: string) => {
    const focus = vi.fn(() => {
      (document as unknown as { activeElement: unknown }).activeElement = el;
    });
    const el = { name, focus } as unknown as HTMLElement;
    return { el, focus };
  };
  const mkKeyEvent = (key: string, shiftKey = false) => ({
    key,
    shiftKey,
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
  });

  it("FOCUSABLE etkileşimli öğeleri içerir; Dialog açıkken role=dialog ve tabIndex=-1 taşır, kapalıyken boştur", () => {
    expect(FOCUSABLE).toContain("select:not(:disabled)");
    expect(FOCUSABLE).toContain("textarea:not(:disabled)");
    expect(FOCUSABLE).toContain("input:not([type='hidden'])");
    expect(FOCUSABLE).toContain(":not(:disabled)");
    expect(FOCUSABLE).toContain("button:not(:disabled)");
    expect(FOCUSABLE).toContain("input:not([type='hidden']):not(:disabled)");
    expect(FOCUSABLE).toContain("summary");
    expect(FOCUSABLE).toContain("[contenteditable]");

    const openHtml = renderToStaticMarkup(createElement(Dialog, { open: true, onClose: () => undefined, title: "Test", children: "Boş içerik" }));
    expect(openHtml).toContain('role="dialog"');
    expect(openHtml).toContain('aria-modal="true"');
    expect(openHtml).toContain('tabindex="-1"');

    const closedHtml = renderToStaticMarkup(createElement(Dialog, { open: false, onClose: () => undefined, title: "Test", children: "Gizli" }));
    expect(closedHtml).toBe("");
  });

  it("handleDialogKeyDown Tab/Shift+Tab döngüsünü içeride tutar, boş diyalogda kapsayıcıya odaklanır ve Escape ile kapatır", () => {
    const first = mkEl("first");
    const middle = mkEl("middle");
    const last = mkEl("last");
    const containerFocus = vi.fn();
    const container = {
      focus: containerFocus,
      querySelectorAll: () => [first.el, middle.el, last.el] as unknown as NodeListOf<HTMLElement>,
    };
    const onClose = vi.fn();

    // Son öğede Tab → ilk öğeye sarar
    (document as unknown as { activeElement: unknown }).activeElement = last.el;
    const tabFromLast = mkKeyEvent("Tab", false);
    handleDialogKeyDown(tabFromLast, container, onClose);
    expect(tabFromLast.preventDefault).toHaveBeenCalledTimes(1);
    expect(first.focus).toHaveBeenCalledTimes(1);

    // İlk öğede Shift+Tab → son öğeye sarar
    (document as unknown as { activeElement: unknown }).activeElement = first.el;
    const shiftTabFromFirst = mkKeyEvent("Tab", true);
    handleDialogKeyDown(shiftTabFromFirst, container, onClose);
    expect(shiftTabFromFirst.preventDefault).toHaveBeenCalledTimes(1);
    expect(last.focus).toHaveBeenCalledTimes(1);

    // Ortadaki öğede Tab → engellenmez
    (document as unknown as { activeElement: unknown }).activeElement = middle.el;
    const tabMiddle = mkKeyEvent("Tab", false);
    handleDialogKeyDown(tabMiddle, container, onClose);
    expect(tabMiddle.preventDefault).not.toHaveBeenCalled();

    // Dışarıdaki öğeden Tab → ilk öğeye çeker
    (document as unknown as { activeElement: unknown }).activeElement = mkEl("outside").el;
    const tabOutside = mkKeyEvent("Tab", false);
    handleDialogKeyDown(tabOutside, container, onClose);
    expect(tabOutside.preventDefault).toHaveBeenCalledTimes(1);
    expect(first.focus).toHaveBeenCalledTimes(2);

    // Odaklanabilir öğe yokken Tab → kapsayıcıya (tabIndex=-1) odaklanır
    const emptyContainer = { focus: containerFocus, querySelectorAll: () => [] as unknown as NodeListOf<HTMLElement> };
    const tabEmpty = mkKeyEvent("Tab", false);
    handleDialogKeyDown(tabEmpty, emptyContainer, onClose);
    expect(tabEmpty.preventDefault).toHaveBeenCalledTimes(1);
    expect(containerFocus).toHaveBeenCalledTimes(1);

    // Escape → yayılmayı durdurur ve onClose çağırır
    const esc = mkKeyEvent("Escape");
    handleDialogKeyDown(esc, container, onClose);
    expect(esc.stopPropagation).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("restoreDialogFocus odak body'ye düştüğünde yeni birincil düğmeye taşır; handleWindowDialogEscape yalnız en üstteki diyalogu kapatır", () => {
    const body = { nodeName: "BODY" } as unknown as HTMLElement;
    (document as unknown as { body: HTMLElement; activeElement: unknown }).body = body;
    (document as unknown as { activeElement: unknown }).activeElement = body;

    const primary = mkEl("primary");
    const first = mkEl("first");
    const container = {
      contains: (n: Node | null) => n === primary.el || n === first.el,
      querySelector: (sel: string) => (sel.includes("dialog-actions") ? primary.el : first.el),
      closest: () => null,
      focus: vi.fn(),
    } as unknown as HTMLElement;

    expect(restoreDialogFocus(container, true)).toBe(true);
    expect(primary.focus).toHaveBeenCalledTimes(1);
    // Odak zaten içerideyse tekrar odak değiştirmez
    expect(restoreDialogFocus(container, false)).toBe(false);
    expect(first.focus).not.toHaveBeenCalled();

    // Pencere düzeyi Escape: iki diyalog üst üste açıksa yalnız üstteki kapanır (odak body'deyken)
    (document as unknown as { activeElement: unknown }).activeElement = body;
    const t1 = Symbol("d1");
    const t2 = Symbol("d2");
    const u1 = registerDialogToken(t1);
    const u2 = registerDialogToken(t2);
    const close1 = vi.fn();
    const close2 = vi.fn();
    const esc1 = { ...mkKeyEvent("Escape"), defaultPrevented: false };
    expect(handleWindowDialogEscape(esc1, t1, container, close1)).toBe(false);
    expect(close1).not.toHaveBeenCalled();
    expect(handleWindowDialogEscape(esc1, t2, container, close2)).toBe(true);
    expect(close2).toHaveBeenCalledTimes(1);
    u2();
    // Üstteki kalkınca alttaki artık en üstte: Escape onu kapatır
    const esc2 = { ...mkKeyEvent("Escape"), defaultPrevented: false };
    expect(handleWindowDialogEscape(esc2, t1, container, close1)).toBe(true);
    expect(close1).toHaveBeenCalledTimes(1);
    u1();
  });

  it("portal hedefi #root inert iken diyalog odağı çalmaz ve Escape yakalamaz; inert kalkınca focusTopDialog odağı verir", () => {
    const body = { nodeType: 1, nodeName: "BODY" } as unknown as HTMLElement;
    const appRoot = { nodeType: 1, id: "root", inert: true, hasAttribute: () => false } as unknown as HTMLElement & { inert: boolean };
    (document as unknown as { body: HTMLElement; getElementById: (id: string) => HTMLElement | null; activeElement: unknown }).body = body;
    (document as unknown as { getElementById: (id: string) => HTMLElement | null }).getElementById = (id: string) => (id === "root" ? appRoot : null);
    (document as unknown as { activeElement: unknown }).activeElement = body;

    expect(getDialogPortalTarget()).toBe(appRoot);
    expect(isDialogHostInert(null)).toBe(true);

    const first = mkEl("first");
    const dlg = {
      contains: (n: Node | null) => n === first.el,
      querySelector: () => first.el,
      closest: () => null,
      focus: vi.fn(),
      parentElement: appRoot,
    } as unknown as HTMLElement;
    const t = Symbol("bg-dlg");
    const unreg = registerDialogToken(t, () => dlg);
    const onClose = vi.fn();

    // Intro açıkken (#root.inert = true): restoreDialogFocus, focusTopDialog ve Escape sessiz kalır
    expect(restoreDialogFocus(dlg, false)).toBe(false);
    expect(focusTopDialog()).toBe(false);
    expect(first.focus).not.toHaveBeenCalled();
    const esc = { ...mkKeyEvent("Escape"), defaultPrevented: false };
    expect(handleWindowDialogEscape(esc, t, dlg, onClose)).toBe(false);
    expect(onClose).not.toHaveBeenCalled();

    // Intro kapanınca (#root.inert = false): focusTopDialog odağı en üst diyaloğa taşır
    appRoot.inert = false;
    expect(isDialogHostInert(dlg)).toBe(false);
    expect(focusTopDialog()).toBe(true);
    expect(first.focus).toHaveBeenCalledTimes(1);
    unreg();

    // #root yoksa document.body geri dönüşü çalışır
    (document as unknown as { getElementById: (id: string) => HTMLElement | null }).getElementById = () => null;
    expect(getDialogPortalTarget()).toBe(body);
  });

  it("iç içe Dialog katmanında ikinci .overlay birinci .dialog'un üstünde kalır ve Tour/Intro altında sınırlanır", () => {
    const onChange = vi.fn();
    const unsub = subscribeDialogStack(onChange);
    const t1 = Symbol("outer");
    const t2 = Symbol("inner");
    const u1 = registerDialogToken(t1);
    const u2 = registerDialogToken(t2);

    const z1 = dialogLayerZ(getDialogDepth(t1));
    const z2 = dialogLayerZ(getDialogDepth(t2));
    expect(z1).toEqual({ overlayZ: DIALOG_BASE_Z, dialogZ: DIALOG_BASE_Z + 1 });
    expect(z2.overlayZ).toBeGreaterThan(z1.dialogZ);
    expect(z2.dialogZ).toBeGreaterThan(z2.overlayZ);
    expect(dialogLayerZ(999).dialogZ).toBeLessThan(150);
    expect(onChange).toHaveBeenCalledTimes(2);

    // Alttaki kapanınca üstteki 0. katmana iner
    u1();
    expect(getDialogDepth(t2)).toBe(0);
    expect(dialogLayerZ(getDialogDepth(t2))).toEqual({ overlayZ: DIALOG_BASE_Z, dialogZ: DIALOG_BASE_Z + 1 });
    u2();
    unsub();

    // SSR çıktısı z-index stilini hem overlay hem dialog'a yazar
    const html = renderToStaticMarkup(createElement(Dialog, { open: true, onClose: () => undefined, title: "Katman", children: "İçerik" }));
    expect(html).toContain(`z-index:${DIALOG_BASE_Z}`);
    expect(html).toContain(`z-index:${DIALOG_BASE_Z + 1}`);
  });
});

describe("Paket 2: ARIA rolleri", () => {
  it("Chiefs ve DailyBrief <button role=listitem> yerine <ul><li><button> kullanır", () => {
    syncStore({
      terminals: [mkTerm("t-chief", null)],
      dailyBrief: {
        generated_at: "2026-11-25T08:00:00+03:00",
        expires_at: "2099-01-01T00:00:00+03:00",
        stale: false,
        markets: [{ key: "USDTRY", label: "USD/TRY", value: 35, change_pct: 0.1, as_of: "", stale: false }],
        news: [{ title: "Başlık 1", source: "Kaynak", url: "https://example.org/1", published_at: "" }],
      },
    } as Partial<Store>);
    const chiefsHtml = renderToStaticMarkup(createElement(Chiefs));
    expect(chiefsHtml).not.toMatch(/<button[^>]*role="listitem"/);
    expect(chiefsHtml).toContain('<ul class="chief-list"><li><button');

    const briefHtml = renderToStaticMarkup(createElement(DailyBrief));
    expect(briefHtml).not.toMatch(/<button[^>]*role="listitem"/);
    expect(briefHtml).toContain('<ul class="daily-brief-news"');
    expect(briefHtml).toContain("<li><button");
  });

  it("NewMenu role=menu içinde input koymaz; dialog + radiogroup kullanır", () => {
    syncStore({ launchOpen: true } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(NewMenu));
    expect(html).toContain('class="new-pop" role="dialog"');
    expect(html).not.toContain('class="new-pop" role="menu"');
    expect(html).toContain('role="radiogroup"');
    expect(html).toContain('role="radio"');
  });

  it("Palette role=listbox içinde geçersiz status/empty düğümü barındırmaz", () => {
    syncStore({ paletteOpen: true } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Palette));
    expect(html).toContain('role="listbox"');
    expect(html).not.toMatch(/<button[^>]*role="option"/);
  });
});

describe("Paket 2: store.touchProjectTerm, store.launchOwner ve render-safe bileşenler", () => {
  it("touchProjectTerm MRU sırasını korur, geçersiz kimlikleri temizler ve aynı sırada gereksiz yazım yapmaz", () => {
    const s = useStore.getState();
    s.touchProjectTerm("t1", ["t1", "t2", "t3", "t4"], 3);
    expect(useStore.getState().recentProjectTerms).toEqual(["t1"]);

    const refBefore = useStore.getState().recentProjectTerms;
    useStore.getState().touchProjectTerm("t1", ["t1", "t2", "t3", "t4"], 3);
    expect(useStore.getState().recentProjectTerms).toBe(refBefore);

    useStore.getState().touchProjectTerm("t2", ["t1", "t2", "t3", "t4"], 3);
    useStore.getState().touchProjectTerm("t3", ["t1", "t2", "t3", "t4"], 3);
    useStore.getState().touchProjectTerm("t4", ["t1", "t2", "t3", "t4"], 3);
    expect(useStore.getState().recentProjectTerms).toEqual(["t4", "t3", "t2"]);

    // t3 kapandıysa listeden düşer
    useStore.getState().touchProjectTerm("t2", ["t2", "t4"], 3);
    expect(useStore.getState().recentProjectTerms).toEqual(["t2", "t4"]);
  });

  it("launchOwner açılış bağlamına göre menu/dialog belirler; menü açıkken son terminal kapanınca LaunchDialog açılmaz", () => {
    // Terminaller görünümünde açık terminal varken launchOpen -> owner=menu
    syncStore({ view: "terminals", terminals: [mkTerm("t1")], launchOpen: false, launchOwner: null } as Partial<Store>);
    useStore.getState().set({ launchOpen: true });
    expect(useStore.getState().launchOwner).toBe("menu");
    Object.assign(useStore.getInitialState(), useStore.getState());
    expect(renderToStaticMarkup(createElement(LaunchDialog))).toBe("");

    // Menü açıkken tüm terminaller kapanırsa LaunchDialog ansızın açılmaz
    syncStore({ terminals: [] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(LaunchDialog))).toBe("");

    // Kapatınca owner temizlenir; ana ekranda açınca owner=dialog olur ve LaunchDialog çizilir
    useStore.getState().set({ launchOpen: false });
    expect(useStore.getState().launchOwner).toBeNull();
    syncStore({ view: "home" } as Partial<Store>);
    useStore.getState().set({ launchOpen: true });
    expect(useStore.getState().launchOwner).toBe("dialog");
    Object.assign(useStore.getInitialState(), useStore.getState());
    expect(renderToStaticMarkup(createElement(LaunchDialog))).toContain('role="dialog"');
  });

  it("TermLogViewer kapalıyken boş döner; ProjectPage çoklu terminalde render sırasında çökmeden çizilir", () => {
    expect(renderToStaticMarkup(createElement(TermLogViewer))).toBe("");

    syncStore({ view: "project", projectId: "masa", terminals: [mkTerm("t1"), mkTerm("t2")], terminalId: "t1" } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(ProjectPage));
    expect(html).toContain("term-t1");
    expect(html).toContain("term-t2");
  });
});

describe("Paket 2: useNow paylaşılan saat aboneliği", () => {
  it("aynı aralıkta tek zamanlayıcı paylaşır, tüm dinleyicileri tetikler ve son abonelik bitince temizler", () => {
    vi.useFakeTimers();
    const baseTime = 1_764_000_000_000;
    vi.setSystemTime(baseTime);

    let val = 0;
    function Probe() {
      val = useNow(60_000);
      return createElement("span", null, String(val));
    }
    const html = renderToStaticMarkup(createElement(Probe));
    expect(val).toBe(baseTime);
    expect(html).toContain(String(baseTime));
    expect(activeClockCount()).toBe(0);

    const onA = vi.fn();
    const onB = vi.fn();
    const onFast = vi.fn();
    const uA = subscribeClock(60_000, onA);
    const uB = subscribeClock(60_000, onB);
    expect(activeClockCount()).toBe(1);

    const uFast = subscribeClock(30_000, onFast);
    expect(activeClockCount()).toBe(2);

    vi.advanceTimersByTime(30_000);
    expect(onFast).toHaveBeenCalledTimes(1);
    expect(onA).not.toHaveBeenCalled();
    expect(onB).not.toHaveBeenCalled();

    vi.advanceTimersByTime(30_000);
    expect(onFast).toHaveBeenCalledTimes(2);
    expect(onA).toHaveBeenCalledTimes(1);
    expect(onB).toHaveBeenCalledTimes(1);

    uA();
    expect(activeClockCount()).toBe(2);
    vi.advanceTimersByTime(60_000);
    expect(onA).toHaveBeenCalledTimes(1);
    expect(onB).toHaveBeenCalledTimes(2);

    uB();
    uFast();
    expect(activeClockCount()).toBe(0);
  });
});
