// Sohbet görünümü istem kuyruğu (terminal başına, yalnız bellekte: istem metni diske ya da günlüğe yazılmaz).
// Ajan meşgulken yazılan istem bekler; ajan bir turu GERÇEKTEN bitirince (`turns_done` artar) sıradaki tek istem
// gönderilir. Durum titremesi sayacı artırmadığı için aynı tur bitişi iki kez gönderemez.
// Hata, limit, kesme (Esc / Ctrl+C / Durdur), terminalde gönderilmemiş girdi, oturum/terminal değişimi ya da
// bitişinde kuyruk duraklar: kullanıcı "Devam et" demeden gönderilmez.
import { create } from "zustand";
import type { Agent } from "../lib/protocol.gen";
import { isLimitCertain } from "../lib/accounts";
import { useStore } from "../lib/store";
import { agentForTerminal, rememberPrompt } from "./chatView";
import { connectTermInstance, pinTermInstance, sendPromptToTerminal } from "./termPool";
import type { SendResult } from "./termPool";
import { clearUnsentInput, hasUnsentInput, onTerminalInput } from "./terminalInput";

export const QUEUE_LIMIT = 50;
/** Tur bitince bu süre boyunca durum değişmezse gönderilir (CLI kendi kuyruğundakini işlemeye başlarsa vazgeçilir). */
export const SETTLE_MS = 1500;
const RETRY_MS = 3000;

export type HoldReason = "error" | "limit" | "session" | "terminal" | "ended" | "stopped" | "input" | "enter";

export interface QueuedPrompt { id: number; text: string }

export interface PromptQueue {
  items: QueuedPrompt[];
  /** İstemlerin yazıldığı ajan oturumu. */
  sessionId: string | null;
  /** Sıradaki gönderim için `turns_done` bunu aşmalı. */
  turns: number;
  held: HoldReason | null;
  editing: number | null;
}

export const usePromptQueue = create<{ queues: Record<string, PromptQueue> }>(() => ({ queues: {} }));

let nextId = 1;
const timers = new Map<string, ReturnType<typeof setTimeout>>();
let unsubscribe: (() => void)[] | null = null;
/** Kuyruğu olan terminallerde ajanın son görülen hâli (tur bitmeden "sıra sende"ye dönüşü yakalamak için). */
const seen = new Map<string, { sessionId: string; state: string; turns: number }>();

/** Terminali şu an başka hesaba taşınanlar: istem kapanacak terminale gitmesin diye gönderim taşınma bitene dek ertelenir. */
const moving = new Set<string>();
/** Taşınma başlatılabildiyse true; zaten sürüyorsa false. */
export function beginQueueMove(tid: string): boolean {
  if (moving.has(tid)) return false;
  moving.add(tid);
  return true;
}
export function endQueueMove(tid: string): void {
  moving.delete(tid);
}

const read = (tid: string): PromptQueue | undefined => usePromptQueue.getState().queues[tid];

function write(tid: string, q: PromptQueue | null): void {
  usePromptQueue.setState((s) => {
    const queues = { ...s.queues };
    if (q && q.items.length > 0) queues[tid] = q; else delete queues[tid];
    return { queues };
  });
  // Terminal ekranda değilken de gönderilebilsin diye soketi budanmaz.
  pinTermInstance(tid, !!q && q.items.length > 0);
}

const agentOf = (tid: string): Agent | null => agentForTerminal(useStore.getState().agents, tid);

type Verdict = { hold: HoldReason } | "send" | "wait";

function judge(tid: string, q: PromptQueue): Verdict {
  const s = useStore.getState();
  if (!s.loaded || q.held) return "wait";
  const term = s.terminals.find((x) => x.id === tid);
  if (!term) return { hold: "terminal" };
  if (term.status !== "running") return { hold: "ended" };
  const agent = agentOf(tid);
  // Ajanın okuduğu bir dosyada geçen limit cümlesi sırayı durdurmasın.
  if (isLimitCertain(term, agent ?? undefined, s.accounts)) return { hold: "limit" };
  if (!agent) return "wait";
  if (agent.session_id !== q.sessionId) return { hold: "session" };
  if (agent.state === "ended" || agent.state === "interrupted") return { hold: "ended" };
  if (agent.state === "error") return { hold: "error" };
  // Mühürleme kendi istemini yazar; düzenleme sürerken sıranın başı gitmez.
  if (agent.state !== "your_turn" || term.seal === "waiting" || term.seal === "sent" || q.editing !== null) return "wait";
  if ((agent.turns_done ?? 0) <= q.turns) return "wait";
  return hasUnsentInput(tid) ? { hold: "input" } : "send";
}

