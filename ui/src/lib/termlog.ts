// P32: kalıcı terminal kaydı için saf yardımcılar (arama, gün aralığı, base64). Bileşenler bunları kullanır.
import type { TermlogRecording, TermlogSegment } from "./protocol.gen";

/** Görüntüleyici hedefi: `day` verilirse o günün kayıtları listelenir (dünkü çıktı); `seq` verilirse doğrudan o parça. */
export interface TermlogViewerTarget {
  terminalId: string | null;
  projectId: string | null;
  profile: string | null;
  seq?: number;
  query?: string;
  day?: [number, number];
}

export const TERMLOG_PAGE = 262144;
export const FIND_MAX_MATCHES = 2000;

/** Daemon'daki history.ingest.fold ile aynı: İ/I/ı → i, sonra küçük harf. */
export function foldTr(text: string): string {
  return text.replace(/İ/g, "i").replace(/I/g, "i").replace(/ı/g, "i").toLowerCase();
}

export interface Match { line: number; col: number; len: number }

/**
 * Satırlarda büyük/küçük harf ve Türkçe i/İ duyarsız arama. `fold` uzunluğu değiştirmediği için (her harf bir harfe)
 * sütun, özgün satırdaki konumla aynıdır. Sonuçlar yukarıdan aşağıya sıralıdır.
 */
export function findMatches(lines: readonly string[], query: string, max = FIND_MAX_MATCHES): Match[] {
  const q = foldTr(query);
  if (!q.trim()) return [];
  const out: Match[] = [];
  for (let i = 0; i < lines.length && out.length < max; i++) {
    const hay = foldTr(lines[i]);
    let from = 0;
    for (;;) {
      const at = hay.indexOf(q, from);
      if (at < 0) break;
      out.push({ line: i, col: at, len: q.length });
      if (out.length >= max) break;
      from = at + Math.max(1, q.length);
    }
  }
  return out;
}

/** Sıradaki/önceki eşleşme (sona gelince başa sarar); eşleşme yoksa -1. */
export function stepIndex(current: number, count: number, dir: 1 | -1): number {
  if (count <= 0) return -1;
  if (current < 0) return dir === 1 ? 0 : count - 1;
  return (current + dir + count) % count;
}

/** Yerel saate göre `offsetDays` gün önceki günün [başlangıç, ertesi gün başlangıcı) aralığı (ms). */
export function dayRange(now: number, offsetDays: number): [number, number] {
  const d = new Date(now);
  const start = new Date(d.getFullYear(), d.getMonth(), d.getDate() - offsetDays).getTime();
  const end = new Date(d.getFullYear(), d.getMonth(), d.getDate() - offsetDays + 1).getTime();
  return [start, end];
}

export const yesterday = (now: number): [number, number] => dayRange(now, 1);

export function segmentInRange(s: Pick<TermlogSegment, "start_ms" | "end_ms">, [a, b]: [number, number]): boolean {
  return s.end_ms >= a && s.start_ms < b;
}

export function recordingInRange(r: Pick<TermlogRecording, "started_ms" | "last_ms">, [a, b]: [number, number]): boolean {
  return r.last_ms >= a && r.started_ms < b;
}

export function b64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

const pad = (n: number) => String(n).padStart(2, "0");
export const clock = (ms: number) => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; };

/** "14:03:10–14:04:09 · 120 KB" */
export function segmentLabel(s: Pick<TermlogSegment, "start_ms" | "end_ms" | "disk_bytes">): string {
  const kb = Math.max(1, Math.round(s.disk_bytes / 1024));
  return `${clock(s.start_ms)}–${clock(s.end_ms)} · ${kb.toLocaleString("tr-TR")} KB`;
}

export function dayLabel(range: [number, number]): string {
  const d = new Date(range[0]);
  return `${d.getDate()}.${pad(d.getMonth() + 1)}.${d.getFullYear()}`;
}
