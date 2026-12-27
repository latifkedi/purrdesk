// Çoklu AI hesabı ve hız limiti geçiş yardımcıları (P17).
import type { AccountSummary, AccountSwitch, AccountUsage, Agent, ProfileSummary, Terminal } from "./protocol.gen";
import { t, uiLocale } from "./dil";
import { profileLabel } from "../metin/profil";

export type AccountTool = AccountSummary["tool"];
/** Terminal başlatabilen araçlar (API anahtarı hesapları terminal açmaz; ayrı akış: lib/apiAccounts). */
export type TerminalTool = Exclude<AccountTool, "api">;

export const TOOL_LABEL: Record<AccountTool, string> = {
  claude: "Claude Code",
  agy: "Antigravity",
  codex: "Codex",
  opencode: "OpenCode",
  api: t("API anahtarı", "API key"),
};

export function profileTool(profile: string): AccountTool | null {
  const low = profile.toLowerCase();
  if (low === "claude" || low.startsWith("claude-")) return "claude";
  if (low === "agy" || low.startsWith("agy-")) return "agy";
  if (low === "codex" || low.startsWith("codex-")) return "codex";
  if (low === "opencode" || low.startsWith("opencode-")) return "opencode";
  return null;
}

export function accountsForTool(accounts: readonly AccountSummary[], tool: AccountTool | null): AccountSummary[] {
  if (!tool) return [];
  return [...accounts]
    .filter((a) => a.tool === tool)
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || a.id.localeCompare(b.id));
}

/** Hesap ekleme listesindeki araçlar (Antigravity: yedi, OpenCode: dört XDG değişkeniyle yalıtılmış dizin). */
export const ADDABLE_TOOLS: TerminalTool[] = ["claude", "agy", "codex", "opencode"];

/**
 * Başlatmada kullanılacak hesap: oturumda seçilen (hâlâ varsa) → kalıcı varsayılan (`launch_default`) → sıradaki ilk.
 * Araçta hesap yoksa null (daemon temel ortamla açar).
 */
export function defaultAccountId(
  accounts: readonly AccountSummary[],
  tool: AccountTool | null,
  selected?: Readonly<Record<string, string>>,
): string | null {
  const list = accountsForTool(accounts, tool);
  if (!tool || list.length === 0) return null;
  const picked = selected?.[tool];
  if (picked && list.some((a) => a.id === picked)) return picked;
  return (list.find((a) => a.launch_default) ?? list[0]).id;
}

/** Proje başına hatırlanan hesap seçimi (ayar): { projectId: { tool: accountId } }. */
export const PROJECT_ACCOUNTS_KEY = "project_accounts";
export type ProjectAccounts = Record<string, Record<string, string>>;

export function readProjectAccounts(settings: Record<string, unknown>): ProjectAccounts {
  const raw = settings[PROJECT_ACCOUNTS_KEY];
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as ProjectAccounts) : {};
}

/** Projede bu araç için hatırlanan hesap; kayıt yoksa ya da hesap silinmişse null. */
export function rememberedAccountId(
  accounts: readonly AccountSummary[],
  tool: AccountTool | null,
  projectId: string | null | undefined,
  settings: Record<string, unknown>,
): string | null {
  if (!tool || !projectId) return null;
  const id = readProjectAccounts(settings)[projectId]?.[tool];
  return typeof id === "string" && accountsForTool(accounts, tool).some((a) => a.id === id) ? id : null;
}

/** Hesap silinince ona bağlı proje kayıtları düşer (aynı kimlikle yeniden eklenen hesap devralmasın). */
export function withoutProjectAccount(map: ProjectAccounts, accountId: string): ProjectAccounts {
  return Object.fromEntries(Object.entries(map)
    .map(([pid, tools]) => [pid, Object.fromEntries(Object.entries(tools ?? {}).filter(([, v]) => v !== accountId))] as const)
    .filter(([, tools]) => Object.keys(tools).length > 0));
}

/** Giriş terminali için profil (daemon'daki LOGIN_PROFILE ile aynı): Codex `codex login`, OpenCode `opencode auth login`; profil yoksa PowerShell. */
export function loginProfileFor(tool: AccountTool, profiles: readonly ProfileSummary[]): string {
  const want = tool === "claude" ? "claude" : tool === "codex" ? "codex-giris" : tool === "opencode" ? "opencode-giris" : "agy";
  if (profiles.length === 0) return tool === "codex" || tool === "opencode" ? "pwsh" : want;
  return profiles.some((p) => p.name === want && p.available !== false) ? want : "pwsh";
}

