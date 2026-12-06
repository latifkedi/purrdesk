// v0.3-terminal: canlı ajan kapatma onay diyaloğu + tüm kapatma uç noktaları + oturum başlık/tooltip testleri.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Agent, Project, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { agentDisplayName, parseTerminalTitle } from "../lib/agents";
import { TR } from "../metin/tr";
import { terminalKey } from "./keys";
import { MAX_NAME, tabDisplayInfo, tabDisplayLabels, truncateDisplay } from "./layout";
import type { Tab } from "./layout";

const rpcCalls: Array<{ method: string; params: Record<string, unknown> }> = [];
vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      rpcCalls.push({ method, params });
      return Promise.resolve({});
    }),
  },
}));

const {
  cancelCloseConfirm,
  CONFIRM_CLOSE_KEY,
  confirmCloseNow,
  getCloseConfirm,
  isConfirmCloseEnabled,
  isTerminalLiveForClose,
  reconcileCloseConfirm,
  requestTerminalClose,
  resetCloseGuardForTest,
} = await import("./closeGuard");
const { TerminalCloseDialog } = await import("./TerminalCloseDialog");
const { PreferencesSection } = await import("../views/settings/PreferencesSection");

const mkTerm = (id: string, patch: Partial<Terminal> = {}): Terminal => ({
  id,
  launch_id: `l-${id}`,
  project_id: "masa",
  profile: "claude",
  title: `Claude · Masa`,
  cwd: "C:\\code\\masa",
  status: "running",
  started_at: 1,
  last_activity_at: 1,
  ...patch,
});

const mkAgent = (tid: string, state: Agent["state"] = "running"): Agent => ({
  session_id: `s-${tid}`,
  provider: "claude",
  state,
  attention: false,
  confidence: "certain",
  project_id: "masa",
  terminal_id: tid,
  subagents: 0,
  started_at: 1,
  updated_at: 1,
});

const tabOf = (...panes: string[]): Tab => ({
  id: `tab-${panes[0]}`,
  name: "",
  dir: "cols",
  panes,
  focus: panes[0],
});

beforeEach(() => {
  rpcCalls.length = 0;
  resetCloseGuardForTest();
  useStore.setState({
    terminals: [],
    agents: [],
    browserPages: [],
    projects: [{ id: "masa", name: "Masa", workers: [] }, { id: "vault", name: "Vault", workers: [] }],
    settings: {},
    terminalId: null,
    quitConfirmOpen: false,
    notice: "",
    view: "terminals",
  });
});

