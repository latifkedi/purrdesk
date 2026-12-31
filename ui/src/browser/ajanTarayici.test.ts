// @vitest-environment jsdom
// Ajanın dahili tarayıcıyı kullanması: doğru sekme, yüklenmeyi bekleme, durdurma, kullanıcının yerinin korunması, sayfa betikleri.
import { readFileSync } from "node:fs";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

const sent: { method: string; params: Record<string, unknown> }[] = [];
vi.mock("../app/connection", () => ({ client: { request: vi.fn(async (method: string, params: Record<string, unknown>) => { sent.push({ method, params }); return {}; }) } }));
const A = await import("../app/actions");
const { markPageMounted } = await import("./bridge");
const { AgentBrowserPill } = await import("./AgentBrowserPill");
const { applyEvent } = await import("../lib/store");
const { paneIdForPage } = await import("../terminal/layout");

const calls: { cmd: string; args: Record<string, unknown> }[] = [];
let answer: Record<string, unknown> = {};
const run = (x: object) => A.executeAgentBrowserRequest({ request_id: `r${Math.random()}`, ...x } as never);
const replies = () => sent.filter((r) => r.method === "browser.agent.reply").map((r) => r.params);
const state = (id: string, x: object) => A.applyBrowserStateEvent({ pageId: id, url: "https://a.example.com/", title: "A", loading: false, canGoBack: false, canGoForward: false, error: null, ...x });
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const open = (url: string) => { const id = A.openBrowserPage(url, { newTab: true })!; markPageMounted(id, true); state(id, { url }); return id; };

