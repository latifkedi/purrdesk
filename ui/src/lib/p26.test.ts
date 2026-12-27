// P26: hesap e-postası ve kullanım gösterimi, yeniden adlandırma yayılımı, otomatik geçiş eşiği ve döngü koruması,
// ana ekran tek liste / Bitenler, Desktop ve Şef etiketi, görev kısaltma, Yeni menüsü.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccountSummary, AccountUsage, Agent, AttentionItem, Project, Terminal } from "./protocol.gen";
import { type Store, useStore } from "./store";
import { accountLabelForTerminal, isAccountFull, limitFor, nextAccountForTerminal, usageAge, usagePeak } from "./accounts";
import { isClosedTaskStatus, shortTitle, taskProjectName } from "./format";

const calls: Array<{ method: string; params: Record<string, unknown> }> = [];
let continueImpl: ((params: Record<string, unknown>) => Promise<unknown>) | null = null;

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "terminal.continue") {
        if (continueImpl) return continueImpl(params);
        const acc = String(params.account_id);
        return Promise.resolve({
          id: `cont-${acc}`, launch_id: "l", project_id: null, profile: "claude-surdur", title: "Claude", cwd: "C:/",
          status: "running", started_at: 1, last_activity_at: 1, account_id: acc, account_label: acc.toUpperCase(),
          worktree_id: null, limit_reached: false,
        } satisfies Terminal);
      }
      return Promise.resolve({});
    }),
  },
}));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const actions = await import("../app/actions");
const { Settings } = await import("../views/settings/Settings");
const { NewMenu } = await import("../components/Launch");
const { LimitPill } = await import("../components/LimitPill");
const { buildStripRows } = await import("../views/home/HomeStrips");

const mkUse = (five: number | null, week = 0, extra: Partial<AccountUsage> = {}): AccountUsage =>
  ({ five_hour_pct: five, weekly_pct: week, stale: false, measured_at: 1_000_000, ...extra });

const ACC: AccountSummary[] = [
  { id: "a", label: "Ana", tool: "claude", order: 1, uses_home_config: false, launch_default: true, logged_in: true,
    email: "ana@example.com", usage: mkUse(97) },
  { id: "b", label: "Deniz", tool: "claude", order: 2, uses_home_config: true, launch_default: false, logged_in: true,
    email: "deniz@example.com", usage: mkUse(10, 20) },
  { id: "c", label: "Hesap B", tool: "claude", order: 3, uses_home_config: false, launch_default: false, logged_in: false,
    email: null, usage: null },
];

const mkTerminal = (o: Partial<Terminal> = {}): Terminal => ({
  id: "t1", launch_id: "l1", project_id: null, profile: "claude", title: "claude · Şef", cwd: "C:/code/yonetim",
  status: "running", started_at: 1, last_activity_at: 1, account_id: "a", account_label: "Ana",
  worktree_id: null, limit_reached: true, ...o,
});

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  calls.length = 0;
  continueImpl = null;
  actions.resetAutoSwitchState();
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({
    accounts: ACC, accountSwitch: { auto: true, threshold_pct: 95, caps: {} }, terminals: [mkTerminal()],
    agents: [] as Agent[], attention: [], projects: [], profiles: [{ name: "claude", label: "Claude" }],
    selectedAccounts: {}, launchTarget: { kind: "chief" }, notice: "", view: "home", launchOpen: false,
    settings: {}, limit: null,
  });
});

