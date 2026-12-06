// W1-C + v0.3: Fikirler paneli durumu.
// Yerel kayıtlar SQLite'ta, vault fikirleri salt-okunur ve canlı (`ideas.changed` + yedek yoklama) olarak tek listede gelir.
import { create } from "zustand";
import { client } from "../app/connection";
import { TR } from "../metin/tr";
import type { Idea, IdeaCandidate, IdeaList } from "./protocol.gen";

export type IdeaStatus = Idea["status"];
export type IdeaSource = Idea["source"];
export type IdeaSourceFilter = "hepsi" | "yerel" | "vault_inbox" | "vault_not";

export const IDEA_STATUS_LABEL: Record<IdeaStatus, string> = TR.fikir.durumEtiket;
export const IDEA_SOURCE_LABEL: Record<IdeaSource, string> = TR.fikir.kaynakEtiket;
export const IDEA_STATUSES = Object.keys(IDEA_STATUS_LABEL) as IdeaStatus[];
export const IDEA_POLL_MS = 10_000;
export const IDEAS_CHANGED_EVENT = "masa:ideas.changed";

const LOCAL_SOURCES = new Set<IdeaSource>(["masa", "ajan", "ice_aktarim"]);

export function ideaKey(idea: Pick<Idea, "id" | "key" | "title" | "source">): string {
  if (idea.key) return idea.key;
  return idea.id > 0 ? `local:${idea.id}` : `${idea.source}:${idea.title}`;
}

export function ideaSources(idea: Pick<Idea, "source" | "sources">): IdeaSource[] {
  const list = idea.sources && idea.sources.length > 0 ? idea.sources : [idea.source];
  const seen = new Set<IdeaSource>();
  const out: IdeaSource[] = [];
  for (const s of list) {
    if (!seen.has(s)) {
      seen.add(s);
      out.push(s);
    }
  }
  return out;
}

export function isVaultOnlyIdea(idea: Pick<Idea, "id" | "readonly">): boolean {
  return Boolean(idea.readonly) || idea.id <= 0;
}

const SUMMARY_MAX_CHARS = 180;

function collapseSpaces(s: string): string {
  return s.replace(/\s+/g, " ").trim();
}

/** En fazla 2 cümle ve `SUMMARY_MAX_CHARS` karakterlik tek satır/kısa özet üretir. */
function clipSentences(text: string): { clipped: string; truncated: boolean } {
  const clean = collapseSpaces(text);
  if (!clean) return { clipped: "", truncated: false };
  const parts = clean.match(/[^.!?]+(?:[.!?]+|$)/g) ?? [clean];
  const two = parts.slice(0, 2).join("").trim();
  const hasMoreSentences = parts.length > 2;
  if (two.length <= SUMMARY_MAX_CHARS) {
    return { clipped: hasMoreSentences ? `${two}…` : two, truncated: hasMoreSentences };
  }
  const slice = two.slice(0, SUMMARY_MAX_CHARS);
  const cut = slice.lastIndexOf(" ");
  const head = (cut >= 80 ? slice.slice(0, cut) : slice).trimEnd();
  return { clipped: `${head}…`, truncated: true };
}

export interface IdeaDisplaySummary {
  /** Liste görünümünde gösterilecek kısa özet (boşsa gövde satırı çizilmez). */
  summary: string;
  /** Açılınca gösterilecek tam gövde metni. */
  fullNote: string;
  /** Başlık ve gövde aynı/tekrarlı mı? */
  redundant: boolean;
  /** Kullanıcı tıklayarak tam metni açabilsin mi? */
  expandable: boolean;
}

/**
 * Fikir / Gelen kutusu öğesi için tekrar içermeyen liste özeti ve detay metni üretir:
 * - Başlık ve gövde aynıysa gövde tekrar gösterilmez (`summary: ""`, `redundant: true`).
 * - Başlık gövdenin kırpılmış ön ekiyse (`...`/`…`), tekrar eden ön ek atılıp kalan özetlenir; tam metin detayda açılır.
 * - Uzun gövdeler en fazla 2 cümle / 180 karakterle kısaltılır; tam metin açılınca görünür.
 */
export function summarizeIdea(title: string, note: string): IdeaDisplaySummary {
  const normTitle = collapseSpaces(title);
  const rawNote = note.trim();
  const normNote = collapseSpaces(rawNote);
  if (!normNote) {
    return { summary: "", fullNote: "", redundant: true, expandable: false };
  }
  if (foldTr(normNote) === foldTr(normTitle)) {
    return { summary: "", fullNote: "", redundant: true, expandable: false };
  }
  const hasEllipsis = /(?:\.{3}|…)$/.test(normTitle);
  const titleStem = hasEllipsis ? normTitle.replace(/(?:\.{3}|…)+$/, "").trimEnd() : normTitle;
  const foldNote = foldTr(normNote);
  const foldStem = foldTr(titleStem);

  if (foldStem.length >= 12 && foldNote.startsWith(foldStem)) {
    const rest = normNote.slice(titleStem.length).replace(/^[\s:·\-–—,;.]+/, "").trim();
    if (!rest) {
      return { summary: "", fullNote: hasEllipsis ? rawNote : "", redundant: true, expandable: hasEllipsis };
    }
    const { clipped } = clipSentences(rest);
    const summary = hasEllipsis ? `…${clipped}` : clipped;
    return { summary, fullNote: rawNote, redundant: false, expandable: true };
  }

  const { clipped, truncated } = clipSentences(normNote);
  const hasMultiline = rawNote.includes("\n");
  return {
    summary: clipped,
    fullNote: rawNote,
    redundant: false,
    expandable: truncated || hasMultiline || normNote.length > clipped.length,
  };
}

