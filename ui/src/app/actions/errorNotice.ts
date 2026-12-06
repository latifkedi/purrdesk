// Kullanıcı aksiyonlarında oluşan hataları üst çubuk bildirim alanına yazar.
import { useStore } from "../../lib/store";

export function notifyActionError(err: unknown, fallback: string): void {
  const msg = err instanceof Error && err.message.trim() ? err.message.trim() : fallback;
  useStore.getState().set({ notice: msg });
}
