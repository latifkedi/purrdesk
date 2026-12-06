// P29: oturum geçmişi — vurgulu parça, oturum listesi (proje sekmesi) ve tur penceresi (Devam et).
// Döküm metni yalnız React metin düğümü olarak basılır; HTML yorumlanmaz.
import { useEffect, useState } from "react";
import { continueHistory } from "../app/actions";
import { client } from "../app/connection";
import { formatToolName } from "../lib/agents";
import { accountName, sessionTitle, shortWhen } from "../lib/history";
import type { HistorySessionDetail, HistorySessionSummary, HistorySnip } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { Dialog, EmptyState } from "./ui";

export function Snippet({ parts }: { parts: HistorySnip[] }) {
  return (
    <span className="hist-snip">
      {parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}
    </span>
  );
}

function metaLine(s: HistorySessionSummary, accounts: readonly { id: string; label: string }[]): string {
  return [shortWhen(s.ended ?? s.started), formatToolName(s.provider), accountName(s.account, accounts), `${s.turns} tur`].filter(Boolean).join(" · ");
}

export function HistoryDialog() {
  const sid = useStore((s) => s.historySession);
  const close = () => useStore.getState().set({ historySession: null });
  return (
    <Dialog open={sid !== null} onClose={close} title="Oturum geçmişi" className="hist-dialog">
      {sid && <HistoryDetail key={sid} sid={sid} />}
    </Dialog>
  );
}

function HistoryDetail({ sid }: { sid: string }) {
  const accounts = useStore((s) => s.accounts);
  const [detail, setDetail] = useState<HistorySessionDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let cancelled = false;
    client.request("history.session", { id: sid })
      .then((d) => { if (!cancelled) setDetail(d); })
      .catch((e: Error) => { if (!cancelled) setError(e.message || "Oturum okunamadı"); });
    return () => { cancelled = true; };
  }, [sid]);
  const onContinue = async () => {
    setBusy(true);
    setError("");
    try {
      await continueHistory(sid);
    } catch (e) {
      setError((e as Error).message || "Oturum sürdürülemedi");
      setBusy(false);
    }
  };
  if (!detail) {
    return error
      ? <p className="meta error-text" role="alert">{error}</p>
      : <div className="skeleton" aria-busy="true" aria-label="Oturum yükleniyor"><i /><i /><i /></div>;
  }
  const s = detail.session;
  return (
    <div className="hist-detail">
      <div className="hist-detail-head">
        <div className="hist-detail-title">
          <strong title={sessionTitle(s)}>{sessionTitle(s)}</strong>
          <span className="meta faint">{metaLine(s, accounts)}</span>
        </div>
        <button type="button" className="btn" data-variant="primary" autoFocus disabled={busy} onClick={() => void onContinue()}>
          {busy ? "Açılıyor" : "Devam et"}
        </button>
      </div>
      {error && <p className="meta error-text" role="alert">{error}</p>}
      <ol className="hist-turns">
        {detail.turns.map((t) => (
          <li key={t.seq} className="hist-turn">
            <p className="hist-prompt">{t.prompt || <span className="faint">(istemsiz başlangıç)</span>}</p>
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

/** Proje sayfasının 'Geçmiş' sekmesi: son oturumlar (sayfalı) → tıklayınca tur penceresi. */
export function HistoryList({ projectId }: { projectId: string }) {
  const accounts = useStore((s) => s.accounts);
  const [items, setItems] = useState<HistorySessionSummary[]>([]);
  const [state, setState] = useState<ListState>({ loading: true, more: false, indexing: false, error: "" });
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    let cancelled = false;
    client.request("history.sessions", { project: projectId, offset, limit: PAGE })
      .then((r) => {
        if (cancelled) return;
        setItems((prev) => (offset === 0 ? r.sessions : [...prev, ...r.sessions]));
        setState({ loading: false, more: r.more, indexing: r.indexing, error: "" });
      })
      .catch((e: Error) => {
        if (!cancelled) setState({ loading: false, more: false, indexing: false, error: e.message || "Geçmiş okunamadı" });
      });
    return () => { cancelled = true; };
  }, [projectId, offset]);

  const more = () => {
    setState((st) => ({ ...st, loading: true }));
    setOffset(items.length);
  };

  return (
    <section className="box hist-list" aria-label="Oturum geçmişi">
      <div className="row">
        <h2 className="section-label">Geçmiş oturumlar</h2>
        {state.indexing && <span className="meta faint">dizinleniyor…</span>}
      </div>
      {state.error && <p className="meta error-text" role="alert">{state.error}</p>}
      {!state.loading && !state.error && items.length === 0 && (
        <EmptyState title="Bu projede doğrudan açılmış oturum yok"
          hint="Geçmiş, oturumun açıldığı klasöre göre projeye bağlanır. İşler şef masasından yürütülmüş olabilir; o oturumlar şefin kendi projesinde görünür." />
      )}
      <ul className="hist-sessions">
        {items.map((s) => (
          <li key={s.id}>
            <button type="button" className="hist-session" onClick={() => useStore.getState().set({ historySession: s.id })}>
              <span className="hist-session-title">{sessionTitle(s)}</span>
              <span className="meta faint hist-session-meta">{metaLine(s, accounts)}</span>
            </button>
          </li>
        ))}
      </ul>
      {state.loading && <div className="skeleton" aria-busy="true" aria-label="Geçmiş yükleniyor"><i /><i /></div>}
      {state.more && !state.loading && (
        <div><button type="button" className="btn" data-variant="ghost" onClick={more}>Daha fazla</button></div>
      )}
    </section>
  );
}