describe("otomatik geçiş: eşik, tavan, giriş, döngü", () => {
  it("dolu ve girişsiz hesap atlanır; tavan eşikten küçükse o geçerli", () => {
    const sw = { auto: true, threshold_pct: 95, caps: { b: 15 } };
    expect(limitFor(sw, "b")).toBe(15);
    expect(limitFor(sw, "a")).toBe(95);
    expect(usagePeak(mkUse(10, 20))).toBe(20);
    expect(isAccountFull(ACC[1], sw)).toBe(true);
    expect(nextAccountForTerminal(mkTerminal(), ACC, { sw })).toBeNull(); // b tavanda, c girişsiz
    expect(nextAccountForTerminal(mkTerminal(), ACC, { sw: { ...sw, caps: {} } })?.id).toBe("b");
    expect(nextAccountForTerminal(mkTerminal(), ACC)?.id).toBe("b"); // seçenek yoksa eski davranış
  });

  it("veri yoksa hesap dolu sayılmaz (uydurma yok)", () => {
    expect(usagePeak(null)).toBeNull();
    expect(isAccountFull(ACC[2], { auto: true, threshold_pct: 1, caps: {} })).toBe(false);
    expect(usageAge(null, 0)).toBe("veri yok");
  });

  it("limit dolan terminal onaysız sıradaki hesapta sürer; aynı terminal ikinci kez geçmez", async () => {
    const opened = await actions.autoSwitchTerminal("t1");
    expect(opened?.account_id).toBe("b");
    expect(calls.filter((c) => c.method === "terminal.continue")).toEqual([
      { method: "terminal.continue", params: { id: "t1", account_id: "b" } },
    ]);
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    expect(useStore.getState().notice).toContain("otomatik devam");
  });

  it("zincir döngü kurmaz: a→b sonrası b dolunca a'ya (ya da girişsiz c'ye) dönülmez", async () => {
    const free = ACC.map((x) => ({ ...x, usage: mkUse(1), logged_in: true }));
    syncStore({ accounts: free });
    const first = await actions.autoSwitchTerminal("t1");
    expect(first?.account_id).toBe("b");
    syncStore({ terminals: [mkTerminal(), { ...first!, limit_reached: true }] });
    const second = await actions.autoSwitchTerminal(first!.id);
    expect(second?.account_id).toBe("c");
    syncStore({ terminals: [mkTerminal(), { ...second!, limit_reached: true }] });
    expect(await actions.autoSwitchTerminal(second!.id)).toBeNull(); // a ve b zincirde
    expect(useStore.getState().notice).toContain("uygun hesap yok");
  });

  it("bırakılan hesabın limiti sıfırlandıysa zincirde olsa da ona dönülür (iki hesaplı uzun oturum)", async () => {
    const now = Date.now();
    vi.useFakeTimers({ now });
    const two = (a: AccountUsage, b: AccountUsage) => [{ ...ACC[0], usage: a }, { ...ACC[1], usage: b }];
    syncStore({ accounts: two(mkUse(100, 40, { five_hour_resets_at: now + 3_600_000 }), mkUse(1)) });
    const first = await actions.autoSwitchTerminal("t1");
    expect(first?.account_id).toBe("b");
    // b, a sıfırlanmadan dolarsa geri dönülmez; sıfırlanınca dönülür
    syncStore({ accounts: two(mkUse(0), mkUse(100, 40, { five_hour_resets_at: now + 9_000_000 })), terminals: [mkTerminal(), { ...first!, limit_reached: true }] });
    expect(await actions.autoSwitchTerminal(first!.id)).toBeNull();
    vi.setSystemTime(now + 3_600_000 + 61_000);
    expect((await actions.autoSwitchTerminal(first!.id))?.account_id).toBe("a");
    vi.useRealTimers();
  });

  it("arayüz yeniden yüklenince limiti dolu eski terminal ikinci kez geçirilmez", async () => {
    const store = new Map<string, string>();
    Object.assign(window, { localStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) } });
    expect(await actions.autoSwitchTerminal("t1")).not.toBeNull();
    actions.resetAutoSwitchState(); // sayfa yenilendi: bellek boş, depolama duruyor
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    expect(calls.filter((c) => c.method === "terminal.continue")).toHaveLength(1);
  });

  it("uygun hesap yokken bir kez bildirir; hesap boşalınca geçer", async () => {
    syncStore({ accountSwitch: { auto: true, threshold_pct: 95, caps: { b: 15 } } });
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    expect(useStore.getState().notice).toContain("uygun hesap yok");
    syncStore({ notice: "" });
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    expect(useStore.getState().notice).toBe("");
    syncStore({ accountSwitch: { auto: true, threshold_pct: 95, caps: {} } });
    expect((await actions.autoSwitchTerminal("t1"))?.account_id).toBe("b");
  });

  it("tek hesap / tümü dolu: geçiş yok, yalnız bildirim", async () => {
    syncStore({ accounts: [ACC[0]] });
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    expect(calls.some((c) => c.method === "terminal.continue")).toBe(false);
  });

  it("terminal.continue hata verince terminal işaretlenmez; sonraki denemede geçiş yapılır", async () => {
    continueImpl = () => Promise.reject(new Error("geçici hata"));
    expect(await actions.autoSwitchTerminal("t1")).toBeNull();
    continueImpl = null;
    const opened = await actions.autoSwitchTerminal("t1");
    expect(opened?.account_id).toBe("b");
    expect(calls.filter((c) => c.method === "terminal.continue")).toHaveLength(2);
  });

  it("aynı terminal için eşzamanlı iki istek tek terminal.continue gönderir, ikisi de aynı terminali alır", async () => {
    let release: (t: Terminal) => void = () => undefined;
    continueImpl = (params) => new Promise((resolve) => {
      const acc = String(params.account_id);
      release = (t) => resolve(t);
      void acc;
    });
    const p1 = actions.autoSwitchTerminal("t1");
    const p2 = actions.autoSwitchTerminal("t1");
    await Promise.resolve();
    expect(calls.filter((c) => c.method === "terminal.continue")).toHaveLength(1);
    release(mkTerminal({ id: "cont-b", account_id: "b", account_label: "Deniz", limit_reached: false }));
    const [a, b] = await Promise.all([p1, p2]);
    expect(a).toBe(b);
    expect(a?.account_id).toBe("b");
  });
});

