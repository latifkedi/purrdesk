// Şefler görünümü: Yönetim kartındaki aktif şefler, açık şef terminallerinin süresi (>2 sa uyarısı) ve tam görev panosu.
import { useMemo } from "react";
import { LaunchPanel } from "../../components/Launch";
import { Dot, WorkerText, EmptyState } from "../../components/ui";
import { TaskBoard, splitTasks } from "../../components/TaskBoard";
import { normalizeTsMs, openThresholdMs } from "./chiefTime";
import { terminalAgentDot } from "../../lib/agents";
import { AGENT_LABEL, ago, isClosedTaskStatus, taskProjectName } from "../../lib/format";
import { workerStale } from "../../lib/projects";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";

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
  const agentByTerminal = useMemo(
    () => new Map(agents.flatMap((a) => (a.terminal_id ? [[a.terminal_id, a] as const] : []))),
    [agents],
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
          <h1 className="page-title">Şefler</h1>
          <p className="meta">Yönetim kartındaki şef satırları, şef terminalleri ve görev panosu.</p>
        </div>
      </div>

      <section className="launch-box" aria-label="Şef oturumu başlat">
        <LaunchPanel fixed={{ kind: "chief" }} row />
      </section>

      <div className="cols">
        <section className="box" aria-label="Şef terminalleri">
          <div className="group-head">
            <h2 className="section-label">Şef terminalleri</h2>
            <span className="meta faint">{chiefTerminals.length}</span>
          </div>
          {chiefTerminals.length === 0 ? (
            <EmptyState title="Açık şef terminali yok" hint="Yukarıdan şef olarak terminal açabilirsin." />
          ) : (
            <ul className="chief-list">
              {chiefTerminals.map((t) => {
                const dot = terminalAgentDot(t, agents);
                const bound = agentByTerminal.get(t.id);
                const label = bound ? (AGENT_LABEL[bound.state]?.text ?? "Bilinmiyor") : (t.status === "exited" ? "Çıktı" : "Açık");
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
                      <span className="meta">{label}</span>
                      <span className="meta mono">{startedMs > 0 ? ago(startedMs, now) : "?"}</span>
                      {bloated && <span className="stale-tag">bağlam şişiyor olabilir</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="box" aria-label="Yönetim çalışanları">
          <div className="group-head">
            <h2 className="section-label">Yönetim kartı · Şu an çalışan</h2>
            <span className="meta faint">{chiefProject?.workers.length ?? 0}</span>
          </div>
          {!chiefProject || chiefProject.workers.length === 0 ? (
            <EmptyState
              title="Kayıtlı şef satırı yok"
              hint={chiefProject ? "Yönetim kartında aktif çalışan görünmüyor." : "Yönetim kartı bulunamadı."}
            />
          ) : (
            <div className="proj-workers" role="list">
              {chiefProject.workers.map((w) => {
                const stale = workerStale(w, now);
                return (
                  <div key={w.text} role="listitem" className="worker-line" data-stale={stale} title={w.text}>
                    <Dot tone={stale ? "gray" : "green"} />
                    <WorkerText text={w.text} now={now} />
                    {stale && <span className="stale-tag">bağlam şişiyor olabilir</span>}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      <section className="box" aria-label="Görev panosu">
        <div className="group-head">
          <h2 className="section-label">Görev panosu</h2>
          <span className="meta faint">{shownTasks.length - oldCount} açık{oldCount > 0 ? ` · ${oldCount} eski` : ""}</span>
        </div>
        <TaskBoard tasks={shownTasks} now={now}
          onOpen={(t) => {
            const target = projByName.get(taskProjectName(t.project).toLocaleLowerCase("tr"));
            if (target) go("project", { projectId: target.id });
            else go("panel", { panelId: "tasks" });
          }}
          empty={<EmptyState title="Açık görev yok" hint="Yönetim - devir.md 'Açık görevler' bölümüne görev eklenince burada görünür." />} />

      </section>
    </div>
  );
}
