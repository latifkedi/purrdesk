// Pencerelerden (inceleme notu, çakışma, commit hatası) klasördeki ajana tek istem gönderme.
import { t } from "../lib/dil";
import type { Agent, Terminal, WorktreeInfo } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { agentForTerminal, chatViewEnabled, composerState } from "./chatView";
import { enqueuePrompt, noteDirectSend } from "./promptQueue";
import { sendPromptAnywhere } from "./termPool";
import { hasUnsentInput } from "./terminalInput";

/** İstemin gideceği ajan: pencere bir terminalden açıldıysa oradaki ajan (`prefer`); yoksa bu klasörde açık, oturumu
 *  süren terminallerden en son hareket eden. */
export function agentIn(w: Pick<WorktreeInfo, "id" | "is_main" | "terminals">, terminals: readonly Terminal[], agents: readonly Agent[], prefer?: string): Agent | null {
  let best: Agent | null = null;
  for (const term of terminals) {
    if (term.status !== "running" || !(w.terminals.includes(term.id) || (!w.is_main && term.worktree_id === w.id))) continue;
    const a = agentForTerminal(agents, term.id);
    if (a && composerState(a) !== "ended" && term.id === prefer) return a;
    if (a && composerState(a) !== "ended" && (!best || a.updated_at > best.updated_at)) best = a;
  }
  return best;
}

export type AgentSend = "sent" | "queued" | "busy" | "failed" | "stuck" | "asking" | "draft";

/** Terminalde yarım yazı olduğu söylenen terminaller: aynı düğmeye bir daha basmak onaydır (yazı silinmiş olabilir). */
const warned = new Map<string, number>();
const CONFIRM_MS = 30_000;

/** Ajan çalışıyorsa istem yalnız sohbet görünümü açıkken sıraya girer: kuyruk başka yerde görünmez. */
export async function sendToAgent(agent: Agent, prompt: string): Promise<AgentSend> {
  const id = agent.terminal_id;
  if (!id) return "failed";
  if (composerState(agent) !== "ready") return chatViewEnabled(useStore.getState().settings) && enqueuePrompt(id, prompt) ? "queued" : "busy";
  if (hasUnsentInput(id) && Date.now() - (warned.get(id) ?? -CONFIRM_MS) >= CONFIRM_MS) {
    warned.set(id, Date.now());
    return "draft";
  }
  warned.delete(id);
  const result = await sendPromptAnywhere(id, prompt);
  if (result === "sent") { noteDirectSend(id); return "sent"; }
  return result === "failed" || result === "asking" ? result : "stuck";
}

/** Gönderilemeyen istemin açıklaması; gönderildi ya da sıraya girdiyse null. */
export function sendProblem(result: AgentSend): string | null {
  switch (result) {
    case "busy": return t("Ajan şu an çalışıyor ya da onay bekliyor. Bitince gönder ya da kopyala.", "The agent is working or waiting for approval. Send when it is done, or copy.");
    case "failed": return t("Terminale ulaşılamadı. Terminali bir kez aç ya da kopyala.", "Could not reach the terminal. Open it once, or copy.");
    case "asking": return t("Ajan terminalde bir şey soruyor ya da bir penceresi açık; önce onu yanıtla ya da kapat.", "The agent is asking something in the terminal or has a window open; answer or close it first.");
    case "stuck": return t("Terminalde Enter bekleyen bir metin var; terminali kontrol et.", "There is text waiting for Enter in the terminal; check it.");
    case "draft": return t("Terminalde yazıp göndermediğin metin olabilir; istem onun sonuna eklenir. Yine de göndermek için bir daha bas.", "There may be unsent text in the terminal; the prompt would be added to it. Press again to send anyway.");
    default: return null;
  }
}
