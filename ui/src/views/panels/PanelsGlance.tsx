// Ana ekranda paneller yalnız tek satırlık özet + "Paneller" bağlantısı (24.11 paket D). Asıl kartlar #/paneller'de.
import { ChevronRight } from "lucide-react";
import { Icon } from "../../components/ui";
import { formatTemp, parseMarkets, parseNews, parseWeather, weatherText } from "../../lib/panelData";
import type { DataPanel } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { formatChangePct, formatMarketValue } from "../home/DailyBrief";

/** Panel başına kısa özet; veri okunamıyorsa null (satır gösterilmez, uydurulmaz). */
export function glanceText(panel: DataPanel): string | null {
  if (panel.problem || panel.data == null) return null;
  if (panel.name === "hava") {
    const w = parseWeather(panel.data);
    return w ? `${w.location ? `${w.location} ` : ""}${formatTemp(w.temp)}, ${weatherText(w.code).toLocaleLowerCase("tr-TR")}` : null;
  }
  if (panel.name === "piyasa") {
    const m = parseMarkets(panel.data).items[0];
    return m ? `${m.label} ${formatMarketValue(m.value)}${m.change === null ? "" : ` (${formatChangePct(m.change)})`}` : null;
  }
  if (panel.name === "haber") {
    const n = parseNews(panel.data).items.length;
    return n > 0 ? `${n} başlık` : null;
  }
  return null;
}

const GLANCE_ORDER = ["hava", "piyasa", "haber"];

export function PanelsGlance() {
  const panels = useStore((s) => s.panels);
  const go = useStore((s) => s.go);
  const rows = GLANCE_ORDER.flatMap((name) => {
    const p = panels.find((x) => x.name === name);
    const text = p ? glanceText(p) : null;
    return p && text ? [{ name, title: p.title, text }] : [];
  });
  return (
    <section className="glance" aria-label="Panellerden özet">
      <button type="button" className="glance-link" onClick={() => go("panels")}>
        <span className="glance-title">Paneller</span>
        {rows.length === 0 ? (
          <span className="meta faint">Hava, piyasa ve haberler Paneller sayfasında</span>
        ) : (
          rows.map((r) => (
            <span key={r.name} className="glance-item">
              <span className="meta faint">{r.title}</span>
              <span className="glance-text">{r.text}</span>
            </span>
          ))
        )}
        <Icon as={ChevronRight} size={14} />
      </button>
    </section>
  );
}
