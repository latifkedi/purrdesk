// F3-6 grafik bileşenleri: saf ölçek ve veri temizleme işlevleri (React'siz, vitest ile sınanır).
// Kural: bozuk değer (NaN, Infinity, null, aşırı büyük) hiçbir zaman çizime ulaşmaz; "değer yok" olarak boşluk bırakır.

/** Bu büyüklüğün üstü sayı sayılmaz (ölçek hesabı taşmasın). */
export const LIMIT = 1e15;

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= LIMIT;

export interface RawPoint { x: number; y: number | null | undefined }
export interface Pt { x: number; y: number | null }

/** x'i geçersiz olanı atar, y'si geçersiz olanı null (boşluk) yapar, x'e göre kararlı sıralar. */
export function cleanSeries(raw: readonly RawPoint[]): Pt[] {
  const out: Pt[] = [];
  for (const p of raw) {
    if (!p || !isNum(p.x)) continue;
    out.push({ x: p.x, y: isNum(p.y) ? p.y : null });
  }
  for (let i = 1; i < out.length; i++) {
    if (out[i].x < out[i - 1].x) return out.sort((a, b) => a.x - b.x);
  }
  return out;
}

/**
 * Büyük seriyi en çok ~maxPoints noktaya indirir. Kovada en düşük ve en yüksek nokta korunur (ani tepe kaybolmaz),
 * tamamen boş kova tek bir boşluk (null) olarak kalır. maxPoints < 4 ise 4 alınır.
 */
export function decimate(pts: readonly Pt[], maxPoints: number): Pt[] {
  const max = Math.max(4, Math.floor(isNum(maxPoints) ? maxPoints : 4));
  if (pts.length <= max) return pts.slice();
  const buckets = Math.floor(max / 2);
  const size = pts.length / buckets;
  const out: Pt[] = [];
  for (let b = 0; b < buckets; b++) {
    const from = Math.floor(b * size);
    const to = b === buckets - 1 ? pts.length : Math.floor((b + 1) * size);
    let lo: Pt | null = null;
    let hi: Pt | null = null;
    let firstNull: Pt | null = null;
    for (let i = from; i < to; i++) {
      const p = pts[i];
      if (p.y == null) { firstNull ??= p; continue; }
      if (!lo || p.y < (lo.y as number)) lo = p;
      if (!hi || p.y > (hi.y as number)) hi = p;
    }
    if (!lo || !hi) { if (firstNull) out.push(firstNull); continue; }
    // Kovadaki boşluk (null) x sırasındaki yerine konur: kova başında ya da ortasında olsa da çizgi boşluğun üstünden bağlanmaz.
    const pick = lo === hi ? [lo] : [lo, hi];
    if (firstNull) pick.push(firstNull);
    out.push(...pick.sort((a, b) => a.x - b.x));
  }
  return out;
}

export function extentOf(vals: Iterable<number | null | undefined>): [number, number] | null {
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of vals) {
    if (!isNum(v)) continue;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  return lo <= hi ? [lo, hi] : null;
}

function niceNum(range: number, round: boolean): number {
  const exp = Math.floor(Math.log10(range));
  const f = range / 10 ** exp;
  const nf = round ? (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) : f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10;
  return nf * 10 ** exp;
}

export interface Nice { lo: number; hi: number; step: number; ticks: number[] }

