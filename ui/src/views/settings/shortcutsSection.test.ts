// @vitest-environment jsdom
// Kısayollar: ayardan birleşen tablo, çakışma ve yasak tuşlar, tuş bekleme ekranı.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { client } from "../../app/connection";
import { comboHint, eventCombo, comboOf, comboProblem, mergeShortcuts, resolveShortcut, SHORTCUTS, SHORTCUTS_KEY } from "../../lib/shortcuts";
import { useStore } from "../../lib/store";
import { ShortcutsSection } from "./ShortcutsSection";

const combo = (raw: unknown, id: string) => mergeShortcuts(raw).find((s) => s.id === id)!.combo;
const setRaw = (raw: unknown) => useStore.setState({ settings: raw === undefined ? {} : { [SHORTCUTS_KEY]: raw as never } });

beforeEach(() => { setRaw(undefined); vi.spyOn(client, "request").mockResolvedValue({} as never); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); setRaw(undefined); });

describe("mergeShortcuts", () => {
  it("varsayılanlar kendi aralarında ve yasak tuşlarla çakışmaz", () => {
    for (const s of SHORTCUTS) if (s.id !== "project") expect(comboProblem(s.combo, s.id, SHORTCUTS), s.id).toBeNull();
  });

  it("bozuk ayar, bilinmeyen kimlik ve yasak tuş varsayılanı değiştirmez", () => {
    for (const raw of [null, undefined, [], "x", 5, { split: 3 }, { yok: "Ctrl+J" }, { split: "Ctrl+C" }, { split: "Alt+J" }, { project: "Ctrl+J" }]) {
      expect(mergeShortcuts(raw)).toEqual(SHORTCUTS);
    }
  });

  it("değişen kısayol geçerli olur, ikinci varsayılan tuş bırakılır; boş değer kapatır", () => {
    setRaw({ split: "Ctrl+J", aside: "" });
    expect(resolveShortcut("Ctrl+J")).toEqual({ id: "split" });
    expect(resolveShortcut("Ctrl+Shift+D")).toBeNull();
    expect(resolveShortcut("Ctrl+\\")).toBeNull();
    expect(resolveShortcut("Ctrl+B")).toBeNull();
    expect(comboHint("aside")).toBe("");
    setRaw(undefined);
    expect(resolveShortcut("Ctrl+\\")).toEqual({ id: "split" }); // ters eğik çizgisi AltGr'de olmayan klavyeler
    expect(resolveShortcut("Ctrl+Shift+D")).toEqual({ id: "split" });
    expect(comboOf("pane.next")).toBe("Ctrl+Shift+→");
  });

  it("iki kısayol yer değiştirebilir; aynı tuşu isteyen ikincisi varsayılanda kalır", () => {
    const swap = { split: "Ctrl+B", aside: "Ctrl+Shift+D" };
    expect([combo(swap, "split"), combo(swap, "aside")]).toEqual(["Ctrl+B", "Ctrl+Shift+D"]);
    const clash = { palette: "Ctrl+J", split: "Ctrl+J" };
    expect([combo(clash, "palette"), combo(clash, "split")]).toEqual(["Ctrl+J", "Ctrl+Shift+D"]);
  });
});

it("Türkçe klavyede ı ve i ayrı tuştur", () => {
  const ev = (key: string) => eventCombo({ key, ctrlKey: true, shiftKey: false, altKey: false, metaKey: false });
  expect([ev("i"), ev("ı")]).toEqual(["Ctrl+I", "Ctrl+ı"]);
  setRaw({ split: "Ctrl+I" });
  expect([resolveShortcut("Ctrl+I"), resolveShortcut("Ctrl+ı")]).toEqual([{ id: "split" }, null]);
  setRaw(undefined);
});

describe("Kısayollar ekranı", () => {
  const row = (id: string) => within(screen.getByTestId(`kisayol-${id}`));
  const saved = () => vi.mocked(client.request).mock.calls.filter((c) => c[0] === "settings.set").map((c) => (c[1] as { value: unknown }).value);
  const press = (init: KeyboardEventInit) => fireEvent.keyDown(window, init);

  it("tuş beklenirken basılan birleşim kaydedilir ve başka kısayolu çalıştırmaz", async () => {
    const other = vi.fn();
    window.addEventListener("keydown", other);
    render(createElement(ShortcutsSection));
    fireEvent.click(row("split").getByRole("button", { name: /kısayolu değiştir/ }));
    press({ key: "Control", ctrlKey: true });
    await act(async () => { press({ key: "j", ctrlKey: true }); });
    expect(saved()).toEqual([{ split: "Ctrl+J" }]);
    expect(row("split").getByText("Ctrl+J")).toBeTruthy();
    expect(other).not.toHaveBeenCalled();
    press({ key: "j", ctrlKey: true });
    expect(other).toHaveBeenCalledTimes(1); // bekleme bitti: tuşlar yine geçer
    window.removeEventListener("keydown", other);
  });

  it("çakışan ya da Ctrl'siz tuş açıklanır ve beklemeye devam edilir; Esc vazgeçer", async () => {
    render(createElement(ShortcutsSection));
    fireEvent.click(row("split").getByRole("button", { name: /kısayolu değiştir/ }));
    press({ key: "k", ctrlKey: true });
    expect(screen.getByRole("alert").textContent).toContain("Komut paleti");
    press({ key: "j" });
    expect(screen.getByRole("alert").textContent).toContain("Ctrl");
    press({ key: "Escape" });
    expect(screen.queryByRole("status")).toBeNull();
    expect(saved()).toEqual([]);
  });

  it("kapatılır, varsayılana dönünce ayardan silinir; Ctrl+1..9 değiştirilemez", async () => {
    render(createElement(ShortcutsSection));
    expect(row("project").queryByRole("button")).toBeNull();
    await act(async () => { fireEvent.click(row("attention").getByRole("button", { name: /kısayolu kapat/ })); });
    expect(row("attention").getByText("Kapalı")).toBeTruthy();
    await act(async () => { fireEvent.click(row("attention").getByRole("button", { name: /varsayılana dön/ })); });
    expect(saved()).toEqual([{ attention: "" }, {}]);
    expect(row("attention").getByText("Ctrl+Shift+A")).toBeTruthy();
  });

  it("varsayılan tuş başka işe verildiyse geri dönüş onu sessizce silmez", async () => {
    setRaw({ palette: "Ctrl+J", split: "Ctrl+K" });
    render(createElement(ShortcutsSection));
    await act(async () => { fireEvent.click(row("palette").getByRole("button", { name: /varsayılana dön/ })); });
    expect(screen.getByRole("alert").textContent).toContain("Yan yana böl");
    expect(saved()).toEqual([]);
    expect(row("split").getByText("Ctrl+K")).toBeTruthy();
  });
});
