// F3-1: toplayıcı panellerinin kartları (paket D'den beri Paneller sayfasında, #/paneller). Her kart kendi bayatlığını
// taşır (Ö14); veri metin düğümü olarak basılır. Hava kartında şehir seçimi ve "yenileniyor" durumu var.
import { createElement, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { ArrowRight, MapPin } from "lucide-react";
import { Icon } from "../../components/ui";
import { parseWeather } from "../../lib/panelData";
import { isWeatherWaiting, WEATHER_PENDING_TIMEOUT_MS } from "../../lib/weather";
import { CityPicker } from "../panels/CityPicker";
import { formatPanelTime, panelEntries, panelStale } from "../../lib/dataPanels";
import type { DataPanel } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { panelView } from "./panelRegistry";

function GenericPanelView({ panel }: { panel: DataPanel }) {
  const rows = panelEntries(panel.data);
  if (rows.length === 0) return <span className="meta faint">Gösterilecek alan yok</span>;
  return (
    <dl className="data-panel-rows">
      {rows.map(([k, v]) => (
        <div key={k} className="data-panel-row">
          <dt className="meta faint">{k}</dt>
          <dd className="mono">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** "Tümünü aç →": panelin kendi sayfasına (#/paneller/<panel>) gider. */
function OpenAll({ name, title }: { name: string; title: string }) {
  const go = useStore((s) => s.go);
  return (
    <button type="button" className="btn data-panel-open" data-variant="ghost" data-testid={`data-panel-open-${name}`}
      onClick={() => go("panels", { panelId: name })} aria-label={`${title}: tümünü aç`}>
      <span>Tümünü aç</span><Icon as={ArrowRight} size={14} />
    </button>
  );
}

export function DataPanelCard({ panel, now, action, notice, page, bare }: {
  panel: DataPanel; now: number; action?: ReactNode; notice?: ReactNode;
  /** Kendi sayfasının kimliği: verilirse başlıkta "Tümünü aç →" bulunur. */
  page?: string;
  /** Çerçevesiz (kendi sayfasında): başlık ve kutu yok, yalnız gövde. */
  bare?: boolean;
}) {
  const stale = panelStale(panel, now);
  const time = formatPanelTime(panel.generated_at);
  const Wrap = bare ? "div" : "article";
  return (
    <Wrap className={bare ? "data-panel-bare" : "box data-panel"} data-stale={stale} data-testid={`data-panel-${panel.name}`}
      aria-label={`${panel.title} paneli`}>
      {bare ? (action && <div className="data-panel-head">{action}</div>) : (
        <div className="data-panel-head">
          <h3 className="card-title">{panel.title}</h3>
          {time && <span className="meta faint">{time}</span>}
          {stale && <span className="stale-tag">bayat</span>}
          {action}
          {page && <OpenAll name={page} title={panel.title} />}
        </div>
      )}
      {notice}
      <div className="data-panel-body">
      {panel.problem ? (
        <span className="meta faint">Panel okunamadı: {panel.problem}</span>
      ) : panel.data == null ? (
        <span className="meta faint">{panel.last_error ? "Veri alınamadı" : "İlk veri bekleniyor"}</span>
      ) : (
        // kayıttaki görünümler modül düzeyinde sabit bileşenlerdir (her çizimde yeni tür yaratılmaz)
        createElement(panelView(panel.name) ?? GenericPanelView, { panel, stale })
      )}
      </div>
      {panel.last_error && (
        <span className="meta faint data-panel-error" title={panel.last_error}>Son deneme: {panel.last_error}</span>
      )}
    </Wrap>
  );
}

export function HavaCard({ panel, now, bare }: { panel: DataPanel; now: number; bare?: boolean }) {
  const pending = useStore((s) => s.weatherPending);
  const pendingAt = useStore((s) => s.weatherPendingAt);
  const baseline = useStore((s) => s.weatherBaseline);
  const set = useStore((s) => s.set);
  const [open, setOpen] = useState(false);
  const current = parseWeather(panel.data)?.location ?? "";

  const waiting = isWeatherWaiting(pending, pendingAt, current, panel, baseline, now);
  useEffect(() => {
    if (pending === null) return;
    if (!waiting) {
      set({ weatherPending: null, weatherPendingAt: null, weatherBaseline: null });
      return;
    }
    if (pendingAt === null) return;
    const left = WEATHER_PENDING_TIMEOUT_MS - (Date.now() - pendingAt);
    if (left <= 0) {
      set({ weatherPending: null, weatherPendingAt: null, weatherBaseline: null });
      return;
    }
    const timer = setTimeout(() => {
      set({ weatherPending: null, weatherPendingAt: null, weatherBaseline: null });
    }, left);
    return () => clearTimeout(timer);
  }, [pending, pendingAt, waiting, set]);

  return (
    <>
      <DataPanelCard panel={panel} now={now} bare={bare} page={bare ? undefined : "hava"}
        action={(
          <button type="button" className="btn data-panel-action" data-variant="ghost" onClick={() => setOpen(true)}
            aria-label={`Hava için şehir seç (şu an ${current || "ayarlanmadı"})`} title="Şehir seç">
            <Icon as={MapPin} size={14} /><span>{current || "Şehir seç"}</span>
          </button>
        )}
        notice={waiting ? <span className="meta data-panel-pending" role="status">{pending} için yenileniyor</span> : null} />
      {open && <CityPicker current={current} onClose={() => setOpen(false)} />}
    </>
  );
}

/** Veri panelleri kartları: Paneller sayfasındaki TEK ızgaraya katılır (kendi sarmalayıcısı yok; boş durum tam genişlik). */
const PAGE_OF: Record<string, string> = { piyasa: "piyasa", haber: "haber", hava: "hava" };

export function DataPanels() {
  const panels = useStore((s) => s.panels);
  const now = useNow();
  const shown = panels.filter((p) => panelView(p.name) !== null);
  if (shown.length === 0) {
    return (
      <div className="box empty-box panel-grid-wide">
        <p className="empty-title">Veri paneli yok</p>
        <p className="meta">Piyasa, haber ve hava toplayıcıdan gelir; ilk veri yazılınca burada görünür. Daemon kapalıysa son veri de gelmez.</p>
      </div>
    );
  }
  return (
    <>
      {shown.map((p) => p.name === "hava"
        ? <HavaCard key={p.name} panel={p} now={now} />
        : <DataPanelCard key={p.name} panel={p} now={now} page={PAGE_OF[p.name]} />)}
    </>
  );
}