/**
 * P24: başlatma düğmesi neden pasif? null = başlatılabilir. Codex profili daemon ayarında yoksa ya da
 * `codex` komutu PATH'te değilse ipucu döner; diğer profiller (eski daemon, boş liste) eskisi gibi açık.
 */
export function profileUnavailable(profiles: readonly ProfileSummary[], profile: string): string | null {
  const p = profiles.find((x) => x.name === profile);
  if (p?.available === false) return t(`${profileLabel(p)} komutu bulunamadı (PATH). Kurup Purrdesk'i yeniden başlat.`, `${profileLabel(p)} command not found (PATH). Install it and restart Purrdesk.`);
  if (!p && profile === "codex") return t("Codex profili tanımlı değil; Purrdesk'i güncelleyip yeniden başlat.", "No Codex profile defined; update Purrdesk and restart it.");
  if (!p && profile === "opencode") return t("OpenCode profili tanımlı değil; Purrdesk'i güncelleyip yeniden başlat.", "No OpenCode profile defined; update Purrdesk and restart it.");
  return null;
}

/**
 * Giriş durumu (kısa rozet + açıklama). Daemon yalnız kimlik dosyasının varlığına bakar: `true` kesin, `false` dosya yok
 * (Codex), `null` bilinmiyor (Claude kimliği Windows kasasında da olabilir) → "Belirsiz" + "Girişi dene" düğmesi.
 */
export function loginStatus(acc: Pick<AccountSummary, "logged_in" | "tool">): {
  text: string;
  hint: string;
  state: "ok" | "needed" | "unknown";
  canLogin: boolean;
  action: string;
} {
  if (acc.logged_in === true) {
    return { text: t("Girişli", "Signed in"), hint: t("Kimlik dosyası bulundu.", "Credentials file found."), state: "ok", canLogin: false, action: "" };
  }
  if (acc.logged_in === false) {
    return { text: t("Giriş yok", "Not signed in"), hint: t("Kimlik dosyası yok; giriş yapman gerekiyor.", "No credentials file; you need to sign in."), state: "needed", canLogin: true, action: t("Giriş yap", "Sign in") };
  }
  if (acc.tool === "agy") {
    return { text: t("Belirsiz", "Unknown"), hint: t("Antigravity giriş durumu okunamıyor; emin değilsen girişi dene.", "Can't read Antigravity sign-in state; try signing in if unsure."), state: "unknown", canLogin: true, action: t("Girişi dene", "Try signing in") };
  }
  if (acc.tool === "opencode") {
    return { text: t("Belirsiz", "Unknown"), hint: t("OpenCode giriş durumu okunamıyor (kimlik veri dizinindeki veritabanında); emin değilsen girişi dene.", "Can't read OpenCode sign-in state (it's in a database in its data folder); try signing in if unsure."), state: "unknown", canLogin: true, action: t("Girişi dene", "Try signing in") };
  }
  return {
    text: t("Belirsiz", "Unknown"), hint: t("Kimlik Windows kasasında olabilir; emin değilsen girişi dene.", "Credentials may be in the Windows credential store; try signing in if unsure."), state: "unknown",
    canLogin: true, action: t("Girişi dene", "Try signing in"),
  };
}

export function accountLabelForTerminal(
  terminal: (Pick<Terminal, "account_id" | "account_label"> & Partial<Pick<Terminal, "profile">>) | undefined,
  accounts: readonly AccountSummary[],
): string | null {
  if (!terminal || accounts.length <= 1) return null;
  const matched = terminal.account_id ? accounts.find((a) => a.id === terminal.account_id) : undefined;
  const tool = matched?.tool ?? (terminal.profile ? profileTool(terminal.profile) : null);
  if (tool && accountsForTool(accounts, tool).length <= 1) return null;
  // P24: ad canlı hesap listesinden (yeniden adlandırma açık terminale de yansır); hesap silindiyse açılıştaki ad kalır
  return matched?.label ?? terminal.account_label ?? terminal.account_id ?? null;
}

export function accountLabelForAgent(
  agent: Pick<Agent, "terminal_id">,
  terminals: readonly Terminal[],
  accounts: readonly AccountSummary[],
): string | null {
  if (!agent.terminal_id) return null;
  const term = terminals.find((t) => t.id === agent.terminal_id);
  return accountLabelForTerminal(term, accounts);
}

export function isRateLimitReason(reason: string | null | undefined): boolean {
  if (!reason) return false;
  return /rate[_\s-]?limit|usage[_\s-]?limit|limit_reached|\b429\b/i.test(reason);
}

