// 0.5.0 Sohbet Geçmişi: sol listede sağlayıcı/proje/tarih süzgeçleri + tam metin arama (sayfalı),
// sağda konuşma okuyucu (araç çağrıları katlanabilir, kod blokları, sayfalı mesajlar), silme ve dışa aktarma.
// Tüm içerik React metin düğümü olarak basılır; HTML yorumlanmaz.
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MessageSquareText, Download, Play, RefreshCw, Search, Settings2, Trash2 } from "lucide-react";
import { client } from "../../app/connection";
import { continueHistory, openAgentTarget, setSetting } from "../../app/actions";
import { liveTerminalOf } from "../../lib/history";
import { PathInput } from "../../components/PathInput";
import { Button, Dialog, EmptyState, Icon, Input } from "../../components/ui";
import { RichText } from "../../components/RichText";
import {
  MESSAGE_PAGE, chatTitle, combineTruncated, formatBytes, formatClock, formatCost, formatTokens, formatWhen, mergeMessages,
  messagePageStart, messagePreview, prevPageAdvance, prevPageRequest, sinceDays, sohbetCopy, tightensLimit,
} from "../../lib/sohbet";
import type { PrevGap, SohbetCopy } from "../../lib/sohbet";
import type {
  SohbetDurum, SohbetHit, SohbetMessage, SohbetSessionDetail, SohbetSessionSummary,
} from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { t } from "../../lib/dil";
import { cleanUserText } from "../../terminal/chatView";

const PAGE = 30;
const MSG_PAGE = MESSAGE_PAGE;

export function providerBadge(provider: string): string {
  switch (provider) {
    case "claude": return "Claude";
    case "codex": return "Codex";
    case "opencode": return "OpenCode";
    case "agy": return "Antigravity";
    case "masa": return "Purrdesk";
    default: return provider;
  }
}

function prettyJson(raw: string | null | undefined): string {
  if (!raw) return "{}";
  try { return JSON.stringify(JSON.parse(raw), null, 2); } catch { return raw; }
}

function InlineSnippet({ parts }: { parts: readonly { text: string; hit: boolean }[] }) {
  return (
    <span className="sohbet-snippet">
      {parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}
    </span>
  );
}

export function SessionRow({ s, copy, active, onSelect }: {
  s: SohbetSessionSummary; copy: SohbetCopy; active?: boolean; onSelect(id: string): void;
}) {
  return (
    <li role="listitem">
      <button type="button" className="sohbet-row" aria-current={active ? "true" : undefined} onClick={() => onSelect(s.id)}>
        <span className="sohbet-row-top">
          <span className="sohbet-badge" data-provider={s.provider}>{providerBadge(s.provider)}</span>
          <span className="sohbet-row-title">{chatTitle(s, copy)}</span>
        </span>
        <span className="meta faint sohbet-row-meta">
          {[s.project, formatWhen(s.ended_at ?? s.started_at, copy.locale), copy.mesajSayisi(s.message_count ?? 0), s.deleted ? copy.kaynakYok : ""].filter(Boolean).join(" · ")}
        </span>
      </button>
    </li>
  );
}

export function HitRow({ hit, copy, active, onSelect }: {
  hit: SohbetHit; copy: SohbetCopy; active?: boolean; onSelect(id: string, idx: number): void;
}) {
  return (
    <li role="listitem">
      <button type="button" className="sohbet-row" aria-current={active ? "true" : undefined} onClick={() => onSelect(hit.session_id, hit.idx)}>
        <span className="sohbet-row-top">
          <span className="sohbet-badge" data-provider={hit.provider}>{providerBadge(hit.provider)}</span>
          <span className="sohbet-row-title">{chatTitle(hit, copy)}</span>
        </span>
        <span className="meta faint sohbet-row-meta">
          {[hit.project, formatWhen(hit.ts, copy.locale)].filter(Boolean).join(" · ")}
        </span>
        <InlineSnippet parts={hit.snippet} />
      </button>
    </li>
  );
}

