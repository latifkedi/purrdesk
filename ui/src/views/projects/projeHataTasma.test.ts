// @vitest-environment jsdom
// Bir projede çıkan hata (terminal açma, sabitleme), sayfa açıkken geçilen başka projenin altında görünmez.
import { act, createElement } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

const m = vi.hoisted(() => ({ request: vi.fn<(cmd: string) => Promise<unknown>>() }));
vi.mock("../../app/connection", () => ({ client: { request: m.request } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { ProjectPage } = await import("./ProjectPage");

beforeEach(() => {
  m.request.mockImplementation((cmd) => cmd === "terminal.open" ? Promise.reject(new Error("A klasörü yok"))
    : cmd === "settings.set" ? Promise.reject(new Error("A sabitlenemedi")) : new Promise(() => undefined));
  const term = (id: string, project_id: string) => ({ id, project_id, profile: "pwsh", title: id, status: "running" });
  useStore.setState({
    view: "project", projectId: "a", asideOpen: false, notice: "", settings: {}, accounts: [],
    projects: [{ id: "a", name: "A", folder: "C:/a", workers: [] }, { id: "b", name: "B", folder: "C:/b", workers: [] }] as never,
    profiles: [{ name: "pwsh", label: "PowerShell", available: true }] as never,
    terminals: [term("ta", "a"), term("tb", "b")] as never,
  });
});
afterEach(cleanup);

it("terminal açma ve sabitleme hatası öbür projeye taşınmaz", async () => {
  render(createElement(ProjectPage));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /PowerShell/ })); });
  await act(async () => { fireEvent.click(screen.getByRole("radio", { name: "Pasif" })); });
  expect(screen.getAllByRole("alert").map((x) => x.textContent)).toEqual(["A sabitlenemedi", "A klasörü yok"]);
  await act(async () => useStore.setState({ projectId: "b" }));
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("B");
  expect(screen.queryAllByRole("alert").map((x) => x.textContent)).toEqual([]);
});
