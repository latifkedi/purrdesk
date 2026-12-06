// P48/P49 birim ve güvenlik testleri (G3, G4, G8, G9, G10, G11, kayıtsız sekme sıfır kayıt, web fallback iframe yok).
import { readdirSync, readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isSafeHttpUrl } from "../lib/daemon";
import { useStore } from "../lib/store";
import {
  containsForbiddenLocalPath, isAuthPath, isHostExcluded, matchesExclusionPattern, normalizeAddressInput,
  normalizeExclusionPatternInput, sanitizeSharedText, stripQueryFragment,
} from "./url";
import { BROWSER_TEXT_MAX, MAX_BROWSER_TABS } from "./ipc";
import { tarayiciDugme, tarayiciNeden, tarayiciText, WEBVIEW2_INDIRME_URL } from "../metin/tarayici";

const sentRequests: Array<{ method: string; params: Record<string, unknown> }> = [];
let nextVisitId = 1;

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      sentRequests.push({ method, params });
      if (method === "browser.visit.record") {
        if (params.incognito) {
          return Promise.resolve({ recorded: false, visit: null, reason: "incognito" });
        }
        return Promise.resolve({
          recorded: true,
          reason: "ok",
          visit: {
            id: nextVisitId++,
            url: String(params.url ?? ""),
            host: "example.com",
            title: String(params.title ?? ""),
            visited_at: Date.now(),
            duration_ms: 0,
          },
        });
      }
      if (method === "browser.exclusions.get") {
        return Promise.resolve({ defaults: ["turkiye.gov.tr", "enabiz.gov.tr", "*bank*"], custom: [] });
      }
      return Promise.resolve({});
    }),
  },
}));

const {
  abortAgentBrowserAction, activeTabOfPane, applyBrowserCrashedEvent, applyBrowserStateEvent,
  BROWSER_AGENT_CONTROL_KEY, closeBrowserPage, closePane, executeAgentBrowserRequest, navigateBrowserPage,
  openBrowserPage, openBrowserTab, paneTabs, resetBrowserActionState, selectBrowserTab, toggleBrowserShare,
} = await import("../app/actions");
const bridge = await import("./bridge");
const { BrowserPane } = await import("./BrowserPane");

beforeEach(() => {
  sentRequests.length = 0;
  nextVisitId = 1;
  resetBrowserActionState();
  useStore.setState({
    terminals: [],
    browserPages: [],
    browserHistoryOpen: false,
    browserExclusions: { defaults: ["turkiye.gov.tr", "enabiz.gov.tr", "*bank*"], custom: [] },
    browserDomOverlay: false,
    settings: {},
    terminalId: null,
    notice: "",
    view: "terminals",
  });
});

afterEach(() => {
  delete (globalThis as { window?: unknown }).window;
});

