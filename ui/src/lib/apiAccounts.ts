// W1-D: kullanıcının kendi LLM API anahtarı hesapları (tool="api"): saf yardımcılar. Anahtarın kendisi arayüze hiç
// gelmez (yalnız son 4 karakter). Kullanım yalnız Masa üzerinden bildirilen çağrıların YEREL sayımıdır.
import { clockText } from "./accounts";
import { ago } from "./format";
import type { AccountSummary, AgyQuota, ApiInfo, PoolStatus } from "./protocol.gen";

export type ApiAccount = AccountSummary & { api: ApiInfo };
export type ApiProviderId = ApiInfo["provider"];

export const PROVIDER_LABEL: Record<ApiProviderId, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  gemini: "Google Gemini",
  openrouter: "OpenRouter",
  groq: "Groq",
  mistral: "Mistral",
  deepseek: "DeepSeek",
  custom: "Özel (OpenAI uyumlu adres)",
};

export const PROVIDERS = Object.keys(PROVIDER_LABEL) as ApiProviderId[];

export const PAID_WARNING = "Bu anahtar ücretli; kullanım faturana yansır.";

/** Sınırlama (arayüzde açıkça yazılır): Masa sağlayıcının fatura/kullanım API'sini okumaz. */
export const USAGE_LIMITATION =
  "Kullanım yalnız Purrdesk üzerinden bildirilen çağrılardan yerel olarak sayılır; anahtarı başka yerde kullanırsan " +
  "(tarayıcı, başka uygulama, sağlayıcı paneli) buraya yansımaz. Gerçek faturan için sağlayıcının panelini kontrol et. " +
  "Fiyatı tabloda olmayan modelde maliyet \"bilinmiyor\" yazılır ve bütçeye katılmaz (tools/api_fiyat.toml).";

export function apiAccounts(accounts: readonly AccountSummary[]): ApiAccount[] {
  return accounts.filter((a): a is ApiAccount => a.tool === "api" && a.api != null);
}

export function maskedKey(info: Pick<ApiInfo, "key_present" | "key_hint">): string {
  if (!info.key_present) return "anahtar yok (Credential Manager'da bulunamadı)";
  return `••••••••${info.key_hint ?? ""}`;
}

export function usd(v: number): string {
  return `$${v.toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 })}`;
}

/** "$3,50 / $20,00 (%17,5)"; bütçe yoksa yalnız harcama. Fiyatsız çağrı varsa "+ N çağrının maliyeti bilinmiyor". */
export function spendText(i: ApiInfo): string {
  const base = i.budget_usd == null
    ? `${usd(i.month_cost_usd)} bu ay`
    : `${usd(i.month_cost_usd)} / ${usd(i.budget_usd)} (%${(i.budget_pct ?? 0).toLocaleString("tr-TR")})`;
  return i.unpriced_calls > 0 ? `${base} + ${i.unpriced_calls} çağrının maliyeti bilinmiyor` : base;
}

const RANK = { none: 0, ok: 0, warn: 1, over: 2 } as const;

export interface BudgetAlert { id: string; label: string; state: "warn" | "over"; pct: number; paused: boolean }

export function budgetAlerts(accounts: readonly AccountSummary[]): BudgetAlert[] {
  return apiAccounts(accounts).flatMap((a) =>
    a.api.budget_state === "warn" || a.api.budget_state === "over"
      ? [{ id: a.id, label: a.label, state: a.api.budget_state, pct: a.api.budget_pct ?? 0, paused: a.api.paused }]
      : []);
}

export function alertText(a: BudgetAlert): string {
  const pct = a.pct.toLocaleString("tr-TR");
  if (a.state === "over") return `${a.label}: aylık bütçe doldu (%${pct})${a.paused ? "; hesap duraklatıldı" : ""}`;
  return `${a.label}: aylık bütçenin %${pct}'ine ulaşıldı`;
}

/** Yeni ya da yükselen uyarılar; önceki durum `seen` içinde tutulur (düşünce, ör. ay değişince, yeniden uyarılır). */
export function newAlerts(accounts: readonly AccountSummary[], seen: Map<string, number>): BudgetAlert[] {
  const out: BudgetAlert[] = [];
  const present = new Set<string>();
  for (const a of apiAccounts(accounts)) {
    present.add(a.id);
    const rank = RANK[a.api.budget_state];
    if (rank > (seen.get(a.id) ?? 0)) {
      out.push({ id: a.id, label: a.label, state: rank === 2 ? "over" : "warn", pct: a.api.budget_pct ?? 0, paused: a.api.paused });
    }
    seen.set(a.id, rank);
  }
  for (const id of Array.from(seen.keys())) if (!present.has(id)) seen.delete(id);
  return out;
}

const AGY_TEXT: Record<AgyQuota["status"], string> = {
  limit_reached: "Kota doldu",
  reset_passed: "Sıfırlanma süresi geçti",
  no_error_seen: "Son günlüklerde kota hatası yok",
  no_source: "Veri yok",
};

export function agyStatusText(q: AgyQuota | null | undefined, now: number): { headline: string; detail: string; tone: "bad" | "ok" | "unknown" } {
  if (!q) return { headline: "Veri yok", detail: "Daemon henüz Antigravity günlüğünü okumadı.", tone: "unknown" };
  const detail: string[] = [q.reason];
  if (q.status === "limit_reached" && q.resets_at != null) detail.unshift(`Sıfırlanma ≈ ${clockText(q.resets_at, now)}`);
  if (q.last_error_at != null) detail.push(`Son kota hatası ${clockText(q.last_error_at, now)} (${ago(q.last_error_at, now)} önce)`);
  const tone = q.status === "limit_reached" ? "bad" : q.status === "no_error_seen" ? "ok" : "unknown";
  return { headline: AGY_TEXT[q.status], detail: detail.join(" · "), tone };
}

export function poolStatusText(s: PoolStatus | null | undefined, now: number): string {
  if (!s) return "Durum bilinmiyor";
  const parts = [s.reason];
  if (s.source === "url") {
    parts.push(`${s.requests} yoklama`);
    if (s.last_ok_at != null) parts.push(`son başarılı ${ago(s.last_ok_at, now)} önce`);
    if (s.last_error_at != null) parts.push(`son hata ${ago(s.last_error_at, now)} önce`);
  }
  return parts.join(" · ");
}
