// Sohbet görünümünde izin isteği. Soru ve seçenekler terminal ekranından olduğu gibi okunur; yanıt, terminalde istenen
// seçenek işaretlendiği görülmeden gitmez (termPool.answerChoice). Okunamayan soruda yanıt terminalde verilir.
import { useEffect, useRef, useState } from "react";
import { ShieldQuestion, SquareTerminal } from "lucide-react";
import { Icon } from "../components/ui";
import { shown } from "../lib/diff";
import { t } from "../lib/dil";
import { EditDiff } from "./ChatSteps";
import { stepName } from "./toolSteps";
import type { ToolCall } from "./chatView";
import { answerChoice, screenChoice } from "./termPool";
import type { TermChoice } from "./termChoice";

const READ_MS = 400;
/** Düğmeler tam tıklama anında imlecin altına gelmesin: yeni soru bu kadar süre basılamaz. */
const ARM_MS = 500;
/** Seçince terminalde yazı bekleyen seçenekler (Claude'un sorusunda): orada yazılır. */
const WRITES = /^(?:type something|chat about this|other\b)/i;

/** call: dökümdeki yanıtsız adım (çıkarım); full: onun girdisinin tamamı. Terminal kutusu okunabiliyorsa o esastır. */
export function ChatPermission({ terminalId, asking, call, full, onShowTerminal, onNote }: {
  /** Ajan durumu "izin bekliyor" değil ama kendi soru aracı açık: soru ekranda okunana kadar kart çıkmaz. */
  asking: boolean;
  terminalId: string; call: ToolCall | undefined; full: string; onShowTerminal(): void; onNote(text: string): void;
}) {
  const [choice, setChoice] = useState<TermChoice | null>(null);
  const [armed, setArmed] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const read = () => {
      const c = screenChoice(terminalId);
      setChoice((prev) => (prev?.key === c?.key && prev?.selected === c?.selected ? prev : c));
    };
    read();
    const h = setInterval(read, READ_MS);
    return () => { alive.current = false; clearInterval(h); };
  }, [terminalId]);
  const key = choice?.key ?? "";
  useEffect(() => {
    if (!key) return;
    const h = setTimeout(() => setArmed(key), ARM_MS);
    return () => clearTimeout(h);
  }, [key]);
  const answer = (i: number) => {
    if (!choice || busy || armed !== choice.key) return;
    if (WRITES.test(choice.options[i])) { onShowTerminal(); return; }
    setBusy(true);
    onNote("");
    void answerChoice(terminalId, choice.key, i, asking).then((r) => {
      if (r !== "sent") onNote(r === "changed"
        ? t("Soru terminalde değişti; yanıt gönderilmedi. Yeni soruya bak.", "The question changed in the terminal; no answer was sent. Check the new question.")
        : t("Yanıt gönderilemedi; terminalde yanıtla.", "The answer could not be sent; answer it in the terminal."));
      // Yanıt gittiyse durum değişene kadar ikinci tıklama yapılamaz.
      setTimeout(() => { if (alive.current) setBusy(false); }, r === "sent" ? 2500 : 0);
    });
  };
  if (asking && !choice) return null;
  const context = choice?.context?.length ? choice.context : null;
  // Fark yalnız terminaldeki istek gerçekten o dosyayı anıyorsa gösterilir: paralel adımlarda başka adımın farkı çıkmasın.
  const about = choice ? [choice.question, ...(choice.context ?? [])].join(" ") : "";
  const edits = call?.edits?.filter((e) => !choice || about.includes(e.path.split(/[\\/]/).pop() ?? e.path));
  return (
    <div className="chat-perm" role="group" aria-label={asking ? t("Ajanın sorusu", "Question from the agent") : t("İzin isteği", "Permission request")} data-asking={asking || undefined} data-readable={choice ? "true" : undefined}>
      <div className="chat-perm-top">
        <Icon as={ShieldQuestion} size={16} />
        <span role="status">{choice ? shown(choice.question) : t("Ajan izin bekliyor. Onayı terminalde ver.", "The agent is waiting for permission. Answer it in the terminal.")}</span>
        <button type="button" className="btn" data-variant={choice ? "ghost" : undefined} onClick={onShowTerminal}><Icon as={SquareTerminal} size={13} />{t("Terminale geç", "Go to terminal")}</button>
      </div>
      {asking && !context ? null : edits?.length
        ? edits.map((e, i) => <EditDiff key={i} edit={e} startOpen={edits.length === 1} />)
        : context
        ? <pre className="chat-perm-call mono" tabIndex={0}>{context.map((l) => shown(l)).join("\n")}</pre>
        : call && <pre className="chat-perm-call mono" tabIndex={0}><b>{stepName(call.name)}</b>{full ? `\n${full.split("\n").map((l) => shown(l)).join("\n")}` : ""}</pre>}
      {choice && (
        <ol className="chat-perm-options" aria-label={t("Terminaldeki seçenekler", "Options in the terminal")}>
          {choice.options.map((o, i) => (
            <li key={i}>
              <button type="button" className="chat-perm-option" disabled={busy || armed !== choice.key} onClick={() => answer(i)}>
                <kbd>{i + 1}</kbd><span>{shown(o)}{WRITES.test(o) ? t(" (terminalde yazılır)", " (typed in the terminal)") : ""}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
