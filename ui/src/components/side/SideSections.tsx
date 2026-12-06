// W2-E madde 3: yan panelin orta bölümü. Veri store'da hazır (yeni daemon komutu yok); bölümler daraltılabilir.
// Dar pencerede (≤960 px) yalnız ikonlu kısayollar kalır (.side-sec gizlenir). Metinler yalnız React metin düğümü.
import { ChevronDown, ChevronRight, Lightbulb } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { agentDisplayName, isFinishedAgent, readTabNames, sortAgents } from "../../lib/agents";
import { AGENT_LABEL, formatPct, isClosedTaskStatus } from "../../lib/format";
import { limitSummary } from "../../lib/limitView";
import { orderedProjects, RECENT_PROJECT_LIMIT } from "../../lib/projects";
import type { Task } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { ObsidianButton } from "../ObsidianButton";
import { splitTasks } from "../TaskBoard";
import { Dot, Icon } from "../ui";

const MAX_AGENTS = 5;
const COLLAPSE_KEY = "masa_side_collapsed";

function readCollapsed(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(COLLAPSE_KEY);
    const v = raw ? (JSON.parse(raw) as unknown) : null;
    return v && typeof v === "object" ? (v as Record<string, boolean>) : {};
  } catch {
    return {};
  }
}

function SideSection({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  const [closed, setClosed] = useState(() => readCollapsed()[id] === true);
  const toggle = () => {
    const next = !closed;
    setClosed(next);
    try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify({ ...readCollapsed(), [id]: next })); } catch { /* depolama kapalı: yalnız bu oturumda */ }
  };
  return (
    <section className="side-sec" aria-label={title}>
      <button type="button" className="side-sec-head" aria-expanded={!closed} onClick={toggle}>
        <Icon as={closed ? ChevronRight : ChevronDown} size={14} />{title}
      </button>
      {!closed && <div className="side-sec-body">{children}</div>}
    </section>
  );
}

function SideRow({ title, onClick, lead, children }: { title: string; onClick(): void; lead?: ReactNode; children: ReactNode }) {
  return (
    <button type="button" className="side-row" title={title} onClick={onClick}>
      {lead}<span className="side-row-text">{children}</span>
    </button>
  );
}

function ActiveAgents() {
  const agents = useStore((s) => s.agents);
  const terminals = useStore((s) => s.terminals);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const go = useStore((s) => s.go);
  const view = useMemo(() => {
    const tmap = new Map(terminals.map((t) => [t.id, t]));
    const pmap = new Map(projects.map((p) => [p.id, p]));
    const tabs = readTabNames(settings);
    const live = sortAgents(agents.filter((a) => !isFinishedAgent(a)));
    return {
      total: live.length,
      rows: live.slice(0, MAX_AGENTS).map((a) => ({
        a, label: AGENT_LABEL[a.state] ?? AGENT_LABEL.unknown,
        name: agentDisplayName(a, tmap, pmap, tabs),
      })),
    };
  }, [agents, terminals, projects, settings]);
  if (view.total === 0) return <span className="side-empty meta faint">Çalışan ajan yok</span>;
  return (
    <>
      {view.rows.map(({ a, label, name }) => (
        <SideRow key={a.session_id} title={`${name} · ${label.text}`}
          lead={<Dot tone={label.tone} pulse={label.pulse} shape={label.shape} label={label.text} />}
          onClick={() => (a.terminal_id ? go("terminals", { terminalId: a.terminal_id })
            : a.project_id ? go("project", { projectId: a.project_id }) : go("terminals"))}>
          {name}
        </SideRow>
      ))}
      {view.total > MAX_AGENTS && (
        <SideRow title="Tüm ajanlar ve terminaller" onClick={() => go("terminals")}>+{view.total - MAX_AGENTS} ajan daha</SideRow>
      )}
    </>
  );
}

