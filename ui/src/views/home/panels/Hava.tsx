// Paket B: hava kartı. Bugün + 3 gün; kod Türkçe metne çevrilir, bilinmeyen kod "—".
import { formatTemp, parseWeather, weatherText, weekdayShort } from "../../../lib/panelData";
import type { DataPanel } from "../../../lib/protocol.gen";

export function HavaView({ panel, stale }: { panel: DataPanel; stale: boolean }) {
  const w = parseWeather(panel.data);
  if (!w) return <span className="meta faint">Hava verisi okunamadı</span>;
  return (
    <div className="hava" data-stale={stale}>
      <div className="hava-now">
        <span className="hava-temp mono">{formatTemp(w.temp)}</span>
        <span className="hava-desc">
          {weatherText(w.code)}
          <span className="meta faint">{[w.location, w.wind !== null ? `rüzgâr ${Math.round(w.wind)} km/sa` : ""].filter(Boolean).join(" · ")}</span>
        </span>
      </div>
      <ul className="hava-days" aria-label="Günlük tahmin">
        {w.days.map((d, i) => (
          <li key={d.date} className="hava-day">
            <span className="meta">{i === 0 ? "Bugün" : weekdayShort(d.date) || d.date}</span>
            <span className="meta faint">{weatherText(d.code)}</span>
            <span className="mono">{formatTemp(d.tmax)}<span className="faint"> / {formatTemp(d.tmin)}</span></span>
            {d.precip !== null && <span className="meta faint">%{d.precip}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}
