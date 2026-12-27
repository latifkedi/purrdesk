// @vitest-environment jsdom
// Bir projede yazılmakta olan "Sıradaki adım" taslağı, sayfa açıkken geçilen başka projeye taşınmaz.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const handoff = (next: string) => ({ active_goal: null, last_step: null, next_step: next, open_question: null, raw: null });
const bekleyen = vi.hoisted((): { cmd: string; done: (v: unknown) => void }[] => []);
vi.mock("../../app/connection", () => ({ client: { request: (cmd: string) => new Promise((done) => bekleyen.push({ cmd, done })) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { ProjectPage } = await import("./ProjectPage");

beforeEach(() => {
  useStore.setState({
    view: "project", projectId: "a", asideOpen: true, terminals: [],
    projects: [{ id: "a", name: "A", workers: [] }, { id: "b", name: "B", workers: [] }],
    details: {
      a: { handoff: handoff("A adımı"), git: null, decisions: [] },
      b: { handoff: handoff("B adımı"), git: null, decisions: [] },
    } as never,
  });
});

it("proje değişince önceki projenin taslağı yeni projede görünmez", async () => {
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(ProjectPage)));
  await act(async () => el.querySelector<HTMLButtonElement>(".kv .vw-inline")?.click());
  expect(el.querySelector<HTMLTextAreaElement>("#vw-next")?.value).toBe("A adımı");
  await act(async () => useStore.setState({ projectId: "b" }));
  expect(el.querySelector("h1")?.textContent).toBe("B");
  expect(el.querySelector("#vw-next")).toBeNull();
  await act(async () => root.unmount());
  el.remove();
});

it("yazılan taslak proje değişince, sayfadan çıkınca ve yan sütun gizlenince kaybolmaz; vazgeçince silinir", async () => {
  const el = document.body.appendChild(document.createElement("div"));
  let root = createRoot(el);
  const field = () => el.querySelector<HTMLTextAreaElement>("#vw-next");
  await act(async () => root.render(createElement(ProjectPage)));
  await act(async () => el.querySelector<HTMLButtonElement>(".kv .vw-inline")?.click());
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field(), "uzun uzun yazılan adım");
    field()!.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => useStore.setState({ projectId: "b" }));
  expect(field()).toBeNull();
  await act(async () => useStore.setState({ projectId: "a" }));
  expect(field()?.value).toBe("uzun uzun yazılan adım");
  await act(async () => useStore.setState({ asideOpen: false }));
  await act(async () => useStore.setState({ asideOpen: true }));
  expect(field()?.value).toBe("uzun uzun yazılan adım");
  await act(async () => root.unmount());
  root = createRoot(el);
  await act(async () => root.render(createElement(ProjectPage)));
  expect(field()?.value).toBe("uzun uzun yazılan adım");
  await act(async () => el.querySelector<HTMLButtonElement>('.vw-edit .btn[data-variant="ghost"]')?.click());
  expect(field()).toBeNull();
  await act(async () => useStore.setState({ projectId: "b" }));
  await act(async () => useStore.setState({ projectId: "a" }));
  expect(field()).toBeNull();
  await act(async () => root.unmount());
  el.remove();
});

it("yazma sürerken pencere kapanıp taslak değiştirildiyse yeni metin silinmez", async () => {
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  const field = () => el.querySelector<HTMLTextAreaElement>("#vw-next");
  const yaz = (text: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field(), text);
    field()!.dispatchEvent(new Event("input", { bubbles: true }));
  });
  const yanit = (cmd: string, v: unknown) => act(async () => bekleyen.filter((x) => x.cmd === cmd).at(-1)!.done(v));
  await act(async () => root.render(createElement(ProjectPage)));
  await act(async () => el.querySelector<HTMLButtonElement>(".kv .vw-inline")?.click());
  await yaz("ilk hâli");
  await act(async () => el.querySelector<HTMLButtonElement>('.vw-edit .btn[data-variant="primary"]')?.click());
  await yanit("vault.propose", { path: "a.md", sha256: "x", diff: [], truncated: false });
  await act(async () => document.querySelector<HTMLButtonElement>('.vw-actions .btn[data-variant="primary"]')?.click());
  await act(async () => document.querySelector<HTMLButtonElement>('.vw-actions .btn[data-variant="ghost"]')?.click());
  await yaz("sonradan eklenen");
  await yanit("vault.apply", { status: "written" });
  expect(field()?.value).toBe("sonradan eklenen");
  await act(async () => root.unmount());
  el.remove();
});
