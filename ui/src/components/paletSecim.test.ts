// @vitest-environment jsdom
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

const m = vi.hoisted(() => ({ search: null as null | ((r: unknown) => void), fail: null as null | ((e: Error) => void) }));
vi.mock("../app/connection", () => ({
  client: { request: vi.fn((method: string) => method === "search.global"
    ? new Promise((resolve, reject) => { m.search = resolve; m.fail = reject; }) : Promise.resolve({ items: [] })) },
}));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { Palette } = await import("./Palette");
afterEach(cleanup);

it("ok tuşuyla seçilen komut, arama sonuçları sonradan gelince de seçili kalır", async () => {
  Element.prototype.scrollIntoView = () => undefined;
  useStore.setState({ paletteOpen: true });
  const ui = render(createElement(Palette));
  const input = ui.getByRole("combobox");
  fireEvent.change(input, { target: { value: "ayarlar" } });
  fireEvent.keyDown(input, { key: "ArrowDown" });
  const chosen = () => ui.getAllByRole("option").find((o) => o.getAttribute("aria-selected") === "true")?.textContent;
  const before = chosen();
  expect(before).toBeTruthy();
  await waitFor(() => expect(m.search).not.toBeNull());
  const count = ui.getAllByRole("option").length;
  m.search!({ results: [{ id: "s1", kind: "session", title: "Ayarlar konuşması", snippet: [], session_id: "x" }], counts: { session: 1 }, more: false, indexing: false });
  await waitFor(() => expect(ui.getAllByRole("option").length).toBe(count + 1));
  expect(chosen()).toBe(before);
});

it("sonuç yokken dizinleme sürüyorsa ya da arama düştüyse nedeni yazar", async () => {
  useStore.setState({ paletteOpen: true });
  const ui = render(createElement(Palette));
  const ara = async (q: string) => {
    m.search = null;
    fireEvent.change(ui.getByRole("combobox"), { target: { value: q } });
    await waitFor(() => expect(m.search).not.toBeNull());
  };
  await ara("zzqqxx");
  m.search!({ results: [], counts: {}, more: false, indexing: true });
  await ui.findByText(/geçmiş dizinleniyor/);
  await ara("zzqqxy");
  m.fail!(new Error("koptu"));
  await ui.findByText("Arama yapılamadı; yeniden dene");
});
