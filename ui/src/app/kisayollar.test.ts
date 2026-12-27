// @vitest-environment jsdom
import { cleanup, fireEvent, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("./connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));

import { useStore } from "../lib/store";
import { orderedProjects, PINS_KEY } from "../lib/projects";
import { useShortcuts } from "./useShortcuts";

const go = vi.fn();
const first = useStore.getState();
const project = (id: string) => ({ id, name: id, workers: [] });

beforeEach(() => {
  go.mockReset();
  useStore.setState({ ...first, go, view: "home", projects: [project("alfa"), project("beta"), project("gama")], attention: [] } as never, true);
});
afterEach(cleanup);

it("Ctrl+1 sabitlenmiş projeyi açar: ekrandaki sırayla aynı", () => {
  const settings = { [PINS_KEY]: { gama: "aktif" } };
  useStore.setState({ settings } as never);
  const beklenen = orderedProjects(useStore.getState().projects, settings, Date.now())[0].id;
  renderHook(() => useShortcuts());
  fireEvent.keyDown(window, { key: "1", code: "Digit1", ctrlKey: true });
  expect(beklenen).toBe("gama");
  expect(go).toHaveBeenCalledWith("project", { projectId: "gama" });
});

it("sıradaki bekleyen kısayolu gidilemeyen dış oturumda takılmaz", () => {
  useStore.setState({ terminals: [{ id: "t1" }], attention: [
    { session_id: "dis", provider: "claude", kind: "permission", reason: "permission", since: 1, project_id: null, terminal_id: null },
    { session_id: "ic", provider: "claude", kind: "your_turn", reason: "your_turn", since: 2, project_id: "alfa", terminal_id: "t1" },
  ] } as never);
  renderHook(() => useShortcuts());
  fireEvent.keyDown(window, { key: "A", code: "KeyA", ctrlKey: true, shiftKey: true });
  expect(go).toHaveBeenCalledWith("terminals", { terminalId: "t1", projectId: "alfa" });
});
