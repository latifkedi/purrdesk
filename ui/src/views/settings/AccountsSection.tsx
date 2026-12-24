// Ayarlar > AI hesapları: hesap satırları, giriş/varsayılan/adlandırma/silme ve yeni hesap ekleme formu.
import { useEffect, useState } from "react";
import { addAccount, loginAccount, refreshAccounts, removeAccount, renameAccount, setDefaultAccount } from "../../app/actions";
import { QuotaValue } from "../../components/QuotaValue";
import { EmptyState, Input } from "../../components/ui";
import { ADDABLE_TOOLS, accountsForTool, clockText, isAccountFull, loginStatus, TOOL_LABEL, usageAge } from "../../lib/accounts";
import type { TerminalTool } from "../../lib/accounts";
import type { AccountSummary } from "../../lib/protocol.gen";
import { usageCells } from "../../lib/quota";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { ApiAccountsBlock } from "./ApiAccounts";
import { t, t as L } from "../../lib/dil";

export const ADD_HINT: Record<TerminalTool, string> = {
  claude: t("Ayrı bir Claude dizini hazırlanır ve terminal açılır; orada yeni hesapla giriş yap. Ayarlar, skill'ler ortak kalır.", "A separate Claude folder is prepared and a terminal opens; sign in with the new account there. Settings and skills stay shared."),
  agy: t("Ayrı bir Antigravity dizini hazırlanır ve terminal açılır; orada yeni hesapla giriş yap. Kota ve giriş ana hesaptan ayrıdır; o terminalde USERPROFILE bu dizine döner (git ayarı, ssh, npm ana kullanıcıdan ayrı görünür).", "A separate Antigravity folder is prepared and a terminal opens; sign in with the new account there. Quota and sign-in are separate from the main account; in that terminal USERPROFILE points to this folder (git settings, ssh and npm look separate from the main user)."),
  codex: t("Ayrı bir Codex dizini hazırlanır ve o hesapla `codex login` terminali açılır (codex kurulu değilse düz PowerShell).", "A separate Codex folder is prepared and a `codex login` terminal opens for that account (plain PowerShell if codex is not installed)."),
  opencode: t("Ayrı bir OpenCode yapılandırma/veri dizini (XDG_*) hazırlanır ve `opencode auth login` terminali açılır (opencode kurulu değilse düz PowerShell). OpenCode oturumları şimdilik canlı ajan olarak değil, yalnız terminalde izlenir.", "A separate OpenCode config/data folder (XDG_*) is prepared and an `opencode auth login` terminal opens (plain PowerShell if opencode is not installed). OpenCode sessions are only followed in the terminal for now, not as live agents."),
};

/**
 * Tek hesap satırı (P24/P26): kullanıcının verdiği ad büyük ve önde; e-posta ikinci satırda, araç ve teknik kimlik
 * en küçük. Tek rozet "Varsayılan" (kalıcı başlatma varsayılanı). Ev dizinli hesap (ortam değişkensiz) yalnız ipucu.
 */
