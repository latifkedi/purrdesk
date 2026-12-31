// @vitest-environment jsdom
// Tarayıcı bölmesi: kısayollar, öneriler, sayfa resmi, bağlantıların doğru yere açılması, kapanan sekmeler.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

const answers: Record<string, unknown> = {};
vi.mock("../app/connection", () => ({ client: { request: vi.fn(async (m: string) => answers[m] ?? {}) } }));

const A = await import("../app/actions");
const { BrowserPane } = await import("./BrowserPane");
const { markPageMounted } = await import("./bridge");
const { LAST_SESSION_KEY, lastSessionTabs, resetSessionTabsForTest } = await import("./closedTabs");
const { liveLayout } = await import("../app/actions");
const { BOOKMARK_MAX, BROWSER_BOOKMARKS_KEY, readBookmarks } = await import("./bookmarks");
const { siteZoom } = await import("./siteZoom");

const calls: { cmd: string; args: Record<string, unknown> }[] = [];
let still: Promise<unknown> = Promise.resolve(null);
let root: Root;
let host: HTMLElement;
const wait = (ms = 60) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const tab = (id: string) => A.findBrowserTab(useStore.getState().browserPages, id)?.tab;
const last = (cmd: string, pageId: string) => calls.filter((c) => c.cmd === cmd && c.args.pageId === pageId).at(-1)?.args;
const input = () => host.querySelector<HTMLInputElement>(".browser-url-input")!;
const type = (value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input(), value);
  input().dispatchEvent(new Event("input", { bubbles: true }));
});
const key = (el: Element, init: KeyboardEventInit) => act(async () => { el.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init })); });
const show = (id: string) => act(async () => root.render(createElement(BrowserPane, { pageId: id, visible: true, focused: true })));
const state = (id: string, x: object) => A.applyBrowserStateEvent({ pageId: id, url: tab(id)!.url, title: "", loading: false, canGoBack: false, canGoForward: false, error: null, ...x });

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = {
    invoke: async (cmd: string, args: Record<string, unknown>): Promise<unknown> => { calls.push({ cmd, args }); return cmd === "browser_still" ? still : null; },
  };
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 800, 600));
  calls.length = 0;
  for (const k of Object.keys(answers)) delete answers[k];
  still = Promise.resolve(null);
  localStorage.clear();
  resetSessionTabsForTest();
  A.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], browserClosed: [], settings: {}, terminalId: null, view: "terminals", kasa: null, notice: undefined, browserDomOverlay: false, paletteOpen: false, browserHistoryOpen: false });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  delete (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
});

describe("yeri değişen bölme", () => {
  it("boyu aynı kalıp yalnız yeri değişince web sayfası yeni yerine taşınır", async () => {
    const { notifyBrowserRelayout } = await import("./useBrowserBridge");
    const id = A.openBrowserPage("https://a.example.com/", { newTab: true })!;
    markPageMounted(id, true);
    await show(id);
    await wait();
    expect(last("browser_set_bounds", id)).toMatchObject({ x: 0, y: 0 });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(400, 0, 800, 600));
    await wait();
    expect(last("browser_set_bounds", id)).toMatchObject({ x: 0 });
    notifyBrowserRelayout();
    await wait();
    expect(last("browser_set_bounds", id)).toMatchObject({ x: 400, width: 800 });
  });
});

describe("bölmenin içindeki kısayollar", () => {
  it("Ctrl+W yalnız etkin sekmeyi kapatır ve pencereye ulaşmaz; Ctrl+Tab sekme değiştirir", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = A.openBrowserTab(a, "https://b.example.com")!;
    await show(a);
    const outside = vi.fn();
    window.addEventListener("keydown", outside);
    await key(input(), { key: "Tab", ctrlKey: true });
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(a);
    await key(input(), { key: "Tab", ctrlKey: true, shiftKey: true });
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(b);
    await key(input(), { key: "w", ctrlKey: true });
    expect(outside).not.toHaveBeenCalled();
    expect(A.paneTabs(useStore.getState().browserPages[0]).map((p) => p.id)).toEqual([a]);
    // Tek sekmede Ctrl+Tab uygulamanın sekmelerine kalır.
    await key(input(), { key: "Tab", ctrlKey: true });
    expect(outside).toHaveBeenCalledTimes(1);
    window.removeEventListener("keydown", outside);
  });

  it("yakınlaştırma basamak basamak gider, sınırda durur, Ctrl+0 yüzde yüze döner", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    await show(a);
    await key(input(), { key: "+", ctrlKey: true });
    expect(last("browser_set_zoom", a)).toEqual({ pageId: a, factor: 1.1 });
    expect(host.querySelector("[data-testid='browser-zoom-badge']")?.textContent).toBe("%110");
    A.applyBrowserDetailEvent({ pageId: a, zoom: 3 });
    A.zoomBrowserPage(a, 1);
    expect(tab(a)!.zoom).toBe(3);
    await key(input(), { key: "0", ctrlKey: true });
    expect(tab(a)!.zoom).toBe(1);
  });
});

