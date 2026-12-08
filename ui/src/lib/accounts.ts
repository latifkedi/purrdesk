// Çoklu AI hesabı ve hız limiti geçiş yardımcıları (P17).
import type { AccountSummary, AccountSwitch, AccountUsage, Agent, ProfileSummary, Terminal } from "./protocol.gen";

export type AccountTool = AccountSummary["tool"];
/** Terminal başlatabilen araçlar (API anahtarı hesapları terminal açmaz; ayrı akış: lib/apiAccounts). */
export type TerminalTool = Exclude<AccountTool, "api">;

export const TOOL_LABEL: Record<AccountTool, string> = {
  claude: "Claude Code",
  agy: "Antigravity",
  codex: "Codex",
  api: "API anahtarı",
};

export function profileTool(profile: string): AccountTool | null {
  const low = profile.toLowerCase();
  if (low === "claude" || low.startsWith("claude-")) return "claude";
  if (low === "agy" || low.startsWith("agy-")) return "agy";
  if (low === "codex" || low.startsWith("codex-")) return "codex";
  return null;
}

export function accountsForTool(accounts: readonly AccountSummary[], tool: AccountTool | null): AccountSummary[] {
  if (!tool) return [];
  return [...accounts]
    .filter((a) => a.tool === tool)
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || a.id.localeCompare(b.id));
}

/** Hesap ekleme listesindeki araçlar (P23: Antigravity'nin kendi girişi için çoklu hesap desteği yok). */
export const ADDABLE_TOOLS: TerminalTool[] = ["claude", "codex"];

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

/** Giriş terminali için profil (daemon'daki LOGIN_PROFILE ile aynı): Codex `codex login`; profil yoksa PowerShell. */
export function loginProfileFor(tool: AccountTool, profiles: readonly ProfileSummary[]): string {
  const want = tool === "claude" ? "claude" : tool === "codex" ? "codex-giris" : "agy";
  if (profiles.length === 0) return tool === "codex" ? "pwsh" : want;
  return profiles.some((p) => p.name === want && p.available !== false) ? want : "pwsh";
}

/**
 * P24: başlatma düğmesi neden pasif? null = başlatılabilir. Codex profili daemon ayarında yoksa ya da
 * `codex` komutu PATH'te değilse ipucu döner; diğer profiller (eski daemon, boş liste) eskisi gibi açık.
 */
export function profileUnavailable(profiles: readonly ProfileSummary[], profile: string): string | null {
  const p = profiles.find((x) => x.name === profile);
  if (p?.available === false) return `${p.label || profile} komutu bulunamadı (PATH). Kurup Purrdesk'i yeniden başlat.`;
  if (!p && profile === "codex") return "Codex profili tanımlı değil; Purrdesk'i güncelleyip yeniden başlat.";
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
    return { text: "Girişli", hint: "Kimlik dosyası bulundu.", state: "ok", canLogin: false, action: "" };
  }
  if (acc.logged_in === false) {
    return { text: "Giriş yok", hint: "Kimlik dosyası yok; giriş yapman gerekiyor.", state: "needed", canLogin: true, action: "Giriş yap" };
  }
  if (acc.tool === "agy") {
    return { text: "Belirsiz", hint: "Antigravity giriş durumu okunamıyor.", state: "unknown", canLogin: false, action: "" };
  }
  return {
    text: "Belirsiz", hint: "Kimlik Windows kasasında olabilir; emin değilsen girişi dene.", state: "unknown",
    canLogin: true, action: "Girişi dene",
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
  return same ? hm : `${d.getDate()} ${["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"][d.getMonth()]} ${hm}`;
}

/** Kullanım verisinin yaşı: "2 dk önce", "veri yok". */
export function usageAge(usage: AccountUsage | null | undefined, now: number): string {
  if (!usage || usage.measured_at == null) return "veri yok";
  const min = Math.max(0, Math.round((now - usage.measured_at) / 60000));
  if (min < 1) return "az önce";
  if (min < 60) return `${min} dk önce`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} sa önce` : `${Math.round(h / 24)} gün önce`;
}

export function resumeProfileForTerminal(
  terminal: Pick<Terminal, "profile">,
  profiles: readonly ProfileSummary[],
): string {
  const tool = profileTool(terminal.profile);
  if (tool === "claude") {
    if (profiles.length === 0 || profiles.some((p) => p.name === "claude-devam")) {
      return "claude-devam";
    }
    return "claude";
  }
  return terminal.profile;
}
