// Projeler: varsayılan en son değişen 5 proje; satıra tıklayınca durum/faz/sonraki eylem/devir ayrıntısı açılır.
import { ChevronDown, ChevronRight, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { setProjectPin } from "../../app/actions";
import { Dot, WorkerText, Icon, Segmented } from "../../components/ui";
import { projectAgentDots } from "../../lib/agents";
import type { Shape, Tone } from "../../lib/format";
import {
  classifyProject,
  formatShortDate,
  hasLiveWorker,
  readPins,
  readShowAllProjects,
  recentProjects,
  workerStale,
  writeShowAllProjects,
  RECENT_PROJECT_LIMIT,
} from "../../lib/projects";
import type { Pin } from "../../lib/projects";
import type { Agent, Project, SkippedCards } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { t } from "../../lib/dil";
import { AGENT_LABEL, foldSearch } from "../../lib/format";
import { agentLook, LookIcon } from "../../components/AgentPulse";

const PAGE_SIZE = 50;

export const PIN_OPTIONS: { id: Pin; label: string }[] = [
  { id: "otomatik", label: t("Otomatik", "Auto") }, { id: "aktif", label: t("Aktif", "Active") }, { id: "pasif", label: t("Pasif", "Inactive") },
];

export function PinControl({ project }: { project: Project }) {
  const pin = useStore((s) => readPins(s.settings)[project.id]) ?? "otomatik";
  const [error, setError] = useState("");
  return (
    <>
      <Segmented label={t(`${project.name} sabitleme`, `${project.name} pinning`)} value={pin} options={PIN_OPTIONS}
        onChange={(p) => { setError(""); setProjectPin(project.id, p).catch((e: Error) => setError(e.message)); }} />
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </>
  );
}

function Row({ p, bucket, attention, dots, now, expanded, onToggle }: {
  p: Project;
  bucket: "aktif" | "pasif";
  attention: boolean;
  dots: { tone: Tone; pulse: boolean; shape?: Shape; state: Agent["state"]; sessionId: string }[];
  now: number;
  expanded: boolean;
  onToggle(): void;
}) {
  const go = useStore((s) => s.go);
  const live = hasLiveWorker(p, now);
  const headTone = dots[0]?.tone ?? (attention ? "violet" : live ? "green" : "gray");
  const shortDate = formatShortDate(p.updated, now);

  return (
    <div className="proj-row" role="listitem" data-expanded={expanded} data-tone={headTone}>
      <button
        type="button"
        className="proj-row-head hoverable"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <span className="proj-mono" aria-hidden="true">{p.name.trim().charAt(0).toLocaleUpperCase("tr")}</span>
        <Dot tone={headTone} pulse={dots[0]?.pulse ?? false} shape={dots[0]?.shape} />
        <span className="proj-row-copy">
          <span className="proj-row-name">{p.name}</span>
          {(p.phase || p.status) && <span className="meta faint proj-row-sub">{p.phase || p.status}</span>}
        </span>
        <span className="proj-row-step">
          {!expanded && p.next_action && <>
            <span className="meta faint">{t("Sıradaki", "Next")}</span>
            <span className="proj-row-step-text">{p.next_action}</span>
          </>}
        </span>
        {dots.length > 1 && (
          <span className="proj-agent-dots">
            {dots.slice(1, 4).map((d) => <Dot key={d.sessionId} tone={d.tone} pulse={d.pulse} shape={d.shape} />)}
            {dots.length > 4 && <span className="meta faint">+{dots.length - 4}</span>}
          </span>
        )}
        {dots[0] && (
          <span className="state-chip" data-tone={dots[0].tone}>
            <LookIcon look={agentLook(dots[0].tone, dots[0].shape, false)} />
            <span className="meta agent-state">{(AGENT_LABEL[dots[0].state] ?? AGENT_LABEL.unknown).text}</span>
          </span>
        )}
        {shortDate && (
          <span className="meta faint proj-row-date" title={p.updated ? t(`Devir ${p.updated}`, `Handoff ${p.updated}`) : undefined}>
            {shortDate}
          </span>
        )}
        <span className="proj-row-chevron" aria-hidden="true">
          <Icon as={expanded ? ChevronDown : ChevronRight} size={14} />
        </span>
      </button>
      {expanded && (
        <div className="proj-row-detail">
          <dl className="proj-detail-kv meta">
            <div className="proj-detail-pair">
              <dt>{t("Durum", "Status")}</dt>
              <dd>{p.status || t("Belirtilmemiş", "Not set")}{bucket === "pasif" ? t(" (Pasif)", " (Inactive)") : ""}</dd>
            </div>
            {p.phase && (
              <div className="proj-detail-pair">
                <dt>{t("Faz", "Phase")}</dt>
                <dd>{p.phase}</dd>
              </div>
            )}
            {p.next_action && (
              <div className="proj-detail-pair">
                <dt>{t("Sonraki eylem", "Next action")}</dt>
                <dd>{p.next_action}</dd>
              </div>
            )}
            {p.updated && (
              <div className="proj-detail-pair">
                <dt>{t("Devir tarihi", "Handoff date")}</dt>
                <dd>{p.updated}</dd>
              </div>
            )}
          </dl>
          {p.workers.length > 0 && (
            <div className="proj-workers">
              {p.workers.map((w) => (
                <span key={w.text} className="worker-line" data-stale={workerStale(w, now)} title={w.text}>
                  <Dot tone={workerStale(w, now) ? "gray" : "green"} />
                  <WorkerText text={w.text} now={now} />
                  {workerStale(w, now) && <span className="stale-tag">{t("eski (>2sa)", "old (>2h)")}</span>}
                </span>
              ))}
            </div>
          )}
          <div className="proj-detail-actions">
            <button
              type="button"
              className="btn"
              data-variant="primary"
              onClick={() => go("project", { projectId: p.id })}
              aria-label={t(`${p.name} projesini aç`, `Open project ${p.name}`)}
            >
              {t("Proje sayfasına git", "Go to the project page")}
            </button>
            <PinControl project={p} />
          </div>
        </div>
      )}
    </div>
  );
}

/** Listeye giremeyen kartların sayısı ve eksik satırları: kart sessizce kaybolmasın. Ad ve yol daemon'dan gelmez. */
export function SkippedCardsNote({ cards }: { cards: SkippedCards | null }) {
  const eksik = cards ? [
    { n: cards.frontmatter ?? 0, text: t("en üstteki --- bölümü yok ya da okunamıyor", "the --- section at the top is missing or can't be read") },
    { n: cards.type ?? 0, text: t("type: proje satırı yok", "the type: proje line is missing") },
    { n: cards.id ?? 0, text: t("id satırı yok", "the id line is missing") },
    { n: cards.sensitivity ?? 0, text: t("sensitivity satırı yok ya da E0-E3 değil", "the sensitivity line is missing or isn't E0-E3") },
  ].filter((x) => x.n > 0) : [];
  const total = eksik.reduce((sum, x) => sum + x.n, 0);
  if (total === 0) return null;
  return (
    <div className="proj-skipped meta" role="status">
      <strong>{t(`${total} proje kartı listede değil`, total === 1 ? "1 project card isn't in the list" : `${total} project cards aren't in the list`)}</strong>
      <ul>{eksik.map((x) => <li key={x.text}>{x.n} × {x.text}</li>)}</ul>
      <span>{t("Eksik satırı vault'taki kartın en üstüne ekle; proje kendiliğinden listeye gelir.", "Add the missing line at the top of the card in your vault; the project then appears on its own.")}</span>
    </div>
  );
}

export function Projects() {
  const skippedCards = useStore((s) => s.skippedCards);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const now = useNow();
  const [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState<boolean>(() => readShowAllProjects());
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [limit, setLimit] = useState(PAGE_SIZE);

  const toggleShowAll = (next: boolean) => {
    setShowAll(next);
    writeShowAllProjects(next);
  };

  const pins = readPins(settings);
  const attnIds = new Set(attention.flatMap((a) => (a.project_id ? [a.project_id] : [])));
  const q = foldSearch(query.trim());
  const ordered = useMemo(() => recentProjects(projects, now), [projects, now]);
  const sorted = useMemo(
    () =>
      ordered.filter((p) => {
        if (!q) return true;
        const hay = [p.name, p.phase ?? "", p.status ?? "", p.next_action ?? ""].join(" ");
        return foldSearch(hay).includes(q);
      }),
    [ordered, q],
  );

  const visible = q || showAll ? sorted.slice(0, limit) : sorted.slice(0, RECENT_PROJECT_LIMIT);
  const remaining = (q || showAll) ? Math.max(0, sorted.length - visible.length) : 0;

  return (
    <div className="view-pad">
      <div className="page-head">
        <div>
          <h1 className="page-title">{t("Projeler", "Projects")}</h1>
          <p className="meta">{t("Son değişen projeler üstte. Ayrıntı ve proje sayfası bağlantısı için satıra tıkla.", "Recently changed projects first. Click a row for details and a link to the project page.")}</p>
        </div>
      </div>
      <div className="projects-bar">
        <div className="search-field">
          <Search size={14} aria-hidden="true" />
          <input type="search" className="input projects-search" value={query}
            onChange={(e) => setQuery(e.target.value)} placeholder={t("Proje ara…", "Search projects…")} aria-label={t("Proje ara", "Search projects")} />
        </div>
        <span className="meta faint">{ visible.length } / {projects.length} {t("proje", "projects")}</span>
      </div>
      <SkippedCardsNote cards={skippedCards} />
      <section className="group" aria-label={t("Proje listesi", "Project list")}>
        <div className="list proj-list list-motion" role="list">
          {visible.length === 0 && (
            <div className="item"><span className="faint">{q ? t("Eşleşen proje yok", "No matching projects") : t("Proje yok", "No projects")}</span></div>
          )}
          {visible.map((p) => (
            <Row
              key={p.id}
              p={p}
              bucket={classifyProject(p, pins[p.id], now)}
              attention={attnIds.has(p.id)}
              dots={projectAgentDots(p.id, agents, attention)}
              now={now}
              expanded={expandedId === p.id}
              onToggle={() => setExpandedId((cur) => (cur === p.id ? null : p.id))}
            />
          ))}
        </div>
        {!q && sorted.length > RECENT_PROJECT_LIMIT && (
          <div className="proj-more">
            {showAll ? (
              <button type="button" className="btn" data-variant="ghost" onClick={() => toggleShowAll(false)}>
                {t("Daha az göster", "Show less")}
              </button>
            ) : (
              <button type="button" className="btn" data-variant="ghost" onClick={() => toggleShowAll(true)}>
                {t("Tümünü gör", "See all")} ({sorted.length})
              </button>
            )}
          </div>
        )}
        {remaining > 0 && (
          <div>
            <button type="button" className="btn" onClick={() => setLimit((prev) => prev + PAGE_SIZE)}>
              {t(`Daha fazla göster (${remaining} kaldı)`, `Show more (${remaining} left)`)}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
