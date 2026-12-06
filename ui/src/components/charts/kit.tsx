// F3-6: dört grafiğin ortak parçaları: metinler (prop ile değiştirilebilir), genişlik ölçümü, ok tuşlu gezinti,
// ekran okuyucu tablosu. Paylaşılan metin dosyasına (metin/tr.ts) dokunulmaz; varsayılan Türkçe metinler burada.
import { useCallback, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode, RefObject } from "react";
import "./charts.css";

export interface ChartText {
  empty: string;
  noValue: string;
  colX: string;
  colY: string;
  colLabel: string;
  colValue: string;
  colWhen: string;
  colEvent: string;
  less: string;
  more: string;
  /** Ekran okuyucu özeti: kaç değer, kaçı çiziliyor, en düşük/yüksek/son. */
  lineSummary: (total: number, shown: number, min: string, max: string, last: string) => string;
  barSummary: (total: number, shown: number, max: string) => string;
  heatSummary: (days: number, active: number, max: string) => string;
  timelineSummary: (count: number, first: string, last: string) => string;
  /** Klavyeyle gezinen grafiklerde ilk odakta okunan ipucu. */
  hint: string;
  weekdays: readonly [string, string, string, string, string, string, string];
}

export const DEFAULT_TEXT: ChartText = {
  empty: "Veri yok",
  noValue: "değer yok",
  colX: "Tarih",
  colY: "Değer",
  colLabel: "Ad",
  colValue: "Değer",
  colWhen: "Tarih",
  colEvent: "Olay",
  less: "Az",
  more: "Çok",
  lineSummary: (t, s, mn, mx, l) => `${t} değer${s < t ? `, ${s} noktada gösteriliyor` : ""}. En düşük ${mn}, en yüksek ${mx}, son ${l}.`,
  barSummary: (t, s, mx) => `${t} çubuk${s < t ? `, son ${s} tanesi gösteriliyor` : ""}. En yüksek ${mx}.`,
  heatSummary: (d, a, mx) => `${d} gün, ${a} gününde etkinlik var. En yoğun gün ${mx}.`,
  timelineSummary: (n, f, l) => `${n} olay, ${f} ile ${l} arasında.`,
  hint: "Ok tuşlarıyla gezin.",
  weekdays: ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"],
};

export const mergeText = (t?: Partial<ChartText>): ChartText => (t ? { ...DEFAULT_TEXT, ...t } : DEFAULT_TEXT);

/** Kapsayıcı genişliği (px). ResizeObserver yoksa ya da ilk boyamada yedek genişlik. */
export function useWidth(ref: RefObject<HTMLElement | null>, fallback = 320): number {
  const [w, setW] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const apply = (x: number) => setW((prev) => {
      const n = Math.max(60, Math.floor(x));
      return Number.isFinite(n) && n !== prev ? n : prev;
    });
    const first = el.getBoundingClientRect().width;
    if (first > 0) apply(first);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((es) => {
      const cw = es[0]?.contentRect.width;
      if (typeof cw === "number" && cw > 0) apply(cw);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

/**
 * Ok tuşlu gezinti (roving tabindex): tek durak noktası, Sekme ile gruptan çıkılır.
 * step(tuş, geçerli, adet) yeni indeksi ya da null (tuş bu grafikte kullanılmıyor) döner.
 */
export function useRoving(count: number) {
  const [active, setActive] = useState(0);
  const [hover, setHover] = useState<number | null>(null);
  const [focused, setFocused] = useState(false);
  const els = useRef<(SVGElement | null)[]>([]);
  const idx = Math.min(Math.max(0, active), Math.max(0, count - 1));
  const go = useCallback((i: number) => {
    const n = Math.min(Math.max(0, i), Math.max(0, count - 1));
    setActive(n);
    els.current[n]?.focus();
  }, [count]);
  const onKeyDown = (e: KeyboardEvent, step: (key: string, i: number, n: number) => number | null) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const next = step(e.key, idx, count);
    if (next == null) return;
    e.preventDefault();
    go(next);
  };
  const shown = hover ?? (focused ? idx : null);
  return {
    idx, shown, setActive, setHover, setFocused, go, onKeyDown,
    ref: (i: number) => (el: SVGElement | null) => { els.current[i] = el; },
  };
}

export const arrowStep = (key: string, i: number, n: number): number | null => {
  switch (key) {
    case "ArrowLeft": case "ArrowUp": return Math.max(0, i - 1);
    case "ArrowRight": case "ArrowDown": return Math.min(n - 1, i + 1);
    case "Home": return 0;
    case "End": return n - 1;
    default: return null;
  }
};

/** Ekranda görünmeyen, ekran okuyucuya açık veri tablosu. */
export function SrTable({ caption, head, rows }: { caption: string; head: readonly string[]; rows: readonly (readonly ReactNode[])[] }) {
  return (
    <div className="chart-sr">
      <table>
        <caption>{caption}</caption>
        <thead><tr>{head.map((h, i) => <th key={i} scope="col">{h}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}</tr>)}</tbody>
      </table>
    </div>
  );
}

export interface ChartBase {
  /** Ekran okuyucu ve <title> için grafik adı (zorunlu). */
  label: string;
  /** Ek açıklama (<desc>); verilmezse özet kullanılır. */
  desc?: string;
  text?: Partial<ChartText>;
  /** Giriş animasyonu; varsayılan açık. Hareketi azalt ayarı ve prefers-reduced-motion CSS'te ayrıca uygulanır. */
  animate?: boolean;
  className?: string;
}
