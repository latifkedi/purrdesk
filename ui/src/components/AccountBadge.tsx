// Hesap rozeti ve limit dolunca sıradaki hesaba geçiş düğmesi (P17).
import { useState } from "react";
import { continuesElsewhere, continueWithNextAccount } from "../app/actions";
import { nextAccountForTerminal, showsLimit } from "../lib/accounts";
import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { t } from "../lib/dil";

/** Terminal sekmesi ve ajan satırında gösterilen küçük hesap etiketi rozeti. */
export function AccountBadge({ label, title }: { label: string | null | undefined; title?: string }) {
  if (!label) return null;
  return (
    <span className="account-badge" title={title ?? `${t("Hesap", "Account")}: ${label}`}>
      {label}
    </span>
  );
}

/** Terminal/ajan limitine takıldığında aynı klasörde sıradaki uygun hesapta sürdürür (oturum taşınır, P26). */
export function NextAccountButton({
  terminal,
  agent,
  stay = false,
  onSwitched,
}: {
  terminal: Terminal | undefined;
  agent?: Agent | undefined;
  stay?: boolean;
  onSwitched?(nextTerminal: Terminal): void;
}) {
  const accounts = useStore((s) => s.accounts);
  const accountSwitch = useStore((s) => s.accountSwitch);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const movedOn = useStore((s) => terminal !== undefined && continuesElsewhere(terminal.id, s.terminals));

  if (!terminal || movedOn || !showsLimit(terminal, agent, accounts)) return null;
  // P26: dolu ya da girişsiz hesap önerilmez; uygun hesap yoksa düğme yok
  const nextAcc = nextAccountForTerminal(terminal, accounts, { sw: accountSwitch });
  if (!nextAcc) return null;

  const onClick = async () => {
    setError("");
    setBusy(true);
    try {
      const opened = await continueWithNextAccount(terminal.id, { stay });
      if (opened) onSwitched?.(opened);
    } catch (e) {
      setError((e as Error).message || t("Sıradaki hesapla terminal açılamadı", "Couldn't open a terminal with the next account"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="next-account-wrap">
      <button
        type="button"
        className="btn"
        data-variant="primary"
        disabled={busy}
        onClick={() => void onClick()}
        title={t(`Aynı klasörde sıradaki hesapla (${nextAcc.label}) devam et`, `Continue in the same folder with the next account (${nextAcc.label})`)}
      >
        {busy ? t("Açılıyor…", "Opening…") : t(`Sıradaki hesapla devam et (${nextAcc.label})`, `Continue with the next account (${nextAcc.label})`)}
      </button>
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </span>
  );
}
