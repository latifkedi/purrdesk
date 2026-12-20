// P27 (Ö8): "Son düzeni geri yükle (N terminal)" kartı. Ana ekranda ve terminal sayfasında görünür; tek tık.
import { History } from "lucide-react";
import { useState } from "react";
import { dismissRestore, restoreLayout } from "../app/actions";
import { restoreAge, restoreCount } from "../lib/p27";
import type { RestoreOffer } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { Button, Icon } from "./ui";
import { t } from "../lib/dil";

export function RestoreCardContent({ offer, now }: { offer: RestoreOffer; now: number }) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const n = restoreCount(offer);
  const age = restoreAge(offer.saved_at, now);
  const flagged = offer.items.filter((i) => i.problem || i.note);
  const problems = flagged.filter((i) => i.problem).length;
  const flagLabel = problems > 0 ? `${flagged.length} uyarı` : `${flagged.length} bilgi`;
  const run = async () => {
    setBusy(true);
    try {
      await restoreLayout();
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="restore-card" role="region" aria-label={t("Son düzeni geri yükle", "Restore last layout")}>
      <div className="restore-main">
        <Icon as={History} size={16} />
        <div className="restore-copy">
          <span className="launch-name">Son düzen: {offer.items.length} terminal</span>
          <span className="meta">
            <span data-old={age.old || undefined} className="restore-age">{age.text}</span>
            {offer.clean ? t(" · temiz kapanış", " · clean exit") : t(" · beklenmedik kapanış sonrası son anlık görüntü", " · last snapshot after an unexpected exit")}
            {flagged.length > 0 && (
              <> · <button type="button" className="link-btn" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
                {flagLabel}</button></>
            )}
          </span>
        </div>
        <Button variant="primary" disabled={busy || n === 0} onClick={() => void run()}>
          {busy ? t("Açılıyor…", "Opening…") : `Son düzeni geri yükle (${n} terminal)`}
        </Button>
        <Button variant="ghost" disabled={busy} onClick={() => void dismissRestore()}>Yoksay</Button>
      </div>
      {open && (
        <ul className="restore-list">
          {flagged.map((i) => (
            <li key={i.key} data-problem={!!i.problem}>
              <b>{i.title}</b>{i.account_label ? ` (${i.account_label})` : ""}: {i.problem ?? i.note}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function RestoreCard() {
  const offer = useStore((s) => s.restore);
  const now = useNow();
  if (!offer) return null;
  return <RestoreCardContent offer={offer} now={now} />;
}
