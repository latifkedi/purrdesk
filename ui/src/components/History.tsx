// P29: oturum geçmişi — vurgulu parça, oturum listesi (proje sekmesi) ve tur penceresi (Devam et).
// Fırsat #5: sağlayıcı rozeti ve sunucu taraflı sağlayıcı filtresi (Claude / Codex / OpenCode).
// Döküm metni yalnız React metin düğümü olarak basılır; HTML yorumlanmaz.
import { useEffect, useState } from "react";
import { continueHistory, openAgentTarget } from "../app/actions";
import { client } from "../app/connection";
import { accountName, liveTerminalOf, sessionTitle, shortWhen } from "../lib/history";
import type { HistorySessionDetail, HistorySessionSummary, HistorySessionsParams, HistorySnip, SessionSummary } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { type GecmisLang, type HistoryProviderFilter, gecmisCopy, providerFilterOptions, providerLabel } from "../metin/gecmis";
import { SessionSummaryCard } from "./SessionSummaryCard";
import { Dialog, EmptyState } from "./ui";
import { t, t as L } from "../lib/dil";

export function Snippet({ parts }: { parts: HistorySnip[] }) {
  return (
    <span className="hist-snip">
      {parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}
    </span>
  );
}

export function ProviderBadge({ provider, lang }: { provider: string; lang?: GecmisLang }) {
  const label = providerLabel(provider, lang);
  const key = (provider || "").trim().toLowerCase();
  return (
    <span className="hist-provider" data-provider={key} title={gecmisCopy(lang).saglayiciRozetEtiket(label)}>
      {label}
    </span>
  );
}