export const MessageCard = memo(function MessageCard({ m, copy, highlight }: { m: SohbetMessage; copy: SohbetCopy; highlight?: boolean }) {
  const inputPretty = useMemo(() => (m.kind === "tool_call" ? prettyJson(m.tool_input_json) : ""), [m.kind, m.tool_input_json]);
  // Araç çıktısı kayıtta "user" rolüyle gelir; kullanıcının yazdığı değildir.
  const roleLabel = m.kind === "tool_result" ? copy.rolArac : m.role === "user" ? copy.rolKullanici
    : m.role === "assistant" ? copy.rolAjan
      : m.role === "tool" ? copy.rolArac : m.role;
  const head = (
    <div className="sohbet-msg-head">
      <span className="sohbet-role" data-role={m.role}>{roleLabel}</span>
      {m.ts ? <time className="meta faint" dateTime={new Date(m.ts).toISOString()}>{formatClock(m.ts, copy.locale)}</time> : null}
      {m.tokens ? <span className="meta faint mono">{formatTokens(m.tokens)} {copy.token}</span> : null}
    </div>
  );
  let body;
  if (m.kind === "thinking") {
    body = (
      <details className="sohbet-block sohbet-thinking">
        <summary>{copy.dusunme} · <span className="meta faint">{messagePreview(m)}</span></summary>
        <pre className="sohbet-pre">{m.text}</pre>
      </details>
    );
  } else if (m.kind === "tool_call") {
    body = (
      <details className="sohbet-block sohbet-tool">
        <summary><strong>{m.tool_name ?? copy.arac}</strong> · <span className="meta">{copy.aracCagrisi}</span></summary>
        <div className="sohbet-tool-body">
          <span className="meta faint">{copy.girdi}</span>
          <pre className="sohbet-pre sohbet-code">{inputPretty}</pre>
        </div>
      </details>
    );
  } else if (m.kind === "tool_result") {
    const out = m.tool_output_text ?? m.text;
    body = (
      <details className="sohbet-block sohbet-tool">
        <summary>
          {m.tool_name ? <strong>{m.tool_name}</strong> : null}
          {m.tool_name ? " · " : null}
          <span className="meta">{copy.aracSonucu}</span>
          <span className="meta faint"> · {messagePreview(m).slice(0, 80)}</span>
        </summary>
        <div className="sohbet-tool-body">
          <span className="meta faint">{copy.cikti}</span>
          <pre className="sohbet-pre">{out}</pre>
        </div>
      </details>
    );
  } else {
    body = (
      <div className="sohbet-text">
        <RichText text={m.role === "user" ? cleanUserText(m.text ?? "") || (m.text ?? "") : (m.text ?? "")} codeLabel={copy.kod} />
      </div>
    );
  }
  return (
    <article id={`sohbet-m-${m.idx}`} className="sohbet-msg" data-role={m.role} data-kind={m.kind} data-hit={highlight ? "true" : undefined}>
      {head}
      {body}
    </article>
  );
});

export function DeleteConfirm({ open, title, copy, busy, error, onCancel, onConfirm }: {
  open: boolean; title: string; copy: SohbetCopy; busy: boolean; error: string; onCancel(): void; onConfirm(): void;
}) {
  return (
    <Dialog open={open} onClose={onCancel} title={copy.silBaslik} tone="danger" className="sohbet-confirm">
      <div className="dialog-body stack">
        <p className="sohbet-confirm-title">{copy.silOnay(title)}</p>
        <p className="meta">{copy.silAciklama}</p>
        {error && <p className="meta error-text" role="alert">{error}</p>}
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" onClick={onCancel} disabled={busy}>{copy.vazgec}</Button>
        <Button variant="danger" onClick={onConfirm} disabled={busy}>{busy ? copy.siliniyor : copy.silOnayDugme}</Button>
      </div>
    </Dialog>
  );
}

export function SohbetEmpty({ title, hint }: { title: string; hint?: string }) {
  return <EmptyState icon={MessageSquareText} title={title} hint={hint} />;
}

type LimitKey = "sohbet_saklama_gun" | "sohbet_max_gb";

