// Hesap rozeti ve limit dolunca sıradaki hesaba geçiş düğmesi (P17).
import { useState } from "react";
import { continueWithNextAccount } from "../app/actions";
import { isTerminalRateLimited, nextAccountForTerminal } from "../lib/accounts";
import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";

/** Terminal sekmesi ve ajan satırında gösterilen küçük hesap etiketi rozeti. */
export function AccountBadge({ label, title }: { label: string | null | undefined; title?: string }) {
  if (!label) return null;
  return (
    <span className="account-badge" title={title ?? `Hesap: ${label}`}>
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

  if (!terminal || !isTerminalRateLimited(terminal, agent)) return null;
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
      setError((e as Error).message || "Sıradaki hesapla terminal açılamadı");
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
        title={`Aynı klasörde sıradaki hesapla (${nextAcc.label}) devam et`}
      >
        {busy ? "Açılıyor…" : `Sıradaki hesapla devam et (${nextAcc.label})`}
      </button>
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </span>
  );
}
