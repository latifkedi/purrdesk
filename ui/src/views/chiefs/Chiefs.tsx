// Şefler görünümü: Yönetim kartındaki aktif şefler, açık şef terminallerinin süresi (>2 sa uyarısı) ve tam görev panosu.
import { useMemo } from "react";
import { LaunchPanel } from "../../components/Launch";
import { ListChecks, Users } from "lucide-react";
import { Dot, WorkerText, EmptyState } from "../../components/ui";
import { agentLook, LookIcon } from "../../components/AgentPulse";
import { TaskBoard, splitTasks } from "../../components/TaskBoard";
import { normalizeTsMs, openThresholdMs } from "./chiefTime";
import { boundAgent, terminalAgentDot } from "../../lib/agents";
import { AGENT_LABEL, ago, isClosedTaskStatus, taskProjectName } from "../../lib/format";
import { workerStale } from "../../lib/projects";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { t as L } from "../../lib/dil";

export function Chiefs() {
  const projects = useStore((s) => s.projects);
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const tasks = useStore((s) => s.tasks);
  const go = useStore((s) => s.go);
  const now = useNow();

  const chiefProject = useMemo(
    () => projects.find((p) => p.id === "yonetim" || p.name.toLocaleLowerCase("tr") === "yönetim") ?? null,
    [projects],
  );
  const chiefTerminals = useMemo(
    () => terminals.filter((t) => !t.project_id || (chiefProject !== null && t.project_id === chiefProject.id)),
    [terminals, chiefProject],
  );
  const projByName = useMemo(
    () => new Map(projects.map((p) => [p.name.toLocaleLowerCase("tr"), p])),
    [projects],
  );
  // P26: yalnız gerçek açık görevler (daemon kapalıları zaten atar; eski daemon için burada da süzülür)
  const shownTasks = useMemo(() => tasks.filter((t) => !isClosedTaskStatus(t.status)), [tasks]);
  const oldCount = splitTasks(shownTasks, now).old.length;

  return (
    <div className="view-pad">
      <div className="page-head">
        <div>
          <h1 className="page-title">{L("Şefler", "Chiefs")}</h1>
          <p className="meta">{L("Yönetim kartındaki şef satırları, şef terminalleri ve görev panosu.", "Chief lines from the management card, chief terminals and the task board.")}</p>
        </div>
      </div>

      <section className="launch-box" aria-label={L("Şef oturumu başlat", "Start chief session")}>
        <LaunchPanel fixed={{ kind: "chief" }} row />
      </section>

      <div className="cols">
        <section className="box" aria-label={L("Şef terminalleri", "Chief terminals")}>
          <div className="group-head">
            <h2 className="section-label">{L("Şef terminalleri", "Chief terminals")}</h2>
            <span className="meta faint">{chiefTerminals.length}</span>
          </div>
          {chiefTerminals.length === 0 ? (
            <EmptyState icon={Users} title={L("Açık şef terminali yok", "No open chief terminals")} hint={L("Yukarıdan şef olarak terminal açabilirsin.", "You can open a terminal as chief from above.")} />
          ) : (
            <ul className="chief-list">
              {chiefTerminals.map((t) => {
                const dot = terminalAgentDot(t, agents);
                const bound = t.status === "exited" ? undefined : boundAgent(agents, t.id);
                const label = bound ? (AGENT_LABEL[bound.state]?.text ?? L("Bilinmiyor", "Unknown")) : (t.status === "exited" ? L("Kapandı", "Exited") : L("Açık", "Open"));
                const startedMs = normalizeTsMs(t.started_at);
                const bloated = t.status === "running" && startedMs > 0 && now - startedMs > openThresholdMs;
                return (
                  <li key={t.id}>
                    <button
                      type="button"
                      className="chief-row hoverable"
                      onClick={() => go("terminals", { terminalId: t.id })}
                    >
                      <Dot tone={dot.tone} pulse={dot.pulse} shape={dot.shape} />
                      <span className="chief-title">{t.title}</span>
                      <span className="state-chip" data-tone={dot.tone}>
                        <LookIcon look={agentLook(dot.tone, dot.shape, t.status === "exited")} />
                        <span className="meta agent-state">{label}</span>
                      </span>
                      <span className="meta mono">{startedMs > 0 ? ago(startedMs, now) : "?"}</span>
                      {bloated && <span className="stale-tag">{L("bağlam şişiyor olabilir", "context may be getting large")}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="box" aria-label={L("Yönetim çalışanları", "Management workers")}>
          <div className="group-head">
            <h2 className="section-label">{L("Yönetim kartı · Şu an çalışan", "Management card · working now")}</h2>
            <span className="meta faint">{chiefProject?.workers.length ?? 0}</span>
          </div>
          {!chiefProject || chiefProject.workers.length === 0 ? (
            <EmptyState icon={ListChecks}
              title={L("Kayıtlı şef satırı yok", "No chief lines saved")}
              hint={chiefProject ? L("Yönetim kartında aktif çalışan görünmüyor.", "No active worker on the management card.") : L("Yönetim kartı bulunamadı.", "Management card not found.")}
            />
          ) : (
            <div className="proj-workers" role="list">
              {chiefProject.workers.map((w) => {
                const stale = workerStale(w, now);
                return (
                  <div key={w.text} role="listitem" className="worker-line" data-stale={stale} title={w.text}>
                    <Dot tone={stale ? "gray" : "green"} />
                    <WorkerText text={w.text} now={now} />
                    {stale && <span className="stale-tag">{L("bağlam şişiyor olabilir", "context may be getting large")}</span>}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      <section className="box" aria-label={L("Görev panosu", "Task board")}>
        <div className="group-head">
          <h2 className="section-label">{L("Görev panosu", "Task board")}</h2>
          <span className="meta faint">{shownTasks.length - oldCount} {L("açık", "open")}{oldCount > 0 ? ` · ${oldCount} ${L("eski", "old")}` : ""}</span>
        </div>
        <TaskBoard tasks={shownTasks} now={now}
          onOpen={(t) => {
            const target = projByName.get(taskProjectName(t.project).toLocaleLowerCase("tr"));
            if (target) go("project", { projectId: target.id });
            else go("panel", { panelId: "tasks" });
          }}
          empty={<EmptyState title={L("Açık görev yok", "No open tasks")} hint={L("Yönetim - devir.md 'Açık görevler' bölümüne görev eklenince burada görünür.", "Tasks show up here once they are added to the 'Açık görevler' section of Yönetim - devir.md.")} />} />

      </section>
    </div>
  );
}