function AccountRow({ acc, multi }: { acc: AccountSummary; multi: boolean }) {
  const now = useNow();
  const sw = useStore((s) => s.accountSwitch);
  const full = isAccountFull(acc, sw);
  const [mode, setMode] = useState<"idle" | "rename" | "confirm">("idle");
  const [draft, setDraft] = useState(acc.label);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const login = loginStatus(acc);

  const run = async (fn: () => Promise<unknown>, fallback: string) => {
    setError("");
    setBusy(true);
    try {
      await fn();
      setMode("idle");
    } catch (e) {
      setError((e as Error).message || fallback);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="account-row" data-testid={`hesap-${acc.id}`}>
      {mode === "rename" ? (
        <form className="row" aria-label={t(`${acc.label} yeniden adlandır`, `Rename ${acc.label}`)}
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => renameAccount(acc.id, draft), t("Ad değiştirilemedi", "Could not rename"));
          }}>
          <Input aria-label={t("Yeni hesap adı", "New account name")} maxLength={40} value={draft} disabled={busy} autoFocus
            onChange={(e) => setDraft(e.target.value)} />
          <button type="submit" className="btn" data-variant="primary" disabled={busy || !draft.trim()}>{t("Kaydet", "Save")}</button>
          <button type="button" className="btn" data-variant="ghost" disabled={busy}
            onClick={() => { setMode("idle"); setDraft(acc.label); setError(""); }}>{t("Vazgeç", "Cancel")}</button>
        </form>
      ) : (
        <div className="account-head">
          <span className="account-name">{acc.label}</span>
          {multi && acc.launch_default && <span className="account-chip">{t("Varsayılan", "Default")}</span>}
          <span className="login-state" data-state={login.state} title={login.hint}>{login.text}</span>
        </div>
      )}
      {acc.email && <div className="account-email meta" title={t("Hesabın e-postası", "Account email")}>{acc.email}</div>}
      <div className="account-sub meta faint">
        <span>{TOOL_LABEL[acc.tool] ?? acc.tool}</span>
        <span aria-hidden="true">·</span>
        <span className="mono" title={acc.uses_home_config
          ? t("Teknik kimlik · aracın ev dizinini kullanır (ortam değişkeni yok); silinemez, yeniden adlandırılabilir", "Technical ID · uses the tool's home folder (no environment variable); cannot be removed, can be renamed")
          : t("Teknik kimlik", "Technical ID")}>{acc.id}</span>
      </div>
      {acc.tool === "claude" && (
        <div className="account-usage meta" data-full={full || undefined}>
          {acc.usage ? (
            <>
              <span>{t("5s", "5h")} <QuotaValue cell={usageCells(acc.usage).five} />
                {acc.usage.five_hour_resets_at != null && <span className="faint"> · {L("sıfırlanma", "resets")} {clockText(acc.usage.five_hour_resets_at, now)}</span>}</span>
              <span>{t("Hft", "Wk")} <QuotaValue cell={usageCells(acc.usage).week} />
                {acc.usage.weekly_resets_at != null && <span className="faint"> · {clockText(acc.usage.weekly_resets_at, now)}</span>}</span>
              <span className="faint">{usageAge(acc.usage, now)}{acc.usage.stale ? t(" · eski ölçüm", " · old measurement") : ""}</span>
              {full && <span className="error-text">{L("limit dolu", "limit reached")}</span>}
            </>
          ) : <span className="faint">{t("Kullanım: veri yok (hesapla bir Claude oturumu açılınca gelir)", "Usage: no data (arrives once a Claude session runs with this account)")}</span>}
        </div>
      )}
      {mode === "confirm" ? (
        <div className="row" role="group" aria-label={t(`${acc.label} silme onayı`, `Confirm deleting ${acc.label}`)}>
          <span className="meta">{t("Yalnız Purrdesk kaydı silinir; dizin ve açık terminaller yerinde kalır.", "Only the Purrdesk entry is removed; the folder and open terminals stay.")}</span>
          <button type="button" className="btn" data-variant="ghost" disabled={busy} onClick={() => setMode("idle")}>
            {t("Vazgeç", "Cancel")}
          </button>
          <button type="button" className="btn" data-variant="danger" disabled={busy}
            onClick={() => void run(() => removeAccount(acc.id), t("Hesap silinemedi", "Could not remove the account"))}>
            {busy ? L("Siliniyor…", "Deleting…") : L("Evet, sil", "Yes, delete")}
          </button>
        </div>
      ) : mode === "idle" && (
        <div className="row account-actions">
          {login.canLogin && (
            <button type="button" className="btn" data-variant={login.state === "needed" ? "primary" : "default"} disabled={busy}
              title={login.hint}
              onClick={() => void run(() => loginAccount(acc.id, acc.tool), t("Giriş terminali açılamadı", "Could not open the sign-in terminal"))}>
              {login.action}
            </button>
          )}
          {multi && !acc.launch_default && (
            <button type="button" className="btn" disabled={busy}
              onClick={() => void run(() => setDefaultAccount(acc.id, acc.tool), t("Varsayılan yapılamadı", "Could not set as default"))}>
              {t("Varsayılan yap", "Make default")}
            </button>
          )}
          <button type="button" className="btn" data-variant="ghost" disabled={busy}
            onClick={() => { setDraft(acc.label); setMode("rename"); }}>
            {t("Yeniden adlandır", "Rename")}
          </button>
          {!acc.uses_home_config && (
            <button type="button" className="btn" data-variant="danger" disabled={busy}
              onClick={() => setMode("confirm")}>
              {t("Sil", "Delete")}
            </button>
          )}
        </div>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </li>
  );
}

