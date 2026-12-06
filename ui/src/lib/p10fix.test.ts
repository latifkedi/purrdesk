import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { terminalKey } from "../terminal/keys";
import { launchBlockReason, orderedProjects, safeDateMs, workerStale } from "./projects";
import type { Project } from "./protocol.gen";
import { pickMounted } from "./keepAlive";
import { readUiState, UI_STATE_KEY } from "./route";
import { shortcutAllowed } from "./shortcuts";
import { useStore } from "./store";
import type { Store } from "./store";

let requestImpl: (method: string, params: Record<string, unknown>) => Promise<unknown> = () => Promise.resolve({});
vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => requestImpl(method, params)),
  },
}));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { Home } = await import("../views/home/Home");
const { Settings, confirmQuitApplication } = await import("../views/settings/Settings");

const mk = (id: string, over: Partial<Project> = {}): Project => ({
  id, name: id, status: "aktif", phase: null, next_action: null, updated: "2026-11-12", folder: "C:/x", workers: [], ...over,
});
const key = (k: string, mods: Partial<KeyboardEvent> = {}) =>
  ({ key: k, ctrlKey: true, shiftKey: false, altKey: false, metaKey: false, ...mods });
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

afterEach(() => {
  requestImpl = () => Promise.resolve({});
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Ctrl+B yalnız proje görünümünde", () => {
  beforeEach(() => useStore.setState({ view: "home" }));
  it("terminal görünümünde xterm'e gider", () => {
    useStore.setState({ view: "terminals" });
    expect(terminalKey(key("b"), false)).toBe("term");
  });
  it("proje görünümünde uygulama yakalar", () => {
    useStore.setState({ view: "project" });
    expect(terminalKey(key("b"), false)).toBe("app");
  });
  it("shortcutAllowed: aside yalnız project; açık diyalogda diğerleri engelli, palet serbest", () => {
    const base = { view: "project", paletteOpen: false, noteOpen: false, launchOpen: false } as const;
    expect(shortcutAllowed("aside", base)).toBe(true);
    expect(shortcutAllowed("aside", { ...base, view: "home" })).toBe(false);
    expect(shortcutAllowed("terminal.new", { ...base, launchOpen: true })).toBe(false);
    expect(shortcutAllowed("project", { ...base, launchOpen: true })).toBe(false);
    expect(shortcutAllowed("palette", { ...base, launchOpen: true })).toBe(true);
  });
});

describe("pickMounted", () => {
  it("aktif en başta, en çok cap kadar, olmayanlar düşer", () => {
    expect(pickMounted(["a", "b", "c", "d", "e"], "e", ["d", "c", "b", "a"], 3)).toEqual(["e", "d", "c"]);
    expect(pickMounted(["a", "b"], "a", ["z", "b"], 3)).toEqual(["a", "b"]);
    expect(pickMounted([], null, ["a"], 3)).toEqual([]);
  });
});

describe("bayat işareti arayüzde hesaplanır", () => {
  const at = (h: number, m = 0) => new Date(2026, 10, 14, h, m).getTime();
  it("daemon canlı dediği satır 2 saati aşınca bayat olur", () => {
    const w = { text: "2026-11-14 08:00 · claude · iş", stale: false };
    expect(workerStale(w, at(9, 59))).toBe(false);
    expect(workerStale(w, at(10, 1))).toBe(true);
  });
  it("bozuk tarihli satır canlı sayılmaz; saatsiz satır daemon kararında kalır", () => {
    expect(workerStale({ text: "2026-13-45 99:99 · x", stale: false }, at(9))).toBe(true);
    expect(workerStale({ text: "2026-02-31 10:00 · x", stale: false }, at(11))).toBe(true);
    expect(workerStale({ text: "claude · iş", stale: false }, at(9))).toBe(false);
    expect(workerStale({ text: "claude · iş", stale: true }, at(9))).toBe(true);
  });
});

describe("YYYY-AA-GG yerel saatle ayrıştırılır", () => {
  it("gece yarısı yereldir", () => {
    expect(safeDateMs("2026-11-14")).toBe(new Date(2026, 10, 14).getTime());
    expect(safeDateMs("bozuk")).toBe(Number.NEGATIVE_INFINITY);
  });
});

describe("sıralama tek kaynaktan", () => {
  it("orderedProjects sortProjects ile aynı, Ctrl+1 en üsttekine gider", () => {
    const list = [mk("eski", { updated: "2026-01-01" }), mk("yeni", { updated: "2026-11-13" })];
    const now = new Date(2026, 10, 14, 12).getTime();
    expect(orderedProjects(list, {}, now).map((p) => p.id)).toEqual(["yeni", "eski"]);
  });
});

describe("klasörsüz proje", () => {
  it("terminal açma engellenir ve neden söylenir", () => {
    expect(launchBlockReason(mk("a", { folder: null }))).toMatch(/klasör/i);
    expect(launchBlockReason(mk("a"))).toBeNull();
  });
});

describe("readUiState geçersiz panel", () => {
  it("bilinmeyen panelId home'a döner; geçerli panel korunur", () => {
    expect(readUiState({ [UI_STATE_KEY]: { view: "panel", panelId: "yok" } }, [])).toEqual({ view: "home" });
    expect(readUiState({ [UI_STATE_KEY]: { view: "panel", panelId: "limit" } }, [])).toMatchObject({ view: "panel", panelId: "limit" });
  });
});

describe("kullanıcı metninde iç terim yok ve çıkış akışı", () => {
  it("Home ve Settings (safeMode açıkken dahil) P12 yuvası / _db_safe_mode / Snapshot gibi iç terimleri çizmez", () => {
    vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 } } });
    vi.stubGlobal("document", { documentElement: { dataset: {} } });
    syncStore({
      safeMode: true,
      projects: [],
      terminals: [],
      agents: [],
      attention: [],
      tasks: [],
      panels: [],
      accounts: [],
      profiles: [],
      settings: {},
      dailyBrief: null,
      restore: null,
      daemonVersion: null,
    } as Partial<Store>);

    const homeHtml = renderToStaticMarkup(createElement(Home));
    const settingsHtml = renderToStaticMarkup(createElement(Settings));

    expect(homeHtml).toContain("Ana ekran");
    expect(homeHtml).not.toMatch(/P12 yuvası/);
    expect(settingsHtml).toContain("Güvenli kip etkin");
    expect(settingsHtml).not.toMatch(/_db_safe_mode|Snapshot|\bP12\b/);
  });

  it("Ayarlar çıkışı önce daemon.shutdown (kill_terminals: true), sonra quit_app çağırır; daemon hatasında da çıkar", async () => {
    const order: string[] = [];
    requestImpl = (method, params) => {
      order.push(`${method}:${Boolean(params.kill_terminals)}`);
      return Promise.resolve({});
    };
    const invoke = vi.fn((cmd: string) => {
      order.push(cmd);
      return Promise.resolve(undefined);
    });
    vi.stubGlobal("window", { __TAURI_INTERNALS__: { invoke } });

    await confirmQuitApplication();
    expect(order).toEqual(["daemon.shutdown:true", "quit_app"]);

    order.length = 0;
    requestImpl = () => Promise.reject(new Error("daemon kapalı"));
    await confirmQuitApplication();
    expect(order).toEqual(["quit_app"]);
  });
});
