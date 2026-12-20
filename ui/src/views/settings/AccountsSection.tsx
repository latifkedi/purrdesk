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
import { t } from "../../lib/dil";

export const ADD_HINT: Record<TerminalTool, string> = {
  claude: "Ayrı bir Claude dizini hazırlanır ve terminal açılır; orada yeni hesapla giriş yap. Ayarlar, skill'ler ortak kalır.",
  agy: "Ayrı bir Antigravity dizini hazırlanır ve terminal açılır; orada yeni hesapla giriş yap. Kota ve giriş ana hesaptan ayrıdır; o terminalde USERPROFILE bu dizine döner (git ayarı, ssh, npm ana kullanıcıdan ayrı görünür).",
  codex: "Ayrı bir Codex dizini hazırlanır ve o hesapla `codex login` terminali açılır (codex kurulu değilse düz PowerShell).",
  opencode: "Ayrı bir OpenCode yapılandırma/veri dizini (XDG_*) hazırlanır ve `opencode auth login` terminali açılır (opencode kurulu değilse düz PowerShell). OpenCode oturumları şimdilik canlı ajan olarak değil, yalnız terminalde izlenir.",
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
        <form className="row" aria-label={`${acc.label} yeniden adlandır`}
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => renameAccount(acc.id, draft), t("Ad değiştirilemedi", "Could not rename"));
          }}>
          <Input aria-label={t("Yeni hesap adı", "New account name")} maxLength={40} value={draft} disabled={busy} autoFocus
            onChange={(e) => setDraft(e.target.value)} />
          <button type="submit" className="btn" data-variant="primary" disabled={busy || !draft.trim()}>Kaydet</button>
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
          ? "Teknik kimlik · aracın ev dizinini kullanır (ortam değişkeni yok); silinemez, yeniden adlandırılabilir"
          : t("Teknik kimlik", "Technical ID")}>{acc.id}</span>
      </div>
      {acc.tool === "claude" && (
        <div className="account-usage meta" data-full={full || undefined}>
          {acc.usage ? (
            <>
              <span>5s <QuotaValue cell={usageCells(acc.usage).five} />
                {acc.usage.five_hour_resets_at != null && <span className="faint"> · sıfırlanma {clockText(acc.usage.five_hour_resets_at, now)}</span>}</span>
              <span>Hft <QuotaValue cell={usageCells(acc.usage).week} />
                {acc.usage.weekly_resets_at != null && <span className="faint"> · {clockText(acc.usage.weekly_resets_at, now)}</span>}</span>
              <span className="faint">{usageAge(acc.usage, now)}{acc.usage.stale ? t(" · eski ölçüm", " · old measurement") : ""}</span>
              {full && <span className="error-text">limit dolu</span>}
            </>
          ) : <span className="faint">{t("Kullanım: veri yok (hesapla bir Claude oturumu açılınca gelir)", "Usage: no data (arrives once a Claude session runs with this account)")}</span>}
        </div>
      )}
      {mode === "confirm" ? (
        <div className="row" role="group" aria-label={`${acc.label} silme onayı`}>
          <span className="meta">{t("Yalnız Purrdesk kaydı silinir; dizin ve açık terminaller yerinde kalır.", "Only the Purrdesk entry is removed; the folder and open terminals stay.")}</span>
          <button type="button" className="btn" data-variant="ghost" disabled={busy} onClick={() => setMode("idle")}>
            Vazgeç
          </button>
          <button type="button" className="btn" data-variant="danger" disabled={busy}
            onClick={() => void run(() => removeAccount(acc.id), t("Hesap silinemedi", "Could not remove the account"))}>
            {busy ? "Siliniyor…" : "Evet, sil"}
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
              Varsayılan yap
            </button>
          )}
          <button type="button" className="btn" data-variant="ghost" disabled={busy}
            onClick={() => { setDraft(acc.label); setMode("rename"); }}>
            Yeniden adlandır
          </button>
          {!acc.uses_home_config && (
            <button type="button" className="btn" data-variant="danger" disabled={busy}
              onClick={() => setMode("confirm")}>
              Sil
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
        Çoklu hesaplar makineye özgüdür (<span className="mono">masa.local.toml</span>). Kullanım yüzdesi her hesabın
        kendi Claude önbelleğinden okunur; e-posta yalnız gösterim içindir, kimlik bilgisi okunmaz.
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
          <button type="submit" className="btn" data-variant="primary" disabled={adding}>
            {adding ? "Ekleniyor…" : t("Ekle ve giriş yap", "Add and sign in")}
          </button>
        </div>
      </form>
      {addError && <span className="meta error-text" role="alert">{addError}</span>}
      <ApiAccountsBlock />
    </section>
  );
}
