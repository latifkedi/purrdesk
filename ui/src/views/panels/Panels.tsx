// Paneller sayfası (#/paneller, 24.11 paket D; W1-C: tek ızgara + panel başına sayfa). Veri panelleri (haber, piyasa, hava) ve
// Masa'nın kendi panelleri AYNI ızgarada, eşit satır yüksekliğinde; veri kartlarında "Tümünü aç →" panelin kendi sayfasına götürür
// (#/paneller/<panel>/<sekme>). Ana ekranda bunların yalnız tek satırlık özeti kalır (PanelsGlance).
import { PANELS, dataPageById } from "../../lib/panels";
import { useStore } from "../../lib/store";
import { ComponentCard } from "./ComponentCard";
import { DataPanels } from "../home/DataPanels";
import { PanelCard } from "../home/Home";
import { DataPanelPage } from "../panel/DataPanelPage";

export function Panels() {
  const go = useStore((s) => s.go);
  const panelId = useStore((s) => s.panelId);
  const sub = useStore((s) => s.panelSub);
  if (panelId && dataPageById(panelId)) return <DataPanelPage pageId={panelId} sub={sub} />;
  return (
    <div className="view-pad">
      <div className="page-head">
        <div>
          <h1 className="page-title">Paneller</h1>
          <p className="meta">Hava, piyasa ve haberler ile Purrdesk'in durum panelleri</p>
        </div>
      </div>
      <section className="panel-grid" aria-label="Paneller">
        <DataPanels />
        {PANELS.map((def, i) => (
          <PanelCard key={def.id} def={def} index={i} wide={false}
            onOpen={() => go(def.route.view, { panelId: def.route.panelId ?? undefined })} />
        ))}
      </section>
      <ComponentCard />
    </div>
  );
}
