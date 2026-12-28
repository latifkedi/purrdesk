// Canlı ajan/süreç çalışan terminal kapatma onay diyaloğu (madde 4).
import { useEffect, useState } from "react";
import { Button, Dialog } from "../components/ui";
import { useStore } from "../lib/store";
import { TR } from "../metin/tr";
import {
  cancelCloseConfirm, confirmCloseNow, reconcileCloseConfirm, useCloseConfirm,
} from "./closeGuard";
import type { CloseConfirmState } from "./closeGuard";
import "./terminalClose.css";

function CloseConfirmBody({ req }: { req: CloseConfirmState }) {
  const [dontAsk, setDontAsk] = useState(false);
  const single = req.live.length === 1;
  const title = single
    ? TR.terminal.kapatOnayBaslik(req.live[0].label)
    : TR.terminal.kapatOnayCokluBaslik(req.live.length);
  const bodyText = single ? TR.terminal.kapatOnayMetin : TR.terminal.kapatOnayCokluMetin;

  return (
    <Dialog open onClose={cancelCloseConfirm} title={title} tone="ask" className="term-close-dialog">
      <div className="dialog-body stack">
        <span className="meta">{bodyText}</span>
        {!single && (
          <ul className="close-confirm-list" aria-label={TR.terminal.kapatOnayCokluMetin}>
            {req.live.map((item) => (
              <li key={item.id} className="meta">{item.label}</li>
            ))}
          </ul>
        )}
        <label className="close-confirm-check">
          <input type="checkbox" checked={dontAsk} onChange={(e) => setDontAsk(e.target.checked)} />
          <span className="meta">{TR.terminal.birDahaSorma}</span>
        </label>
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" onClick={cancelCloseConfirm}>{TR.terminal.vazgec}</Button>
        <Button variant="primary" onClick={() => void confirmCloseNow(dontAsk)}>{TR.terminal.kapatOnayla}</Button>
      </div>
    </Dialog>
  );
}

export function TerminalCloseDialog() {
  const req = useCloseConfirm();
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const browserPages = useStore((s) => s.browserPages);
  const quitConfirmOpen = useStore((s) => s.quitConfirmOpen);

  // Diyalog açıkken hedef terminal kendiliğinden çıkarsa veya genel çıkış onayı açılırsa bayat uyarı kalmasın.
  useEffect(() => {
    reconcileCloseConfirm(terminals, agents, browserPages, quitConfirmOpen);
  }, [terminals, agents, browserPages, quitConfirmOpen]);

  // Sayfadan ayrılınca onaylanmamış kapatma iptal edilir (canlı ajan kazara kapatılmaz).
  useEffect(() => () => { cancelCloseConfirm(); }, []);

  if (!req || req.live.length === 0) return null;
  return <CloseConfirmBody key={req.paneIds.join(",")} req={req} />;
}
