// Ekranda okunan sonuç okunmuş sayılır: pencere odakta, terminal görünür sekmede ve kullanıcı başındayken "sıra sende" ve
// hata işareti kendiliğinden kalkar. İzin isteği kalkmaz: görülmüş olsa da yanıt bekliyordur.
import { useEffect } from "react";
import { isAnyOverlayOpen, useStore } from "../lib/store";
import { focusTerminalAction, liveLayout } from "./actions";

/** Son fare ya da klavye hareketinden bu kadar sonra kullanıcının ekran başında olduğu varsayılmaz. */
export const AWAY_MS = 2 * 60_000;
const ACTIVITY = ["pointermove", "pointerdown", "keydown", "wheel"] as const;

export function useSeenWatcher(): void {
  useEffect(() => {
    let activeAt = 0;
    const asked = new Map<string, number>();
    const check = () => {
      const s = useStore.getState();
      if (s.attention.length === 0) { asked.clear(); return; }
      if (s.view !== "terminals" || document.visibilityState !== "visible" || !document.hasFocus() || isAnyOverlayOpen(s)
        || Date.now() - activeAt > AWAY_MS) return;
      const panes = liveLayout().tabs.find((t) => t.panes.includes(s.terminalId ?? ""))?.panes ?? [];
      for (const x of s.attention) {
        if (x.state === "permission" || !x.terminal_id || !panes.includes(x.terminal_id) || asked.get(x.session_id) === x.since) continue;
        asked.set(x.session_id, x.since);
        focusTerminalAction(x.terminal_id);
      }
    };
    const active = () => { activeAt = Date.now(); check(); };
    for (const n of ACTIVITY) window.addEventListener(n, active, { capture: true, passive: true });
    window.addEventListener("focus", check);
    const stop = useStore.subscribe((s, prev) => {
      if (s.attention !== prev.attention || s.terminalId !== prev.terminalId || s.view !== prev.view || s.settings !== prev.settings) check();
    });
    return () => {
      for (const n of ACTIVITY) window.removeEventListener(n, active, { capture: true });
      window.removeEventListener("focus", check);
      stop();
    };
  }, []);
}