function cancel(tid: string): void {
  const h = timers.get(tid);
  if (h !== undefined) clearTimeout(h);
  timers.delete(tid);
}

function arm(tid: string, ms: number): void {
  timers.set(tid, setTimeout(() => {
    timers.delete(tid);
    const q = read(tid);
    if (!q) return;
    const v = judge(tid, q);
    if (v !== "send") { if (v !== "wait") write(tid, { ...q, held: v.hold }); return; }
    if (moving.has(tid)) { arm(tid, SETTLE_MS); return; }
    const [head, ...rest] = q.items;
    // Önce kuyruk güncellenir: gönderim sırasında gelen olaylar aynı istemi ikinci kez uygun görmesin.
    write(tid, { ...q, items: rest, turns: agentOf(tid)?.turns_done ?? 0 });
    void sendPromptToTerminal(tid, head.text).then((result) => {
      if (result === "sent") { rememberPrompt(tid, head.text); return; }
      putBack(tid, q, head, result);
      if (result !== "failed" && result !== "asking") return; // açık pencere kapanınca kendiliğinden gider
      cancel(tid);
      arm(tid, RETRY_MS);
      void connectTermInstance(tid); // terminal bu oturumda hiç açılmamış ya da budanmış olabilir: yeniden deneme bağlı bulsun
    });
  }, ms));
}

/** Gönderilemeyen istem sıranın başına döner. Enter gitmediyse metin terminalde durur: kendiliğinden yinelenmez. */
function putBack(tid: string, before: PromptQueue, item: QueuedPrompt, result: SendResult): void {
  const now = read(tid);
  const rest = (now ?? { items: before.items.filter((x) => x.id !== item.id) }).items;
  write(tid, {
    ...(now ?? before), items: [item, ...rest.filter((x) => x.id !== item.id)], turns: before.turns,
    held: result === "no-enter" ? "enter" : result === "blocked" ? "input" : (now ?? before).held,
  });
}

/** Meşgul ajan tur bitirmeden (sayaç artmadan) "sıra sende"ye döndü: Esc ile kesme algısı ya da yanıt bekleyen
 *  diyalog. Ayırt edilemediği için kesme sayılır. */
function interrupted(tid: string): boolean {
  const agent = agentOf(tid);
  if (!agent || !useStore.getState().loaded) return false;
  const prev = seen.get(tid);
  const turns = agent.turns_done ?? 0;
  seen.set(tid, { sessionId: agent.session_id, state: agent.state, turns });
  return prev !== undefined && prev.sessionId === agent.session_id && agent.state === "your_turn" && prev.turns === turns
    && (prev.state === "running" || prev.state === "tool" || prev.state === "permission");
}

/** Tüm kuyrukları güncel duruma göre değerlendirir: tutar, gönderimi kurar ya da kurulu gönderimden vazgeçer. */
function check(): void {
  for (const [tid, q] of Object.entries(usePromptQueue.getState().queues)) {
    if (interrupted(tid) && !q.held) { holdQueue(tid, "stopped"); continue; }
    const v = judge(tid, q);
    if (v === "send") { if (!timers.has(tid)) arm(tid, SETTLE_MS); continue; }
    cancel(tid);
    if (v !== "wait") write(tid, { ...q, held: v.hold });
  }
}

function watch(): void {
  unsubscribe ??= [useStore.subscribe(check), usePromptQueue.subscribe(check), onTerminalInput((tid, interrupt, submit) => {
    const q = read(tid);
    if (q?.held === "enter") {
      // Metin terminaldeydi: kullanıcı Enter'a kendisi bastıysa istem gitti (ikinci kez gönderilmez), kestiyse silindi.
      if (submit) write(tid, { ...q, items: q.items.slice(1), held: null, turns: agentOf(tid)?.turns_done ?? 0 });
      else if (interrupt) holdQueue(tid, "stopped");
      return;
    }
    if (!q || q.held) return;
    if (interrupt) holdQueue(tid, "stopped");
  })];
}

