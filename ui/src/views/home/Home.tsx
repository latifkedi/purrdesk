// Ana ekran (Tasarım v2 — Ajan Kontrol Merkezi):
// 3 odaklı blok: (1) Senden Bekleyen (HomeHero odak kartı) → (2) Etkin Ajanlar ve Projeler →
// (3) Hızlı Başlat ve Kota Şeridi. Haber/Hava/Piyasa/DailyBrief/TodayIdeas/Notes burada bulunmaz.
// Vault'tan gelen metin yalnız React metin düğümü olarak basılır; HTML yorumlanmaz.
import { ChevronDown, ChevronRight, FolderKanban, Gauge, ListChecks, SquareTerminal, Workflow } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { memo, useMemo, useState } from "react";
import { Dot, WorkerText, Icon } from "../../components/ui";
import { describeAgentRow, isFinishedAgent, projectAgentDots, readTabNames } from "../../lib/agents";
import { AGENT_LABEL, formatPct, isClosedTaskStatus, shortTitle, taskProjectName } from "../../lib/format";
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
  workerParts,
  workerStale,
  writeShowAllProjects,
} from "../../lib/projects";
import { useNow } from "../../lib/useNow";
import { comboOf } from "../../lib/shortcuts";
import { limitSummary } from "../../lib/limitView";
import { QuotaValue } from "../../components/QuotaValue";
import { useStore } from "../../lib/store";
import type { Store } from "../../lib/store";
import { ComponentCrashBadge } from "../panels/ComponentCard";
import { BudgetStrip } from "./BudgetStrip";
import { CardBody } from "./CardBody";
import { HomeStrips } from "./HomeStrips";
import { HomeHero, UsageRing } from "./HomeHero";
import { useHomeActivity } from "./TodayTimeline";
import { TR } from "../../metin/tr";
import "./home.css";
import { RestoreCard } from "../../components/RestoreCard";
import { WhatsNewCard } from "../../components/WhatsNew";
import { TaskBoard, splitTasks } from "../../components/TaskBoard";
import { t, t as L } from "../../lib/dil";

