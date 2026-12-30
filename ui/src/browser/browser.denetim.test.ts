// P48 bağımsız saldırgan denetim testleri (adres çubuğu, kayıtsız sıfır istek, üst katman, yarışlar, ipc birebirliği, erişilebilirlik).
// Tüm bilinen saldırılar kapatıldı; yeni kırmızı saldırı için test.fails + "BULGU-n" kullanılır.
import { readdirSync, readFileSync } from "node:fs";
import { createElement } from "react";
import type { useSyncExternalStore } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isSafeHttpUrl } from "../lib/daemon";
import { isAnyOverlayOpen, useStore } from "../lib/store";
import { BROWSER_COMMANDS } from "./ipc";
import { isAuthPath, isHostExcluded, normalizeAddressInput } from "./url";

const sent: Array<{ method: string; params: Record<string, unknown> }> = [];
const invoked: Array<{ cmd: string; args: Record<string, unknown> }> = [];
let invokeImpl: (cmd: string, args: Record<string, unknown>) => Promise<unknown> = async () => null;

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      sent.push({ method, params });
      if (method === "browser.visit.record") {
        return Promise.resolve({ recorded: !params.incognito, reason: "ok", visit: { id: 1, url: params.url, host: "x", title: "", visited_at: 0, duration_ms: 0 } });
      }
      if (method === "browser.exclusions.get") return Promise.resolve({ defaults: ["turkiye.gov.tr", "*bank*"], custom: [] });
      if (method === "kasa.fill.candidates" && String(params.url ?? "").includes("kimlik.ege.edu.tr")) {
        return Promise.resolve({
          locked: false, https: true, has_entry: true, registrable_host: "ege.edu.tr",
          candidates: [{ id: "k1", name: "Ege Kimlik", username: "ali", host: "www.kimlik.ege.edu.tr", site: "www.kimlik.ege.edu.tr", exact_host: false }],
        });
      }
      return Promise.resolve({});
    }),
  },
}));

const actions = await import("../app/actions");
const { BrowserPane } = await import("./BrowserPane");
const bridge = await import("./bridge");

const daemonCalls = () => sent.filter((r) => r.method === "browser.visit.record" || r.method === "browser.page.share");
const stateEv = (pageId: string, url: string, over: Record<string, unknown> = {}) =>
  ({ pageId, url, title: "", loading: false, canGoBack: false, canGoForward: false, error: null, ...over }) as never;

function asTauri() {
  (globalThis as { window?: unknown }).window = {
    location: { hash: "#/" },
    history: { state: { i: 0 }, replaceState() {}, pushState() {}, back() {} },
    addEventListener() {},
    __TAURI_INTERNALS__: {
      invoke: (cmd: string, args: Record<string, unknown>) => {
        invoked.push({ cmd, args });
        return invokeImpl(cmd, args);
      },
    },
  };
}

beforeEach(() => {
  sent.length = 0;
  invoked.length = 0;
  invokeImpl = async () => null;
  actions.resetBrowserActionState();
  useStore.setState({
    terminals: [], browserPages: [], settings: {}, paletteOpen: false, launchOpen: false, setupOpen: false, noteOpen: false,
    historySession: null, termlogViewer: null, browserHistoryOpen: false, browserDomOverlay: false,
    browserExclusions: { defaults: ["turkiye.gov.tr", "*bank*"], custom: [] }, terminalId: null, notice: "", view: "terminals",
    kasa: null,
  });
});
afterEach(() => {
  delete (globalThis as { window?: unknown }).window;
});

