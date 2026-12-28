// Birleşik (unified) diff metnini satırlara ayırır. Saf işlev; HTML üretmez, satırlar düz metin düğümü olarak basılır.
export type DiffKind = "hunk" | "ctx" | "add" | "del" | "note";
export interface DiffRow { kind: DiffKind; oldNo: number | null; newNo: number | null; text: string }

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
/** Tek satırda gösterilen en çok karakter (küçültülmüş tek satırlık dosya arayüzü dondurmasın). */
export const MAX_LINE = 2000;
// Görünmez denetim ve yön karakterleri (kodu olduğundan farklı gösterebilir) açıkça yazılır; sekme korunur.
// eslint-disable-next-line no-control-regex
const HIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u061c\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g;

/** `cr`: değişen satırların yalnız bir kısmı CRLF ise satır sonu farkı görünür olsun diye "␍" yazılır. */
export function shown(raw: string, cr = false): string {
  const crlf = raw.endsWith("\r");
  const s = crlf ? raw.slice(0, -1) + (cr ? "␍" : "") : raw;
  const cut = s.length > MAX_LINE ? `${s.slice(0, MAX_LINE)}…` : s;
  return cut.replace(HIDDEN, (c) => `⟨U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}⟩`);
}

/** Satır türü başlıktaki sayılardan izlenir: içeriği "--" ile başlayan silinmiş satır dosya başlığı sanılmaz. */
export function parseDiff(text: string): DiffRow[] {
  const rows: DiffRow[] = [];
  const header: DiffRow[] = [];
  let oldNo = 0, newNo = 0, oldLeft = 0, newLeft = 0, seen = false;
  const lines = text.split("\n");
  if (lines[lines.length - 1] === "") lines.pop();
  const changed = lines.filter((l) => /^[+-]/.test(l) && !/^(\+\+\+|---) /.test(l));
  const mixed = changed.some((l) => l.endsWith("\r")) && changed.some((l) => !l.endsWith("\r"));
  for (const line of lines) {
    const inside = oldLeft > 0 || newLeft > 0;
    const h = inside ? null : HUNK.exec(line);
    if (h) {
      seen = true;
      oldNo = Number(h[1]); oldLeft = h[2] === undefined ? 1 : Number(h[2]);
      newNo = Number(h[3]); newLeft = h[4] === undefined ? 1 : Number(h[4]);
      rows.push({ kind: "hunk", oldNo: null, newNo: null, text: shown(line) });
    } else if (line.startsWith("\\")) {
      rows.push({ kind: "note", oldNo: null, newNo: null, text: shown(line.slice(1).trim()) });
    } else if (inside && line.startsWith("+")) {
      rows.push({ kind: "add", oldNo: null, newNo: newNo++, text: shown(line.slice(1), mixed) });
      newLeft--;
    } else if (inside && line.startsWith("-")) {
      rows.push({ kind: "del", oldNo: oldNo++, newNo: null, text: shown(line.slice(1), mixed) });
      oldLeft--;
    } else if (inside) {
      rows.push({ kind: "ctx", oldNo: oldNo++, newNo: newNo++, text: shown(line.slice(1)) });
      oldLeft--; newLeft--;
    } else if (!seen) {
      header.push({ kind: "note", oldNo: null, newNo: null, text: shown(line) });
    }
  }
  if (seen) return rows;
  // Parça yok (yalnız kip değişti, boş dosya, bağlantı): teknik "diff --git" ve "index" satırları dışındaki başlık gösterilir.
  return header.filter((r) => r.text && !/^(diff --git|index |--- |\+\+\+ )/.test(r.text));
}