describe("adres kutusu", () => {
  it("yazınca öneri çıkar; ok tuşu + Enter açık sekmeye geçer; Esc adresi geri getirir", async () => {
    answers["browser.visit.recent"] = { visits: [{ id: 1, url: "https://docs.rs/tauri", title: "tauri - Rust", host: "docs.rs", visited_at: 1, duration_ms: 0 }] };
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = A.openBrowserTab(a, "https://tauri.app")!;
    A.selectBrowserTab(a);
    await show(a);
    await act(async () => input().focus());
    await wait(20);
    await type("tauri");
    await wait(20);
    const rows = () => [...host.querySelectorAll("[role='option']")].map((r) => r.getAttribute("data-kind"));
    expect(rows()).toEqual(["search", "tab", "visit"]);
    await key(input(), { key: "Escape" });
    expect(rows()).toEqual([]);
    expect(input().value).toBe("https://a.example.com");
    await type("tauri");
    await key(input(), { key: "ArrowDown" });
    await key(input(), { key: "ArrowDown" });
    expect(input().getAttribute("aria-activedescendant")).toBe(host.querySelectorAll("[role='option']")[1].id);
    await act(async () => { input().form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(b);
  });

  it("kelime yazıp Enter'a basınca aranır ve klavye sayfaya geçer; hatalı adres sayfayı bozmaz", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    markPageMounted(a, true);
    await show(a);
    await act(async () => input().focus());
    await type("javascript:alert(1)");
    await act(async () => { input().form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    expect(host.querySelector("[role='alert']")).toBeTruthy();
    expect(tab(a)).toMatchObject({ url: "https://a.example.com", error: null });
    await type("react hooks");
    expect(host.querySelector("[role='alert']")).toBeNull();
    await act(async () => { input().form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    await wait(120);
    expect(last("browser_navigate", a)).toMatchObject({ url: "https://www.google.com/search?q=react%20hooks" });
    expect(last("browser_focus", a)).toBeTruthy();
    markPageMounted(a, false);
  });
});

describe("menü açılınca sayfa", () => {
  const openMounted = async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    await show(a);
    await wait();
    expect(calls.some((c) => c.cmd === "browser_mount")).toBe(true);
    return a;
  };
  it("önce resmi alınır, sonra gizlenir; resim yerinde durur ve kapanınca sayfa geri gelir", async () => {
    let done: (v: unknown) => void = () => undefined;
    still = new Promise((r) => { done = r; });
    const a = await openMounted();
    await act(async () => useStore.setState({ browserDomOverlay: true }));
    expect(last("browser_set_visible", a)?.visible).not.toBe(false);
    await act(async () => { done("/9j/AAAA"); });
    await wait();
    expect(last("browser_set_visible", a)?.visible).toBe(false);
    expect(host.querySelector<HTMLImageElement>(".browser-still")?.getAttribute("src")).toBe("data:image/jpeg;base64,/9j/AAAA");
    // Pencere açıkken sayfa kendiliğinden başka adrese geçse de üste çıkmaz.
    await act(async () => state(a, { url: "https://a.example.com/yeni" }));
    await wait();
    expect(last("browser_set_visible", a)?.visible).toBe(false);
    await act(async () => useStore.setState({ browserDomOverlay: false }));
    await wait();
    expect(last("browser_set_visible", a)?.visible).toBe(true);
    markPageMounted(a, false);
  });
  it("resim gelmezse sayfa yine de gizlenir; başka içerik resim diye konmaz", async () => {
    still = new Promise(() => undefined);
    const a = await openMounted();
    await act(async () => useStore.setState({ browserDomOverlay: true }));
    await wait(220);
    await wait(30);
    expect(last("browser_set_visible", a)?.visible).toBe(false);
    expect(host.querySelector(".browser-still")).toBeNull();
    markPageMounted(a, false);
  });
});

describe("bağlantılar ve sekmeler", () => {
  it("terminal bağlantısı görünen tarayıcı bölmesinde sekme olur, ikinci bölme açılmaz; açıksa ona geçilir", () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    expect(A.openBrowserUrl("https://b.example.com/x", { preferSplit: true })).toBe(true);
    expect(useStore.getState().browserPages).toHaveLength(1);
    expect(A.paneTabs(useStore.getState().browserPages[0])).toHaveLength(2);
    A.selectBrowserTab(a);
    expect(A.openBrowserUrl("https://b.example.com/x", { preferSplit: true })).toBe(true);
    expect(A.paneTabs(useStore.getState().browserPages[0])).toHaveLength(2);
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).url).toBe("https://b.example.com/x");
    expect(liveLayout().tabs).toHaveLength(1);
  });

  it("localhost bağlantısı Purrdesk içinde açılır; kendi servisi açılmaz ve nedeni söylenir", () => {
    expect(A.openBrowserUrl("http://localhost:5173/", { preferSplit: true })).toBe(true);
    expect(useStore.getState().browserPages[0].url).toBe("http://localhost:5173/");
    useStore.setState({ browserPages: [] });
    expect(A.openBrowserUrl("http://localhost:8770/", { preferSplit: true })).toBe(false);
    expect(useStore.getState().notice).toContain("localhost");
    expect(useStore.getState().browserPages).toEqual([]);
  });

  it("bağlantıdan açılan sekme açanın yanına gelir; arkada açılan etkin sekmeyi değiştirmez", () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const z = A.openBrowserTab(a, "https://z.example.com")!;
    A.selectBrowserTab(a);
    const bg = A.openBrowserTab(a, "https://b.example.com", { afterTabId: a, background: true })!;
    const pane = useStore.getState().browserPages[0];
    expect(A.paneTabs(pane).map((p) => p.id)).toEqual([a, bg, z]);
    expect(A.activeTabOfPane(pane).id).toBe(a);
    expect(tab(bg)!.loading).toBe(false);
  });

  it("yeni belgeye geçince engel uyarısı kalkar, aynı sayfada kalır; çerçeve engeli hiç görünmez", () => {
    const a = A.openBrowserPage("https://a.example.com/x", { newTab: true })!;
    A.applyBrowserBlockedEvent({ pageId: a, kind: "navigation", url: "https://reklam.example", reason: "izin verilmeyen çerçeve adresi" });
    expect(tab(a)!.blocked).toBeNull();
    A.applyBrowserBlockedEvent({ pageId: a, kind: "download", url: "https://a.example.com/x.zip", reason: "indirme engellendi" });
    state(a, { url: "https://a.example.com/x#bolum" });
    expect(tab(a)!.blocked?.kind).toBe("download");
    state(a, { url: "https://a.example.com/y", loading: true });
    expect(tab(a)!.blocked).toBeNull();
  });

  it("kapanan sekme geri açılır; kayıtsız, hariç tutulan ve giriş sayfası hiçbir listeye girmez", async () => {
    useStore.setState({ browserExclusions: { defaults: ["*bank*"], custom: [] } });
    const a = A.openBrowserPage("https://a.example.com/sayfa?q=1", { newTab: true })!;
    const gizli = [A.openBrowserTab(a, "https://gizli.example.com", { incognito: true })!, A.openBrowserTab(a, "https://www.xbank.com/hesap")!, A.openBrowserTab(a, "https://c.example.com/login")!];
    const b = A.openBrowserTab(a, "https://b.example.com/yol?q=2")!;
    for (const id of [...gizli, b]) await A.closeBrowserPage(id);
    expect(useStore.getState().browserClosed.map((x) => x.url)).toEqual(["https://b.example.com/yol?q=2"]);
    expect(localStorage.getItem(LAST_SESSION_KEY)).not.toMatch(/gizli|xbank|login|q=/);
    const back = A.reopenClosedBrowserTab(a)!;
    expect(tab(back)!.url).toBe("https://b.example.com/yol?q=2");
    expect(useStore.getState().browserClosed).toEqual([]);
    // Sonraki açılışta son oturum sorgusuz adreslerle önerilir; "Tümünü temizle" onu da siler.
    resetSessionTabsForTest();
    expect(lastSessionTabs().map((x) => x.url)).toEqual(["https://a.example.com/sayfa", "https://b.example.com/yol"]);
    A.reopenLastSession(a);
    expect(lastSessionTabs()).toEqual([]);
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).url).toBe("https://a.example.com/sayfa");
    expect(A.paneTabs(useStore.getState().browserPages[0]).at(-1)!.url).toBe("https://b.example.com/yol");
    resetSessionTabsForTest();
    expect(lastSessionTabs().length).toBeGreaterThan(0);
    // Alan adı sonradan hariç tutulursa buradaki izi de silinir.
    answers["browser.exclusions.set"] = { defaults: [], custom: ["b.example.com"] };
    await A.saveBrowserExclusions(["b.example.com"]);
    expect(localStorage.getItem(LAST_SESSION_KEY)).not.toContain("b.example.com");
    await A.clearBrowserVisits({ all: true });
    expect(lastSessionTabs()).toEqual([]);
    expect(localStorage.getItem(LAST_SESSION_KEY)).toBeNull();
  });

  it("orta tuş sekmeyi kapatır, ses düğmesi yalnız ses varken çıkar ve kabuğa gider", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = A.openBrowserTab(a, "https://b.example.com")!;
    await show(a);
    expect(host.querySelector("[aria-label^='Sesi kapat']")).toBeNull();
    await act(async () => A.applyBrowserDetailEvent({ pageId: a, audible: true }));
    await act(async () => host.querySelector<HTMLElement>("[aria-label^='Sesi kapat']")!.click());
    expect(last("browser_set_muted", a)).toEqual({ pageId: a, muted: true });
    expect(host.querySelector("[aria-label^='Sesi aç']")).toBeTruthy();
    await act(async () => { host.querySelectorAll(".browser-tab-item")[1].dispatchEvent(new MouseEvent("auxclick", { bubbles: true, button: 1 })); });
    await wait(10);
    expect(tab(b)).toBeUndefined();
    expect(tab(a)).toBeTruthy();
  });

  it("sekme sürüklenince sıra değişir, etkin sekme aynı kalır; küçük oynama tıklama sayılır", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = A.openBrowserTab(a, "https://b.example.com")!;
    const c = A.openBrowserTab(a, "https://c.example.com")!;
    A.selectBrowserTab(a);
    await show(a);
    vi.spyOn(Element.prototype, "setPointerCapture").mockImplementation(() => undefined);
    const order = () => A.paneTabs(useStore.getState().browserPages[0]).map((p) => p.id);
    const items = () => [...host.querySelectorAll<HTMLElement>(".browser-tab-item")];
    const place = () => items().forEach((el, i) => { el.getBoundingClientRect = () => new DOMRect(i * 100, 0, 100, 34); });
    const fire = (type: string, x: number) => act(async () => { place(); items()[order().indexOf(a)].dispatchEvent(new MouseEvent(type, { bubbles: true, button: 0, clientX: x })); });
    await fire("pointerdown", 50);
    await fire("pointermove", 53);
    expect(order()).toEqual([a, b, c]);
    await fire("pointermove", 160);
    expect(order()).toEqual([b, a, c]);
    await fire("pointermove", 260);
    expect(order()).toEqual([b, c, a]);
    await fire("pointerup", 260);
    await fire("pointermove", 10);
    expect(order()).toEqual([b, c, a]);
    expect(A.activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(a);
    expect(A.moveBrowserTab(a, 9)).toBe(false);
  });

  it("simge yalnız PNG ise görünür; site değişince eskisi kalkar", async () => {
    const png = "data:image/png;base64,iVBORw0KGgphYmM=";
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    A.applyBrowserDetailEvent({ pageId: a, favicon: "https://a.example.com/x.png" });
    expect(tab(a)!.favicon).toBeNull();
    A.applyBrowserDetailEvent({ pageId: a, favicon: png });
    state(a, {});
    await show(a);
    expect(host.querySelector(".browser-tab-icon img")?.getAttribute("src")).toBe(png);
    await act(async () => state(a, { url: "https://baska.example.org/" }));
    expect(host.querySelector(".browser-tab-icon img")).toBeNull();
  });

  it("https'te bağlanamayan site için şifresiz deneme önerilir, sertifika hatasında önerilmez", async () => {
    const a = A.openBrowserPage("https://eski.example.com/x", { newTab: true })!;
    await show(a);
    const has = () => [...host.querySelectorAll("button")].find((b) => b.textContent === "Şifresiz (http) dene");
    await act(async () => state(a, { error: "sayfa yüklenemedi (5)" }));
    expect(host.querySelector("[data-testid='browser-error-card']")).toBeTruthy();
    expect(has()).toBeUndefined();
    await act(async () => state(a, { error: "sayfa yüklenemedi (12)" }));
    await act(async () => has()!.click());
    expect(tab(a)!.url).toBe("http://eski.example.com/x");
  });
});

