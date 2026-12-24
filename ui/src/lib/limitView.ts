// Limit görünümü (24.11 paket D): üst çubuk göstergesi, ana ekran kartı ve Limit sayfası AYNI türetimi kullanır.
// Kaynak önceliği: ana hesabın GÜNCEL kullanımı (accounts[].usage; resmî durum satırı ya da .claude.json önbelleği),
// o yoksa ya da bayatsa güncel `.runtime/limit.json` ölçümü; ikisi de bayatsa daha yeni olan. Önceden sayfa yalnız
// limit.json'u okuyordu (hesap verisi gelip limit.json olmayınca sayfa boş kalıyordu); 0.4.1'de ise herhangi bir hesapta
// önbellek varsa saatlerce eski önbellek taze limit.json'u eziyordu (limit-duzelt, 04.12).
import { accountsForTool, clockText, defaultAccountId } from "./accounts";
import { LIMIT_STALE_MS, normalizeTsMs, readLimitView } from "./agents";
import type { AccountSummary, Limit } from "./protocol.gen";
import { quotaCell, usageCells, type QuotaCell } from "./quota";

export type LimitSource = "accounts" | "file" | "none";

export interface LimitSummary {
  source: LimitSource;
  /** Ana (varsayılan Claude) hesabın adı; kaynak dosyaysa "". */
  who: string;
  mainId: string | null;
  five: QuotaCell;
  week: QuotaCell;
  fivePct: number | null;
  weekPct: number | null;
  stale: boolean;
  /** Ölçüm saati "14:32" ya da "--:--". */
  time: string;
  measuredAt: number | null;
  /** Kaynak dosya, ama hesap önbelleği de vardı ve bayat/boş olduğu için geçildi: arayüz bunu söyler. */
  accountsStale: boolean;
  /** Birden çok Claude hesabı var ve dosyadaki ölçümün hangisine ait olduğu doğrulanamadı. */
  ownerUnknown: boolean;
}

const WEEK_MS = 7 * 24 * 3600_000;
const RESET_TOLERANCE_MS = 10 * 60_000;
/**
 * limit.json'a bütün Claude hesaplarının oturumları yazar, dosyada hesap adı yoktur: son yazan hesabın yüzdesi ana hesabın
 * sanılıyordu. Haftalık sıfırlanma saati hesaba özgüdür (hafta hafta aynı saate düşer): tutmuyorsa ölçüm başka hesabındır.
 */
export function fileOwner(limit: Limit | null | undefined, main: AccountSummary | undefined, claudeCount: number): "main" | "other" | "unknown" {
  if (claudeCount < 2) return "main";
  const file = limit?.weekly_resets_at;
  const own = main?.usage?.weekly_resets_at;
  if (file == null || own == null) return "unknown";
  const off = Math.abs(file - own) % WEEK_MS;
  return Math.min(off, WEEK_MS - off) <= RESET_TOLERANCE_MS ? "main" : "other";
}

/** Sıfırlanma saati geçmiş pencerenin yüzdesi artık doğru değildir. */
function current(limit: Limit | null | undefined, now: number): Limit | null {
  if (!limit) return null;
  const past = (at: number | null | undefined) => at != null && at <= now;
  return { ...limit, five_hour_pct: past(limit.five_hour_resets_at) ? null : limit.five_hour_pct, weekly_pct: past(limit.weekly_resets_at) ? null : limit.weekly_pct };
}

/** Ölçüm saatine güvenilmez mi: sayı değil (NaN/sonsuz), gelecekte (saat kayması payından fazla) ya da eşikten eski.
 * Gelecek tarihli ya da bozuk saatli önbellek "taze" sayılıp güncel limit.json'u ezmesin. */
const CLOCK_SKEW_MS = 5 * 60_000;
function untrustedAt(at: number, now: number): boolean {
  return !Number.isFinite(at) || at - now > CLOCK_SKEW_MS || now - at > LIMIT_STALE_MS;
}

export function accountsWithUsage(accounts: readonly AccountSummary[]): AccountSummary[] {
  return accounts.filter((a) => a.tool === "claude" || a.usage);
}

export function limitSummary(
  accounts: readonly AccountSummary[],
  selected: Record<string, string> | undefined,
  limit: Limit | null | undefined,
  now: number,
): LimitSummary {
  const claude = accountsForTool(accounts, "claude");
  const mainId = defaultAccountId(accounts, "claude", selected);
  const main = claude.find((a) => a.id === mainId) ?? accounts.find((a) => a.usage);
  const u = main?.usage ?? null;
  const owner = fileOwner(limit, main, claude.length);
  const legacy = readLimitView(owner === "other" ? null : current(limit, now), now);
  const fileAt = limit?.measured_at != null ? normalizeTsMs(limit.measured_at) : null;
  const fileStale = legacy.stale || (fileAt != null && untrustedAt(fileAt, now));
  const accAt = u?.measured_at ?? null;
  const accStale = !u || Boolean(u.stale) || (accAt != null && untrustedAt(accAt, now));
  // Hesap verisi güncelse o; değilse güncel dosya; ikisi de bayatsa ölçüm saati daha yeni olan (dosya saatsizse hesap).
  // Ana hesapta veri yok ama başka hesapta varsa ve dosya da yoksa eskisi gibi hesap görünümü (ana hücreler "bilinmiyor").
  const useAccounts = u != null ? (!accStale || !legacy.visible
    || (fileStale && (fileAt == null || !Number.isFinite(fileAt) || fileAt - now > CLOCK_SKEW_MS
      || (accAt != null && Number.isFinite(accAt) && accAt - now <= CLOCK_SKEW_MS && accAt >= fileAt))))
    : !legacy.visible && accounts.some((a) => a.usage);
  if (useAccounts) {
    const cells = usageCells(u);
    return {
      source: "accounts", who: main?.label ?? "", mainId: main?.id ?? null, ...cells,
      fivePct: u?.five_hour_pct ?? null, weekPct: u?.weekly_pct ?? null,
      stale: u != null && accStale, time: clockText(u?.measured_at, now) || "--:--", measuredAt: u?.measured_at ?? null,
      accountsStale: false, ownerUnknown: false,
    };
  }
  return {
    source: legacy.visible ? "file" : "none", who: "", mainId: main?.id ?? null,
    five: quotaCell(legacy.fiveHourPct, limit?.certainty), week: quotaCell(legacy.weeklyPct, limit?.certainty),
    fivePct: legacy.fiveHourPct, weekPct: legacy.weeklyPct, stale: fileStale, time: legacy.timeText,
    // İleti yalnız ana hesabın önbelleği gerçekten vardı ve bayat/güvenilmez olduğu için geçildiyse
    measuredAt: fileAt, accountsStale: legacy.visible && u != null && accStale,
    ownerUnknown: legacy.visible && owner === "unknown",
  };
}
