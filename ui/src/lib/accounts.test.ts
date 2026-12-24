import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, Agent, ProfileSummary, Terminal } from "./protocol.gen";
import { type Store, useStore } from "./store";
import {
  accountLabelForAgent,
  accountLabelForTerminal,
  accountsForTool,
  isTerminalRateLimited,
  showsLimit,
  nextAccountForTerminal,
  profileTool,
  resumeProfileForTerminal,
} from "./accounts";

const openCalls: Array<Record<string, unknown>> = [];
const continueCalls: Array<Record<string, unknown>> = [];

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      if (method === "terminal.continue") {
        continueCalls.push(params);
        return Promise.resolve({
          id: "term-cont", launch_id: "l-cont", project_id: "masa", profile: "claude-surdur", title: "Claude",
          cwd: "C:/repo", status: "running", started_at: 3, last_activity_at: 3,
          account_id: (params.account_id as string | null) ?? null, account_label: "Hesap 2",
          worktree_id: "p17-hesap", limit_reached: false,
        } satisfies Terminal);
      }
      if (method === "terminal.open") {
        openCalls.push(params);
        return Promise.resolve({
          id: "term-next",
          launch_id: "l-next",
          project_id: (params.project_id as string | null) ?? null,
          profile: String(params.profile ?? "claude"),
          title: "Claude",
          cwd: "C:/repo",
          status: "running",
          started_at: 2,
          last_activity_at: 2,
          account_id: (params.account_id as string | null) ?? null,
          account_label: params.account_id === "hesap2" ? "Hesap 2" : "Ana Hesap",
          worktree_id: (params.worktree_id as string | null) ?? null,
          limit_reached: false,
        } satisfies Terminal);
      }
      return Promise.resolve({});
    }),
  },
}));

vi.mock("../terminal/TerminalView", () => ({
  TerminalView: () => null,
}));

const { continuesElsewhere, continueWithNextAccount, openTerminal, resetAutoSwitchState } = await import("../app/actions");
const { AccountBadge, NextAccountButton } = await import("../components/AccountBadge");
const { LaunchPanel } = await import("../components/Launch");
const { HomeStrips } = await import("../views/home/HomeStrips");
const { ProjectPage } = await import("../views/projects/ProjectPage");
const { Settings } = await import("../views/settings/Settings");

const ACCOUNTS: AccountSummary[] = [
  { id: "ana", label: "Ana Hesap", tool: "claude", order: 1, uses_home_config: true },
  { id: "hesap2", label: "Hesap 2", tool: "claude", order: 2, uses_home_config: false },
  { id: "agy1", label: "Agy Tek", tool: "agy", order: 1, uses_home_config: true },
];

const mkTerminal = (overrides: Partial<Terminal> = {}): Terminal => ({
  id: "t1",
  launch_id: "l1",
  project_id: "masa",
  profile: "claude",
  title: "Claude",
  cwd: "C:/repo",
  status: "running",
  started_at: 1,
  last_activity_at: 1,
  account_id: "ana",
  account_label: "Ana Hesap",
  worktree_id: "p17-hesap",
  limit_reached: false,
  ...overrides,
});

const mkAgent = (overrides: Partial<Agent> = {}): Agent => ({
  session_id: "ag1",
  provider: "claude",
  state: "running",
  attention: false,
  confidence: "certain",
  project_id: "masa",
  terminal_id: "t1",
  subagents: 0,
  started_at: 1,
  updated_at: 1,
  ...overrides,
});

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  openCalls.length = 0;
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({
    accounts: ACCOUNTS,
    profiles: [
      { name: "claude", label: "Claude" },
      { name: "claude-devam", label: "Claude devam" },
      { name: "agy", label: "Antigravity" },
    ] satisfies ProfileSummary[],
    terminals: [mkTerminal()],
    agents: [mkAgent()],
    projects: [{ id: "masa", name: "Masa", folder: "C:/repo", workers: [] }],
    settings: {},
    selectedAccounts: {},
    terminalId: "t1",
  });
});

