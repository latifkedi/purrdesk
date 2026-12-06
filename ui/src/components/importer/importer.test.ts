// v0.4 P4: Veri Kaynakları Rehberi ve Yerel İçe Aktarma UI mantık, TR+EN render, E4 ve tasarım token testleri.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { IcerialGuideSource, IcerialPreviewResult, IcerialSourcesResult } from "../../lib/protocol.gen";
import { isAnyOverlayOpen } from "../../lib/store";
import { EN_ICERIAL, icerialCopy } from "../../metin/en";
import { TR } from "../../metin/tr";
import { PreferencesSection } from "../../views/settings/PreferencesSection";
import { ImportGuideView } from "./ImportGuideDialog";
import {
  canCommitPreview,
  countByParser,
  filterSources,
  formatBytes,
  isHttpUrl,
  requiresSenderForMessages,
} from "./importerLogic";

interface RawGuideEntry {
  id: IcerialGuideSource["id"];
  official_url: string;
  secondary_urls: string[];
  formats: string[];
  difficulty: IcerialGuideSource["difficulty"];
  has_parser: boolean;
  default_sensitivity: IcerialGuideSource["default_sensitivity"];
  default_target_dir: IcerialGuideSource["default_target_dir"];
  name: { tr: string; en: string };
  expected_duration: { tr: string; en: string };
  file_structure: { tr: string; en: string };
  best_data: { tr: string; en: string };
  steps: { tr: string[]; en: string[] };
  privacy_note: { tr: string; en: string };
}

const GUIDE_JSON = JSON.parse(
  readFileSync(new URL("../../../../daemon/src/masa_daemon/importer/rehber.json", import.meta.url), "utf8"),
) as { kaynaklar: RawGuideEntry[] };

function makeSourcesData(lang: "tr" | "en"): IcerialSourcesResult {
  return {
    lang,
    raw_data_dir: "D:/Synthetic/ham-veri",
    vault_ready: true,
    vault_mode: "yeni_iskelet",
    sources: GUIDE_JSON.kaynaklar.map((item) => ({
      id: item.id,
      name: item.name[lang],
      official_url: item.official_url,
      secondary_urls: item.secondary_urls,
      expected_duration: item.expected_duration[lang],
      formats: item.formats,
      file_structure: item.file_structure[lang],
      best_data: item.best_data[lang],
      difficulty: item.difficulty,
      steps: item.steps[lang],
      privacy_note: item.privacy_note[lang],
      has_parser: item.has_parser,
      default_sensitivity: item.default_sensitivity,
      default_target_dir: item.default_target_dir,
    })),
  };
}

