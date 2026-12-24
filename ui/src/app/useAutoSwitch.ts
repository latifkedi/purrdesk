// P26: otomatik hesap geçişi açıkken limit dolan çalışan terminal onay beklemeden sıradaki uygun hesapta sürer; ayrı
// ayarla, limit sıfırlanınca aynı terminalde sürmesi kendiliğinden kurulur.
import { useEffect } from "react";
import { isTerminalRateLimited } from "../lib/accounts";
import { boundAgent } from "../lib/agents";
import { shouldSwitchRunning, SWITCH_RUNNING_KEY } from "../lib/p27";
import { useStore } from "../lib/store";
import { autoWaitForLimit, RESUME_AUTO_KEY } from "../terminal/limitWait";
import { carryOn } from "../terminal/carryOn";
import { hasUnsentInput } from "../terminal/terminalInput";
import { autoSwitchTerminal, closeTerminal } from "./actions";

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
      const agent = boundAgent(agents, t.id);
      if (!isTerminalRateLimited(t, agent)) continue;
      // Tur limit hatasıyla yarıda kaldıysa iş öteki hesapta kendiliğinden sürer.
      void autoSwitchTerminal(t.id).then((opened) => { if (opened && agent?.state === "error") carryOn(t.id, opened.id); });
    }
  }, [auto, terminals, agents, accounts, sw]); // hesap boşalınca bekleyen terminal de geçsin
  // P27: kullanım eşiği aşılınca çalışan terminal de geçer — yalnız ajan boştayken (your_turn); eski terminal kapanır
  useEffect(() => {
    if (!running) return;
    for (const t of terminals) {
      if (!shouldSwitchRunning(t, boundAgent(agents, t.id), accounts, sw, true) || hasUnsentInput(t.id)) continue; // yarım yazı eski terminalle kapanmasın
      void autoSwitchTerminal(t.id, true).then((opened) => { if (opened) void closeTerminal(t.id); });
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