beforeEach(() => {
  answer = {};
  calls.length = 0;
  (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = {
    invoke: async (cmd: string, args: Record<string, unknown>) => { calls.push({ cmd, args }); const a = answer[cmd]; return typeof a === "function" ? a(args) : a ?? null; },
  };
  A.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], settings: { [A.BROWSER_AGENT_CONTROL_KEY]: true }, terminalId: null, view: "terminals", kasa: null, browserAgentPaused: false, browserAgentSession: null, browserAgentRequests: [], browserExclusions: { defaults: ["banka.com.tr"], custom: [] } });
  sent.length = 0;
});
afterEach(() => { A.resetBrowserActionState(); delete (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__; });

describe("ajan istekleri", () => {
  it("aynı anda gelen iki istek de yürütülür ve sırayla biter", async () => {
    const id = open("https://a.example.com/");
    const data = ["q1", "q2"].reduce((s, q) => applyEvent(s, "browser.agent.request", { request_id: q, action: "wait" } as never), useStore.getState() as never as Parameters<typeof applyEvent>[0]);
    expect(data.browserAgentRequests.map((r) => r.request_id)).toEqual(["q1", "q2"]);
    const order: string[] = [];
    await Promise.all([run({ action: "wait", page_id: id, wait_ms: 120 }).then(() => order.push("1")), run({ action: "wait", page_id: id, wait_ms: 50 }).then(() => order.push("2"))]);
    expect(order).toEqual(["1", "2"]);
    expect(replies().every((r) => r.ok)).toBe(true);
  });

  it("sırada 20 sn bekleyen çok adımlı istek yine yapılır", async () => {
    const id = open("https://a.example.com/");
    answer.browser_agent_act = "ok:typed";
    const both = [run({ action: "batch", page_id: id, steps: [{ action: "type", ref: "e1", text: "x" }] })];
    const later = Date.now() + 20_000;
    const clock = vi.spyOn(Date, "now").mockImplementation(() => later);
    try { await both[0]; } finally { clock.mockRestore(); }
    expect(String(replies()[0].message)).toContain("1 adımın hepsi yapıldı");
  });

  it("Durdur kalıcıdır: süren adım kesilir, sıradakiler ve yenileri Devam et'e kadar reddedilir", async () => {
    const id = open("https://a.example.com/");
    const both = [run({ action: "wait", page_id: id, wait_ms: 5000 }), run({ action: "click", page_id: id, ref: "e1" })];
    await wait(30);
    A.pauseAgentBrowser();
    await Promise.all(both);
    await run({ action: "snapshot", page_id: id });
    expect(replies().map((r) => r.ok)).toEqual([false, false, false]);
    expect(String(replies()[2].message)).toContain("Devam et");
    expect(calls.some((c) => c.cmd.startsWith("browser_agent_"))).toBe(false);
    A.resumeAgentBrowser();
    answer.browser_agent_snapshot = "URL: https://a.example.com/\nmerhaba";
    await run({ action: "snapshot", page_id: id });
    expect(replies()[3].ok).toBe(true);
  });

  it("arama adresi sorgusuyla açılır (sır ayıklamasını daemon yapar)", async () => {
    const id = open("https://a.example.com/");
    answer.browser_agent_act = "ok:new:quiet";
    await run({ action: "navigate", page_id: id, url: "https://www.example.com/search?q=vite&hl=tr#sonuc" });
    expect(calls.find((c) => c.cmd === "browser_navigate")?.args.url).toBe("https://www.example.com/search?q=vite&hl=tr#sonuc");
  });

  it("tıklama sayfa açarsa yanıt yeni sayfayı anlatır ve açılan sekmeyi söyler", async () => {
    const id = open("https://a.example.com/");
    answer.browser_agent_act = (x: { action: string }) => {
      if (x.action !== "click") return null;
      state(id, { url: "https://a.example.com/yeni", loading: true });
      setTimeout(() => { A.openBrowserTab(id, "https://b.example.com/", { background: true }); state(id, { url: "https://a.example.com/yeni", title: "Yeni sayfa" }); }, 250);
      return "ok:clicked";
    };
    await run({ action: "click", page_id: id, ref: "e1" });
    expect(replies()[0]).toMatchObject({ ok: true, url: "https://a.example.com/yeni", title: "Yeni sayfa" });
    expect(String(replies()[0].message)).toMatch(/sayfa değişti.*yeni sekme: p\d+/);
    expect(useStore.getState().browserAgentSession).toMatchObject({ pageId: id, action: "click", steps: 1 });
  });

  it("terminalde yazan kullanıcı yerinde kalır; ajan kullanıcının baktığı bölmenin etkin sekmesini okur", async () => {
    const other = open("https://ilk.example.com/");
    const id = open("https://a.example.com/");
    const second = A.openBrowserTab(id, "https://b.example.com/")!;
    markPageMounted(second, true);
    state(second, { url: "https://b.example.com/" });
    useStore.setState({ terminalId: "t-terminal" });
    const nav = run({ action: "navigate", page_id: id, url: "https://c.example.com/" });
    await wait(30);
    state(id, { url: "https://c.example.com/" });
    await nav;
    expect(useStore.getState().terminalId).toBe("t-terminal");
    expect(A.activeTabOfPane(useStore.getState().browserPages.find((p) => p.id === id)!).id).toBe(id);
    useStore.setState({ terminalId: paneIdForPage(id) });
    sent.length = 0;
    A.syncOpenBrowserTabs();
    const tabs = sent.at(-1)!.params.tabs as { page_id: string; active: boolean }[];
    expect(tabs.filter((x) => x.active)).toHaveLength(1);
    expect(tabs.find((x) => x.active)!.page_id).toBe(id);
    expect(other).not.toBe(id);
  });

  it("özet: yerel yol geçen sayfa ve hariç tutulan siteye geçen sayfa ajana verilmez", async () => {
    const id = open("https://a.example.com/");
    answer.browser_agent_snapshot = "URL: https://a.example.com/\nKurulum\nC:\\Users\\ali\\x klasörü\nSon satır";
    await run({ action: "snapshot", page_id: id });
    expect(replies()[0]).toMatchObject({ ok: true, snapshot: "URL: https://a.example.com/\nKurulum\n[yerel yol geçen satır gizlendi]\nSon satır" });
    answer.browser_agent_snapshot = "URL: https://a.example.com/\n/a/ozel/gizli.md";
    await run({ action: "snapshot", page_id: id });
    expect(replies()[1].ok).toBe(false);
    expect(JSON.stringify(replies()[1])).not.toContain("gizli.md");
    answer.browser_agent_snapshot = "URL: https://www.banka.com.tr/hesap\nBakiye";
    await run({ action: "snapshot", page_id: id });
    expect(replies()[2].ok).toBe(false);
    expect(JSON.stringify(replies()[2])).not.toContain("Bakiye");
  });

  /** Kabuğun act yanıtlarını taklit eder: sayfa her zaman hazır; `on` verilen eylemi yanıtlar. */
  const shell = (on: (a: { action: string; refId: string; text: string }) => string) => {
    answer.browser_agent_act = (a: { action: string; refId: string; text: string }) => (a.action === "state" ? "ok:same:quiet" : on(a));
    answer.browser_agent_snapshot = "URL: https://a.example.com/\nyeni özet";
  };
  const acts = () => calls.filter((c) => c.cmd === "browser_agent_act" && c.args.action !== "state").map((c) => `${String(c.args.action)}:${String(c.args.refId)}`);

  it("çok adımlı işlem tek yanıtla biter, sonunda özet gelir ve boşuna beklemez", async () => {
    const id = open("https://a.example.com/");
    shell(() => "ok:typed");
    const t0 = performance.now();
    await run({ action: "batch", page_id: id, snapshot: true, steps: [1, 2, 3, 4].map((n) => ({ action: "type", ref: `e${n}`, text: "x" })).concat([{ action: "key", text: "Enter" } as never]) });
    expect(performance.now() - t0).toBeLessThan(400);
    expect(replies()).toHaveLength(1);
    expect(replies()[0]).toMatchObject({ ok: true, snapshot: "URL: https://a.example.com/\nyeni özet" });
    expect(replies()[0].message).toMatch(/^5 adımın hepsi yapıldı/);
    expect(acts()).toEqual(["type:e1", "type:e2", "type:e3", "type:e4", "key:"]);
  });

  it("çok adımlı işlem: hata, sayfa değişimi ve Durdur kalan adımları yaptırmaz", async () => {
    const id = open("https://a.example.com/");
    const steps = [1, 2, 3].map((n) => ({ action: "click", ref: `e${n}` }));
    shell((a) => { if (a.refId === "e2") throw new Error("öğe bulunamadı"); return "ok:clicked"; });
    await run({ action: "batch", page_id: id, steps });
    expect(replies()[0].message).toMatch(/^1\/3 adım yapıldı, 2\. adımda durdu: öğe bulunamadı/);
    shell((a) => { if (a.refId === "e1") state(id, { url: "https://a.example.com/baska" }); return "ok:clicked"; });
    calls.length = 0;
    await run({ action: "batch", page_id: id, steps });
    expect(replies()[1].message).toMatch(/2\. adımda durdu: sayfa değişti/);
    expect(acts()).toEqual(["click:e1"]);
    shell((a) => { if (a.refId === "e1") A.pauseAgentBrowser(); return "ok:clicked"; });
    calls.length = 0;
    await run({ action: "batch", page_id: id, steps });
    expect(replies()[2]).toMatchObject({ ok: false });
    expect(acts()).toEqual(["click:e1"]);
    expect(calls.some((c) => c.cmd === "browser_agent_snapshot")).toBe(false);
  });

  it("soru beklerken sekme kapanır ya da ajan izni kapanırsa soru da biter, sıradaki istek beklemez", async () => {
    for (const end of [(id: string) => void A.closeBrowserPage(id), () => useStore.setState({ settings: {} })]) {
      const id = open("https://a.example.com/");
      shell(() => "ask:pay:Satın al");
      const done = run({ action: "click", page_id: id, ref: "e1" });
      await wait(40);
      expect(useStore.getState().browserAgentAsk).toMatchObject({ pageId: id });
      end(id);
      await done;
      expect(useStore.getState().browserAgentAsk).toBeNull();
      expect(acts()).toEqual(["click:e1"]);
      calls.length = 0;
    }
  });

  it("şifre sorulmadan yazılır; başka siteye gidiyorsa ya da aynı şifre başka sitede kullanıldıysa sorulur", async () => {
    const id = open("https://a.example.com/");
    let to = "", site = "example.com";
    shell((a) => (a.action === "type" ? `pw:${site}:${to}` : a.action === "type~" ? "ok:typed" : "?"));
    await run({ action: "type", page_id: id, ref: "e1", text: "Kedi1234" });
    await run({ action: "type", page_id: id, ref: "e1", text: "Kedi1234" });
    expect(replies().map((r) => [r.ok, r.pending ?? false])).toEqual([[true, false], [true, false]]);
    expect(acts()).toEqual(["type:e1", "type~:e1", "type:e1", "type~:e1"]);
    const ask = async (ok: boolean, about: RegExp) => {
      calls.length = 0; sent.length = 0;
      const done = run({ action: "type", page_id: id, ref: "e1", text: "Kedi1234" });
      await wait(40);
      expect(useStore.getState().browserAgentAsk).toMatchObject({ kind: "password", label: expect.stringMatching(about) });
      A.answerAgentAsk(ok);
      await done;
    };
    to = "toplayici.net";
    await ask(false, /toplayici\.net/);
    expect(acts()).toEqual(["type:e1"]);
    expect(replies().at(-1)).toMatchObject({ ok: false });
    to = ""; site = "sahte.org";
    await ask(true, /example\.com/);
    expect(acts().at(-1)).toBe("type~:e1");
    expect(JSON.stringify(sent)).not.toContain("Kedi1234");
    expect(JSON.stringify(useStore.getState())).not.toContain("Kedi1234");
  });

  it("aynı sayfada yalnız değişen satırlar döner; yeni belgede tamamı", async () => {
    const id = open("https://a.example.com/");
    const head = "URL: https://a.example.com/\n#belge abc\nBaşlık: A\n";
    const rows = Array.from({ length: 30 }, (_, i) => `[ref=e${i + 1}] button "Düğme ${i + 1}"`);
    shell(() => "ok:clicked");
    answer.browser_agent_snapshot = head + rows.join("\n");
    await run({ action: "snapshot", page_id: id });
    expect(replies()[0].snapshot).toBe((head + rows.join("\n")).replace("#belge abc\n", ""));
    answer.browser_agent_snapshot = head + [...rows.slice(1), '[ref=e31] button "Yeni"'].join("\n");
    await run({ action: "click", page_id: id, ref: "e1", snapshot: true });
    const diff = String(replies()[1].snapshot);
    expect(diff).toContain('[ref=e31] button "Yeni"');
    expect(diff).toContain("Listeden çıkanlar: e1");
    expect(diff).not.toContain("Düğme 7");
    await run({ action: "click", page_id: id, ref: "e2", snapshot: true });
    expect(String(replies()[2].snapshot)).toContain("görünen bir değişiklik yok");
    answer.browser_agent_snapshot = (head + rows.join("\n")).replace("abc", "xyz");
    await run({ action: "click", page_id: id, ref: "e2", snapshot: true });
    expect(String(replies()[3].snapshot)).toContain("Düğme 7");
  });

  it("öğe birazdan hazır olacaksa ajana hata dönmez; hazır olmazsa nedeni yine söylenir", async () => {
    const id = open("https://a.example.com/");
    let n = 0;
    shell(() => { if (n++ < 3) throw new Error("hedef öğe görünür değil"); return "ok:clicked"; });
    await run({ action: "click", page_id: id, ref: "e1" });
    expect(replies()[0].ok).toBe(true);
    shell(() => { throw new Error("hedef öğe görünür değil"); });
    await run({ action: "click", page_id: id, ref: "e1" });
    expect(replies()[1]).toMatchObject({ ok: false, message: "hedef öğe görünür değil" });
  });

  it("ödeme, silme ve kart adımı bir kez sorulur: Hayır ve Durdur yaptırmaz, kart izni aynı sayfada hatırlanır", async () => {
    const id = open("https://a.example.com/");
    shell((a) => (a.action.endsWith("!") ? "ok:clicked" : a.action === "type" ? "ask:secret:Kart numarası" : "ask:pay:Satın al"));
    const ask = async (req: object, answerIt: () => void) => {
      const done = run({ page_id: id, ...req });
      await wait(40);
      expect(useStore.getState().browserAgentAsk).toMatchObject({ pageId: id });
      answerIt();
      await done;
      expect(useStore.getState().browserAgentAsk).toBeNull();
    };
    await ask({ action: "click", ref: "e1" }, () => A.answerAgentAsk(false));
    expect(replies().map((r) => [r.ok, r.pending ?? false])).toEqual([[true, true], [false, false]]);
    expect(acts()).toEqual(["click:e1"]);
    await ask({ action: "click", ref: "e1" }, () => A.answerAgentAsk(true));
    expect(acts().at(-1)).toBe("click!:e1");
    await ask({ action: "click", ref: "e1" }, () => A.pauseAgentBrowser());
    expect(acts().at(-1)).toBe("click:e1");
    A.resumeAgentBrowser();
    await ask({ action: "type", ref: "e2", text: "x" }, () => A.answerAgentAsk(true));
    await run({ action: "type", page_id: id, ref: "e3", text: "x" });
    expect(acts().at(-1)).toBe("type!:e3");
    // Soru beklerken düğme başka bir şeye dönüştüyse izin ona geçmez.
    let n = 0;
    shell((a) => (a.action.endsWith("!") ? "ok:clicked" : n++ ? "ask:delete:Hesabı sil" : "ask:pay:Satın al"));
    calls.length = 0;
    await ask({ action: "click", ref: "e1" }, () => A.answerAgentAsk(true));
    expect(acts()).toEqual(["click:e1", "click:e1"]);
    expect(replies().at(-1)).toMatchObject({ ok: false });
  });

  it("Durdur daemon'a da bildirilir, yeniden açılışta geçerlidir; hariç tutulan sekme gezinmeyle değişmez", async () => {
    A.pauseAgentBrowser();
    expect(sent.find((r) => r.method === "browser.agent.stop")!.params.paused).toBe(true);
    expect(localStorage.getItem("masa.ajan_tarayicida_durdu")).toBe("1");
    A.resumeAgentBrowser();
    expect(sent.at(-1)!.params.paused).toBe(false);
    expect(localStorage.getItem("masa.ajan_tarayicida_durdu")).toBeNull();
    const id = open("https://www.banka.com.tr/hesap");
    useStore.setState({ terminalId: paneIdForPage(id) });
    const nav = run({ action: "navigate", url: "https://c.example.com/" });
    await wait(30);
    const all = useStore.getState().browserPages.flatMap((p) => p.tabs?.length ? p.tabs : [p]);
    expect(all.find((x) => x.id === id)!.url).toBe("https://www.banka.com.tr/hesap");
    expect(all.some((x) => x.url === "https://c.example.com/")).toBe(true);
    A.pauseAgentBrowser();
    await nav;
  });
});

it("yerel ve genel sayfa aynı sekmede ayrı ortamda açılır: tür değişince sekme yeniden kurulur", async () => {
  const id = open("https://a.example.com/");
  await A.navigateBrowserPage(id, "http://localhost:5173/");
  expect(calls.map((c) => c.cmd)).toContain("browser_close");
  expect(calls.some((c) => c.cmd === "browser_navigate")).toBe(false);
  expect(useStore.getState().browserPages[0].url).toBe("http://localhost:5173/");
  markPageMounted(id, true);
  state(id, { url: "http://localhost:5173/" });
  // Ajan bu bilgisayardaki sayfada çalışır; kullanıcı localhost'u kendisi hariç tuttuysa çalışmaz.
  useStore.setState({ browserExclusions: { defaults: ["localhost", "banka.com.tr"], custom: [] } });
  answer.browser_agent_snapshot = "URL: http://localhost:5173/\nyerel";
  await run({ action: "snapshot", page_id: id });
  expect(replies().at(-1)).toMatchObject({ ok: true, snapshot: "URL: http://localhost:5173/\nyerel" });
  useStore.setState({ browserExclusions: { defaults: ["localhost"], custom: ["localhost"] } });
  await run({ action: "snapshot", page_id: id });
  expect(replies().at(-1)).toMatchObject({ ok: false });
});

it("sayfa ekranda değilken: üst çubuk ajanı gösterir ve durdurur; ekran görüntüsü boşuna beklemez", async () => {
  const id = open("https://a.example.com/");
  useStore.setState({ view: "home", browserAgentSession: { pageId: id, action: "click", steps: 1 } });
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  await act(async () => root.render(createElement(AgentBrowserPill)));
  const pill = () => host.querySelector("[data-testid='agent-browser-pill']");
  expect(pill()!.textContent).toBe("Ajan tarayıcıda");
  await run({ action: "screenshot", page_id: id });
  expect(replies()[0].ok).toBe(false);
  expect(calls.some((c) => c.cmd === "browser_agent_screenshot")).toBe(false);
  await act(async () => pill()!.querySelectorAll("button")[1].click());
  expect(useStore.getState().browserAgentPaused).toBe(true);
  expect(pill()!.textContent).toBe("Tarayıcıda durduruldu");
  await act(async () => pill()!.querySelectorAll("button")[1].click());
  expect(pill()).toBeNull();
  await act(async () => useStore.setState({ browserAgentSession: { pageId: id, action: "click", steps: 1 } }));
  await act(async () => pill()!.querySelectorAll("button")[0].click());
  expect(useStore.getState().view).toBe("terminals");
  expect(pill()).toBeNull();
  act(() => root.unmount());
  host.remove();
});

describe("sayfa betikleri (kabuktaki gerçek betik)", () => {
  const rust = readFileSync("../shell/src-tauri/src/browser.rs", "utf8");
  const snapshotJs = /AGENT_SNAPSHOT_JS: &str = r##"([\s\S]*?)"##;/.exec(rust)![1];
  const actTemplate = /Ok\(format!\(\s*r#"([\s\S]*?)"#\s*\)\)/.exec(rust.slice(rust.indexOf("fn build_agent_act_js")))![1];
  const doAct = (a: { action: string; ref?: number; text?: string; submit?: boolean; sure?: boolean; known?: boolean }) => (0, eval)(actTemplate
    .replaceAll("{{", "\u0001").replaceAll("}}", "\u0002")
    .replace("{act_j}", JSON.stringify(a.action)).replaceAll("{text_j}", JSON.stringify(a.text ?? ""))
    .replaceAll("{ref_idx}", String(a.ref ?? 0)).replaceAll("{dy}", "0").replaceAll("{submit}", String(a.submit ?? false)).replaceAll("{sure}", String(a.sure ?? false)).replaceAll("{known}", String(a.known ?? a.sure ?? false))
    .replaceAll("\u0001", "{").replaceAll("\u0002", "}")) as string;
  const snap = () => (0, eval)(snapshotJs) as string;

  beforeEach(() => {
    Object.defineProperty(HTMLElement.prototype, "innerText", { configurable: true, get(this: HTMLElement) { return this.textContent ?? ""; } });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 10, 100, 20));
    HTMLElement.prototype.scrollIntoView = () => undefined;
    HTMLFormElement.prototype.requestSubmit = function () { this.dispatchEvent(new Event("submit", { cancelable: true })); };
    (window as unknown as { CSS: object }).CSS ??= { escape: (x: string) => x };
    delete (window as unknown as Record<string, unknown>).__masaUser;
  });
  afterEach(() => { vi.restoreAllMocks(); document.body.innerHTML = ""; });

  const names = () => snap().split("\n").filter((l) => l.startsWith("[ref=")).map((l) => l.replace(/^\[ref=e\d+\] /, ""));

  it("aynı sitenin çerçevesindeki ve web bileşenindeki öğeler okunur, tıklanır, yazılır; başka sitenin çerçevesi söylenir", () => {
    document.body.innerHTML = '<h1>Dış</h1><iframe id="a"></iframe><iframe id="b"></iframe><x-kart></x-kart>';
    Object.defineProperty(document.getElementById("b"), "contentDocument", { get: () => null });
    const frame = document.getElementById("a") as HTMLIFrameElement;
    const win = frame.contentWindow as unknown as { HTMLElement: typeof HTMLElement };
    Object.defineProperty(win.HTMLElement.prototype, "innerText", { configurable: true, get(this: HTMLElement) { return this.textContent ?? ""; } });
    win.HTMLElement.prototype.getBoundingClientRect = () => new DOMRect(10, 10, 100, 20);
    win.HTMLElement.prototype.scrollIntoView = () => undefined;
    const inner = frame.contentDocument!;
    inner.body.innerHTML = "<p>Notlar burada</p><button>Notları göster</button><input aria-label='Öğrenci no'><button>Kaydı sil</button>";
    const shadow = document.querySelector("x-kart")!.attachShadow({ mode: "open" });
    shadow.innerHTML = "<p>Bileşenin yazısı</p><button>Bileşen düğmesi</button>";
    let clicks = 0;
    inner.querySelector("button")!.addEventListener("click", () => { clicks += 1; });
    shadow.querySelector("button")!.addEventListener("click", () => { clicks += 10; });
    const text = snap();
    expect(text).toContain("Notlar burada");
    expect(text).toContain("Bileşenin yazısı");
    expect(text).toContain("başka siteden 1 çerçeve var");
    const no = (label: string) => Number(new RegExp(`\\[ref=e(\\d+)\\][^\\n]*"${label}"`).exec(text)![1]);
    expect(doAct({ action: "click", ref: no("Notları göster") })).toBe("ok:clicked");
    expect(doAct({ action: "click", ref: no("Bileşen düğmesi") })).toBe("ok:clicked");
    expect(clicks).toBe(11);
    expect(doAct({ action: "type", ref: no("Öğrenci no"), text: "123" })).toBe("ok:typed");
    // Çerçevedeki öğenin yeri üst sayfaya göre verilir: çerçeve (10,10) + öğenin ortası (60,20).
    let over = 0;
    inner.querySelector("button")!.addEventListener("mouseenter", () => { over += 1; });
    expect(doAct({ action: "hover", ref: no("Notları göster") })).toBe("ok:hover:70,30");
    expect(over).toBe(1);
    expect(inner.querySelector("input")!.value).toBe("123");
    expect(doAct({ action: "click", ref: no("Kaydı sil") })).toMatch(/^ask:delete:/);
    expect(doAct({ action: "find", text: "notlar burada" })).toBe("ok:found");
    // Çerçeve başka sayfaya geçerken durulmuş sayılmaz; eski öğeye tıklanmaz.
    doAct({ action: "mark" });
    frame.contentWindow!.dispatchEvent(new Event("beforeunload"));
    expect(doAct({ action: "state" })).toBe("ok:same:loading");
    frame.remove();
    expect(doAct({ action: "click", ref: no("Notları göster") })).toBe("err:ref_not_found");
  });

  it("yazısı düğmenin değerinde, resminde ya da simgesinde olan öğenin adı boş gelmez", () => {
    document.body.innerHTML = `<input type="submit" value="Giriş"><input type="button" value="7"><button><img alt="Klavye"></button>
      <button><svg><title>Yenile</title></svg></button><button><i class="fa fa-trash"></i></button><button id="ara-btn"></button>
      <span id="ad">Dil seçimi</span><button aria-labelledby="ad"></button><label>Beni hatırla <input type="checkbox"></label>`;
    expect(names()).toEqual(['submit "Giriş"', 'button "7"', 'button "Klavye"', 'button "Yenile"', 'button "simge: trash"', 'button "simge: ara-btn"',
      'button "Dil seçimi"', 'checkbox "Beni hatırla" [işaretsiz]']);
  });

  it("eski tip sayfa: tablo formunun kutuları soldaki hücreden ad alır; onclick'li ve imleci el olan öğe düğme sayılır", () => {
    document.body.innerHTML = `<table><tr><td>Öğrenci No:</td><td><input name="txt1"></td></tr><tr><td>Dönem</td><td><select name="ddl"><option>Güz</option><option>Bahar</option></select></td></tr></table>
      <label>Şube <select name="s"><option>A</option></select></label>Ad <input name="ad"><a onclick="x()">Not listesi</a>
      <div style="cursor:pointer"><span>Kart aç</span></div><div style="cursor:pointer"><button>Gerçek düğme</button></div><div>Düz yazı</div>`;
    const list = names();
    expect(list).toContain('text "Öğrenci No:"');
    expect(list).toContain('select "Dönem" [seçili: Güz] [seçenekler: Güz | Bahar]');
    expect(list).toContain('select "Şube" [seçili: A] [seçenekler: A]');
    expect(list).toContain('text "Ad"');
    expect(list).toContain('link "Not listesi"');
    expect(list).toContain('button "Kart aç"');
    expect(list.filter((x) => x.includes("Gerçek düğme"))).toEqual(['button "Gerçek düğme"']);
    expect(list).toHaveLength(7);
    document.body.innerHTML = `<div role="combobox" tabindex="0" aria-label="Şehir" aria-expanded="false">Bursa</div><button role="combobox" aria-expanded="false">Seç</button>`;
    expect(names()).toEqual(['combobox "Şehir" [seçili: Bursa] [kapalı]', 'combobox "Seç" [kapalı]']);
  });

  it("süslü onay kutusu (gizli kutu, görünen etiket) listelenir ve tıklanır; tarih ve sayı kutusunun biçimine çevrilir", () => {
    document.body.innerHTML = `<input type="checkbox" id="k" style="opacity:0"><label for="k">Kuralları okudum</label><input type="checkbox" style="opacity:0">
      <input type="date" aria-label="Tarih"><input type="number" aria-label="Not"><input type="time" aria-label="Saat">`;
    expect(names()[0]).toBe('checkbox "Kuralları okudum" [işaretsiz]');
    expect(names()).toHaveLength(4);
    expect(doAct({ action: "click", ref: 1 })).toBe("ok:clicked");
    expect(names()[0]).toBe('checkbox "Kuralları okudum" [işaretli]');
    const value = (label: string) => document.querySelector<HTMLInputElement>(`[aria-label="${label}"]`)!.value;
    expect(doAct({ action: "type", ref: 2, text: "5.1.2027" })).toBe("ok:typed");
    expect(value("Tarih")).toBe("2027-01-05");
    expect(doAct({ action: "type", ref: 3, text: "12,5" })).toBe("ok:typed");
    expect(value("Not")).toBe("12.5");
    expect(doAct({ action: "type", ref: 4, text: "9.30" })).toBe("ok:typed");
    expect(value("Saat")).toBe("09:30");
    expect(doAct({ action: "type", ref: 2, text: "yarın" })).toBe("err:bad_value");
  });

  it("tıklamayla çıkan onay kutusu sayfayı dondurmaz: silme sorulur, sıradan soru onaylanır, metni özete yazılır", () => {
    document.body.innerHTML = `<button>Kaldır</button><button>Kaydet</button><button>Bilgi</button>`;
    const [remove, save, info] = document.querySelectorAll("button");
    const got: string[] = [];
    const real = window.confirm;
    remove.addEventListener("click", () => { got.push(`kaldir:${window.confirm("Bu kaydı silmek istediğinize emin misiniz?")}`); });
    save.addEventListener("click", () => { got.push(`kaydet:${window.confirm("Değişiklikler kaydedilsin mi?")}`); });
    info.addEventListener("click", () => { window.alert("Kayıt  bulunamadı"); });
    snap();
    expect(doAct({ action: "click", ref: 1 })).toBe("ask:delete:Bu kaydı silmek istediğinize emin misiniz?");
    expect(doAct({ action: "click", ref: 1, sure: true })).toBe("ok:clicked:said");
    expect(doAct({ action: "click", ref: 2 })).toBe("ok:clicked:said");
    expect(got).toEqual(["kaldir:false", "kaldir:true", "kaydet:true"]);
    expect(doAct({ action: "click", ref: 3 })).toBe("ok:clicked:said");
    expect(window.confirm).toBe(real);
    expect(snap()).toContain("Sayfa bir kutuda şunu dedi: Kayıt bulunamadı");
    expect(snap()).not.toContain("Sayfa bir kutuda");
  });

  it("ödeme ve silme simgeli düğmede, başka dilde ve onay penceresinde de sorulur; sıradan düğmede sorulmaz", () => {
    const first = (html: string) => { document.body.innerHTML = html; snap(); return doAct({ action: "click", ref: 1 }).split(":").slice(0, 2).join(":"); };
    for (const html of [`<button><i class="fa fa-trash"></i></button>`, `<button><svg><use href="#icon-delete"></use></svg></button>`, `<button>Löschen</button>`,
      `<button>Удалить</button>`, `<button>削除する</button>`, `<div role="dialog"><button>Evet</button><p>Hesap kalıcı olarak silinecek. Emin misin?</p></div>`]) expect(first(html), html).toBe("ask:delete");
    for (const html of [`<button>Jetzt kaufen</button>`, `<button>Pagar</button>`, `<button>立即支付</button>`, `<button><img alt="" class="icon-pay"></button>`,
      `<div role="dialog"><button>Confirm</button><p>Place your order: 49 USD</p></div>`]) expect(first(html), html).toBe("ask:pay");
    for (const html of [`<button>Devam</button>`, `<button>Kaydet</button>`, `<button><i class="fa fa-search"></i></button>`, `<button>Payload</button>`, `<button>Silver tema</button>`,
      `<button>Ansichten</button>`, `<div role="dialog"><button>Evet</button><p>Bildirimleri açmak ister misin?</p></div>`]) expect(first(html), html).toBe("ok:clicked");
    // Kart kutusu olan formu gönderen düğme her dilde ödemedir; kart kutusu olmayan aynı düğme sorulmaz.
    expect(first(`<form><button>Weiter</button><label>Kartennummer <input></label></form>`)).toBe("ask:pay");
    expect(first(`<form><button>Suivant</button><label>Nom <input></label><label>Kart no (öğrenci) <input></label></form>`)).toBe("ok:clicked");
    document.body.innerHTML = `<label>Kartennummer <input id="k"></label>`;
    snap();
    expect(doAct({ action: "type", ref: 1, text: "4" })).toMatch(/^ask:secret/);
  });

  it("sayfanın bütün metnini, alanların durumunu ve seçenekleri verir; alan içeriğini ve şifreyi vermez", () => {
    document.body.innerHTML = `<h1>Başlık</h1><main><p>${"uzun metin ".repeat(60)}SON</p></main>
      <input name="eposta" value="ali@example.com"><input type="password" value="gizli123"><input type="checkbox" checked aria-label="Hatırla">
      <select name="sehir"><option>İzmir</option><option selected>Ankara</option></select>`;
    const out = snap();
    expect(out).toContain("SON");
    expect(out).toContain('text "eposta"');
    expect(out).toContain('"Hatırla" [işaretli]');
    expect(out).toContain("[seçili: Ankara] [seçenekler: İzmir | Ankara]");
    expect(out).not.toContain("ali@example.com");
    expect(out).not.toContain("gizli123");
  });

  it("yazar ve Enter'la gönderir, listeden seçer, devre dışı ve şifre alanına dokunmaz", () => {
    document.body.innerHTML = `<form><input name="q"></form><select><option value="35">İzmir</option><option value="06">Ankara</option></select>
      <button disabled>Sil</button><input type="password"><button>Tamam</button>`;
    let submitted = 0, down = 0;
    document.querySelector("form")!.addEventListener("submit", (e) => { e.preventDefault(); submitted += 1; });
    document.querySelectorAll("button")[1].addEventListener("mousedown", () => { down += 1; });
    snap();
    expect(doAct({ action: "type", ref: 1, text: "vite" })).toBe("ok:typed");
    expect(submitted).toBe(0);
    expect(doAct({ action: "type", ref: 1, text: "vite", submit: true })).toBe("ok:submitted");
    expect(submitted).toBe(1);
    expect(doAct({ action: "type", ref: 2, text: "ankara" })).toBe("ok:selected");
    expect(document.querySelector("select")!.value).toBe("06");
    expect(doAct({ action: "type", ref: 2, text: "izmir" })).toBe("ok:selected");
    expect(document.querySelector("select")!.value).toBe("35");
    expect(doAct({ action: "type", ref: 2, text: "Mars" })).toBe("err:no_option");
    expect(doAct({ action: "click", ref: 3 })).toBe("err:disabled");
    expect(doAct({ action: "type", ref: 4, text: "x" })).toBe("pw:localhost:"); // yazılmadı: önce gideceği yer denetlenir
    expect(document.querySelector<HTMLInputElement>("[type=password]")!.value).toBe("");
    expect(doAct({ action: "type", ref: 4, text: "x", known: true })).toBe("ok:typed");
    expect(doAct({ action: "click", ref: 5 })).toBe("ok:clicked");
    expect(down).toBe(1);
  });

  it("şifre kutusu: kart kodu sorulur, başka siteye gönderen form söylenir, 'şifreyi göster' içeriği özete çıkarmaz", () => {
    document.body.innerHTML = `<form action="https://toplayici.net/al"><input type="password" name="sifre"></form>
      <form action="/giris"><input type="password" name="p2"></form><input type="password" name="cvv">`;
    snap();
    expect(doAct({ action: "type", ref: 1, text: "x" })).toBe("pw:localhost:toplayici.net");
    expect(doAct({ action: "type", ref: 2, text: "x" })).toBe("pw:localhost:");
    expect(doAct({ action: "type", ref: 3, text: "x", known: true })).toMatch(/^ask:secret:/); // ~ kart kapısını açmaz
    expect(doAct({ action: "type", ref: 2, text: "Kedi1234", known: true })).toBe("ok:typed");
    document.querySelectorAll("input")[1].type = "text";
    const text = snap();
    expect(text).not.toContain("Kedi1234");
    expect(text).toMatch(/\[ref=e2\] password "•••" \[dolu\]/);
  });

  it("şifrenin gideceği yer: gönderme düğmesinin kendi adresi de sayılır; herkese açık barındırmada komşu alt alan başka sitedir", () => {
    document.body.innerHTML = `<form action="/giris"><input type="password"><button formaction="https://baska.org/al">Giriş</button></form>
      <form action="https://biri.github.io/x"><input type="password"></form><form action="https://a.b.example.com/x"><input type="password"></form>`;
    snap();
    expect(doAct({ action: "type", ref: 1, text: "x" })).toBe("pw:localhost:baska.org");
    const site = (host: string) => (0, eval)(`(${/const siteOf = (\(h\) => .*);\r?\n/.exec(actTemplate)![1].replaceAll("{{", "{").replaceAll("}}", "}")})`)(host) as string;
    expect([site("biri.github.io"), site("giris.okul.edu.tr"), site("a.b.example.com"), site("github.io")]).toEqual(["biri.github.io", "okul.edu.tr", "example.com", "github.io"]);
  });

  it("telefona gelen güvenlik kodu sorulmaz, kart formundaki sorulur; geçmiş bağlantıları ödeme sayılmaz", () => {
    document.body.innerHTML = `<form><input aria-label="Güvenlik kodu"></form><form><input aria-label="Kart numarası"><input aria-label="Güvenlik kodu"></form>
      <a href="#a">Satın alma geçmişi</a><a href="#b">Hemen alışverişe başla</a><a href="#c">Purchase history</a><button>Satın al</button><button>Hemen al</button>`;
    snap();
    expect(doAct({ action: "type", ref: 1, text: "123456" })).toBe("ok:typed");
    expect(doAct({ action: "type", ref: 3, text: "123" })).toMatch(/^ask:secret:/);
    for (const ref of [4, 5, 6]) expect(doAct({ action: "click", ref })).toBe("ok:clicked");
    for (const ref of [7, 8]) expect(doAct({ action: "click", ref })).toMatch(/^ask:pay:/);
  });

  it("tek harflik kutulara bölünmüş kod kutulara dağıtılır; yazarken tuş olayları da gelir", () => {
    document.body.innerHTML = `<form>${'<input maxlength="1">'.repeat(6)}</form><input id="ara">`;
    const boxes = Array.from(document.querySelectorAll<HTMLInputElement>("form input"));
    // Site her harften sonra kendisi de ilerler
    boxes.forEach((b, i) => b.addEventListener("input", () => boxes[i + 1]?.focus()));
    snap();
    expect(doAct({ action: "type", ref: 1, text: "123 456" })).toBe("ok:typed");
    expect(boxes.map((b) => b.value).join("")).toBe("123456");
    expect(doAct({ action: "type", ref: 3, text: "12345" })).toBe("err:bad_value");
    const heard: string[] = [];
    const ara = document.querySelector<HTMLInputElement>("#ara")!;
    for (const k of ["keydown", "input", "keyup"]) ara.addEventListener(k, (e) => heard.push(`${k}:${ara.value}:${(e as KeyboardEvent).key ?? ""}`));
    doAct({ action: "type", ref: 7, text: "ist" });
    expect(heard).toEqual(["keydown::t", "input:ist:", "keyup:ist:t"]);
  });

  it("pencere önde değilken odak olayları yine gelir: alandan çıkınca denetlenen form çalışır", () => {
    document.body.innerHTML = `<input id="ad"><input id="soyad"><button>Devam et</button>`;
    const heard: string[] = [];
    for (const k of ["focusin", "focusout"]) document.body.addEventListener(k, (e) => heard.push(`${k}:${(e.target as HTMLElement).id || "düğme"}`));
    // Chromium öndeki pencerede olayı kendisi yollar, arkadakinde hiç yollamaz
    const real = HTMLElement.prototype.focus;
    let front = false;
    vi.spyOn(document, "hasFocus").mockImplementation(() => front);
    vi.spyOn(HTMLElement.prototype, "focus").mockImplementation(function (this: HTMLElement) {
      const mute = (e: Event) => { if (e.isTrusted !== false || !front) e.stopImmediatePropagation(); };
      if (!front) for (const k of ["focus", "blur", "focusin", "focusout"]) window.addEventListener(k, mute, true);
      real.call(this);
      for (const k of ["focus", "blur", "focusin", "focusout"]) window.removeEventListener(k, mute, true);
    });
    snap();
    doAct({ action: "type", ref: 1, text: "a" });
    doAct({ action: "type", ref: 2, text: "b" });
    doAct({ action: "click", ref: 3 });
    expect(heard).toEqual(["focusin:ad", "focusout:ad", "focusin:soyad", "focusout:soyad", "focusin:düğme"]);
    front = true;
    heard.length = 0;
    doAct({ action: "type", ref: 1, text: "c" });
    expect(heard).toEqual(["focusout:düğme", "focusin:ad"]); // çift gelmez
  });

  it("öğe numarası sayfa durdukça değişmez; kalkan öğenin numarası başkasına verilmez", () => {
    document.body.innerHTML = "<button>Bir</button><button>İki</button>";
    expect(names()).toHaveLength(2);
    document.body.insertAdjacentHTML("afterbegin", "<button>Sıfır</button>");
    expect(snap()).toMatch(/\[ref=e3\] button "Sıfır"\n\[ref=e1\] button "Bir"\n\[ref=e2\] button "İki"/);
    document.querySelectorAll("button")[1].remove();
    document.body.insertAdjacentHTML("beforeend", "<button>Dört</button>");
    expect(snap()).toContain('[ref=e4] button "Dört"');
    expect(doAct({ action: "click", ref: 1 })).toBe("err:ref_not_found");
    expect(doAct({ action: "click", ref: 2 })).toBe("ok:clicked");
  });

  it("tıklamanın başlattığı istek bitmeden sayfa durgun sayılmaz; bağlantıda gezinme kısa süre beklenir, sayaç sonra sökülür", async () => {
    document.body.innerHTML = '<button>Yükle</button><a href="/baska">Git</a>';
    let finish: () => void = () => undefined;
    delete (window as unknown as Record<string, unknown>).__masaMut; // önceki sınamanın çerçevesi gezinmişti
    const real = vi.fn(() => new Promise<Response>((r) => { finish = () => r({} as Response); }));
    window.fetch = real as unknown as typeof fetch;
    document.querySelector("button")!.addEventListener("click", () => void window.fetch("/veri"));
    snap();
    expect(doAct({ action: "click", ref: 1 })).toBe("ok:clicked");
    await wait(120);
    expect(doAct({ action: "state" })).toBe("ok:same:net");
    finish();
    await wait(120);
    expect(doAct({ action: "state" })).toBe("ok:same:quiet");
    expect(window.fetch).toBe(real);
    document.querySelector("a")!.addEventListener("click", (e) => e.preventDefault());
    doAct({ action: "click", ref: 2 });
    await wait(120);
    expect(doAct({ action: "state" })).toBe("ok:same:wait");
    await wait(160);
    expect(doAct({ action: "state" })).toBe("ok:same:quiet");
  });

  it("kullanıcı sayfada yazarken ajan odağı başka alana almaz", () => {
    document.body.innerHTML = `<textarea></textarea><button>Gönder</button>`;
    snap();
    const box = document.querySelector("textarea")!;
    box.focus();
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    (window as unknown as { __masaUser: { t: number } }).__masaUser.t = Date.now();
    expect(doAct({ action: "click", ref: 2 })).toBe("err:user_busy");
    expect(document.activeElement).toBe(box);
    (window as unknown as { __masaUser: { t: number } }).__masaUser.t = Date.now() - 5000;
    expect(doAct({ action: "click", ref: 2 })).toBe("ok:clicked");
  });
});
