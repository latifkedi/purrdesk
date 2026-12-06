// Kontrol soketi ile depoyu bağlar.
import { getDaemonInfo } from "../lib/daemon";
import { useStore } from "../lib/store";
import { ControlClient } from "../lib/socket";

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
      useStore.getState().pushEvent(name, data);
      if (name === "ideas.changed" && typeof window !== "undefined" && typeof CustomEvent === "function") {
        window.dispatchEvent(new CustomEvent("masa:ideas.changed", { detail: data }));
      }
    },
    onHello: (r) => useStore.getState().set({ daemonVersion: { daemon: r.daemon_version, protocol: r.protocol_version } }),
    onPort: (port) => {
      if (useStore.getState().daemonPort !== port) useStore.getState().set({ daemonPort: port });
    },
  },
);
