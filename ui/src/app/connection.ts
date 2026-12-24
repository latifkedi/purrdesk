// Kontrol soketi ile depoyu bağlar.
import { getDaemonInfo } from "../lib/daemon";
import { useStore } from "../lib/store";
import { ControlClient } from "../lib/socket";
import type { RoutineFinished } from "../lib/protocol.gen";
import { onRoutineFinished } from "./routineNotice";

export const client = new ControlClient(
  () => getDaemonInfo((startError) => {
    if (useStore.getState().startError !== startError) useStore.getState().set({ startError });
  }),
  {
    onState: (state, detail) => {
      // bağlantı koptu: eski daemon sürümü Ayarlar'da kalmasın ("bağlantı yok"); hello yeniden doldurur
      if (state !== "online" && useStore.getState().daemonVersion !== null) useStore.getState().set({ daemonVersion: null });
      useStore.getState().setConn(state, detail);
    },
    onSnapshot: (snap) => useStore.getState().setSnapshot(snap),
    onEvent: (name, data) => {
      if (name === "routine.finished") onRoutineFinished(data as RoutineFinished);
      else useStore.getState().pushEvent(name, data);
    },
    onHello: (r) => useStore.getState().set({ daemonVersion: { daemon: r.daemon_version, protocol: r.protocol_version } }),
    onPort: (port) => {
      if (useStore.getState().daemonPort !== port) useStore.getState().set({ daemonPort: port });
    },
  },
);
