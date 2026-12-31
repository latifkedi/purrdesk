// Sohbet görünümünde izin isteği. Soru ve seçenekler terminal ekranından olduğu gibi okunur; yanıt, terminalde istenen
// seçenek işaretlendiği görülmeden gitmez (termPool.answerChoice). Okunamayan soruda yanıt terminalde verilir.
import { useEffect, useMemo, useRef, useState } from "react";
import { ShieldQuestion, SquareTerminal } from "lucide-react";
import { Icon } from "../components/ui";
import { shown } from "../lib/diff";
import { t } from "../lib/dil";
import { EditDiff } from "./ChatSteps";
import { editView, stepName } from "./toolSteps";
import type { ToolCall } from "./chatView";
import { answerChoice, pollChoice, screenAsks, screenDialog } from "./termPool";
import { sameEdit, type TermChoice } from "./termChoice";

const READ_MS = 400;
/** Düğmeler tam tıklama anında imlecin altına gelmesin: yeni soru bu kadar süre basılamaz. */
const ARM_MS = 500;
/** Seçince terminalde yazı bekleyen seçenekler (Claude'un sorusunda): orada yazılır. */
const WRITES = /^(?:type something|chat about this|other\b)/i;

/** call: dökümdeki yanıtsız adım (çıkarım); full: onun girdisinin tamamı. Terminal kutusu okunabiliyorsa o esastır. */
export function ChatPermission({ terminalId, asking, quiet = false, call, full, onShowTerminal, onNote }: {
  /** Ajan durumu "izin bekliyor" değil ama kendi soru aracı açık: soru ekranda okunana kadar kart çıkmaz. */
  asking: boolean;
  /** Ajan boşta: yalnız terminalde gerçekten açık bir pencere varsa (`/model`, ayarlar, sorusu) kart çıkar. */
  quiet?: boolean;
  terminalId: string; call: ToolCall | undefined; full: string; onShowTerminal(): void; onNote(text: string): void;
}) {
  const [choice, setChoice] = useState<TermChoice | null>(null);
  const [locked, setLocked] = useState(false);
  /** Ekranda soru var ama okunamıyor (çoklu seçim, giriş yöntemi…): terminale yönlendirilir. */
  const [unread, setUnread] = useState(false);
  const [armed, setArmed] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false); // çift tıklamada ikinci basış, çizimi beklemeden burada durur
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    let blind = 0;
    const read = () => {
      const { choice: seen, locked: l } = pollChoice(terminalId);
      const c = quiet && !screenDialog(terminalId) ? null : seen;
      setLocked(l);
      setChoice((prev) => (prev?.key === c?.key && prev?.selected === c?.selected ? prev : c));
      // Tek okuma yarım çizilmiş ekran olabilir.
      blind = !c && (quiet ? screenDialog : screenAsks)(terminalId) ? blind + 1 : 0;
      setUnread(blind >= 3);
    };
    read();
    const h = setInterval(read, READ_MS);
    return () => { alive.current = false; clearInterval(h); };
  }, [terminalId, quiet]);
  const key = choice?.key ?? "";
  useEffect(() => {
    if (!key) return;
    const h = setTimeout(() => setArmed(key), ARM_MS);
    return () => clearTimeout(h);
  }, [key]);
  const answer = (i: number) => {
    if (!choice || sending.current || locked || armed !== choice.key) return;
    if (WRITES.test(choice.options[i])) { onShowTerminal(); return; }
    sending.current = true;
    setBusy(true);
    onNote("");
    void answerChoice(terminalId, choice.key, i, asking).then((r) => {
      if (r !== "sent") onNote(r === "changed"
        ? t("Soru terminalde değişti; yanıt gönderilmedi. Yeni soruya bak.", "The question changed in the terminal; no answer was sent. Check the new question.")
        : t("Yanıt gönderilemedi; terminalde yanıtla.", "The answer could not be sent; answer it in the terminal."));
      // Yanıt gittiyse kart kilitli kalır (pollChoice): aynı soru ekrandan kalkmadan ikinci onay yazılamaz.
      sending.current = false;
      if (!alive.current) return;
      if (r === "sent") setLocked(true);
      setBusy(false);
    });
  };
  // Fark yalnız terminalde sorulanla satır satır aynıysa gösterilir: paralel ya da art arda adımda başkasının farkı çıkmasın.
  const edits = useMemo(() => {
    const all = call?.edits;
    if (!choice || !all) return all;
    return all.every((e) => sameEdit(choice, e.path, editView(e).rows.filter((r) => r.kind === "add" || r.kind === "del").map((r) => r.text))) ? all : undefined;
  }, [choice, call]);
  if (asking && !choice && !unread) return null;
  const context = choice?.context?.length ? choice.context : null;
  // Neye onay verildiği görünmüyorsa düğme çıkmaz: dökümdeki son adım yalnız tahmindir (paralel adımda yanlış olabilir).
  const clear = asking || context !== null || edits?.length === 1;
  return (
    <div className="chat-perm" role="group" aria-label={asking ? t("Ajanın sorusu", "Question from the agent") : t("İzin isteği", "Permission request")} data-asking={asking || undefined} data-readable={choice ? "true" : undefined}>
      <div className="chat-perm-top">
        <Icon as={ShieldQuestion} size={16} />
        <span role="status">{choice ? shown(choice.question) : asking
          ? t("Ajanın terminalde açık bir sorusu ya da penceresi var; burada gösterilemiyor. Terminalde yanıtla ya da kapat.", "The agent has a question or window open in the terminal that can't be shown here. Answer or close it there.")
          : t("Ajan izin bekliyor. Onayı terminalde ver.", "The agent is waiting for permission. Answer it in the terminal.")}</span>
        <button type="button" className="btn" data-variant={choice ? "ghost" : undefined} onClick={onShowTerminal}><Icon as={SquareTerminal} size={13} />{t("Terminale geç", "Go to terminal")}</button>
      </div>
      {asking && !context ? null : edits?.length
        ? edits.map((e, i) => <EditDiff key={i} edit={e} startOpen={edits.length === 1} />)
        : context
        ? <pre className="chat-perm-call mono" tabIndex={0}>{context.map((l) => shown(l)).join("\n")}</pre>
        : call && <pre className="chat-perm-call mono" tabIndex={0}><b>{stepName(call.name)}</b>{full ? `\n${full.split("\n").map((l) => shown(l)).join("\n")}` : ""}</pre>}
      {choice && !clear && <p className="meta">{t("İsteğin tamamı terminal ekranına sığmıyor; neyi onayladığını görmek için terminalde yanıtla.", "The whole request does not fit the terminal screen; answer it in the terminal so you can see what you approve.")}</p>}
      {choice && clear && (
        <ol className="chat-perm-options" aria-label={t("Terminaldeki seçenekler", "Options in the terminal")}>
          {choice.options.map((o, i) => (
            <li key={i}>
              <button type="button" className="chat-perm-option" disabled={busy || locked || armed !== choice.key} onClick={() => answer(i)}>
                <kbd>{i + 1}</kbd><span>{shown(o)}{WRITES.test(o) ? t(" (terminalde yazılır)", " (typed in the terminal)") : ""}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
      {locked && <p className="meta" role="status">{t("Yanıt gönderildi, ajan işliyor…", "Answer sent, the agent is processing it…")}</p>}
    </div>
  );
}
