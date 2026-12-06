// F3-6: ısı ızgarası (haftalık etkinlik). Sütun = hafta (pazartesi başlar), satır = gün. Gün aritmetiği UTC'dir:
// yaz/kış saati geçişinde kayma ya da çift/eksik gün olmaz. Değer yoğunluğu 4 kademeye indirilir (tek renk, artan koyuluk).
import { useId, useMemo, useRef } from "react";
import type { CSSProperties } from "react";
import { clamp, dayIndex, dayKey, formatNumber, isNum, keyOfIndex, quantize, textWidth, weekdayMon } from "./scale";
import { SrTable, mergeText, useRoving, useWidth } from "./kit";
import type { ChartBase } from "./kit";

export interface HeatCell {
  /** "YYYY-AA-GG" (takvim günü) ya da epoch ms (yerel gün). Geçersiz tarih atlanır. */
  date: string | number;
  /** null/NaN/Infinity/negatif = etkinlik yok. Aynı günün kayıtları toplanır. */
  value: number | null | undefined;
}

export interface HeatGridProps extends ChartBase {
  cells: readonly HeatCell[];
  /** Gösterilecek hafta sayısı (1-53, varsayılan 20); dar alanda sığanı gösterir. */
  weeks?: number;
  /** Son gün; verilmezse verideki en son gün. */
  end?: string | number;
  formatValue?: (v: number) => string;
  /** Dilim sayısı (1-6, varsayılan 4). */
  levels?: number;
}

const GAP = 3;
const LEFT = 28;
const TOP = 16;
const LEGEND = 22;
const MIN_CELL = 6;
const MAX_CELL = 20;

