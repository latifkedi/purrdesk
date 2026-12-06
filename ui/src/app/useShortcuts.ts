import { useEffect } from "react";
import { openAgentTarget } from "./actions";
import { orderedProjects, readPins } from "../lib/projects";
import { eventCombo, resolveShortcut, shortcutAllowed } from "../lib/shortcuts";
import { nextAttention, useStore } from "../lib/store";
import { useSideMode } from "../components/side/sideMode";

/** Olay hedefi xterm içindeyse (terminal odakta) true. */
export function inTerminal(target: EventTarget | null): boolean {
  return typeof Element !== "undefined" && target instanceof Element && target.closest(".xterm") !== null;
}

/** Genel kısayollar. Terminal paketine ait olanlar (sekme, bölme, yeni/kapat) tabloda var, burada işlenmez. */
export function useShortcuts() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && e.key === "ArrowLeft" && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        useStore.getState().back();
        return;
      }
      const combo = eventCombo(e);
      const hit = combo && resolveShortcut(combo);
      if (!hit) return;
      const s = useStore.getState();
      // v0.3: Ctrl+B proje görünümünde yan sütunu, başka yerde sol paneli gizler/gösterir. Odak terminaldeyse
      // dokunulmaz (terminal/keys.ts: tmux/vim/ajan tuşu olarak terminale gider).
      if (hit.id === "aside" && s.view !== "project") {
        if (s.paletteOpen || s.noteOpen || s.launchOpen || inTerminal(e.target)) return;
        useSideMode.getState().toggleHidden();
        e.preventDefault();
        return;
      }
      if (!shortcutAllowed(hit.id, s)) return;
      if (hit.id === "palette") s.set({ paletteOpen: !s.paletteOpen });
      else if (hit.id === "project") {
        const p = orderedProjects(s.projects, readPins(s.settings), Date.now())[(hit.arg ?? 1) - 1];
        if (p) s.go("project", { projectId: p.id });
      } else if (hit.id === "terminal.new") s.set({ launchOpen: true });
      else if (hit.id === "aside") s.set({ asideOpen: !s.asideOpen });
      else if (hit.id === "attention") {
        const activeProj = s.view === "project" || s.view === "terminals" ? s.projectId : null;
        const activeTerm = s.view === "terminals" ? s.terminalId : null;
        const item = nextAttention(s.attention, activeProj, activeTerm);
        if (!item) return;
        openAgentTarget(item);
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
