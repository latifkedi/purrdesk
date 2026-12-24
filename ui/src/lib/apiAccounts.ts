// W1-D: kullanıcının kendi LLM API anahtarı hesapları (tool="api"): saf yardımcılar. Anahtarın kendisi arayüze hiç
// gelmez (yalnız son 4 karakter). Kullanım yalnız Masa üzerinden bildirilen çağrıların YEREL sayımıdır.
import { clockText } from "./accounts";
import { ago } from "./format";
import type { AccountSummary, AgyQuota, ApiInfo, PoolStatus } from "./protocol.gen";
import { t, uiLocale } from "./dil";
import { agyNedenText, havuzNedenText } from "../metin/daemon";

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
  custom: t("Özel (OpenAI uyumlu adres)", "Custom (OpenAI-compatible address)"),
};

export const PROVIDERS = Object.keys(PROVIDER_LABEL) as ApiProviderId[];

export const PAID_WARNING = t("Bu anahtar ücretli; kullanım faturana yansır.", "This key is paid; usage shows up on your bill.");

/** Sınırlama (arayüzde açıkça yazılır): Purrdesk sağlayıcının fatura/kullanım API'sini okumaz. */
export const USAGE_LIMITATION = t(
  "Şu an Purrdesk'in hiçbir özelliği bu anahtarla iş yapmaz; anahtarı yalnız \"Bağlantıyı dene\" kullanır. Bir araç çağrı " +
  "bildirmedikçe harcama ve bütçe sıfır kalır. Kullanım yalnız Purrdesk üzerinden bildirilen çağrılardan yerel olarak sayılır; anahtarı başka yerde kullanırsan " +
  "(tarayıcı, başka uygulama, sağlayıcı paneli) buraya yansımaz. Gerçek faturan için sağlayıcının panelini kontrol et. " +
  "Fiyatı tabloda olmayan modelde maliyet \"bilinmiyor\" yazılır ve bütçeye katılmaz (tools/api_fiyat.toml).",
  "Right now no Purrdesk feature works with this key; only \"Test connection\" uses it. Spending and budget stay at zero " +
  "unless a tool reports calls. Usage is counted locally only from calls reported through Purrdesk; using the key elsewhere (browser, another app, " +
  "provider dashboard) is not reflected here. Check the provider dashboard for your real bill. Models without a price " +
  "in the table show \"unknown\" and are excluded from the budget (tools/api_fiyat.toml).",
);

export function apiAccounts(accounts: readonly AccountSummary[]): ApiAccount[] {
  return accounts.filter((a): a is ApiAccount => a.tool === "api" && a.api != null);
}

export function maskedKey(info: Pick<ApiInfo, "key_present" | "key_hint">): string {
  if (!info.key_present) return t("anahtar yok (Credential Manager'da bulunamadı)", "no key (not found in Credential Manager)");
  return `••••••••${info.key_hint ?? ""}`;
}

export function usd(v: number): string {
  return `$${v.toLocaleString(uiLocale(), { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 })}`;
}

/** "$3,50 / $20,00 (%17,5)"; bütçe yoksa yalnız harcama. Fiyatsız çağrı varsa "+ N çağrının maliyeti bilinmiyor". */
export function spendText(i: ApiInfo): string {
  const pct = (i.budget_pct ?? 0).toLocaleString(uiLocale());
  const base = i.budget_usd == null
    ? t(`${usd(i.month_cost_usd)} bu ay`, `${usd(i.month_cost_usd)} this month`)
    : `${usd(i.month_cost_usd)} / ${usd(i.budget_usd)} (${t(`%${pct}`, `${pct}%`)})`;
  return i.unpriced_calls > 0
    ? t(`${base} + ${i.unpriced_calls} çağrının maliyeti bilinmiyor`, `${base} + cost of ${i.unpriced_calls} call${i.unpriced_calls === 1 ? "" : "s"} unknown`)
    : base;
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
  const pct = a.pct.toLocaleString(uiLocale());
  if (a.state === "over") {
    return t(`${a.label}: aylık bütçe doldu (%${pct})${a.paused ? "; hesap duraklatıldı" : ""}`,
      `${a.label}: monthly budget used up (${pct}%)${a.paused ? "; account paused" : ""}`);
  }
  return t(`${a.label}: aylık bütçenin %${pct} oranına ulaşıldı`, `${a.label}: reached ${pct}% of the monthly budget`);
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
  limit_reached: t("Kota doldu", "Quota used up"),
  reset_passed: t("Sıfırlanma süresi geçti", "Reset time has passed"),
  no_error_seen: t("Son günlüklerde kota hatası yok", "No quota errors in recent logs"),
  no_source: t("Veri yok", "No data"),
};

export function agyStatusText(q: AgyQuota | null | undefined, now: number): { headline: string; detail: string; tone: "bad" | "ok" | "unknown" } {
  if (!q) return { headline: t("Veri yok", "No data"), detail: t("Daemon henüz Antigravity günlüğünü okumadı.", "The daemon hasn't read the Antigravity log yet."), tone: "unknown" };
  const detail: string[] = [agyNedenText(q.reason)];
  if (q.status === "limit_reached" && q.resets_at != null) detail.unshift(t(`Sıfırlanma ≈ ${clockText(q.resets_at, now)}`, `Resets ≈ ${clockText(q.resets_at, now)}`));
  if (q.last_error_at != null) detail.push(t(`Son kota hatası ${clockText(q.last_error_at, now)} (${ago(q.last_error_at, now)} önce)`, `Last quota error ${clockText(q.last_error_at, now)} (${ago(q.last_error_at, now)} ago)`));
  const tone = q.status === "limit_reached" ? "bad" : q.status === "no_error_seen" ? "ok" : "unknown";
  return { headline: AGY_TEXT[q.status], detail: detail.join(" · "), tone };
}

export function poolStatusText(s: PoolStatus | null | undefined, now: number): string {
  if (!s) return t("Durum bilinmiyor", "Status unknown");
  const parts = [havuzNedenText(s.reason)];
  if (s.source === "url") {
    parts.push(t(`${s.requests} yoklama`, `${s.requests} checks`));
    if (s.last_ok_at != null) parts.push(t(`son başarılı ${ago(s.last_ok_at, now)} önce`, `last success ${ago(s.last_ok_at, now)} ago`));
    if (s.last_error_at != null) parts.push(t(`son hata ${ago(s.last_error_at, now)} önce`, `last error ${ago(s.last_error_at, now)} ago`));
  }
  return parts.join(" · ");
}
