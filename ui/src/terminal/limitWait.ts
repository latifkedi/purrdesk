// Limit dolan oturumu, hesabın sıfırlanma saati gelince aynı terminalde sürdürme. Kullanıcı düğmeyle kurar; yalnız
// bellekte durur, yani Purrdesk açık kaldıkça çalışır. Bilgisayar uyursa uyanınca ilk denetimde gönderilir.
import { create } from "zustand";
import { continuesElsewhere } from "../app/actions/accountActions";
import { t } from "../lib/dil";
import { accountsForTool, profileTool } from "../lib/accounts";
import type { AccountSummary, Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { agentForTerminal, composerState, rememberPrompt } from "./chatView";
import { resumeQueue, sendQueuedNow, usePromptQueue } from "./promptQueue";
import { connectTermInstance, pinTermInstance, sendPromptToTerminal } from "./termPool";
import { hasUnsentInput } from "./terminalInput";

export const CHECK_MS = 15_000;
/** Sunucunun saati birkaç saniye geride olabilir: sıfırlanmadan bu kadar sonra gönderilir. */
export const GRACE_MS = 60_000;
/** Limit iletisi geldiğinde son ölçüm biraz geride kalabilir; daha düşükse hangi pencerenin dolduğu bilinmez. */
const FULL_PCT = 90;
const MAX_TRIES = 8;
/** Gönderilen istemin turu başlayıp limit bayrağı inene dek kuyruğun kalanı beklenir. */
export const QUEUE_RESUME_MS = 10_000;

export interface LimitWait { at: number; sessionId: string; turns: number; tries: number; problem?: string; busyUntil?: number }
export const useLimitWait = create<{ waits: Record<string, LimitWait> }>(() => ({ waits: {} }));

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

/** Bilgisayar uykudan yeni uyandıysa (denetimler arası uzun boşluk) ağ gelsin diye bu kadar beklenir. */
const WAKE_GAP_MS = 5 * 60_000;
export const WAKE_WAIT_MS = 45_000;
let lastTick = 0;
let notBefore = 0;
function tick(): void {
  const now = Date.now();
  if (now - lastTick > WAKE_GAP_MS) notBefore = now + WAKE_WAIT_MS;
  lastTick = now;
  if (now >= notBefore) void checkLimitWaits(now);
}

let timer: ReturnType<typeof setInterval> | null = null;
const agentOf = (tid: string): Agent | null => agentForTerminal(useStore.getState().agents, tid);

function put(tid: string, w: LimitWait | null): void {
  useLimitWait.setState((s) => {
    const waits = { ...s.waits };
    if (w) waits[tid] = w; else delete waits[tid];
    return { waits };
  });
  const active = Object.values(useLimitWait.getState().waits).some((x) => !x.problem);
  if (active) {
    if (timer === null) { lastTick = Date.now(); notBefore = 0; timer = setInterval(tick, CHECK_MS); }
  }
  else if (timer !== null) { clearInterval(timer); timer = null; }
}

/** Ayar: limit dolan oturum sorulmadan sıfırlanma saatine kurulur (varsayılan kapalı). */
export const RESUME_AUTO_KEY = "limit_resume_auto";
/** Kullanıcının vazgeçtiği bekleme aynı sıfırlanma için kendiliğinden yeniden kurulmaz. */
const declined = new Map<string, number>();

export function autoWaitForLimit(terminal: Terminal, accounts: readonly AccountSummary[]): void {
  // Çıktıda geçen bir limit cümlesi yetmez: tur gerçekten limit hatasıyla bitmiş olmalı.
  if (agentOf(terminal.id)?.state !== "error") return;
  const at = limitResetAt(terminal, accounts);
  if (at === null || at <= Date.now() || useLimitWait.getState().waits[terminal.id] || declined.get(terminal.id) === at) return;
  if (continuesElsewhere(terminal.id, useStore.getState().terminals)) return;
  waitForLimit(terminal.id, at);
}

/** Kullanıcının "Vazgeç"i. */
export function declineLimitWait(tid: string): void {
  const w = useLimitWait.getState().waits[tid];
  if (w) declined.set(tid, w.at);
  cancelLimitWait(tid);
}

export function waitForLimit(tid: string, at: number): boolean {
  const agent = agentOf(tid);
  if (!agent) return false;
  pinTermInstance(tid, true, "limit"); // terminal ekranda değilken de yazılabilsin
  // Limit yazısı hata olayından önce görünür: tur o an hâlâ "çalışıyor" ise bitmesi beklenir, bekleme düşmez.
  const busyUntil = isBusy(agent) ? Date.now() + TURN_END_MS : undefined;
  put(tid, { at, sessionId: agent.session_id, turns: agent.turns_done ?? 0, tries: 0, ...(busyUntil ? { busyUntil } : {}) });
  void checkLimitWaits();
  return true;
}

export function cancelLimitWait(tid: string): void {
  if (!useLimitWait.getState().waits[tid]) return;
  put(tid, null);
  pinTermInstance(tid, false, "limit");
}

const TURN_END_MS = 30_000;
const isBusy = (a: Agent) => a.state === "running" || a.state === "tool";

/** Kullanıcı bu arada kendisi (ya da öteki hesapta) sürdürdü, oturumu değiştirdi ya da kapattı: bekleme sessizce düşer. */
function moot(tid: string, w: LimitWait): boolean {
  const { terminals } = useStore.getState();
  const term = terminals.find((x) => x.id === tid);
  const agent = agentOf(tid);
  return !term || term.status !== "running" || continuesElsewhere(tid, terminals) || !agent || agent.session_id !== w.sessionId || agent.state === "ended"
    || agent.state === "interrupted" || (isBusy(agent) && Date.now() >= (w.busyUntil ?? 0)) || (agent.turns_done ?? 0) > w.turns;
}

const sending = new Set<string>();

async function fire(tid: string, w: LimitWait): Promise<void> {
  const fail = (problem: string) => put(tid, { ...w, problem });
  if (hasUnsentInput(tid)) { fail(t("Terminalde yazıp göndermediğin metin var; oturum kendiliğinden sürdürülmedi.", "There is unsent text in the terminal; the session was not resumed.")); return; }
  const head = usePromptQueue.getState().queues[tid]?.items[0];
  const text = t("Limit sıfırlandı, kaldığın yerden devam et.", "The limit has reset, continue where you left off.");
  const ok = !await connectTermInstance(tid) ? false : head ? await sendQueuedNow(tid, head.id) : await sendPromptToTerminal(tid, text) === "sent";
  if (useLimitWait.getState().waits[tid] !== w) return; // gönderilirken vazgeçildi ya da yeniden kuruldu
  if (ok) {
    if (head) setTimeout(() => { if (["limit", "error"].includes(usePromptQueue.getState().queues[tid]?.held ?? "")) resumeQueue(tid); }, QUEUE_RESUME_MS);
    else rememberPrompt(tid, text);
    cancelLimitWait(tid);
  } else if (w.tries + 1 >= MAX_TRIES) fail(t("Terminale yazılamadı; oturumu elle sürdür.", "Could not write to the terminal; resume the session yourself."));
  else put(tid, { ...w, tries: w.tries + 1 });
}

export async function checkLimitWaits(now = Date.now()): Promise<void> {
  if (!useStore.getState().loaded) return;
  for (const [tid, w] of Object.entries(useLimitWait.getState().waits)) {
    if (sending.has(tid)) continue;
    if (moot(tid, w)) { cancelLimitWait(tid); continue; }
    if (w.problem || now < w.at + GRACE_MS || ["permission", "busy"].includes(composerState(agentOf(tid)))) continue;
    sending.add(tid);
    try { await fire(tid, w); } finally { sending.delete(tid); }
  }
}
