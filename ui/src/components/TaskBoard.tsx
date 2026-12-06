// Açık görev listesi (ana ekran, Şefler, görev panosu sayfası ortak): her görev TEK satır
// (proje · kısa başlık · durum · zaman). Uzun metin, alt ajan satırları ve hash'ler `details` içinde katlıdır;
// eski/bayat görevler ayrı, kapalı bir grupta durur. Vault metni yalnız React metin düğümü olarak basılır.
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import type { ReactNode } from "react";
import { Dot, Icon } from "./ui";
import { isOldTask, taskProjectName, taskWhen } from "../lib/format";
import type { Task } from "../lib/protocol.gen";

export function splitTasks(tasks: Task[], now: number): { fresh: Task[]; old: Task[] } {
  const fresh: Task[] = [];
  const old: Task[] = [];
  for (const t of tasks) (isOldTask(t, now) ? old : fresh).push(t);
  return { fresh, old };
}

export function TaskRow({ task: t, now, onOpen, actions }: {
  task: Task; now: number; onOpen?: (t: Task) => void; actions?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const details = t.details ?? [];
  const name = taskProjectName(t.project);
  const old = isOldTask(t, now);
  const when = taskWhen(t.started);
  return (
    <div className="task-item" data-open={open}>
      <button type="button" className="btn task-row" data-variant="ghost" title={`${name} · ${t.title}`} onClick={() => (onOpen ? onOpen(t) : setOpen(!open))}>
        <Dot tone={old ? "gray" : "green"} />
        <span className="task-row-project">{name}</span>
        <span className="task-row-text">{t.title}</span>
        <span className="meta faint task-row-status" data-stale={old || undefined}>{t.status}</span>
        {when && <span className="meta mono faint task-row-when">{when}</span>}
      </button>
      {details.length > 0 && (
        <button type="button" className="btn task-more" data-variant="ghost" aria-expanded={open}
          aria-label={open ? "Ayrıntıyı gizle" : "Ayrıntıyı göster"} onClick={() => setOpen(!open)}>
          <Icon as={open ? ChevronDown : ChevronRight} size={14} />
        </button>
      )}
      {actions}
      {open && details.length > 0 && (
        <ul className="task-details">
          {details.map((d, i) => <li key={i}>{d}</li>)}
        </ul>
      )}
    </div>
  );
}

/** Güncel görevler üstte; eski/bayat olanlar "Eski görevler (N)" altında katlı. `cap` aşılırsa `onMore`. */
export function TaskBoard({ tasks, now, onOpen, cap, onMore, actions, empty }: {
  tasks: Task[]; now: number; onOpen?: (t: Task) => void; cap?: number; onMore?: () => void;
  actions?: (t: Task) => ReactNode; empty: ReactNode;
}) {
  const [showOld, setShowOld] = useState(false);
  const { fresh, old } = splitTasks(tasks, now);
  const shown = cap !== undefined ? fresh.slice(0, cap) : fresh;
  if (tasks.length === 0) return <>{empty}</>;
  return (
    <div className="task-list">
      {fresh.length === 0 && <span className="meta faint">Güncel açık görev yok</span>}
      {shown.map((t) => <TaskRow key={t.id} task={t} now={now} onOpen={onOpen} actions={actions?.(t)} />)}
      {cap !== undefined && fresh.length > cap && onMore && (
        <button type="button" className="btn" onClick={onMore}>Tüm görevler ({fresh.length})</button>
      )}
      {old.length > 0 && (
        <button type="button" className="btn task-old-toggle" data-variant="ghost" aria-expanded={showOld}
          onClick={() => setShowOld(!showOld)}>
          <Icon as={showOld ? ChevronDown : ChevronRight} size={14} />
          Eski ve bayat görevler ({old.length})
        </button>
      )}
      {showOld && old.map((t) => <TaskRow key={t.id} task={t} now={now} onOpen={onOpen} actions={actions?.(t)} />)}
    </div>
  );
}
