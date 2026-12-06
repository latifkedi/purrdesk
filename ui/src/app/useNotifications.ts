// Canlı bildirim izleyici ve Tauri bildirim tıklama dinleyicisi.
import { useEffect, useRef } from "react";
import { openAgentTarget } from "./actions";
import { createNotificationController, sendDesktopNotice } from "../lib/notify";
import { useStore } from "../lib/store";

export const NOTIFICATION_CLICK_EVENT = "masa://notification-click";

interface NoticeClickPayload {
  sessionId?: string | null;
  terminalId?: string | null;
  projectId?: string | null;
}

export function useNotificationWatcher() {
  const loaded = useStore((s) => s.loaded);
  const agents = useStore((s) => s.agents);
  const attention = useStore((s) => s.attention);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const seededRef = useRef(false);

  const ctrlRef = useRef<ReturnType<typeof createNotificationController> | null>(null);
  if (ctrlRef.current === null) {
    ctrlRef.current = createNotificationController({
      isFocused: () => document.visibilityState === "visible" && document.hasFocus(),
      emit: (notice) => {
        sendDesktopNotice(notice, (n) => {
          openAgentTarget({ terminal_id: n.terminalId, project_id: n.projectId });
        });
      },
    });
  }

  useEffect(() => {
    const ctrl = ctrlRef.current;
    if (!ctrl) return;
    if (!loaded) {
      seededRef.current = false;
      ctrl.reset();
      return;
    }
    if (!seededRef.current) {
      seededRef.current = true;
      ctrl.seed(agents, attention);
      return;
    }
    ctrl.evaluate({ agents, attention, projects, settings });
  }, [loaded, agents, attention, projects, settings]);

  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    let stop: (() => void) | undefined;
    let gone = false;
    import("@tauri-apps/api/event")
      .then(({ listen }) =>
        listen<NoticeClickPayload>(NOTIFICATION_CLICK_EVENT, (ev) => {
          const payload = ev.payload ?? {};
          openAgentTarget({
            terminal_id: payload.terminalId ?? null,
            project_id: payload.projectId ?? null,
          });
        }),
      )
      .then((un) => {
        if (gone) un();
        else stop = un;
      })
      .catch(() => undefined);
    return () => {
      gone = true;
      stop?.();
    };
  }, []);
}

/** İzole izleyici: ajan/dikkat olayları kök App ağacını yeniden çizmez. */
export function NotificationWatcher(): null {
  useNotificationWatcher();
  return null;
}