describe("importerLogic saf mantık", () => {
  it("13 veri kaynağı (5 yerel ayrıştırıcı + 8 rehber) TR ve EN eşleşir", () => {
    const tr = makeSourcesData("tr");
    const en = makeSourcesData("en");
    expect(tr.sources).toHaveLength(13);
    expect(en.sources).toHaveLength(13);
    expect(countByParser(tr.sources)).toEqual({ all: 13, parser: 5, guide: 8 });
    expect(filterSources(tr.sources, "parser", "").map((s) => s.id)).toEqual([
      "bookmarks",
      "youtube",
      "linkedin",
      "telegram",
      "whatsapp",
    ]);
    expect(filterSources(en.sources, "guide", "")).toHaveLength(8);
    expect(filterSources(tr.sources, "all", "whatsapp").map((s) => s.id)).toEqual(["whatsapp"]);
  });

  it("boyut biçimleyici, URL kontrolü, WhatsApp gönderici ve taninan_vault onay kapısı doğru çalışır", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KiB");
    expect(formatBytes(2 * 1024 * 1024)).toBe("2.00 MiB");
    expect(isHttpUrl("https://takeout.google.com")).toBe(true);
    expect(isHttpUrl("chrome://bookmarks")).toBe(false);
    expect(requiresSenderForMessages("whatsapp", "")).toBe(true);
    expect(requiresSenderForMessages("whatsapp", "Alex")).toBe(false);
    expect(requiresSenderForMessages("telegram", "")).toBe(false);

    const basePreview: IcerialPreviewResult = {
      source_id: "bookmarks",
      lang: "tr",
      file_name: "bookmarks.html",
      file_size_bytes: 1024,
      content_sha256: "a".repeat(64),
      has_parser: true,
      sensitivity: "E3",
      allow_external_ai: false,
      target_vault_rel: "03-kaynaklar/icerial-bookmarks-aaaaaaaa-bbbbbb.md",
      raw_data_dir: "D:/Synthetic/ham-veri",
      vault_ready: true,
      vault_mode: "taninan_vault",
      already_imported: false,
      item_count: 2,
      stats: {},
      warnings: [],
      available_senders: [],
      available_chats: [],
      markdown_preview: "# Preview",
    };

    expect(canCommitPreview(null, true, true, false)).toBe(false);
    expect(canCommitPreview(basePreview, true, false, false)).toBe(false);
    expect(canCommitPreview(basePreview, true, true, false)).toBe(true);
    expect(canCommitPreview(basePreview, false, false, false)).toBe(true);
    expect(canCommitPreview(basePreview, true, true, true)).toBe(false);
  });

  it("importerOpen üst katman kilidine dahildir ve TR/EN kopya anahtarları eşittir", () => {
    expect(Object.keys(TR.icerial).sort()).toEqual(Object.keys(EN_ICERIAL).sort());
    expect(icerialCopy("tr").baslik).toBe(TR.icerial.baslik);
    expect(icerialCopy("en").baslik).toBe(EN_ICERIAL.baslik);
    expect(
      isAnyOverlayOpen({
        paletteOpen: false,
        launchOpen: false,
        setupOpen: false,
        tanismaOpen: false,
        importerOpen: true,
        noteOpen: false,
        historySession: null,
        termlogViewer: null,
        browserHistoryOpen: false,
        browserDomOverlay: false,
      }),
    ).toBe(true);
  });
});

describe("ImportGuideView ve Ayarlar render", () => {
  it("TR ve EN rehber 13 kaynağı, gizlilik güvencesini ve yerel işlem panelini çizer", () => {
    const noop = async () => ({ data: null, error: null });
    const htmlTr = renderToStaticMarkup(
      createElement(ImportGuideView, {
        data: makeSourcesData("tr"),
        onChangeLang: async () => {},
        onPreview: noop,
        onCommit: noop,
        onClose: () => {},
      }),
    );
    expect(htmlTr).toContain("data-testid=\"icerial-rehber\"");
    expect(htmlTr).toContain("data-testid=\"icerial-gizlilik\"");
    expect(htmlTr).toContain("data-testid=\"icerial-kaynak-whatsapp\"");
    expect(htmlTr).toContain("data-testid=\"icerial-kaynak-linkedin\"");
    expect(htmlTr).toContain("data-testid=\"icerial-kaynak-apple_privacy\"");
    expect(htmlTr).toContain("data-testid=\"icerial-dosya-yolu\"");

    const htmlEn = renderToStaticMarkup(
      createElement(ImportGuideView, {
        data: makeSourcesData("en"),
        onChangeLang: async () => {},
        onPreview: noop,
        onCommit: noop,
        onClose: () => {},
      }),
    );
    expect(htmlEn).toContain("100% local");
    expect(htmlEn).toContain("YouTube Watch History");
  });

  it("Ayarlar Genel sekmesinde Veri Kaynakları Rehberi düğmesi görünür ve CSS sabit renk/max-height payını korur", () => {
    const settingsHtml = renderToStaticMarkup(createElement(PreferencesSection, { part: "genel" }));
    expect(settingsHtml).toContain("data-testid=\"ayarlar-icerial\"");
    expect(settingsHtml).toContain(TR.icerial.ayarlarDugme);

    const css = readFileSync(new URL("./importer.css", import.meta.url), "utf8");
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/\binfinite\b/);
    expect(css).toContain("calc(100dvh - 8vh - var(--sp-4))");
    expect(css).not.toContain("90vh");
  });
});
