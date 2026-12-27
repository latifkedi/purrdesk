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

it("bağlantı dönünce açık projenin devir özeti yeniden okunur", async () => {
  let next = "eski adım";
  request.mockImplementation((cmd) => cmd === "project.get"
    ? Promise.resolve({ project: { id: "a", name: "A", workers: [] }, git: null, decisions: [], handoff: { next_step: next } }) : never());
  const { el, done } = await mount();
  expect(el.querySelector(".kv")?.textContent).toContain("eski adım");
  next = "yeni adım";
  await act(async () => useStore.setState((s) => ({ snapshotSeq: s.snapshotSeq + 1 })));
  expect(el.querySelector(".kv")?.textContent).toContain("yeni adım");
  await done();
});

it("koparken okunamayan geçmiş bağlantı dönünce kendiliğinden gelir", async () => {
  let online = false;
  request.mockImplementation((cmd) => cmd !== "history.sessions" ? never()
    : online ? Promise.resolve({ sessions: [session("s1")], more: false, indexing: false }) : Promise.reject(new Error("Bağlantı koptu")));
  const { el, done } = await mount();
  await openHistory(el);
  expect(el.querySelector(".hist-list [role=alert]")?.textContent).toBe("Bağlantı koptu");
  online = true;
  await act(async () => useStore.setState((s) => ({ snapshotSeq: s.snapshotSeq + 1 })));
  expect(el.querySelector(".hist-list [role=alert]")).toBeNull();
  expect(titles(el)).toEqual(["s1"]);
  await done();
});

it("ikinci sayfa okunamazsa Daha fazla durur ve yeniden denenir", async () => {
  let ok = false;
  request.mockImplementation((cmd, p) => cmd !== "history.sessions" ? never()
    : p.offset === 0 || ok ? Promise.resolve({ sessions: [session(`s${p.offset}`)], more: p.offset === 0, indexing: false }) : Promise.reject(new Error("Yanıt gelmedi")));
  const { el, done } = await mount();
  await openHistory(el);
  const more = () => act(async () => [...el.querySelectorAll<HTMLButtonElement>(".hist-list .btn")].find((b) => b.textContent === "Daha fazla")?.click());
  await more();
  expect(el.querySelector(".hist-list [role=alert]")?.textContent).toBe("Yanıt gelmedi");
  ok = true;
  await more();
  expect(titles(el)).toEqual(["s0", "s1"]);
  expect(el.querySelector(".hist-list [role=alert]")).toBeNull();
  await done();
});
