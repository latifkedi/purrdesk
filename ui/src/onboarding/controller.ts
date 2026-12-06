// Ayarlar'daki "Tanıtımı yeniden oynat" / "Rehberi yeniden başlat" düğmeleri ile Onboarding bileşeni arasındaki küçük köprü.
import { useSyncExternalStore } from "react";

interface Requests { intro: number; tour: number }
let state: Requests = { intro: 0, tour: 0 };
const listeners = new Set<() => void>();

const bump = (k: keyof Requests) => {
  state = { ...state, [k]: state[k] + 1 };
  listeners.forEach((l) => l());
};

export const requestIntroReplay = () => bump("intro");
export const requestTourStart = () => bump("tour");

export function useOnboardingRequests(): Requests {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => state,
    () => state,
  );
}
