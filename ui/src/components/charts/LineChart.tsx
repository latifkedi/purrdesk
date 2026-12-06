// F3-6: çizgi grafik (ve mini sparkline). Hazır kütüphane yok; tek renk, ince çizgi, token renkleri.
import { useId, useMemo, useRef } from "react";
import {
  cleanSeries, clamp, decimate, extentOf, formatClock, formatNumber, formatTime, isNum, linear, niceTicks, textWidth, timeTicks,
} from "./scale";
import type { RawPoint } from "./scale";
import { SrTable, arrowStep, mergeText, useRoving, useWidth } from "./kit";
import type { ChartBase } from "./kit";

export interface LineChartProps extends ChartBase {
  /** x: zaman (epoch ms, xKind="time") ya da düz sayı; y: değer, null/NaN/Infinity = boşluk. */
  data: readonly RawPoint[];
  /** "full": eksenli, klavyeli grafik. "spark": eksensiz mini çizgi (piyasa kartı, 30 günlük). */
  variant?: "full" | "spark";
  height?: number;
  xKind?: "time" | "number";
  formatX?: (x: number) => string;
  formatY?: (y: number) => string;
  /** Sabit y aralığı (ör. yüzde 0-100). Verilmezse veriden. */
  yDomain?: readonly [number, number];
  /** Y ekseni 0'ı kapsasın (varsayılan: full için kapalı). */
  includeZero?: boolean;
  /** Çizginin altını açık dolgu ile doldur (full). */
  area?: boolean;
  /** Çizilecek en çok nokta; fazlası en düşük/en yüksek korunarak seyreltilir. Varsayılan 240. */
  maxPoints?: number;
}

const M = { top: 18, right: 10, bottom: 26 };

interface Seg { x: number; y: number }

function pathOf(seg: readonly Seg[]): string {
  return seg.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("");
}

