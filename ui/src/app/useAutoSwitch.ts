// P26: otomatik hesap geçişi açıkken limit dolan çalışan terminal onay beklemeden sıradaki uygun hesapta sürer; ayrı
// ayarla, limit sıfırlanınca aynı terminalde sürmesi kendiliğinden kurulur.
import { useEffect } from "react";
import { isLimitCertain, isTerminalRateLimited } from "../lib/accounts";
import { boundAgent } from "../lib/agents";
import { t as tr } from "../lib/dil";
import { shouldSwitchRunning, SWITCH_RUNNING_KEY } from "../lib/p27";
import { useStore } from "../lib/store";
import { autoWaitForLimit, RESUME_AUTO_KEY } from "../terminal/limitWait";
import { carryOn } from "../terminal/carryOn";
import { carryChat } from "../terminal/chatView";
import { beginQueueMove, endQueueMove, usePromptQueue } from "../terminal/promptQueue";
import { hasUnsentInput } from "../terminal/terminalInput";
import { autoSwitchTerminal, closeTerminal } from "./actions";

/** Eşikte geçen boş terminal kapanır, sıradaki istemleri öteki hesapta sürer. Geçiş sürerken orada yeni iş başladıysa kapatılmaz. */
function leaveIdle(from: string, to: string, turns: number): void {
  const old = boundAgent(useStore.getState().agents, from);
  if (hasUnsentInput(from) || (old && (old.state !== "your_turn" || (old.turns_done ?? 0) > turns))) {
    useStore.getState().set({ notice: tr("Hesap değişirken eski terminalde yeni iş başladı; o terminal açık bırakıldı.", "New work started in the old terminal while the account was switching, so that terminal was left open.") });
    return;
  }
  const queue = usePromptQueue.getState().queues[from];
  if (queue && !queue.held) carryOn(from, to, true);
  carryChat(from, to); // sohbet kutusundaki yarım istem kapanan terminalle silinmesin
  void closeTerminal(from);
}

export function useAutoSwitch() {
  const auto = useStore((s) => s.accountSwitch?.auto === true);
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const running = useStore((s) => s.settings[SWITCH_RUNNING_KEY] === true);
  const accounts = useStore((s) => s.accounts);
  const sw = useStore((s) => s.accountSwitch);
  useEffect(() => {
    if (!auto) return;
    for (const t of terminals) {
      if (t.status !== "running" || !t.account_id) continue;
      if (!isLimitCertain(t, boundAgent(agents, t.id), accounts)) continue; // süren tur bir limit yazısı yüzünden bölünmez
      void autoSwitchTerminal(t.id).then((opened) => { if (opened) carryOn(t.id, opened.id); }); // yarıda kalan tur öteki hesapta sürer
    }
  }, [auto, terminals, agents, accounts, sw]); // hesap boşalınca bekleyen terminal de geçsin
  // P27: kullanım eşiği aşılınca çalışan terminal de geçer — yalnız ajan boştayken (your_turn); eski terminal kapanır
  useEffect(() => {
    if (!running) return;
    for (const t of terminals) {
      if (!shouldSwitchRunning(t, boundAgent(agents, t.id), accounts, sw, true) || hasUnsentInput(t.id)) continue; // yarım yazı eski terminalle kapanmasın
      const turns = boundAgent(agents, t.id)?.turns_done ?? 0;
      if (!beginQueueMove(t.id)) continue;
      void autoSwitchTerminal(t.id, true).then((opened) => { if (opened) leaveIdle(t.id, opened.id, turns); }).finally(() => endQueueMove(t.id));
    }
  }, [running, terminals, agents, accounts, sw]);
  const resume = useStore((s) => s.settings[RESUME_AUTO_KEY] === true);
  useEffect(() => {
    if (!resume) return;
    for (const t of terminals) {
      if (t.status === "running" && isTerminalRateLimited(t, boundAgent(agents, t.id))) autoWaitForLimit(t, accounts);
    }
  }, [resume, terminals, agents, accounts]);
}

/** İzole izleyici: yüksek frekanslı ajan/terminal olayları kök App ağacını yeniden çizmez. */
export function AutoSwitchWatcher(): null {
  useAutoSwitch();
  return null;
}