/** Türkçe büyük/küçük harf ve aksan duyarsız arama katlaması (İ/I/ı/i, ç/ğ/ö/ş/ü). */
export function foldTr(text: string): string {
  return text
    .normalize("NFKC")
    .replace(/İ/g, "i")
    .replace(/I/g, "ı")
    .toLowerCase()
    .replace(/\u0307/g, "")
    .replace(/ı/g, "i")
    .replace(/ç/g, "c")
    .replace(/ğ/g, "g")
    .replace(/ö/g, "o")
    .replace(/ş/g, "s")
    .replace(/ü/g, "u");
}

export interface IdeaFilter {
  status: IdeaStatus | "hepsi";
  source: IdeaSourceFilter;
  category: string;
  query: string;
}

export function filterIdeas(ideas: readonly Idea[], f: IdeaFilter): Idea[] {
  const q = foldTr(f.query.trim());
  return ideas.filter((idea) => {
    if (f.status !== "hepsi" && idea.status !== f.status) return false;
    if (f.source !== "hepsi") {
      const srcs = ideaSources(idea);
      if (f.source === "yerel") {
        if (!srcs.some((s) => LOCAL_SOURCES.has(s))) return false;
      } else if (!srcs.includes(f.source)) {
        return false;
      }
    }
    if (f.category && (idea.category ?? "") !== f.category) return false;
    if (q) {
      const hay = foldTr(`${idea.title}\n${idea.note}\n${idea.category ?? ""}\n${idea.file ?? ""}`);
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export function distinctCategories(ideas: readonly Idea[]): string[] {
  const set = new Set<string>();
  for (const i of ideas) {
    if (i.category) set.add(i.category);
  }
  return [...set].sort((a, b) => a.localeCompare(b, "tr-TR"));
}

interface IdeasState {
  ideas: Idea[];
  loaded: boolean;
  error: string;
  load(): Promise<void>;
  applyChanged(payload: unknown): void;
  add(title: string, note: string, status: IdeaStatus): Promise<void>;
  setStatus(id: number, status: IdeaStatus): Promise<void>;
  remove(id: number): Promise<void>;
  adopt(idea: Idea): Promise<void>;
  candidates(): Promise<IdeaCandidate[]>;
  importPicked(items: IdeaCandidate[]): Promise<void>;
}

const message = (e: unknown) => (e instanceof Error ? e.message : TR.fikir.hataBilinmeyen);

export const useIdeas = create<IdeasState>((set, get) => ({
  ideas: [], loaded: false, error: "",
  load: async () => {
    try {
      const r: unknown = await client.request("idea.list", {});
      const list = (r as { ideas?: unknown } | null)?.ideas;
      // eski/sahte daemon beklenmeyen yanıt verirse görünüm çökmesin: önceki liste kalır, hata görünür
      if (!Array.isArray(list)) throw new Error(TR.fikir.hataBicim);
      set({ ideas: list as Idea[], loaded: true, error: "" });
    } catch (e) {
      set({ loaded: true, error: message(e) }); // daemon kapalı/eski: önceki liste kalır, hata görünür
    }
  },
  applyChanged: (payload) => {
    const list = (payload as Partial<IdeaList> | null)?.ideas;
    if (!Array.isArray(list)) return;
    set({ ideas: list, loaded: true, error: "" });
  },
  add: async (title, note, status) => {
    await client.request("idea.add", { title, note, status });
    await get().load();
  },
  setStatus: async (id, status) => {
    const idea = await client.request("idea.update", { id, status });
    set((s) => ({
      ideas: s.ideas.map((i) => (i.id === id ? { ...i, ...idea, file: i.file || idea.file, category: i.category || idea.category, sources: i.sources?.length ? i.sources : idea.sources } : i)),
    }));
  },
  remove: async (id) => {
    try {
      await client.request("idea.delete", { id });
    } catch (e) {
      if ((e as { code?: string }).code !== "not_found") throw e;
    }
    await get().load();
  },
  adopt: async (idea) => {
    const origin = ideaKey(idea).slice(0, 80);
    const r = await client.request("idea.import", {
      items: [{ origin, title: idea.title, note: idea.note }],
    });
    if (Array.isArray(r?.ideas)) {
      set({ ideas: r.ideas, loaded: true, error: "" });
    } else {
      await get().load();
    }
  },
  candidates: async () => (await client.request("idea.candidates", {})).candidates,
  importPicked: async (items) => {
    if (items.length === 0) return;
    const r = await client.request("idea.import", {
      items: items.slice(0, 50).map((c) => ({ origin: c.origin, title: c.title, note: c.note })),
    });
    set({ ideas: r.ideas, loaded: true, error: "" });
  },
}));

if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener(IDEAS_CHANGED_EVENT, (ev) => {
    useIdeas.getState().applyChanged((ev as CustomEvent).detail);
  });
}

/** Panoya kopyalanacak Markdown dışa aktarma (vault'a yazılmaz; kullanıcı dilediği yere yapıştırır). */
export function ideasToMarkdown(ideas: readonly Idea[]): string {
  const day = (ms: number) => new Date(ms).toISOString().slice(0, 10);
  const one = (s: string) => s.replace(/\s+/g, " ").trim();
  const lines = ["# Proje fikirleri", ""];
  for (const st of IDEA_STATUSES) {
    const rows = ideas.filter((i) => i.status === st);
    if (rows.length === 0) continue;
    lines.push(`## ${IDEA_STATUS_LABEL[st]}`, "");
    for (const i of rows) lines.push(`- ${day(i.created_at)} · ${one(i.title)}${i.note ? ` · ${one(i.note)}` : ""}`);
    lines.push("");
  }
  return lines.join("\n").trimEnd() + "\n";
}
