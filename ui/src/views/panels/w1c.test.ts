// W1-C: panel başına sayfa (#/paneller/<panel>/<sekme>), haber kategorileri, piyasa grupları, tek ızgara, Fikirler dışa aktarma.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ideasToMarkdown } from "../../lib/ideas";
import { parseMarketGroups, parseNews } from "../../lib/panelData";
import type { DataPanel, Idea } from "../../lib/protocol.gen";
import { hashToRoute, readUiState, routeToHash, UI_STATE_KEY } from "../../lib/route";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({ ideas: [], candidates: [] })) } }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { Panels } = await import("./Panels");
const { DataPanelPage, tabsFor, activeTab } = await import("../panel/DataPanelPage");
const { latestNews, HaberView } = await import("../home/panels/Haber");
const { closeLabel } = await import("../home/panels/Piyasa");

const NOW = Date.now();
const iso = (msAgo: number) => new Date(NOW - msAgo).toISOString();
const panel = (name: string, data: unknown, o: Partial<DataPanel> = {}): DataPanel => ({
  name, title: name === "piyasa" ? "Piyasa" : name === "hava" ? "Hava" : "Haberler", privacy: "E0", interval_s: 900,
  stale_after_s: 2700, stale: false, generated_at: NOW, last_error: null, last_error_at: null, problem: null, data: data as DataPanel["data"], ...o,
});

const HABER = {
  categories: [{ id: "yurtici", label: "Yurt içi" }, { id: "ekonomi", label: "Ekonomi" }, { id: "tarim", label: "Tarım" }],
  items: [
    { title: "Yurt içi başlık <img src=x onerror=alert(1)>", source: "TRT", url: "https://a.example/1", published_at: iso(3600e3), cat: "yurtici", stale: false },
    { title: "Ekonomi başlığı " + "uzun ".repeat(60), source: "BHT", url: "https://a.example/2", published_at: iso(7200e3), cat: "ekonomi", stale: false },
  ],
  sources: [
    { name: "TRT", cat: "yurtici", ok: true, error: "" },
    { name: "BHT", cat: "ekonomi", ok: true, error: "" },
    { name: "TarimTV", cat: "tarim", ok: false, error: "HttpError: zaman aşımı" },
  ],
};
const mi = (key: string, extra: object = {}) => ({ key, label: key.replace(".IS", ""), value: 100, change_pct: 1.5, spark: [1, 2, 3], as_of: iso(1000), stale: false, ...extra });
const PIYASA = {
  items: [mi("USD/TRY")],
  groups: [
    { id: "bist", label: "BIST", note: "15 dk gecikmeli", items: [mi("THYAO.IS", { name: "Türk Hava Yolları" }), mi("ASELS.IS", { as_of: iso(3 * 86400e3) })] },
    { id: "kripto", label: "Kripto", note: "", items: [] },
  ],
  notes: [],
};
const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", { location: { hash: "#/" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({ panels: [], view: "panels", panelId: null, panelSub: null, settings: {}, projects: [], tasks: [], agents: [], terminals: [], attention: [] } as Partial<Store>);
});

describe("yönlendirme: #/paneller/<panel>/<sekme>", () => {
  it("hash ↔ rota gidiş-dönüş; bilinmeyen panel listeye düşer", () => {
    expect(routeToHash({ view: "panels", panelId: "haber", sub: "yurtici" })).toBe("#/paneller/haber/yurtici");
    expect(routeToHash({ view: "panels", panelId: "haber" })).toBe("#/paneller/haber");
    expect(routeToHash({ view: "panels", panelId: "sahte", sub: "x" })).toBe("#/paneller");
    expect(hashToRoute("#/paneller/haber/yurtici")).toEqual({ view: "panels", panelId: "haber", sub: "yurtici" });
    expect(hashToRoute("#/paneller/piyasa")).toEqual({ view: "panels", panelId: "piyasa", sub: null });
    expect(hashToRoute("#/paneller/sahte/x")).toEqual({ view: "panels" });
    expect(hashToRoute("#/paneller/haber/%E0%A4%A")).toEqual({ view: "home" }); // bozuk yüzde kodu çökertmez
  });

  it("kalıcı durum: yalnız bilinen veri paneli sayfası geri yüklenir", () => {
    const st = (panelId: unknown) => readUiState({ [UI_STATE_KEY]: { view: "panels", panelId } }, []);
    expect(st("haber")).toEqual({ view: "panels", projectId: null, panelId: "haber" });
    expect(st("tasks")).toEqual({ view: "panels", projectId: null, panelId: null });
  });

  it("go('panels') bayat panel seçimini taşımaz; sekme ve panel birlikte yazılır", () => {
    useStore.getState().go("panels", { panelId: "haber", sub: "tarim" });
    expect(useStore.getState().panelId).toBe("haber");
    expect(useStore.getState().panelSub).toBe("tarim");
    useStore.getState().go("panels");
    expect(useStore.getState().panelId).toBeNull();
    expect(useStore.getState().panelSub).toBeNull();
  });
});

