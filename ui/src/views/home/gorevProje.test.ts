// @vitest-environment jsdom
// Ana ekrandaki görev satırı, pano hücresi vault bağlantısı (`[[Hedef|takma]]`) olsa da kendi projesini açar.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => new Promise(() => undefined)) } }));

const { Home } = await import("./Home");

it.each(["[[Masa|masa]]", "[[Masa]]", "Masa"])("%s hücresi proje sayfasına gider", async (cell) => {
  useStore.setState({
    view: "home", projectId: null, panelId: null,
    projects: [{ id: "p-masa", name: "Masa", workers: [] }],
    tasks: [{ id: "t1", project: cell, title: "Deneme görevi", status: "çalışıyor" }] as never,
  });
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(Home)));
  await act(async () => el.querySelector<HTMLButtonElement>(".task-row")?.click());
  expect(useStore.getState()).toMatchObject({ view: "project", projectId: "p-masa" });
  await act(async () => root.unmount());
  el.remove();
});
