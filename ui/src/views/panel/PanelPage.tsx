// Durum sayfası: görev panosu ve limit (ana ekrandan açılır). v3: Bugün/Vault inbox panelleri ve iskelet kalktı.
import { useState } from "react";
import { Icon } from "../../components/ui";
import { VaultWriteDialog } from "../../components/VaultWriteDialog";
import { TR } from "../../metin/tr";
import type { VaultEditParams } from "../../lib/protocol.gen";
import { panelById } from "../../lib/panels";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { splitTasks, TaskBoard } from "../../components/TaskBoard";
import { PANEL_ICON, openTasks } from "../home/Home";
import { LimitPage } from "./LimitPage";
import { Routines } from "../routines/Routines";

function Tasks() {
  const tasks = useStore((s) => s.tasks);
  const open = openTasks({ tasks });
  const done = tasks.length - open.length;
  const now = useNow();
  const { fresh, old } = splitTasks(open, now);
  const [edit, setEdit] = useState<VaultEditParams | null>(null);
  const [pick, setPick] = useState<Record<string, string>>({});
  return (
    <div className="group">
      <VaultWriteDialog edit={edit} onClose={() => setEdit(null)} />
      <div className="group-head">
        <h2 className="section-label">Açık görevler</h2>
        <span className="meta faint">{fresh.length}{old.length > 0 ? ` · ${old.length} eski` : ""}</span>
      </div>
      <div className="box">
        <TaskBoard tasks={open} now={now}
          empty={<span className="faint">Açık görev yok</span>}
          actions={(t) => t.editable === false ? null : (
            // yalnız tablo satırının durumu yazılabilir; alıntı/kısa madde girdisi panoda elle güncellenir
            <span className="row vw-task">
              <select className="select" aria-label={`${TR.yazma.durum}: ${t.title}`} value={pick[t.id] ?? ""}
                onChange={(e) => setPick((p) => ({ ...p, [t.id]: e.target.value }))}>
                <option value="" disabled>{TR.yazma.durum}…</option>
                {TR.yazma.durumlar.filter((d) => d !== t.status).map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
              <button type="button" className="btn" data-variant="ghost" disabled={!pick[t.id]}
                onClick={() => setEdit({ kind: "task.status", target: t.id, value: pick[t.id] })}>{TR.yazma.durumDegistir}</button>
            </span>
          )} />
      </div>
      {done > 0 && <span className="meta faint">{done} biten görev gizli</span>}
    </div>
  );
}

export function PanelPage() {
  const panelId = useStore((s) => s.panelId);
  const def = panelById(panelId);
  if (!def) return <div className="view-pad"><h1 className="page-title">Panel bulunamadı</h1></div>;
  if (def.id === "automation") return <Routines />;
  return (
    <div className="view-pad" data-tour={`panel-${def.id}`}>
      <div className="page-head">
        <div>
          <h1 className="page-title">{def.title}</h1>
          <p className="meta">{def.caption}</p>
        </div>
        <Icon as={PANEL_ICON[def.id]} size={20} />
      </div>
      {def.id === "tasks" ? <Tasks /> : def.id === "limit" ? <LimitPage /> : null}
    </div>
  );
}
