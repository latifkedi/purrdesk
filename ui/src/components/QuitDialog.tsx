import { useState } from "react";
import { quitAndCloseTerminals } from "../app/actions";
import { cancelQuitAll, quitApp } from "../lib/daemon";
import { useStore } from "../lib/store";
import { Button, Dialog } from "./ui";
import { t } from "../lib/dil";

/** Tepsi "Çık ve terminalleri kapat" onayı: açılırken 5 sn zamanlayıcı iptal edilir; Vazgeç'te de güvenle tekrarlanır. */
export function QuitDialog() {
  const open = useStore((s) => s.quitConfirmOpen);
  const running = useStore((s) => s.terminals.filter((t) => t.status === "running").length);
  const [busy, setBusy] = useState(false);

  const onCancel = () => {
    if (busy) return;
    useStore.getState().set({ quitConfirmOpen: false });
    void cancelQuitAll();
  };

  const onConfirm = () => {
    if (busy) return;
    setBusy(true);
    void quitAndCloseTerminals()
      .catch(() => undefined)
      .finally(() => {
        useStore.getState().set({ quitConfirmOpen: false });
        setBusy(false);
        void quitApp();
      });
  };

  return (
    <Dialog open={open} onClose={onCancel} title={t("Çık ve terminalleri kapat", "Quit and close terminals")}>
      <div className="dialog-body stack">
        <span className="meta">
          Açık {running} terminal ve daemon süreci kapatılacak. Devam etmek istiyor musun?
        </span>
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" disabled={busy} onClick={onCancel}>{t("Vazgeç", "Cancel")}</Button>
        <Button variant="primary" disabled={busy} onClick={onConfirm}>
          {busy ? t("Kapatılıyor…", "Closing…") : "Evet, kapat"}
        </Button>
      </div>
    </Dialog>
  );
}
