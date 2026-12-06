// Ayarlar > Hesaplar: kullanıcının kendi LLM API anahtarı hesapları (W1-D). Anahtar yalnız eklerken yazılır; sonra
// yalnız son 4 karakter maskeli görünür. Bütçe, duraklatma ve ücretli kullanım onayı burada.
import { useState } from "react";
import { removeAccount } from "../../app/actions";
import { ackApiPaid, addApiAccount, setApiBudget, setApiPaused, testApiAccount } from "../../app/actions/apiActions";
import { Input } from "../../components/ui";
import {
  PAID_WARNING, PROVIDERS, PROVIDER_LABEL, USAGE_LIMITATION, apiAccounts, maskedKey, spendText, type ApiAccount,
  type ApiProviderId,
} from "../../lib/apiAccounts";
import { clockText } from "../../lib/accounts";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";

const STATE_TEXT = { none: "", ok: "bütçe içinde", warn: "bütçenin %80'i aşıldı", over: "bütçe doldu" } as const;

function ApiAccountRow({ acc }: { acc: ApiAccount }) {
  const now = useNow();
  const i = acc.api;
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [mode, setMode] = useState<"idle" | "ack" | "budget" | "confirm">("idle");
  const [budget, setBudget] = useState(i.budget_usd == null ? "" : String(i.budget_usd));
  const [auto, setAuto] = useState(i.auto_pause);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message || "İşlem başarısız" });
    } finally {
      setBusy(false);
    }
  };
  const test = () => run(async () => {
    const r = await testApiAccount(acc.id);
    setMsg({ ok: r.ok, text: `${r.message}${r.latency_ms ? ` (${r.latency_ms} ms)` : ""}` });
    setMode("idle");
  });
  const saveBudget = () => run(async () => {
    const raw = budget.trim().replace(",", ".");
    const v = raw === "" ? null : Number(raw);
    if (v !== null && (!Number.isFinite(v) || v <= 0)) throw new Error("Bütçe 0'dan büyük bir sayı olmalı (boş = uyarısız)");
    await setApiBudget(acc.id, v, auto);
    setMode("idle");
  });

  return (
    <li className="account-row" data-testid={`hesap-${acc.id}`}>
      <div className="account-head">
        <span className="account-name">{acc.label}</span>
        <span className="account-chip">{PROVIDER_LABEL[i.provider]}</span>
        {i.paused && <span className="account-chip" data-testid={`api-duraklatildi-${acc.id}`}>Duraklatıldı</span>}
        {i.budget_state !== "none" && i.budget_state !== "ok" && (
          <span className="error-text" role="status">{STATE_TEXT[i.budget_state]}</span>
        )}
      </div>
      <div className="account-sub meta faint">
        <span>API anahtarı</span><span aria-hidden="true">·</span>
        <span className="mono" title="Anahtar Windows Credential Manager'da; burada yalnız son 4 karakter görünür">{maskedKey(i)}</span>
        <span aria-hidden="true">·</span><span className="mono">{acc.id}</span>
        {i.base_url && <><span aria-hidden="true">·</span><span className="mono">{i.base_url}</span></>}
      </div>
      <div className="account-usage meta" data-full={i.budget_state === "over" || undefined}>
        <span data-testid={`api-harcama-${acc.id}`}>{spendText(i)}</span>
        <span className="faint">{i.month_calls} çağrı · {i.month_input_tokens.toLocaleString("tr-TR")} giriş / {i.month_output_tokens.toLocaleString("tr-TR")} çıkış token (yerel sayım)</span>
        {i.last_ok_at != null && <span className="faint">son başarılı {clockText(i.last_ok_at, now)}</span>}
        {i.last_error_at != null && <span className="faint">son hata {clockText(i.last_error_at, now)}{i.last_error ? `: ${i.last_error}` : ""}</span>}
      </div>
      {!i.paid_ack && (
        <div className="meta error-text" role="note">{PAID_WARNING} İlk kullanımdan önce onay gerekir.</div>
      )}
      {mode === "ack" && (
        <div className="row" role="group" aria-label="Ücretli kullanım onayı">
          <span className="meta">{PAID_WARNING} Devam edersen onay bu hesap için hatırlanır.</span>
          <button type="button" className="btn" data-variant="ghost" disabled={busy} onClick={() => setMode("idle")}>Vazgeç</button>
          <button type="button" className="btn" data-variant="primary" disabled={busy}
            onClick={() => void run(async () => { await ackApiPaid(acc.id); await test(); })}>Onaylıyorum, dene</button>
        </div>
      )}
      {mode === "budget" && (
        <form className="row" aria-label={`${acc.label} bütçe`} onSubmit={(e) => { e.preventDefault(); void saveBudget(); }}>
          <Input aria-label="Aylık bütçe (USD)" inputMode="decimal" placeholder="Aylık bütçe, USD (boş = uyarısız)" value={budget}
            disabled={busy} onChange={(e) => setBudget(e.target.value)} />
          <label className="meta"><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> %100'de otomatik duraklat</label>
          <button type="submit" className="btn" data-variant="primary" disabled={busy}>Kaydet</button>
          <button type="button" className="btn" data-variant="ghost" disabled={busy} onClick={() => setMode("idle")}>Vazgeç</button>
        </form>
      )}
      {mode === "confirm" ? (
        <div className="row" role="group" aria-label={`${acc.label} silme onayı`}>
          <span className="meta">Hesap ve Credential Manager'daki anahtar silinir.</span>
          <button type="button" className="btn" data-variant="ghost" disabled={busy} onClick={() => setMode("idle")}>Vazgeç</button>
          <button type="button" className="btn" data-variant="danger" disabled={busy}
            onClick={() => void run(() => removeAccount(acc.id))}>{busy ? "Siliniyor…" : "Evet, sil"}</button>
        </div>
      ) : (
        <div className="row account-actions">
          <button type="button" className="btn" disabled={busy || !i.key_present}
            onClick={() => (i.paid_ack ? void test() : setMode("ack"))}>Bağlantıyı dene</button>
          <button type="button" className="btn" disabled={busy}
            onClick={() => void run(() => setApiPaused(acc.id, !i.paused))}>{i.paused ? "Duraklatmayı kaldır" : "Duraklat"}</button>
          <button type="button" className="btn" data-variant="ghost" disabled={busy}
            onClick={() => { setBudget(i.budget_usd == null ? "" : String(i.budget_usd)); setAuto(i.auto_pause); setMode("budget"); }}>Bütçe</button>
          <button type="button" className="btn" data-variant="danger" disabled={busy} onClick={() => setMode("confirm")}>Sil</button>
        </div>
      )}
      {msg && <span className={`meta ${msg.ok ? "" : "error-text"}`} role={msg.ok ? "status" : "alert"}>{msg.text}</span>}
    </li>
  );
}

