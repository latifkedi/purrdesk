// Limit dolan oturumu sıfırlanma saatinde aynı terminalde sürdürme düğmesi.
import { useEffect, useState } from "react";
import { clockText } from "../lib/accounts";
import { t } from "../lib/dil";
import type { Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { declineLimitWait, limitResetAt, useLimitWait, waitForLimit } from "../terminal/limitWait";
import { Button } from "./ui";

export function LimitResume({ terminal }: { terminal: Terminal }) {
  const accounts = useStore((s) => s.accounts);
  const wait = useLimitWait((s) => s.waits[terminal.id]);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const h = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(h);
  }, []);
  if (wait) {
    return (
      <>
        {wait.problem ? <span className="meta error-text" role="alert">{wait.problem}</span>
          : <span className="meta" role="status">{t(`${clockText(wait.at, now)} sonrasında kendiliğinden sürecek`, `Resumes by itself after ${clockText(wait.at, now)}`)}</span>}
        <Button variant="ghost" onClick={() => declineLimitWait(terminal.id)}>{wait.problem ? t("Tamam", "OK") : t("Vazgeç", "Cancel")}</Button>
      </>
    );
  }
  const at = limitResetAt(terminal, accounts);
  if (at === null) return null;
  return (
    <Button onClick={() => { waitForLimit(terminal.id, at); }}
      title={t("Limit sıfırlanınca sıradaki istem (yoksa \"kaldığın yerden devam et\") bu terminale yazılır. Purrdesk açık kalmalı.",
        "When the limit resets, the next queued prompt (or \"continue where you left off\") is typed into this terminal. Purrdesk must stay open.")}>
      {at <= now ? t("Limit sıfırlandı, sürdür", "The limit has reset, resume")
        : t(`Sıfırlanınca sürdür (${clockText(at, now)})`, `Resume at reset (${clockText(at, now)})`)}
    </Button>
  );
}