export function TaskSummaryContent({
  tasks,
  attentionCount,
  now,
  onOpenTasks,
  onOpenAttention,
}: {
  tasks: Task[];
  attentionCount: number;
  now: number;
  onOpenTasks(): void;
  onOpenAttention(): void;
}) {
  const { fresh, old } = useMemo(
    () => splitTasks(tasks.filter((t) => !isClosedTaskStatus(t.status)), now),
    [tasks, now],
  );
  const openCount = fresh.length;
  const oldCount = old.length;
  const taskTitle = `${openCount} açık görev${oldCount > 0 ? ` · ${oldCount} eski` : ""} · Şefler sayfasını aç`;
  return (
    <>
      <SideRow title={taskTitle} onClick={onOpenTasks}>
        <span className="side-count" data-zero={openCount === 0}>{openCount}</span> açık görev
        {oldCount > 0 && <span className="side-stale meta faint"> · {oldCount} eski</span>}
      </SideRow>
      <SideRow title={`${attentionCount} oturum dikkat bekliyor · Ajanlar sayfasını aç`} onClick={onOpenAttention}>
        <span className="side-count" data-zero={attentionCount === 0} data-warn={attentionCount > 0}>{attentionCount}</span> dikkat bekliyor
      </SideRow>
    </>
  );
}

function TaskSummary() {
  const tasks = useStore((s) => s.tasks);
  const attention = useStore((s) => s.attention);
  const go = useStore((s) => s.go);
  const now = useNow();
  return (
    <TaskSummaryContent
      tasks={tasks}
      attentionCount={attention.length}
      now={now}
      onOpenTasks={() => go("chiefs")}
      onOpenAttention={() => go("terminals")}
    />
  );
}

function QuickProjects() {
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const go = useStore((s) => s.go);
  const now = useNow();
  const list = useMemo(() => orderedProjects(projects, settings, now).slice(0, RECENT_PROJECT_LIMIT), [projects, settings, now]);
  if (list.length === 0) return <span className="side-empty meta faint">Proje yok</span>;
  return (
    <>
      {list.map((p) => (
        <SideRow key={p.id} title={p.name} onClick={() => go("project", { projectId: p.id })}>{p.name}</SideRow>
      ))}
    </>
  );
}

function bar(pct: number | null) {
  const v = pct == null ? 0 : Math.max(0, Math.min(100, pct));
  return (
    <span className="side-bar" data-level={pct == null ? "none" : v >= 90 ? "high" : v >= 70 ? "mid" : "low"} aria-hidden="true">
      <i style={{ width: `${v}%` }} />
    </span>
  );
}

function LimitMini() {
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const limit = useStore((s) => s.limit);
  const go = useStore((s) => s.go);
  const now = useNow();
  const sum = limitSummary(accounts, selected, limit, now);
  if (sum.source === "none") {
    return <SideRow title="Limit ölçümü yok · Limit sayfasını aç" onClick={() => go("panel", { panelId: "limit" })}>Limit: ölçüm yok</SideRow>;
  }
  const text = `5 saat ${formatPct(sum.fivePct)}, hafta ${formatPct(sum.weekPct)}${sum.stale ? " (eski ölçüm)" : ""}`;
  return (
    <button type="button" className="side-limit" title={`${text} · Limit sayfasını aç`} aria-label={`Limit: ${text}`}
      data-stale={sum.stale || undefined} onClick={() => go("panel", { panelId: "limit" })}>
      <span className="side-limit-line"><span>5s</span>{bar(sum.fivePct)}<span className="mono">{formatPct(sum.fivePct)}</span></span>
      <span className="side-limit-line"><span>Hft</span>{bar(sum.weekPct)}<span className="mono">{formatPct(sum.weekPct)}</span></span>
    </button>
  );
}

function Shortcut({ icon, label, onClick, tone }: { icon: LucideIcon; label: string; onClick(): void; tone?: "rose" }) {
  return (
    <button type="button" className="side-btn" title={label} aria-label={label} onClick={onClick} data-tone={tone}>
      <Icon as={icon} size={18} /><span className="side-label">{label}</span>
    </button>
  );
}

/** Gezinme düğmeleriyle Ayarlar arasındaki dolgu: ajanlar, görevler, son projeler, limit, kısayollar. */
export function SideSections() {
  const go = useStore((s) => s.go);
  return (
    <div className="side-sections">
      <SideSection id="agents" title="Aktif ajanlar"><ActiveAgents /></SideSection>
      <SideSection id="tasks" title="Görevler"><TaskSummary /></SideSection>
      <SideSection id="projects" title="Son projeler"><QuickProjects /></SideSection>
      <SideSection id="limit" title="Limit"><LimitMini /></SideSection>
      <div className="side-shortcuts">
        <Shortcut icon={Lightbulb} label="Fikirler" tone="rose" onClick={() => go("panel", { panelId: "ideas" })} />
        <ObsidianButton variant="side" label="Obsidian'da aç" />
      </div>
    </div>
  );
}