function ApiAddForm() {
  const [provider, setProvider] = useState<ApiProviderId>("openai");
  const [label, setLabel] = useState("");
  const [key, setKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [budget, setBudget] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async () => {
    setError("");
    const raw = budget.trim().replace(",", ".");
    const v = raw === "" ? null : Number(raw);
    if (v !== null && (!Number.isFinite(v) || v <= 0)) return setError("Bütçe 0'dan büyük bir sayı olmalı (boş = uyarısız)");
    setBusy(true);
    try {
      const warns = await addApiAccount({ provider, label, apiKey: key, baseUrl, budgetUsd: v });
      setKey("");
      setLabel("");
      setBudget("");
      if (warns.length > 0) useStore.getState().set({ notice: warns.join(" ") });
    } catch (e) {
      setError((e as Error).message || "API hesabı eklenemedi");
    } finally {
      setBusy(false);
      setKey("");
    }
  };

  return (
    <form className="setting-row" aria-label="API anahtarı ekle" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <div className="setting-copy">
        <span className="launch-name">API anahtarı ekle</span>
        <span className="meta">Kendi LLM anahtarın Windows Credential Manager'a yazılır; dosyalara, kayıtlara ve vault'a girmez.
          Kasaya yazılamazsa kayıt reddedilir. {PAID_WARNING}</span>
      </div>
      <div className="row">
        <select className="select" aria-label="Sağlayıcı" value={provider} disabled={busy}
          onChange={(e) => setProvider(e.target.value as ApiProviderId)}>
          {PROVIDERS.map((p) => <option key={p} value={p}>{PROVIDER_LABEL[p]}</option>)}
        </select>
        <Input aria-label="API hesap adı" placeholder="Ad (ör. OpenAI kişisel)" maxLength={40} value={label} disabled={busy}
          onChange={(e) => setLabel(e.target.value)} />
        {provider === "custom" && (
          <Input aria-label="Adres" placeholder="https://.../v1" value={baseUrl} disabled={busy}
            onChange={(e) => setBaseUrl(e.target.value)} />
        )}
        <Input aria-label="API anahtarı" type="password" autoComplete="off" spellCheck={false} placeholder="Anahtar (yalnız bir kez yazılır)"
          value={key} disabled={busy} onChange={(e) => setKey(e.target.value)} />
        <Input aria-label="Aylık bütçe (USD)" inputMode="decimal" placeholder="Aylık bütçe USD (boş = uyarısız)" value={budget}
          disabled={busy} onChange={(e) => setBudget(e.target.value)} />
        <button type="submit" className="btn" data-variant="primary" disabled={busy || !key.trim()}>
          {busy ? "Ekleniyor…" : "Anahtarı ekle"}
        </button>
      </div>
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </form>
  );
}

export function ApiAccountsBlock() {
  const accounts = useStore((s) => s.accounts);
  const list = apiAccounts(accounts);
  return (
    <>
      <h3 className="section-label">Kendi API anahtarın</h3>
      <p className="meta faint">{USAGE_LIMITATION}</p>
      {list.length > 0 && (
        <ul className="account-list list-motion" aria-label="API hesapları">
          {list.map((a) => <ApiAccountRow key={a.id} acc={a} />)}
        </ul>
      )}
      <ApiAddForm />
    </>
  );
}
