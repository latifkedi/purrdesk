// "Hızlı not (Vault inbox)": vault'taki inbox.md dosyasına tek satır ekler (inbox.append, plan K20).
import { useState } from "react";
import { client } from "../app/connection";
import { useStore } from "../lib/store";
import { Button, Dialog, Input } from "./ui";
import { t } from "../lib/dil";

export function NoteDialog() {
  const open = useStore((s) => s.noteOpen);
  const close = () => useStore.getState().set({ noteOpen: false });
  return (
    <Dialog open={open} onClose={close} title={t("Hızlı not (Vault inbox)", "Quick note (vault inbox)")}>
      <NoteForm onDone={close} />
    </Dialog>
  );
}

/** Esc ya da dışarı tıklama yarım notu silmesin: pencere yeniden açılınca kaldığı yerden sürer. */
let draft = "";

function NoteForm({ onDone }: { onDone(): void }) {
  const [text, setText] = useState(draft);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    setBusy(true);
    try {
      await client.request("inbox.append", { text: text.trim() });
      draft = "";
      onDone();
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit}>
      <div className="dialog-body stack">
        <span className="meta faint">
          {t("Vault inbox dosyasına tek satır ekler.", "Adds one line to the vault inbox file.")}
        </span>
        <Input aria-label={t("Not metni", "Note text")} placeholder={t("Vault inbox için tek satır not", "One-line note for the vault inbox")} value={text} onChange={(e) => { draft = e.target.value; setText(draft); }} />
        {error && <span className="meta error-text" role="alert">{t("Kaydedilemedi", "Could not save")}: {error}</span>}
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" onClick={() => { draft = ""; onDone(); }}>{t("Vazgeç", "Cancel")}</Button>
        <Button variant="primary" type="submit" disabled={busy || !text.trim()}>{t("Kaydet", "Save")}</Button>
      </div>
    </form>
  );
}