describe("G3/G4/G11 URL ve yerel yol güvenliği", () => {
  it("isSafeHttpUrl loopback, özel ağ, tauri.localhost, daemon portu ve sayısal IP'leri reddeder", () => {
    const blocked = [
      "http://localhost/x",
      "http://localhost:8770/health",
      "http://tauri.localhost/",
      "https://sub.tauri.localhost/app",
      "http://yazici.local/",
      "http://127.0.0.1:8770/health",
      "http://127.12.34.56/",
      "http://0.0.0.0/",
      "http://10.0.0.1/",
      "http://172.16.0.1/",
      "http://172.31.255.254/",
      "http://192.168.1.1/",
      "http://169.254.169.254/latest/meta-data/",
      "http://100.64.0.1/",
      "http://[::1]:8770/",
      "http://[::]/",
      "http://[fc00::1]/",
      "http://[fd12:3456::1]/",
      "http://[fe80::1]/",
      "http://[::ffff:127.0.0.1]/",
      "http://[::ffff:192.168.1.1]/",
      "http://2130706433/",
      "http://0x7f000001/",
      "http://example.com:8770/csrf",
      "javascript:alert(1)",
      "file:///C:/Windows/win.ini",
      "data:text/html,<h1>x</h1>",
      "blob:https://example.com/1",
      "tauri://localhost",
      "ms-settings:about",
      "edge://settings",
      "chrome://flags",
      "about:blank",
      "https://user:pass@example.com/",
    ];
    for (const u of blocked) {
      expect(isSafeHttpUrl(u), u).toBe(false);
    }

    const allowed = [
      "https://docs.rs/tauri",
      "http://example.com/haber?id=1#top",
      "https://172.15.0.1/",
      "https://172.32.0.1/",
      "https://8.8.8.8/",
    ];
    for (const u of allowed) {
      expect(isSafeHttpUrl(u), u).toBe(true);
    }
  });

  it("normalizeAddressInput şemasız alan adına https:// ekler ama yasaklı şemalara asla eklemez", () => {
    expect(normalizeAddressInput("docs.rs/tauri")).toEqual({ ok: true, url: "https://docs.rs/tauri" });
    expect(normalizeAddressInput("javascript:alert(1)").ok).toBe(false);
    expect(normalizeAddressInput("file:///C:/Users/kullanici").ok).toBe(false);
    expect(normalizeAddressInput("ms-settings:about").ok).toBe(false);
    expect(normalizeAddressInput("http://127.0.0.1:8770/health").ok).toBe(false);
    expect(normalizeAddressInput("https://example.com/ozel/gizli.md").ok).toBe(false);
    expect(normalizeAddressInput("https://example.com/.depolar/repo").ok).toBe(false);
  });

  it("containsForbiddenLocalPath yerel yol ve E4 dizinlerini yakalar (G11)", () => {
    expect(containsForbiddenLocalPath("file:///C:/a")).toBe(true);
    expect(containsForbiddenLocalPath("C:\\Users\\kullanici")).toBe(true);
    expect(containsForbiddenLocalPath("\\\\1.2.3.4\\paylasim")).toBe(true);
    expect(containsForbiddenLocalPath("https://ornek.com/ozel/not.md")).toBe(true);
    expect(containsForbiddenLocalPath("https://ornek.com/özel/not.md")).toBe(true);
    expect(containsForbiddenLocalPath("https://ornek.com/.depolar/x")).toBe(true);
    expect(containsForbiddenLocalPath("https://ornek.com/genel/not.md")).toBe(false);
  });
});

describe("G8/G9/G10 URL temizleme, hariç tutma ve metin zırhı", () => {
  it("stripQueryFragment ?query ve #fragment bölümlerini tamamen soyar", () => {
    expect(stripQueryFragment("https://example.com/sayfa?code=S1&token=S2#access_token=S3")).toBe(
      "https://example.com/sayfa",
    );
  });

  it("isAuthPath kimlik doğrulama yollarını yakalar", () => {
    expect(isAuthPath("https://app.example.com/oauth/callback")).toBe(true);
    expect(isAuthPath("https://app.example.com/login")).toBe(true);
    expect(isAuthPath("https://app.example.com/reset-password/abc")).toBe(true);
    expect(isAuthPath("https://app.example.com/docs/getting-started")).toBe(false);
  });

  it("matchesExclusionPattern ve isHostExcluded IDNA/Punycode, büyük harf, etiket sınırı ve ham IP kurallarını uygular", () => {
    const ex = { defaults: ["turkiye.gov.tr", "enabiz.gov.tr", "*bank*", "türkiye.gov.tr"], custom: ["*.gizli.org"] };
    expect(isHostExcluded("https://GIRIS.TURKIYE.GOV.TR.:443/a", ex)).toBe(true);
    expect(isHostExcluded("https://xn--trkiye-3ya.gov.tr/", ex)).toBe(true);
    expect(isHostExcluded("https://sub.garantibank.com.tr/", ex)).toBe(true);
    expect(isHostExcluded("https://a.gizli.org/x", ex)).toBe(true);
    expect(isHostExcluded("https://8.8.8.8/", ex)).toBe(true); // ham IP hariç tutulur
    // Tam etiket sınırı: yanlış pozitif yok
    expect(matchesExclusionPattern("not-turkiye.gov.tr", "turkiye.gov.tr")).toBe(false);
    expect(isHostExcluded("https://not-turkiye.gov.tr/", ex)).toBe(false);
    expect(isHostExcluded("https://docs.rs/tauri", ex)).toBe(false);
  });

  it("sanitizeSharedText BiDi/zero-width karakterleri temizler ve 12.288 karakterle keser", () => {
    const dirty = "mer\u200bhaba \u202edünya\ufeff";
    expect(sanitizeSharedText(dirty)).toBe("merhaba dünya");
    expect(sanitizeSharedText("a".repeat(BROWSER_TEXT_MAX + 500))).toHaveLength(BROWSER_TEXT_MAX);
  });

  it("normalizeExclusionPatternInput geçerli alan adlarını normalize eder", () => {
    expect(normalizeExclusionPatternInput("https://ORNEK.COM/yol")).toBe("ornek.com");
    expect(normalizeExclusionPatternInput("*.Ornek.Com")).toBe("*.ornek.com");
    expect(normalizeExclusionPatternInput("gecersiz")).toBeNull();
  });
});