/** Ana ekrandaki proje listesinin üst sınırı ("Tümünü gör" açıkken). */
const HOME_PROJECT_CAP = 20;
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
      const newCombo = comboOf("terminal.new");
      const open = s.terminals.filter((t) => t.status === "running").length;
      const termMap = new Map(s.terminals.map((t) => [t.id, t]));
      const projMap = new Map(s.projects.map((p) => [p.id, p]));
      const tabNames = readTabNames(s.settings);
      return (
        <>
          <div className="panel-stat">{live.length}<small>{t(`ajan · ${open} terminal açık`, `agents · ${open} terminal${open === 1 ? "" : "s"} open`)}</small></div>
          <div className="panel-list">
            {s.attention.length > 0 && <span className="meta">{t(`${s.attention.length} ajan senden bir şey bekliyor`, `${s.attention.length} agent${s.attention.length === 1 ? " needs" : "s need"} something from you`)}</span>}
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
            {live.length === 0 && <span className="meta faint">{t("Çalışan ajan yok", "No agents running")}{newCombo && t(` · ${newCombo} ile başlat`, ` · start one with ${newCombo}`)}</span>}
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
          <div className="panel-stat">{act.length}<small>{t(`aktif · ${s.projects.length - act.length} pasif`, `active · ${s.projects.length - act.length} inactive`)}</small></div>
          <div className="panel-list">
            {recent.slice(0, 3).map((p) => {
              const short = formatShortDate(p.updated, now);
              return (
                <span className="row" key={p.id} title={`${p.name}${p.updated ? ` · ${t(`Devir ${p.updated}`, `Handoff ${p.updated}`)}` : ""}`}>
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
          <div className="panel-stat">{fresh.length}<small>{L("açık görev", "open tasks")}{old.length > 0 ? ` · ${old.length} ${L("eski", "old")}` : ""}</small></div>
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
          <div className="panel-stat"><QuotaValue cell={sum.five} /><small>{L("5 saat", "5 hours")}{sum.who ? ` · ${sum.who}` : ""}{sum.stale ? L(" · eski", " · old") : ""}</small></div>
          <div className="panel-list">
            <Meter value={sum.fivePct} />
            <span className="meta">{t("Hafta", "Week")} {sum.week.text}</span>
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

const MemoRestoreCard = memo(RestoreCard);
const MemoWhatsNew = memo(WhatsNewCard);
const MemoCrashBadge = memo(ComponentCrashBadge);

/** Etkinlik aboneliği yalnız bu bölümlerde: olay akışı proje kartları, görev panosu ve alt şeritleri yeniden çizmez. */
const HomeActivityLive = memo(function HomeActivityLive() {
  const activity = useHomeActivity();
  return (
    <>
      <div className="home-top">
        <HomeHero activity={activity} />
        <UsageRing />
      </div>
    </>
  );
});

/** Ajanlar kartı; ajan yokken yer kaplamaz, öteki iki kart alanı eşit paylaşır. */
const HomeAgents = memo(function HomeAgents() {
  const activity = useHomeActivity();
  return <HomeStrips activity={activity} />;
});

export function Home() {
  const go = useStore((s) => s.go);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const now = useNow();

  const [showAllProjects, setShowAllProjects] = useState<boolean>(() => readShowAllProjects());
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const toggleShowAll = (next: boolean) => {
    setShowAllProjects(next);
    writeShowAllProjects(next);
  };

  const pins = readPins(settings);
  const sorted = useMemo(() => recentProjects(projects, now), [projects, now]);
  // "Tümünü gör" açıkken de ana ekran bir özet kalır: yüzlerce satır sayfanın açılışını kilitliyordu, kalanı Projeler sayfasında.
  const shownProjects = useMemo(
    () => sorted.slice(0, showAllProjects ? HOME_PROJECT_CAP : RECENT_PROJECT_LIMIT),
    [sorted, showAllProjects],
  );
  const moreProjects = showAllProjects ? sorted.length - shownProjects.length : 0;
  const open = openTasks({ tasks });
  const freshCount = splitTasks(open, now).fresh.length;
  const attnIds = new Set(attention.flatMap((a) => (a.project_id ? [a.project_id] : [])));

  return (
    <div className="view-pad home-pad" data-testid="agent-control-center" data-sigar="">
      {/* Blok 1: canlı cümle + odak kartı (sıradaki ilk bekleyen). Diğer bekleyenler ajan listesinin başında; ayrı kutu yok (v5). */}
      <HomeActivityLive />

      {/* Blok 2: Etkin Ajanlar ve Projeler */}
      <div className="home-cards">
        <HomeAgents />
        <section className="home-card" style={{ "--i": 1 } as React.CSSProperties} aria-label={t("Proje kartları", "Project cards")} data-tour="home-projects">
          <div className="home-card-head">
            <h2>{t("Projeler", "Projects")}</h2>
            <span className="meta faint">{sorted.length} · {t("son harekete göre", "by latest activity")}</span>
          </div>
          <CardBody>
          {shownProjects.length === 0 ? (
            <div className="box"><span className="faint">{t("Henüz proje yok · vault'ta projeler/<Proje>/<Proje>.md kartı açınca burada görünür", "No projects yet · they show up here once you add a projeler/<Project>/<Project>.md card to the vault")}</span></div>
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
                        <span className="proj-agent-dots" aria-label={`${dots.length} ${L("etkin oturum", "active sessions")}`}>
                          {dots.slice(1, 5).map((d) => <Dot key={d.sessionId} tone={d.tone} pulse={d.pulse} shape={d.shape} />)}
                          {dots.length > 5 && <span className="meta faint">+{dots.length - 5}</span>}
                        </span>
                      )}
                      {shortDate && (
                        <span className="meta faint proj-row-date" title={p.updated ? t(`Devir ${p.updated}`, `Handoff ${p.updated}`) : undefined}>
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
                            <dt>{t("Durum", "Status")}</dt>
                            <dd>{p.status || t("Belirtilmemiş", "Not specified")}{bucket === "pasif" ? t(" (Pasif)", " (Inactive)") : ""}</dd>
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
                              <dd>{p.next_action}{staleNext ? t(" (eski)", " (old)") : ""}</dd>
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
                                {workerStale(w, now) && <span className="stale-tag">{t("eski (>2sa)", "old (>2h)")}</span>}
                              </span>
                            ))}
                            {p.workers.length > 3 && <span className="meta faint">+{p.workers.length - 3} {t("çalışan", "working")}</span>}
                          </div>
                        )}
                        <div className="proj-detail-actions">
                          <button
                            type="button"
                            className="btn"
                            data-variant="default"
                            onClick={() => go("project", { projectId: p.id })}
                            aria-label={t(`${p.name} projesini aç`, `Open project ${p.name}`)}
                          >
                            {t("Proje sayfasına git", "Go to the project page")}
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
              {moreProjects > 0 && (
                <button type="button" className="btn" data-variant="ghost" onClick={() => go("projects")}>
                  {t(`${moreProjects} proje daha · Projeler sayfasında`, `${moreProjects} more · on the Projects page`)}
                </button>
              )}
              {showAllProjects ? (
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
          </CardBody>
        </section>

        <section className="home-card" style={{ "--i": 2 } as React.CSSProperties} aria-label={t("Açık görevler", "Open tasks")}>
          <div className="home-card-head">
            <h2>{t("Açık görevler", "Open tasks")}</h2>
            <span className="meta faint">{freshCount}{open.length > freshCount ? ` · ${open.length - freshCount} ${t("eski", "old")}` : ""}</span>
          </div>
          <CardBody>
            <TaskBoard tasks={open} now={now} cap={HOME_TASK_CAP} onMore={() => go("panel", { panelId: "tasks" })}
              onOpen={(t) => {
                // Pano hücresi `[[Hedef|takma]]` olabilir; Şefler sayfasıyla aynı eşleştirme.
                const name = taskProjectName(t.project).toLocaleLowerCase("tr");
                const target = projects.find((p) => p.name.toLocaleLowerCase("tr") === name);
                if (target) go("project", { projectId: target.id });
                else go("panel", { panelId: "tasks" });
              }}
              empty={<span className="faint">{t("Açık görev yok · Yönetim panosuna (Yönetim - devir.md) satır eklenince burada görünür", "No open tasks · they show up here when lines are added to the management board (Yönetim - devir.md)")}</span>} />
          </CardBody>
        </section>
      </div>

      {/* Yalnız gerekince görünenler: önceki oturum, yenilikler, kilitlenme, bütçe ve kota. Başlatma üstteki düğmede (şerit kaldırıldı). */}
      <MemoRestoreCard />
      <MemoWhatsNew />
      <MemoCrashBadge />
      <BudgetStrip />
    </div>
  );
}
