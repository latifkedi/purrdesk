// W1-C: veri panellerinin kendi sayfası (#/paneller/<panel>/<sekme>). Ortak kabuk: başlık, bayatlık, sekme çubuğu ve sekmenin
// tam listesi. Haberde sekmeler kategoriler, piyasada gruplar (veriden gelir; panel.toml'da düzenlenir); hava tek parça.
// Bir sekmenin kaynağı çökerse yalnız o sekme boş durum + hata gösterir, diğer sekmeler çalışır.
import { ArrowLeft } from "lucide-react";
import type { KeyboardEvent } from "react";
import { Icon } from "../../components/ui";
import { formatPanelTime, panelStale } from "../../lib/dataPanels";
import { parseMarketGroups, parseNews } from "../../lib/panelData";
import { dataPageById } from "../../lib/panels";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { HavaCard } from "../home/DataPanels";
import { HaberView } from "../home/panels/Haber";
import { PiyasaView } from "../home/panels/Piyasa";
import type { DataPanel } from "../../lib/protocol.gen";

export interface PageTab { id: string; label: string; note?: string }

/** Sekmeler veriden: haber kategorileri, piyasa grupları. Veri yoksa/eski biçimdeyse tek "Tümü" ya da "Özet" sekmesi. */
export function tabsFor(pageId: string, panel: DataPanel | undefined): PageTab[] {
  if (!panel || panel.data == null) return [];
  if (pageId === "haber") {
    const cats = parseNews(panel.data).categories;
    return cats.length > 0 ? cats : [{ id: "", label: "Tümü" }];
  }
  if (pageId === "piyasa") {
    const groups = parseMarketGroups(panel.data);
    return groups.length > 0 ? groups.map((g) => ({ id: g.id, label: g.label, note: g.note })) : [{ id: "", label: "Özet" }];
  }
  return [];
}

export function activeTab(tabs: PageTab[], sub: string | null): PageTab | undefined {
  return tabs.find((t) => t.id === sub) ?? tabs[0];
}

function Tabs({ pageId, tabs, active }: { pageId: string; tabs: PageTab[]; active: PageTab }) {
  const go = useStore((s) => s.go);
  const open = (t: PageTab) => go("panels", { panelId: pageId, sub: t.id || undefined });
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = tabs.findIndex((t) => t.id === active.id);
    const next = e.key === "ArrowRight" ? tabs[(i + 1) % tabs.length] : e.key === "ArrowLeft" ? tabs[(i - 1 + tabs.length) % tabs.length]
      : e.key === "Home" ? tabs[0] : e.key === "End" ? tabs[tabs.length - 1] : null;
    if (!next) return;
    e.preventDefault();
    open(next);
  };
  return (
    <div className="tabs data-page-tabs" data-tour="panel-tabs" role="tablist" aria-label="Sekmeler" onKeyDown={onKey}>
      {tabs.map((t) => (
        <button key={t.id || "_"} type="button" role="tab" className="tab" aria-selected={t.id === active.id}
          tabIndex={t.id === active.id ? 0 : -1} data-testid={`data-tab-${t.id || "tumu"}`} onClick={() => open(t)}>{t.label}</button>
      ))}
    </div>
  );
}

export function DataPanelPage({ pageId, sub }: { pageId: string; sub: string | null }) {
  const go = useStore((s) => s.go);
  const panels = useStore((s) => s.panels);
  const now = useNow();
  const page = dataPageById(pageId);
  if (!page) return <div className="view-pad"><h1 className="page-title">Panel bulunamadı</h1></div>;
  const panel = panels.find((p) => p.name === page.panel);
  const stale = panel ? panelStale(panel, now) : false;
  const time = panel ? formatPanelTime(panel.generated_at) : "";
  const tabs = tabsFor(pageId, panel);
  const tab = activeTab(tabs, sub);

  let body;
  if (!panel) {
    body = <span className="meta faint">Bu panel daemon'dan gelmedi; daemon kapalıysa veri de gelmez.</span>;
  } else if (panel.problem) {
    body = <span className="meta faint">Panel okunamadı: {panel.problem}</span>;
  } else if (panel.data == null) {
    body = <span className="meta faint">{panel.last_error ? `Veri alınamadı: ${panel.last_error}` : "İlk veri bekleniyor"}</span>;
  } else if (pageId === "hava") {
    body = <HavaCard panel={panel} now={now} bare />;
  } else if (tab) {
    body = pageId === "haber"
      ? <HaberView panel={panel} stale={stale} cat={tab.id || undefined} limit={60} />
      : <PiyasaView panel={panel} stale={stale} group={tab.id || undefined} limit={60} />;
  }

  return (
    <div className="view-pad data-page" data-tour="data-page">
      <div className="page-head">
        <div>
          <button type="button" className="btn data-page-back" data-variant="ghost" onClick={() => go("panels")}>
            <Icon as={ArrowLeft} size={14} /><span>Paneller</span>
          </button>
          <h1 className="page-title">{page.title}</h1>
          <p className="meta">
            {page.caption}
            {tab?.note ? ` · ${tab.note}` : ""}
            {time ? ` · güncelleme ${time}` : ""}
            {stale ? " · bayat" : ""}
          </p>
        </div>
      </div>
      <section className="box data-page-box" aria-label={`${page.title} sayfası`} data-stale={stale}>
        {tab && tabs.length > 1 && <Tabs pageId={pageId} tabs={tabs} active={tab} />}
        <div className="data-page-body" role={tabs.length > 1 ? "tabpanel" : undefined} data-testid={`data-page-${pageId}`}>
          {body}
          {panel?.last_error && panel.data != null && (
            <span className="meta faint data-panel-error" title={panel.last_error}>Son deneme: {panel.last_error}</span>
          )}
        </div>
      </section>
    </div>
  );
}
