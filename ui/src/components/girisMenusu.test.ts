// @vitest-environment jsdom
// Giriş gereken hesap: "+ Yeni" menüsünde açılamazsa neden menüde yazar; başlatma düğmesine çift tık iki giriş terminali açmaz.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const request = vi.fn<(cmd: string) => Promise<unknown>>();
vi.mock("../app/connection", () => ({ client: { request: (c: string) => request(c) } }));

const { LaunchPanel, NewMenu } = await import("./Launch");
const { useTemplateStore } = await import("./Templates");
const opens = () => request.mock.calls.filter(([c]) => c === "terminal.open").length;

beforeEach(() => {
  request.mockReset();
  useStore.setState({
    view: "terminals", launchOpen: true, launchTarget: { kind: "chief" }, terminals: [], projects: [],
    profiles: [{ name: "claude", label: "Claude", available: true }] as never,
    accounts: [{ id: "a1", tool: "claude", label: "Hesap 1", logged_in: false }] as never,
  });
});

async function mount(view: typeof NewMenu | typeof LaunchPanel = NewMenu) {
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(view as typeof NewMenu)));
  const claude = () => el.querySelector<HTMLButtonElement>(".new-agent-main, .launch-btn");
  return { el, claude, done: async () => { await act(async () => root.unmount()); el.remove(); } };
}

it("giriş terminali açılamazsa menü açık kalır ve nedeni yazar", async () => {
  request.mockImplementation((c) => c === "terminal.open" ? Promise.reject(new Error("Bağlantı yok")) : new Promise(() => undefined));
  const { el, claude, done } = await mount();
  await act(async () => claude()?.click());
  expect(opens()).toBe(1);
  expect(useStore.getState().launchOpen).toBe(true);
  expect(el.querySelector('.new-pop [role="alert"]')?.textContent).toBe("Bağlantı yok");
  expect(claude()?.disabled).toBe(false);
  await done();
});

it("giriş terminali açılırken ikinci tık yeni istek yollamaz", async () => {
  request.mockImplementation(() => new Promise(() => undefined));
  const { claude, done } = await mount(LaunchPanel);
  await act(async () => claude()?.click());
  await act(async () => claude()?.click());
  expect(opens()).toBe(1);
  expect(claude()?.disabled).toBe(true);
  await done();
});

it("açılış sürerken menü ya da sayfa kapanırsa hata üst çubukta söylenir, yeniden açılan menüde eskisi durmaz", async () => {
  let fail: (e: Error) => void = () => undefined;
  request.mockImplementation((c) => c === "terminal.open" ? new Promise((_, no) => { fail = no; }) : new Promise(() => undefined));
  useStore.setState({ notice: "", accounts: [{ id: "a1", tool: "claude", label: "Hesap 1", logged_in: true }] as never });
  const menu = await mount();
  await act(async () => menu.claude()?.click());
  await act(async () => { document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })); }); // dışarı tık menüyü kapatır
  expect(useStore.getState().launchOpen).toBe(false);
  await act(async () => fail(new Error("Klasör yok")));
  expect(useStore.getState().notice).toBe("Klasör yok");
  await act(async () => useStore.setState({ launchOpen: true }));
  expect(menu.el.querySelector('[role="alert"]')).toBeNull();
  await menu.done();

  useStore.setState({ notice: "" });
  const panel = await mount(LaunchPanel);
  await act(async () => panel.claude()?.click());
  await panel.done(); // başka sayfaya geçildi
  await act(async () => fail(new Error("Hesap yok")));
  expect(useStore.getState().notice).toBe("Hesap yok");
});

it("menüden başlatılan şablon menü kapandıktan sonra açılamazsa hata üst çubukta söylenir", async () => {
  let fail: (e: Error) => void = () => undefined;
  request.mockImplementation(() => new Promise((_, no) => { fail = no; }));
  useTemplateStore.setState({ items: [{ id: "s1", label: "Hızlı", profile: "claude", where: "chief", builtin: false }] as never, loaded: true, failed: false });
  useStore.setState({ notice: "", accounts: [] });
  const { el, done } = await mount();
  await act(async () => el.querySelector<HTMLButtonElement>(".tpl-chip")?.click());
  await act(async () => { document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })); });
  await act(async () => fail(new Error("Şablon silinmiş")));
  expect(useStore.getState().notice).toBe("Şablon silinmiş");
  await done();
});
