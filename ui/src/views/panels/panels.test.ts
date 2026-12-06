// Paket D: veri panelleri ana ekrandan Paneller sayfasına taşındı; hava şehir seçimi; gezinme ve ekmek kırıntısı.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataPanel } from "../../lib/protocol.gen";
import { hashToRoute, readUiState, routeToHash, UI_STATE_KEY } from "../../lib/route";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";
import { foldPlace, placeDetail, samePlace } from "../../lib/weather";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { Panels } = await import("./Panels");
const { PanelsGlance, glanceText } = await import("./PanelsGlance");
const { Home } = await import("../home/Home");
const { Sidebar, TopBar } = await import("../../components/Shell");
const { CityPicker } = await import("./CityPicker");

const NOW = Date.now();
const panel = (name: string, data: unknown, o: Partial<DataPanel> = {}): DataPanel => ({
  name, title: name === "hava" ? "Hava" : name === "piyasa" ? "Piyasa" : "Haberler", privacy: "E0", interval_s: 1800,
  stale_after_s: 5400, stale: false, generated_at: NOW, last_error: null, last_error_at: null, problem: null, data: data as DataPanel["data"], ...o,
});
const HAVA = { location: "İzmir", timezone: "Europe/Istanbul", current: { temp: 14.4, code: 2, wind: 9 },
  days: [{ date: "2026-11-24", code: 2, tmax: 16, tmin: 9, precip: 10 }] };
const PIYASA = { items: [{ key: "USDTRY", label: "USD/TRY", value: 41.23, change_pct: 0.12, spark: [], stale: false }] };
const HABER = { items: [{ title: "Başlık", url: "https://ornek.org/a", source: "Kaynak", published_at: "", stale: false }] };
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ panels: [], view: "home", weatherPending: null, settings: {}, projects: [], tasks: [], agents: [], terminals: [], attention: [] } as Partial<Store>);
});

describe("yönlendirme", () => {
  it("#/paneller ↔ panels; parametresiz #/panel Paneller'e döner", () => {
    expect(routeToHash({ view: "panels" })).toBe("#/paneller");
    expect(hashToRoute("#/paneller")).toEqual({ view: "panels" });
    expect(hashToRoute("#/panel")).toEqual({ view: "panels" });
    expect(hashToRoute("#/panel/limit")).toEqual({ view: "panel", panelId: "limit" });
    // W1-C: eski iskelet bağlantıları panelin kendi sayfasına gider
    for (const [old, page] of [["weather", "hava"], ["markets", "piyasa"], ["news", "haber"]] as const) {
      expect(hashToRoute(`#/panel/${old}`)).toEqual({ view: "panels", panelId: page });
      expect(readUiState({ [UI_STATE_KEY]: { view: "panel", panelId: old } }, [])).toEqual({ view: "panels", panelId: page });
    }
  });
});

describe("taşıma: veri panelleri Paneller sayfasında, ana ekranda yalnız özet", () => {
  it("ana ekran kart ızgarası ve veri paneli kartı içermez; özet satırı ve bağlantı var", () => {
    syncStore({ panels: [panel("hava", HAVA), panel("piyasa", PIYASA), panel("haber", HABER)] } as Partial<Store>);
    const home = renderToStaticMarkup(createElement(Home));
    expect(home).not.toContain("data-panel-hava");
    expect(home).not.toContain('class="panels"');
    expect(home).toContain("Panellerden özet");
    expect(home).toContain("İzmir 14°");
  });
  it("Paneller sayfası veri kartlarını ve Masa kısayollarını gösterir; hava kartında şehir düğmesi", () => {
    syncStore({ panels: [panel("hava", HAVA), panel("piyasa", PIYASA)] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Panels));
    expect(html).toContain("data-panel-hava");
    expect(html).toContain("data-panel-piyasa");
    expect(html).toContain("Limit durumu");
    expect(html).toContain("Hava için şehir seç (şu an İzmir)");
    expect(html).not.toContain("Henüz bağlı değil</span></div><span class=\"meta faint\">Takip listesi");
  });
  it("veri yokken (daemon kapalı) boş durum yazılır, kart uydurulmaz", () => {
    expect(renderToStaticMarkup(createElement(Panels))).toContain("Veri paneli yok");
    expect(renderToStaticMarkup(createElement(PanelsGlance))).toContain("Paneller sayfasında");
  });
  it("seçilen şehir için veri gelene kadar yenileniyor yazar", () => {
    syncStore({ panels: [panel("hava", HAVA)], weatherPending: "Çankaya" } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(Panels))).toContain("Çankaya için yenileniyor");
    syncStore({ weatherPending: "IZMIR" } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(Panels))).not.toContain("için yenileniyor");
  });
  it("özet okunamayan veride satır uydurmaz", () => {
    expect(glanceText(panel("hava", { bozuk: true }))).toBeNull();
    expect(glanceText(panel("piyasa", { items: [] }))).toBeNull();
    expect(glanceText(panel("hava", HAVA, { problem: "panel.toml geçersiz" }))).toBeNull();
    expect(glanceText(panel("haber", HABER))).toBe("1 başlık");
  });
});

describe("gezinme: bulunulan sayfa belli", () => {
  it("tek panel sayfasında Paneller öğesi etkin; üst çubukta üst sayfa + başlık", () => {
    syncStore({ view: "panel", panelId: "limit" } as Partial<Store>);
    const side = renderToStaticMarkup(createElement(Sidebar));
    expect(side).toMatch(/aria-current="page"[^>]*>|title="Paneller" aria-label="Paneller" aria-current="page"/);
    expect(side.match(/aria-current="page"/g)).toHaveLength(1);
    const top = renderToStaticMarkup(createElement(TopBar));
    expect(top).toContain("Paneller");
    expect(top).toContain("<b>Limit durumu</b>");
  });
  it("her görünümün üst çubukta adı var", () => {
    for (const [view, label] of [["home", "Ana ekran"], ["notes", "Notlar"], ["settings", "Ayarlar"], ["panels", "Paneller"]] as const) {
      syncStore({ view } as Partial<Store>);
      expect(renderToStaticMarkup(createElement(TopBar)), view).toContain(`<b>${label}</b>`);
    }
  });
});

describe("şehir karşılaştırma ve seçici", () => {
  it("Türkçe harf duyarsız: İ/I/ı/i, şapka, boşluk", () => {
    expect(foldPlace("İZMİR")).toBe("izmir");
    expect(foldPlace("  Şanlı   Urfa ")).toBe("sanli urfa");
    expect(samePlace("IĞDIR", "ığdır")).toBe(true);
    expect(samePlace("Iğdır", "Igdir")).toBe(true);
    expect(samePlace(null, "x")).toBe(false);
  });
  it("ayrıntı: il merkezinde il adı tekrar yazılmaz", () => {
    const base = { latitude: 1, longitude: 1, country_code: "TR" };
    expect(placeDetail({ ...base, name: "İzmir", admin1: "İzmir", country: "Türkiye" })).toBe("Türkiye");
    expect(placeDetail({ ...base, name: "Çankaya", admin1: "Ankara", country: "Türkiye" })).toBe("Ankara, Türkiye");
    expect(placeDetail({ ...base, name: "X", admin1: null, country: null })).toBe("");
  });
  it("seçici boş girişte ipucu ve mevcut şehri gösterir", () => {
    const html = renderToStaticMarkup(createElement(CityPicker, { current: "İzmir", onClose: () => undefined }));
    expect(html).toContain("Şu an: İzmir");
    expect(html).toContain("ağ olmadan da bulunur");
  });
});
