import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";
import {
  agentActionHint,
  agentDisplayName,
  agentToolLabel,
  describeAgentRow,
  folderBasename,
  formatStartClock,
  projectDisplayName,
  readTabNames,
  sortAgents,
} from "../../lib/agents";
import {
  RECENT_PROJECT_LIMIT,
  formatShortDate,
  projectLastChangedMs,
  readShowAllProjects,
  recentProjects,
  selectVisibleProjects,
  writeShowAllProjects,
} from "../../lib/projects";
import type { Agent, Project, Terminal } from "../../lib/protocol.gen";

const mkProject = (id: string, name: string, over: Partial<Project> = {}): Project => ({
  id,
  name,
  status: "aktif",
  phase: "M1",
  next_action: null,
  folder: `C:\\Users\\kullanici\\Documents\\code\\${id}`,
  updated: "2026-11-10",
  workers: [],
  ...over,
});

const mkTerminal = (id: string, over: Partial<Terminal> = {}): Terminal => ({
  id,
  launch_id: `l-${id}`,
  project_id: null,
  profile: "claude",
  title: "claude · Şef",
  cwd: "C:\\Users\\kullanici\\Documents\\ornek-vault",
  status: "running",
  exit_code: null,
  started_at: new Date(2026, 10, 15, 9, 15).getTime(),
  last_activity_at: new Date(2026, 10, 15, 9, 20).getTime(),
  ...over,
});

const mkAgent = (session_id: string, over: Partial<Agent> = {}): Agent => ({
  session_id,
  provider: "claude",
  state: "running",
  attention: false,
  confidence: "certain",
  project_id: null,
  terminal_id: "t1",
  subagents: 0,
  error_reason: null,
  started_at: new Date(2026, 10, 15, 9, 15).getTime(),
  updated_at: new Date(2026, 10, 15, 9, 20).getTime(),
  ...over,
});