describe("haber: kategori sekmeleri", () => {
  it("parseNews kategorileri ve kaynak hatalarını okur; eski (kategorisiz) veri 'genel' olur", () => {
    const r = parseNews(HABER);
    expect(r.categories.map((c) => c.id)).toEqual(["yurtici", "ekonomi", "tarim"]);
    expect(r.items.map((i) => i.cat)).toEqual(["yurtici", "ekonomi"]);
    expect(r.sources[2]).toMatchObject({ cat: "tarim", ok: false });
    expect(parseNews({ items: [{ title: "x", url: "https://a.example/", source: "s", published_at: "", stale: false }] }).items[0].cat).toBe("genel");
  });

  it("tabsFor veriden gelir; eski veride tek 'Tümü'; veri yokken sekme yok; bilinmeyen sub ilk sekmeye düşer", () => {
    expect(tabsFor("haber", panel("haber", HABER)).map((t) => t.label)).toEqual(["Yurt içi", "Ekonomi", "Tarım"]);
    expect(tabsFor("haber", panel("haber", { items: [] })).map((t) => t.label)).toEqual(["Tümü"]);
    expect(tabsFor("haber", panel("haber", null))).toEqual([]);
    expect(tabsFor("hava", panel("hava", {}))).toEqual([]);
    const tabs = tabsFor("haber", panel("haber", HABER));
    expect(activeTab(tabs, "ekonomi")?.id).toBe("ekonomi");
    expect(activeTab(tabs, "yok")?.id).toBe("yurtici");
  });

  it("sekme yalnız kendi kategorisini gösterir; HTML metin olarak kalır; kaynağı çöken sekme boş durum + hata gösterir", () => {
    syncStore({ panels: [panel("haber", HABER)] } as Partial<Store>);
    const yurtici = renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: "yurtici" }));
    expect(yurtici).toContain("Yurt içi başlık");
    expect(yurtici).not.toContain("<img");  // enjeksiyon etiketi DOM'a girmez (&lt;img ... olarak kaçışlı)
    expect(yurtici).toContain("&lt;img");
    expect(yurtici).not.toContain("Ekonomi başlığı");
    const tarim = renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: "tarim" }));
    expect(tarim).toContain("Bu sekmenin kaynaklarına ulaşılamadı");
    expect(tarim).toContain("TarimTV");
    const eko = renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: "ekonomi" }));
    expect(eko).toContain("Ekonomi başlığı");  // diğer sekmeler çalışmaya devam eder
    expect(eko).toContain('aria-selected="true"');
  });

  it("özet kart: kategoriler arası tekrar eden bağlantı bir kez, yeni → eski", () => {
    const items = parseNews({ items: [
      { title: "a", url: "https://x.example/1", source: "s", published_at: iso(5000), cat: "yurtici", stale: false },
      { title: "a", url: "https://x.example/1", source: "s", published_at: iso(5000), cat: "ekonomi", stale: false },
      { title: "b", url: "https://x.example/2", source: "s", published_at: iso(1000), cat: "tarim", stale: false },
    ] }).items;
    expect(latestNews(items, 6).map((n) => n.title)).toEqual(["b", "a"]);
    expect(latestNews(items, 1)).toHaveLength(1);
    const html = renderToStaticMarkup(createElement(HaberView, { panel: panel("haber", HABER), stale: false }));
    expect(html).toContain("Yurt içi başlık");
  });
});

