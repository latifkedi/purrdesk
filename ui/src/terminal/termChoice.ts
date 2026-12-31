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
  /** Ekranda sorunun üstünde görünen her şey, boşluksuz: gösterilecek fark gerçekten bu mu, bununla sınanır. */
  seen: string;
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

const squeeze = (s: string) => s.replace(/[\s\u2500-\u257f]+/g, "");
const ROW_CHARS = 24; // satırın başı yeter: uzun satırı terminal böler, araya satır numarası girer
const TAIL_ROWS = 5;

/** Dökümden bilinen değişiklik terminalde sorulanla aynı mı? Döküm bir adım geriden gelebilir ve aynı dosya art arda
 *  değiştirilebilir. İstek ekrana sığıyorsa değişen her satır, sığmıyorsa son satırlar ekranda aranır; bulunmazsa fark gösterilmez. */
export function sameEdit(choice: TermChoice, path: string, changed: readonly string[]): boolean {
  const name = squeeze(path.split(/[\\/]/).pop() ?? path);
  if (!name || !squeeze(choice.question + (choice.context ?? []).join("")).includes(name)) return false;
  const rows = changed.map((r) => squeeze(r).slice(0, ROW_CHARS)).filter(Boolean);
  const need = choice.context ? rows : rows.slice(-TAIL_ROWS);
  return need.length > 0 && need.every((r) => choice.seen.includes(r));
}

/** Claude Code'un numarasız seçim kutusunun alt satırı (klasöre güven, izinleri atlama uyarısı…). */
const CONFIRM = /\b(?:enter|return) to (?:confirm|select|submit|continue)\b/i;
const PLAIN = /^(\s*)([❯›>])?(\s*)(\S.*)$/;

/** Açık bir pencerenin alt satırı ("esc to cancel"…). "esc to interrupt" çalışan turdur, pencere değildir. */
const CLOSES = /\besc to (?:cancel|close|exit|go back|clear|dismiss)\b/i;

/** Terminalde ajanın kendi penceresi açık mı (soru, model seçimi, ayarlar)? O sırada yazılan istem ve Enter o pencereye
 *  giderdi. Yalnız ekranın en altındaki ipucu satırına bakılır: konuşmada geçen aynı sözler pencere sayılmaz. */
export function dialogOnScreen(screen: readonly string[]): boolean {
  return screen.map(bare).filter((l) => !EDGE.test(l)).slice(-1).some((l) => CONFIRM.test(l) || CLOSES.test(l));
}

/** Ekranda yanıt bekleyen bir seçim kutusu var mı? Sorusu ya da seçenekleri okunamasa da olur. */
export function asksOnScreen(screen: readonly string[]): boolean {
  return dialogOnScreen(screen) || screen.slice(-14).some((l) => /^[\s│┃]*[❯›>]\s*\d{1,2}[.)]\s/.test(l));
}

/** Numarasız seçenekler: "enter to confirm" satırının hemen üstünde, metni aynı sütunda başlayan ve biri işaretli satırlar. */
function readPlain(lines: string[]): TermChoice | null {
  let foot = lines.length - 1;
  while (foot >= 0 && !CONFIRM.test(lines[foot])) foot--;
  // Altında başka içerik varsa kutu kapanmış, yazısı ekranda kalmıştır.
  if (foot < 0 || lines.slice(foot + 1).some((l) => !EDGE.test(l))) return null;
  let end = foot - 1;
  while (end >= 0 && EDGE.test(lines[end])) end--;
  let start = end;
  while (start > 0 && !EDGE.test(lines[start - 1])) start--;
  if (end < 0) return null;
  const rows = lines.slice(start, end + 1).map((l) => PLAIN.exec(l)!);
  const at = rows.findIndex((m) => m[2]);
  if (at < 0) return null;
  const colOf = (m: RegExpExecArray) => m[1].length + (m[2]?.length ?? 0) + m[3].length;
  const col = colOf(rows[at]);
  const options: string[] = [];
  let selected = -1;
  for (const m of rows) {
    if (/^(?:\[[ xX✓✔]?\]|[☐☑☒])/.test(m[4])) return null;
    if (colOf(m) > col && options.length && !m[2]) { options[options.length - 1] += ` ${m[4].trim()}`; continue; }
    if (colOf(m) !== col || (m[2] && selected >= 0)) return null;
    if (m[2]) selected = options.length;
    options.push(m[4].trim());
  }
  if (options.length < 2 || options.length > 9) return null;
  return finish(lines, start, options, selected);
}

export function readTermChoice(screen: readonly string[]): TermChoice | null {
  const lines = screen.map(bare);
  return readNumbered(lines) ?? readPlain(lines);
}

function readNumbered(lines: string[]): TermChoice | null {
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
  return finish(lines, first, options, selected);
}

/** Seçeneklerin üstündeki soruyu ve isteğin kendisini bulur. */
function finish(lines: string[], first: number, options: string[], selected: number): TermChoice | null {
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
  return { question, options, selected, context, seen: squeeze(above.join("")), key: JSON.stringify([question, options, proof, between]) };
}
