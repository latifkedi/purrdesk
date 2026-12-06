// U7: bileşen yuvası: store olayı/snapshot, durum yardımcıları, kart ve ana ekran çökme rozeti.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  canStartComponent, canStopComponent, componentDetail, crashedComponents, hasLiveComponent,
} from "./components";
import type { ComponentInfo } from "./protocol.gen";
import { applyEvent, applySnapshot, emptyServerData, useStore } from "./store";
import type { Store } from "./store";

vi.mock("../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
const { ComponentCard, ComponentCrashBadge } = await import("../views/panels/ComponentCard");

const comp = (o: Partial<ComponentInfo>): ComponentInfo => ({
  name: "asistan", label: "Asistan", enabled: true, status: "running", mcp: false, port: 8771, pid: 4242,
  restarts: 0, started_at: 1, next_retry_at: null, last_error: "", ...o,
});
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ components: [] } as Partial<Store>);
});

describe("U7 bileşen durumu", () => {
  it("component.changed olayı bileşeni ekler ve aynı adı günceller", () => {
    let s = applyEvent(emptyServerData(), "component.changed", comp({}));
    s = applyEvent(s, "component.changed", comp({ name: "b", label: "B", status: "stopped", port: null, pid: null }));
    s = applyEvent(s, "component.changed", comp({ status: "crashed", restarts: 1 }));
    expect(s.components.map((c) => [c.name, c.status])).toEqual([["asistan", "crashed"], ["b", "stopped"]]);
  });

  it("snapshot components alanını yükler; eski daemon'da (alan yok) boş kalır", () => {
    const base = { projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {} };
    expect(applySnapshot(emptyServerData(), { ...base, components: [comp({})] } as never).components).toHaveLength(1);
    expect(applySnapshot(emptyServerData(), base as never).components).toEqual([]);
  });

  it("başlat/durdur/acil durdur uygunluğu duruma göre", () => {
    expect(canStartComponent(comp({ status: "stopped" }))).toBe(true);
    expect(canStartComponent(comp({ status: "failed" }))).toBe(true);
    expect(canStartComponent(comp({ status: "running" }))).toBe(false);
    expect(canStartComponent(comp({ status: "disabled", enabled: false }))).toBe(false);
    expect(canStopComponent(comp({ status: "running" }))).toBe(true);
    expect(canStopComponent(comp({ status: "stopped" }))).toBe(false);
    expect(hasLiveComponent([comp({ status: "stopped" }), comp({ status: "disabled", enabled: false })])).toBe(false);
    expect(hasLiveComponent([comp({ status: "starting" })])).toBe(true);
  });

  it("crashedComponents yalnız çöken/başarısız olanı döner", () => {
    const list = [comp({ status: "running" }), comp({ name: "x", status: "crashed" }), comp({ name: "y", status: "failed" })];
    expect(crashedComponents(list).map((c) => c.name)).toEqual(["x", "y"]);
  });

  it("ayrıntı: port, pid ve geri çekilme geri sayımı; kapalıysa nasıl açılacağı", () => {
    expect(componentDetail(comp({}), 0)).toBe("port 8771 · pid 4242");
    expect(componentDetail(comp({ status: "crashed", pid: null, port: null, next_retry_at: 3000, restarts: 2 }), 1000))
      .toBe("2 sn sonra yeniden denenecek (2. çökme)");
    expect(componentDetail(comp({ status: "disabled", enabled: false, port: null, pid: null }), 0)).toContain("enabled = true");
  });
});

describe("U7 arayüz", () => {
  it("kart: kapalı bileşende Başlat yok; çalışanda Durdur ve Acil Durdur (Bileşenler) var", () => {
    syncStore({ components: [comp({}), comp({ name: "k", label: "Kapalı", status: "disabled", enabled: false, port: null, pid: null })] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(ComponentCard));
    expect(html).toContain("Sistem Bileşenleri");
    expect(html).toContain("Acil Durdur (Bileşenler)");
    expect(html).toContain("Asistan durdur");
    expect(html).not.toContain("Kapalı başlat");
    expect(html).toContain("Kapalı");
  });

  it("kart: bileşen yokken boş ipucu, acil durdur düğmesi yok", () => {
    const html = renderToStaticMarkup(createElement(ComponentCard));
    expect(html).toContain("Tanımlı bileşen yok");
    expect(html).not.toContain("Acil Durdur");
  });

  it("ana ekran rozeti yalnız çökme varken çıkar", () => {
    syncStore({ components: [comp({})] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(ComponentCrashBadge))).toBe("");
    syncStore({ components: [comp({ status: "crashed", last_error: "süreç çıktı (kod 3)" })] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(ComponentCrashBadge))).toContain("Bileşen çöktü: Asistan");
  });
});
