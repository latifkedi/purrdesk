// Notlar (P21): saf yardımcılar. Metin hiçbir yerde HTML olarak işlenmez; linkler parçalara ayrılır,
// yalnız güvenli http(s) adresleri tıklanabilir (açma `openExternalUrl` → kabuğun open_url komutu).
import type { Note, NoteStatus } from "./protocol.gen";
export { NOTE_STATUSES } from "./protocol.gen";
import { isSafeHttpUrl } from "./daemon";

export const MAX_NOTE_BYTES = 16 * 1024; // daemon notes.MAX_TEXT_BYTES ile aynı
export type NoteFilter = "acik" | "tumu";

export const NOTE_STATUS_LABEL: Record<NoteStatus, string> = {
  acik: "Açık", isleniyor: "İşleniyor", bitti: "Bitti", arsiv: "Arşiv",
};

export type NotePart = { kind: "text"; value: string } | { kind: "link"; value: string; href: string | null };

const URL_RE = /https?:\/\/[^\s<>"']+/gi;
const TRAILING = /[.,;:!?)\]}»”’]+$/u;

/** Metni düz metin ve link parçalarına ayırır. Güvensiz adresin `href`'i null (tıklanamaz, düz yazılır). */
export function splitLinks(text: string): NotePart[] {
  const parts: NotePart[] = [];
  let last = 0;
  for (const m of text.matchAll(URL_RE)) {
    const raw = m[0];
    const tail = raw.match(TRAILING)?.[0] ?? "";
    const url = tail ? raw.slice(0, raw.length - tail.length) : raw;
    const start = m.index;
    if (start > last) parts.push({ kind: "text", value: text.slice(last, start) });
    parts.push({ kind: "link", value: url, href: isSafeHttpUrl(url) ? url : null });
    last = start + url.length;
  }
  if (last < text.length) parts.push({ kind: "text", value: text.slice(last) });
  return parts;
}

/** Açık: açık + işleniyor. Tümü: hepsi. En yeni üstte. */
export function visibleNotes(notes: readonly Note[], filter: NoteFilter, hidden: ReadonlySet<number> = new Set()): Note[] {
  return notes
    .filter((n) => !hidden.has(n.id) && (filter === "tumu" || n.status === "acik" || n.status === "isleniyor"))
    .sort((a, b) => b.created_at - a.created_at || b.id - a.id);
}

/** Gönderilmeden önce: medya yoksa boş/yalnız boşluk reddedilir; 16 KiB üstü (UTF-8 bayt) her zaman reddedilir. */
export function draftError(text: string, mediaCount = 0): string | null {
  if (!text.trim() && mediaCount === 0) return "Not boş olamaz";
  if (new TextEncoder().encode(text.replace(/\r\n?/g, "\n").trim()).length > MAX_NOTE_BYTES) {
    return `Not çok uzun (en çok ${MAX_NOTE_BYTES / 1024} KiB)`;
  }
  return null;
}

export function upsertNote(list: readonly Note[], note: Note): Note[] {
  return list.some((n) => n.id === note.id) ? list.map((n) => (n.id === note.id ? note : n)) : [note, ...list];
}