describe("P15 h: dikkat ve etkin ajan etiketleri", () => {
  const projects = new Map<string, Project>([
    ["masa", mkProject("masa", "Masa")],
    ["portfolyo", mkProject("portfolyo", "Portfolyo")],
  ]);

  it("dış oturumu 'Purrdesk dışında açılmış oturum' olarak adlandırır ve kimliği yalnız ipucuna koyar", () => {
    const extNoProj = mkAgent("4af03599-abcd", { terminal_id: null, project_id: null, confidence: "external", state: "your_turn" });
    const extWithProj = mkAgent("99887766-ef01", { terminal_id: null, project_id: "masa", confidence: "external", state: "permission" });
    const terms = new Map<string, Terminal>();

    const name1 = agentDisplayName(extNoProj, terms, projects);
    const name2 = agentDisplayName(extWithProj, terms, projects);
    expect(name1).toBe("Purrdesk dışında açılmış oturum");
    expect(name1).not.toContain("4af035");
    expect(name2).toBe("Masa · Purrdesk dışında açılmış oturum");
    expect(name2).not.toContain("998877");

    expect(projectDisplayName(null, projects, true)).toBe("Purrdesk dışı");

    const hint = agentActionHint(extNoProj, true);
    expect(hint).toContain("Purrdesk dışında açılmış oturum");
    expect(hint).toContain("Oturum kimliği: 4af03599-abcd");
  });

  it("terminali kapanmış iç oturumda ham 'Oturum · 660eb0' yerine proje veya araç adı gösterir", () => {
    const terms = new Map<string, Terminal>();
    const aProj = mkAgent("660eb012-3456", { terminal_id: "t-kapali", project_id: "portfolyo" });
    const aNoProj = mkAgent("660eb099-0000", { terminal_id: "t-kapali", project_id: null });

    expect(agentDisplayName(aProj, terms, projects)).toBe("Portfolyo");
    expect(agentDisplayName(aNoProj, terms, projects)).toBe("Claude oturumu");
    expect(agentDisplayName(aNoProj, terms, projects)).not.toContain("660eb0");
  });

  it("'Şef' yerine anlamlı araç adı (Claude, Antigravity, PowerShell) üretir", () => {
    const tClaude = mkTerminal("t1", { profile: "claude", title: "claude · Şef" });
    const tAgy = mkTerminal("t2", { profile: "agy", title: "agy · Şef" });
    const tPwsh = mkTerminal("t3", { profile: "pwsh", title: "pwsh · Şef" });

    expect(agentToolLabel({ provider: "claude" }, tClaude)).toBe("Claude");
    expect(agentToolLabel({ provider: "claude" }, tAgy)).toBe("Antigravity");
    expect(agentToolLabel({ provider: "claude" }, tPwsh)).toBe("PowerShell");
    expect(projectDisplayName(null, projects, false, "agy")).toBe("Antigravity");
    expect(projectDisplayName(null, projects, false, "claude")).toBe("Claude");
  });

  it("üç ayrı 'claude · Şef' oturumunu klasör/proje + sekme adı + başlangıç saati ile ayırt eder", () => {
    const t1 = mkTerminal("t1", {
      title: "claude · Şef",
      cwd: "C:\\Users\\kullanici\\Documents\\ornek-vault",
      started_at: new Date(2026, 10, 15, 8, 5).getTime(),
    });
    const t2 = mkTerminal("t2", {
      title: "claude · Şef",
      cwd: "C:\\Users\\kullanici\\Documents\\code\\masa",
      started_at: new Date(2026, 10, 15, 9, 30).getTime(),
    });
    const t3 = mkTerminal("t3", {
      title: "claude · Şef",
      cwd: "C:\\Users\\kullanici\\Documents\\ornek-vault",
      started_at: new Date(2026, 10, 15, 11, 45).getTime(),
    });
    const terms = new Map<string, Terminal>([
      ["t1", t1],
      ["t2", t2],
      ["t3", t3],
    ]);
    const tabNames = readTabNames({
      terminal_layout: {
        tabs: [{ id: "tab-3", name: "Denetim", dir: "cols", panes: ["t3"], focus: "t3" }],
      },
    });

    const r1 = describeAgentRow(mkAgent("s1", { terminal_id: "t1", started_at: t1.started_at }), terms, projects, tabNames);
    const r2 = describeAgentRow(mkAgent("s2", { terminal_id: "t2", started_at: t2.started_at }), terms, projects, tabNames);
    const r3 = describeAgentRow(mkAgent("s3", { terminal_id: "t3", started_at: t3.started_at }), terms, projects, tabNames);

    // P26: projesiz (şef) terminal "Şef" adını alır; şef klasörü dışındaysa klasör adı ayırt eder
    expect(r1).toMatchObject({ name: "Şef · ornek-vault", badge: "Claude", startClock: "08:05" });
    expect(r2).toMatchObject({ name: "Şef · masa", badge: "Claude", startClock: "09:30" });
    expect(r3).toMatchObject({ name: "Şef · ornek-vault · Denetim", badge: "Claude", startClock: "11:45" });
  });

  it("durum metinlerini korur, eylem ipucu üretir ve biten oturumları sona koyar", () => {
    const terms = new Map<string, Terminal>([["t1", mkTerminal("t1")]]);
    const aTurn = mkAgent("s-turn", { state: "your_turn", terminal_id: "t1" });
    const aTool = mkAgent("s-tool", { state: "tool", terminal_id: "t1" });
    const aEnded = mkAgent("s-ended", { state: "ended", terminal_id: "t1", updated_at: 9999999999999 });

    const rTurn = describeAgentRow(aTurn, terms, projects);
    const rTool = describeAgentRow(aTool, terms, projects);
    const rEnded = describeAgentRow(aEnded, terms, projects);

    expect(rTurn.stateText).toBe("Sıra sende");
    expect(rTurn.tooltip).toContain("Ajan senden yanıt bekliyor; tıkla, terminaline geç");
    expect(rTurn.tooltip).toContain("Oturum kimliği: s-turn");

    expect(rTool.stateText).toBe("Araç çalışıyor");
    expect(rEnded.stateText).toBe("Bitti");
    expect(rEnded.ended).toBe(true);

    const sorted = sortAgents([aEnded, aTool, aTurn]);
    expect(sorted.map((x) => x.session_id)).toEqual(["s-turn", "s-tool", "s-ended"]);
  });

  it("folderBasename ve formatStartClock sınır durumlarını doğru işler", () => {
    expect(folderBasename("C:\\Users\\kullanici\\Documents\\ornek-vault\\")).toBe("ornek-vault");
    expect(folderBasename("/home/user/masa")).toBe("masa");
    expect(folderBasename("C:\\")).toBeNull();
    expect(folderBasename(null)).toBeNull();
    expect(formatStartClock(null)).toBe("");
    expect(formatStartClock(new Date(2026, 10, 15, 7, 4).getTime())).toBe("07:04");
  });
});