describe("piyasa: gruplar", () => {
  it("parseMarketGroups grupları ve şirket adlarını okur", () => {
    const g = parseMarketGroups(PIYASA);
    expect(g.map((x) => x.id)).toEqual(["bist", "kripto"]);
    expect(g[0].note).toBe("15 dk gecikmeli");
    expect(g[0].items[0]).toMatchObject({ key: "THYAO.IS", name: "Türk Hava Yolları" });
    expect(parseMarketGroups(undefined)).toEqual([]);
    expect(parseMarketGroups({ groups: [null, { id: "" }, { id: "a", items: "x" }] })).toEqual([{ id: "a", label: "a", note: "", items: [] }]);
  });

  it("sekme sayfası: ad, gecikme notu, son kapanış etiketi; boş grup ve eski veri dayanıklı", () => {
    syncStore({ panels: [panel("piyasa", PIYASA)] } as Partial<Store>);
    const bist = renderToStaticMarkup(createElement(DataPanelPage, { pageId: "piyasa", sub: "bist" }));
    expect(bist).toContain("Türk Hava Yolları");
    expect(bist).toContain("15 dk gecikmeli");
    expect(bist).toMatch(/son: \d/);  // 3 günlük işlem zamanı → piyasa kapalı etiketi
    const kripto = renderToStaticMarkup(createElement(DataPanelPage, { pageId: "piyasa", sub: "kripto" }));
    expect(kripto).toContain("Bu sekmede gösterilecek kalem yok");
    syncStore({ panels: [panel("piyasa", { items: [mi("USD/TRY")], notes: [] })] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(DataPanelPage, { pageId: "piyasa", sub: null }))).toContain("USD/TRY");
  });

  it("closeLabel: 1 günden yeni işlemde boş, eskide 'son: gün ay', geçersizde boş", () => {
    expect(closeLabel(iso(3600e3), NOW)).toBe("");
    expect(closeLabel(iso(2 * 86400e3), NOW)).toMatch(/^son: \d+ \p{L}+/u);
    expect(closeLabel("", NOW)).toBe("");
    expect(closeLabel("saçma", NOW)).toBe("");
  });
});

describe("Paneller sayfası: tek ızgara", () => {
  it("veri ve Masa kartları aynı ızgarada; veri kartlarında 'Tümünü aç'; Fikirler kartı var", () => {
    syncStore({ panels: [panel("haber", HABER), panel("piyasa", PIYASA)] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Panels));
    expect(html.match(/class="panel-grid"/g)).toHaveLength(1);
    expect(html).not.toContain("data-panel-grid");
    expect(html).toContain('data-testid="data-panel-open-haber"');
    expect(html).toContain('data-testid="data-panel-open-piyasa"');
    expect(html).toContain("Fikirler paneli");
    expect(html).toContain("Ajanlar ve terminaller");
  });

  it("panelId bir veri sayfasıysa sayfa açılır (liste değil)", () => {
    syncStore({ panels: [panel("haber", HABER)], panelId: "haber", panelSub: "ekonomi" } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Panels));
    expect(html).toContain('data-testid="data-page-haber"');
    expect(html).not.toContain("Ajanlar ve terminaller");
  });

  it("panel yoksa/bozuksa sayfa çökmez, sebep yazar", () => {
    syncStore({ panels: [] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: null }))).toContain("daemon");
    syncStore({ panels: [panel("haber", null, { problem: "panel.toml geçersiz" })] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: null }))).toContain("panel.toml geçersiz");
    syncStore({ panels: [panel("haber", null, { last_error: "ağ yok" })] } as Partial<Store>);
    expect(renderToStaticMarkup(createElement(DataPanelPage, { pageId: "haber", sub: null }))).toContain("ağ yok");
  });
});

describe("Fikirler", () => {
  const idea = (id: number, status: Idea["status"], title: string, note = ""): Idea =>
    ({ id, title, note, status, source: "masa", created_at: Date.UTC(2026, 10, 26), updated_at: Date.UTC(2026, 10, 26) });
  it("Markdown dışa aktarma durumlara göre gruplar, satırı tek satıra indirir, boş durumu atlar", () => {
    const md = ideasToMarkdown([idea(1, "demleniyor", "Gece modu", "ilk satır\nikinci"), idea(2, "birakildi", "Eski")]);
    expect(md).toBe("# Proje fikirleri\n\n## Demleniyor\n\n- 2026-11-26 · Gece modu · ilk satır ikinci\n\n## Bırakıldı\n\n- 2026-11-26 · Eski\n");
    expect(md).not.toContain("Plana alındı");
    expect(ideasToMarkdown([])).toBe("# Proje fikirleri\n");
  });
});
