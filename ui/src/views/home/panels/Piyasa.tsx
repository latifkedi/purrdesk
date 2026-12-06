// Paket B + W1-C: piyasa görünümü. Kart (Paneller sayfası) izleme listesinin ilk birkaç kalemini özetler; kendi sayfasında
// sekme (BIST, S&P 500, Kripto, Döviz/Emtia) başına tam liste. Okunamayan kalem uydurulmaz; kapalı piyasada son kapanış etiketi.
import { parseMarketGroups, parseMarkets, sparkPoints } from "../../../lib/panelData";
import type { MarketItem } from "../../../lib/panelData";
import type { DataPanel } from "../../../lib/protocol.gen";
import { useNow } from "../../../lib/useNow";
import { formatChangePct, formatMarketValue } from "../DailyBrief";

const SUMMARY = 6;
const DAY_MS = 24 * 3600 * 1000;

/** Son işlem 1 günden eskiyse (hafta sonu, tatil, kapanış) "son: 25 Kas" etiketi; yeniyse boş. */
export function closeLabel(asOf: string, nowMs: number): string {
  const ms = Date.parse(asOf);
  if (!Number.isFinite(ms) || nowMs - ms < DAY_MS) return "";
  return `son: ${new Intl.DateTimeFormat("tr-TR", { day: "numeric", month: "short" }).format(new Date(ms))}`;
}

function Row({ m, nowMs }: { m: MarketItem; nowMs: number }) {
  const tone = m.change === null ? "flat" : m.change > 0 ? "up" : m.change < 0 ? "down" : "flat";
  const points = sparkPoints(m.spark);
  const closed = closeLabel(m.asOf, nowMs);
  return (
    <li className="piyasa-row" data-tone={tone} data-stale={m.stale}>
      <span className="piyasa-label">
        <span className="meta piyasa-sym" title={m.label}>{m.label}</span>
        {m.name && <span className="meta faint piyasa-name" title={m.name}>{m.name}</span>}
      </span>
      <svg className="piyasa-spark" viewBox="0 0 72 20" aria-hidden="true" preserveAspectRatio="none">
        {points && <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />}
      </svg>
      <span className="piyasa-val mono">{formatMarketValue(m.value)}</span>
      <span className="piyasa-chg mono">{m.change === null ? "—" : formatChangePct(m.change)}</span>
      {(m.stale || closed) && <span className="stale-tag">{m.stale ? "bayat" : closed}</span>}
    </li>
  );
}

export function PiyasaView({ panel, stale, group, limit }: { panel: DataPanel; stale: boolean; group?: string; limit?: number }) {
  const nowMs = useNow();
  const { items, notes } = parseMarkets(panel.data);
  const g = group ? parseMarketGroups(panel.data).find((x) => x.id === group) : undefined;
  const rows = (g ? g.items : items).slice(0, limit ?? (g ? g.items.length : SUMMARY));
  if (rows.length === 0) {
    return <span className="meta faint">{g ? "Bu sekmede gösterilecek kalem yok" : "Gösterilecek kalem yok"}{g && notes.length > 0 ? ` · ${notes[0]}` : ""}</span>;
  }
  return (
    <div className="piyasa" data-stale={stale}>
      <ul className="piyasa-list" aria-label="İzleme listesi">
        {rows.map((m) => <Row key={m.key} m={m} nowMs={nowMs} />)}
      </ul>
      {notes.length > 0 && <span className="meta faint piyasa-notes" title={notes.join("\n")}>{notes[0]}</span>}
    </div>
  );
}