describe("Kayıtsız sekme sıfır kayıt, paylaşım origin sıfırlama ve çökme izolasyonu", () => {
  it("kayıtsız sekmede açma, gezinme, paylaşım denemesi ve kapatma daemon'a 0 istek atar", async () => {
    const id = openBrowserPage("https://ornek.com/kanari-8842", { incognito: true, newTab: true });
    expect(id).toBeTruthy();
    await navigateBrowserPage(id!, "https://ornek.com/kanari-9999");
    const shareRes = await toggleBrowserShare(id!);
    expect(shareRes.ok).toBe(false);
    await closeBrowserPage(id!);

    const forbidden = sentRequests.filter((r) =>
      r.method === "browser.visit.record"
      || r.method === "browser.page.share"
      || r.method === "settings.set",
    );
    expect(forbidden).toEqual([]);
  });

  it("normal sekme sorgusuz kayıt atar; sayfa değişince kapatma ayarı açıkken origin değişiminde kapanır", async () => {
    useStore.setState({ settings: { browser_share_auto_off_on_nav: true } });
    const id = openBrowserPage("https://docs.example.com/guide?token=GIZLI#hash", { newTab: true });
    expect(id).toBeTruthy();
    await Promise.resolve();
    await Promise.resolve();

    const visitCall = sentRequests.find((r) => r.method === "browser.visit.record");
    expect(visitCall).toBeDefined();
    expect(visitCall?.params.url).toBe("https://docs.example.com/guide");
    expect(JSON.stringify(visitCall)).not.toContain("GIZLI");
    expect(useStore.getState().browserPages[0].shared).toBe(true);

    // Farklı origin'e gidilince paylaşım anında kapanır ve daemon'a shared: false gider
    await navigateBrowserPage(id!, "https://evil.example.org/page");
    expect(useStore.getState().browserPages[0].shared).toBe(false);
    const unshareCall = sentRequests.filter((r) => r.method === "browser.page.share").at(-1);
    expect(unshareCall?.params).toMatchObject({ page_id: id, shared: false });
  });

  it("varsayılan ayarlarla güvenli sayfalarda Ajanla paylaş otomatik açık kalır; kasada kayıt/şifre alanı/hariç tutulanlarda otomatik kapanır", async () => {
    const id = openBrowserPage("", { newTab: true, useHomepage: true });
    expect(id).toBeTruthy();
    expect(useStore.getState().browserPages[0].url).toBe("https://www.google.com");
    await Promise.resolve();
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].shared).toBe(true);

    // Hariç tutulan siteye gidilince otomatik kapanır
    await navigateBrowserPage(id!, "https://giris.turkiye.gov.tr/a");
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].shared).toBe(false);
    expect(useStore.getState().browserPages[0].excluded).toBe(true);
  });

  it("özel ana sayfa ayarı yeni tarayıcıda kullanılır ve H2 prompt otomatik doldurma tetiklemez", async () => {
    useStore.setState({ settings: { browser_homepage: "docs.rs/tauri" } });
    const id = openBrowserPage("", { newTab: true, useHomepage: true })!;
    expect(useStore.getState().browserPages[0].url).toBe("https://docs.rs/tauri");

    useStore.setState({
      kasaFillPrompts: [{
        request_id: "req1", page_id: id, entry_id: "a1b2c3", entry_name: "Docs",
        username: "ali", entry_host: "docs.rs", site: "docs.rs", page_host: "docs.rs",
      }],
    });
    const page = useStore.getState().browserPages.find((p) => p.id === id)!;
    const react = (await import("react")).default as unknown as {
      useSyncExternalStore: <T>(s: (cb: () => void) => () => void, g: () => T, sg?: () => T) => T;
    };
    const orig = react.useSyncExternalStore;
    react.useSyncExternalStore = (sub, get) => orig(sub, get, get);
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: page }));
    react.useSyncExternalStore = orig;
    expect(html).toContain('data-testid="browser-kasa-prompt"');
    expect(html).toContain("Onayla ve doldur");
    expect(html).toContain("Reddet");

    // http:// sayfada Kasadan doldur düğmesi pasif olur
    const httpId = openBrowserPage("http://example.com/login", { newTab: true })!;
    const httpPage = useStore.getState().browserPages.find((p) => p.id === httpId)!;
    const httpHtml = renderToStaticMarkup(createElement(BrowserPane, { pageId: httpId, visible: true, focused: true, pageOverride: httpPage }));
    expect(httpHtml).toMatch(/<button[^>]*disabled=""[^>]*aria-label="Kasadan doldur"/);
  });

  it("masa://browser-state ile URL değişince paylaşım otomatik sıfırlanır; çökme yalnız ilgili bölmeyi etkiler", async () => {
    const id = openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    await toggleBrowserShare(id);
    expect(useStore.getState().browserPages[0].shared).toBe(true);

    applyBrowserStateEvent({
      pageId: id,
      url: "https://other.example.net/b",
      title: "Other",
      loading: false,
      canGoBack: true,
      canGoForward: false,
      error: null,
    });
    expect(useStore.getState().browserPages[0].shared).toBe(false);

    applyBrowserCrashedEvent({ pageId: id, reason: "ProcessFailed" });
    expect(useStore.getState().browserPages[0].crashed).toBe("ProcessFailed");
  });

  it("en fazla MAX_BROWSER_TABS (10) tarayıcı sekmesi açılabilir", () => {
    for (let i = 0; i < MAX_BROWSER_TABS; i++) {
      expect(openBrowserPage(`https://example.com/${i}`, { newTab: true })).toBeTruthy();
    }
    expect(openBrowserPage("https://example.com/overflow", { newTab: true })).toBeNull();
    expect(useStore.getState().notice).toContain("10");
  });
});

