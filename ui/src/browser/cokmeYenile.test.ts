// @vitest-environment jsdom
// Çöken sekme: ölü görünüm çökme kartını örtmemeli, "Yenile" sayfayı gerçekten yeniden yüklemeli.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(async () => ({})) } }));

const actions = await import("../app/actions");
const { BrowserPane } = await import("./BrowserPane");
const { isPageMounted, markPageMounted } = await import("./bridge");

/** Kabuğun `browser_mount` davranışı: aynı kimlik varsa görünüm yeniden kullanılır, adrese gidilmez. */
const shell = new Map<string, string>();
const loads: string[] = [];
const invoke = async (cmd: string, args: { pageId: string; url: string }) => {
  if (cmd === "browser_close") shell.delete(args.pageId);
  if (cmd === "browser_mount" && !shell.has(args.pageId)) {
    shell.set(args.pageId, args.url);
    loads.push(args.url);
  }
  return null;
};

let root: Root;
let host: HTMLElement;
const wait = () => act(async () => { await new Promise((r) => setTimeout(r, 60)); });

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = { invoke };
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 800, 600));
  shell.clear();
  loads.length = 0;
  actions.resetBrowserActionState();
  useStore.setState({ terminals: [], browserPages: [], settings: {}, terminalId: null, view: "terminals", kasa: null });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  delete (window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
});

async function openPane(url: string): Promise<string> {
  const id = actions.openBrowserPage(url, { newTab: true })!;
  markPageMounted(id, false);
  act(() => root.render(createElement(BrowserPane, { pageId: id, visible: true, focused: true })));
  await wait();
  return id;
}

describe("çöken sekme", () => {
  it("çökünce ölü görünüm kapanır, Yenile sayfayı yeniden yükler", async () => {
    const id = await openPane("https://ornek.example.com/a");
    expect(loads).toEqual(["https://ornek.example.com/a"]);
    act(() => actions.applyBrowserCrashedEvent({ pageId: id, reason: "render_process_exited" }));
    await wait();
    expect(shell.has(id)).toBe(false);
    act(() => host.querySelector<HTMLButtonElement>("[data-testid='browser-crash-card'] button")!.click());
    await wait();
    expect(loads).toEqual(["https://ornek.example.com/a", "https://ornek.example.com/a"]);
    expect(isPageMounted(id)).toBe(true);
  });

  it("pencere yenilenince kabukta kalan aynı kimlikli eski görünüm yeni sekmede gösterilmez", async () => {
    shell.set("p1", "https://eski.example.com/");
    const id = await openPane("https://yeni.example.com/");
    expect(id).toBe("p1");
    expect(shell.get(id)).toBe("https://yeni.example.com/");
  });

  it("takılan sayfa kapatılmaz, çöktü sayılmaz; uyarı görünür", async () => {
    const id = await openPane("https://ornek.example.com/form");
    act(() => actions.applyBrowserCrashedEvent({ pageId: id, reason: "render_process_unresponsive" }));
    await wait();
    expect(shell.has(id)).toBe(true);
    expect(isPageMounted(id)).toBe(true);
    expect(host.querySelector("[data-testid='browser-crash-card']")).toBeNull();
    expect(host.querySelector("[role='alert']")?.textContent).toMatch(/yanıt vermiyor|isn't responding/);
  });
});