describe("accounts yardımcıları", () => {
  it("araca göre hesapları filtreler ve sıralar", () => {
    expect(profileTool("claude-devam")).toBe("claude");
    expect(profileTool("pwsh")).toBeNull();
    expect(accountsForTool(ACCOUNTS, "claude").map((a) => a.id)).toEqual(["ana", "hesap2"]);
    expect(accountsForTool(ACCOUNTS, "agy").map((a) => a.id)).toEqual(["agy1"]);
    expect(accountsForTool(ACCOUNTS, "codex")).toEqual([]);
  });

  it("terminal ve ajan için hesap etiketini ve limit durumunu çözer", () => {
    const t = mkTerminal();
    expect(accountLabelForTerminal(t, ACCOUNTS)).toBe("Ana Hesap");
    expect(accountLabelForAgent(mkAgent(), [t], ACCOUNTS)).toBe("Ana Hesap");
    // Tek hesap veya hesap yokken rozet etiketi üretilmez
    expect(accountLabelForTerminal(t, [])).toBeNull();
    expect(accountLabelForTerminal(t, [ACCOUNTS[0]])).toBeNull();
    expect(
      accountLabelForTerminal(
        mkTerminal({ profile: "agy", account_id: "agy1", account_label: "Agy Tek" }),
        ACCOUNTS,
      ),
    ).toBeNull();
    expect(isTerminalRateLimited(t, mkAgent())).toBe(false);
    expect(isTerminalRateLimited(mkTerminal({ limit_reached: true }), mkAgent())).toBe(true);
    expect(
      isTerminalRateLimited(t, mkAgent({ state: "error", error_reason: "rate_limit" })),
    ).toBe(true);
  });

  it("ekranda geçen limit yazısı, güncel ölçüm dolu değilken ve tur hatasızken uyarı göstermez", () => {
    const now = Date.now();
    const t = mkTerminal({ limit_reached: true, account_id: "ana" });
    const withUsage = (five: number | null, over = {}) => ACCOUNTS.map((a) => (a.id === "ana" ? { ...a, usage: { five_hour_pct: five, weekly_pct: 20, measured_at: now, stale: false, ...over } } : a));
    const show = (state: Agent["state"], accounts: AccountSummary[]) => showsLimit(t, mkAgent({ state }), accounts, now);
    expect([show("running", withUsage(40)), show("your_turn", withUsage(40))]).toEqual([false, false]);
    expect([show("error", withUsage(40)), show("your_turn", withUsage(97)), show("your_turn", withUsage(null))]).toEqual([true, true, true]);
    expect([show("running", withUsage(40, { stale: true })), show("running", withUsage(40, { measured_at: now - 3_600_000 })), show("running", ACCOUNTS)]).toEqual([true, true, true]);
    expect(showsLimit(t, undefined, withUsage(40), now)).toBe(true); // ajan izlenmiyor: yalnız ekrana bakılır
  });

  it("sıradaki hesabı ve claude-devam profilini seçer", () => {
    expect(nextAccountForTerminal(mkTerminal({ account_id: "ana" }), ACCOUNTS)?.id).toBe("hesap2");
    expect(nextAccountForTerminal(mkTerminal({ account_id: "hesap2" }), ACCOUNTS)?.id).toBe("ana");
    expect(nextAccountForTerminal(mkTerminal({ profile: "agy", account_id: "agy1" }), ACCOUNTS)).toBeNull();
    expect(resumeProfileForTerminal(mkTerminal(), useStore.getState().profiles)).toBe("claude-devam");
  });

  it("plan profili sürdürmede claude-plan-surdur'a gider, tam yetkili claude-devam'a yükselmez", () => {
    const withS = [
      { name: "claude", label: "Claude" },
      { name: "claude-devam", label: "Claude devam" },
      { name: "claude-plan-surdur", label: "Claude (plan, sürdür)", plan_mode: true },
      { name: "claude-plan-ilk", label: "Claude (plan)", plan_mode: true },
    ];
    expect(resumeProfileForTerminal({ profile: "claude-plan-ilk" }, withS)).toBe("claude-plan-surdur");
    expect(resumeProfileForTerminal({ profile: "claude-plan-surdur" }, withS)).toBe("claude-plan-surdur");
    const noS = withS.filter((p) => p.name !== "claude-plan-surdur");
    expect(resumeProfileForTerminal({ profile: "claude-plan-ilk" }, noS)).toBe("claude-plan-ilk");
    expect(resumeProfileForTerminal({ profile: "claude-plan-ilk" }, [])).toBe("claude-plan-surdur");
    expect(resumeProfileForTerminal({ profile: "claude-plan-ilk" }, [{ name: "claude", label: "Claude" }])).toBe("claude-plan-ilk");
  });
});