describe("yer imleri, sekme menüsü ve site başına yakınlaştırma", () => {
  const items = () => [...host.querySelectorAll<HTMLElement>(".browser-tab-item")];
  const menu = () => document.querySelector<HTMLElement>(".tab-ctx-menu");
  const rightClick = (i: number) => act(async () => { items()[i].dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 40, clientY: 20 })); });
  const pick = (label: string) => act(async () => { [...menu()!.querySelectorAll("button")].find((b) => b.textContent === label)!.click(); });

  it("yıldız ekler ve çıkarır; bozuk ya da yasaklı adresler listeye girmez, dolu liste uyarır", async () => {
    const a = A.openBrowserPage("https://a.example.com/x", { newTab: true })!;
    await show(a);
    const star = () => host.querySelector<HTMLButtonElement>(".browser-star")!;
    await act(async () => star().click());
    expect(readBookmarks(useStore.getState().settings).map((b) => b.url)).toEqual([tab(a)!.url]);
    expect(star().getAttribute("aria-pressed")).toBe("true");
    await key(star(), { key: "d", ctrlKey: true });
    expect(readBookmarks(useStore.getState().settings)).toEqual([]);
    expect(readBookmarks({ [BROWSER_BOOKMARKS_KEY]: [null, { url: "javascript:alert(1)" }, { url: "file:///C:/x" }, { url: "https://ok.example.com/" }, { url: "https://ok.example.com/" }] }))
      .toEqual([{ url: "https://ok.example.com/", title: "" }]);
    const full = Array.from({ length: BOOKMARK_MAX }, (_, i) => ({ url: `https://s${i}.example.com/`, title: "" }));
    useStore.setState({ settings: { [BROWSER_BOOKMARKS_KEY]: full } });
    await act(async () => A.toggleBookmark("https://yeni.example.com/", ""));
    expect(readBookmarks(useStore.getState().settings)).toHaveLength(BOOKMARK_MAX);
    expect(useStore.getState().notice).toContain(String(BOOKMARK_MAX));
  });

  it("sekme menüsü: diğerlerini kapatır, çoğaltır; Esc işlem yapmadan kapatır", async () => {
    const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = A.openBrowserTab(a, "https://b.example.com")!;
    A.openBrowserTab(a, "https://c.example.com");
    await show(a);
    await rightClick(1);
    expect(menu()!.contains(document.activeElement)).toBe(true);
    await key(document.activeElement!, { key: "Escape" });
    expect(menu()).toBeNull();
    expect(items()).toHaveLength(3);
    await rightClick(1);
    await pick("Diğer sekmeleri kapat");
    await wait(20);
    expect(items()).toHaveLength(1);
    expect(tab(b)).toBeTruthy();
    await rightClick(0);
    await pick("Çoğalt");
    expect(A.paneTabs(useStore.getState().browserPages[0]).map((p) => p.url)).toEqual([tab(b)!.url, tab(b)!.url]);
  });

  it("yakınlaştırma siteye yazılır, başka sitede %100'e döner, siteye dönünce geri gelir; kayıtsız sekme yazmaz", async () => {
    const a = A.openBrowserPage("https://a.example.com/", { newTab: true })!;
    markPageMounted(a, true);
    state(a, {});
    A.zoomBrowserPage(a, 1);
    expect(siteZoom("https://a.example.com/baska")).toBe(1.1);
    state(a, { url: "https://b.example.com/" });
    expect(tab(a)!.zoom).toBe(1);
    expect(last("browser_set_zoom", a)).toEqual({ pageId: a, factor: 1 });
    state(a, { url: "https://a.example.com/geri" });
    expect(last("browser_set_zoom", a)).toEqual({ pageId: a, factor: 1.1 });
    const g = A.openBrowserTab(a, "https://c.example.com/", { incognito: true })!;
    A.zoomBrowserPage(g, 1);
    expect(siteZoom("https://c.example.com/")).toBe(1);
  });
});

it("ajan şeridi adımlar arasında da durur; Durdur, Devam et'e kadar geçerlidir; ajanın sekmesi işaretlidir", async () => {
  const a = A.openBrowserPage("https://a.example.com", { newTab: true })!;
  await show(a);
  const banner = () => host.querySelector<HTMLElement>("[data-testid='browser-agent-banner']");
  expect(banner()).toBeNull();
  await act(async () => useStore.setState({ browserAgentSession: { pageId: a, action: "click", steps: 3 } }));
  expect(banner()!.textContent).toContain("3. adım");
  expect(host.querySelector(".browser-tab-agent")).toBeTruthy();
  await act(async () => banner()!.querySelector("button")!.click());
  expect(useStore.getState()).toMatchObject({ browserAgentPaused: true, browserAgentSession: null });
  expect(banner()!.querySelector("button")!.textContent).toBe("Devam et");
  await act(async () => banner()!.querySelector("button")!.click());
  expect(banner()).toBeNull();
});
