// Durum sayfası: görev panosu ve limit (ana ekrandan açılır). v3: Bugün/Vault inbox panelleri ve iskelet kalktı.
import { useState } from "react";
import { VaultWriteDialog } from "../../components/VaultWriteDialog";
import { TR } from "../../metin/tr";
import type { Task, VaultEditParams } from "../../lib/protocol.gen";
import { panelById } from "../../lib/panels";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { splitTasks, TaskBoard } from "../../components/TaskBoard";
import { openTasks } from "../home/Home";
import { LimitPage } from "./LimitPage";
import { Routines } from "../routines/Routines";
import { t, t as L } from "../../lib/dil";

function Tasks() {
  const tasks = useStore((s) => s.tasks);
  const open = openTasks({ tasks });
  const done = tasks.length - open.length;
  const now = useNow();
  const { fresh, old } = splitTasks(open, now);
  const [edit, setEdit] = useState<VaultEditParams | null>(null);
  // Seçim, yapıldığı andaki duruma bağlıdır: durum yazılınca ya da panoda değişince düşer; yoksa kutu başka bir durumu seçili gösterirdi.
  const [pick, setPick] = useState<Record<string, { from: string; to: string }>>({});
  const picked = (task: Task) => (pick[task.id]?.from === task.status ? pick[task.id].to : "");
  return (
    <div className="group">
      <VaultWriteDialog edit={edit} onClose={() => setEdit(null)} />
      <div className="group-head">
        <h2 className="section-label">{t("Açık görevler", "Open tasks")}</h2>
        <span className="meta faint">{fresh.length}{old.length > 0 ? ` · ${old.length} ${t("eski", "old")}` : ""}</span>
      </div>
      <div className="box">
        <TaskBoard tasks={open} now={now}
          empty={<span className="faint">{t("Açık görev yok", "No open tasks")}</span>}
          actions={(t) => t.editable === false ? null : (
            // yalnız tablo satırının durumu yazılabilir; alıntı/kısa madde girdisi panoda elle güncellenir
            <span className="row vw-task">
              <select className="select" aria-label={`${TR.yazma.durum}: ${t.title}`} value={picked(t)}
                onChange={(e) => setPick((p) => ({ ...p, [t.id]: { from: t.status, to: e.target.value } }))}>
                <option value="" disabled>{TR.yazma.durum}…</option>
                {TR.yazma.durumlar.filter((d) => d !== t.status).map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
              <button type="button" className="btn" data-variant="ghost" disabled={!picked(t)}
                onClick={() => setEdit({ kind: "task.status", target: t.id, value: picked(t) })}>{TR.yazma.durumDegistir}</button>
            </span>
          )} />
      </div>
      {done > 0 && <span className="meta faint">{done} {L("biten görev gizli", "finished tasks hidden")}</span>}
    </div>
  );
}

export function PanelPage() {
  const panelId = useStore((s) => s.panelId);
  const def = panelById(panelId);
  if (!def) return <div className="view-pad"><h1 className="page-title">{t("Panel bulunamadı", "Panel not found")}</h1></div>;
  if (def.id === "automation") return <Routines />;
  return (
    <div className="view-pad" data-tour={`panel-${def.id}`}>
      <div className="page-head">
        <div>
          <h1 className="page-title">{def.title}</h1>
          <p className="meta">{def.caption}</p>
        </div>
      </div>
      {def.id === "tasks" ? <Tasks /> : def.id === "limit" ? <LimitPage /> : null}
    </div>
  );
}