describe("5173 web fallback ve güvenlik hijyeni", () => {
  it("Tauri dışındayken BrowserPane iframe KULLANMADAN yer tutucu ve 'Dış tarayıcıda aç' çizer", () => {
    const id = openBrowserPage("https://docs.rs/tauri", { newTab: true })!;
    const page = useStore.getState().browserPages.find((p) => p.id === id)!;
    const html = renderToStaticMarkup(
      createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: page }),
    );
    expect(html).not.toMatch(/<iframe\b/i);
    expect(html).toContain('data-testid="browser-web-fallback"');
    expect(html).toContain("Dış tarayıcıda aç");
    expect(html).toContain("https://docs.rs/tauri");
  });

  it("ui/src/browser/*.tsx içinde innerHTML / dangerouslySetInnerHTML veya sabit hex renk yoktur", () => {
    const dir = new URL("./", import.meta.url);
    for (const f of readdirSync(dir).filter((x) => x.endsWith(".tsx") || x.endsWith(".css"))) {
      const code = readFileSync(new URL(f, dir), "utf8");
      expect(code, f).not.toMatch(/dangerouslySetInnerHTML|\.innerHTML\b/);
      expect(code, f).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    }
  });
});

describe("Tek bölmede Chrome tarzı çoklu sekme", () => {
  it("aynı bölmede birden fazla sekme açılır, geçişte önceki gizlenir, daemon yalnız etkin sekmeyi active=true görür", async () => {
    const invoked: Array<{ cmd: string; args: Record<string, unknown> }> = [];
    (globalThis as { window?: unknown }).window = {
      location: { hash: "#/" },
      history: { state: { i: 0 }, replaceState() {}, pushState() {}, back() {} },
      addEventListener() {},
      __TAURI_INTERNALS__: {
        invoke: (cmd: string, args: Record<string, unknown>) => {
          invoked.push({ cmd, args });
          return Promise.resolve(null);
        },
      },
    };

    const p1 = openBrowserPage("https://example.com/bir", { newTab: true })!;
    bridge.markPageMounted(p1, true);
    const p2 = openBrowserTab(p1, "https://docs.rs/tauri")!;
    expect(p2).toBeTruthy();
    expect(useStore.getState().browserPages).toHaveLength(1);
    expect(paneTabs(useStore.getState().browserPages[0]).map((t) => t.id)).toEqual([p1, p2]);
    expect(activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(p2);
    // Önceki sekme gizlenmeli
    expect(invoked.some((c) => c.cmd === "browser_set_visible" && c.args.pageId === p1 && c.args.visible === false)).toBe(true);

    // Daemon senkronizasyonunda yalnız p2 active=true
    const lastSync = sentRequests.filter((r) => r.method === "browser.tabs.sync").at(-1);
    const syncedTabs = (lastSync?.params.tabs ?? []) as Array<{ page_id: string; active: boolean }>;
    expect(syncedTabs.map((t) => [t.page_id, t.active])).toEqual([[p1, false], [p2, true]]);

    // p1'e geri dönünce p2 gizlenir ve active bayrağı p1'e geçer
    bridge.markPageMounted(p2, true);
    expect(selectBrowserTab(p1)).toBe(true);
    expect(invoked.some((c) => c.cmd === "browser_set_visible" && c.args.pageId === p2 && c.args.visible === false)).toBe(true);
    const afterSwitch = (sentRequests.filter((r) => r.method === "browser.tabs.sync").at(-1)?.params.tabs ?? []) as Array<{ page_id: string; active: boolean }>;
    expect(afterSwitch.map((t) => [t.page_id, t.active])).toEqual([[p1, true], [p2, false]]);

    // Sekme şeridi erişilebilir HTML çıktısı: tablist, tab, aria-selected, + düğmesi
    const pane = useStore.getState().browserPages[0];
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: pane.id, visible: true, focused: true, pageOverride: pane }));
    expect(html).toContain('role="tablist"');
    expect(html).toContain('role="tab"');
    expect(html).toContain('aria-selected="true"');
    expect(html).toContain('aria-selected="false"');
    expect(html).toContain('aria-label="Yeni sekme"');

    // Orta/ilk sekme kapanınca bölme açık kalır ve diğer sekmeye geçer
    await closeBrowserPage(p1);
    expect(useStore.getState().browserPages).toHaveLength(1);
    expect(paneTabs(useStore.getState().browserPages[0]).map((t) => t.id)).toEqual([p2]);
    expect(activeTabOfPane(useStore.getState().browserPages[0]).id).toBe(p2);

    // Son sekme kapanınca bölme tamamen kalkar
    await closeBrowserPage(p2);
    expect(useStore.getState().browserPages).toHaveLength(0);
  });

  it("aynı bölmedeki kayıtsız sekme daemon'a sızmaz; closePane tüm sekmeleri kapatır; MAX_BROWSER_TABS toplam sekme sayısına uygulanır", async () => {
    const p1 = openBrowserPage("https://example.com/normal", { newTab: true })!;
    sentRequests.length = 0;
    const inc = openBrowserTab(p1, "https://example.com/gizli-991", { incognito: true })!;
    expect(inc).toBeTruthy();
    expect(JSON.stringify(sentRequests)).not.toContain("gizli-991");

    // 8 sekme daha aç (toplam 10 = MAX_BROWSER_TABS)
    for (let i = 0; i < MAX_BROWSER_TABS - 2; i++) {
      expect(openBrowserTab(p1, `https://example.com/t${i}`)).toBeTruthy();
    }
    // 11. sekme reddedilir
    expect(openBrowserTab(p1, "https://example.com/tasma")).toBeNull();
    expect(useStore.getState().notice).toContain("10");

    // Bölme kapanınca içindeki tüm sekmeler temizlenir
    await closePane(`page:${p1}`);
    expect(useStore.getState().browserPages).toHaveLength(0);
  });
});

