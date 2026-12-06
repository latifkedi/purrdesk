// v0.4 P3: Tanışma Sihirbazı saf mantığı (DOM'suz; vitest düğüm ortamında sınanır).
// P5 (reddet/uyarı/otomatik ilk açılış akışı) için açık durum anahtarı ve yardımcıları burada dışa aktarılır.
import type { TanismaCategory, TanismaQuestion, TanismaState } from "../../lib/protocol.gen";

export type TanismaLang = "tr" | "en";
export type TanismaMode = "hizli" | "tam";
export type TanismaStatus = "baslamadi" | "devam_ediyor" | "tamamlandi" | "reddedildi";

/** P5 entegrasyon kancası: daemon `settings` / `localStorage` için ortak Tanışma durum anahtarı. */
export const TANISMA_STATUS_KEY = "tanisma_durum";
export const MAX_ANSWER_BYTES = 4096;
export const WARN_ANSWER_BYTES = 3200;

export function utf8ByteLength(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function clampIndex(index: number, length: number): number {
  if (length <= 0) return 0;
  if (!Number.isFinite(index) || index < 0) return 0;
  if (index >= length) return length - 1;
  return Math.floor(index);
}

/** Seçilen kipe göre görünür soru listesi: `hizli` = 6 Hızlı Başlangıç sorusu, `tam` = tüm 50 soru. */
export function visibleQuestions(questions: readonly TanismaQuestion[], mode: TanismaMode): TanismaQuestion[] {
  if (mode === "hizli") return questions.filter((q) => q.hizli);
  return [...questions];
}

export interface TanismaProgress {
  readonly current: number;
  readonly total: number;
  readonly answeredInView: number;
  readonly skippedInView: number;
  readonly answeredTotal: number;
  readonly totalAll: number;
  readonly e3Answered: number;
  readonly e4Answered: number;
  readonly pct: number;
}

export function computeProgress(
  allQuestions: readonly TanismaQuestion[],
  mode: TanismaMode,
  currentIndex: number,
  answers: Readonly<Record<string, string>>,
  skipped: readonly string[],
): TanismaProgress {
  const view = visibleQuestions(allQuestions, mode);
  const total = view.length;
  const idx = clampIndex(currentIndex, total);
  const skipSet = new Set(skipped);

  let answeredInView = 0;
  let skippedInView = 0;
  for (const q of view) {
    if ((answers[q.id] ?? "").trim()) answeredInView += 1;
    else if (skipSet.has(q.id)) skippedInView += 1;
  }

  let e3Answered = 0;
  let e4Answered = 0;
  for (const q of allQuestions) {
    if (!(answers[q.id] ?? "").trim()) continue;
    if (q.hassas_e4) e4Answered += 1;
    else e3Answered += 1;
  }

  const answeredTotal = e3Answered + e4Answered;
  const pct = total > 0 ? Math.round(((idx + 1) / total) * 100) : 100;
  return {
    current: total > 0 ? idx + 1 : 0,
    total,
    answeredInView,
    skippedInView,
    answeredTotal,
    totalAll: allQuestions.length,
    e3Answered,
    e4Answered,
    pct,
  };
}

export interface CategoryProgress {
  readonly category: TanismaCategory;
  readonly firstIndex: number;
  readonly total: number;
  readonly answered: number;
}

export function categoryProgressList(
  categories: readonly TanismaCategory[],
  questions: readonly TanismaQuestion[],
  answers: Readonly<Record<string, string>>,
): CategoryProgress[] {
  return categories.map((category) => {
    let firstIndex = -1;
    let total = 0;
    let answered = 0;
    questions.forEach((q, idx) => {
      if (q.kategori !== category.id) return;
      if (firstIndex === -1) firstIndex = idx;
      total += 1;
      if ((answers[q.id] ?? "").trim()) answered += 1;
    });
    return { category, firstIndex: Math.max(0, firstIndex), total, answered };
  });
}

/** Çoklu seçim yanıtı (`" · "` ayraçlı metin) ayrıştırma ve açma/kapama. */
const MULTI_SEP = " · ";

export function parseMultiAnswer(raw: string, options: readonly string[]): { selected: string[]; custom: string } {
  const parts = raw
    .split(MULTI_SEP)
    .map((s) => s.trim())
    .filter(Boolean);
  const optSet = new Set(options);
  const selected = parts.filter((p) => optSet.has(p));
  const customParts = parts.filter((p) => !optSet.has(p));
  return { selected, custom: customParts.join(MULTI_SEP) };
}

export function formatMultiAnswer(selected: readonly string[], custom: string): string {
  const items = [...selected.map((s) => s.trim()).filter(Boolean)];
  const extra = custom.trim();
  if (extra) items.push(extra);
  return items.join(MULTI_SEP);
}

export function toggleMultiOption(raw: string, option: string, options: readonly string[]): string {
  const { selected, custom } = parseMultiAnswer(raw, options);
  const has = selected.includes(option);
  const next = has ? selected.filter((x) => x !== option) : [...selected, option];
  // Seçenek sırasını koru (deterministik çıktı).
  const ordered = options.filter((o) => next.includes(o));
  return formatMultiAnswer(ordered, custom);
}

/** Kipten kipe geçerken aktif soruyu koruyacak güvenli indeks hesabı. */
export function mapIndexOnModeSwitch(
  allQuestions: readonly TanismaQuestion[],
  fromMode: TanismaMode,
  toMode: TanismaMode,
  currentIndex: number,
): number {
  const fromList = visibleQuestions(allQuestions, fromMode);
  const toList = visibleQuestions(allQuestions, toMode);
  const currentQ = fromList[clampIndex(currentIndex, fromList.length)];
  if (!currentQ || toList.length === 0) return 0;
  const found = toList.findIndex((q) => q.id === currentQ.id);
  return found >= 0 ? found : 0;
}

/** P5 uyumlu durum çözümleme (daemon durumu veya settings bayrağı). */
export function parseTanismaStatus(raw: unknown): TanismaStatus {
  if (raw === "devam_ediyor" || raw === "tamamlandi" || raw === "reddedildi") return raw;
  return "baslamadi";
}

export function isTanismaResumable(state: Pick<TanismaState, "status" | "answered_count"> | null | undefined): boolean {
  if (!state) return false;
  return state.status === "devam_ediyor" || (state.status === "baslamadi" && (state.answered_count ?? 0) > 0);
}
