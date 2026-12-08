// Daemon başlatma hatasının arayüze taşınması, tek başlatma düğmesi (Codex dahil) ve canlı hesap adı.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, Agent, Terminal } from "./protocol.gen";
import { type Store, useStore } from "./store";
import { accountLabelForTerminal, profileUnavailable } from "./accounts";
import { parseStartError } from "./daemon";
import { isStarting } from "./startup";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})), retryNow: vi.fn() } }));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { LaunchPanel, SideNewButton } = await import("../components/Launch");
const { OfflineScreen } = await import("../components/ConnectionScreens");

const ACC: AccountSummary[] = [
  { id: "claude-ana", label: "Ana", tool: "claude", order: 1, uses_home_config: true, launch_default: false, logged_in: true },
  { id: "hesap2", label: "Okul", tool: "claude", order: 2, uses_home_config: false, launch_default: true, logged_in: null },
  { id: "codex-ana", label: "Ana", tool: "codex", order: 1, uses_home_config: true, launch_default: true, logged_in: false },
];

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({
    accounts: ACC,
    profiles: [
      { name: "claude", label: "Claude" }, { name: "pwsh", label: "PowerShell" },
      { name: "codex", label: "Codex", available: true }, { name: "codex-giris", label: "Codex (giriş)", available: true },
    ],
    terminals: [] as Terminal[], agents: [] as Agent[],
    projects: [{ id: "masa", name: "Masa", folder: "C:/repo", workers: [] }],
    selectedAccounts: {}, launchTarget: { kind: "chief" }, conn: "offline", startError: null,
  });
});

describe("daemon başlatma hatası", () => {
  it("kabuğun yapılandırılmış hatası okunur; kuyruk 20 satırla sınırlı", () => {
    const tail = Array.from({ length: 30 }, (_, i) => `satır ${i}`);
    const e = parseStartError({ reason: " Python ortamı bulunamadı ", log_path: "C:/Kullanıcı Ş/masa/data/logs/daemon-start.log", tail });
    expect(e.reason).toBe("Python ortamı bulunamadı");
    expect(e.logPath).toContain("Kullanıcı Ş");
    expect(e.tail).toHaveLength(20);
    expect(e.tail[0]).toBe("satır 10");
  });

  it("düz metin, boş ve bozuk yük güvenli yoruma düşer", () => {
    expect(parseStartError("eski kabuk iletisi")).toEqual({ reason: "eski kabuk iletisi", logPath: null, tail: [] });
    expect(parseStartError(null).reason).toContain("neden bildirmedi");
    expect(parseStartError({ reason: "", tail: "x" }).reason).toContain("neden bildirmedi");
    expect(parseStartError({ reason: "x", tail: [1, "a", null] }).tail).toEqual(["a"]);
  });

  it("kesin neden geldiyse başlatılıyor ekranı beklenmez; tarayıcıda davranış aynı", () => {
    expect(isStarting("connecting", false, 100, true, false)).toBe(true);
    expect(isStarting("offline", false, 100, true, true)).toBe(false);
    expect(isStarting("connecting", false, 100, true, true)).toBe(false);
    expect(isStarting("connecting", false, 100, false, false)).toBe(false); // Tauri dışı: "Bağlanıyor"
  });

  it("hata ekranı neden, stderr kuyruğu, günlük yolu ve Tekrar dene gösterir", () => {
    syncStore({
      startError: { reason: "Daemon açılırken kapandı (çıkış kodu 1).", logPath: "C:/a b/daemon-start.log", tail: ["Traceback", "<script>x</script>"] },
    });
    const html = renderToStaticMarkup(createElement(OfflineScreen));
    expect(html).toContain("Purrdesk başlatılamadı");
    expect(html).toContain("Daemon açılırken kapandı (çıkış kodu 1).");
    expect(html).toContain("Traceback\n&lt;script&gt;x&lt;/script&gt;"); // metin olarak basılır
    expect(html).toContain("C:/a b/daemon-start.log");
    expect(html).toContain("Tekrar dene");
  });

  it("neden yoksa eski metin kalır", () => {
    const html = renderToStaticMarkup(createElement(OfflineScreen));
    expect(html).toContain("Daemon çalışmıyor");
    expect(html).not.toContain("start-tail");
  });
});

describe("tek başlatma düğmesi", () => {
  it("ana ekran satırı ve boş sayfa kartları aynı bileşen: çok hesapta ok, tek hesapta yok", () => {
    for (const el of [createElement(LaunchPanel), createElement(LaunchPanel, { row: true })]) {
      const html = renderToStaticMarkup(el);
      expect(html).toContain('aria-label="Claude hesabı seç"');
      expect(html).not.toContain('aria-label="Codex hesabı seç"');
      expect(html).not.toContain('aria-label="PowerShell hesabı seç"');
    }
    expect(renderToStaticMarkup(createElement(LaunchPanel, { row: true }))).toContain('aria-label="Başlatma hedefi"');
  });

  it("P26: sol çubukta dört yinelenen düğme yerine tek Yeni terminal düğmesi", () => {
    const html = renderToStaticMarkup(createElement(SideNewButton));
    expect(html).toContain('aria-label="Yeni terminal"');
    expect(html).not.toContain("Claude");
  });

  it("codex PATH'te yoksa Codex düğmesi pasif ve ipucu taşır", () => {
    syncStore({ profiles: [{ name: "claude", label: "Claude" }, { name: "codex", label: "Codex", available: false }] });
    const html = renderToStaticMarkup(createElement(LaunchPanel));
    expect(html).toMatch(/<button type="button" class="launch-btn" disabled="" title="Codex komutu bulunamadı \(PATH\)/);
    expect(html).toContain("Codex kurulu değil");
  });

  it("codex varken Codex düğmesi etkin", () => {
    syncStore({ accounts: ACC.map((a) => (a.tool === "codex" ? { ...a, logged_in: true } : a)) });
    const html = renderToStaticMarkup(createElement(LaunchPanel));
    expect(html).toMatch(/<button type="button" class="launch-btn" title="Codex · Şef olarak">/);
  });

  it("P26: girişi olmayan hesapta düğme 'Giriş gerekli' der ve etkin kalır (tek tık giriş)", () => {
    const html = renderToStaticMarkup(createElement(LaunchPanel));
    expect(html).toMatch(/<button type="button" class="launch-btn" title="Ana: giriş yapılmamış[^"]*" data-login="true">/);
    expect(html).toContain("Giriş gerekli");
  });

  it("profileUnavailable: eski daemon (boş liste) yalnız Codex'i kapatır", () => {
    expect(profileUnavailable([], "claude")).toBeNull();
    expect(profileUnavailable([], "codex")).toContain("tanımlı değil");
    expect(profileUnavailable([{ name: "codex", label: "Codex", available: true }], "codex")).toBeNull();
  });
});

describe("canlı hesap adı", () => {
  it("açık terminalin rozeti yeniden adlandırmayı izler; silinen hesapta açılıştaki ad kalır", () => {
    const term = { account_id: "hesap2", account_label: "Okul", profile: "claude" };
    expect(accountLabelForTerminal(term, ACC)).toBe("Okul");
    const renamed = ACC.map((a) => (a.id === "hesap2" ? { ...a, label: "İş" } : a));
    expect(accountLabelForTerminal(term, renamed)).toBe("İş");
    const removed = [...ACC.filter((a) => a.id !== "hesap2"), { ...ACC[0], id: "hesap3", label: "Üç", order: 3 }];
    expect(accountLabelForTerminal(term, removed)).toBe("Okul");
  });
});