export function AccountsSection() {
  const allAccounts = useStore((s) => s.accounts);
  const accounts = allAccounts.filter((a) => a.tool !== "api"); // API anahtarları ApiAccountsBlock'ta
  const terminalCount = useStore((s) => s.terminals.length);
  const [newTool, setNewTool] = useState<TerminalTool>("claude");
  const [newLabel, setNewLabel] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState("");

  // Giriş durumu dosya varlığından okunur: sayfa açılınca ve terminal sayısı değişince (giriş terminali kapandı) tazelenir.
  useEffect(() => {
    void refreshAccounts();
  }, [terminalCount]);

  const onAddAccount = async () => {
    setAddError("");
    setAdding(true);
    try {
      await addAccount(newTool, newLabel);
      setNewLabel("");
    } catch (e) {
      setAddError((e as Error).message || t("Hesap eklenemedi", "Could not add the account"));
    } finally {
      setAdding(false);
    }
  };

  return (
    <section className="box" aria-label={t("AI hesapları", "AI accounts")}>
      <h2 className="section-label">{t("AI hesapları", "AI accounts")}</h2>
      <p className="meta faint">
        {t("Çoklu hesaplar makineye özgüdür", "Multiple accounts are specific to this machine")} (<span className="mono">masa.local.toml</span>).{" "}
        {t("Kullanım yüzdesi her hesabın kendi Claude önbelleğinden okunur; e-posta yalnız gösterim içindir, kimlik bilgisi okunmaz.", "Each account's usage percentage is read from its own Claude cache; the email is only for display and no credentials are read.")}
      </p>
      {accounts.length === 0 ? (
        <EmptyState
          title={t("Ek hesap tanımlı değil", "No extra accounts")}
          hint={t("Varsayılan kurulum tek hesapla çalışır; ikinci hesap için aşağıdan ekle.", "The default setup uses one account; add a second one below.")}
        />
      ) : (
        <ul className="account-list list-motion">
          {accounts.map((acc) => (
            <AccountRow key={acc.id} acc={acc} multi={accountsForTool(accounts, acc.tool).length > 1} />
          ))}
        </ul>
      )}
      <form
        className="setting-row"
        aria-label={t("Hesap ekle", "Add account")}
        onSubmit={(e) => {
          e.preventDefault();
          void onAddAccount();
        }}
      >
        <div className="setting-copy">
          <span className="launch-name">{t("Hesap ekle", "Add account")}</span>
          <span className="meta">{ADD_HINT[newTool]}</span>
        </div>
        <div className="row">
          <select className="select" aria-label={t("Araç", "Tool")} value={newTool} disabled={adding}
            onChange={(e) => setNewTool(e.target.value as TerminalTool)}>
            {ADDABLE_TOOLS.map((t) => (
              <option key={t} value={t}>{TOOL_LABEL[t]}</option>
            ))}
          </select>
          <Input aria-label={t("Hesap adı", "Account name")} placeholder={t("Ad (ör. Okul)", "Name (e.g. School)")} maxLength={40} value={newLabel} disabled={adding}
            onChange={(e) => setNewLabel(e.target.value)} />
          <button type="submit" className="btn" data-variant="default" disabled={adding}>
            {adding ? t("Ekleniyor…", "Adding…") : t("Ekle ve giriş yap", "Add and sign in")}
          </button>
        </div>
      </form>
      {addError && <span className="meta error-text" role="alert">{addError}</span>}
      <ApiAccountsBlock />
    </section>
  );
}
