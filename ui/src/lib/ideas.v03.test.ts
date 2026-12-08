// v0.3 madde 14: birleşik yerel + canlı vault fikirleri süzme, Türkçe katlama, canlı olay ve salt-okunur görünüm.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Idea } from "./protocol.gen";

const requestMock = vi.fn();
vi.mock("../app/connection", () => ({ client: { request: (...args: unknown[]) => requestMock(...args) } }));

const { distinctCategories, filterIdeas, foldTr, ideaKey, summarizeIdea, useIdeas } = await import("./ideas");
const { IdeaRow, IdeasPage } = await import("../views/panel/IdeasPage");
const { IdeasSummary } = await import("../views/panel/IdeasSummary");

const sampleIdeas: Idea[] = [
  {
    id: 1,
    key: "local:1",
    title: "İstanbul rota planlayıcı",
    note: "Yerel not",
    status: "demleniyor",
    source: "masa",
    file: "",
    category: "",
    readonly: false,
    sources: ["masa"],
    created_at: Date.UTC(2026, 11, 2),
    updated_at: Date.UTC(2026, 11, 2),
  },
  {
    id: 0,
    key: "not:proje fikirleri:abc123",
    title: "Işık sensörlü masa lambası",
    note: "Donanım fikri <script>alert(1)</script>",
    status: "demleniyor",
    source: "vault_not",
    file: "02-notlar/Proje fikirleri.md",
    category: "Donanım",
    readonly: true,
    sources: ["vault_not", "vault_inbox"],
    created_at: Date.UTC(2026, 11, 1),
    updated_at: Date.UTC(2026, 11, 1),
  },
  {
    id: 0,
    key: "inbox:def456",
    title: "fırsat · Staj takibi",
    note: "",
    status: "plana_alindi",
    source: "vault_inbox",
    file: "inbox.md",
    category: "Gelen kutusu",
    readonly: true,
    sources: ["vault_inbox"],
    created_at: Date.UTC(2026, 10, 29),
    updated_at: Date.UTC(2026, 10, 29),
  },
];

const syncIdeas = (patch: Partial<ReturnType<typeof useIdeas.getState>>) => {
  useIdeas.setState(patch);
  Object.assign(useIdeas.getInitialState(), useIdeas.getState());
};

beforeEach(() => {
  requestMock.mockReset();
  requestMock.mockResolvedValue({ ideas: sampleIdeas });
  syncIdeas({ ideas: [], loaded: false, error: "" });
});

describe("v0.3 fikir süzme ve Türkçe arama", () => {
  it("Türkçe İ/I/ı/i harflerini doğru katlar", () => {
    expect(foldTr("İSTANBUL")).toBe(foldTr("istanbul"));
    expect(foldTr("IŞIK")).toBe(foldTr("ışık"));
  });

  it("arama başlık, not, kategori ve dosya adında çalışır", () => {
    const base = { status: "hepsi" as const, source: "hepsi" as const, category: "", query: "" };
    expect(filterIdeas(sampleIdeas, { ...base, query: "ISTANBUL" }).map((i) => i.title)).toEqual(["İstanbul rota planlayıcı"]);
    expect(filterIdeas(sampleIdeas, { ...base, query: "isik" }).map((i) => i.title)).toEqual(["Işık sensörlü masa lambası"]);
    expect(filterIdeas(sampleIdeas, { ...base, query: "donanım" }).map((i) => i.title)).toEqual(["Işık sensörlü masa lambası"]);
    expect(filterIdeas(sampleIdeas, { ...base, query: "inbox.md" }).map((i) => i.title)).toEqual(["fırsat · Staj takibi"]);
  });

  it("kaynak süzgeci birleştirilmiş çoklu kaynakları da yakalar", () => {
    const base = { status: "hepsi" as const, source: "hepsi" as const, category: "", query: "" };
    expect(filterIdeas(sampleIdeas, { ...base, source: "yerel" })).toHaveLength(1);
    expect(filterIdeas(sampleIdeas, { ...base, source: "vault_not" })).toHaveLength(1);
    expect(filterIdeas(sampleIdeas, { ...base, source: "vault_inbox" })).toHaveLength(2);
    expect(distinctCategories(sampleIdeas)).toEqual(["Donanım", "Gelen kutusu"]);
  });

  it("applyChanged canlı ideas.changed olayıyla listeyi tazeler, geçersiz yükü yok sayar", () => {
    useIdeas.getState().applyChanged({ ideas: sampleIdeas });
    expect(useIdeas.getState().ideas).toHaveLength(3);
    expect(useIdeas.getState().loaded).toBe(true);
    useIdeas.getState().applyChanged({ bad: true });
    expect(useIdeas.getState().ideas).toHaveLength(3);
  });

  it("ideaKey id=0 vault fikirleri için benzersiz anahtar üretir", () => {
    const keys = sampleIdeas.map((i) => ideaKey(i));
    expect(new Set(keys).size).toBe(3);
  });
});