describe("adres çubuğu saldırıları (G3/G4/G11)", () => {
  const rejected = [
    "javascript:alert(1)", "JaVaScRiPt:alert(1)", "  javascript:alert(1)", "java\tscript:alert(1)", "javascript://%0aalert(1)",
    "data:text/html,<script>1</script>", "vbscript:msgbox", "file:///C:/Windows/win.ini", "FILE:///etc/passwd", "file://1.2.3.4/paylasim",
    "view-source:https://a.com", "about:blank", "chrome://settings", "edge://flags", "blob:https://a.com/x", "tauri://localhost",
    "ms-settings:about", "search-ms:query=x", "mailto:a@b.c",
    "https://exa mple.com", "https://example.com/a b", "https://example.com/\r\nHost: evil", "https://example.com/\nX: y", "https://example.com/\u0000",
    "localhost:8770", "http://127.0.0.1:8770/", "http://[::1]:8770/", "http://a:b@localhost:3000/", "localhost.", "http://localhost./", "foo.localhost", "tauri.localhost", "host.local",
    "127.0.0.2", "127.1", "0177.0.0.1", "0x7f.1", "0x7f000001", "2130706433", "017700000001", "0", "0.0.0.0",
    "http://127。0。0。1/", "http://１２７.０.０.１/", "http://[::ffff:7f00:1]/", "http://[0:0:0:0:0:ffff:127.0.0.1]/",
    "http://[::ffff:10.0.0.1]/", "http://10.1.2.3/", "http://192.168.0.1/", "http://169.254.169.254/", "http://100.64.1.1/",
    "example.com:8770", "https://example.com:08770/", "http://localhost.:8770/", "https://user@example.com/", "https://a:b@example.com/",
    "//evil.com", "/etc/passwd", "\\\\host\\share", "C:\\Windows\\win.ini", "https://ornek.com/ozel/x", "https://ornek.com/özel/x",
    "", "   ", "https://" + "a".repeat(2100) + ".com",
  ];
  for (const raw of rejected) {
    it(`reddeder: ${JSON.stringify(raw).slice(0, 60)}`, () => {
      expect(normalizeAddressInput(raw).ok, raw).toBe(false);
    });
  }

  it("bu bilgisayardaki geliştirme sayfaları açılır; Purrdesk'in kendi servisi açılmaz", () => {
    for (const [raw, url] of [["localhost:3000/a", "http://localhost:3000/a"], ["LOCALHOST", "http://LOCALHOST"], ["127.0.0.1:5173", "http://127.0.0.1:5173"], ["[::1]:80", "http://[::1]:80"], ["https://localhost:8443/", "https://localhost:8443/"]]) {
      expect(normalizeAddressInput(raw), raw).toEqual({ ok: true, url });
    }
  });

  it("kabul edilen biçimler yalnız http(s) çıktısı verir", () => {
    for (const raw of ["example.com", "http://example.com", "HTTPS://Example.COM/Yol?x=1#y", "docs.rs/tauri", "xn--trkiye-3ya.gov.tr", "8.8.8.8"]) {
      const r = normalizeAddressInput(raw);
      expect(r.ok, raw).toBe(true);
      if (r.ok) expect(r.url).toMatch(/^https?:\/\//i);
    }
  });

  // DÜŞÜK-6: DNS-rebinding adları UI'da da erken reddedilir (Rust url.rs ile aynı liste).
  it("DÜŞÜK-6: loopback'e çözülen adlar (nip.io, sslip.io, alt alan adı) UI katmanında reddedilir", () => {
    for (const raw of ["http://127.0.0.1.nip.io/", "nip.io", "https://a.b.SSLIP.io./x", "http://foo.lvh.me:3000/"]) {
      const r = normalizeAddressInput(raw);
      expect(r.ok, raw).toBe(false);
      if (!r.ok) expect(r.error, raw).toContain("engellenir");
    }
    expect(normalizeAddressInput("https://anip.io.example.com/").ok).toBe(true);
    expect(isSafeHttpUrl("https://127.0.0.1.nip.io/")).toBe(false);
  });
});

describe("kayıtsız / hariç tutulan sekmede daemon'a sıfır istek", () => {
  it("kayıtsız sekme: açma, durum olayları (sorgulu), yönlendirme, paylaşım, çökme, kapatma = 0 istek", async () => {
    const id = actions.openBrowserPage("https://ornek.com/kanari-8842?t=1", { incognito: true, newTab: true })!;
    for (const url of ["https://ornek.com/a?code=SECRET", "https://sub.ornek.com/b#frag"]) {
      actions.applyBrowserStateEvent(stateEv(id, url, { loading: true }));
      actions.applyBrowserStateEvent(stateEv(id, url, { canGoBack: true }));
    }
    await actions.recordBrowserVisit(id, "https://ornek.com/x", "T");
    await actions.recordBrowserVisit(id, "https://ornek.com/x", "T", { isDurationUpdate: true });
    expect((await actions.toggleBrowserShare(id)).ok).toBe(false);
    await actions.unshareBrowserPage(id, true);
    actions.applyBrowserCrashedEvent({ pageId: id, reason: "ProcessFailed" });
    await actions.navigateBrowserPage(id, "https://ornek.com/y");
    await actions.closeBrowserPage(id);
    expect(daemonCalls()).toEqual([]);
    expect(sent.filter((r) => r.method === "settings.set")).toEqual([]);
  });

  it("kayıtsız sekme ayarlara (browser_pages / oturum düzeni) yazılmaz", async () => {
    actions.openBrowserPage("https://ornek.com/kanari-8842", { incognito: true, newTab: true });
    await Promise.resolve();
    expect(JSON.stringify(sent)).not.toContain("kanari-8842");
  });

  it("hariç tutulan alan adı: kayıt ve paylaşım isteği yok (büyük harf, sondaki nokta, port, *bank*)", async () => {
    for (const u of ["https://GIRIS.TURKIYE.GOV.TR./a", "https://TURKIYE.gov.tr:443/", "https://www.garantibank.com.tr/x"]) {
      sent.length = 0;
      const id = actions.openBrowserPage(u, { newTab: true })!;
      actions.applyBrowserStateEvent(stateEv(id, u));
      await actions.toggleBrowserShare(id);
      expect(daemonCalls(), u).toEqual([]);
    }
  });

  it("kimlik doğrulama yolu (/oauth/callback?code=...) kaydedilmez ve ham sorgu daemon'a gitmez", async () => {
    const id = actions.openBrowserPage("https://app.example/oauth/callback?code=SECRET_CODE_123#access_token=JWT_789", { newTab: true })!;
    actions.applyBrowserStateEvent(stateEv(id, "https://app.example/oauth/callback?code=SECRET_CODE_123"));
    await actions.recordBrowserVisit(id, "https://app.example/reset-password/tok", "");
    expect(JSON.stringify(sent)).not.toMatch(/SECRET_CODE_123|JWT_789/);
    expect(sent.filter((r) => r.method === "browser.visit.record")).toEqual([]);
  });

  // BULGU-1 (orta, DÜZELTİLDİ): bozuk exclusions yanıtı ({}) isHostExcluded içinde TypeError verip openBrowserPage'i çökertiyordu.
  it("BULGU-1 regresyon: exclusions {} iken hariç tutma fail-closed çalışır ve openBrowserPage çökmez", () => {
    expect(() => isHostExcluded("https://docs.rs/", {} as never)).not.toThrow();
    expect(isHostExcluded("https://turkiye.gov.tr/", {} as never)).toBe(true);
    useStore.setState({ browserExclusions: {} as never });
    expect(actions.openBrowserPage("https://docs.rs/", { newTab: true })).toBeTruthy();
  });

  // BULGU-2 (düşük, DÜZELTİLDİ): kimlik doğrulama yolundaki sayfalar (/reset-password/<token>) browser_pages ayarına yazılıyordu.
  it("BULGU-2 regresyon: /reset-password/<token> sayfası browser_pages ayarına yazılmaz", async () => {
    actions.openBrowserPage("https://app.example/reset-password/TOKEN-ABC", { newTab: true });
    await Promise.resolve();
    expect(JSON.stringify(sent.filter((r) => r.method === "settings.set"))).not.toContain("TOKEN-ABC");
  });

  // DÜŞÜK-3: browser_pages ayarı yazılıyor ama hiçbir yerde okunmuyordu; gereksiz URL/başlık kalıcılığı kaldırıldı.
  it("DÜŞÜK-3 regresyon: normal sayfa açma/gezinme/kapatma 'browser_pages' ayarına yazmaz", async () => {
    const id = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    actions.applyBrowserStateEvent(stateEv(id, "https://docs.example.com/b", { title: "Başlık-777" }));
    await actions.navigateBrowserPage(id, "https://docs.example.com/c");
    await actions.closeBrowserPage(id);
    await Promise.resolve();
    expect(JSON.stringify(sent.filter((r) => r.method === "settings.set"))).not.toMatch(/browser_pages|Başlık-777/);
  });

  it("isAuthPath: büyük harf ve bozuk URL", () => {
    expect(isAuthPath("https://a.com/LOGIN")).toBe(true);
    expect(isAuthPath("not a url")).toBe(true);
  });
});

describe("Ajanla paylaş zırhı", () => {
  it("URL (yalnız hash) değişince (auto-off ayarı açıkken) paylaşım kapanır; yalnız başlık değişince kapanmaz", async () => {
    useStore.setState({ settings: { browser_share_auto_off_on_nav: true } });
    const id = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    await Promise.resolve();
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].shared).toBe(true);
    actions.applyBrowserStateEvent(stateEv(id, "https://docs.example.com/a", { title: "Yeni başlık" }));
    expect(useStore.getState().browserPages[0].shared).toBe(true);
    actions.applyBrowserStateEvent(stateEv(id, "https://docs.example.com/a#spa", { title: "Yeni başlık" }));
    expect(useStore.getState().browserPages[0].shared).toBe(false);
    expect(sent.filter((r) => r.method === "browser.page.share").at(-1)?.params).toMatchObject({ page_id: id, shared: false });
  });

  it("şifre alanlı SSO/giriş sayfasında paylaşım açık kalır, düğme ve ajan click çalışır, rozet nötr bilgidir", async () => {
    asTauri();
    useStore.setState({ settings: { [actions.BROWSER_AGENT_CONTROL_KEY]: true } as never });
    const id = actions.openBrowserPage("https://kimlik.ege.edu.tr/giris?code=SECRET_CODE&state=1#frag", { newTab: true })!;
    bridge.markPageMounted(id, true);
    invokeImpl = async (cmd) => {
      if (cmd === "browser_has_password_field") return true;
      if (cmd === "browser_extract_text") return "Kullanıcı adı\nParola\nGiriş yap";
      if (cmd === "browser_agent_act") return "ok:clicked";
      return null;
    };
    await actions.evaluateBrowserSharePolicy(id);
    const page = useStore.getState().browserPages[0];
    expect(page.hasPasswordField).toBe(true);
    expect(page.shared).toBe(true);
    const shareCall = sent.filter((r) => r.method === "browser.page.share" && r.params.shared === true).at(-1);
    expect(shareCall?.params.has_password_field).toBe(true);
    expect(shareCall?.params.url).toBe("https://kimlik.ege.edu.tr/giris");
    expect(JSON.stringify(shareCall)).not.toContain("SECRET_CODE");
    expect(JSON.stringify(shareCall)).not.toContain("frag");
    expect(String(shareCall?.params.text)).toContain("Giriş yap");
    expect(JSON.stringify(shareCall)).not.toContain("GizliParola");
    // Ziyaret geçmişi kaydı auth_path'i hâlâ atlar
    expect(sent.filter((r) => r.method === "browser.visit.record")).toEqual([]);

    // Elle kapatıp açmak çalışır (password_field engeli yok)
    expect((await actions.toggleBrowserShare(id)).ok).toBe(true);
    expect(useStore.getState().browserPages[0].shared).toBe(false);
    expect((await actions.toggleBrowserShare(id)).ok).toBe(true);
    expect(useStore.getState().browserPages[0].shared).toBe(true);

    // Ajan click/özet isteği şifre alanlı sayfada engellenmez
    sent.length = 0;
    useStore.setState((st) => ({ browserPages: st.browserPages.map((p) => ({ ...p, loading: false, tabs: p.tabs?.map((x) => ({ ...x, loading: false })) })) }));
    await actions.executeAgentBrowserRequest({ request_id: "r-click", action: "click", page_id: id, ref: "e2" } as never);
    const agentReply = sent.find((r) => r.method === "browser.agent.reply");
    expect(agentReply?.params.ok).toBe(true);
    expect(String(agentReply?.params.message)).not.toContain("yasak");

    const pane = useStore.getState().browserPages[0];
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: pane }));
    expect(html).toContain('data-testid="browser-password-badge"');
    expect(html).toContain("Şifre alanı");
    expect(html).toContain("şifre değeri ajanla paylaşılmaz");
    expect(html).not.toContain("otomatik kapalıdır");
    expect(html).not.toContain("Şifre alanı bulunan sayfalarda");
    expect(html).toMatch(/class="btn browser-share-btn"[^>]*aria-pressed="true"/);
    expect(html).not.toMatch(/class="btn browser-share-btn"[^>]*disabled=""/);
  });

  it("SSO /login gibi auth_path sayfası paylaşılır; sorgu/fragment daemon'a taşınmaz, geçmişe yazılmaz", async () => {
    asTauri();
    useStore.setState({ settings: { [actions.BROWSER_AGENT_CONTROL_KEY]: true } as never });
    const id = actions.openBrowserPage("https://kimlik.ege.edu.tr/login?code=SECRET_CODE&state=1#access_token=JWT", { newTab: true })!;
    bridge.markPageMounted(id, true);
    invokeImpl = async (cmd) => {
      if (cmd === "browser_has_password_field") return true;
      if (cmd === "browser_extract_text") return "Kullanıcı adı\nParola\nGiriş yap";
      if (cmd === "browser_agent_act") return "ok:clicked";
      return null;
    };
    await actions.evaluateBrowserSharePolicy(id);
    const page = useStore.getState().browserPages[0];
    expect(page.hasPasswordField).toBe(true);
    expect(page.shared).toBe(true);
    const shareCall = sent.filter((r) => r.method === "browser.page.share" && r.params.shared === true).at(-1);
    expect(shareCall?.params.url).toBe("https://kimlik.ege.edu.tr/login");
    expect(JSON.stringify(shareCall)).not.toContain("SECRET_CODE");
    expect(JSON.stringify(shareCall)).not.toContain("JWT");
    expect(sent.filter((r) => r.method === "browser.visit.record")).toEqual([]);

    // B1: auth_path /login üzerinde ajan click çalışır; B2: şifre alanlı sayfada screenshot reddedilir
    sent.length = 0;
    useStore.setState((st) => ({ browserPages: st.browserPages.map((p) => ({ ...p, loading: false, tabs: p.tabs?.map((x) => ({ ...x, loading: false })) })) }));
    await actions.executeAgentBrowserRequest({ request_id: "r-sso-click", action: "click", page_id: id, ref: "e2" } as never);
    const clickReply = sent.find((r) => r.method === "browser.agent.reply");
    expect(clickReply?.params.ok).toBe(true);
    expect(invoked.some((c) => c.cmd === "browser_agent_act")).toBe(true);

    sent.length = 0;
    await actions.executeAgentBrowserRequest({ request_id: "r-sso-shot", action: "screenshot", page_id: id } as never);
    const shotReply = sent.find((r) => r.method === "browser.agent.reply");
    expect(shotReply?.params.ok).toBe(false);
    expect(String(shotReply?.params.message)).toContain("ekran görüntüsü");
    expect(invoked.some((c) => c.cmd === "browser_agent_screenshot")).toBe(false);

    // B1: ajan /login adresine gezinir; query/fragment soyulur
    sent.length = 0;
    const nav = actions.executeAgentBrowserRequest({
      request_id: "r-sso-nav", action: "navigate", page_id: id,
      url: "https://kimlik.ege.edu.tr/login?code=SECRET_CODE&x=1#frag",
    } as never);
    await new Promise((r) => setTimeout(r, 30));
    expect(sent.some((r) => r.method === "browser.agent.reply")).toBe(false); // sayfa yüklenmeden "gidildi" denmez
    actions.applyBrowserStateEvent({ pageId: id, url: "https://kimlik.ege.edu.tr/login", title: "", loading: false, canGoBack: true, canGoForward: false, error: null });
    await nav;
    const navReply = sent.find((r) => r.method === "browser.agent.reply");
    expect(navReply?.params.ok).toBe(true);
    expect(String(navReply?.params.url)).toBe("https://kimlik.ege.edu.tr/login");
    expect(JSON.stringify(navReply)).not.toContain("SECRET_CODE");
    expect(JSON.stringify(navReply)).not.toContain("frag");
  });

  it("B2-R1: Şifreyi göster (type=text) + başlık/geçmiş olayı veya #hash bayrağı düşürmez; screenshot reddedilir", async () => {
    asTauri();
    useStore.setState({ settings: { [actions.BROWSER_AGENT_CONTROL_KEY]: true } as never });
    const id = actions.openBrowserPage("https://kimlik.ege.edu.tr/login", { newTab: true })!;
    bridge.markPageMounted(id, true);
    let livePasswordField = true;
    invokeImpl = async (cmd) => {
      if (cmd === "browser_has_password_field") return livePasswordField;
      if (cmd === "browser_extract_text") return "Kullanıcı adı\nParola\nGiriş yap";
      return null;
    };
    await actions.evaluateBrowserSharePolicy(id);
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(true);

    // "Şifreyi göster": input type=password -> type=text, canlı DOM artık false; aynı URL'de başlık/geçmiş olayı
    livePasswordField = false;
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/login", { title: "Şifre görünür" }));
    await Promise.resolve();
    await Promise.resolve();
    let page = useStore.getState().browserPages[0];
    expect(page.hasPasswordField).toBe(true);
    let tabSync = sent.filter((r) => r.method === "browser.tabs.sync").at(-1);
    expect((tabSync?.params.tabs as Array<{ has_password_field: boolean }>)[0]?.has_password_field).toBe(true);

    // #hash değişimi (HistoryChanged/SourceChanged) belge değişimi sayılmaz, bayrak kalır
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/login#show", { title: "Şifre görünür" }));
    await Promise.resolve();
    await Promise.resolve();
    page = useStore.getState().browserPages[0];
    expect(page.hasPasswordField).toBe(true);
    tabSync = sent.filter((r) => r.method === "browser.tabs.sync").at(-1);
    expect((tabSync?.params.tabs as Array<{ has_password_field: boolean }>)[0]?.has_password_field).toBe(true);

    // Ajan screenshot isteği UI katmanında reddedilir; Tauri komutu hiç çağrılmaz
    sent.length = 0;
    await actions.executeAgentBrowserRequest({ request_id: "r-show-pw-shot", action: "screenshot", page_id: id } as never);
    const reply = sent.find((r) => r.method === "browser.agent.reply");
    expect(reply?.params.ok).toBe(false);
    expect(String(reply?.params.message)).toContain("ekran görüntüsü");
    expect(invoked.some((c) => c.cmd === "browser_agent_screenshot")).toBe(false);

    // B2-R2: SPA pushState ile path değişse de aynı belge (loading false) bayrağı sıfırlamaz
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/login/step2", { title: "Adım 2" }));
    await Promise.resolve();
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(true);
    tabSync = sent.filter((r) => r.method === "browser.tabs.sync").at(-1);
    expect((tabSync?.params.tabs as Array<{ has_password_field: boolean }>)[0]?.has_password_field).toBe(true);

    // İndirme / 204 / iptal edilen gezinme: loading true ile başlar, hatayla biter; eski belge ekranda, bayrak kalır
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/belge.pdf", { loading: true }));
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/belge.pdf", {
      loading: false, error: "sayfa yüklenemedi (12)",
    }));
    await Promise.resolve();
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(true);

    // hash-only navigateBrowserPage bayrağı düşürmez; temiz URL'ye gerçek navigasyon düşürür
    invokeImpl = async (cmd) => {
      if (cmd === "browser_has_password_field") return livePasswordField;
      return null;
    };
    await actions.navigateBrowserPage(id, "https://kimlik.ege.edu.tr/belge.pdf#show");
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(true);
    await actions.navigateBrowserPage(id, "https://kimlik.ege.edu.tr/panel");
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(false);

    // Gerçek belge commit'i (loading true → hatasız loading false) sırasında bayrak (yeniden) yönetilir
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/basvuru", { loading: true }));
    actions.applyBrowserStateEvent(stateEv(id, "https://kimlik.ege.edu.tr/basvuru", { loading: false, title: "Başvuru" }));
    await Promise.resolve();
    await Promise.resolve();
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(false);
  });

  it("B2: kasa doldurması sonrası sekme şifre alanlı işaretlenir, ajan screenshot reddedilir", async () => {
    asTauri();
    const kasa = await import("../app/actions/kasaActions");
    const id = actions.openBrowserPage("https://kimlik.ege.edu.tr/login", { newTab: true })!;
    invokeImpl = async (cmd) => (cmd === "browser_kasa_fill"
      ? { cancelled: false, filledUsername: true, filledPassword: true, site: "kimlik.ege.edu.tr" }
      : null);
    const res = await kasa.kasaFillBrowserPage(id, "a1b2c3", "www.kimlik.ege.edu.tr", "Ege Kimlik");
    expect(res.filledPassword).toBe(true);
    expect(useStore.getState().browserPages[0].hasPasswordField).toBe(true);
    const tabSync = sent.filter((r) => r.method === "browser.tabs.sync").at(-1);
    expect((tabSync?.params.tabs as Array<{ has_password_field: boolean }>)[0]?.has_password_field).toBe(true);

    useStore.setState({ settings: { [actions.BROWSER_AGENT_CONTROL_KEY]: true } as never });
    sent.length = 0;
    await actions.executeAgentBrowserRequest({ request_id: "r-shot-after-fill", action: "screenshot", page_id: id } as never);
    const reply = sent.find((r) => r.method === "browser.agent.reply");
    expect(reply?.params.ok).toBe(false);
    expect(String(reply?.params.message)).toContain("ekran görüntüsü");
  });

  it("kasada kayıtlı sitede paylaşım açık kalır, düğme çalışır ve nötr bilgi rozeti görünür", async () => {
    asTauri();
    useStore.setState({ kasa: { unlocked: true } as never });
    const id = actions.openBrowserPage("https://kimlik.ege.edu.tr/", { newTab: true })!;
    bridge.markPageMounted(id, true);
    invokeImpl = async (cmd) => (cmd === "browser_has_password_field" ? false : "Ege Üniversitesi giriş");
    await actions.evaluateBrowserSharePolicy(id);
    const page = useStore.getState().browserPages[0];
    expect(page.hasKasaEntry).toBe(true);
    expect(page.shared).toBe(true);
    expect(sent.filter((r) => r.method === "browser.page.share" && r.params.shared === true)).toHaveLength(1);

    // Elle kapatıp açmak da çalışır (kasa_site engeli yok)
    expect((await actions.toggleBrowserShare(id)).ok).toBe(true);
    expect(useStore.getState().browserPages[0].shared).toBe(false);
    expect((await actions.toggleBrowserShare(id)).ok).toBe(true);
    expect(useStore.getState().browserPages[0].shared).toBe(true);

    const pane = useStore.getState().browserPages[0];
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: pane }));
    expect(html).toContain('data-testid="browser-kasa-badge"');
    expect(html).toContain('data-tone="info"');
    expect(html).toContain("Kasada kayıtlı");
    expect(html).toContain("parola ajanla paylaşılmaz");
    expect(html).not.toContain("Kasada kaydı olan sitelerde");
    expect(html).toMatch(/class="btn browser-share-btn"[^>]*aria-pressed="true"/);
    expect(html).not.toMatch(/class="btn browser-share-btn"[^>]*disabled=""/);
  });

  it("paylaşım açıkken çökme ve kapatma daemon'a shared:false gönderir", async () => {
    const a = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    await actions.toggleBrowserShare(a);
    actions.applyBrowserCrashedEvent({ pageId: a, reason: "x" });
    await Promise.resolve();
    expect(sent.filter((r) => r.method === "browser.page.share").at(-1)?.params).toMatchObject({ shared: false });
    const b = actions.openBrowserPage("https://docs.example.com/b", { newTab: true })!;
    await actions.toggleBrowserShare(b);
    await actions.closeBrowserPage(b);
    expect(sent.filter((r) => r.method === "browser.page.share").at(-1)?.params).toMatchObject({ page_id: b, shared: false });
  });

  it("paylaşımda URL soyulur; metinde C:\\ yolu varsa reddedilir", async () => {
    asTauri();
    const id = actions.openBrowserPage("https://docs.example.com/a?token=GIZLI#h", { newTab: true })!;
    invokeImpl = async (cmd) => (cmd === "browser_extract_text" ? "dosya C:\\Users\\kullanici\\ozel\\a.md içinde" : null);
    expect((await actions.toggleBrowserShare(id)).ok).toBe(false);
    invokeImpl = async (cmd) => (cmd === "browser_extract_text" ? "temiz metin" : null);
    expect((await actions.toggleBrowserShare(id)).ok).toBe(true);
    const call = sent.filter((r) => r.method === "browser.page.share").at(-1)!;
    expect(call.params.url).toBe("https://docs.example.com/a");
    expect(JSON.stringify(call)).not.toContain("GIZLI");
  });

  // BULGU-3 (orta, DÜZELTİLDİ): metin çıkarılırken sayfa başka origin'e giderse eski URL ile YENİ sayfanın metni paylaşılıyordu.
  it("BULGU-3 regresyon: metin çıkarma sırasında sayfa değişirse paylaşım iptal edilir", async () => {
    asTauri();
    const id = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    invokeImpl = async (cmd) => {
      if (cmd !== "browser_extract_text") return null;
      actions.applyBrowserStateEvent(stateEv(id, "https://evil.example.org/"));
      return "EVIL SAYFA METNI";
    };
    const res = await actions.toggleBrowserShare(id);
    expect(res.ok).toBe(false);
    expect(sent.filter((r) => r.method === "browser.page.share" && r.params.shared === true)).toEqual([]);
    expect(useStore.getState().browserPages[0].shared).toBe(false);
  });

  it("sayfa çıkarma sırasında kapanırsa paylaşım isteği gitmez", async () => {
    asTauri();
    const id = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!;
    invokeImpl = async (cmd) => {
      if (cmd !== "browser_extract_text") return null;
      await actions.closeBrowserPage(id);
      return "metin";
    };
    await actions.toggleBrowserShare(id);
    expect(sent.filter((r) => r.method === "browser.page.share" && r.params.shared === true)).toEqual([]);
  });
});

