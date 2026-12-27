// Diff penceresindeki inceleme notları: satıra ya da dosyaya not yazılır, hepsi tek istem olarak o klasördeki ajana gider.
import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { t } from "../lib/dil";
import { copyText } from "../lib/buildInfo";
import type { WorktreeInfo } from "../lib/protocol.gen";
import { MAX_NOTES, makeNote, readNotes, reviewPrompt, targetLabel } from "../lib/reviewNotes";
import type { NoteTarget, ReviewNote } from "../lib/reviewNotes";
import { useStore } from "../lib/store";
import { agentIn, sendProblem, sendToAgent } from "../terminal/agentSend";
import { Button, Icon } from "./ui";

/** Eklenmemiş not metni (klasör başına, bellekte): pencere kapanıp açılınca kaybolmaz. */
const drafts = new Map<string, string>();

export function ReviewNotes({ w, terminalId, target, notes, onTarget, onNotes }: {
  w: WorktreeInfo; terminalId?: string; target: NoteTarget | null; notes: ReviewNote[]; onTarget(t: NoteTarget | null): void; onNotes(n: ReviewNote[]): void;
}) {
  const [text, setTextState] = useState(() => drafts.get(w.path) ?? "");
  const setText = (v: string) => { setTextState(v); if (v) drafts.set(w.path, v); else drafts.delete(w.path); };
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; bad: boolean } | null>(null);
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const agent = agentIn(w, terminals, agents, terminalId);
  const say = (msg: string, bad = false) => setStatus({ text: msg, bad });
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (!target || !text.trim()) return;
    if (notes.length >= MAX_NOTES) { say(t(`En çok ${MAX_NOTES} not. Önce bunları gönder.`, `At most ${MAX_NOTES} notes. Send these first.`), true); return; }
    onNotes([...notes, makeNote(target, text)]);
    setText("");
    setStatus(null);
    onTarget(null);
  };
  const send = async () => {
    if (!agent) return;
    setBusy(true);
    const sent = new Set(notes.map((n) => n.id));
    const result = await sendToAgent(agent, reviewPrompt(notes));
    setBusy(false);
    const problem = sendProblem(result);
    if (problem) { say(problem, true); return; }
    onNotes(readNotes(w.path).filter((n) => !sent.has(n.id))); // gönderim sürerken eklenen not kalır
    say(result === "queued" ? t("Ajan çalışıyor; notlar sıraya alındı.", "The agent is working; the notes are queued.") : t("Notlar ajana gönderildi.", "The notes were sent to the agent."));
  };
  // Başka satıra tıklanınca yazılan metin kalır, odak kutuya döner.
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (target) input.current?.focus(); }, [target]);
  if (!target && notes.length === 0 && !status) return null;
  return (
    <div className="wtd-act wtd-notes" role="group" aria-label={t("İnceleme notları", "Review notes")}>
      {target && (
        <form className="wtd-note-form" onSubmit={add}>
          <span className="meta mono" title={target.code || undefined}>{targetLabel(target)}</span>
          <input ref={input} className="input" value={text} maxLength={1000} autoComplete="off" aria-label={t("Ajana not", "Note to the agent")}
            placeholder={t("Ajana not: ne değişsin?", "Note to the agent: what should change?")}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onTarget(null); } }} />
          <Button type="submit" disabled={!text.trim()}>{t("Not ekle", "Add note")}</Button>
          <Button variant="ghost" onClick={() => onTarget(null)}>{t("Vazgeç", "Cancel")}</Button>
        </form>
      )}
      {notes.length > 0 && (
        <>
          <ul className="wtd-note-list">
            {notes.map((n) => (
              <li key={n.id}>
                <span className="meta mono">{targetLabel(n)}</span><span>{n.text}</span>
                <button type="button" className="btn" data-variant="ghost" aria-label={t(`${targetLabel(n)} notunu sil`, `Delete the note on ${targetLabel(n)}`)}
                  onClick={() => onNotes(notes.filter((x) => x.id !== n.id))}><Icon as={X} size={13} /></button>
              </li>
            ))}
          </ul>
          {agent && <Button variant="primary" disabled={busy} onClick={() => void send()}>{t(`${notes.length} notu ajana gönder`, notes.length === 1 ? "Send 1 note to the agent" : `Send ${notes.length} notes to the agent`)}</Button>}
          <Button variant={agent ? "ghost" : "default"} onClick={() => void copyText(reviewPrompt(notes)).then((ok) => say(ok ? t("Notlar kopyalandı.", "Notes copied.") : t("Panoya kopyalanamadı.", "Could not copy to the clipboard."), !ok))}>{t("Notları kopyala", "Copy notes")}</Button>
          {!agent && <span className="meta faint">{t("Bu klasörde açık ajan yok.", "No agent is open in this folder.")}</span>}
        </>
      )}
      {status && <span className={status.bad ? "meta error-text" : "meta"} role={status.bad ? "alert" : "status"}>{status.text}</span>}
    </div>
  );
}