export function isTerminalRateLimited(
  terminal: Pick<Terminal, "limit_reached"> | undefined,
  agent?: Pick<Agent, "state" | "error_reason"> | undefined,
): boolean {
  if (terminal?.limit_reached) return true;
  if (agent?.state === "error" && isRateLimitReason(agent.error_reason)) return true;
  return false;
}

/**
 * Limit onay beklemeden geçiş yapacak kadar kesin mi. Ekranda geçen bir limit cümlesi tek başına yetmez: ajan bir dosyada
 * ya da kendi yanıtında da yazabilir. Tur sürerken beklenir; tur hatasız bittiyse hesabın ölçümü dolu olmalıdır
 * (ölçüm yoksa ekrandaki yazıya güvenilir).
 */
export function isLimitCertain(
  terminal: Pick<Terminal, "limit_reached" | "account_id">,
  agent: Pick<Agent, "state" | "error_reason"> | undefined,
  accounts: readonly AccountSummary[],
): boolean {
  if (!isTerminalRateLimited(terminal, agent)) return false;
  if (!agent || agent.state === "error" || agent.state === "ended" || agent.state === "interrupted" || agent.state === "unknown") return true;
  if (agent.state !== "your_turn") return false;
  const peak = usagePeak(accounts.find((a) => a.id === terminal.account_id)?.usage);
  return peak === null || peak >= 95;
}

const FRESH_USAGE_MS = 30 * 60_000;
const NOT_FULL_PCT = 90;
/**
 * "Limit doldu" uyarısı gösterilsin mi. Tur limit hatasıyla bitmediyse ve hesabın güncel ölçümü dolu değilse ekranda
 * geçen yazı limit değildir (ajan dosyada ya da yanıtında yazmıştır). Ölçüm eski ya da yoksa yazıya güvenilir.
 */
export function showsLimit(
  terminal: Pick<Terminal, "limit_reached" | "account_id">,
  agent: Pick<Agent, "state" | "error_reason"> | undefined,
  accounts: readonly AccountSummary[],
  now = Date.now(),
): boolean {
  if (!isTerminalRateLimited(terminal, agent)) return false;
  if (!agent || !["running", "tool", "your_turn"].includes(agent.state)) return true;
  const usage = accounts.find((a) => a.id === terminal.account_id)?.usage;
  if (!usage || usage.stale || usage.measured_at == null || now - usage.measured_at > FRESH_USAGE_MS) return true;
  const pcts = [usage.five_hour_pct, usage.weekly_pct];
  return pcts.some((x) => x == null || x >= NOT_FULL_PCT);
}

/** P26: hesabın doluluğu (5 saat ve haftanın büyüğü); veri yoksa null (uydurulmaz). */
export function usagePeak(usage: AccountUsage | null | undefined): number | null {
  if (!usage) return null;
  const vals = [usage.five_hour_pct, usage.weekly_pct].filter((v): v is number => typeof v === "number");
  return vals.length > 0 ? Math.max(...vals) : null;
}

/** Hesabın dolu sayıldığı yüzde: eşik ile hesap tavanının küçüğü. */
export function limitFor(sw: AccountSwitch | null | undefined, accountId: string): number {
  const threshold = sw?.threshold_pct ?? 95;
  const cap = sw?.caps?.[accountId];
  return typeof cap === "number" ? Math.min(threshold, cap) : threshold;
}

export function isAccountFull(acc: Pick<AccountSummary, "id" | "usage">, sw: AccountSwitch | null | undefined): boolean {
  const peak = usagePeak(acc.usage);
  return peak !== null && peak >= limitFor(sw, acc.id);
}

export interface NextAccountOpts {
  /** Verilirse dolu (eşik/tavan) ve girişi kesin olmayan hesaplar atlanır. */
  sw?: AccountSwitch | null;
  /** Otomatik geçiş zincirinde denenmiş hesaplar (sonsuz döngü koruması). */
  exclude?: readonly string[];
}

/**
 * Limit dolan terminal için sıradaki hesap: listede bir sonraki, en çok bir tur (başlangıç hariç).
 * `opts` verilince dolu / giriş yapılmamış / zincirde denenmiş hesaplar atlanır; uygun yoksa null.
 */
export function nextAccountForTerminal(
  terminal: Pick<Terminal, "profile" | "account_id">,
  accounts: readonly AccountSummary[],
  opts?: NextAccountOpts,
): AccountSummary | null {
  const tool = profileTool(terminal.profile);
  const list = accountsForTool(accounts, tool);
  if (list.length === 0) return null;
  let idx = terminal.account_id ? list.findIndex((a) => a.id === terminal.account_id) : -1;
  // hesapsız terminal ev dizinli hesabı kullanmıştır: o hesap "şu anki" sayılır
  if (!terminal.account_id) idx = list.findIndex((a) => a.uses_home_config);
  const order = idx === -1 ? list : [...list.slice(idx + 1), ...list.slice(0, idx)];
  const banned = new Set(opts?.exclude ?? []);
  for (const acc of order) {
    if (banned.has(acc.id)) continue;
    if (opts && (acc.logged_in === false || isAccountFull(acc, opts.sw))) continue;
    return acc;
  }
  return null;
}

