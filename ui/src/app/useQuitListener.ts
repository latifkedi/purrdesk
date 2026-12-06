import { useEffect } from "react";
import { cancelQuitAll, quitApp } from "../lib/daemon";
import { useStore } from "../lib/store";
import { quitAndCloseTerminals } from "./actions";

/** Kabuk tepsisinin "Çık ve terminalleri kapat" olayı. Tauri dışında (tarayıcı) sessizce devre dışı. */
export const QUIT_EVENT = "masa://quit-and-close-terminals";

/**
 * Tepsi quit_all olayını işler: açık terminal varsa onay diyaloğu açılır ve Rust'taki
 * 5 sn kör çıkış zamanlayıcısı hemen iptal edilir ki kullanıcı karar verirken uygulama kapanmasın.
 */
export function handleQuitEvent(): void {
  const running = useStore.getState().terminals.filter((t) => t.status === "running").length;
  if (running > 0) {
    useStore.getState().set({ quitConfirmOpen: true });
    void cancelQuitAll();
    return;
  }
  void quitAndCloseTerminals()
    .catch(() => undefined)
    .finally(() => { void quitApp(); });
}

export function useQuitListener() {
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    let stop: (() => void) | undefined;
    let gone = false;
    import("@tauri-apps/api/event")
      .then(({ listen }) => listen(QUIT_EVENT, handleQuitEvent))
      .then((un) => { if (gone) un(); else stop = un; })
      .catch(() => undefined);
    return () => { gone = true; stop?.(); };
  }, []);
}
