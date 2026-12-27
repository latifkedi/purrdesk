import { useEffect } from "react";
import { create } from "zustand";
import { cancelQuitAll, quitApp } from "../lib/daemon";
import { useStore } from "../lib/store";
import { quitAndCloseTerminals } from "./actions";
import { client } from "./connection";
import { useLimitWait } from "../terminal/limitWait";
import { usePromptQueue } from "../terminal/promptQueue";

/** Kabuk tepsisinin "Çık ve terminalleri kapat" olayı. Tauri dışında (tarayıcı) sessizce devre dışı. */
export const QUIT_EVENT = "masa://quit-and-close-terminals";

/** Çıkışta kesilecek, o an çalışan rutin sayısı (onay penceresinde yazar). */
export const useQuitRoutines = create<{ count: number }>(() => ({ count: 0 }));

export async function countRunningRoutines(): Promise<number> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const limit = new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), 1000); }); // kabuk 5 sn sonra kendisi çıkar
  try {
    const res = await Promise.race([client.request("routines.list", {}), limit]);
    return (res?.routines ?? []).filter((r) => r.running).length;
  } catch {
    return 0;
  } finally {
    clearTimeout(timer);
  }
}

/** Onay açılırken kesilecek rutinleri sayar; bilgi sonradan gelir, onay beklemez. */
export function refreshQuitRoutines(): void {
  useQuitRoutines.setState({ count: 0 });
  void countRunningRoutines().then((count) => useQuitRoutines.setState({ count }));
}

/**
 * Tepsi quit_all olayını işler: açık terminal ya da çalışan rutin varsa onay diyaloğu açılır ve Rust'taki
 * 5 sn kör çıkış zamanlayıcısı hemen iptal edilir ki kullanıcı karar verirken uygulama kapanmasın.
 */
export function handleQuitEvent(): void {
  const running = useStore.getState().terminals.filter((t) => t.status === "running").length;
  const confirm = () => {
    useStore.getState().set({ quitConfirmOpen: true });
    void cancelQuitAll();
  };
  useQuitRoutines.setState({ count: 0 });
  if (running > 0) confirm();
  void countRunningRoutines().then((count) => {
    useQuitRoutines.setState({ count });
    if (running > 0) return;
    if (count > 0) { confirm(); return; }
    void quitAndCloseTerminals()
      .catch(() => undefined)
      .finally(() => { void quitApp(); });
  });
}

/** Tepsinin düz "Çık" olayı: terminaller arka planda sürer, ama yalnız bu pencerenin belleğindeki işler gider. */
export const PLAIN_QUIT_EVENT = "masa://quit";
export const usePlainQuit = create<{ open: boolean }>(() => ({ open: false }));

export const queuedPrompts = (s: ReturnType<typeof usePromptQueue.getState>) => Object.values(s.queues).reduce((n, q) => n + q.items.length, 0);
export const limitWaits = (s: ReturnType<typeof useLimitWait.getState>) => Object.values(s.waits).filter((w) => !w.problem).length;

/** Bekleyen istem ya da limit bekleyişi varsa kabuğun çıkışını durdurup sorar, yoksa hemen çıkar. */
export function handlePlainQuit(): void {
  if (queuedPrompts(usePromptQueue.getState()) + limitWaits(useLimitWait.getState()) === 0) { void quitApp(); return; }
  usePlainQuit.setState({ open: true });
  void cancelQuitAll();
}

export function useQuitListener() {
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    let stop: (() => void) | undefined;
    let gone = false;
    import("@tauri-apps/api/event")
      .then(({ listen }) => Promise.all([listen(QUIT_EVENT, handleQuitEvent), listen(PLAIN_QUIT_EVENT, handlePlainQuit)]))
      .then((uns) => { stop = () => uns.forEach((un) => un()); if (gone) stop(); })
      .catch(() => undefined);
    return () => { gone = true; stop?.(); };
  }, []);
}
