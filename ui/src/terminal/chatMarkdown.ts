// Sohbet görünümü için küçük, güvenli Markdown okuyucu: başlık, iç içe madde ve sıra listesi, görev kutusu, tablo, alıntı,
// ayraç, paragraf; satır içinde `kod`, **kalın**, *eğik*, ~~üstü çizili~~ ve http(s) bağlantı. HTML hiçbir zaman
// yorumlanmaz: çıktı yalnız düz metin parçalarıdır, React bunları kaçışlar.
export type Inline =
  | { kind: "text" | "code" | "bold" | "em" | "strike"; value: string }
  | { kind: "link"; value: string; href: string };
export type Align = "left" | "right" | "center" | null;
export type Block =
  | { kind: "h"; level: number; text: string }
  /** sub: maddenin sırası → altındaki iç listeler. */
  | { kind: "ul"; items: string[]; sub?: Record<number, Block[]> }
  | { kind: "ol"; items: string[]; start: number; sub?: Record<number, Block[]> }
  | { kind: "quote"; text: string }
  | { kind: "table"; head: string[]; align: Align[]; rows: string[][] }
  | { kind: "hr" }
  | { kind: "p"; text: string };
type ListBlock = Extract<Block, { kind: "ul" | "ol" }>;

const BULLET = /^(\s*)[-*+•]\s+(.*)$/;
const ORDERED = /^(\s*)(\d{1,3})[.)]\s+(.*)$/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const QUOTE = /^\s{0,3}>\s?(.*)$/;
const RULE = /^\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/;

/** Tablo satırını hücrelere ayırır; `kod` içindeki ve kaçışlı "|" hücre ayırmaz. */
function cells(line: string): string[] {
  const out: string[] = [];
  let cur = "";
  let code = false;
  const s = line.trim().replace(/^\|/, "");
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
    if (c === "`") code = !code;
    if (c === "|" && !code) { out.push(cur.trim()); cur = ""; continue; }
    cur += c;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

/** Metni blok listesine ayırır (kod çitleri önceden ayrılmış olmalı). */
export function parseBlocks(text: string): Block[] {
  const out: Block[] = [];
  let para: string[] = [];
  let stack: { indent: number; list: ListBlock }[] = [];
  let gap = false; // son liste maddesinden sonra boş satır geçti
  const flush = () => {
    if (para.length) out.push({ kind: "p", text: para.join("\n").trim() });
    para = [];
  };
  const block = (b: Block) => { flush(); stack = []; out.push(b); };
  const addItem = (indent: number, kind: "ul" | "ol", value: string, start: number) => {
    flush();
    gap = false;
    while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
    let top = stack[stack.length - 1];
    if (top && indent < top.indent + 2 && top.list.kind === kind) { top.list.items.push(value); return; }
    const list: ListBlock = kind === "ul" ? { kind, items: [value] } : { kind, items: [value], start };
    const nested = top !== undefined && indent >= top.indent + 2;
    if (top && !nested) { stack.pop(); top = stack[stack.length - 1]; }
    if (top) {
      const at = top.list.items.length - 1;
      top.list.sub ??= {};
      (top.list.sub[at] ??= []).push(list);
    } else out.push(list);
    stack.push({ indent, list });
  };
  const lines = text.replace(/\r\n?/g, "\n").split("\n").map((l) => l.replace(/\s+$/, "").replace(/\t/g, "    "));
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) { flush(); gap = stack.length > 0; continue; }
    const h = HEADING.exec(line);
    if (h) { block({ kind: "h", level: h[1].length, text: h[2] }); continue; }
    if (RULE.test(line)) { block({ kind: "hr" }); continue; }
    if (line.includes("|") && !para.length && TABLE_RULE.test(lines[i + 1] ?? "") && (lines[i + 1] ?? "").includes("-")) {
      const head = cells(line);
      const rule = cells(lines[i + 1]);
      if (head.length > 1 && rule.length === head.length) {
        const align = rule.map((c): Align => (c.endsWith(":") ? (c.startsWith(":") ? "center" : "right") : c.startsWith(":") ? "left" : null));
        const rows: string[][] = [];
        for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
          const r = cells(lines[i]);
          rows.push(head.map((_, n) => r[n] ?? ""));
        }
        i--;
        block({ kind: "table", head, align, rows });
        continue;
      }
    }
    const b = BULLET.exec(line);
    if (b && (stack.length > 0 || b[1].length < 4)) { addItem(b[1].length, "ul", b[2], 1); continue; }
    const o = ORDERED.exec(line);
    if (o && (stack.length > 0 || o[1].length < 4)) { addItem(o[1].length, "ol", o[3], Number(o[2]) || 1); continue; }
    const q = QUOTE.exec(line);
    if (q) {
      flush();
      stack = [];
      const last = out[out.length - 1];
      if (last?.kind === "quote") last.text += `\n${q[1]}`; else out.push({ kind: "quote", text: q[1] });
      continue;
    }
    // Liste maddesinin girintili devam satırı son maddeye eklenir; araya boş satır girdiyse yeni satırdan sürer.
    const top = stack[stack.length - 1];
    if (!para.length && top && /^\s{2,}\S/.test(line)) {
      top.list.items[top.list.items.length - 1] += `${gap ? "\n" : " "}${line.trim()}`;
      gap = false;
      continue;
    }
    stack = [];
    para.push(line);
  }
  flush();
  return out;
}