describe("v0.3 (6): Ajan tarayıcı işlem izni, görünür şerit ve Esc/izin kapatma iptali", () => {
  it("izin varsayılan kapalıyken executeAgentBrowserRequest işlemi reddeder ve şerit açmaz", async () => {
    const p1 = openBrowserPage("https://docs.example.com/", { newTab: true })!;
    sentRequests.length = 0;
    await executeAgentBrowserRequest({ request_id: "r1", action: "snapshot", page_id: p1 });
    const reply = sentRequests.find((r) => r.method === "browser.agent.reply");
    expect(reply?.params.ok).toBe(false);
    expect(String(reply?.params.message)).toContain("kapalı");
    expect(useStore.getState().browserAgentActivity).toBeNull();
  });

  it("ajan işlemi sürerken görünür şerit + Durdur (Esc) çizilir ve Esc/abort süren beklemeyi hemen keser", async () => {
    useStore.setState({ settings: { [BROWSER_AGENT_CONTROL_KEY]: true } });
    const p1 = openBrowserPage("https://docs.example.com/", { newTab: true })!;
    sentRequests.length = 0;

    // Görünür şerit SSR kontrolü
    useStore.setState({ browserAgentActivity: { requestId: "r-banner", pageId: p1, action: "click" } });
    const pane = useStore.getState().browserPages[0];
    const react = (await import("react")).default as unknown as {
      useSyncExternalStore: <T>(s: (cb: () => void) => () => void, g: () => T, sg?: () => T) => T;
    };
    const orig = react.useSyncExternalStore;
    react.useSyncExternalStore = (sub, get) => orig(sub, get, get);
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: pane.id, visible: true, focused: true, pageOverride: pane }));
    react.useSyncExternalStore = orig;
    expect(html).toContain('data-testid="browser-agent-banner"');
    expect(html).toContain("Durdur (Esc)");

    // Süren wait eylemi Esc (abortAgentBrowserAction) ile hemen iptal edilir
    useStore.setState({ browserAgentActivity: null });
    const pending = executeAgentBrowserRequest({ request_id: "r-wait", action: "wait", page_id: p1, wait_ms: 5000 });
    await new Promise((r) => setTimeout(r, 30));
    abortAgentBrowserAction("kullanıcı durdurdu (Esc)");
    await pending;
    expect(sentRequests.some((r) => r.method === "browser.agent.stop")).toBe(true);
    const reply = sentRequests.filter((r) => r.method === "browser.agent.reply").at(-1);
    expect(reply?.params.ok).toBe(false);
    expect(useStore.getState().browserAgentActivity).toBeNull();
  });

  it("kayıtsız veya yanlış sekme kimliğine ajan işlemi reddedilir", async () => {
    useStore.setState({ settings: { [BROWSER_AGENT_CONTROL_KEY]: true } });
    const p1 = openBrowserPage("https://docs.example.com/", { newTab: true })!;
    const inc = openBrowserTab(p1, "https://docs.example.com/gizli", { incognito: true })!;
    sentRequests.length = 0;
    await executeAgentBrowserRequest({ request_id: "r-inc", action: "snapshot", page_id: inc });
    expect(sentRequests.find((r) => r.method === "browser.agent.reply")?.params.ok).toBe(false);

    sentRequests.length = 0;
    await executeAgentBrowserRequest({ request_id: "r-wrong", action: "snapshot", page_id: "p999" });
    expect(sentRequests.find((r) => r.method === "browser.agent.reply")?.params.ok).toBe(false);
  });
});