const longDate = new Intl.DateTimeFormat("tr-TR", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const monthName = new Intl.DateTimeFormat("tr-TR", { month: "short", timeZone: "UTC" });
const dayMs = (idx: number) => idx * 86_400_000;

export function HeatGrid(props: HeatGridProps) {
  const { cells, label, desc, animate = true, className } = props;
  const levels = clamp(Math.floor(isNum(props.levels) ? props.levels : 4), 1, 6);
  const t = mergeText(props.text);
  const host = useRef<HTMLDivElement>(null);
  const w = useWidth(host);
  const titleId = useId();
  const fv = props.formatValue ?? ((v: number) => formatNumber(v));

  // Gün → toplam
  const byDay = useMemo(() => {
    const m = new Map<number, number>();
    for (const c of cells) {
      if (!c) continue;
      const k = dayKey(c.date);
      if (!k) continue;
      const v = isNum(c.value) && c.value > 0 ? c.value : 0;
      const idx = dayIndex(k);
      m.set(idx, Math.min(1e15, (m.get(idx) ?? 0) + v));
    }
    return m;
  }, [cells]);

  const endIdx = useMemo(() => {
    const k = props.end != null ? dayKey(props.end) : null;
    if (k) return dayIndex(k);
    let mx = -Infinity;
    for (const i of byDay.keys()) if (i > mx) mx = i;
    return Number.isFinite(mx) ? mx : null;
  }, [props.end, byDay]);

  const fit = Math.max(1, Math.floor((w - LEFT) / (MIN_CELL + GAP)));
  const weeks = clamp(Math.min(Math.floor(isNum(props.weeks) ? props.weeks : 20), fit), 1, 53);
  const cell = clamp(Math.floor((w - LEFT) / weeks) - GAP, MIN_CELL, MAX_CELL);
  // Okuma satırı lejantın sağına sığmıyorsa (dar kart) alt satıra iner; yükseklik en uzun okuma metnine göre sabittir (üzerine gelince zıplamaz).
  const legendEnd = LEFT + textLen(t.less) + 6 + (levels + 1) * 14 + 2 + textLen(t.more);
  const readoutRow = textWidth(`${longDate.format(new Date(Date.UTC(2026, 8, 30)))} · ${t.noValue}`) + 12 > w - legendEnd;
  const height = TOP + 7 * (cell + GAP) + LEGEND + (readoutRow ? 16 : 0);

  const startIdx = endIdx == null ? 0 : endIdx - weekdayMon(endIdx) - (weeks - 1) * 7;
  const total = endIdx == null ? 0 : endIdx - startIdx + 1;
  const rov = useRoving(total);
  const cls = `chart chart-heat${className ? ` ${className}` : ""}`;

  if (endIdx == null) {
    return (
      <div ref={host} className={`${cls} chart-empty`} style={{ blockSize: 7 * (MIN_CELL + GAP) + TOP + LEGEND }} role="img" aria-label={`${label}: ${t.empty}`}>
        <span>{t.empty}</span>
      </div>
    );
  }

  let max = 0;
  let active = 0;
  for (let i = startIdx; i <= endIdx; i++) {
    const v = byDay.get(i) ?? 0;
    if (v > max) max = v;
    if (v > 0) active++;
  }

  const months: { x: number; text: string }[] = [];
  let lastMonth = -1;
  let lastX = -Infinity;
  for (let c = 0; c < weeks; c++) {
    const d = new Date(dayMs(startIdx + c * 7));
    const mo = d.getUTCMonth();
    if (mo === lastMonth) continue;
    lastMonth = mo;
    const x = LEFT + c * (cell + GAP);
    if (x - lastX < 34) continue;
    months.push({ x, text: monthName.format(d) });
    lastX = x;
  }

  const summary = t.heatSummary(total, active, fv(max));
  const aria = `${label}. ${desc ? `${desc} ` : ""}${summary}`;
  const sel = rov.shown != null ? startIdx + rov.shown : null;
  const readout = sel == null ? "" : `${longDate.format(new Date(dayMs(sel)))} · ${(byDay.get(sel) ?? 0) > 0 ? fv(byDay.get(sel)!) : t.noValue}`;

  // Ok tuşları: sol/sağ bir hafta, yukarı/aşağı bir gün.
  const step = (key: string, i: number, n: number): number | null => {
    switch (key) {
      case "ArrowUp": return Math.max(0, i - 1);
      case "ArrowDown": return Math.min(n - 1, i + 1);
      case "ArrowLeft": return i - 7 >= 0 ? i - 7 : i;
      case "ArrowRight": return i + 7 <= n - 1 ? i + 7 : i;
      case "Home": return 0;
      case "End": return n - 1;
      default: return null;
    }
  };
  const cellAt = (clientX: number, clientY: number, el: Element) => {
    const r = el.getBoundingClientRect();
    const c = Math.floor((clientX - r.left - LEFT) / (cell + GAP));
    const row = Math.floor((clientY - r.top - TOP) / (cell + GAP));
    if (c < 0 || c >= weeks || row < 0 || row > 6) return null;
    const i = c * 7 + row;
    return i < total ? i : null;
  };

  return (
    <div ref={host} className={cls} data-animate={animate}>
      <svg viewBox={`0 0 ${w} ${height}`} width={w} height={height} role="group" aria-labelledby={titleId} focusable="false"
        onPointerMove={(e) => rov.setHover(cellAt(e.clientX, e.clientY, e.currentTarget))}
        onPointerLeave={() => rov.setHover(null)}
        onKeyDown={(e) => rov.onKeyDown(e, step)}>
        <title id={titleId}>{aria}</title>
        <g aria-hidden="true">
          {months.map((m) => <text key={m.x} className="chart-tick" x={m.x} y={9} dominantBaseline="central">{m.text}</text>)}
          {[0, 2, 4].map((r) => (
            <text key={r} className="chart-tick" x={LEFT - 6} y={TOP + r * (cell + GAP) + cell / 2} textAnchor="end" dominantBaseline="central">{t.weekdays[r]}</text>
          ))}
          <text className="chart-readout" x={w} y={TOP + 7 * (cell + GAP) + 12 + (readoutRow ? 18 : 0)} textAnchor="end" dominantBaseline="central">{readout}</text>
        </g>
        <g>
          {Array.from({ length: total }, (_, i) => {
            const idx = startIdx + i;
            const c = Math.floor(i / 7);
            const r = i % 7;
            const v = byDay.get(idx) ?? 0;
            const lv = quantize(v, max, levels);
            return (
              <rect key={idx} ref={rov.ref(i)} className="chart-heat-cell" data-level={lv} data-on={rov.shown === i}
                style={{ "--i": c } as CSSProperties} x={LEFT + c * (cell + GAP)} y={TOP + r * (cell + GAP)} width={cell} height={cell} rx={2}
                tabIndex={i === rov.idx ? 0 : -1} role="img"
                aria-label={`${longDate.format(new Date(dayMs(idx)))}: ${v > 0 ? fv(v) : t.noValue}`}
                onFocus={() => { rov.setActive(i); rov.setFocused(true); }} onBlur={() => rov.setFocused(false)} />
            );
          })}
        </g>
        <g aria-hidden="true" transform={`translate(${LEFT}, ${TOP + 7 * (cell + GAP) + 4})`}>
          <text className="chart-tick" x={0} y={8} dominantBaseline="central">{t.less}</text>
          {Array.from({ length: levels + 1 }, (_, lv) => (
            <rect key={lv} className="chart-heat-cell chart-heat-key" data-level={lv} x={textLen(t.less) + 6 + lv * 14} y={1} width={10} height={10} rx={2} />
          ))}
          <text className="chart-tick" x={textLen(t.less) + 6 + (levels + 1) * 14 + 2} y={8} dominantBaseline="central">{t.more}</text>
        </g>
      </svg>
      <SrTable caption={`${label}. ${summary}`} head={[t.colWhen, t.colValue]}
        rows={Array.from({ length: total }, (_, i) => startIdx + i).filter((idx) => (byDay.get(idx) ?? 0) > 0)
          .map((idx) => [keyOfIndex(idx), fv(byDay.get(idx)!)])} />
    </div>
  );
}

const textLen = (s: string) => Array.from(s).length * 6.6;
