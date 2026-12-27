// @vitest-environment jsdom
// Geçmiş sekmesi: başka projeye geçince önceki projenin oturumları kalmaz; bağlantı dönünce bilgi tazelenir.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const request = vi.fn<(cmd: string, params: Record<string, unknown>) => Promise<unknown>>();
vi.mock("../../app/connection", () => ({ client: { request: (c: string, p: Record<string, unknown>) => request(c, p) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { ProjectPage } = await import("./ProjectPage");

const session = (id: string) => ({ id, title: id, provider: "claude", started: 1, ended: 1, account: null, turns: 1, summary: null });
const never = () => new Promise(() => undefined);

beforeEach(() => {
  request.mockReset();
  useStore.setState({
    view: "project", projectId: "a", asideOpen: true, terminals: [], details: {},
    projects: [{ id: "a", name: "A", workers: [] }, { id: "b", name: "B", workers: [] }] as never,
  });
});

async function mount() {
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(ProjectPage)));
  return { el, done: async () => { await act(async () => root.unmount()); el.remove(); } };
}
const openHistory = (el: HTMLElement) => act(async () => el.querySelector<HTMLButtonElement>('[aria-controls="proj-history-panel"]')?.click());
const titles = (el: HTMLElement) => [...el.querySelectorAll(".hist-session-title")].map((x) => x.textContent);

it("ikinci sayfadayken proje değişince liste yeni projenin ilk sayfasından başlar", async () => {
  request.mockImplementation((cmd, p) => cmd === "history.sessions"
    ? Promise.resolve({ sessions: [session(`${p.project}-${p.offset}`)], more: true, indexing: false }) : never());
  const { el, done } = await mount();
  await openHistory(el);
  await act(async () => [...el.querySelectorAll<HTMLButtonElement>(".hist-list .btn")].find((b) => b.textContent === "Daha fazla")?.click());
  expect(titles(el)).toEqual(["a-0", "a-1"]);
  await act(async () => useStore.setState({ projectId: "b" }));
  expect(titles(el)).toEqual(["b-0"]);
  await done();
});
