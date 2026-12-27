// @vitest-environment jsdom
// Vault'a yazma penceresi: önceki düzenlemenin geç gelen farkı ya da "yazıldı"sı yenisinde görünmemeli.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ wait: [] as { cmd: string; done: (v: unknown) => void; fail: (e: Error) => void }[] }));
vi.mock("../app/connection", () => ({ client: { request: (cmd: string) => new Promise((done, fail) => m.wait.push({ cmd, done, fail })) } }));
const { useStore } = await import("../lib/store");
const { VaultWriteDialog } = await import("./VaultWriteDialog");
afterEach(() => { cleanup(); m.wait.length = 0; });

const edit = (value: string) => ({ kind: "next_step", project_id: value, value }) as never;
const oneri = (path: string) => ({ path, sha256: "x", diff: [{ op: "add", text: `satır ${path}` }], truncated: false });
const el = (e: never | null) => createElement(VaultWriteDialog, { edit: e, onClose: () => undefined, onDone: () => bitti() });
const bitti = vi.fn();

it("geç gelen fark ve yazma sonucu yeni düzenlemeye karışmaz", async () => {
  const ui = render(el(edit("a")));
  await act(async () => m.wait[0].done(oneri("a.md")));
  fireEvent.click(screen.getByRole("button", { name: /Onayla/ }));
  ui.rerender(el(null)); // yazma sürerken kapandı
  ui.rerender(el(edit("b")));
  await act(async () => m.wait[1].done({ status: "written" }));
  expect(bitti).toHaveBeenCalledTimes(1); // yazılan yine bildirilir
  expect(screen.queryByRole("status")).toBeNull();
  ui.rerender(el(edit("c")));
  await act(async () => m.wait[3].done(oneri("c.md")));
  await act(async () => m.wait[2].done(oneri("b.md")));
  expect(screen.getByText("c.md")).toBeTruthy();
  expect(screen.queryByText("b.md")).toBeNull();
});

it("yazma sürerken pencere kapanırsa yazılamadığı üst çubukta söylenir", async () => {
  for (const [sonuc, metin] of [[new Error("Bağlantı koptu"), "Bağlantı koptu"], [{ status: "conflict", proposal: oneri("a.md") }, "Nota yazılamadı"]] as const) {
    useStore.setState({ notice: "" });
    m.wait.length = 0;
    const ui = render(el(edit("a")));
    await act(async () => m.wait[0].done(oneri("a.md")));
    fireEvent.click(screen.getByRole("button", { name: /Onayla/ }));
    ui.rerender(el(null));
    await act(async () => (sonuc instanceof Error ? m.wait[1].fail(sonuc) : m.wait[1].done(sonuc)));
    expect(useStore.getState().notice).toContain(metin);
    ui.unmount();
  }
});
