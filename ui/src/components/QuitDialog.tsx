import { useState } from "react";
import { quitAndCloseTerminals } from "../app/actions";
import { cancelQuitAll, quitApp } from "../lib/daemon";
import { useStore } from "../lib/store";
import { Button, Dialog } from "./ui";
import { t, t as L } from "../lib/dil";
import { useLimitWait } from "../terminal/limitWait";
import { usePromptQueue } from "../terminal/promptQueue";
import { limitWaits, queuedPrompts, usePlainQuit, useQuitRoutines } from "../app/useQuitListener";

/** Yalnız pencerenin belleğinde duran, çıkınca gidecek işler. */
export function MemoryOnly() {
  const waits = useLimitWait(limitWaits);
  const queued = usePromptQueue(queuedPrompts);
  return (
    <>
      {waits > 0 && <span className="meta">{t(`Limit sıfırlanınca sürmesi beklenen ${waits} oturum kendiliğinden sürmez.`, `${waits} session${waits === 1 ? "" : "s"} waiting for the limit to reset will not resume.`)}</span>}
      {queued > 0 && <span className="meta">{t(`Sırada bekleyen ${queued} istem silinir.`, `${queued} queued prompt${queued === 1 ? "" : "s"} will be lost.`)}</span>}
    </>
  );
}

/** Daemon kapanırken kesilecek işler: çalışan rutinler ve yalnız bellekte duranlar. */
export function ShutdownLosses() {
  const routines = useQuitRoutines((s) => s.count);
  return (
    <>
      {routines > 0 && <span className="meta">{t(`Çalışan ${routines} rutin durdurulur.`, `${routines} running routine${routines === 1 ? "" : "s"} will be stopped.`)}</span>}
      <MemoryOnly />
    </>
  );
}

/** Tepsinin düz "Çık"ı: bekleyen istem ya da limit bekleyişi varken sorar. */
export function PlainQuitDialog() {
  const open = usePlainQuit((s) => s.open);
  const close = () => usePlainQuit.setState({ open: false });
  return (
    <Dialog open={open} onClose={close} title={t("Purrdesk'ten çık", "Quit Purrdesk")} tone="ask">
      <div className="dialog-body stack">
        <span className="meta">{t("Terminaller arka planda çalışmayı sürdürür.", "Your terminals keep running in the background.")}</span>
        <MemoryOnly />
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" onClick={close}>{t("Vazgeç", "Cancel")}</Button>
        <Button variant="primary" onClick={() => { close(); void quitApp(); }}>{t("Yine de çık", "Quit anyway")}</Button>
      </div>
    </Dialog>
  );
}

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
    <Dialog open={open} onClose={onCancel} title={t("Çık ve terminalleri kapat", "Quit and close terminals")} tone="ask">
      <div className="dialog-body stack">
        <span className="meta">
          {t(`Açık ${running} terminal ve daemon süreci kapatılacak. Devam etmek istiyor musun?`, `${running} open terminal${running === 1 ? "" : "s"} and the daemon process will be closed. Continue?`)}
        </span>
        <ShutdownLosses />
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" disabled={busy} onClick={onCancel}>{t("Vazgeç", "Cancel")}</Button>
        <Button variant="primary" disabled={busy} onClick={onConfirm}>
          {busy ? t("Kapatılıyor…", "Closing…") : L("Evet, kapat", "Yes, close")}
        </Button>
      </div>
    </Dialog>
  );
}
