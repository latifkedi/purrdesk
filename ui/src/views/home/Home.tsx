// Ana ekran (Tasarım v2 — Ajan Kontrol Merkezi):
// 3 odaklı blok: (1) Senden Bekleyenler (HomeHero + NeedsYouSection) → (2) Etkin Ajanlar ve Projeler →
// (3) Hızlı Başlat ve Kota Şeridi. Haber/Hava/Piyasa/DailyBrief/TodayIdeas/Notes burada bulunmaz.
// Vault'tan gelen metin yalnız React metin düğümü olarak basılır; HTML yorumlanmaz.
import { ChevronDown, ChevronRight, FolderKanban, Gauge, ListChecks, SquareTerminal, Workflow } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { LaunchPanel } from "../../components/Launch";
import { NeedsYouSection } from "../../components/NeedsYouSection";
import { Dot, WorkerText, Icon } from "../../components/ui";
import { describeAgentRow, isFinishedAgent, projectAgentDots, readTabNames } from "../../lib/agents";
import { AGENT_LABEL, formatPct, isClosedTaskStatus, shortTitle } from "../../lib/format";
import type { PanelDef, PanelId } from "../../lib/panels";
import {
  RECENT_PROJECT_LIMIT,
  classifyProject,
  formatShortDate,
  hasLiveWorker,
  isNextActionStale,
  readPins,
  readShowAllProjects,
  recentProjects,
  selectVisibleProjects,
  workerParts,
  workerStale,
  writeShowAllProjects,
} from "../../lib/projects";
import { useNow } from "../../lib/useNow";
import { limitSummary } from "../../lib/limitView";
import { QuotaValue } from "../../components/QuotaValue";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";
import { ComponentCrashBadge } from "../panels/ComponentCard";
import { BudgetStrip } from "./BudgetStrip";
import { HomeStrips } from "./HomeStrips";
import { HomeHero, UsageRing } from "./HomeHero";
import { useHomeActivity } from "./TodayTimeline";
import { TR } from "../../metin/tr";
import "./home.css";
import { RestoreCard } from "../../components/RestoreCard";
import { TaskBoard, splitTasks } from "../../components/TaskBoard";
import { t } from "../../lib/dil";

const HOME_TASK_CAP = 12;

export const PANEL_ICON: Record<PanelId, LucideIcon> = {
  agents: SquareTerminal, projects: FolderKanban, tasks: ListChecks, limit: Gauge, automation: Workflow,
};

export const pct = formatPct;
export const openTasks = (s: Pick<Store, "tasks">) => s.tasks.filter((t) => !isClosedTaskStatus(t.status));

export function Meter({ value }: { value: number | null | undefined }) {
  const v = Math.max(0, Math.min(1, (value ?? 0) / 100));
  return <div className="meter" data-hot={v >= 0.9} style={{ "--v": v } as React.CSSProperties} role="presentation"><i /></div>;
}

function Summary({ id }: { id: PanelId }) {
  const agents = useStore((x) => x.agents);
  const terminals = useStore((x) => x.terminals);
  const attention = useStore((x) => x.attention);
  const projects = useStore((x) => x.projects);
  const settings = useStore((x) => x.settings);
  const tasks = useStore((x) => x.tasks);
  const limit = useStore((x) => x.limit);
  const accounts = useStore((x) => x.accounts);
  const selected = useStore((x) => x.selectedAccounts);
  const now = useNow();
  const s = { agents, terminals, attention, projects, settings, tasks, limit };
  switch (id) {
    case "agents": {
      const live = s.agents.filter((a) => !isFinishedAgent(a));
      const open = s.terminals.filter((t) => t.status === "running").length;
      const termMap = new Map(s.terminals.map((t) => [t.id, t]));
      const projMap = new Map(s.projects.map((p) => [p.id, p]));
      const tabNames = readTabNames(s.settings);
      return (
        <>
          <div className="panel-stat">{live.length}<small>ajan · {open} terminal açık</small></div>
          <div className="panel-list">
            {s.attention.length > 0 && <span className="meta">{s.attention.length} ajan senden bir şey bekliyor</span>}
            {live.slice(0, 3).map((a) => {
              const l = AGENT_LABEL[a.state] ?? AGENT_LABEL.unknown;
              const row = describeAgentRow(a, termMap, projMap, tabNames);
              const line = [row.name, row.badge, row.startClock, l.text].filter(Boolean).join(" · ");
              return (
                <span className="row" key={a.session_id} title={row.tooltip}>
                  <Dot tone={l.tone} pulse={l.pulse} shape={l.shape} />
                  <span>{line}</span>
                </span>
              );
            })}
            {live.length === 0 && <span className="meta faint">{t("Çalışan ajan yok · Ctrl+Shift+T ile başlat", "No agents running · start one with Ctrl+Shift+T")}</span>}
          </div>
        </>
      );
    }
    case "projects": {
      const pins = readPins(s.settings);
      const act = s.projects.filter((p) => classifyProject(p, pins[p.id], now) === "aktif");
      const recent = recentProjects(s.projects, now);
      return (
        <>
          <div className="panel-stat">{act.length}<small>aktif · {s.projects.length - act.length} pasif</small></div>
          <div className="panel-list">
            {recent.slice(0, 3).map((p) => {
              const short = formatShortDate(p.updated, now);
              return (
                <span className="row" key={p.id} title={`${p.name}${p.updated ? ` · Devir ${p.updated}` : ""}`}>
                  <Dot tone={hasLiveWorker(p, now) ? "green" : "gray"} />
                  <span>{p.name}{short ? ` · ${short}` : ""}</span>
                </span>
              );
            })}
            {s.projects.length === 0 && <span className="meta faint">{t("Proje yok", "No projects")}</span>}
          </div>
        </>
      );
    }
    case "tasks": {
      const { fresh, old } = splitTasks(openTasks(s), now);
      return (
        <>
          <div className="panel-stat">{fresh.length}<small>açık görev{old.length > 0 ? ` · ${old.length} eski` : ""}</small></div>
          <div className="panel-list">
            {fresh.slice(0, 3).map((t) => (
              <span className="row" key={t.id} title={`${t.project} · ${t.title}`}>
                <span className="task-line">{t.project} · {shortTitle(t.title, 80).text}</span>
              </span>
            ))}
            {fresh.length === 0 && <span className="meta faint">{t("Açık görev yok", "No open tasks")}</span>}
          </div>
        </>
      );
    }
    case "limit": {
      const sum = limitSummary(accounts, selected, s.limit, now);
      return sum.source !== "none" ? (
        <>
          <div className="panel-stat"><QuotaValue cell={sum.five} /><small>5 saat{sum.who ? ` · ${sum.who}` : ""}{sum.stale ? " · eski" : ""}</small></div>
          <div className="panel-list">
            <Meter value={sum.fivePct} />
            <span className="meta">Hafta {sum.week.text}</span>
            <Meter value={sum.weekPct} />
          </div>
        </>
      ) : <div className="panel-stat">{t("Ölçüm yok", "No measurement")}</div>;
    }
    default:
      return null;
  }
}