describe("v0.3 IdeasPage ve IdeasSummary görünümü", () => {
  it("birleşik listede kaynak rozeti, kategori, salt-okunur Purrdesk'e al düğmesi ve HTML kaçışı görünür", () => {
    syncIdeas({ ideas: sampleIdeas, loaded: true, error: "" });
    const html = renderToStaticMarkup(createElement(IdeasPage));
    expect(html).toContain("İstanbul rota planlayıcı");
    expect(html).toContain("Işık sensörlü masa lambası");
    expect(html).toContain("Donanım");
    expect(html).toContain("Gelen kutusu");
    expect(html).toContain("Vault");
    expect(html).toContain("Purrdesk&#x27;e al");
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");

    const summaryHtml = renderToStaticMarkup(createElement(IdeasSummary));
    expect(summaryHtml).toContain("toplam 3");
    expect(summaryHtml).toContain("İstanbul rota planlayıcı");
    expect(summaryHtml).toContain("Işık sensörlü masa lambası");
  });
});

describe("arkadas-hata(7): Fikir/Gelen kutusu özet kırpma ve tekrar önleme", () => {
  it("başlıkla gövde aynıysa gövde tekrar gösterilmez", () => {
    const res = summarizeIdea("Kısa görev notu", "Kısa görev notu");
    expect(res.redundant).toBe(true);
    expect(res.summary).toBe("");
    expect(res.expandable).toBe(false);

    const html = renderToStaticMarkup(createElement(IdeaRow, {
      idea: { ...sampleIdeas[0], title: "Aynı başlık metni", note: "Aynı başlık metni" },
    }));
    expect(html).toContain(">Aynı başlık metni<");
    expect(html).not.toContain("idea-summary");
    expect(html).not.toContain("idea-detail");
    expect(html).not.toContain("Devamını göster");
  });

  it("başlık uzun gövdenin ön ekiyse tekrar eden kısmı atar ve tam metni detayda açar", () => {
    const full = "Ornek paket derlemesi tamamlandı ve kurulum test edildi. Detaylı rapor arşiv klasörüne kaydedildi. Üçüncü cümle yalnız detayda görünsün.";
    const title = "Ornek paket derlemesi tamamlandı ve kurulum...";
    const res = summarizeIdea(title, full);
    expect(res.redundant).toBe(false);
    expect(res.expandable).toBe(true);
    expect(res.summary).not.toContain("Ornek paket derlemesi");
    expect(res.summary).toContain("test edildi");
    expect(res.fullNote).toBe(full);

    const collapsed = renderToStaticMarkup(createElement(IdeaRow, {
      idea: { ...sampleIdeas[2], title, note: full },
    }));
    expect(collapsed).toContain("idea-summary");
    expect(collapsed).toContain("Devamını göster");
    expect(collapsed).not.toContain("idea-detail");

    const expanded = renderToStaticMarkup(createElement(IdeaRow, {
      idea: { ...sampleIdeas[2], title, note: full },
      initialExpanded: true,
    }));
    expect(expanded).toContain("idea-detail");
    expect(expanded).toContain("Üçüncü cümle yalnız detayda görünsün.");
    expect(expanded).toContain("Daralt");
  });

  it("CSS 2 satır kırpma (line-clamp: 2) ve dar genişlikte taşma koruması taşır", () => {
    const css = readFileSync(new URL("../design/views.css", import.meta.url), "utf8");
    expect(css).toMatch(/\.idea-summary\s*\{[^}]*-webkit-line-clamp:\s*2/);
    expect(css).toMatch(/\.idea-title\s*\{[^}]*-webkit-line-clamp:\s*2/);
  });
});