describe("hesap adı, e-posta ve kullanım gösterimi", () => {
  it("Ayarlar: e-posta ikinci satırda, 'ana hesap' sabit metni yok, kullanım ve geçiş bölümü var", () => {
    const html = renderToStaticMarkup(createElement(Settings, { tab: "hesaplar" as const }));
    expect(html).toContain("deniz@example.com");
    expect(html).not.toContain("ana hesap");
    expect(html).toContain("Otomatik hesap geçişi");
    expect(html).toContain("limit dolu"); // Ana %97
    expect(html).toContain("Kullanım: veri yok");
  });

  it("yeniden adlandırma açık terminal rozetine canlı yansır", () => {
    const renamed = ACC.map((x) => (x.id === "a" ? { ...x, label: "Ada" } : x));
    expect(accountLabelForTerminal(mkTerminal(), renamed)).toBe("Ada");
  });

  it("limit göstergesi varsayılan hesabın değerini ve tüm hesap listesini verir; veri yoksa soluk nötr düğme kalır", () => {
    const html = renderToStaticMarkup(createElement(LimitPill));
    expect(html).toContain("Ana");
    expect(html).toContain("97");
    syncStore({ accounts: ACC.map((x) => ({ ...x, usage: null })), limit: null });
    const empty = renderToStaticMarkup(createElement(LimitPill));
    expect(empty).toContain('data-empty="true"');
    expect(empty).toContain("veri yok");
  });
});

describe("ana ekran şeridi: tek kayıt, bitenler, Desktop, Şef", () => {
  const term = new Map<string, Terminal>([["t1", mkTerminal({ limit_reached: false })]]);
  const projects = new Map<string, Project>();
  const ag = (o: Partial<Agent>): Agent => ({
    session_id: "s1", provider: "claude", state: "your_turn", attention: true, confidence: "certain",
    terminal_id: "t1", project_id: null, subagents: 0, started_at: 1, updated_at: 2, ...o,
  });

  it("dikkat isteyen ajan listede bir kez ve rozetli; Şef terminali 'Şef' adını alır", () => {
    const att: AttentionItem[] = [{ session_id: "s1", state: "your_turn", since: 5, terminal_id: "t1" }];
    const { live, finished } = buildStripRows([ag({})], att, term, projects, new Map());
    expect(live).toHaveLength(1);
    expect(live[0].attention?.session_id).toBe("s1");
    expect(live[0].row.name).toBe("Şef");
    expect(finished).toHaveLength(0);
  });

  it("biten ve kesilenler Bitenler'e gider, Temizle ile gizlenir", () => {
    const agents = [ag({ session_id: "e1", state: "ended", attention: false }),
      ag({ session_id: "i1", state: "interrupted", attention: false, terminal_id: "yok" })];
    const r = buildStripRows(agents, [], term, projects, new Map());
    expect(r.live).toHaveLength(0);
    expect(r.finished.map((x) => x.key).sort()).toEqual(["e1", "i1"]);
    expect(buildStripRows(agents, [], term, projects, new Map(), new Set(["e1", "i1"])).finished).toHaveLength(0);
  });

  it("Claude Desktop oturumu 'Purrdesk dışı' değil 'Desktop' rozetli", () => {
    const r = buildStripRows([ag({ session_id: "d1", terminal_id: null, desktop: true, attention: false, state: "running" })],
      [], term, projects, new Map());
    expect(r.live[0].row.badge).toBe("Desktop");
    expect(r.live[0].row.name).toContain("Claude Desktop");
  });
});

describe("görev panosu metni", () => {
  it("ilk cümle ve 120 karakter sınırı; kapalı durumlar; wiki bağlantılı proje adı", () => {
    expect(shortTitle("Kısa görev başlığı. İkinci cümle uzun uzun.")).toEqual({ text: "Kısa görev başlığı.", cut: true });
    const long = "a".repeat(300);
    expect(shortTitle(long).text).toHaveLength(120);
    expect(shortTitle("Tek parça").cut).toBe(false);
    expect(isClosedTaskStatus("**bitti** + push")).toBe(true);
    expect(isClosedTaskStatus("Birleşti abc")).toBe(true);
    expect(isClosedTaskStatus("iptal")).toBe(true);
    expect(isClosedTaskStatus("test bekliyor")).toBe(false);
    expect(taskProjectName("[[Masa|masa projesi]]")).toBe("masa projesi");
    expect(taskProjectName("[[Masa]]")).toBe("Masa");
  });
});

describe("Yeni menüsü", () => {
  it("kapalıyken tek düğme; açıkken hedef araması, ajanlar ve hesap oku", () => {
    expect(renderToStaticMarkup(createElement(NewMenu))).not.toContain("new-pop");
    syncStore({ launchOpen: true, projects: [{ id: "masa", name: "Masa", workers: [] }] });
    const html = renderToStaticMarkup(createElement(NewMenu));
    expect(html).toContain('aria-label="Hedef ara"');
    expect(html).toContain("Masa");
    expect(html).toContain('aria-label="Claude hesabı seç"');
    expect(html).toContain("Ctrl+Shift+T");
  });
});
