// @vitest-environment jsdom
// Bir projede yazılmakta olan "Sıradaki adım" taslağı, sayfa açıkken geçilen başka projeye taşınmaz.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const handoff = (next: string) => ({ active_goal: null, last_step: null, next_step: next, open_question: null, raw: null });
vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => new Promise(() => undefined)) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { ProjectPage } = await import("./ProjectPage");

it("proje değişince önceki projenin taslağı yeni projede görünmez", async () => {
  useStore.setState({
    view: "project", projectId: "a", asideOpen: true, terminals: [],
    projects: [{ id: "a", name: "A", workers: [] }, { id: "b", name: "B", workers: [] }],
    details: {
      a: { handoff: handoff("A adımı"), git: null, decisions: [] },
      b: { handoff: handoff("B adımı"), git: null, decisions: [] },
    } as never,
  });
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
