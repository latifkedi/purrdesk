// W1-C + v0.3: Fikirler sayfası. Yerel SQLite fikirleri + canlı, salt-okunur vault fikirleri tek listede.
// Tüm metin React metin düğümü olarak basılır (HTML yorumlanmaz). Dışa aktarma: panoya Markdown (vault'a yazılmaz).
import { Copy, Download, Lightbulb, Plus, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Button, EmptyState, Icon } from "../../components/ui";
import {
  distinctCategories,
  filterIdeas,
  IDEA_POLL_MS,
  IDEA_SOURCE_LABEL,
  IDEA_STATUS_LABEL,
  IDEA_STATUSES,
  ideaKey,
  ideaSources,
  ideasToMarkdown,
  isVaultOnlyIdea,
  summarizeIdea,
  useIdeas,
} from "../../lib/ideas";
import type { IdeaSourceFilter, IdeaStatus } from "../../lib/ideas";
import type { Idea, IdeaCandidate } from "../../lib/protocol.gen";
import { TR } from "../../metin/tr";

const TITLE_MAX = 120;
const NOTE_MAX = 2000;
const SOURCE_FILTERS: readonly IdeaSourceFilter[] = ["hepsi", "yerel", "vault_inbox", "vault_not"];
const day = (ms: number) => new Intl.DateTimeFormat("tr-TR", { day: "numeric", month: "short", year: "numeric" }).format(new Date(ms));
const errText = (e: unknown) => (e instanceof Error ? e.message : TR.fikir.hataBilinmeyen);

function AddForm({ onDone }: { onDone: () => void }) {
  const add = useIdeas((s) => s.add);
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [status, setStatus] = useState<IdeaStatus>("demleniyor");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!title.trim() || busy) return;
    setBusy(true);
    try {
      await add(title, note, status);
      onDone();
    } catch (e) {
      setErr(errText(e));
      setBusy(false);
    }
  };
  return (
    <form className="box idea-form" aria-label={TR.fikir.yeniFormEtiket} onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <input className="input" aria-label={TR.fikir.baslikEtiket} placeholder={TR.fikir.baslikEtiket} maxLength={TITLE_MAX} value={title} autoFocus
        onChange={(e) => setTitle(e.target.value)} />
      <textarea className="input idea-note-input" aria-label={TR.fikir.notEtiket} placeholder={TR.fikir.notYer} maxLength={NOTE_MAX} rows={3}
        value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="row">
        <select className="select" aria-label={TR.fikir.durum} value={status} onChange={(e) => setStatus(e.target.value as IdeaStatus)}>
          {IDEA_STATUSES.map((s) => <option key={s} value={s}>{IDEA_STATUS_LABEL[s]}</option>)}
        </select>
        <span className="note-spacer" />
        <Button variant="ghost" onClick={onDone}>{TR.fikir.vazgec}</Button>
        <Button variant="primary" type="submit" disabled={!title.trim() || busy}>{TR.fikir.ekle}</Button>
      </div>
      {err && <span className="meta idea-err" role="alert">{err}</span>}
    </form>
  );
}

