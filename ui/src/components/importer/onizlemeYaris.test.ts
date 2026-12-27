// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import type { IcerialCommitParams, IcerialPreviewParams, IcerialPreviewResult, IcerialSourcesResult } from "../../lib/protocol.gen";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(async () => ({})) } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const { ImportGuideView } = await import("./ImportGuideDialog");

const source = (id: string) => ({
  id, name: id, official_url: "https://example.com", secondary_urls: [], expected_duration: "", formats: ["txt"], file_structure: "",
  best_data: "", difficulty: "kolay", steps: [], privacy_note: "", has_parser: true, default_sensitivity: "E3", default_target_dir: "",
});
const data = { lang: "tr", raw_data_dir: "D:/ham", vault_ready: true, vault_mode: "yeni_iskelet", sources: [source("whatsapp"), source("bookmarks")] } as unknown as IcerialSourcesResult;
const result = {
  file_name: "a.txt", file_size_bytes: 1, target_vault_rel: "x.md", markdown_preview: "A", vault_ready: true, vault_mode: "yeni_iskelet",
  available_senders: [{ id: "s1", label: "Ali", count: 1 }],
} as unknown as IcerialPreviewResult;

async function setup(onPreview: (p: IcerialPreviewParams) => Promise<{ data: IcerialPreviewResult | null; error: string | null }>,
  onCommit: (p: IcerialCommitParams) => Promise<{ data: null; error: null }> = async () => ({ data: null, error: null })) {
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement(ImportGuideView, {
    data, onPreview, onChangeLang: async () => undefined, onCommit, onClose: () => undefined,
  })));
  const path = () => el.querySelector<HTMLInputElement>("input[data-testid='icerial-dosya-yolu'], [data-testid='icerial-dosya-yolu'] input")!;
  const type = (v: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(path(), v);
    path().dispatchEvent(new Event("input", { bubbles: true }));
  });
  const previewBtn = () => el.querySelector<HTMLButtonElement>("[data-testid='icerial-yerel-panel'] .importer-toolbar button")!;
  const close = async () => { await act(async () => root.unmount()); el.remove(); };
  return { el, type, previewBtn, close };
}

it("dosya değişince geç gelen önizleme yeni dosyanınki gibi gösterilmez, düğme kilitli kalmaz", async () => {
  let answer!: () => void;
  const v = await setup(() => new Promise((res) => { answer = () => res({ data: result, error: null }); }));
  await v.type("D:/a.txt");
  await act(async () => v.previewBtn().click());
  await v.type("D:/b.txt");
  expect(v.previewBtn().disabled).toBe(false);
  await act(async () => answer());
  expect(v.el.querySelector("[data-testid='icerial-onizleme']")).toBeNull();
  await v.close();
});

it("seçilen gönderen yeni dosyanın önizlemesine taşınmaz", async () => {
  const asked: IcerialPreviewParams[] = [];
  const v = await setup(async (p) => { asked.push(p); return { data: result, error: null }; });
  await v.type("D:/a.txt");
  await act(async () => v.previewBtn().click());
  const select = v.el.querySelector<HTMLSelectElement>("select.importer-select")!;
  await act(async () => { select.value = "s1"; select.dispatchEvent(new Event("change", { bubbles: true })); });
  expect(asked.at(-1)?.selected_sender).toBe("s1");
  await v.type("D:/b.txt");
  await act(async () => v.previewBtn().click());
  expect(asked.at(-1)?.file_path).toBe("D:/b.txt");
  expect(asked.at(-1)?.selected_sender).toBeUndefined();
  await v.close();
});

it("arama kaynağı listeden düşürünce dosya başka kaynağın adıyla kaydedilmez", async () => {
  const onCommit = vi.fn<(p: IcerialCommitParams) => Promise<{ data: null; error: null }>>(async () => ({ data: null, error: null }));
  const v = await setup(async () => ({ data: result, error: null }), onCommit);
  await v.type("D:/a.txt");
  await act(async () => v.previewBtn().click());
  const search = v.el.querySelector<HTMLInputElement>(".importer-sidebar input")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "bookmarks");
    search.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(v.el.querySelector("[data-testid='icerial-kaynak-whatsapp']")).toBeNull();
  await act(async () => v.el.querySelector<HTMLButtonElement>("[data-testid='icerial-onizleme-kutu'] .importer-toolbar button")!.click());
  expect(onCommit).toHaveBeenCalledTimes(1);
  expect(onCommit.mock.calls[0][0]).toMatchObject({ source_id: "whatsapp", file_path: "D:/a.txt" });
  await v.close();
});

it("aramayla ekrana gelen kaynağa dosya yazınca eski seçime geri dönülmez", async () => {
  const asked: IcerialPreviewParams[] = [];
  const v = await setup(async (p) => { asked.push(p); return { data: result, error: null }; });
  const search = v.el.querySelector<HTMLInputElement>(".importer-sidebar input")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "bookmarks");
    search.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await v.type("D:/b.html");
  await act(async () => v.previewBtn().click());
  expect(asked.at(-1)?.source_id).toBe("bookmarks");
  await v.close();
});
