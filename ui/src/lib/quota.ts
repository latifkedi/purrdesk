// P33: kota değerinin gösterimi. Her değerin yanında kesinlik etiketi; kaynak yoksa "bilinmiyor" (asla 0 uydurulmaz).
import type { AccountUsage, QuotaPool } from "./protocol.gen";
import { formatPct } from "./format";
import { TR } from "../metin/tr";

export type QuotaCertainty = NonNullable<AccountUsage["five_hour_certainty"]>;

export const CERTAINTY_LABEL: Record<QuotaCertainty, string> = TR.kota.kesinlik;

export interface QuotaCell {
  text: string;
  label: string | null;
  unknown: boolean;
}

/** Yüzde + kesinlik. Değer yoksa "bilinmiyor" (etiketsiz). Etiketi olmayan eski veri "ölçülen" sayılır. */
export function quotaCell(pct: number | null | undefined, certainty: QuotaCertainty | null | undefined): QuotaCell {
  if (pct == null || !Number.isFinite(pct)) return { text: TR.kota.bilinmiyor, label: null, unknown: true };
  return { text: formatPct(pct), label: CERTAINTY_LABEL[certainty ?? "measured"], unknown: false };
}

export function usageCells(usage: AccountUsage | null | undefined): { five: QuotaCell; week: QuotaCell } {
  return {
    five: quotaCell(usage?.five_hour_pct, usage?.five_hour_certainty),
    week: quotaCell(usage?.weekly_pct, usage?.weekly_certainty),
  };
}

export function poolCell(pool: QuotaPool | null | undefined): QuotaCell {
  return quotaCell(pool?.pct, pool?.certainty);
}

/** "son kota hatası 14:32"; kayıt yoksa "bilinmiyor". */
export function lastErrorText(ms: number | null | undefined): string {
  if (ms == null) return TR.kota.bilinmiyor;
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
