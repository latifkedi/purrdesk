// P30 (Ö12): vault'a her yazmadan önce fark önizlemesi; "Onayla" ile yazar, çakışmada ezmez ve güncel farkı gösterir.
// Metinler düz metin düğümü (HTML yorumlanmaz).
import { useCallback, useEffect, useReducer, useRef } from "react";
import { client } from "../app/connection";
import { TR } from "../metin/tr";
import type { VaultEditParams, VaultProposal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { applyParams, DIFF_SIGN, writeReducer } from "../lib/vaultWrite";
import { Button, Dialog } from "./ui";
import { t } from "../lib/dil";

function DiffView({ proposal }: { proposal: VaultProposal }) {
  return (
    <div className="vw-diff" aria-label={t("Fark önizlemesi", "Diff preview")}>
      <div className="meta faint">{TR.yazma.dosya}: <span className="mono">{proposal.path}</span></div>
      <pre className="vw-lines mono">
        {proposal.diff.map((l, i) => (
          <div key={i} className="vw-line" data-op={l.op}
            aria-label={l.op === "del" ? TR.yazma.eski : l.op === "add" ? TR.yazma.yeni : undefined}>
            <span className="vw-sign" aria-hidden="true">{DIFF_SIGN[l.op]}</span>{l.text || " "}
          </div>
        ))}
      </pre>
      {proposal.truncated && <span className="meta faint">{TR.yazma.kesildi}</span>}
    </div>
  );
}

export function VaultWriteDialog({ edit, onClose, onDone }: {
  edit: VaultEditParams | null; onClose(): void; onDone?(): void;
}) {
  const [state, dispatch] = useReducer(writeReducer, { phase: "loading" });
  // Yalnız son isteğin yanıtı işlenir: pencere kapanıp başka düzenlemeyle açıldıysa eskinin farkı ya da "yazıldı"sı görünmez.
  const turn = useRef(0);
  const load = useCallback(() => {
    const mine = ++turn.current;
    if (!edit) return;
    dispatch({ type: "reload" });
    client.request("vault.propose", edit)
      .then((proposal) => { if (mine === turn.current) dispatch({ type: "proposed", proposal }); })
      .catch((e: Error) => mine === turn.current && dispatch({ type: "failed", message: e.message || t("Fark hazırlanamadı", "Could not prepare the diff") }));
  }, [edit]);
  useEffect(load, [load]);
  useEffect(() => () => { turn.current += 1; }, []);

  if (!edit) return null;
  const confirm = () => {
    if (state.phase !== "ready") return;
    dispatch({ type: "apply" });
    const mine = turn.current;
    // Pencere bu arada kapandıysa sonuç görünmez: yazılamadığı üst çubukta söylenir.
    const lost = (why: string) => useStore.getState().set({ notice: why });
    client.request("vault.apply", applyParams(edit, state.proposal))
      .then((result) => {
        if (mine === turn.current) dispatch({ type: "applied", result });
        else if (result.status === "conflict") lost(t("Nota yazılamadı: dosya bu arada değişti. Yeniden dene.", "The note was not updated: the file changed in the meantime. Try again."));
        if (result.status === "written") onDone?.();
      })
      .catch((e: Error) => {
        const message = e.message || t("Yazılamadı", "Could not write");
        if (mine === turn.current) dispatch({ type: "failed", message }); else lost(message);
      });
  };
  const proposal = "proposal" in state ? state.proposal : undefined;
  return (
    <Dialog open onClose={onClose} title={TR.yazma.baslik[edit.kind]} className="vw-dialog">
      <p className="meta" style={{ margin: 0 }}>{TR.yazma.aciklama}</p>
      {state.phase === "loading" && <div className="skeleton" aria-busy="true" aria-label={TR.yazma.hazirlaniyor}><i /><i /></div>}
      {state.phase === "ready" && state.note && <div className="vw-conflict" role="alert">{state.note}</div>}
      {(state.phase === "conflict-gone" || state.phase === "error") && (
        <div className="vw-conflict" role="alert">{state.message}</div>
      )}
      {state.phase === "done" && <div className="vw-done" role="status">{state.message}</div>}
      {proposal && state.phase !== "done" && <DiffView proposal={proposal} />}
      <div className="row vw-actions">
        {state.phase === "done" ? (
          <Button variant="primary" onClick={onClose}>{TR.yazma.kapat}</Button>
        ) : (
          <>
            {(state.phase === "conflict-gone" || state.phase === "error") && <Button onClick={load}>{TR.yazma.yenile}</Button>}
            <Button variant="ghost" onClick={onClose}>{TR.yazma.vazgec}</Button>
            <Button variant="primary" disabled={state.phase !== "ready"} onClick={confirm}>
              {state.phase === "writing" ? TR.yazma.yaziliyor : TR.yazma.onayla}
            </Button>
          </>
        )}
      </div>
    </Dialog>
  );
}
