import { useEffect } from "react";
import { openAgentTarget } from "./actions";
import { attentionGoLabel } from "../lib/agents";
import { orderedProjects } from "../lib/projects";
import { eventCombo, resolveShortcut, shortcutAllowed } from "../lib/shortcuts";
import { isAnyOverlayOpen, nextAttention, useStore } from "../lib/store";
import { useSideMode } from "../components/side/sideMode";
import { isCloseConfirmOpen } from "../terminal/closeGuard";

/** Olay hedefi xterm içindeyse (terminal odakta) true. */
export function inTerminal(target: EventTarget | null): boolean {
  return typeof Element !== "undefined" && target instanceof Element && target.closest(".xterm") !== null;
}

/** Olay hedefi düzenlenebilir bir alansa (input, textarea, select, contenteditable) true. */
export function inEditable(target: EventTarget | null): boolean {
  if (typeof Element === "undefined" || !(target instanceof Element)) return false;
  return target.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']") !== null;
}

/** Genel kısayollar. Terminal paketine ait olanlar (sekme, bölme, yeni/kapat) tabloda var, burada işlenmez. */
export function useShortcuts() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Alt+← terminalde (kabukta sözcük geri) ve yazı alanlarında (imleç) kendi işini yapar; geri gitme yalnız dışarıda.
      if (e.altKey && e.key === "ArrowLeft" && !e.ctrlKey && !e.metaKey && !inTerminal(e.target) && !inEditable(e.target)) {
        e.preventDefault();
        useStore.getState().back();
        return;
      }
      const combo = eventCombo(e);
      const hit = combo && resolveShortcut(combo);
      if (!hit) return;
      const s = useStore.getState();
      const overlayOpen = isAnyOverlayOpen(s) || isCloseConfirmOpen();
      // v0.3: Ctrl+B proje görünümünde yan sütunu, başka yerde sol paneli gizler/gösterir. Odak terminaldeyse
      // dokunulmaz (terminal/keys.ts: tmux/vim/ajan tuşu olarak terminale gider).
      if (hit.id === "aside" && s.view !== "project") {
        if (overlayOpen || inTerminal(e.target)) return;
        useSideMode.getState().toggleHidden();
        e.preventDefault();
        return;
      }
      if (!shortcutAllowed(hit.id, {
        view: s.view, paletteOpen: s.paletteOpen, noteOpen: s.noteOpen, launchOpen: s.launchOpen,
        anyOverlayOpen: overlayOpen,
      })) return;
      if (hit.id === "palette") s.set({ paletteOpen: !s.paletteOpen });
      else if (hit.id === "project") {
        const p = orderedProjects(s.projects, s.settings, Date.now())[(hit.arg ?? 1) - 1];
        if (p) s.go("project", { projectId: p.id });
      } else if (hit.id === "terminal.new") s.set({ launchOpen: true });
      else if (hit.id === "aside") s.set({ asideOpen: !s.asideOpen });
      else if (hit.id === "attention") {
        const activeProj = s.view === "project" || s.view === "terminals" ? s.projectId : null;
        const activeTerm = s.view === "terminals" ? s.terminalId : null;
        // Purrdesk dışında açılmış ve projesi listede olmayan oturuma gidilemez: kısayol onda takılıp kalmasın.
        const reachable = s.attention.filter((x) => attentionGoLabel(x, (id) => s.projects.some((p) => p.id === id)) !== null);
        const item = nextAttention(reachable, activeProj, activeTerm);
        if (!item) return;
        openAgentTarget(item);
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
