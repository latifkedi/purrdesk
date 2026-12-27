// @vitest-environment jsdom
// Daemon yeniden başlayınca RAM'deki açık sekme ve paylaşım bilgisi gider: arayüz yeniden bildirmeli.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

/** Daemon'un RAM'i. */
let tabs: string[] = [];
let shared = new Set<string>();
const shares: string[] = [];
vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn(async (cmd: string, p: { tabs?: { page_id: string }[]; page_id?: string; shared?: boolean }) => {
      if (cmd === "browser.tabs.sync") tabs = p.tabs!.map((x) => x.page_id);
      if (cmd === "browser.page.share") {
        shares.push(`${p.page_id}:${p.shared}`);
        if (p.shared) shared.add(p.page_id!);
        else shared.delete(p.page_id!);
      }
      if (cmd === "browser.page.shared") return { pages: [...shared].map((page_id) => ({ page_id })) };
      return {};
    }),
  },
}));

const actions = await import("../app/actions");
const { useBrowserBridge } = await import("./useBrowserBridge");

let root: Root;
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
const reconnect = () => act(() => useStore.setState((s) => ({ snapshotSeq: s.snapshotSeq + 1 })));
const page = (id: string) => actions.findBrowserTab(useStore.getState().browserPages, id)!.tab;

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  actions.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], settings: {}, terminalId: null, view: "terminals", kasa: null, snapshotSeq: 1 });
  root = createRoot(document.createElement("div"));
  act(() => root.render(createElement(() => { useBrowserBridge(); return null; })));
  tabs = [];
  shared = new Set();
});
afterEach(() => act(() => root.unmount()));

describe("daemon yeniden başladıktan sonra", () => {
  it("açık sekmeler yeniden bildirilir, kaybolan paylaşım baştan kurulur", async () => {
    let id = "";
    act(() => { id = actions.openBrowserPage("https://docs.example.com/a", { newTab: true })!; });
    await settle();
    expect(page(id).shared).toBe(true);
    tabs = [];
    shared = new Set();
    reconnect();
    await settle();
    expect(tabs).toEqual([id]);
    expect([...shared]).toEqual([id]);
    expect(page(id).shared).toBe(true);
  });

  it("daemon paylaşımı hatırlıyorsa yeniden yollanmaz; süresi dolmuşsa kapalı kalır", async () => {
    let id = "";
    act(() => { id = actions.openBrowserPage("https://docs.example.com/b", { newTab: true })!; });
    await settle();
    shares.length = 0;
    reconnect();
    await settle();
    expect(shares).toEqual([]);
    act(() => useStore.setState((s) => ({
      browserPages: s.browserPages.map((p) => ({ ...p, tabs: p.tabs!.map((x) => ({ ...x, sharedExpiresAt: 1 })) })),
    })));
    shared = new Set();
    reconnect();
    await settle();
    expect(shares).toEqual([]);
    expect(page(id).shared).toBe(false);
  });
});
