// Ajanın terminalde sorduğu seçim (izin isteği, plan onayı): ekrandaki satırlardan okunur. Saf işlev; seçenekler terminalde
// yazdığı gibi, eksiksiz gelir. Biçim tanınmazsa null döner ve yanıt terminale bırakılır: yanlış onay hiç verilmesin.
export interface TermChoice {
  question: string;
  options: string[];
  /** Terminalde o an işaretli seçenek (0'dan). */
  selected: number;
  /** İsteğin kendisi: aynı kutuda ya da sorunun hemen altında yazan komut, dosya, açıklama. Ekranda görünmüyorsa (kutu
   *  ekrana sığmıyor) null: o zaman neye onay verildiği bilinemez. */
  context: string[] | null;
  /** Soru, seçenekler ve üstündeki satırlar. Aynı soru başka bir komut için de sorulabilir ("Do you want to proceed?"):
   *  ekrandaki istek değişti mi, bununla anlaşılır. */
  key: string;
}

const OPTION = /^(\s*)([❯›>])?(\s*)(\d{1,2})[.)]\s+(\S.*)$/;
const EDGE = /^[\s\u2500-\u257f]*$/;
const MAX_FOOT = 5;
/** Claude Code isteği düz bir çizgiyle (eskiden kutuyla) ayırır; kesik çizgi (╌) kutunun içindeki farkı sarar. */
const BOX_TOP = /[─━═]{6,}/;

function trimBlank(lines: string[]): string[] {
  const a = lines.filter((l, i) => !EDGE.test(l) || (i > 0 && !EDGE.test(lines[i - 1])));
  while (a.length && EDGE.test(a[a.length - 1])) a.pop();
  const pad = Math.min(...a.filter((l) => l.trim()).map((l) => /^\s*/.exec(l)![0].length), 99);
  return a.map((l) => l.slice(pad));
}

/** Kutu çizgilerini atar; satırın girintisi korunur. */
const bare = (line: string) => line.replace(/^\s*[│┃]/, " ").replace(/[│┃]\s*$/, "").replace(/\s+$/, "");

export function readTermChoice(screen: readonly string[]): TermChoice | null {
  const lines = screen.map(bare);
  let last = -1;
  for (let i = lines.length - 1; i >= 0; i--) if (OPTION.test(lines[i])) { last = i; break; }
  if (last < 0) return null;
  // Seçeneklerin altında yalnız kısa bir ipucu satırı olabilir; başka içerik varsa bu eski bir listedir.
  const options: string[] = [];
  let selected = -1;
  let first = -1;
  // Son seçenekten yukarı, "1." satırına kadar: arada yalnız seçenekler ve onların sarılan satırları olmalı.
  let want = Number(OPTION.exec(lines[last])![4]);
  if (want < 2 || want > 9) return null;
  let tail: string[] = [];
  for (let i = last; i >= 0; i--) {
    const m = OPTION.exec(lines[i]);
    if (!m) {
      if (EDGE.test(lines[i]) || !/^\s{3,}\S/.test(lines[i])) return null;
      tail.unshift(lines[i].trim());
      continue;
    }
    if (Number(m[4]) !== want) return null;
    if (/^(?:\[[ xX✓✔]?\]|[☐☑☒])/.test(m[5])) return null; // çoklu seçim: terminalde yanıtlanır
    options.unshift([m[5].trim(), ...tail].join(" "));
    tail = [];
    if (m[2]) {
      if (selected >= 0) return null;
      selected = want - 1;
    }
    if (want === 1) { first = i; break; }
    want--;
  }
  if (first < 0 || selected < 0) return null;
  let foot = last + 1;
  // Son seçeneğin sarılan satırları.
  const col = OPTION.exec(lines[last])!;
  const textCol = col[1].length + (col[2]?.length ?? 0) + col[3].length;
  while (foot < lines.length && lines[foot].trim() && !EDGE.test(lines[foot]) && /^\s*/.exec(lines[foot])![0].length > textCol + 1) {
    options[options.length - 1] += ` ${lines[foot].trim()}`;
    foot++;
  }
  if (lines.slice(foot).filter((l) => !EDGE.test(l)).length > MAX_FOOT) return null;
  let ask = -1;
  for (let i = first - 1; i >= Math.max(0, first - 24); i--) {
    if (/\?\s*$/.test(lines[i])) { ask = i; break; }
  }
  if (ask < 0) return null;
  const question = lines[ask].trim();
  let top = ask - 1;
  while (top >= 0 && !BOX_TOP.test(lines[top])) top--;
  const above = lines.slice(Math.max(0, top + 1), ask);
  // Soru ile seçenekler arasındaki satırlar da isteğin parçasıdır (Codex komutu orada yazar).
  const between = lines.slice(ask + 1, first);
  const below = between.some((l) => !EDGE.test(l));
  const context = top < 0 ? (below ? trimBlank(between) : null) : trimBlank([...above, ...(below ? ["", ...between] : [])]);
  // Kutusuz düzende (Codex) komut sorunun altında yazar; üstteki satırlarda dönen süre sayacı olabilir ve anahtarı sürekli
  // değiştirirdi. Komut altta yoksa üstteki satırlar yine hesaba katılır.
  const proof = top < 0 && below ? [] : above;
  return { question, options, selected, context, key: JSON.stringify([question, options, proof, between]) };
}
