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