describe("P15 b+i: projeler ilk-5 sıralaması ve localStorage tercihi", () => {
  const now = new Date(2026, 10, 16, 12, 0).getTime();

  afterEach(() => {
    delete (globalThis as { localStorage?: unknown }).localStorage;
  });

  it("kart güncelleme tarihi ve çalışan damgasından en yeni olanına göre ilk 5 projeyi seçer", () => {
    const list: Project[] = [
      mkProject("p1", "Eski Proje", { updated: "2026-10-01" }),
      mkProject("p2", "Portfolyo", { updated: "2026-11-15" }),
      mkProject("p3", "Proje Beta", { updated: "2026-11-12" }),
      mkProject("p4", "Asistan", {
        updated: "2026-11-11",
        workers: [{ text: "2026-11-16 09:30 · claude · Çekirdek", stale: false }],
      }),
      mkProject("p5", "Ornek Studyo", { updated: "2026-11-14" }),
      mkProject("p6", "Kitaplık", { updated: "2026-11-13" }),
      mkProject("p7", "Arşiv", { updated: "2025-05-10" }),
    ];

    expect(projectLastChangedMs(list[3])).toBeGreaterThan(projectLastChangedMs(list[1]));

    const sorted = recentProjects(list, now);
    expect(sorted.map((p) => p.name)).toEqual([
      "Asistan",
      "Portfolyo",
      "Ornek Studyo",
      "Kitaplık",
      "Proje Beta",
      "Eski Proje",
      "Arşiv",
    ]);

    const firstFive = selectVisibleProjects(list, false, RECENT_PROJECT_LIMIT, now);
    expect(firstFive).toHaveLength(5);
    expect(firstFive.map((p) => p.name)).toEqual(["Asistan", "Portfolyo", "Ornek Studyo", "Kitaplık", "Proje Beta"]);

    const all = selectVisibleProjects(list, true, RECENT_PROJECT_LIMIT, now);
    expect(all).toHaveLength(7);
  });

  it("localStorage tercihini try/catch ile güvenle okur ve yazar", () => {
    const store = new Map<string, string>();
    (globalThis as { localStorage?: unknown }).localStorage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v); },
    };

    expect(readShowAllProjects()).toBe(false);
    writeShowAllProjects(true);
    expect(readShowAllProjects()).toBe(true);
    writeShowAllProjects(false);
    expect(readShowAllProjects()).toBe(false);

    // localStorage erişim hatası fırlatsa bile çökmez
    (globalThis as { localStorage?: unknown }).localStorage = {
      getItem: () => { throw new Error("SecurityError"); },
      setItem: () => { throw new Error("QuotaExceededError"); },
    };
    expect(() => writeShowAllProjects(true)).not.toThrow();
    expect(readShowAllProjects()).toBe(false);
  });

  it("formatShortDate kısa Türkçe tarih üretir", () => {
    expect(formatShortDate("2026-11-15", now)).toBe("15 Kas");
    expect(formatShortDate("2025-01-10", now)).toBe("10 Oca 2025");
    expect(formatShortDate(null, now)).toBe("");
  });
});

describe("P15 a: taşma ve tam proje adı kuralları", () => {
  it("views.css açık görevler taşmasını önler ve proje adını kesmez", () => {
    const css = readFileSync(new URL("../../design/views.css", import.meta.url), "utf8");
    expect(css).toMatch(/\.task-row-text\s*\{[^}]*text-overflow:\s*ellipsis/);
    expect(css).toMatch(/\.task-row\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/\.proj-row-name\s*\{[^}]*flex:\s*1/);
  });
});
