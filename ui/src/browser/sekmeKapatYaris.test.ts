// Peş peşe kapatılan paylaşımlı sekmeler: ikinci kapatma ilk sekmeyi geri getirmemeli.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(async () => ({})) } }));

const actions = await import("../app/actions");

beforeEach(() => {
  actions.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], settings: {}, terminalId: null, view: "terminals", kasa: null });
});

const share = (id: string) => useStore.setState((s) => ({
  browserPages: s.browserPages.map((p) => {
    const tabs = actions.paneTabs(p).map((t) => (t.id === id ? { ...t, shared: true } : t));
    return { ...p, shared: tabs[0].shared, tabs };
  }),
}));
const openIds = () => actions.allBrowserTabs(useStore.getState().browserPages).map((t) => t.id);

describe("paylaşımlı sekme kapatma yarışı", () => {
  it("aynı anda kapatılan iki sekme de kapanır", async () => {
    const a = actions.openBrowserPage("https://a.example.com", { newTab: true })!;
    const b = actions.openBrowserTab(a, "https://b.example.com")!;
    const c = actions.openBrowserTab(a, "https://c.example.com")!;
    share(a);
    share(b);
    await Promise.all([actions.closeBrowserPage(a), actions.closeBrowserPage(b)]);
    expect(openIds()).toEqual([c]);
  });

  it("kapanma sürerken açılan sekme bölmeyle birlikte silinmez", async () => {
    const a = actions.openBrowserPage("https://a.example.com", { newTab: true })!;
    share(a);
    const closing = actions.closeBrowserPage(a);
    const b = actions.openBrowserTab(a, "https://b.example.com")!;
    await closing;
    expect(openIds()).toEqual([b]);
  });
});