export function PanelCard({ def, index, wide, onOpen }: { def: PanelDef; index: number; wide: boolean; onOpen(): void }) {
  return (
    <button type="button" className="panel" data-live={def.live} data-wide={wide} style={{ "--i": index } as React.CSSProperties}
      onClick={onOpen} aria-label={`${def.title} paneli`}>
      <span className="panel-head">
        <Icon as={PANEL_ICON[def.id]} />
        <h3 className="card-title">{def.title}</h3>
        <span className="panel-go"><Icon as={ChevronRight} /></span>
      </span>
      {def.live ? <Summary id={def.id} /> : (
        <>
          <div className="panel-stat"><span className="pending-tag"><i />{t("Henüz bağlı değil", "Not connected yet")}</span></div>
          <span className="meta faint">{def.caption}</span>
        </>
      )}
    </button>
  );
}

export function Home() {
  const go = useStore((s) => s.go);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const now = useNow();
  const activity = useHomeActivity();

  const [showAllProjects, setShowAllProjects] = useState<boolean>(() => readShowAllProjects());
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const toggleShowAll = (next: boolean) => {
    setShowAllProjects(next);
    writeShowAllProjects(next);
  };

  const pins = readPins(settings);
  const sorted = useMemo(() => recentProjects(projects, now), [projects, now]);
  const shownProjects = useMemo(
    () => selectVisibleProjects(projects, showAllProjects, RECENT_PROJECT_LIMIT, now),
    [projects, showAllProjects, now],
  );
  const open = openTasks({ tasks });
  const freshCount = splitTasks(open, now).fresh.length;
  const attnIds = new Set(attention.flatMap((a) => (a.project_id ? [a.project_id] : [])));

  return (
    <div className="view-pad home-pad" data-testid="agent-control-center">
      {/* Blok 1: Senden Bekleyenler (Odak + Onay Öncelikli Dikkat Kuyruğu) */}
      <div className="home-top">
        <HomeHero activity={activity} />
        <UsageRing />
      </div>

      <RestoreCard />
      <ComponentCrashBadge />
      <NeedsYouSection activity={activity} />

      {/* Blok 2: Etkin Ajanlar ve Projeler */}
      <HomeStrips activity={activity} />

      <div className="home-control-grid">
        <section className="group" aria-label={t("Proje kartları", "Project cards")} data-tour="home-projects">
          <div className="group-head">
            <h2 className="section-label">{t("Projeler", "Projects")}</h2>
            <span className="meta faint">{sorted.length} · son harekete göre</span>
          </div>
          {shownProjects.length === 0 ? (
            <div className="box"><span className="faint">Henüz proje yok · vault'ta projeler/&lt;Proje&gt;/&lt;Proje&gt;.md kartı açınca burada görünür</span></div>
          ) : (
            <div className="list proj-list list-motion" role="list">
              {shownProjects.map((p) => {
                const bucket = classifyProject(p, pins[p.id], now);
                const live = hasLiveWorker(p, now);
                const dots = projectAgentDots(p.id, agents, attention);
                const tone = dots[0]?.tone ?? (attnIds.has(p.id) ? "violet" : live ? "green" : "gray");
                const pulse = dots[0]?.pulse ?? false;
                const shortDate = formatShortDate(p.updated, now);
                const expanded = expandedId === p.id;
                const staleNext = isNextActionStale(p, now);
                const lastMove = p.workers[0] ? workerParts(p.workers[0].text, now).rest : (p.phase || p.status || "");
                return (
                  <div key={p.id} className="proj-row" role="listitem" data-expanded={expanded} data-tone={tone}>
                    <button
                      type="button"
                      className="proj-row-head hoverable"
                      aria-expanded={expanded}
                      onClick={() => setExpandedId((cur) => (cur === p.id ? null : p.id))}
                    >
                      <Dot tone={tone} pulse={pulse} shape={dots[0]?.shape} />
                      <span className="proj-row-id">
                        <span className="proj-row-name">{p.name}</span>
                        {lastMove && <span className="proj-row-last meta faint" title={lastMove}>{lastMove}</span>}
                      </span>
                      {p.next_action && !staleNext && (
                        <span className="proj-row-next" title={p.next_action}>
                          <span className="meta faint">{TR.ana.siradaki}</span>
                          <span className="proj-row-next-text">{p.next_action}</span>
                        </span>
                      )}
                      {dots.length > 1 && (
                        <span className="proj-agent-dots" aria-label={`${dots.length} etkin oturum`}>
                          {dots.slice(1, 5).map((d) => <Dot key={d.sessionId} tone={d.tone} pulse={d.pulse} shape={d.shape} />)}
                          {dots.length > 5 && <span className="meta faint">+{dots.length - 5}</span>}
                        </span>
                      )}
                      {shortDate && (
                        <span className="meta faint proj-row-date" title={p.updated ? `Devir ${p.updated}` : undefined}>
                          {shortDate}
                        </span>
                      )}
                      <span className="proj-row-chevron" aria-hidden="true">
                        <Icon as={expanded ? ChevronDown : ChevronRight} size={16} />
                      </span>
                    </button>
                    {expanded && (
                      <div className="proj-row-detail">
                        <dl className="proj-detail-kv meta">
                          <div className="proj-detail-pair">
                            <dt>Durum</dt>
                            <dd>{p.status || t("Belirtilmemiş", "Not specified")}{bucket === "pasif" ? " (Pasif)" : ""}</dd>
                          </div>
                          {p.phase && (
                            <div className="proj-detail-pair">
                              <dt>Faz</dt>
                              <dd>{p.phase}</dd>
                            </div>
                          )}
                          {p.next_action && (
                            <div className="proj-detail-pair">
                              <dt>{t("Sonraki eylem", "Next action")}</dt>
                              <dd>{p.next_action}{staleNext ? " (eski)" : ""}</dd>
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
                            {p.workers.slice(0, 3).map((w) => (
                              <span key={w.text} className="worker-line" data-stale={workerStale(w, now)} title={w.text}>
                                <Dot tone={workerStale(w, now) ? "gray" : "green"} />
                                <WorkerText text={w.text} now={now} />
                                {workerStale(w, now) && <span className="stale-tag">{t("eski (&gt;2sa)", "old (&gt;2h)")}</span>}
                              </span>
                            ))}
                            {p.workers.length > 3 && <span className="meta faint">+{p.workers.length - 3} çalışan</span>}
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
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {sorted.length > RECENT_PROJECT_LIMIT && (
            <div className="proj-more">
              {showAllProjects ? (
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
        </section>

        <section className="group" aria-label={t("Açık görevler", "Open tasks")}>
          <div className="group-head">
            <h2 className="section-label">{t("Açık görevler", "Open tasks")}</h2>
            <span className="meta faint">{freshCount}{open.length > freshCount ? ` · ${open.length - freshCount} eski` : ""}</span>
          </div>
          <div className="box">
            <TaskBoard tasks={open} now={now} cap={HOME_TASK_CAP} onMore={() => go("panel", { panelId: "tasks" })}
              onOpen={(t) => {
                const target = projects.find((p) => p.name === t.project);
                if (target) go("project", { projectId: target.id });
                else go("panel", { panelId: "tasks" });
              }}
              empty={<span className="faint">{t("Açık görev yok · Yönetim panosuna (Yönetim - devir.md) satır eklenince burada görünür", "No open tasks · they show up here when lines are added to the management board (Yönetim - devir.md)")}</span>} />
          </div>
        </section>
      </div>

      {/* Blok 3: Hızlı Başlat ve Kota Şeridi */}
      <section aria-label={t("Hızlı başlat ve kota", "Quick start and quota")} className="home-launch-quota">
        <div className="launch-box" data-row="true">
          <h2 className="section-label">{t("Ajan başlat", "Start agent")}</h2>
          <LaunchPanel row />
        </div>
        <BudgetStrip />
      </section>
    </div>
  );
}