describe("Madde 4: canlı ajan/süreç kapatma onayı ve uç noktalar", () => {
  it("çıkmış terminal ve boş kabuk sormadan kapanır; canlı ajan veya alt süreçli kabuk onay ister", () => {
    const exited = mkTerm("t-exit", { status: "exited", exit_code: 0 });
    const emptyPwsh = mkTerm("t-sh", { profile: "pwsh", title: "PowerShell · Masa", has_active_process: false });
    const busyPwsh = mkTerm("t-sh-busy", { profile: "pwsh", title: "PowerShell · Masa", has_active_process: true });
    const claudeLive = mkTerm("t-cl", { profile: "claude" });
    const claudeEnded = mkTerm("t-cl-end", { profile: "claude", has_active_process: false });
    const agyLive = mkTerm("t-agy", { profile: "agy", title: "Antigravity · Masa" });

    expect(isTerminalLiveForClose(exited, [])).toBe(false);
    expect(isTerminalLiveForClose(emptyPwsh, [])).toBe(false);
    expect(isTerminalLiveForClose(emptyPwsh, [mkAgent("t-sh", "running")])).toBe(true);
    expect(isTerminalLiveForClose(busyPwsh, [])).toBe(true);
    expect(isTerminalLiveForClose(claudeLive, [mkAgent("t-cl", "your_turn")])).toBe(true);
    expect(isTerminalLiveForClose(claudeLive, [])).toBe(true);
    expect(isTerminalLiveForClose(claudeEnded, [mkAgent("t-cl-end", "ended")])).toBe(false);
    expect(isTerminalLiveForClose(agyLive, [])).toBe(true);
  });

  it("canlı ajan kapatma isteği diyalog açar; Vazgeç kapatmaz, Onay kapatır", async () => {
    useStore.setState({ terminals: [mkTerm("t1", { title: "Auth düzelt" })], agents: [mkAgent("t1", "tool")] });
    const outcome = requestTerminalClose(["t1"], { labels: new Map([["t1", "Auth düzelt"]]) });
    expect(outcome).toBe("confirm");
    expect(getCloseConfirm()?.live).toEqual([{ id: "t1", label: "Auth düzelt" }]);

    // Diyalog metnini render ile doğrula
    const html = renderToStaticMarkup(createElement(TerminalCloseDialog));
    expect(html).toContain(TR.terminal.kapatOnayBaslik("Auth düzelt"));
    expect(html).toContain(TR.terminal.kapatOnayMetin);
    expect(html).toContain("Bir daha sorma");

    // Vazgeç hiçbir şeyi kapatmaz
    cancelCloseConfirm();
    expect(getCloseConfirm()).toBeNull();
    expect(useStore.getState().terminals).toHaveLength(1);
    expect(rpcCalls.some((c) => c.method === "terminal.close")).toBe(false);

    // Tekrar iste + onayla -> kapatır
    expect(requestTerminalClose(["t1"], { labels: new Map([["t1", "Auth düzelt"]]) })).toBe("confirm");
    await confirmCloseNow(false);
    expect(getCloseConfirm()).toBeNull();
    expect(useStore.getState().terminals).toHaveLength(0);
    expect(rpcCalls.filter((c) => c.method === "terminal.close")).toHaveLength(1);
    expect(rpcCalls.some((c) => c.method === "settings.set" && c.params.key === CONFIRM_CLOSE_KEY)).toBe(false);
  });

  it("Bir daha sorma işaretlenirse ayarı kaydeder ve sonraki kapatmalarda sormaz; Ayarlar'da geri açılır", async () => {
    useStore.setState({ terminals: [mkTerm("t1"), mkTerm("t2")] });
    expect(isConfirmCloseEnabled(useStore.getState().settings)).toBe(true);

    expect(requestTerminalClose(["t1"])).toBe("confirm");
    await confirmCloseNow(true);
    expect(useStore.getState().settings[CONFIRM_CLOSE_KEY]).toBe(false);
    expect(rpcCalls.some((c) => c.method === "settings.set" && c.params.key === CONFIRM_CLOSE_KEY && c.params.value === false)).toBe(true);

    // Artık canlı ajan da sormadan kapanır
    expect(requestTerminalClose(["t2"])).toBe("closed");
    expect(getCloseConfirm()).toBeNull();

    // Ayarlar > Tercihler bölümü bu ayarı içerir
    const settingsHtml = renderToStaticMarkup(createElement(PreferencesSection));
    expect(settingsHtml).toContain(TR.terminal.kapatOnayAyar);
  });

  it("uç nokta: art arda hızlı kapatma çift diyalog veya çift kapatma üretmez", async () => {
    useStore.setState({ terminals: [mkTerm("t1"), mkTerm("t2")] });
    expect(requestTerminalClose(["t1"])).toBe("confirm");
    expect(requestTerminalClose(["t1"])).toBe("busy");
    expect(requestTerminalClose(["t2"])).toBe("busy");
    expect(getCloseConfirm()?.paneIds).toEqual(["t1"]);

    await Promise.all([confirmCloseNow(false), confirmCloseNow(false)]);
    expect(rpcCalls.filter((c) => c.method === "terminal.close" && c.params.id === "t1")).toHaveLength(1);
    expect(useStore.getState().terminals.map((t) => t.id)).toEqual(["t2"]);
  });

  it("uç nokta: diyalog açıkken terminal kendiliğinden kapanırsa diyalog güncellenir veya kapanır", () => {
    const t1 = mkTerm("t1", { title: "Görev 1" });
    const t2 = mkTerm("t2", { title: "Görev 2" });
    useStore.setState({ terminals: [t1, t2] });
    expect(requestTerminalClose(["t1", "t2"])).toBe("confirm");
    expect(getCloseConfirm()?.live).toHaveLength(2);

    // Çoklu diyalog render'ı iki başlığı da gösterir
    const multiHtml = renderToStaticMarkup(createElement(TerminalCloseDialog));
    expect(multiHtml).toContain(TR.terminal.kapatOnayCokluBaslik(2));
    expect(multiHtml).toContain("Görev 1");
    expect(multiHtml).toContain("Görev 2");

    // t1 kendiliğinden çıkınca diyalog yalnız t2'yi gösterir
    const t1Exited = { ...t1, status: "exited" as const, exit_code: 0 };
    reconcileCloseConfirm([t1Exited, t2], [], [], false);
    expect(getCloseConfirm()?.live).toEqual([{ id: "t2", label: "Görev 2" }]);

    // t2 de çıkınca diyalog kendiliğinden kapanır
    const t2Exited = { ...t2, status: "exited" as const, exit_code: 0 };
    reconcileCloseConfirm([t1Exited, t2Exited], [], [], false);
    expect(getCloseConfirm()).toBeNull();
  });

  it("uç nokta: çıkış onayı (quitConfirmOpen) açılırsa kapatma diyaloğu iptal edilir", () => {
    const t1 = mkTerm("t1");
    useStore.setState({ terminals: [t1] });
    expect(requestTerminalClose(["t1"])).toBe("confirm");
    reconcileCloseConfirm([t1], [], [], true);
    expect(getCloseConfirm()).toBeNull();
  });

  it("uç nokta: Ctrl+W ve Ctrl+Shift+W terminalKey tarafından uygulamaya yönlendirilir", () => {
    const k = (key: string, mods: Partial<KeyboardEvent> = {}) =>
      ({ key, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, ...mods });
    expect(terminalKey(k("w", { ctrlKey: true }), false)).toBe("app");
    expect(terminalKey(k("W", { ctrlKey: true, shiftKey: true }), false)).toBe("app");
  });
});

