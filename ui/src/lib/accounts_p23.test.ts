// P23: giriş durumu, kalıcı varsayılan hesap, sil/adlandır eylemleri, Ayarlar ve proje sayfası hesap seçimi.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, Agent, Terminal } from "./protocol.gen";
import { type Store, useStore } from "./store";
import { ADDABLE_TOOLS, defaultAccountId, loginProfileFor, loginStatus } from "./accounts";

const calls: Array<{ method: string; params: Record<string, unknown> }> = [];
let nextResult: unknown = {};
let nextError: Error | null = null;

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (nextError) return Promise.reject(nextError);
      if (method === "terminal.open") {
        return Promise.resolve({
          id: "term-login", launch_id: "l", project_id: (params.project_id as string | null) ?? null,
          profile: String(params.profile), title: "Giriş", cwd: "C:/", status: "running", started_at: 1,
          last_activity_at: 1, account_id: (params.account_id as string | null) ?? null, account_label: null,
          worktree_id: null, limit_reached: false,
        } satisfies Terminal);
      }
      return Promise.resolve(nextResult);
    }),
  },
}));

vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const actions = await import("../app/actions");
const { Settings } = await import("../views/settings/Settings");
const { ProjectPage } = await import("../views/projects/ProjectPage");
const { LaunchPanel } = await import("../components/Launch");

const ACC: AccountSummary[] = [
  { id: "claude-ana", label: "Ana", tool: "claude", order: 1, uses_home_config: true, launch_default: false, logged_in: true },
  { id: "hesap2", label: "Okul", tool: "claude", order: 2, uses_home_config: false, launch_default: true, logged_in: null },
  { id: "codex-ana", label: "Ana", tool: "codex", order: 1, uses_home_config: true, launch_default: true, logged_in: false },
];

const mkTerminal = (o: Partial<Terminal> = {}): Terminal => ({
  id: "t1", launch_id: "l1", project_id: "masa", profile: "claude", title: "Claude", cwd: "C:/repo",
  status: "running", started_at: 1, last_activity_at: 1, account_id: "hesap2", account_label: "Okul",
  worktree_id: null, limit_reached: false, ...o,
});

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  calls.length = 0;
  nextResult = {};
  nextError = null;
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({
    accounts: ACC,
    profiles: [{ name: "claude", label: "Claude" }, { name: "pwsh", label: "PowerShell" }],
    terminals: [mkTerminal()],
    agents: [] as Agent[],
    projects: [{ id: "masa", name: "Masa", folder: "C:/repo", workers: [] }],
    settings: {},
    selectedAccounts: {},
    terminalId: "t1",
    notice: "",
  });
});

describe("P23 yardımcıları", () => {
  it("varsayılan hesap: oturum seçimi → kalıcı varsayılan → ilk; geçersiz seçim yok sayılır", () => {
    expect(defaultAccountId(ACC, "claude")).toBe("hesap2");
    expect(defaultAccountId(ACC, "claude", { claude: "claude-ana" })).toBe("claude-ana");
    expect(defaultAccountId(ACC, "claude", { claude: "silinmis" })).toBe("hesap2");
    const noFlag = ACC.map((a) => ({ ...a, launch_default: false }));
    expect(defaultAccountId(noFlag, "claude")).toBe("claude-ana");
    expect(defaultAccountId(ACC, "agy")).toBeNull();
    expect(defaultAccountId(ACC, null)).toBeNull();
  });

  it("giriş durumu metinleri yanıltmaz: null 'gerekebilir', false 'gerekli', agy bilinmiyor", () => {
    expect(loginStatus({ tool: "claude", logged_in: true })).toMatchObject({ text: "Girişli", canLogin: false });
    expect(loginStatus({ tool: "codex", logged_in: false })).toMatchObject({ text: "Giriş yok", canLogin: true, action: "Giriş yap" });
    expect(loginStatus({ tool: "claude", logged_in: null })).toMatchObject({ text: "Belirsiz", canLogin: true, action: "Girişi dene" });
    expect(loginStatus({ tool: "claude" })).toMatchObject({ state: "unknown" });
    expect(loginStatus({ tool: "agy", logged_in: null })).toMatchObject({ canLogin: false });
  });

  it("giriş profili daemon ile aynı: profil yoksa PowerShell", () => {
    const profiles = [{ name: "claude", label: "C" }, { name: "pwsh", label: "P" }];
    expect(loginProfileFor("claude", profiles)).toBe("claude");
    expect(loginProfileFor("codex", profiles)).toBe("pwsh");
    // P24: Codex girişi `codex login` profiliyle; komut PATH'te yoksa (available=false) düz PowerShell
    expect(loginProfileFor("codex", [...profiles, { name: "codex-giris", label: "X" }])).toBe("codex-giris");
    expect(loginProfileFor("codex", [...profiles, { name: "codex-giris", label: "X", available: false }])).toBe("pwsh");
    expect(loginProfileFor("claude", [{ name: "pwsh", label: "P" }])).toBe("pwsh");
    expect(loginProfileFor("claude", [])).toBe("claude");
  });

  it("Antigravity hesap ekleme listesinde yok", () => {
    expect(ADDABLE_TOOLS).toEqual(["claude", "codex"]);
  });
});