describe("continueWithNextAccount ve openTerminal", () => {
  it("openTerminal seçili account_id parametresini gönderir", async () => {
    await openTerminal("claude", { kind: "project", projectId: "masa" }, { accountId: "hesap2", worktreeId: "wt-1" });
    expect(openCalls).toHaveLength(1);
    expect(openCalls[0]).toMatchObject({
      profile: "claude",
      project_id: "masa",
      worktree_id: "wt-1",
      account_id: "hesap2",
    });
  });

  it("P26: limit dolduğunda daemon terminal.continue ile sıradaki hesapta sürdürür (oturum taşıma daemon'da)", async () => {
    continueCalls.length = 0;
    const next = await continueWithNextAccount("t1");
    expect(next?.account_id).toBe("hesap2");
    expect(openCalls).toHaveLength(0);
    expect(continueCalls).toEqual([{ id: "t1", account_id: "hesap2" }]);
    // İş öteki terminalde sürerken öneri gizli; o terminal kapanınca yine sunulur
    const nextId = next?.id ?? "";
    expect(continuesElsewhere("t1", [{ id: nextId, status: "running" }])).toBe(true);
    expect(continuesElsewhere("t1", [{ id: nextId, status: "exited" }])).toBe(false);
    expect(continuesElsewhere("t2", [{ id: nextId, status: "running" }])).toBe(false);
    resetAutoSwitchState();
  });
});

describe("P17 UI bileşenleri", () => {
  it("AccountBadge ve NextAccountButton limit durumuna göre render olur", () => {
    const badgeHtml = renderToStaticMarkup(createElement(AccountBadge, { label: "Hesap 2" }));
    expect(badgeHtml).toContain("account-badge");
    expect(badgeHtml).toContain("Hesap 2");

    const normalBtn = renderToStaticMarkup(
      createElement(NextAccountButton, { terminal: mkTerminal(), agent: mkAgent() }),
    );
    expect(normalBtn).toBe("");

    const limitedBtn = renderToStaticMarkup(
      createElement(NextAccountButton, { terminal: mkTerminal({ limit_reached: true }), agent: mkAgent() }),
    );
    expect(limitedBtn).toContain("Sıradaki hesapla devam et (Hesap 2)");
  });

  it("LaunchPanel limitli terminal varken sıradaki hesap çubuğunu gösterir", () => {
    syncStore({ terminals: [mkTerminal({ limit_reached: true })] });
    const html = renderToStaticMarkup(
      createElement(LaunchPanel, { fixed: { kind: "project", projectId: "masa" } }),
    );
    expect(html).toContain("Ana Hesap · Masa");
    expect(html).toContain('aria-label="Claude hesabı seç"');
    expect(html).toContain("limit-switch-bar");
    expect(html).toContain("limit doldu");
    expect(html).toContain("Sıradaki hesapla devam et (Hesap 2)");
  });

  it("LaunchPanel araçta <=1 hesap varken hesap seçici açmaz", () => {
    syncStore({
      accounts: [{ id: "tek", label: "Tek Claude", tool: "claude", order: 1, uses_home_config: true }],
      terminals: [],
      agents: [],
    });
    const html = renderToStaticMarkup(
      createElement(LaunchPanel, { fixed: { kind: "project", projectId: "masa" } }),
    );
    expect(html).not.toContain("launch-accounts");
  });

  it("Settings hesap listesini ve hesap ekleme formunu gösterir", () => {
    const html = renderToStaticMarkup(createElement(Settings, { tab: "hesaplar" as const }));
    expect(html).toContain("AI hesapları");
    expect(html).toContain("Ana Hesap");
    expect(html).toContain("Hesap 2");
    expect(html).toContain("Ekle ve giriş yap");
    expect(html).toContain("aria-label=\"Hesap adı\"");
    expect(html).toContain("Kullanım yüzdesi her hesabın");
    expect(html).not.toContain("ana hesap");
  });

  it("HomeStrips ve ProjectPage çoklu hesapta rozeti ve limit geçiş düğmesini bağlar, tek hesapta gizler", () => {
    syncStore({
      projectId: "masa",
      accounts: ACCOUNTS,
      terminals: [mkTerminal({ limit_reached: true })],
      agents: [mkAgent()],
    });
    const stripsMulti = renderToStaticMarkup(createElement(HomeStrips));
    expect(stripsMulti).toContain("account-badge");
    expect(stripsMulti).toContain("Ana Hesap");
    expect(stripsMulti).toContain("Sıradaki hesapla devam et (Hesap 2)");

    const projMulti = renderToStaticMarkup(createElement(ProjectPage));
    expect(projMulti).toContain("account-badge");
    expect(projMulti).toContain("Ana Hesap");

    // Tek hesap veya hesap yokken rozet görünmez
    syncStore({
      projectId: "masa",
      accounts: [ACCOUNTS[0]],
      terminals: [mkTerminal({ limit_reached: false })],
      agents: [mkAgent()],
    });
    const stripsSingle = renderToStaticMarkup(createElement(HomeStrips));
    expect(stripsSingle).not.toContain("account-badge");
    expect(stripsSingle).not.toContain("Sıradaki hesapla devam et");

    const projSingle = renderToStaticMarkup(createElement(ProjectPage));
    expect(projSingle).not.toContain("account-badge");
  });
});
