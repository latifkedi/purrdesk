// Zamanı gelen rutin hata verince bildirim: önceden yalnız Rutinler sayfası açılınca görülüyordu.
import { bilgi } from "../lib/bildirim";
import { t } from "../lib/dil";
import { sendDesktopNotice } from "../lib/notify";
import type { RoutineFinished } from "../lib/protocol.gen";
import { useStore } from "../lib/store";

/** Gösterilecek metin ya da null. Elle başlatılan sayfada görülür; art arda hatalarda yalnız ilki ve kapanış bildirilir.
 *  Ajan rutininin sonucu bir yanıttır: hatasız bitince de haber verilir. */
export function routineNoticeText(e: RoutineFinished): string | null {
  if (e.trigger === "schedule" && e.status === "ok" && e.action === "agent") return t(`Rutin bitti: ${e.name}. Yanıtı Rutinler sayfasında, geçmişinde.`, `Routine finished: ${e.name}. Its answer is in the history on the Routines page.`);
  if (e.trigger !== "schedule" || (e.status !== "error" && e.status !== "timeout")) return null;
  if (e.disabled) return t(`Rutin kapatıldı: ${e.name}. Art arda ${e.failures} kez hata verdi.`, `Routine turned off: ${e.name}. It failed ${e.failures} times in a row.`);
  if ((e.failures ?? 0) > 1) return null;
  return e.status === "timeout" ? t(`Rutin süresinde bitmedi: ${e.name}`, `Routine ran out of time: ${e.name}`) : t(`Rutin hata verdi: ${e.name}`, `Routine failed: ${e.name}`);
}

export function onRoutineFinished(e: RoutineFinished): void {
  const text = routineNoticeText(e);
  if (!text) return;
  const s = useStore.getState();
  s.set({ notice: e.status === "ok" ? bilgi(text) : text });
  if (s.settings.notifications === false || (document.visibilityState === "visible" && document.hasFocus())) return;
  sendDesktopNotice({ sessionId: `rutin-${e.routine_id}`, state: e.status === "ok" ? "your_turn" : "error", title: "Purrdesk", body: text, terminalId: null, projectId: null },
    () => useStore.getState().go("routines"));
}
