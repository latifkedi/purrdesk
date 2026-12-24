// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(async () => ({})) } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const actions = await import("../app/actions");
const { BrowserPane } = await import("./BrowserPane");

it("adres kutusu odaktayken sekme değişirse yazılan görünür ve o adrese gidilir", async () => {
  const a = actions.openBrowserPage("https://a.example.com", { newTab: true })!;
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(BrowserPane, { pageId: a, visible: true, focused: true })));
  const input = el.querySelector<HTMLInputElement>(".browser-url-input")!;
  await act(async () => input.focus());
  let b = "";
  await act(async () => { b = actions.openBrowserTab(a, "")!; });
  expect(document.activeElement).toBe(input);
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "b.example.com");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(input.value).toBe("b.example.com");
  await act(async () => { input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
  expect(actions.findBrowserTab(useStore.getState().browserPages, b)?.tab.url).toBe("https://b.example.com");
  await act(async () => root.unmount());
  el.remove();
});
