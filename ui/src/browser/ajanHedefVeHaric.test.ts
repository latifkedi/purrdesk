// @vitest-environment jsdom
// Ajan sekme belirtmeden gezinirse etkin sekme değişir; hariç tutma listesi okunamadıysa üstüne yazılmaz.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { act, createElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

const m = vi.hoisted(() => ({ calls: [] as { cmd: string; p: Record<string, unknown> }[], readable: true }));
vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn(async (cmd: string, p: Record<string, unknown>) => {
      m.calls.push({ cmd, p });
      if (cmd === "browser.exclusions.get") {
        if (!m.readable) throw new Error("koptu");
        return { defaults: [], custom: ["ozel-sitem.com"] };
      }
      if (cmd === "browser.exclusions.set") return { defaults: [], custom: p.patterns ?? p.custom };
      if (cmd === "browser.visits.list" || cmd === "browser.visits.search") return { visits: [], hits: [] };
      return {};
    }),
  },
}));

const actions = await import("../app/actions");
const { BrowserHistoryDialog } = await import("./BrowserHistoryDialog");

beforeEach(() => {
  m.calls.length = 0;
  m.readable = true;
  actions.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], settings: {}, terminalId: null, browserExclusions: { defaults: [], custom: [] } });
});
afterEach(() => { cleanup(); useStore.setState({ browserHistoryOpen: false }); });

it("sekme verilmeyen gezinme, ilk sekmeyi değil etkin sekmeyi değiştirir", async () => {
  let first = "", active = "";
  act(() => { first = actions.openBrowserPage("https://a.example.com/", { newTab: true })!; });
  act(() => { active = actions.openBrowserTab(first, "https://b.example.com/", { incognito: false })!; });
  useStore.setState({ settings: { browser_agent_control_enabled: true } });
  await act(() => actions.executeAgentBrowserRequest({ request_id: "r1", action: "navigate", url: "https://c.example.com/" } as never));
  const url = (id: string) => actions.findBrowserTab(useStore.getState().browserPages, id)!.tab.url;
  expect(url(first)).toBe("https://a.example.com/");
  expect(url(active)).toBe("https://c.example.com/");
});

const add = async () => {
  useStore.setState({ browserHistoryOpen: true });
  render(createElement(BrowserHistoryDialog));
  fireEvent.click(screen.getByText(/^(Hariç tutulanlar|Excluded)$/));
  const box = await screen.findByLabelText(/Hariç tutulacak alan adı|Domain to exclude/);
  fireEvent.change(box, { target: { value: "yeni.com" } });
  fireEvent.submit(box.closest("form")!);
};
const saved = () => m.calls.filter((c) => c.cmd === "browser.exclusions.set");

it("liste okunamadıysa yeni alan adı eskileri silmez", async () => {
  useStore.setState({ browserExclusions: null });
  m.readable = false;
  await add();
  await screen.findByText(/liste okunamadı|could not be read/);
  expect(saved()).toEqual([]);
});