describe("sekme yarışları ve sınırlar", () => {
  it("hızlı aç-kapa döngüsü: kimlikler benzersiz, depo temiz, her kapatma browser_close çağırır", async () => {
    asTauri();
    const ids = new Set<string>();
    for (let i = 0; i < 30; i++) {
      const id = actions.openBrowserPage(`https://example.com/${i}`, { newTab: true });
      expect(id).toBeTruthy();
      ids.add(id!);
      await actions.closeBrowserPage(id!);
    }
    expect(ids.size).toBe(30);
    expect(useStore.getState().browserPages).toEqual([]);
    expect(invoked.filter((c) => c.cmd === "browser_close")).toHaveLength(30);
  });

  it("var olmayan sayfa kimliği için kapatma/olaylar istisna fırlatmaz ve seçimi bozmaz", async () => {
    const id = actions.openBrowserPage("https://example.com/", { newTab: true })!;
    const sel = useStore.getState().terminalId;
    await actions.closeBrowserPage("p999");
    actions.applyBrowserStateEvent(stateEv("p999", "https://x.com/"));
    actions.applyBrowserCrashedEvent({ pageId: "__proto__", reason: "" });
    expect(useStore.getState().browserPages.map((p) => p.id)).toEqual([id]);
    expect(useStore.getState().terminalId).toBe(sel);
  });

  it("native olaydan gelen başlık temizlenir (kontrol karakteri, 160 sınırı)", () => {
    const id = actions.openBrowserPage("https://example.com/", { newTab: true })!;
    actions.applyBrowserStateEvent(stateEv(id, "https://example.com/", { title: "a\u0000b\n" + "x".repeat(500) }));
    const t = useStore.getState().browserPages[0].title;
    expect(t.length).toBeLessThanOrEqual(160);
    // eslint-disable-next-line no-control-regex
    expect(t).not.toMatch(/[\u0000-\u001f]/);
  });

  it("çöken sayfa 'mounted' kaydından düşer (yeniden mount edilebilir)", () => {
    const id = actions.openBrowserPage("https://example.com/", { newTab: true })!;
    bridge.markPageMounted(id, true);
    actions.applyBrowserCrashedEvent({ pageId: id, reason: "ProcessFailed" });
    expect(bridge.isPageMounted(id)).toBe(false);
  });
});

