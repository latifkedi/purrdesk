// F3-6: zaman şeridi (kararlar). Yatay zaman çizgisi, olay işaretleri, çakışmayan etiketler şeritlere dizilir;
// sığmayan etiket gizlenir ama nokta, ok tuşu gezintisi ve ekran okuyucu tablosunda kalır.
import { useId, useMemo, useRef } from "react";
import { assignLanes, clamp, formatTime, isNum, linear, textWidth, timeTicks, truncate } from "./scale";
import { SrTable, arrowStep, mergeText, useRoving, useWidth } from "./kit";
import type { ChartBase } from "./kit";

export interface TimelineEvent {
  /** epoch ms */
  t: number;
  label: string;
  /** Seçilince üstte gösterilen ek satır (kısaltılır). */
  detail?: string;
}

export interface TimelineChartProps extends ChartBase {
  events: readonly TimelineEvent[];
  formatT?: (t: number) => string;
  /** Etiket şeridi sayısı (1-6, varsayılan 3). */
  maxLanes?: number;
  /** Çizilecek en çok olay (en yeniler). Varsayılan 200. */
  maxEvents?: number;
  /** Etiket başına en çok karakter (varsayılan 24). */
  maxLabelChars?: number;
}

const AXIS_Y = 40;
const LANE_H = 16;

export function TimelineChart(props: TimelineChartProps) {
  const { events, label, desc, animate = true, className } = props;
  // NaN/Infinity prop varsayılana düşer.
  const maxLanes = clamp(Math.floor(isNum(props.maxLanes) ? props.maxLanes : 3), 1, 6);
  const maxEvents = clamp(Math.floor(isNum(props.maxEvents) ? props.maxEvents : 200), 1, 2000);
  const maxChars = Math.max(4, Math.floor(isNum(props.maxLabelChars) ? props.maxLabelChars : 24));
  const t = mergeText(props.text);
  const host = useRef<HTMLDivElement>(null);
  const w = useWidth(host);
  const titleId = useId();
  const ft = props.formatT ?? ((v: number) => formatTime(v));

  const all = useMemo(() => events
    .filter((e) => e && isNum(e.t) && !Number.isNaN(new Date(e.t).getTime()))
    .map((e) => ({ t: e.t, label: String(e.label ?? ""), detail: e.detail ? String(e.detail) : "" }))
    .sort((a, b) => a.t - b.t), [events]);
  const items = useMemo(() => all.slice(-maxEvents), [all, maxEvents]);
  const rov = useRoving(items.length);
  const cls = `chart chart-timeline${className ? ` ${className}` : ""}`;

  if (items.length === 0) {
    return (
      <div ref={host} className={`${cls} chart-empty`} style={{ blockSize: 72 }} role="img" aria-label={`${label}: ${t.empty}`}>
        <span>{t.empty}</span>
      </div>
    );
  }

  const PAD = 12;
  const t0 = items[0].t;
  const t1 = items[items.length - 1].t;
  const sx = linear(t0, t1, PAD, w - PAD);
  const xs = items.map((e) => (t0 === t1 ? w / 2 : sx(e.t)));
  const boxes = items.map((e, i) => {
    const lw = textWidth(truncate(e.label, maxChars));
    return { x: clamp(xs[i], lw / 2, Math.max(lw / 2, w - lw / 2)), w: lw };
  });
  const lanes = assignLanes(boxes, maxLanes);
  const used = Math.max(1, ...lanes.filter((l) => !l.hidden).map((l) => l.lane + 1));
  const height = AXIS_Y + 24 + used * LANE_H + 6;

  const ticks: { v: number; text: string; px: number }[] = [];
  let lastEnd = -Infinity;
  for (const v of timeTicks(t0, t1, Math.max(2, Math.floor(w / 100)))) {
    const text = ft(v);
    const px = sx(v);
    const half = textWidth(text) / 2;
    if (px - half < lastEnd + 8 || px - half < 0 || px + half > w) continue;
    ticks.push({ v, text, px });
    lastEnd = px + half;
  }

  const sel = rov.shown != null ? items[rov.shown] : null;
  const readout = sel ? `${ft(sel.t)} · ${truncate(sel.label, 60)}${sel.detail ? ` · ${truncate(sel.detail, 60)}` : ""}` : "";
  const summary = t.timelineSummary(all.length, ft(all[0].t), ft(all[all.length - 1].t));
  const aria = `${label}. ${desc ? `${desc} ` : ""}${summary}`;
  const nearest = (clientX: number, el: Element) => {
    const px = clientX - el.getBoundingClientRect().left;
    let best = 0;
    let bd = Infinity;
    for (let i = 0; i < xs.length; i++) {
      const d = Math.abs(xs[i] - px);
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
        <text className="chart-readout" x={w - PAD} y={8} textAnchor="end" dominantBaseline="central" aria-hidden="true">{readout}</text>
        <g className="chart-grid" aria-hidden="true">
          <line className="chart-axis" x1={PAD} x2={w - PAD} y1={AXIS_Y} y2={AXIS_Y} />
          {ticks.map((tk) => (
            <g key={tk.v}>
              <line x1={tk.px} x2={tk.px} y1={AXIS_Y - 4} y2={AXIS_Y} />
              <text className="chart-tick" x={tk.px} y={AXIS_Y - 11} textAnchor="middle">{tk.text}</text>
            </g>
          ))}
        </g>
        <g>
          {items.map((e, i) => {
            const ln = lanes[i];
            const ly = AXIS_Y + 24 + ln.lane * LANE_H;
            return (
              <g key={i} style={{ "--i": i } as React.CSSProperties} className="chart-event">
                {!ln.hidden && (
                  <>
                    <line className="chart-leader" x1={xs[i]} x2={xs[i]} y1={AXIS_Y + 4} y2={ly - 9} aria-hidden="true" />
                    <text className="chart-tick chart-event-label" x={boxes[i].x} y={ly} textAnchor="middle" aria-hidden="true">{truncate(e.label, maxChars)}</text>
                  </>
                )}
                <circle ref={rov.ref(i)} className="chart-point chart-marker" data-on={rov.shown === i} cx={xs[i]} cy={AXIS_Y} r={rov.shown === i ? 5 : 4}
                  tabIndex={i === rov.idx ? 0 : -1} role="img" aria-label={`${ft(e.t)}: ${e.label}${e.detail ? `. ${e.detail}` : ""}`}
                  onFocus={() => { rov.setActive(i); rov.setFocused(true); }} onBlur={() => rov.setFocused(false)} />
              </g>
            );
          })}
        </g>
      </svg>
      <SrTable caption={`${label}. ${summary}`} head={[t.colWhen, t.colEvent]} rows={items.map((e) => [ft(e.t), e.detail ? `${e.label}. ${e.detail}` : e.label])} />
    </div>
  );
}
