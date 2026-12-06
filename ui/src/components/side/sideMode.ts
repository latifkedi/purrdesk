// v0.3 sol panel durumu: tam / yalnız ikon / gizli. Kalıcı kaynak localStorage (ilk boyamada okunur, yanıp sönme yok);
// her erişim try/catch: özel kipte ya da depolama kapalıyken yalnız bu oturumda tutulur.
import { create } from "zustand";

export type SideMode = "full" | "rail" | "hidden";
export const SIDE_MODE_KEY = "masa.side";

export function parseSideMode(v: unknown): SideMode | null {
  return v === "full" || v === "rail" || v === "hidden" ? v : null;
}

function readSideMode(): SideMode {
  try {
    return parseSideMode(typeof localStorage === "undefined" ? null : localStorage.getItem(SIDE_MODE_KEY)) ?? "full";
  } catch {
    return "full";
  }
}

function writeSideMode(mode: SideMode): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(SIDE_MODE_KEY, mode);
  } catch {
    /* depolama kapalı: yalnız bu oturumda */
  }
}

/** Ctrl+B: gizliyse son görünür duruma döner, değilse gizler. Ok düğmesi tam ↔ ikon arasında geçer. */
export function nextOnToggle(mode: SideMode, lastVisible: Exclude<SideMode, "hidden">): SideMode {
  return mode === "hidden" ? lastVisible : "hidden";
}

interface SideModeState {
  mode: SideMode;
  lastVisible: Exclude<SideMode, "hidden">;
  setMode(mode: SideMode): void;
  toggleHidden(): void;
  toggleRail(): void;
}

const initialMode = readSideMode();

export const useSideMode = create<SideModeState>((set, get) => ({
  mode: initialMode,
  lastVisible: initialMode === "rail" ? "rail" : "full",
  setMode: (mode) => {
    writeSideMode(mode);
    set((s) => ({ mode, lastVisible: mode === "hidden" ? s.lastVisible : mode }));
  },
  toggleHidden: () => get().setMode(nextOnToggle(get().mode, get().lastVisible)),
  toggleRail: () => get().setMode(get().mode === "full" ? "rail" : "full"),
}));