/** Okunur eksen: [lo,hi] genişletilir, 1/2/5 adımlı eşit aralıklı tikler. Sıfır aralık (hepsi eşit) ±pay ile açılır. */
export function niceTicks(lo: number, hi: number, count = 4): Nice {
  if (!isNum(lo) || !isNum(hi)) return { lo: 0, hi: 1, step: 1, ticks: [0, 1] };
  if (lo > hi) [lo, hi] = [hi, lo];
  // Kayan nokta gürültüsü kadar aralık (0,1+0,2 ile 0,3) eşit sayılır; yoksa yuvarlanan tikler aynı değere çöker.
  if (hi - lo <= Math.max(Math.abs(lo), Math.abs(hi)) * 1e-9) hi = lo;
  if (lo === hi) {
    const pad = lo === 0 ? 1 : Math.abs(lo) * 0.1;
    lo -= pad;
    hi += pad;
  }
  const span = hi - lo;
  if (!(span > 0) || !Number.isFinite(span)) return { lo: 0, hi: 1, step: 1, ticks: [0, 1] };
  const range = niceNum(span, false);
  const step = niceNum(range / Math.max(1, count - 1), true);
  const nlo = Math.floor(lo / step + 1e-9) * step;
  const nhi = Math.ceil(hi / step - 1e-9) * step;
  const dec = Math.min(100, Math.max(0, -Math.floor(Math.log10(step)) + 1));
  const n = Math.min(12, Math.round((nhi - nlo) / step));
  const ticks: number[] = [];
  for (let i = 0; i <= n; i++) ticks.push(Number((nlo + i * step).toFixed(dec)));
  return { lo: ticks[0], hi: ticks[ticks.length - 1], step, ticks };
}

/** Doğrusal ölçek. Sıfır aralıkta orta noktaya düşer (0'a bölme yok). */
export function linear(d0: number, d1: number, r0: number, r1: number): (v: number) => number {
  const span = d1 - d0;
  if (span === 0 || !Number.isFinite(span)) return () => (r0 + r1) / 2;
  const k = (r1 - r0) / span;
  return (v) => r0 + (v - d0) * k;
}

/** NaN gelirse lo döner (prop'tan gelen NaN genişlik/hafta/şerit sayısı SVG'ye NaN olarak sızmasın). */
export const clamp = (v: number, lo: number, hi: number) => (Number.isNaN(v) ? lo : Math.min(hi, Math.max(lo, v)));

const graphemeSeg = typeof Intl !== "undefined" && "Segmenter" in Intl ? new Intl.Segmenter("tr", { granularity: "grapheme" }) : null;
/** Görünen karakterlere (grafem) böler: ZWJ'li emoji, bayrak, birleşik aksan bölünmez. Segmenter yoksa kod noktası. */
const graphemes = (s: string): string[] => (graphemeSeg ? Array.from(graphemeSeg.segment(s), (g) => g.segment) : Array.from(s));

/** Grafem sınırında kısaltır (vekil çift, ZWJ dizisi, bayrak bölünmez), sona … ekler. */
export function truncate(s: string, max: number): string {
  const chars = graphemes(String(s ?? ""));
  const m = Math.max(1, Math.floor(max));
  if (chars.length <= m) return chars.join("");
  return chars.slice(0, Math.max(1, m - 1)).join("").trimEnd() + "…";
}

/** Yaklaşık metin genişliği (px); Geist ~0,6 em. Düzen için yeterli, ölçüm gerektirmez. */
export const textWidth = (s: string, px = 12) => graphemes(s).length * px * 0.6;

// ---- Sayı ve tarih biçimleri (tr-TR) ----

const nf = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });
const nfCompact = new Intl.NumberFormat("tr-TR", { notation: "compact", maximumFractionDigits: 1 });

export function formatNumber(v: number | null | undefined): string {
  if (!isNum(v)) return "–";
  return Math.abs(v) >= 100_000 ? nfCompact.format(v) : nf.format(v);
}

export function formatTime(ms: number, withTime = false): string {
  if (!Number.isFinite(ms)) return "–";
  try {
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return "–";
    return new Intl.DateTimeFormat("tr-TR", withTime
      ? { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }
      : { day: "numeric", month: "short" }).format(d);
  } catch { return "–"; }
}

export function formatClock(ms: number): string {
  try {
    const d = new Date(ms);
    return Number.isNaN(d.getTime()) ? "–" : new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit" }).format(d);
  } catch { return "–"; }
}

/**
 * Zaman ekseni tikleri. 2 günden uzun aralıkta yerel gece yarısına oturur ve takvim günüyle ilerler
 * (yaz/kış saati geçişinde 23 ya da 25 saatlik gün kayma yapmaz); kısa aralıkta tam saatlere oturur.
 */