describe("üst katman (Airspace) bayrakları", () => {
  const flags: Array<[string, Record<string, unknown>]> = [
    ["Palette", { paletteOpen: true }], ["LaunchDialog", { launchOpen: true }], ["SetupDialog", { setupOpen: true }],
    ["NoteDialog", { noteOpen: true }], ["HistoryDialog", { historySession: "t1" }], ["TermLogViewer", { termlogViewer: { id: "t1" } }],
    ["BrowserHistoryDialog", { browserHistoryOpen: true }], ["NewMenu/LimitPill/menü (DOM gözlemcisi)", { browserDomOverlay: true }],
  ];
  for (const [name, patch] of flags) {
    it(`${name} açıkken isAnyOverlayOpen true`, () => {
      expect(isAnyOverlayOpen(useStore.getState())).toBe(false);
      useStore.setState(patch as never);
      expect(isAnyOverlayOpen(useStore.getState())).toBe(true);
    });
  }

  it("DOM gözlemcisinin seçicisi gerçek üst katman sınıflarını kapsar (NewMenu, LimitPill, launch menüsü, dialog)", () => {
    const hook = readFileSync(new URL("./useBrowserBridge.ts", import.meta.url), "utf8");
    const sel = /OVERLAY_SELECTOR = "([^"]+)"/.exec(hook)![1];
    for (const cls of [".overlay", "[role='dialog']", "[role='menu']", ".limit-pop", ".new-pop", ".launch-menu"]) expect(sel).toContain(cls);
    const comps = ["../components/Launch.tsx", "../components/LimitPill.tsx", "../components/ui.tsx"].map((f) => readFileSync(new URL(f, import.meta.url), "utf8")).join("\n");
    for (const cls of ["new-pop", "limit-pop", "launch-menu", 'className="overlay"']) expect(comps).toContain(cls);
  });
});

