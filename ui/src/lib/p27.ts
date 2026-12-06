// P27: oturum geri yükleme, bağlam göstergesi, mühürleme ve çalışan terminalin eşikte geçişi için saf yardımcılar.
import type { AccountSummary, AccountSwitch, Agent, RestoreOffer, Terminal } from "./protocol.gen";
import { isAccountFull } from "./accounts";
import { parseLayout } from "../terminal/layout";
import type { Layout } from "../terminal/layout";

export const RESTORE_AUTO_KEY = "restore_auto";
export const SWITCH_RUNNING_KEY = "account_switch_running";
export const RESTORE_OLD_MS = 7 * 24 * 3600 * 1000;

export type ContextLevel = "ok" | "warn" | "high";

/** %70+ uyarı, %85+ belirgin; yüzde yoksa gösterilmez. */
export function contextLevel(pct: number | null | undefined): ContextLevel | null {
  if (pct == null || !Number.isFinite(pct)) return null;
  return pct >= 85 ? "high" : pct >= 70 ? "warn" : "ok";
}

/** "%72" ya da pencere bilinmiyorsa "~%72". */
export function contextText(agent: Pick<Agent, "context_pct" | "context_approx"> | null | undefined): string | null {
  const pct = agent?.context_pct;
  if (pct == null || !Number.isFinite(pct)) return null;
  return `${agent?.context_approx ? "~" : ""}%${Math.round(pct)}`;
}

/** Açılabilecek (sorunsuz) terminal sayısı. */
export function restoreCount(offer: RestoreOffer | null | undefined): number {
  return offer ? offer.items.filter((i) => !i.problem).length : 0;
}

export function restoreAge(savedAt: number, now: number): { text: string; old: boolean } {
  const diff = Math.max(0, now - savedAt);
  const min = Math.floor(diff / 60000);
  const text = min < 1 ? "az önce" : min < 60 ? `${min} dk önce` : min < 1440 ? `${Math.floor(min / 60)} sa önce`
    : `${Math.floor(min / 1440)} gün önce`;
  return { text, old: diff > RESTORE_OLD_MS };
}

/** Geri yüklenen sekmeler mevcut düzenin sonuna eklenir (aynı terminal iki sekmede olmaz). */
export function mergeRestoredLayout(current: Layout, restored: unknown): Layout {
  const extra = parseLayout(restored).tabs;
  const used = new Set(current.tabs.flatMap((t) => t.panes));
  const ids = new Set(current.tabs.map((t) => t.id));
  const add = extra
    .map((t) => ({ ...t, panes: t.panes.filter((p) => !used.has(p)) }))
    .filter((t) => t.panes.length > 0 && !ids.has(t.id))
    .map((t) => ({ ...t, focus: t.panes.includes(t.focus) ? t.focus : t.panes[0] }));
  return { tabs: [...current.tabs, ...add] };
}

/**
 * Ayar açıkken, hesabı kullanım eşiğini aşmış çalışan Claude terminali yalnız ajan boştayken (your_turn) geçirilir;
 * iş ortasında (çalışıyor/araç/izin) kesilmez. Mühürleniyorsa geçirilmez.
 */
export function shouldSwitchRunning(
  term: Terminal, agent: Agent | undefined, accounts: readonly AccountSummary[], sw: AccountSwitch | null | undefined,
  enabled: boolean,
): boolean {
  if (!enabled || term.status !== "running" || !term.account_id || term.seal) return false;
  if (!agent || agent.state !== "your_turn") return false;
  const acc = accounts.find((a) => a.id === term.account_id);
  return !!acc && acc.tool === "claude" && isAccountFull(acc, sw);
}

export const SEAL_TEXT: Record<NonNullable<Terminal["seal"]>, string> = {
  waiting: "Mühür: ajanın bitirmesi bekleniyor",
  sent: "Mühür: devir notu yazılıyor",
  done: "Mühürlendi ve kapatıldı",
  timeout: "Mühür süresi doldu; terminal açık",
};
