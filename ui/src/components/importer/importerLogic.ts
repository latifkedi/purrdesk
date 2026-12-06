// v0.4 P4: Veri Kaynakları Rehberi ve Yerel İçe Aktarma saf mantık yardımcıları.
import type { IcerialGuideSource, IcerialPreviewResult } from "../../lib/protocol.gen";

export type IcerialLang = "tr" | "en";
export type ImporterFilter = "all" | "parser" | "guide";

export function filterSources(
  sources: readonly IcerialGuideSource[],
  filter: ImporterFilter,
  query: string,
): IcerialGuideSource[] {
  const q = query.trim().toLocaleLowerCase("tr");
  return sources.filter((src) => {
    if (filter === "parser" && !src.has_parser) return false;
    if (filter === "guide" && src.has_parser) return false;
    if (!q) return true;
    const hay = [
      src.id,
      src.name,
      src.best_data,
      src.file_structure,
      ...(src.formats ?? []),
    ]
      .join(" ")
      .toLocaleLowerCase("tr");
    return hay.includes(q);
  });
}

export function countByParser(sources: readonly IcerialGuideSource[]): {
  all: number;
  parser: number;
  guide: number;
} {
  let parser = 0;
  for (const s of sources) {
    if (s.has_parser) parser += 1;
  }
  return { all: sources.length, parser, guide: sources.length - parser };
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export function isHttpUrl(url: string): boolean {
  return /^https?:\/\//i.test(url.trim());
}

export function canCommitPreview(
  preview: IcerialPreviewResult | null,
  writeToVault: boolean,
  confirmRecognized: boolean,
  busy: boolean,
): boolean {
  if (!preview || busy) return false;
  if (writeToVault && preview.vault_ready && preview.vault_mode === "taninan_vault" && !confirmRecognized) {
    return false;
  }
  return true;
}

export function requiresSenderForMessages(sourceId: string, selectedSender: string): boolean {
  return sourceId === "whatsapp" && selectedSender.trim().length === 0;
}