describe("ipc.ts birebirliği", () => {
  const read = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8");
  const src = [read("./BrowserPane.tsx"), read("./useBrowserBridge.ts"), read("../app/actions.ts")].join("\n");

  it("kodda çağrılan her browser_* komutu ipc.ts BROWSER_COMMANDS içinde", () => {
    const used = new Set([...src.matchAll(/(?:invokeBrowser|tryInvokeBrowser)\(\s*"(\w+)"/g)].map((m) => m[1]));
    expect(used.size).toBeGreaterThan(5);
    for (const c of used) expect(BROWSER_COMMANDS as readonly string[], c).toContain(c);
  });

  it("bridge.ts tek invoke noktasıdır; olay adları sabit metin olarak yazılmaz", () => {
    expect(src).not.toMatch(/(?<!\[)"masa:\/\/browser-/);
    expect(src).not.toMatch(/__TAURI_INTERNALS__|\.invoke\(/);
    expect(read("./bridge.ts")).toMatch(/__TAURI_INTERNALS__/);
  });

  it("Tauri komut argümanlarında snake_case page_id sızmaz (pageId)", () => {
    expect(src).not.toMatch(/invokeBrowser\([^)]*page_id/);
  });

  it("B4 regresyon: mount tamamlanınca scheduleSync çağrılır; hata tek kaynak ve activeNative !loadFailed içerir", () => {
    const pane = read("./BrowserPane.tsx");
    expect(pane).toMatch(/markPageMounted\(activeTabId, true\);\s*\n\s*\/\/[^\n]*\n\s*scheduleSync\(\);/);
    expect(pane).toContain("Boolean(tarayiciSayfaHatasi(page?.error ?? \"\"))");
    expect(pane).toContain("&& !loadFailed");
    expect(pane).not.toContain("isSayfaYuklemeHatasi");
  });
});

describe("5173 web kipi ve erişilebilirlik", () => {
  it("ui/src içinde <iframe> üretilmez", () => {
    const walk = (dir: URL): string[] =>
      readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
        e.isDirectory() ? walk(new URL(`${e.name}/`, dir)) : e.name.endsWith(".tsx") ? [readFileSync(new URL(e.name, dir), "utf8")] : []);
    for (const code of walk(new URL("../", import.meta.url))) expect(code).not.toMatch(/<iframe\b/i);
  });

  it("araç çubuğu: aria-pressed, etiketli adres alanı, simge düğmelerinde aria-label, toolbar rolü", () => {
    const id = actions.openBrowserPage("https://docs.rs/tauri", { newTab: true })!;
    const page = useStore.getState().browserPages.find((p) => p.id === id)!;
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: page }));
    expect(html).toContain('role="toolbar"');
    expect(html).toContain('aria-pressed="false"');
    expect(html).toMatch(/<input[^>]*aria-label="Adres çubuğu"/);
    const buttons = [...html.matchAll(/<button\b[^>]*>([\s\S]*?)<\/button>/g)];
    expect(buttons.length).toBeGreaterThanOrEqual(7);
    for (const b of buttons) {
      const hasName = /aria-label="[^"]+"/.test(b[0]) || b[1].replace(/<[^>]+>/g, "").trim().length > 0;
      expect(hasName, b[0].slice(0, 120)).toBe(true);
    }
  });

  it("kayıtsız sekmede paylaş düğmesi kilitli ve rozet görünür", () => {
    const id = actions.openBrowserPage("https://docs.rs/tauri", { newTab: true, incognito: true })!;
    const page = useStore.getState().browserPages.find((p) => p.id === id)!;
    const html = renderToStaticMarkup(createElement(BrowserPane, { pageId: id, visible: true, focused: true, pageOverride: page }));
    expect(html).toMatch(/<button[^>]*aria-pressed="false"[^>]*disabled/);
    expect(html).toContain("Kayıtsız");
  });

  it("DÜŞÜK-5 regresyon: odak tarayıcı bölmesindeyken de bölme düğmeleri görünür ve etkindir", async () => {
    const { Terminals } = await import("../views/terminals/Terminals");
    const id = actions.openBrowserPage("https://docs.rs/tauri", { newTab: true })!;
    expect(useStore.getState().terminals).toEqual([]);
    // zustand sunucu render'ında başlangıç durumunu okur; canlı durumu görmesi için geçici olarak eşitle.
    const react = (await import("react")).default as unknown as { useSyncExternalStore: typeof useSyncExternalStore };
    const real = react.useSyncExternalStore;
    react.useSyncExternalStore = (sub, get) => real(sub, get, get);
    const spy = { mockRestore: () => { react.useSyncExternalStore = real; } };
    const html = renderToStaticMarkup(createElement(Terminals));
    spy.mockRestore();
    expect(html).toMatch(/<button[^>]*aria-label="Yan yana böl"/);
    expect(html).toMatch(/<button[^>]*aria-label="Alt alta böl"/);
    expect(html).not.toMatch(/<button[^>]*(?:disabled=""[^>]*aria-label="Yan yana böl"|aria-label="Yan yana böl"[^>]*disabled="")/);
    expect(id).toBeTruthy();
  });
});
