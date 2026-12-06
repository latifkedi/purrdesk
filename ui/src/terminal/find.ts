// P32: xterm tamponunda (canlı çıktı + kaydırma geçmişi) arama ve eşleşmeye gitme.
import { findMatches } from "../lib/termlog";
import type { Match } from "../lib/termlog";

/** Yalnız ihtiyaç duyulan xterm yüzeyi (testte sahte nesneyle verilebilsin). */
export interface BufferLike {
  buffer: { active: { length: number; getLine(i: number): { translateToString(trimRight?: boolean): string } | undefined } };
}
export interface SelectLike { select(col: number, row: number, len: number): void; scrollToLine(line: number): void; rows: number }

/** Tamponun tüm satırları (kaydırma geçmişi dahil), sağdaki boşluklar kırpılmış. */
export function bufferLines(term: BufferLike): string[] {
  const buf = term.buffer.active;
  const out: string[] = [];
  for (let i = 0; i < buf.length; i++) out.push(buf.getLine(i)?.translateToString(true) ?? "");
  return out;
}

export function searchBuffer(term: BufferLike, query: string): Match[] {
  return findMatches(bufferLines(term), query);
}

/** Eşleşmeyi seçer ve görünür alanın ortasına kaydırır. */
export function gotoMatch(term: SelectLike, m: Match): void {
  term.select(m.col, m.line, m.len);
  term.scrollToLine(Math.max(0, m.line - Math.floor(term.rows / 2)));
}