export function Sohbet() {
  const copy = useMemo(() => sohbetCopy(), []);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const [durum, setDurum] = useState<SohbetDurum | null>(null);
  const [durumError, setDurumError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("");
  const [project, setProject] = useState("");
  const [days, setDays] = useState(0);
  const [order, setOrder] = useState<"newest" | "oldest">("newest");
  const [sessions, setSessions] = useState<SohbetSessionSummary[]>([]);
  const [hits, setHits] = useState<SohbetHit[]>([]);
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<SohbetSessionDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const liveTerminal = useStore((s) => (detail ? liveTerminalOf(detail.session.id, s) : null));
  const [resumeBusy, setResumeBusy] = useState(false);
  const [highlightIdx, setHighlightIdx] = useState<number | null>(null);
  const [msgNext, setMsgNext] = useState(0);
  const [msgPrevEnd, setMsgPrevEnd] = useState(0);
  const [msgGap, setMsgGap] = useState<PrevGap | null>(null);
  const [msgLoading, setMsgLoading] = useState(false);
  const msgLoadingRef = useRef(false);
  const [notice, setNotice] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; title: string } | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [exportDir, setExportDir] = useState("");
  const [exportBusy, setExportBusy] = useState(false);
  const [exportError, setExportError] = useState("");
  const [retentionDraft, setRetentionDraft] = useState<string | null>(null);
  const [maxGbDraft, setMaxGbDraft] = useState<string | null>(null);
  const [settingError, setSettingError] = useState("");
  const [pendingLimit, setPendingLimit] = useState<{ key: LimitKey; value: number } | null>(null);
  const requestSeq = useRef(0);
  const detailSeq = useRef(0);
  const prevIndexing = useRef(false);
  const sohbetTarget = useStore((s) => s.sohbetTarget);

  const loadDurum = useCallback(async () => {
    try {
      const d = await client.request("sohbet.durum", {});
      setDurum(d);
      setDurumError("");
      setExportDir((cur) => cur || d.export_dir || "");
      // Tarama bitince "Taranıyor…" bildirimi kalkar
      if (!d.indexing) setNotice((n) => (n === copy.taraniyor ? "" : n));
    } catch (e) {
      setDurumError((e as Error).message || copy.hataDurum);
    }
  }, [copy]);

  useEffect(() => {
    const t = setTimeout(() => { void loadDurum(); }, 0);
    return () => clearTimeout(t);
  }, [loadDurum]);
  useEffect(() => {
    if (durum?.indexing) {
      const t = setInterval(() => { void loadDurum(); }, 1500);
      return () => clearInterval(t);
    }
    return undefined;
  }, [durum?.indexing, loadDurum]);
  useEffect(() => {
    const was = prevIndexing.current;
    const now = Boolean(durum?.indexing);
    prevIndexing.current = now;
    if (was && !now) setRefreshKey((k) => k + 1);
  }, [durum?.indexing]);
  const since = useMemo(() => sinceDays(days), [days]);
  const effectiveQuery = query.trim().length >= 2 ? query.trim() : "";
  const retention = retentionDraft ?? String(settings["sohbet_saklama_gun"] ?? durum?.retention_days ?? 0);
  const maxGb = maxGbDraft ?? String(settings["sohbet_max_gb"] ?? durum?.max_gb ?? 0);

  useEffect(() => {
    let cancelled = false;
    const seq = ++requestSeq.current;
    const run = async () => {
      setListLoading(true);
      setListError("");
      try {
        if (effectiveQuery) {
          const r = await client.request("sohbet.ara", {
            query: effectiveQuery, provider: provider || undefined, project: project || undefined, since, offset: 0, limit: PAGE,
          });
          if (cancelled || seq !== requestSeq.current) return;
          setHits(r.hits); setSessions([]); setOffset(r.hits.length); setMore(r.more);
        } else {
          const r = await client.request("sohbet.list", {
            provider: provider || undefined, project: project || undefined, since, order, offset: 0, limit: PAGE,
          });
          if (cancelled || seq !== requestSeq.current) return;
          setSessions(r.sessions); setHits([]); setOffset(r.sessions.length); setMore(r.more);
        }
      } catch (e) {
        if (!cancelled && seq === requestSeq.current) setListError((e as Error).message || copy.hataListe);
      } finally {
        if (!cancelled && seq === requestSeq.current) setListLoading(false);
      }
    };
    const timer = setTimeout(() => { void run(); }, query.trim() ? 220 : 0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [effectiveQuery, query, provider, project, since, order, refreshKey, copy]);

  const loadMore = async () => {
    if (listLoading || !more) return;
    const seq = ++requestSeq.current;
    setListLoading(true);
    try {
      if (effectiveQuery) {
        const r = await client.request("sohbet.ara", {
          query: effectiveQuery, provider: provider || undefined, project: project || undefined, since, offset, limit: PAGE,
        });
        if (seq !== requestSeq.current) return;
        setHits((prev) => [...prev, ...r.hits.filter((x) => !prev.some((y) => y.session_id === x.session_id && y.idx === x.idx))]); setOffset((o) => o + r.hits.length); setMore(r.more);
      } else {
        const r = await client.request("sohbet.list", {
          provider: provider || undefined, project: project || undefined, since, order, offset, limit: PAGE,
        });
        if (seq !== requestSeq.current) return;
        // Bu arada yeni sohbet eklenmişse sayfa kayar: zaten listede olan yinelenmez.
        setSessions((prev) => [...prev, ...r.sessions.filter((x) => !prev.some((y) => y.id === x.id))]); setOffset((o) => o + r.sessions.length); setMore(r.more);
      }
    } catch (e) {
      if (seq === requestSeq.current) setListError((e as Error).message || copy.hataListe);
    } finally {
      if (seq === requestSeq.current) setListLoading(false);
    }
  };

  const openSession = useCallback(async (id: string, fromIdx = 0, forceHighlight = false) => {
    const start = messagePageStart(fromIdx);
    const seq = ++detailSeq.current;
    msgLoadingRef.current = false; setMsgLoading(false);
    setSelected(id); setDetail(null); setDetailError(""); setDetailLoading(true);
    setMsgNext(start); setMsgPrevEnd(start); setMsgGap(null);
    setHighlightIdx(forceHighlight || fromIdx > 0 ? fromIdx : null);
    setDeleteTarget(null); setNotice(""); setDeleteError(""); setExportError("");
    try {
      const d = await client.request("sohbet.get", { id, offset: start, limit: MSG_PAGE });
      if (seq !== detailSeq.current) return;
      setDetail(d);
      setMsgNext(start + d.messages.length);
      setMsgPrevEnd(start);
      setMsgGap(null);
    } catch (e) {
      if (seq === detailSeq.current) setDetailError((e as Error).message || copy.hataOku);
    } finally {
      if (seq === detailSeq.current) setDetailLoading(false);
    }
  }, [copy]);

  // 0.6.0 #14: küresel aramadan gelen sohbet arşivi sonucu ilgili mesaja atlar.
  useEffect(() => {
    if (!sohbetTarget) return;
    const target = sohbetTarget;
    const t = setTimeout(() => {
      useStore.getState().set({ sohbetTarget: null });
      void openSession(target.sessionId, target.idx, true);
    }, 0);
    return () => clearTimeout(t);
  }, [sohbetTarget, openSession]);

  // Vurgulanan mesaja yalnız oturum açılınca bir kez kaydırılır; sonra sayfa yüklemek okuyanı oraya geri atmasın.
  const scrolledFor = useRef(0);
  useEffect(() => {
    if (highlightIdx == null || !detail || scrolledFor.current === detailSeq.current) return;
    scrolledFor.current = detailSeq.current;
    const el = document.getElementById(`sohbet-m-${highlightIdx}`);
    el?.scrollIntoView?.({ block: "center" });
  }, [detail, highlightIdx]);

  const loadMoreMessages = async () => {
    if (!detail || !selected || msgLoadingRef.current) return;
    const sid = selected;
    const seq = detailSeq.current;
    const start = msgNext;
    msgLoadingRef.current = true; setMsgLoading(true);
    try {
      const r = await client.request("sohbet.get", { id: sid, offset: start, limit: MSG_PAGE });
      if (seq !== detailSeq.current) return;
      setDetail((prev) => prev ? {
        ...prev, session: r.session, messages: mergeMessages(prev.messages, r.messages), total: r.total,
        more: start + r.messages.length < r.total,
        truncated: combineTruncated(prev.truncated, r.truncated),
      } : prev);
      setMsgNext(start + r.messages.length);
    } catch (e) {
      if (seq === detailSeq.current) setDetailError((e as Error).message || copy.hataOku);
    } finally {
      if (seq === detailSeq.current) { msgLoadingRef.current = false; setMsgLoading(false); }
    }
  };

  const loadPreviousMessages = async () => {
    if (!detail || !selected || msgLoadingRef.current) return;
    const req = prevPageRequest(msgPrevEnd, msgGap);
    if (!req) return;
    const sid = selected;
    const seq = detailSeq.current;
    msgLoadingRef.current = true; setMsgLoading(true);
    try {
      const r = await client.request("sohbet.get", { id: sid, offset: req.offset, limit: req.limit });
      if (seq !== detailSeq.current) return;
      setDetail((prev) => prev ? {
        ...prev, session: r.session, messages: mergeMessages(r.messages, prev.messages), total: r.total,
        truncated: combineTruncated(prev.truncated, r.truncated),
      } : prev);
      const adv = prevPageAdvance(msgPrevEnd, msgGap, req.offset, req.limit, r.messages.length);
      setMsgPrevEnd(adv.end); setMsgGap(adv.gap);
    } catch (e) {
      if (seq === detailSeq.current) setDetailError((e as Error).message || copy.hataOku);
    } finally {
      if (seq === detailSeq.current) { msgLoadingRef.current = false; setMsgLoading(false); }
    }
  };

  const triggerIngest = async (full: boolean) => {
    try {
      await client.request("sohbet.ingest", { full });
      setNotice(copy.taraniyor);
      await loadDurum();
      setRefreshKey((k) => k + 1);
    } catch (e) {
      setNotice((e as Error).message || copy.hataDurum);
    }
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    const { id } = deleteTarget;
    setDeleteBusy(true); setDeleteError("");
    try {
      await client.request("sohbet.sil", { id });
      setDeleteTarget(null);
      if (selected === id) { setSelected(null); setDetail(null); }
      setNotice(copy.silindi);
      setRefreshKey((k) => k + 1);
      void loadDurum();
    } catch (e) {
      setDeleteError((e as Error).message || copy.silinemedi);
    } finally {
      setDeleteBusy(false);
    }
  };

  const doExport = async (format: "json" | "markdown") => {
    if (!detail) return;
    setExportBusy(true); setExportError(""); setNotice("");
    try {
      const r = await client.request("sohbet.export", { id: detail.session.id, format, out_dir: exportDir.trim() });
      setNotice(copy.aktarildi(r.path));
    } catch (e) {
      setExportError((e as Error).message || copy.aktarilamadi);
    } finally {
      setExportBusy(false);
    }
  };

  const toggleArchive = async (on: boolean) => {
    setSettingError("");
    try { await setSetting("sohbet_arsiv_acik", on); await loadDurum(); }
    catch (e) { setSettingError((e as Error).message || copy.hataDurum); }
  };

  const saveNumberSetting = async (key: LimitKey, raw: string, sure = false) => {
    const v = Number(raw);
    setPendingLimit(null);
    if (!Number.isFinite(v) || v < 0) { setSettingError(copy.hataDurum); return; }
    setSettingError("");
    const current = Number(settings[key] ?? (key === "sohbet_max_gb" ? durum?.max_gb : durum?.retention_days) ?? 0);
    if (v === current) return;
    if (!sure && tightensLimit(current, v)) { setPendingLimit({ key, value: v }); return; }
    try { await setSetting(key, v); await loadDurum(); }
    catch (e) { setSettingError((e as Error).message || copy.hataDurum); }
  };

  const enabled = durum?.enabled !== false;
  const providers = durum?.providers ?? [];
  const listEmpty = sessions.length === 0 && hits.length === 0;

  return (
    <div className="view-pad sohbet-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">{copy.baslik}</h1>
          <p className="meta">{copy.altBaslik}</p>
        </div>
        <div className="sohbet-head-actions">
          <Button variant="default" disabled={durum?.indexing || !enabled} onClick={() => void triggerIngest(false)} aria-label={copy.simdiTara}>
            <Icon as={RefreshCw} size={15} /> {durum?.indexing ? copy.taraniyor : copy.simdiTara}
          </Button>
          <Button variant="ghost" disabled={durum?.indexing || !enabled} onClick={() => void triggerIngest(true)}>
            {copy.geriDoldur}
          </Button>
        </div>
      </div>

      {durumError && <p className="meta error-text" role="alert">{durumError}</p>}
      <section className="sohbet-status" aria-label={copy.ayarlar}>
        {durum ? (
          <>
            <span className="meta">{copy.oturumSayisi(durum.sessions ?? 0)} · {copy.mesajSayisi(durum.messages ?? 0)}</span>
            <span className="meta faint">{copy.hamBoyut}: {formatBytes(durum.raw_bytes)}</span>
            {durum.last_ingest_at && <span className="meta faint">{copy.sonIcerAlma}: {formatWhen(durum.last_ingest_at, copy.locale)}</span>}
            <span className="sohbet-status-providers">
              {providers.filter((x) => (x.sessions ?? 0) > 0 || x.supported).map((x) => (
                <span key={x.provider} className="sohbet-badge" data-provider={x.provider} title={x.note ?? undefined}>
                  {providerBadge(x.provider)} {x.sessions}
                </span>
              ))}
            </span>
            <details className="sohbet-settings">
              <summary aria-label={copy.ayarlar}><Icon as={Settings2} size={14} /> {copy.ayarlar}</summary>
              <div className="sohbet-settings-body">
                <label className="sohbet-check">
                  <input type="checkbox" checked={enabled} onChange={(e) => void toggleArchive(e.target.checked)} />
                  <span>{enabled ? copy.arsivAcik : copy.arsivKapali}</span>
                </label>
                <label className="sohbet-field">
                  <span className="meta">{copy.saklamaGun}</span>
                  <Input type="number" min={0} value={retention} onChange={(e) => setRetentionDraft(e.target.value)}
                    onBlur={() => { void saveNumberSetting("sohbet_saklama_gun", retention); setRetentionDraft(null); }} />
                </label>
                <label className="sohbet-field">
                  <span className="meta">{copy.enFazlaGb}</span>
                  <Input type="number" min={0} step="0.5" value={maxGb} onChange={(e) => setMaxGbDraft(e.target.value)}
                    onBlur={() => { void saveNumberSetting("sohbet_max_gb", maxGb); setMaxGbDraft(null); }} />
                </label>
                {pendingLimit && (
                  <div className="stack" role="alert">
                    <span className="meta error-text">{pendingLimit.key === "sohbet_max_gb" ? copy.sinirGb(pendingLimit.value) : copy.sinirGun(pendingLimit.value)}</span>
                    <div className="row">
                      <Button variant="danger" onClick={() => void saveNumberSetting(pendingLimit.key, String(pendingLimit.value), true)}>{copy.sinirUygula}</Button>
                      <Button variant="ghost" onClick={() => setPendingLimit(null)}>{copy.vazgec}</Button>
                    </div>
                  </div>
                )}
                {settingError && <span className="meta error-text" role="alert">{settingError}</span>}
                <span className="meta faint">{copy.sirlarMaskeli}</span>
              </div>
            </details>
          </>
        ) : <span className="meta faint">{copy.yukleniyor}</span>}
      </section>

      {notice && <p className="sohbet-notice meta" role="status" aria-live="polite">{notice}</p>}

      <div className="sohbet-layout">
        <section className="box sohbet-left" aria-label={copy.arama}>
          <div className="sohbet-search">
            <Icon as={Search} size={15} />
            <Input aria-label={copy.arama} placeholder={copy.aramaIpucu} value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
          <div className="sohbet-filters">
            <label className="sohbet-filter">
              <span className="sr-only">{copy.saglayici}</span>
              <select className="input" aria-label={copy.saglayici} value={provider} onChange={(e) => setProvider(e.target.value)}>
                <option value="">{copy.tumSaglayicilar}</option>
                {providers.map((x) => (
                  <option key={x.provider} value={x.provider} disabled={!x.supported && x.sessions === 0}>
                    {providerBadge(x.provider)}{!x.supported ? ` (${copy.desteklenmiyor})` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="sohbet-filter">
              <span className="sr-only">{copy.proje}</span>
              <select className="input" aria-label={copy.proje} value={project} onChange={(e) => setProject(e.target.value)}>
                <option value="">{copy.tumProjeler}</option>
                {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
            <label className="sohbet-filter">
              <span className="sr-only">{copy.tarih}</span>
              <select className="input" aria-label={copy.tarih} value={String(days)} onChange={(e) => setDays(Number(e.target.value))}>
                <option value="0">{copy.tumTarihler}</option>
                <option value="7">{copy.son7}</option>
                <option value="30">{copy.son30}</option>
                <option value="90">{copy.son90}</option>
              </select>
            </label>
            <label className="sohbet-filter">
              <span className="sr-only">{copy.sira}</span>
              <select className="input" aria-label={copy.sira} value={order} onChange={(e) => setOrder(e.target.value as "newest" | "oldest")}>
                <option value="newest">{copy.yenidenEskiye}</option>
                <option value="oldest">{copy.eskidenYeniye}</option>
              </select>
            </label>
          </div>
          {listError && <p className="meta error-text" role="alert">{listError}</p>}
          {listLoading && listEmpty && <div className="skeleton" aria-busy="true" aria-label={copy.yukleniyor}><i /><i /><i /></div>}
          {!listLoading && !listError && listEmpty && (
            <SohbetEmpty
              title={effectiveQuery ? copy.bosArama : copy.bosBaslik}
              hint={effectiveQuery ? copy.bosAramaIpucu : copy.bosIpucu}
            />
          )}
          {effectiveQuery ? (
            <ul className="sohbet-list" role="list" aria-label={copy.arama}>
              {hits.map((h, i) => (
                <HitRow key={`${h.session_id}:${h.idx}:${i}`} hit={h} copy={copy} active={selected === h.session_id}
                  onSelect={(id, idx) => void openSession(id, idx)} />
              ))}
            </ul>
          ) : (
            <ul className="sohbet-list" role="list" aria-label={copy.oturumSayisi(sessions.length)}>
              {sessions.map((s) => (
                <SessionRow key={s.id} s={s} copy={copy} active={selected === s.id} onSelect={(id) => void openSession(id)} />
              ))}
            </ul>
          )}
          {more && !listLoading && (
            <div><Button variant="ghost" onClick={() => void loadMore()}>{copy.dahaFazla}</Button></div>
          )}
          {listLoading && !listEmpty && <div className="skeleton" aria-busy="true" aria-label={copy.yukleniyor}><i /></div>}
        </section>

        <section className="box sohbet-reader" aria-label={copy.secimBaslik} aria-busy={detailLoading}>
          {!selected && (
            <SohbetEmpty title={copy.secimBaslik} hint={copy.secimIpucu} />
          )}
          {selected && detailLoading && (
            <div className="skeleton" aria-busy="true" aria-label={copy.yukleniyorMesaj}><i /><i /><i /></div>
          )}
          {selected && !detailLoading && detailError && <p className="meta error-text" role="alert">{detailError}</p>}
          {selected && detail && (
            <>
              <header className="sohbet-reader-head">
                <div className="sohbet-reader-title">
                  <strong title={detail.session.title ?? undefined}>{chatTitle(detail.session, copy)}</strong>
                  <span className="meta faint sohbet-reader-meta">
                    <span className="sohbet-badge" data-provider={detail.session.provider}>{providerBadge(detail.session.provider)}</span>
                    {[
                      detail.session.project,
                      formatWhen(detail.session.ended_at ?? detail.session.started_at, copy.locale),
                      copy.mesajSayisi(detail.session.message_count ?? 0),
                      copy.aracSayisi(detail.session.tool_count ?? 0),
                      detail.session.deleted ? copy.kaynakYok : "",
                    ].filter(Boolean).join(" · ")}
                  </span>
                  <span className="meta faint sohbet-reader-stats mono">
                    {formatTokens(detail.session.tokens_input)} / {formatTokens(detail.session.tokens_output)} {copy.token}
                    {detail.session.cost_estimate != null ? ` · ${formatCost(detail.session.cost_estimate)} ${copy.maliyet}` : ""}
                  </span>
                </div>
                <div className="sohbet-reader-actions">
                  {liveTerminal ? (
                    <Button variant="default" onClick={() => openAgentTarget({ terminal_id: liveTerminal, project_id: detail.session.project })}>
                      <Icon as={Play} size={14} /> {t("Açık terminaline git", "Go to its terminal")}
                    </Button>
                  ) : (detail.session.provider === "claude" || detail.session.provider === "codex") && !detail.session.deleted && (
                    // Oturum doğru hesapta `claude --resume` ya da `codex resume` ile yeni bir terminalde sürer (Geçmiş'teki ile aynı yol).
                    <Button variant="default" disabled={resumeBusy}
                      title={t("Bu oturumu aynı hesapla yeni bir terminalde sürdürür", "Resumes this session in a new terminal with the same account")}
                      onClick={() => {
                        setResumeBusy(true);
                        setDetailError("");
                        void continueHistory(detail.session.id.replace(/^(claude|codex):/, ""))
                          .catch((e: Error) => setDetailError(e.message || t("Oturum sürdürülemedi", "Could not resume the session")))
                          .finally(() => setResumeBusy(false));
                      }}>
                      <Icon as={Play} size={14} /> {resumeBusy ? t("Açılıyor…", "Opening…") : t("Terminalde sürdür", "Resume in terminal")}
                    </Button>
                  )}
                  <details className="sohbet-export">
                    <summary className="btn"><Icon as={Download} size={14} /> {copy.disaAktar}</summary>
                    <div className="sohbet-export-body">
                      <label className="sohbet-field">
                        <span className="meta">{copy.hedefKlasor}</span>
                        <PathInput value={exportDir} onChange={setExportDir} aria-label={copy.hedefKlasor} />
                      </label>
                      <div className="row">
                        <Button variant="default" disabled={exportBusy} onClick={() => void doExport("markdown")}>{copy.disaAktarMd}</Button>
                        <Button variant="ghost" disabled={exportBusy} onClick={() => void doExport("json")}>{copy.disaAktarJson}</Button>
                      </div>
                      {exportError && <span className="meta error-text" role="alert">{exportError}</span>}
                    </div>
                  </details>
                  <Button variant="ghost" onClick={() => {
                    setDeleteTarget({ id: detail.session.id, title: chatTitle(detail.session, copy) });
                    setDeleteError("");
                  }} aria-label={copy.sil}>
                    <Icon as={Trash2} size={14} /> {copy.sil}
                  </Button>
                </div>
              </header>
              {detail.truncated && <p className="meta faint" role="note">{copy.kisaltildi}</p>}
              {(msgGap !== null || msgPrevEnd > 0) && (
                <div><Button variant="ghost" disabled={msgLoading} onClick={() => void loadPreviousMessages()}>{copy.oncekiMesajlar}</Button></div>
              )}
              {detail.messages.length === 0 ? (
                <SohbetEmpty title={copy.mesajYok} />
              ) : (
                <ol className="sohbet-messages">
                  {detail.messages.map((m) => (
                    <li key={m.idx}><MessageCard m={m} copy={copy} highlight={highlightIdx === m.idx} /></li>
                  ))}
                </ol>
              )}
              {(msgNext < detail.total) && (
                <div><Button variant="ghost" disabled={msgLoading} onClick={() => void loadMoreMessages()}>{copy.dahaFazlaMesaj}</Button></div>
              )}
            </>
          )}
        </section>
      </div>

      <DeleteConfirm open={deleteTarget !== null} title={deleteTarget?.title ?? ""} copy={copy}
        busy={deleteBusy} error={deleteError} onCancel={() => setDeleteTarget(null)} onConfirm={() => void confirmDelete()} />
    </div>
  );
}
