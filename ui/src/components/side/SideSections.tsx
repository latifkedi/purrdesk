// W2-E madde 3: yan panelin orta bölümü. Veri store'da hazır (yeni daemon komutu yok); bölümler daraltılabilir.
// Dar pencerede (≤960 px) yalnız ikonlu kısayollar kalır (.side-sec gizlenir). Metinler yalnız React metin düğümü.
import { ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { agentDisplayName, isFinishedAgent, readTabNames, sortAgents } from "../../lib/agents";
import { AGENT_LABEL, isClosedTaskStatus } from "../../lib/format";
import { orderedProjects, RECENT_PROJECT_LIMIT } from "../../lib/projects";
import type { Task } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { agentLook, LookIcon } from "../AgentPulse";
import { ObsidianButton } from "../ObsidianButton";
import { splitTasks } from "../TaskBoard";
import { Dot, Icon } from "../ui";
import { t } from "../../lib/dil";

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

function SideSection({ id, title, count = 0, children }: { id: string; title: string; count?: number; children: ReactNode }) {
  const [closed, setClosed] = useState(() => readCollapsed()[id] === true);
  const toggle = () => {
    const next = !closed;
    setClosed(next);
    try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify({ ...readCollapsed(), [id]: next })); } catch { /* depolama kapalı: yalnız bu oturumda */ }
  };
  return (
    <section className="side-sec" aria-label={title}>
      <button type="button" className="side-sec-head" aria-expanded={!closed} onClick={toggle}>
        {title}<span className="side-sec-chev" aria-hidden="true"><Icon as={ChevronRight} size={13} /></span>
        {count > 0 && <span className="side-sec-count" aria-hidden="true">{count}</span>}
      </button>
      {/* v3: içerik kapanınca sökülmez; ızgara satırı 0fr ↔ 1fr kayar (pürüzsüz açılır/kapanır), kapalıyken odaklanamaz. */}
      <div className="side-sec-fold" data-open={!closed} inert={closed || undefined}>
        <div className="side-sec-body">{children}</div>
      </div>
    </section>
  );
}

/** Satır: solda sabit simge yuvası (gezinme simgeleriyle aynı eksen), ortada ad, sağda isteğe bağlı sayı. */
function SideRow({ title, onClick, lead, end, children }: { title: string; onClick(): void; lead?: ReactNode; end?: ReactNode; children: ReactNode }) {
  return (
    <button type="button" className="side-row" title={title} onClick={onClick}>
      <span className="side-lead">{lead}</span><span className="side-row-text">{children}</span>{end}
    </button>
  );
}

/** "yer · iş" adında yer önde ve tam, iş soluk; sığmayan ad noktayla kesilmez, ucu söner (tamamı ipucunda). */
function SideName({ name }: { name: string }) {
  const i = name.indexOf(" · ");
  return i < 0 ? <>{name}</> : <>{name.slice(0, i)}<span className="side-name-rest">{name.slice(i)}</span></>;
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
        // Purrdesk dışında açılan oturumun uzun açıklaması ipucunda; dar satırda kısa hâli.
        short: !a.terminal_id && !a.desktop && a.project_id && pmap.get(a.project_id)
          ? `${pmap.get(a.project_id)!.name} · ${t("dışarıda", "outside")}` : null,
      })),
    };
  }, [agents, terminals, projects, settings]);
  if (view.total === 0) return <span className="side-empty meta faint">{t("Çalışan ajan yok", "No agents running")}</span>;
  return (
    <>
      {view.rows.map(({ a, label, name, short }) => (
        <SideRow key={a.session_id} title={`${name} · ${label.text}`}
          lead={<Dot tone={label.tone} pulse={label.pulse} shape={label.shape} label={label.text} />}
          end={<span className="side-look" data-tone={label.tone} aria-hidden="true"><LookIcon look={agentLook(label.tone, label.shape, false)} size={13} /></span>}
          onClick={() => (a.terminal_id ? go("terminals", { terminalId: a.terminal_id })
            : a.project_id ? go("project", { projectId: a.project_id }) : go("terminals"))}>
          <SideName name={short ?? name} />
        </SideRow>
      ))}
      {view.total > MAX_AGENTS && (
        <SideRow title={t("Tüm ajanlar ve terminaller", "All agents and terminals")} onClick={() => go("terminals")}>+{view.total - MAX_AGENTS} {t("ajan daha", "more agents")}</SideRow>
      )}
    </>
  );
}

/** Açık görev sayısı "Şefler" satırının ucunda durur (görev panosu o sayfada); eski görevler sayılmaz, ipucunda yazar. */
export function openTaskCount(tasks: Task[], now: number): { open: number; old: number; label: string } {
  const { fresh, old } = splitTasks(tasks.filter((x) => !isClosedTaskStatus(x.status)), now);
  const open = fresh.length;
  return {
    open, old: old.length,
    label: t(`${open} açık görev${old.length > 0 ? ` · ${old.length} eski` : ""}`,
      `${open} open task${open === 1 ? "" : "s"}${old.length > 0 ? ` · ${old.length} old` : ""}`),
  };
}

function QuickProjects() {
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const go = useStore((s) => s.go);
  const now = useNow();
  const agents = useStore((s) => s.agents);
  // Çalışan ajanı olan proje bir üstteki listede zaten görünür; burada öteki son projeler durur.
  const list = useMemo(() => {
    const shown = new Set(sortAgents(agents.filter((a) => !isFinishedAgent(a))).slice(0, MAX_AGENTS).map((a) => a.project_id));
    return orderedProjects(projects, settings, now).filter((p) => !shown.has(p.id)).slice(0, RECENT_PROJECT_LIMIT);
  }, [projects, settings, agents, now]);
  if (list.length === 0) return <span className="side-empty meta faint">{projects.length > 0 ? t("Hepsinde ajan çalışıyor", "All have an agent running") : t("Proje yok", "No projects")}</span>;
  return (
    <>
      {list.map((p) => (
        <SideRow key={p.id} title={p.name} onClick={() => go("project", { projectId: p.id })}
          lead={<span className="side-mono" aria-hidden="true">{p.name.trim().charAt(0).toLocaleUpperCase("tr")}</span>}>{p.name}</SideRow>
      ))}
    </>
  );
}

/** Gezinme düğmeleriyle Ayarlar arasındaki dolgu: ajanlar, son projeler, kısayollar. Limit üst çubukta her sayfada
 *  görünür, dikkat ve açık görev sayıları gezinme satırlarının ucunda; burada tekrar edilmez. */
export function SideSections() {
  const live = useStore((s) => s.agents.filter((a) => !isFinishedAgent(a)).length);
  return (
    <div className="side-sections">
      <SideSection id="agents" title={t("Aktif ajanlar", "Active agents")} count={live}><ActiveAgents /></SideSection>
      <SideSection id="projects" title={t("Son projeler", "Recent projects")}><QuickProjects /></SideSection>
      <div className="side-shortcuts">
        <ObsidianButton variant="side" label={t("Obsidian'da aç", "Open in Obsidian")} />
      </div>
    </div>
  );
}
