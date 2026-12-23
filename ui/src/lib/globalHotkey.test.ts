// @vitest-environment jsdom
// Genel kısayol: açılışta kabuğa kayıt, dolu tuşta ayarın değişmemesi, Rust listesiyle eşitlik.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { client } from "../app/connection";
import { ShortcutsSection } from "../views/settings/ShortcutsSection";
import { applyGlobalHotkey, GLOBAL_HOTKEY_KEY, globalHotkey, GLOBAL_HOTKEYS, startGlobalHotkey } from "./globalHotkey";
import { useStore } from "./store";

const invoke = vi.fn();
const w = window as unknown as { __TAURI_INTERNALS__?: unknown };

beforeEach(async () => {
  invoke.mockReset().mockResolvedValue(null);
  w.__TAURI_INTERNALS__ = { invoke };
  vi.spyOn(client, "request").mockResolvedValue({} as never);
  await applyGlobalHotkey("");
  invoke.mockClear();
  useStore.setState({ settings: {}, loaded: true, notice: "" });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); delete w.__TAURI_INTERNALS__; useStore.setState({ settings: {}, loaded: false, notice: "" }); });

it("liste kabuktaki listeyle aynı; bozuk ayar kapalı sayılır", () => {
  const rust = readFileSync("../shell/src-tauri/src/kisayol.rs", "utf-8");
  expect([...rust.matchAll(/^ {8}"([^"]+)" => \(/gm)].map((m) => m[1])).toEqual([...GLOBAL_HOTKEYS]);
  for (const bad of [undefined, null, 5, "Ctrl+C", ""]) expect(globalHotkey(bad)).toBe("");
});

it("açılışta kayıtlı tuş kaydedilir; kapalıysa kabuk hiç çağrılmaz; dolu tuş bildirilir", async () => {
  const stop = startGlobalHotkey();
  expect(invoke).not.toHaveBeenCalled();
  invoke.mockRejectedValueOnce("kisayol_dolu");
  await act(async () => { useStore.setState({ settings: { [GLOBAL_HOTKEY_KEY]: "Win+Alt+P" } }); });
  expect(invoke).toHaveBeenCalledExactlyOnceWith("genel_kisayol", { combo: "Win+Alt+P" });
  expect(useStore.getState().notice).toContain("başka bir programda");
  // Ayarlar'da tuş açık görünür ama çalışmadığı yazar; yeniden denenince yazı kalkar.
  render(createElement(ShortcutsSection));
  expect(screen.getByTestId("genel-kisayol").textContent).toContain("Şu an çalışmıyor");
  await act(async () => { fireEvent.click(screen.getByText("Yeniden dene")); });
  expect(invoke).toHaveBeenLastCalledWith("genel_kisayol", { combo: "Win+Alt+P" });
  expect(screen.getByTestId("genel-kisayol").textContent).not.toContain("Şu an çalışmıyor");
  await act(async () => { useStore.setState({ settings: { [GLOBAL_HOTKEY_KEY]: "Ctrl+Shift+F12" } }); });
  expect(invoke).toHaveBeenLastCalledWith("genel_kisayol", { combo: "Ctrl+Shift+F12" });
  stop();
});

it("ayar ekranı: önce kabuk kaydeder, alamazsa ayar yazılmaz", async () => {
  render(createElement(ShortcutsSection));
  const select = screen.getByLabelText("Genel kısayol") as HTMLSelectElement;
  invoke.mockRejectedValueOnce("kisayol_dolu");
  await act(async () => { fireEvent.change(select, { target: { value: "Ctrl+Shift+Space" } }); });
  expect(screen.getByRole("alert").textContent).toContain("Ctrl+Shift+Boşluk");
  expect(client.request).not.toHaveBeenCalled();
  expect(select.value).toBe("");
  await act(async () => { fireEvent.change(select, { target: { value: "Win+Alt+P" } }); });
  expect(client.request).toHaveBeenCalledWith("settings.set", { key: GLOBAL_HOTKEY_KEY, value: "Win+Alt+P" });
  expect(select.value).toBe("Win+Alt+P");
  await act(async () => { fireEvent.change(select, { target: { value: "" } }); });
  expect(invoke).toHaveBeenLastCalledWith("genel_kisayol", { combo: null });
});