export function ProviderFilter({ value, onChange, lang }: {
  value: HistoryProviderFilter;
  onChange: (next: HistoryProviderFilter) => void;
  lang?: GecmisLang;
}) {
  const copy = gecmisCopy(lang);
  return (
    <div className="hist-filter" role="group" aria-label={copy.filtreEtiket}>
      {providerFilterOptions(lang).map((opt) => (
        <button
          key={opt.value || "all"}
          type="button"
          className="hist-filter-btn"
          data-active={value === opt.value}
          aria-pressed={value === opt.value}
          onClick={() => onChange(opt.value)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

function metaLine(s: HistorySessionSummary, accounts: readonly { id: string; label: string }[]): string {
  return [shortWhen(s.ended ?? s.started), accountName(s.account, accounts), t(`${s.turns} tur`, `${s.turns} turn${s.turns === 1 ? "" : "s"}`)].filter(Boolean).join(" · ");
}

export function HistoryDialog() {
  const sid = useStore((s) => s.historySession);
  const seq = useStore((s) => s.historySeq);
  const close = () => useStore.getState().set({ historySession: null, historySeq: null });
  return (
    <Dialog open={sid !== null} onClose={close} title={t("Oturum geçmişi", "Session history")} className="hist-dialog">
      {sid && <HistoryDetail key={sid} sid={sid} targetSeq={seq} />}
    </Dialog>
  );
}

function HistoryDetail({ sid, targetSeq }: { sid: string; targetSeq: number | null }) {
  const accounts = useStore((s) => s.accounts);
  const [detail, setDetail] = useState<HistorySessionDetail | null>(null);
  const [summary, setSummary] = useState<SessionSummary | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Oturum açık bir terminalde sürüyorsa ikinci kez açılamaz: oraya gidilir.
  const live = useStore((s) => liveTerminalOf(sid, s));
  useEffect(() => {
    let cancelled = false;
    client.request("history.session", { id: sid })
      .then((d) => {
        if (cancelled) return;
        setDetail(d);
        if (d.session?.summary) setSummary(d.session.summary);
      })
      .catch((e: Error) => { if (!cancelled) setError(e.message || t("Oturum okunamadı", "Could not read the session")); });
    client.request("session.summary.get", { id: sid })
      .then((r) => { if (!cancelled && r && r.summary) setSummary(r.summary); })
      .catch(() => undefined); // özet ikincil alan: oturum görünümünü engellemez
    return () => { cancelled = true; };
  }, [sid]);
  useEffect(() => {
    if (targetSeq == null || !detail) return;
    const el = document.getElementById(`hist-turn-${targetSeq}`);
    if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "center" });
  }, [detail, targetSeq]);
  const onContinue = async () => {
    setBusy(true);
    setError("");
    try {
      await continueHistory(sid);
    } catch (e) {
      setError((e as Error).message || t("Oturum sürdürülemedi", "Could not resume the session"));
      setBusy(false);
    }
  };
  if (!detail) {
    return error
      ? <p className="meta error-text" role="alert">{error}</p>
      : <div className="skeleton" aria-busy="true" aria-label={t("Oturum yükleniyor", "Loading session")}><i /><i /><i /></div>;
  }
  const s = detail.session;
  const canContinue = s.provider === "claude" || s.provider === "codex";
  const hiddenTurns = detail.turns.length > 0 ? s.turns - detail.turns.length : 0;
  const goLive = () => {
    useStore.getState().set({ historySession: null, historySeq: null });
    openAgentTarget({ terminal_id: live, project_id: s.project });
  };
  return (
    <div className="hist-detail">
      <div className="hist-detail-head">
        <div className="hist-detail-title">
          <div className="hist-title-row">
            <ProviderBadge provider={s.provider} />
            <strong title={sessionTitle(s)}>{sessionTitle(s)}</strong>
          </div>
          <span className="meta faint">{metaLine(s, accounts)}</span>
        </div>
        {live ? <button type="button" className="btn" data-variant="primary" autoFocus onClick={goLive}>{t("Açık terminaline git", "Go to its terminal")}</button> : <button type="button" className="btn" data-variant="primary" autoFocus disabled={busy || !canContinue}
          title={canContinue ? undefined : gecmisCopy().devamEdilemez} onClick={() => void onContinue()}>
          {busy ? t("Açılıyor", "Opening") : t("Devam et", "Continue")}
        </button>}
      </div>
      {error && <p className="meta error-text" role="alert">{error}</p>}
      <SessionSummaryCard sid={sid} summary={summary} onChanged={setSummary} />
      {hiddenTurns > 0 && <p className="meta faint">{t(`Oturum çok uzun: ilk ${hiddenTurns} tur gösterilmiyor.`, `Very long session: the first ${hiddenTurns} turns are not shown.`)}</p>}
      <ol className="hist-turns">
        {detail.turns.map((t) => (
          <li key={t.seq} id={`hist-turn-${t.seq}`} className="hist-turn" data-active={targetSeq === t.seq ? "true" : undefined}>
            <p className="hist-prompt">{t.prompt || <span className="faint">{L("(istemsiz başlangıç)", "(started without a prompt)")}</span>}</p>
            {t.tools.length > 0 && <p className="meta faint mono">{t.tools.join(" · ")}</p>}
            {t.files.length > 0 && (
              <p className="meta faint mono hist-files" title={t.files.join("\n")}>
                {t.files.slice(0, 4).join(", ")}{t.files.length > 4 ? ` +${t.files.length - 4}` : ""}
              </p>
            )}
            {t.reply_head && <p className="meta hist-reply">{t.reply_head}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}

const PAGE = 30;
interface ListState { loading: boolean; more: boolean; indexing: boolean; error: string }

/** Proje sayfasının 'Geçmiş' sekmesi: son oturumlar (sayfalı, sağlayıcı süzgeçli) → tıklayınca tur penceresi. */
export function HistoryList({ projectId }: { projectId: string }) {
  const accounts = useStore((s) => s.accounts);
  const [items, setItems] = useState<HistorySessionSummary[]>([]);
  const [state, setState] = useState<ListState>({ loading: true, more: false, indexing: false, error: "" });
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [provider, setProvider] = useState<HistoryProviderFilter>("");
  const snapshotSeq = useStore((s) => s.snapshotSeq); // yeniden bağlanınca hata takılı kalmasın

  useEffect(() => {
    let cancelled = false;
    const params: HistorySessionsParams = { project: projectId, offset, limit: PAGE };
    if (provider) params.provider = provider;
    client.request("history.sessions", params)
      .then((r) => {
        if (cancelled) return;
        setItems((prev) => (offset === 0 ? r.sessions : [...prev, ...r.sessions.filter((s) => !prev.some((x) => x.id === s.id))])); // araya yeni oturum girince sayfa kayar
        setState({ loading: false, more: r.more, indexing: r.indexing, error: "" });
      })
      .catch((e: Error) => {
        if (!cancelled) setState({ loading: false, more: offset > 0, indexing: false, error: e.message || t("Geçmiş okunamadı", "Could not read history") });
      });
    return () => { cancelled = true; };
  }, [projectId, offset, provider, snapshotSeq, retry]);

  const more = () => {
    setState((st) => ({ ...st, loading: true, error: "" }));
    setOffset(items.length);
    setRetry((n) => n + 1); // önceki sayfa isteği düştüyse sıra değişmez: yine istenir
  };

  const changeProvider = (next: HistoryProviderFilter) => {
    if (next === provider) return;
    setProvider(next);
    setItems([]);
    setOffset(0);
    setState({ loading: true, more: false, indexing: false, error: "" });
  };

  return (
    <section className="box hist-list" aria-label={t("Oturum geçmişi", "Session history")}>
      <div className="row hist-head">
        <h2 className="section-label">{t("Geçmiş oturumlar", "Past sessions")}</h2>
        {state.indexing && <span className="meta faint">{t("dizinleniyor…", "indexing…")}</span>}
      </div>
      <ProviderFilter value={provider} onChange={changeProvider} />
      {state.error && <p className="meta error-text" role="alert">{state.error}</p>}
      {!state.loading && !state.error && items.length === 0 && (
        <EmptyState title={t("Bu projede doğrudan açılmış oturum yok", "No sessions opened directly in this project")}
          hint={t("Geçmiş, oturumun açıldığı klasöre göre projeye bağlanır. İşler şef masasından yürütülmüş olabilir; o oturumlar şefin kendi projesinde görünür.", "History is tied to a project by the folder the session was opened in. Work may have been run from the chief desk; those sessions show up in the chief's own project.")} />
      )}
      <ul className="hist-sessions">
        {items.map((s) => (
          <li key={s.id} className="hist-item">
            <button type="button" className="hist-session" onClick={() => useStore.getState().set({ historySession: s.id, historySeq: null })}>
              <span className="hist-session-main">
                <ProviderBadge provider={s.provider} />
                <span className="hist-session-title">{sessionTitle(s)}</span>
              </span>
              <span className="meta faint hist-session-meta">{metaLine(s, accounts)}</span>
            </button>
            <SessionSummaryCard
              sid={s.id}
              summary={s.summary}
              compact
              onChanged={(next) => setItems((prev) => prev.map((x) => (x.id === s.id ? { ...x, summary: next } : x)))}
            />
          </li>
        ))}
      </ul>
      {state.loading && <div className="skeleton" aria-busy="true" aria-label={t("Geçmiş yükleniyor", "Loading history")}><i /><i /></div>}
      {state.more && !state.loading && (
        <div><button type="button" className="btn" data-variant="ghost" onClick={more}>{t("Daha fazla", "More")}</button></div>
      )}
    </section>
  );
}