const INLINE = new RegExp([
  "`([^`\\n]+)`",                                                                // 1 kod
  "(?<![\\p{L}\\p{N}_/*])\\*\\*(?!\\s)([^\\n]+?)(?<!\\s)\\*\\*(?!\\*)",              // 2 kalın
  "~~(?!\\s)([^~\\n]+?)(?<!\\s)~~",                                              // 3 üstü çizili
  "(?<![\\p{L}\\p{N}_*/\\\\])\\*(?![\\s*])([^*\\n]+?)(?<!\\s)\\*(?![\\p{L}\\p{N}_*/])", // 4 *eğik*
  "(?<![\\p{L}\\p{N}_/\\\\.])_(?![\\s_])([^_\\n]+?)(?<!\\s)_(?![\\p{L}\\p{N}_/])",     // 5 _eğik_
  "\\[([^\\]\\n]+)\\]\\((https?:\\/\\/[^\\s)]+)\\)",                                  // 6,7 [ad](adres)
  "(https?:\\/\\/[^\\s<>\"'`)\\]]+)",                                                // 8 yalın adres
].join("|"), "gu");

/** Satır içi parçalar; eşleşmeyen işaretler düz metin kalır. Kalın, eğik ve üstü çizili metin yeniden okunmalıdır. */
export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  const re = new RegExp(INLINE.source, INLINE.flags);
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    let end = m.index + m[0].length;
    let part: Inline;
    if (m[1] !== undefined) part = { kind: "code", value: m[1] };
    else if (m[2] !== undefined) part = { kind: "bold", value: m[2] };
    else if (m[3] !== undefined) part = { kind: "strike", value: m[3] };
    else if (m[4] !== undefined || m[5] !== undefined) part = { kind: "em", value: m[4] ?? m[5] };
    else if (m[6] !== undefined) part = { kind: "link", value: m[6], href: m[7] };
    else {
      // Cümle sonundaki noktalama ve kalın işareti adrese dahil değildir.
      const href = m[8].replace(/[.,;:!?*_]+$/, "");
      end = m.index + href.length;
      re.lastIndex = end;
      part = { kind: "link", value: href, href };
    }
    if (m.index > last) out.push({ kind: "text", value: text.slice(last, m.index) });
    out.push(part);
    last = end;
  }
  if (last < text.length) out.push({ kind: "text", value: text.slice(last) });
  return out;
}

/** "[ ] iş" / "[x] iş" maddesi: kutunun hâli ve metni; görev maddesi değilse null. */
export function taskItem(text: string): { done: boolean; text: string } | null {
  const m = /^\[([ xX])\]\s+(.*)$/s.exec(text);
  return m ? { done: m[1] !== " ", text: m[2] } : null;
}