/** Kuyruğa ekler; boş metin ya da dolu kuyruk (QUEUE_LIMIT) false döner ki taslak silinmesin. */
export function enqueuePrompt(tid: string, text: string): boolean {
  if (!text.trim()) return false;
  const cur = read(tid);
  if (cur && cur.items.length >= QUEUE_LIMIT) return false;
  const agent = agentOf(tid);
  if (!agent) return false;
  watch();
  const item = { id: nextId++, text };
  // Açılan oturumda biten tur yoktur: ilk istem tur sayacını değil, oturumun hazır olmasını bekler.
  const turns = (agent.turns_done ?? 0) - (agent.state === "starting" ? 1 : 0);
  write(tid, cur ? { ...cur, items: [...cur.items, item] }
    : { items: [item], sessionId: agent.session_id, turns, held: null, editing: null });
  return true;
}

/** Kutudan doğrudan gönderim yapıldı: kuyruk bu yeni turun bitmesini bekler. */
export function noteDirectSend(tid: string): void {
  const q = read(tid);
  if (q) write(tid, { ...q, turns: agentOf(tid)?.turns_done ?? 0 });
}

export function removeQueued(tid: string, id: number): void {
  const q = read(tid);
  if (q) write(tid, { ...q, items: q.items.filter((x) => x.id !== id), editing: q.editing === id ? null : q.editing });
}

export function setEditing(tid: string, id: number | null): void {
  const q = read(tid);
  if (q && q.editing !== id) write(tid, { ...q, editing: id });
}

export function saveQueued(tid: string, id: number, text: string): void {
  const q = read(tid);
  if (!q) return;
  write(tid, { ...q, editing: null, items: q.items.map((x) => (x.id === id && text.trim() ? { ...x, text } : x)) });
}

export function holdQueue(tid: string, reason: HoldReason): void {
  const q = read(tid);
  if (!q) return;
  cancel(tid);
  write(tid, { ...q, held: reason });
}

/** Kullanıcının "Şimdi gönder"i: izin beklerken, bitmiş oturumda ve mühürleme sırasında yine gönderilmez. */
export async function sendQueuedNow(tid: string, id: number): Promise<boolean> {
  const q = read(tid);
  const item = q?.items.find((x) => x.id === id);
  const agent = agentOf(tid);
  const term = useStore.getState().terminals.find((x) => x.id === tid);
  if (!q || !item || !agent || !term || term.status !== "running" || term.seal === "waiting" || term.seal === "sent") return false;
  if (agent.state === "permission" || agent.state === "ended" || agent.state === "interrupted") return false;
  cancel(tid);
  write(tid, { ...q, items: q.items.filter((x) => x.id !== id), turns: agent.turns_done ?? 0, editing: null });
  const result = await sendPromptToTerminal(tid, item.text);
  if (result === "sent") { rememberPrompt(tid, item.text); return true; }
  putBack(tid, q, item, result);
  return false;
}

/** Tutulan kuyruğu güncel oturuma bağlayıp sürdürür; ajan sırayı bekliyorsa ilk istem hemen uygun olur. */
export function resumeQueue(tid: string): void {
  const q = read(tid);
  const agent = agentOf(tid);
  if (!q || !agent) return;
  const done = agent.turns_done ?? 0;
  clearUnsentInput(tid);
  write(tid, { ...q, held: null, sessionId: agent.session_id, turns: agent.state === "your_turn" || agent.state === "starting" ? done - 1 : done });
}

/** Kapanan terminalin istemlerini açık bir terminale taşır; taşınan kuyruk "Devam et" denene kadar tutulur. */
export function adoptQueue(from: string, to: string): void {
  const src = read(from);
  if (!src) return;
  const dst = read(to);
  watch();
  cancel(from);
  write(from, null);
  write(to, {
    items: [...(dst?.items ?? []), ...src.items], sessionId: agentOf(to)?.session_id ?? null,
    turns: agentOf(to)?.turns_done ?? 0, held: "terminal", editing: null,
  });
}

/** Testler için sıfırlama. */
export function resetPromptQueue(): void {
  for (const tid of [...timers.keys()]) cancel(tid);
  unsubscribe?.forEach((u) => u());
  unsubscribe = null;
  seen.clear();
  moving.clear();
  usePromptQueue.setState({ queues: {} });
}