describe("P23 eylemleri", () => {
  it("adlandır, varsayılan yap, sil daemon'a gider ve depoyu günceller", async () => {
    const after = ACC.filter((a) => a.id !== "hesap2");
    nextResult = { accounts: ACC.map((a) => (a.id === "hesap2" ? { ...a, label: "İş" } : a)) };
    await actions.renameAccount("hesap2", "  İş  ");
    expect(calls.at(-1)).toEqual({ method: "account.rename", params: { id: "hesap2", label: "İş" } });
    expect(useStore.getState().accounts.find((a) => a.id === "hesap2")?.label).toBe("İş");

    nextResult = { accounts: ACC };
    await actions.setDefaultAccount("claude-ana", "claude");
    expect(calls.at(-1)?.method).toBe("account.set_default");
    expect(useStore.getState().selectedAccounts.claude).toBe("claude-ana");

    nextResult = { accounts: after };
    useStore.setState({ selectedAccounts: { claude: "hesap2", codex: "codex-ana" } });
    await actions.removeAccount("hesap2");
    expect(calls.at(-1)).toEqual({ method: "account.remove", params: { id: "hesap2" } });
    expect(useStore.getState().accounts.map((a) => a.id)).toEqual(["claude-ana", "codex-ana"]);
    expect(useStore.getState().selectedAccounts).toEqual({ codex: "codex-ana" });
  });

  it("hata depoyu değiştirmez ve üst katmana gider", async () => {
    nextError = Object.assign(new Error("bu araçta 'Ana' adlı bir hesap zaten var"), { code: "bad_request" });
    await expect(actions.renameAccount("hesap2", "ana")).rejects.toThrow("zaten var");
    expect(useStore.getState().accounts).toBe(ACC);
  });

  it("refreshAccounts: geçersiz yanıt ve hata listeyi bozmaz", async () => {
    nextResult = {};
    await actions.refreshAccounts();
    expect(useStore.getState().accounts).toBe(ACC);
    nextError = new Error("bağlantı yok");
    await actions.refreshAccounts();
    expect(useStore.getState().accounts).toBe(ACC);
    nextError = null;
    nextResult = { accounts: [ACC[0]] };
    await actions.refreshAccounts();
    expect(useStore.getState().accounts.map((a) => a.id)).toEqual(["claude-ana"]);
  });

  it("giriş yap: hesabın ortamıyla giriş terminali açılır", async () => {
    await actions.loginAccount("codex-ana", "codex");
    expect(calls.find((c) => c.method === "terminal.open"))
      .toMatchObject({ params: { profile: "pwsh", account_id: "codex-ana" } });
  });

  it("ekleme uyarısı (junction kopyaya düştü) üst çubuğa yazılır", async () => {
    nextResult = { account_id: "hesap3", accounts: ACC, login_profile: "claude", warnings: ["Bağlantı kurulamadı, kopyalandı: skills."] };
    await actions.addAccount("claude", "Yeni");
    expect(useStore.getState().notice).toContain("kopyalandı");
  });
});

describe("P23 arayüzü", () => {
  it("Ayarlar: giriş rozetleri, Giriş yap, Ana için Sil yok, agy ekleme seçeneği yok", () => {
    const html = renderToStaticMarkup(createElement(Settings, { tab: "hesaplar" as const }));
    expect(html).toContain(">Girişli<");
    expect(html).toContain("Girişi dene");
    expect(html).toContain(">Giriş yok<");
    expect((html.match(/>Giriş yap</g) ?? []).length).toBe(1); // codex-ana (gerekli); hesap2 (belirsiz) "Girişi dene"
    expect((html.match(/>Sil</g) ?? []).length).toBe(1); // yalnız ayrı dizinli hesap2
    expect((html.match(/>Yeniden adlandır</g) ?? []).length).toBe(3); // Ana dahil
    expect(html).toContain("Varsayılan yap"); // claude-ana (claude'da iki hesap var)
    expect(html).not.toContain('<option value="agy">');
    expect(html).toContain("Antigravity çoklu hesap henüz desteklenmiyor");
  });

  it("LaunchPanel tek tık kalıcı varsayılan hesabı gösterir, çok hesapta yanında hesap oku var", () => {
    syncStore({ terminals: [] });
    const html = renderToStaticMarkup(createElement(LaunchPanel, { fixed: { kind: "project", projectId: "masa" } }));
    expect(html).toContain('<span class="meta">Okul · Masa</span>');
    expect(html).toContain('aria-label="Claude hesabı seç"');
    expect(html).not.toContain('aria-label="Codex hesabı seç"'); // tek hesap: ok yok
  });

  it("proje sayfası aynı başlatma düğmesini kullanır: varsayılan hesap görünür, çok hesapta ok", () => {
    syncStore({ projectId: "masa" });
    const html = renderToStaticMarkup(createElement(ProjectPage));
    expect(html).toContain('data-variant="chip" data-multi="true"');
    expect(html).toContain('<span class="faint"> · Okul</span>');
    expect(html).toContain('aria-label="Claude hesabı seç"');
    expect(html).not.toContain('aria-label="Codex hesabı seç"'); // tek hesap: ok yok
  });
});