describe("saha(e): WebView2 sekme açılamama yönlendirmesi", () => {
  it("kabuk etiketini sade TR/EN metne çevirir, teknik kod göstermez", () => {
    const eski = "[tarayici:webview2-eski] WebView2 sürümü eski";
    expect(tarayiciNeden(eski)).toBe("webview2-eski");
    expect(tarayiciText(eski, "tr")).toContain("WebView2 Runtime eski");
    expect(tarayiciText(eski, "en")).toContain("out of date");
    expect(tarayiciText("[tarayici:webview2-yok] x", "tr")).toContain("Onar");
    expect(tarayiciText("[tarayici:webview2-yok] x", "en")).toContain("Repair");
    expect(tarayiciText("[tarayici:zaman-asimi] x", "tr")).toContain("Tekrar dene");
    expect(tarayiciText("[tarayici:kanca] x", "en")).toContain("Try again");
    for (const n of ["webview2-eski", "webview2-yok", "zaman-asimi", "kanca"]) {
      for (const lang of ["tr", "en"] as const) expect(tarayiciText(`[tarayici:${n}]`, lang)).not.toMatch(/0x[0-9a-f]+|E_NOINTERFACE/i);
    }
  });

  it("etiketsiz ya da bilinmeyen iletiye dokunmaz; indirme bağlantısı güvenli https", () => {
    expect(tarayiciNeden("tarayıcı güvenlik kancaları kurulamadı")).toBeNull();
    expect(tarayiciText("[tarayici:baska] x", "tr")).toBeNull();
    expect(tarayiciText("  [tarayici:kanca] x ", "tr")).not.toBeNull();
    expect(isSafeHttpUrl(WEBVIEW2_INDIRME_URL)).toBe(true);
    expect(tarayiciDugme("en")).toEqual({ tekrar: "Try again", indir: "Download WebView2" });
  });
});