export function LineChart(props: LineChartProps) {
  const {
    data, label, desc, variant = "full", xKind = "time", yDomain, includeZero = false, area = false, maxPoints = 240,
    animate = true, className,
  } = props;
  const spark = variant === "spark";
  const height = Math.max(spark ? 16 : 80, isNum(props.height) ? props.height : spark ? 28 : 160);
  const t = mergeText(props.text);
  const host = useRef<HTMLDivElement>(null);
  const w = useWidth(host);
  const titleId = useId();

  const series = useMemo(() => cleanSeries(data), [data]);
  const shownPts = useMemo(() => decimate(series, maxPoints), [series, maxPoints]);
  const valid = useMemo(() => shownPts.filter((p) => p.y != null) as { x: number; y: number }[], [shownPts]);
  const total = useMemo(() => series.filter((p) => p.y != null).length, [series]);
  const rov = useRoving(valid.length);

  const span = series.length ? series[series.length - 1].x - series[0].x : 0;
  const fx = props.formatX ?? ((x: number) => (xKind === "time" ? (span < 2 * 86_400_000 ? formatClock(x) : formatTime(x)) : formatNumber(x)));
  const fy = props.formatY ?? ((y: number) => formatNumber(y));
  const fxLong = props.formatX ?? ((x: number) => (xKind === "time" ? formatTime(x, span < 2 * 86_400_000) : formatNumber(x)));

  const cls = `chart chart-kind-line${spark ? " chart-spark" : ""}${className ? ` ${className}` : ""}`;

  if (valid.length === 0) {
    return (
      <div ref={host} className={`${cls} chart-empty`} style={{ blockSize: height }} role="img" aria-label={`${label}: ${t.empty}`}>
        {spark ? <span className="chart-empty-dash" aria-hidden="true" /> : <span>{t.empty}</span>}
      </div>
    );
  }

  const ext = extentOf(valid.map((p) => p.y)) as [number, number];
  let [lo, hi] = yDomain && isNum(yDomain[0]) && isNum(yDomain[1]) && yDomain[0] !== yDomain[1]
    ? [Math.min(yDomain[0], yDomain[1]), Math.max(yDomain[0], yDomain[1])]
    : ext;
  if (includeZero && !yDomain) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }

  const xs = valid.map((p) => p.x);
  const x0 = xs[0];
  const x1 = xs[xs.length - 1];

  // Sparkline: eksen yok, kenar boşluğu ince; değerler %10 payla çerçevelenir.
  const pad = spark ? { l: 3, r: 4, t: 3, b: 3 } : null;
  let yTicks: number[] = [];
  if (spark) {
    if (lo === hi) { const p = lo === 0 ? 1 : Math.abs(lo) * 0.1; lo -= p; hi += p; }
    else { const p = (hi - lo) * 0.1; lo -= p; hi += p; }
  } else {
    const nice = niceTicks(lo, hi, clamp(Math.round((height - M.top - M.bottom) / 36), 2, 6));
    lo = yDomain ? lo : nice.lo; hi = yDomain ? hi : nice.hi;
    yTicks = nice.ticks.filter((v) => v >= lo - 1e-9 && v <= hi + 1e-9);
  }
  const labelW = spark ? 0 : Math.max(24, ...yTicks.map((v) => textWidth(fy(v)))) + 8;
  const L = pad ? pad.l : labelW;
  const R = pad ? pad.r : M.right;
  const T = pad ? pad.t : M.top;
  const B = height - (pad ? pad.b : M.bottom);
  const pw = Math.max(10, w - L - R);
  const sx = linear(x0, x1, L, L + pw);
  const sy = linear(lo, hi, B, T);

  // Boşluklarda çizgi kesilir (null = bağlanmaz); tek başına kalan nokta daire olur.
  const segs: Seg[][] = [];
  let cur: Seg[] = [];
  for (const p of shownPts) {
    if (p.y == null) { if (cur.length) segs.push(cur); cur = []; continue; }
    cur.push({ x: sx(p.x), y: sy(p.y) });
  }
  if (cur.length) segs.push(cur);
  const lines = segs.filter((s) => s.length > 1).map(pathOf).join("");
  const dots = segs.filter((s) => s.length === 1).map((s) => s[0]);
  const areaPath = area && !spark
    ? segs.filter((s) => s.length > 1).map((s) => `${pathOf(s)}L${s[s.length - 1].x.toFixed(1)} ${B}L${s[0].x.toFixed(1)} ${B}Z`).join("")
    : "";

  const last = valid[valid.length - 1];
  const summary = t.lineSummary(total, valid.length, fy(ext[0]), fy(ext[1]), fy(last.y));
  const aria = `${label}. ${desc ? `${desc} ` : ""}${summary}`;

  if (spark) {
    return (
      <div ref={host} className={cls} style={{ blockSize: height }} data-animate={animate}>
        <svg viewBox={`0 0 ${w} ${height}`} width={w} height={height} role="img" aria-label={aria} focusable="false">
          <title>{label}</title>
          {lines && <path className="chart-line" d={lines} />}
          {dots.map((d, i) => <circle key={i} className="chart-dot" cx={d.x} cy={d.y} r={2} />)}
          <circle className="chart-dot chart-dot-end" cx={sx(last.x)} cy={sy(last.y)} r={2.5} />
        </svg>
      </div>
    );
  }

  // x ekseni
  const xTickVals = xKind === "time" ? timeTicks(x0, x1, Math.max(3, Math.floor(pw / 75))) : niceTicks(x0, x1, Math.max(3, Math.floor(pw / 75))).ticks.filter((v) => v >= x0 && v <= x1);
  const xTicks: { v: number; text: string; px: number }[] = [];
  let lastEnd = -Infinity;
  for (const v of xTickVals) {
    const text = fx(v);
    const px = x0 === x1 ? L + pw / 2 : sx(v);
    const half = textWidth(text) / 2;
    if (px - half < lastEnd + 6 || px - half < 0 || px + half > w) continue;
    xTicks.push({ v, text, px });
    lastEnd = px + half;
  }
  if (xTicks.length === 0 && x0 === x1) xTicks.push({ v: x0, text: fx(x0), px: L + pw / 2 });

  const sel = rov.shown != null ? valid[rov.shown] : null;
  const readout = sel ? `${fxLong(sel.x)} · ${fy(sel.y)}` : "";
  const nearest = (clientX: number, el: Element) => {
    const r = el.getBoundingClientRect();
    const px = clientX - r.left;
    let best = 0;
    let bd = Infinity;
    for (let i = 0; i < valid.length; i++) {
      const d = Math.abs(sx(valid[i].x) - px);
      if (d < bd) { bd = d; best = i; }
    }
    return best;
  };

  return (
    <div ref={host} className={cls} data-animate={animate}>
      <svg viewBox={`0 0 ${w} ${height}`} width={w} height={height} role="group" aria-labelledby={titleId} focusable="false"
        onPointerMove={(e) => rov.setHover(nearest(e.clientX, e.currentTarget))}
        onPointerLeave={() => rov.setHover(null)}
        onKeyDown={(e) => rov.onKeyDown(e, arrowStep)}>
        <title id={titleId}>{aria}</title>
        <g className="chart-grid" aria-hidden="true">
          {yTicks.map((v) => (
            <g key={v}>
              <line x1={L} x2={L + pw} y1={sy(v)} y2={sy(v)} />
              <text className="chart-tick" x={L - 6} y={sy(v)} textAnchor="end" dominantBaseline="central">{fy(v)}</text>
            </g>
          ))}
          {xTicks.map((tk) => (
            <text key={tk.v} className="chart-tick" x={tk.px} y={B + 20} textAnchor="middle">{tk.text}</text>
          ))}
        </g>
        {areaPath && <path className="chart-area" d={areaPath} aria-hidden="true" />}
        {lines && <path className="chart-line" d={lines} aria-hidden="true" />}
        {dots.map((d, i) => <circle key={i} className="chart-dot" cx={d.x} cy={d.y} r={2.5} aria-hidden="true" />)}
        {sel && <line className="chart-cursor" x1={sx(sel.x)} x2={sx(sel.x)} y1={T} y2={B} aria-hidden="true" />}
        <text className="chart-readout" x={L + pw} y={8} textAnchor="end" dominantBaseline="central" aria-hidden="true">{readout}</text>
        <g className="chart-points">
          {valid.map((p, i) => (
            <circle key={i} ref={rov.ref(i)} className="chart-point" data-on={rov.shown === i} cx={sx(p.x)} cy={sy(p.y)} r={rov.shown === i ? 4 : 3}
              tabIndex={i === rov.idx ? 0 : -1} role="img" aria-label={`${fxLong(p.x)}: ${fy(p.y)}`}
              onFocus={() => { rov.setActive(i); rov.setFocused(true); }} onBlur={() => rov.setFocused(false)} />
          ))}
        </g>
      </svg>
      <SrTable caption={`${label}. ${summary}`} head={[t.colX, t.colY]} rows={valid.map((p) => [fxLong(p.x), fy(p.y)])} />
    </div>
  );
}