/** Sıfırlanma saati / ölçüm yaşı metni: "21:09", "3 Kas 13:00"; yoksa "". */
export function clockText(ms: number | null | undefined, now: number): string {
  if (ms == null || !Number.isFinite(ms)) return "";
  const d = new Date(ms);
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const same = new Date(now).toDateString() === d.toDateString();
  return same ? hm : `${d.getDate()} ${d.toLocaleString(uiLocale(), { month: "short" })} ${hm}`;
}

/** Kullanım verisinin yaşı: "2 dk önce", "veri yok". */
export function usageAge(usage: AccountUsage | null | undefined, now: number): string {
  if (!usage || usage.measured_at == null) return t("veri yok", "no data");
  const min = Math.max(0, Math.round((now - usage.measured_at) / 60000));
  if (min < 1) return t("az önce", "just now");
  if (min < 60) return t(`${min} dk önce`, `${min} min ago`);
  const h = Math.round(min / 60);
  return h < 48 ? t(`${h} sa önce`, `${h} h ago`) : t(`${Math.round(h / 24)} gün önce`, `${Math.round(h / 24)} d ago`);
}

/**
 * Bölmede açılacak profil: sürdürme profilleri oturum kimliği olmadan `claude -c` çalıştırır, yani yeni bölme
 * yandaki konuşmanın aynısını ikinci kez açardı. Yeni bölme aynı aracın temiz oturumuyla açılır.
 */
export function splitProfile(profile: string, profiles: readonly ProfileSummary[]): string {
  const want = profile === "claude-plan-surdur" ? "claude-plan-ilk"
    : ["claude-surdur", "claude-devam", "claude-ilk"].includes(profile) ? "claude" : profile === "codex-surdur" ? "codex" : profile;
  return profiles.length === 0 || profiles.some((p) => p.name === want) ? want : profile;
}

export function resumeProfileForTerminal(
  terminal: Pick<Terminal, "profile">,
  profiles: readonly ProfileSummary[],
): string {
  const tool = profileTool(terminal.profile);
  if (tool === "claude") {
    // 0.5.0: plan modundaki oturum sürdürülürken claude-devam'a (tam yetki) yükselmez
    const plan = terminal.profile.startsWith("claude-plan")
      || profiles.find((p) => p.name === terminal.profile)?.plan_mode === true;
    if (plan) {
      if (profiles.length === 0 || profiles.some((p) => p.name === "claude-plan-surdur")) return "claude-plan-surdur";
      return terminal.profile;
    }
    if (profiles.length === 0 || profiles.some((p) => p.name === "claude-devam")) {
      return "claude-devam";
    }
    return "claude";
  }
  return terminal.profile;
}

/** Limit iletisi geldiğinde son ölçüm biraz geride kalabilir; daha düşükse hangi pencerenin dolduğu bilinmez. */
const FULL_PCT = 90;

/** Dolan pencerenin sıfırlanma saati; ölçüm bunu göstermiyorsa null (uydurulmaz). İkisi de sınırdaysa en dolu olan
 *  (eşitse geç olan) alınır: 5 saat %100 iken %92'deki hafta oturumu günlerce bekletmesin.
 *  Saat geçmişte de olabilir: limit o arada sıfırlanmıştır. */
export function limitResetAt(terminal: Pick<Terminal, "profile" | "account_id">, accounts: readonly AccountSummary[]): number | null {
  const list = accountsForTool(accounts, profileTool(terminal.profile));
  const usage = (terminal.account_id ? list.find((a) => a.id === terminal.account_id) : list.find((a) => a.uses_home_config))?.usage;
  if (!usage) return null;
  const full = ([[usage.five_hour_pct, usage.five_hour_resets_at], [usage.weekly_pct, usage.weekly_resets_at]] as const)
    .filter(([pct]) => typeof pct === "number" && pct >= FULL_PCT);
  const peak = Math.max(...full.map(([pct]) => pct as number));
  const hit = full.filter(([pct]) => pct === peak);
  if (hit.length === 0 || hit.some(([, at]) => at == null)) return null;
  return Math.max(...hit.map(([, x]) => x as number));
}