export function timeTicks(min: number, max: number, count = 5): number[] {
  if (!isNum(min) || !isNum(max) || Number.isNaN(new Date(min).getTime()) || Number.isNaN(new Date(max).getTime())) return [];
  if (max <= min) return [min];
  const span = max - min;
  const want = Math.max(2, count);
  const out: number[] = [];
  const DAY = 86_400_000;
  if (span >= 2 * DAY) {
    const days = span / DAY;
    const step = [1, 2, 3, 7, 14, 30, 61, 91, 182, 365].find((s) => days / s <= want) ?? 730;
    const d = new Date(min);
    d.setHours(0, 0, 0, 0);
    if (d.getTime() < min) d.setDate(d.getDate() + 1);
    for (let i = 0; i < 400 && d.getTime() <= max; i++) {
      out.push(d.getTime());
      d.setDate(d.getDate() + step);
    }
    return out;
  }
  const HOUR = 3_600_000;
  const step = [1, 2, 3, 6, 12].find((s) => span / (s * HOUR) <= want) ?? 12;
  const d = new Date(min);
  d.setMinutes(0, 0, 0);
  if (d.getTime() < min) d.setHours(d.getHours() + 1);
  for (let i = 0; i < 100 && d.getTime() <= max; i++) {
    out.push(d.getTime());
    d.setHours(d.getHours() + step);
  }
  return out;
}

// ---- Gün anahtarları (ısı ızgarası): saat dilimi ve DST'den bağımsız takvim günü ----

const KEY = /^(\d{4})-(\d{2})-(\d{2})/;
const pad2 = (n: number) => String(n).padStart(2, "0");

/** "YYYY-AA-GG" (ön ek yeter) ya da epoch ms (YEREL gün) → "YYYY-AA-GG"; geçersizse null. */
export function dayKey(v: string | number): string | null {
  if (typeof v === "string") {
    const m = KEY.exec(v);
    if (!m) return null;
    const mo = +m[2];
    const da = +m[3];
    if (mo < 1 || mo > 12 || da < 1 || da > 31) return null;
    const t = new Date(Date.UTC(+m[1], mo - 1, da));
    return t.getUTCMonth() === mo - 1 ? `${m[1]}-${m[2]}-${m[3]}` : null;
  }
  if (!isNum(v)) return null;
  const d = new Date(v);
  // Anahtar biçimi 4 haneli yıl; 0-9999 dışı (bozuk zaman damgası) atlanır, yoksa dayIndex çöker.
  if (Number.isNaN(d.getTime()) || d.getFullYear() < 0 || d.getFullYear() > 9999) return null;
  return `${String(d.getFullYear()).padStart(4, "0")}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** Gün anahtarı → 1970'ten beri gün sayısı (UTC aritmetiği; DST'siz). */
export function dayIndex(key: string): number {
  const m = KEY.exec(key)!;
  return Math.round(Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86_400_000);
}

export const keyOfIndex = (idx: number): string => {
  const d = new Date(idx * 86_400_000);
  return `${String(d.getUTCFullYear()).padStart(4, "0")}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
};

/** 0 = pazartesi ... 6 = pazar. 1970-01-01 perşembe (3). */
export const weekdayMon = (idx: number): number => (((idx + 3) % 7) + 7) % 7;

/** Değeri 0..levels düzeyine indirir: <=0 ya da geçersiz → 0; pozitifler 1..levels. */
export function quantize(v: number | null | undefined, max: number, levels = 4): number {
  if (!isNum(v) || v <= 0 || !(max > 0)) return 0;
  return clamp(Math.ceil((v / max) * levels), 1, levels);
}

/**
 * Üst üste binen etiketler için şerit atama. Her öğe merkezi x ve genişliği w ile gelir; ilk uygun şeride konur,
 * hiçbirine sığmazsa hidden=true (etiket çizilmez, nokta ve klavye gezintisi kalır).
 */
export function assignLanes(items: readonly { x: number; w: number }[], laneCount: number, gap = 6): { lane: number; hidden: boolean }[] {
  const ends: number[] = Array.from({ length: Math.max(1, laneCount) }, () => -Infinity);
  return items.map((it) => {
    const start = it.x - it.w / 2;
    for (let l = 0; l < ends.length; l++) {
      if (start >= ends[l] + gap) { ends[l] = it.x + it.w / 2; return { lane: l, hidden: false }; }
    }
    return { lane: 0, hidden: true };
  });
}
