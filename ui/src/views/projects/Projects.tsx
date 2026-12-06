// Projeler: varsayılan en son değişen 5 proje; satıra tıklayınca durum/faz/sonraki eylem/devir ayrıntısı açılır.
import { ChevronDown, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { setProjectPin } from "../../app/actions";
import { Dot, WorkerText, Icon, Segmented } from "../../components/ui";
import { projectAgentDots } from "../../lib/agents";
import type { Shape, Tone } from "../../lib/format";
import {
  RECENT_PROJECT_LIMIT,
  classifyProject,
  formatShortDate,
  hasLiveWorker,
  readPins,
  readShowAllProjects,
  recentProjects,
  workerStale,
  writeShowAllProjects,
} from "../../lib/projects";
import type { Pin } from "../../lib/projects";
import type { Project } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";

const PAGE_SIZE = 50;

export const PIN_OPTIONS: { id: Pin; label: string }[] = [
  { id: "otomatik", label: "Otomatik" }, { id: "aktif", label: "Aktif" }, { id: "pasif", label: "Pasif" },
];

export function PinControl({ project }: { project: Project }) {
  const pin = useStore((s) => readPins(s.settings)[project.id]) ?? "otomatik";
  const [error, setError] = useState("");
  return (
    <>
      <Segmented label={`${project.name} sabitleme`} value={pin} options={PIN_OPTIONS}
        onChange={(p) => { setError(""); setProjectPin(project.id, p).catch((e: Error) => setError(e.message)); }} />
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </>
  );
}

function Row({ p, bucket, attention, dots, now, expanded, onToggle }: {
  p: Project;
  bucket: "aktif" | "pasif";
  attention: boolean;
  dots: { tone: Tone; pulse: boolean; shape?: Shape; sessionId: string }[];
  now: number;
  expanded: boolean;
  onToggle(): void;
}) {
  const go = useStore((s) => s.go);
  const live = hasLiveWorker(p, now);
  const headTone = dots[0]?.tone ?? (attention ? "violet" : live ? "green" : "gray");
  const shortDate = formatShortDate(p.updated, now);

  return (
    <div className="proj-row" role="listitem" data-expanded={expanded}>
      <button
        type="button"
        className="proj-row-head hoverable"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <Dot tone={headTone} pulse={dots[0]?.pulse ?? false} shape={dots[0]?.shape} />
        <span className="proj-row-name">{p.name}</span>
        {dots.length > 1 && (
          <span className="proj-agent-dots">
            {dots.slice(1, 4).map((d) => <Dot key={d.sessionId} tone={d.tone} pulse={d.pulse} shape={d.shape} />)}
            {dots.length > 4 && <span className="meta faint">+{dots.length - 4}</span>}
          </span>
        )}
        {shortDate && (
          <span className="meta faint proj-row-date" title={p.updated ? `Devir ${p.updated}` : undefined}>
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
              <dt>Durum</dt>
              <dd>{p.status || "Belirtilmemiş"}{bucket === "pasif" ? " (Pasif)" : ""}</dd>
            </div>
            {p.phase && (
              <div className="proj-detail-pair">
                <dt>Faz</dt>
                <dd>{p.phase}</dd>
              </div>
            )}
            {p.next_action && (
              <div className="proj-detail-pair">
                <dt>Sonraki eylem</dt>
                <dd>{p.next_action}</dd>
              </div>
            )}
            {p.updated && (
              <div className="proj-detail-pair">
                <dt>Devir tarihi</dt>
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
                  {workerStale(w, now) && <span className="stale-tag">eski (&gt;2sa)</span>}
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
              aria-label={`${p.name} projesini aç`}
            >
              Proje sayfasına git
            </button>
            <PinControl project={p} />
          </div>
        </div>
      )}
    </div>
  );
}

export function Projects() {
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
  const q = query.trim().toLocaleLowerCase("tr");
  const ordered = useMemo(() => recentProjects(projects, now), [projects, now]);
  const sorted = useMemo(
    () =>
      ordered.filter((p) => {
        if (!q) return true;
        const hay = [p.name, p.phase ?? "", p.status ?? "", p.next_action ?? ""].join(" ").toLocaleLowerCase("tr");
        return hay.includes(q);
      }),
    [ordered, q],
  );

  const visible = q || showAll ? sorted.slice(0, limit) : sorted.slice(0, RECENT_PROJECT_LIMIT);
  const remaining = (q || showAll) ? Math.max(0, sorted.length - visible.length) : 0;

  return (
    <div className="view-pad">
      <div className="page-head">
        <div>
          <h1 className="page-title">Projeler</h1>
          <p className="meta">Son değişen projeler üstte. Ayrıntı ve proje sayfası bağlantısı için satıra tıkla.</p>
        </div>
      </div>
      <div className="projects-bar">
        <input type="search" className="input projects-search" value={query}
          onChange={(e) => setQuery(e.target.value)} placeholder="Proje ara…" aria-label="Proje ara" />
        <span className="meta faint">{ visible.length } / {projects.length} proje</span>
      </div>
      <section className="group" aria-label="Proje listesi">
        <div className="list proj-list list-motion" role="list">
          {visible.length === 0 && (
            <div className="item"><span className="faint">Eşleşen proje yok</span></div>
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
                Daha az göster
              </button>
            ) : (
              <button type="button" className="btn" data-variant="ghost" onClick={() => toggleShowAll(true)}>
                Tümünü gör ({sorted.length})
              </button>
            )}
          </div>
        )}
        {remaining > 0 && (
          <div>
            <button type="button" className="btn" onClick={() => setLimit((prev) => prev + PAGE_SIZE)}>
              Daha fazla göster ({remaining} kaldı)
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
