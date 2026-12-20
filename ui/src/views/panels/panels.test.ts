// Paneller yönlendirme ve üst/yan çubuk gezinme testleri.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { hashToRoute, routeToHash } from "../../lib/route";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { Sidebar, TopBar } = await import("../../components/Shell");

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ panels: [], view: "home", settings: {}, projects: [], tasks: [], agents: [], terminals: [], attention: [] } as Partial<Store>);
});

describe("yönlendirme", () => {
  it("v3: Paneller sayfası yok; eski #/paneller ve parametresiz #/panel ana ekrana, kaldırılan paneller ana ekrana düşer", () => {
    expect(routeToHash({ view: "panels" })).toBe("#/");
    expect(hashToRoute("#/paneller")).toEqual({ view: "home" });
    expect(hashToRoute("#/panel")).toEqual({ view: "home" });
    expect(hashToRoute("#/panel/today")).toEqual({ view: "home" });
    expect(hashToRoute("#/panel/inbox")).toEqual({ view: "home" });
    expect(hashToRoute("#/panel/automation")).toEqual({ view: "routines" });
    expect(hashToRoute("#/panel/limit")).toEqual({ view: "panel", panelId: "limit" });
  });
});

describe("gezinme: bulunulan sayfa belli", () => {
  it("durum sayfasında (limit) Ana ekran öğesi etkin; yan çubukta Paneller yok; üst çubukta üst sayfa + başlık", () => {
    syncStore({ view: "panel", panelId: "limit" } as Partial<Store>);
    const side = renderToStaticMarkup(createElement(Sidebar));
    expect(side).not.toContain("Paneller");
    expect(side).toMatch(/title="Ana ekran" aria-label="Ana ekran" aria-current="page"/);
    expect(side.match(/aria-current="page"/g)).toHaveLength(1);
    const top = renderToStaticMarkup(createElement(TopBar));
    expect(top).toContain("Ana ekran");
    expect(top).toContain("<b>Limit durumu</b>");
  });
  it("her görünümün üst çubukta adı var", () => {
    for (const [view, label] of [["home", "Ana ekran"], ["settings", "Ayarlar"], ["routines", "Rutinler"]] as const) {
      syncStore({ view } as Partial<Store>);
      expect(renderToStaticMarkup(createElement(TopBar)), view).toContain(`<b>${label}</b>`);
    }
  });
});
