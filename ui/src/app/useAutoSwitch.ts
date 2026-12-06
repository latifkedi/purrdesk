// P26: otomatik hesap geçişi açıkken limit dolan çalışan terminal onay beklemeden sıradaki uygun hesapta sürer.
import { useEffect } from "react";
import { isTerminalRateLimited } from "../lib/accounts";
import { shouldSwitchRunning, SWITCH_RUNNING_KEY } from "../lib/p27";
import { useStore } from "../lib/store";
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
      if (isTerminalRateLimited(t, agents.find((a) => a.terminal_id === t.id))) void autoSwitchTerminal(t.id);
    }
  }, [auto, terminals, agents]);
  // P27: kullanım eşiği aşılınca çalışan terminal de geçer — yalnız ajan boştayken (your_turn); eski terminal kapanır
  useEffect(() => {
    if (!running) return;
    for (const t of terminals) {
      if (!shouldSwitchRunning(t, agents.find((a) => a.terminal_id === t.id), accounts, sw, true)) continue;
      void autoSwitchTerminal(t.id).then((opened) => { if (opened) void closeTerminal(t.id); });
    }
  }, [running, terminals, agents, accounts, sw]);
}

/** İzole izleyici: yüksek frekanslı ajan/terminal olayları kök App ağacını yeniden çizmez. */
export function AutoSwitchWatcher(): null {
  useAutoSwitch();
  return null;
}