function ImportBox({ onDone }: { onDone: () => void }) {
  const candidates = useIdeas((s) => s.candidates);
  const importPicked = useIdeas((s) => s.importPicked);
  const [list, setList] = useState<IdeaCandidate[] | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    candidates().then((c) => { if (live) setList(c); }).catch((e) => { if (live) { setErr(errText(e)); setList([]); } });
    return () => { live = false; };
  }, [candidates]);
  const toggle = (o: string) => setPicked((p) => { const n = new Set(p); if (n.has(o)) n.delete(o); else n.add(o); return n; });
  const run = async () => {
    try {
      await importPicked((list ?? []).filter((c) => picked.has(c.origin)));
      onDone();
    } catch (e) {
      setErr(errText(e));
    }
  };
  return (
    <section className="box idea-import" aria-label={TR.fikir.importBaslik}>
      <div className="group-head">
        <h2 className="section-label">{TR.fikir.importBaslik}</h2>
        <span className="meta faint">{TR.fikir.importAciklama}</span>
      </div>
      {list === null ? <span className="meta faint">{TR.fikir.importTaraniyor}</span> : list.length === 0 ? (
        <span className="meta faint">{err || TR.fikir.importBos}</span>
      ) : (
        <ul className="idea-cands">
          {list.map((c) => (
            <li key={c.origin}>
              <label className="idea-cand">
                <input type="checkbox" checked={picked.has(c.origin)} onChange={() => toggle(c.origin)} />
                <span className="idea-cand-text">
                  <span className="idea-title" title={c.title}>{c.title}</span>
                  <span className="meta faint idea-cand-from">{c.category ? `${c.category} · ${c.file}` : c.file}</span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      {err && list !== null && list.length > 0 && <span className="meta idea-err" role="alert">{err}</span>}
      <div className="row">
        <span className="note-spacer" />
        <Button variant="ghost" onClick={onDone}>{TR.fikir.kapat}</Button>
        <Button variant="primary" disabled={picked.size === 0} onClick={() => void run()}>{TR.fikir.importEkle(picked.size)}</Button>
      </div>
    </section>
  );
}

export function IdeaRow({ idea, initialExpanded = false }: { idea: Idea; initialExpanded?: boolean }) {
  const setStatus = useIdeas((s) => s.setStatus);
  const remove = useIdeas((s) => s.remove);
  const adopt = useIdeas((s) => s.adopt);
  const [err, setErr] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(initialExpanded);
  const vaultOnly = isVaultOnlyIdea(idea);
  const sources = ideaSources(idea);
  const display = useMemo(() => summarizeIdea(idea.title, idea.note), [idea.title, idea.note]);
  const guard = async (fn: () => Promise<void>) => {
    setErr("");
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const metaParts: string[] = [];
  if (idea.category) metaParts.push(idea.category);
  if (idea.file) metaParts.push(idea.file);
  if (idea.created_at > 0) metaParts.push(day(idea.created_at));

  return (
    <li className="idea-row" data-status={idea.status} data-source={idea.source} data-expanded={expanded || undefined} data-testid={`idea-${ideaKey(idea)}`}>
      <div className="idea-main">
        <div className="idea-head">
          <span className="idea-title" title={idea.title}>{idea.title}</span>
          {sources.map((src) => (
            <span key={src} className="account-badge" title={vaultOnly ? TR.fikir.saltOkunurIpucu : undefined}>
              {IDEA_SOURCE_LABEL[src]}
            </span>
          ))}
        </div>
        {!expanded && display.summary && <span className="idea-summary">{display.summary}</span>}
        {expanded && display.fullNote && <div className="idea-detail">{display.fullNote}</div>}
        {display.expandable && (
          <button
            type="button"
            className="btn idea-toggle"
            data-variant="ghost"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? "Daralt" : "Devamını göster"}
          </button>
        )}
        {metaParts.length > 0 && <span className="meta faint">{metaParts.join(" · ")}</span>}
        {err && <span className="meta idea-err" role="alert">{err}</span>}
      </div>
      <div className="idea-actions">
        {vaultOnly ? (
          <>
            <span className="account-badge" title={TR.fikir.saltOkunurIpucu}>{IDEA_STATUS_LABEL[idea.status]}</span>
            <Button variant="ghost" disabled={busy} title={TR.fikir.masayaAlIpucu} onClick={() => void guard(() => adopt(idea))}>
              {TR.fikir.masayaAl}
            </Button>
          </>
        ) : (
          <>
            <select className="select" aria-label={`${TR.fikir.durum}: ${idea.title}`} value={idea.status} disabled={busy}
              onChange={(e) => void guard(() => setStatus(idea.id, e.target.value as IdeaStatus))}>
              {IDEA_STATUSES.map((s) => <option key={s} value={s}>{IDEA_STATUS_LABEL[s]}</option>)}
            </select>
            {confirm ? (
              <>
                <Button variant="ghost" disabled={busy} onClick={() => void guard(() => remove(idea.id))}>{TR.fikir.sil}</Button>
                <Button variant="ghost" disabled={busy} onClick={() => setConfirm(false)}>{TR.fikir.vazgec}</Button>
              </>
            ) : (
              <Button variant="ghost" aria-label={`${TR.fikir.sil}: ${idea.title}`} title={TR.fikir.sil} onClick={() => setConfirm(true)}>
                <Icon as={Trash2} size={14} />
              </Button>
            )}
          </>
        )}
      </div>
    </li>
  );
}

export function IdeasPage() {
  const ideas = useIdeas((s) => s.ideas);
  const loaded = useIdeas((s) => s.loaded);
  const error = useIdeas((s) => s.error);
  const load = useIdeas((s) => s.load);
  const [statusFilter, setStatusFilter] = useState<IdeaStatus | "hepsi">("hepsi");
  const [sourceFilter, setSourceFilter] = useState<IdeaSourceFilter>("hepsi");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const [copied, setCopied] = useState("");

  useEffect(() => {
    void load();
    const t = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, IDEA_POLL_MS); // yedek yoklama (asıl yenileme ideas.changed)
    return () => clearInterval(t);
  }, [load]);

  const categories = useMemo(() => distinctCategories(ideas), [ideas]);
  const activeCategory = categoryFilter && categories.includes(categoryFilter) ? categoryFilter : "";
  const shown = useMemo(
    () => filterIdeas(ideas, { status: statusFilter, source: sourceFilter, category: activeCategory, query }),
    [ideas, statusFilter, sourceFilter, activeCategory, query],
  );
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(ideasToMarkdown(shown));
      setCopied(TR.fikir.panoKopyalandi);
    } catch {
      setCopied(TR.fikir.panoHata);
    }
    setTimeout(() => setCopied(""), 3000);
  };

  return (
    <div className="stack idea-page">
      <div className="row idea-bar">
        <div className="seg" role="radiogroup" aria-label={TR.fikir.durumSuzgecEtiket}>
          {(["hepsi", ...IDEA_STATUSES] as const).map((s) => (
            <button key={s} type="button" role="radio" aria-checked={statusFilter === s} onClick={() => setStatusFilter(s)}>
              {s === "hepsi" ? `${TR.fikir.hepsi} ${ideas.length}` : `${IDEA_STATUS_LABEL[s]} ${ideas.filter((i) => i.status === s).length}`}
            </button>
          ))}
        </div>
        <span className="note-spacer" />
        {copied && <span className="meta faint" role="status">{copied}</span>}
        <Button variant="ghost" onClick={() => void copy()} disabled={shown.length === 0} title={TR.fikir.disaAktarIpucu}>
          <Icon as={Copy} size={14} />{TR.fikir.disaAktar}
        </Button>
        <Button variant="ghost" onClick={() => { setImporting((v) => !v); setAdding(false); }}>
          <Icon as={Download} size={14} />{TR.fikir.iceAktar}
        </Button>
        <Button variant="primary" onClick={() => { setAdding((v) => !v); setImporting(false); }}>
          <Icon as={Plus} size={14} />{TR.fikir.yeniFikir}
        </Button>
      </div>
      <div className="row idea-bar">
        <input
          className="input"
          type="search"
          style={{ flex: "1 1 220px", minWidth: 160 }}
          aria-label={TR.fikir.araEtiket}
          placeholder={TR.fikir.araYer}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          className="select"
          aria-label={TR.fikir.kaynakSuzgecEtiket}
          value={sourceFilter}
          onChange={(e) => setSourceFilter(e.target.value as IdeaSourceFilter)}
        >
          {SOURCE_FILTERS.map((sf) => <option key={sf} value={sf}>{TR.fikir.kaynakSuzgec[sf]}</option>)}
        </select>
        {categories.length > 0 && (
          <select
            className="select"
            aria-label={TR.fikir.kategoriSuzgecEtiket}
            value={activeCategory}
            onChange={(e) => setCategoryFilter(e.target.value)}
          >
            <option value="">{TR.fikir.kategoriHepsi}</option>
            {categories.map((cat) => <option key={cat} value={cat}>{cat}</option>)}
          </select>
        )}
      </div>
      {adding && <AddForm onDone={() => setAdding(false)} />}
      {importing && <ImportBox onDone={() => setImporting(false)} />}
      {error && <span className="meta idea-err" role="alert">{TR.fikir.okunamadi} {error}</span>}
      <section className="box idea-list-box" aria-label={TR.fikir.bolumEtiket}>
        {!loaded ? <span className="meta faint">{TR.fikir.yukleniyor}</span> : shown.length === 0 ? (
          <EmptyState
            title={ideas.length === 0 ? TR.fikir.bosBaslik : TR.fikir.suzgecBosBaslik}
            hint={ideas.length === 0 ? TR.fikir.bosIpucu : TR.fikir.suzgecBosIpucu}
          />
        ) : (
          <ul className="idea-list" aria-label={TR.fikir.listeEtiket}>
            {shown.map((i) => <IdeaRow key={ideaKey(i)} idea={i} />)}
          </ul>
        )}
      </section>
      <span className="meta faint"><Icon as={Lightbulb} size={12} /> {TR.fikir.altNot}</span>
    </div>
  );
}
