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
  localStorage.clear();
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

it("uygulama yeniden açılınca bölmeler aynı kimlikle, sekmeleri ve etkin sekmesiyle döner; kayıtsız ve kapanan dönmez", async () => {
  const a = await pencere();
  let p1 = "", p2 = "", p3 = "";
  act(() => { p1 = a.actions.openBrowserPage("https://a.example.com/x?y=1", { newTab: true })!; });
  act(() => { p2 = a.actions.openBrowserTab(p1, "https://b.example.com/")!; });
  act(() => { p3 = a.actions.openBrowserPage("https://kapanan.example.com/", { newTab: true })!; });
  act(() => { a.actions.openBrowserPage("https://gizli.example.com/", { newTab: true, incognito: true }); });
  await act(async () => { await a.actions.closeBrowserPage(p3); });
  a.kapat();
  sessionStorage.clear(); // yeni süreç: oturum deposu boş başlar

  const b = await pencere();
  const pages = b.useStore.getState().browserPages;
  expect(pages.map((p) => [p.id, p.activeTabId, p.tabs!.map((x) => x.url)])).toEqual([[p1, p2, ["https://a.example.com/x", "https://b.example.com/"]]]);
  expect((await import("./closedTabs")).lastSessionTabs()).toEqual([]); // açılmış sekmeler ayrıca önerilmez
  // Son bölme de kapanınca bir sonraki açılış boş başlar.
  await act(async () => { await b.actions.closeBrowserPage(p1); await b.actions.closeBrowserPage(p2); });
  b.kapat();
  sessionStorage.clear();
  expect((await pencere()).useStore.getState().browserPages).toEqual([]);
});

it("bozuk bölme kaydı ve güvensiz adres atlanır", async () => {
  localStorage.setItem("masa.tarayici_bolmeler", JSON.stringify([null, { id: "x" }, { id: "p4", active: "p9", tabs: [{ id: "p4", url: "file:///C:/a", title: "" }, { id: "p5", url: "https://c.example.com/", title: "C" }, 7] }]));
  const { openingPanes } = await import("./closedTabs");
  expect(openingPanes().map((p) => [p.id, p.activeTabId, p.url])).toEqual([["p4", "p5", "https://c.example.com/"]]);
  localStorage.setItem("masa.tarayici_bolmeler", "{bozuk");
  expect(openingPanes()).toEqual([]);
});
