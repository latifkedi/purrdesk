// @vitest-environment jsdom
// Dil değişince pencere yenilenir: açık tarayıcı sekmeleri aynı kimlik ve düzenle geri gelmeli.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(async () => ({})) } }));

/** Yeni pencere: modüller baştan yüklenir, oturum deposu kalır. */
async function pencere() {
  vi.resetModules();
  const actions = await import("../app/actions");
  const { useStore } = await import("../lib/store");
  const { useBrowserBridge } = await import("./useBrowserBridge");
  const root = createRoot(document.createElement("div"));
  act(() => root.render(createElement(() => { useBrowserBridge(); return null; })));
  return { actions, useStore, kapat: () => { window.dispatchEvent(new Event("pagehide")); act(() => root.unmount()); } };
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  sessionStorage.clear();
});

it("yenilenen pencerede sekmeler, etkin sekme ve kimlik sırası korunur; kayıtsız sekme yazılmaz", async () => {
  const a = await pencere();
  let p1 = "", p2 = "";
  act(() => { p1 = a.actions.openBrowserPage("https://a.example.com/x?y=1", { newTab: true })!; });
  act(() => { p2 = a.actions.openBrowserTab(p1, "https://b.example.com/", { incognito: false })!; });
  act(() => { a.actions.openBrowserPage("https://gizli.example.com/", { newTab: true, incognito: true }); });
  a.kapat();
  expect(sessionStorage.getItem("masa.sekme_yenileme")).not.toContain("gizli.example.com");

  const b = await pencere();
  const pages = b.useStore.getState().browserPages;
  expect(pages.map((p) => [p.id, p.activeTabId, p.tabs!.map((x) => x.url)])).toEqual([[p1, p2, ["https://a.example.com/x?y=1", "https://b.example.com/"]]]);
  expect(sessionStorage.getItem("masa.sekme_yenileme")).toBeNull(); // tek kullanımlık
  let yeni = "";
  act(() => { yeni = b.actions.openBrowserPage("https://c.example.com/", { newTab: true })!; });
  expect([p1, p2]).not.toContain(yeni);
});

it("eski ya da bozuk kayıt yok sayılır", async () => {
  const { stashTabs, takeTabs } = await import("./reloadTabs");
  stashTabs([{ id: "p1", url: "https://a.example.com/", incognito: false } as never], Date.now() - 120_000);
  expect(takeTabs()).toEqual([]);
  sessionStorage.setItem("masa.sekme_yenileme", "{bozuk");
  expect(takeTabs()).toEqual([]);
});
