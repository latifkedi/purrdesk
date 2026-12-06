// F3-6: çubuk grafik. Negatif değerler sıfır çizgisinin altına iner; etiketler kısaltılır, tam metin <title>/tabloda.
import { useId, useMemo, useRef } from "react";
import { clamp, extentOf, formatNumber, isNum, linear, niceTicks, textWidth, truncate } from "./scale";
import { SrTable, arrowStep, mergeText, useRoving, useWidth } from "./kit";
import type { ChartBase } from "./kit";

export interface BarDatum {
  label: string;
  /** null/NaN/Infinity = değer yok (çubuk çizilmez, ayrıca belirtilir). */
  value: number | null | undefined;
}

export interface BarChartProps extends ChartBase {
  data: readonly BarDatum[];
  height?: number;
  formatY?: (y: number) => string;
  /** Çizilecek en çok çubuk (son N). Varsayılan 60. */
  maxBars?: number;
  /** Etiket başına en çok karakter; verilmezse çubuk genişliğinden. */
  maxLabelChars?: number;
}

const M = { top: 18, right: 8, bottom: 22 };

export function BarChart(props: BarChartProps) {
  const { data, label, desc, animate = true, className } = props;
  // NaN/Infinity prop varsayılana düşer (sınırsız çubuk Math.max(...) yayılımında yığını taşırır).
  const maxBars = isNum(props.maxBars) && props.maxBars >= 1 ? Math.min(props.maxBars, 1000) : 60;
  const height = Math.max(80, isNum(props.height) ? props.height : 160);
  const t = mergeText(props.text);
  const host = useRef<HTMLDivElement>(null);
  const w = useWidth(host);
  const titleId = useId();
  const fy = props.formatY ?? ((y: number) => formatNumber(y));

  const all = useMemo(() => data.filter(Boolean).map((d) => ({ label: String(d.label ?? ""), value: isNum(d.value) ? d.value : null })), [data]);
  const items = useMemo(() => all.slice(-Math.max(1, Math.floor(maxBars))), [all, maxBars]);
  const rov = useRoving(items.length);
  const cls = `chart chart-bar-chart${className ? ` ${className}` : ""}`;
  const ext = extentOf(items.map((d) => d.value));

  if (!ext) {
    return (
      <div ref={host} className={`${cls} chart-empty`} style={{ blockSize: height }} role="img" aria-label={`${label}: ${t.empty}`}>
        <span>{t.empty}</span>
      </div>
    );
  }

  // Çubuklar için sıfır her zaman eksende.
  const nice = niceTicks(Math.min(0, ext[0]), Math.max(0, ext[1]), clamp(Math.round((height - M.top - M.bottom) / 36), 2, 6));
  const labelW = Math.max(24, ...nice.ticks.map((v) => textWidth(fy(v)))) + 8;
  const L = labelW;
  const B = height - M.bottom;
  const pw = Math.max(10, w - L - M.right);
  const sy = linear(nice.lo, nice.hi, B, M.top);
  const zero = sy(0);
  const slot = pw / items.length;
  const gap = slot < 4 ? 0 : Math.min(8, slot * 0.28);
  const bw = Math.max(1, slot - gap);
  const maxChars = isNum(props.maxLabelChars) && props.maxLabelChars >= 1 ? props.maxLabelChars : Math.max(2, Math.floor(slot / 6.4));
  // Etiketler sığmıyorsa k'ncı çubuğun etiketi gösterilir.
  const widest = Math.min(maxChars, Math.max(...items.map((d) => Array.from(d.label).length)));
  const every = Math.max(1, Math.ceil((widest * 6 + 4) / slot));
  const valueLabels = items.length <= 12 && slot >= 36;

  const sel = rov.shown != null ? items[rov.shown] : null;
  const readout = sel ? `${sel.label} · ${sel.value == null ? t.noValue : fy(sel.value)}` : "";
  const summary = t.barSummary(all.length, items.length, fy(ext[1]));
  const aria = `${label}. ${desc ? `${desc} ` : ""}${summary}`;
  const barAt = (clientX: number, el: Element) => clamp(Math.floor((clientX - el.getBoundingClientRect().left - L) / slot), 0, items.length - 1);

  return (
    <div ref={host} className={cls} data-animate={animate}>
      <svg viewBox={`0 0 ${w} ${height}`} width={w} height={height} role="group" aria-labelledby={titleId} focusable="false"
        onPointerMove={(e) => rov.setHover(barAt(e.clientX, e.currentTarget))}
        onPointerLeave={() => rov.setHover(null)}
        onKeyDown={(e) => rov.onKeyDown(e, arrowStep)}>
        <title id={titleId}>{aria}</title>
        <g className="chart-grid" aria-hidden="true">
          {nice.ticks.map((v) => (
            <g key={v} data-zero={v === 0}>
              <line x1={L} x2={L + pw} y1={sy(v)} y2={sy(v)} />
              <text className="chart-tick" x={L - 6} y={sy(v)} textAnchor="end" dominantBaseline="central">{fy(v)}</text>
            </g>
          ))}
        </g>
        <text className="chart-readout" x={L + pw} y={8} textAnchor="end" dominantBaseline="central" aria-hidden="true">{readout}</text>
        <g>
          {items.map((d, i) => {
            const x = L + i * slot + gap / 2;
            const neg = d.value != null && d.value < 0;
            const y = d.value == null ? zero : sy(d.value);
            const full = `${d.label}: ${d.value == null ? t.noValue : fy(d.value)}`;
            return (
              <g key={i}>
                {d.value == null
                  ? <line className="chart-bar-none" x1={x} x2={x + bw} y1={zero} y2={zero} aria-hidden="true" />
                  : <rect className="chart-bar" data-neg={neg} data-on={rov.shown === i} style={{ "--i": i } as React.CSSProperties}
                      x={x} width={bw} y={Math.min(y, zero)} height={Math.max(1, Math.abs(zero - y))} rx={Math.min(2, bw / 2)} aria-hidden="true" />}
                {valueLabels && d.value != null && (
                  <text className="chart-tick chart-value" x={x + bw / 2} y={neg ? y + 11 : y - 4} textAnchor="middle" aria-hidden="true">{fy(d.value)}</text>
                )}
                {i % every === 0 && (
                  <text className="chart-tick" x={x + bw / 2} y={B + 15} textAnchor="middle" aria-hidden="true">{truncate(d.label, maxChars)}</text>
                )}
                <rect ref={rov.ref(i)} className="chart-hit" x={L + i * slot} width={slot} y={M.top} height={B - M.top + 1}
                  tabIndex={i === rov.idx ? 0 : -1} role="img" aria-label={full}
                  onFocus={() => { rov.setActive(i); rov.setFocused(true); }} onBlur={() => rov.setFocused(false)} />
              </g>
            );
          })}
        </g>
      </svg>
      <SrTable caption={`${label}. ${summary}`} head={[t.colLabel, t.colValue]} rows={items.map((d) => [d.label, d.value == null ? t.noValue : fy(d.value)])} />
    </div>
  );
}
