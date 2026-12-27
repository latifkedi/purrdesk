// Otomatik hesap geçişi turu yarıda kestiyse: oturum öteki hesapta hazır olunca iş kendiliğinden sürer (sıradaki istem,
// yoksa "kaldığın yerden devam et"). Kullanıcı bu arada kendisi yazdıysa ya da oturum hiç hazır olmadıysa bir şey yapılmaz.
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import { agentForTerminal, composerState } from "./chatView";
import { adoptQueue, enqueuePrompt, resumeQueue, usePromptQueue } from "./promptQueue";
import { connectTermInstance, pinTermInstance } from "./termPool";
import { hasUnsentInput } from "./terminalInput";

/** Yeni hesabın ilk açılışında güven sorusu bekliyor olabilir. */
export const READY_MS = 15 * 60_000;
const active = new Set<string>();

/** `idle`: terminal boştayken eşikte geçti; yarıda kalan tur yoktur, yalnız sıradaki istemler taşınır. */
export function carryOn(from: string, to: string, idle = false): void {
  if (active.has(to)) return;
  active.add(to);
  pinTermInstance(to, true, "limit"); // terminal ekranda değilken de yazılabilsin
  const until = Date.now() + READY_MS;
  let busy = false;
  let cut: string | null = idle ? agentForTerminal(useStore.getState().agents, from)?.session_id ?? null : null; // turu hatayla biten oturum: limit yazısı ekrana hata olayından önce de düşebilir
  const stop = () => {
    if (!active.delete(to)) return;
    unsubscribe();
    clearInterval(timer);
    pinTermInstance(to, false, "limit");
  };
  const step = async () => {
    const s = useStore.getState();
    if (busy || !s.loaded) return;
    const term = s.terminals.find((x) => x.id === to);
    const agent = agentForTerminal(s.agents, to);
    const old = agentForTerminal(s.agents, from);
    if (old?.state === "error") cut = old.session_id;
    if (!term || term.status !== "running" || Date.now() > until || agent?.state === "running" || agent?.state === "tool") { stop(); return; }
    if (composerState(agent) !== "ready") return;
    // Başka oturum açıldıysa (Codex, ya da kopyalanamayan döküm) sürecek konuşma orada yoktur.
    if (cut === null || agent?.session_id !== cut || hasUnsentInput(to)) { stop(); return; }
    busy = true;
    if (await connectTermInstance(to)) {
      const text = t("Hesap limiti doldu, bu hesapta kaldığın yerden devam et.", "The account limit was reached; continue where you left off on this account.");
      if (usePromptQueue.getState().queues[from]) adoptQueue(from, to); else if (!idle) enqueuePrompt(to, text);
      resumeQueue(to); // gönderimi ve yeniden denemeyi istem kuyruğu yapar
    }
    stop();
  };
  const unsubscribe = useStore.subscribe(() => void step());
  const timer = setInterval(() => void step(), 5_000);
  void step();
}