describe("Madde 5: oturum başlıkları, öncelik, tooltip, emoji ve eş-adlı sekmeler", () => {
  const projects: Project[] = [
    { id: "masa", name: "Masa", workers: [] },
    { id: "vault", name: "Vault", workers: [] },
  ];

  it("öncelik: özel sekme adı > oturum başlığı > araç + proje; tooltip tam metin taşır", () => {
    const longFull = "Terminal kapatma onay diyaloğu ve canlı başlık güncellemesi tüm kenar durumlar";
    const tabs: Tab[] = [
      { ...tabOf("t1"), name: "Özel Adım" },
      tabOf("t2"),
      tabOf("t3"),
      tabOf("t4"),
      tabOf("t5"),
    ];
    const terms = [
      { id: "t1", title: "Oturum konusu", title_full: longFull, profile: "claude", project_id: "masa", cwd: "C:\\code\\masa" },
      { id: "t2", title: truncateDisplay(longFull, MAX_NAME), title_full: longFull, profile: "claude", project_id: "masa", cwd: "C:\\code\\masa" },
      { id: "t3", title: "agy", profile: "agy", project_id: "masa", cwd: "C:\\code\\masa" },
      { id: "t4", title: "codex", profile: "codex", project_id: null, cwd: "C:\\yonetim" },
      { id: "t5", title: "claude", title_full: "SIZMAMALI", profile: "claude", project_id: "masa", cwd: "C:\\vault\\ozel", hidden: true },
    ];
    const info = tabDisplayInfo(tabs, terms, [], projects);
    expect(info.get("tab-t1")).toEqual({ label: "Özel Adım", fullTitle: "Özel Adım" });
    expect(info.get("tab-t2")?.label.length).toBeLessThanOrEqual(MAX_NAME);
    expect(info.get("tab-t2")?.fullTitle).toBe(longFull);
    expect(info.get("tab-t3")).toEqual({ label: "Antigravity · Masa", fullTitle: "Antigravity · Masa" });
    expect(info.get("tab-t4")).toEqual({ label: "Codex · Şef", fullTitle: "Codex · Şef" });
    // Gizli oturum ne title_full ne klasör adı sızdırır
    expect(info.get("tab-t5")).toEqual({ label: "Claude", fullTitle: "Claude" });
  });

  it("aynı başlıklı iki sekme: farklı projelerde proje/klasör ekler, aynı projede çift klasör yazmaz", () => {
    const tabs = [tabOf("t1"), tabOf("t2"), tabOf("t3"), tabOf("t4")];
    const terms = [
      { id: "t1", title: "Testleri düzelt", profile: "claude", project_id: "masa", cwd: "C:\\code\\masa" },
      { id: "t2", title: "Testleri düzelt", profile: "claude", project_id: "vault", cwd: "C:\\code\\vault" },
      { id: "t3", title: "Claude · Masa", profile: "claude", project_id: "masa", cwd: "C:\\code\\masa" },
      { id: "t4", title: "Claude · Masa", profile: "claude", project_id: "masa", cwd: "C:\\code\\masa" },
    ];
    const labels = tabDisplayLabels(tabs, terms, [], projects);
    expect(labels.get("tab-t1")).toBe("Testleri düzelt · Masa");
    expect(labels.get("tab-t2")).toBe("Testleri düzelt · Vault");
    expect(labels.get("tab-t3")).toBe("Claude · Masa #1");
    expect(labels.get("tab-t4")).toBe("Claude · Masa #2");
  });

  it("emoji ve ANSI içeren başlıklar güvenle kırpılır", () => {
    const fam = "👨\u200d👩\u200d👧\u200d👦";
    const cut = truncateDisplay(`\x1b[32m${fam.repeat(45)}\x1b[0m`, MAX_NAME);
    expect(cut.endsWith("…")).toBe(true);
    expect(cut.includes("\x1b")).toBe(false);
    expect(cut.endsWith("\u200d…")).toBe(false);
  });

  it("parseTerminalTitle çıplak profil adlarını özel başlık saymaz", () => {
    expect(parseTerminalTitle("claude")).toEqual({ tool: "Claude", customTitle: null });
    expect(parseTerminalTitle("agy")).toEqual({ tool: "Antigravity", customTitle: null });
    expect(parseTerminalTitle("Claude · Masa")).toEqual({ tool: "Claude", customTitle: "Masa" });
    const termMap = new Map([["t1", mkTerm("t1", { title: "claude" })]]);
    const projMap = new Map(projects.map((p) => [p.id, p]));
    expect(agentDisplayName({ session_id: "s1", terminal_id: "t1", project_id: "masa" }, termMap, projMap)).toBe("Masa");
  });
});
