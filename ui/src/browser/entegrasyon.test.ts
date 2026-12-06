// Tümleştirme borcu: masa://browser-shutdown (kapanışta süre flush'ı) ve closed_by_page (window.close()) uçtan uca bağlantısı.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "../lib/store";
import { BROWSER_CLOSED_BY_PAGE, BROWSER_EVENT_SHUTDOWN } from "./ipc";

const sent: Array<{ method: string; params: Record<string, unknown> }> = [];

vi.mock("../app/connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      sent.push({ method, params });
      if (method === "browser.visit.record") {
        return Promise.resolve({ recorded: true, reason: "ok", visit: { id: 7, url: params.url, host: "x", title: "", visited_at: 0, duration_ms: 0 } });
      }
      return Promise.resolve({});
    }),
  },
}));

const actions = await import("../app/actions");

beforeEach(() => {
  sent.length = 0;
  actions.resetBrowserActionState();
  useStore.setState({
    terminals: [], browserPages: [], settings: {}, browserExclusions: { defaults: [], custom: [] }, terminalId: null, notice: "", view: "terminals",
  });
});

describe("kabuk olayları arayüze bağlı", () => {
  it("olay adları Rust sabitleriyle birebir", () => {
    const rs = readFileSync(new URL("../../../shell/src-tauri/src/browser.rs", import.meta.url), "utf8");
    expect(rs).toContain(`const EV_SHUTDOWN: &str = "${BROWSER_EVENT_SHUTDOWN}";`);
    expect(rs).toContain(`"reason": "${BROWSER_CLOSED_BY_PAGE}"`);
  });

  it("useBrowserBridge shutdown olayını dinleyip flushBrowserVisits çağırır", () => {
    const src = readFileSync(new URL("./useBrowserBridge.ts", import.meta.url), "utf8");
    expect(src).toContain("BROWSER_EVENT_SHUTDOWN");
    expect(src).toContain("flushBrowserVisits");
  });

  it("closed_by_page: çökme kartı yerine bölme kapanır", async () => {
    const id = actions.openBrowserPage("https://ornek.com/a", { newTab: true })!;
    expect(useStore.getState().browserPages).toHaveLength(1);
    actions.applyBrowserCrashedEvent({ pageId: id, reason: BROWSER_CLOSED_BY_PAGE });
    await Promise.resolve();
    expect(useStore.getState().browserPages).toEqual([]);
  });

  it("gerçek çökme hâlâ kartı gösterir, bölme kalır", () => {
    const id = actions.openBrowserPage("https://ornek.com/a", { newTab: true })!;
    actions.applyBrowserCrashedEvent({ pageId: id, reason: "ProcessFailed" });
    expect(useStore.getState().browserPages[0]?.crashed).toBe("ProcessFailed");
  });

  it("shutdown flush: yalnız ziyaret kaydı olan normal sekmelere süre gönderilir; kayıtsız sekmeye istek yok", async () => {
    const normal = actions.openBrowserPage("https://ornek.com/a", { newTab: true })!;
    const gizli = actions.openBrowserPage("https://ornek.com/g", { incognito: true, newTab: true })!;
    await actions.recordBrowserVisit(normal, "https://ornek.com/a", "A");
    sent.length = 0;
    await actions.flushBrowserVisits();
    const rec = sent.filter((r) => r.method === "browser.visit.record");
    expect(rec).toHaveLength(1);
    expect(rec[0]?.params).toMatchObject({ visit_id: 7, incognito: false });
    expect(JSON.stringify(sent)).not.toContain("ornek.com/g");
    expect(gizli).not.toBe(normal);
  });
});
