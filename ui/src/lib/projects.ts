// Proje aktif/pasif sınıflaması. GEÇİCİ KURAL: daemon'da bu alan yok (plan: son 14 günde iz varsa aktif).
// Daemon alanı gelince yalnız `classifyProject` içi değişir; çağıranlar aynı kalır.
import { OLD_TASK_MS } from "./format";
import type { Project, WorkerLine } from "./protocol.gen";

export type Pin = "otomatik" | "aktif" | "pasif";
export type Bucket = "aktif" | "pasif";
export const PINS_KEY = "project_pins";
export const ACTIVE_DAYS = 14;
export const RECENT_PROJECT_LIMIT = 5;
export const SHOW_ALL_PROJECTS_KEY = "masa_show_all_projects";
const DAY = 86_400_000;
const SHORT_MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"] as const;

export function readShowAllProjects(): boolean {
  try {
    if (typeof localStorage === "undefined") return false;
    return localStorage.getItem(SHOW_ALL_PROJECTS_KEY) === "1";
  } catch {
    return false;
  }
}

export function writeShowAllProjects(showAll: boolean): void {
  try {
    if (typeof localStorage === "undefined") return;
    localStorage.setItem(SHOW_ALL_PROJECTS_KEY, showAll ? "1" : "0");
  } catch {
    /* localStorage erişilemezse sessizce geç */
  }
}

export function readPins(settings: Record<string, unknown>): Record<string, Pin> {
  const raw = settings[PINS_KEY];
  const out: Record<string, Pin> = {};
  if (raw && typeof raw === "object") {
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) if (v === "aktif" || v === "pasif") out[k] = v;
  }
  return out;
}

export function withPin(pins: Record<string, Pin>, id: string, pin: Pin): Record<string, Pin> {
  const next = { ...pins };
  if (pin === "otomatik") delete next[id];
  else next[id] = pin;
  return next;
}

export function classifyProject(p: Project, pin: Pin | undefined, now: number): Bucket {
  if (pin === "aktif" || pin === "pasif") return pin;
  const status = (p.status ?? "").toLocaleLowerCase("tr");
  if (status.includes("fikir") || status.includes("pasif")) return "pasif";
  if (hasLiveWorker(p, now)) return "aktif";
  const t = safeDateMs(p.updated);
  if (Number.isFinite(t)) return now - t <= ACTIVE_DAYS * DAY ? "aktif" : "pasif";
  return status === "aktif" ? "aktif" : "pasif";
}

const STALE_MS = 2 * 3_600_000;
const STAMP = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/;
const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Yerel saatle `y-m-g [s:d]`; taşan değer (ay 13, 31 Şubat) geçersizdir. */
function localMs(y: number, mo: number, d: number, h = 0, mi = 0): number {
  const dt = new Date(y, mo - 1, d, h, mi);
  const ok = dt.getFullYear() === y && dt.getMonth() === mo - 1 && dt.getDate() === d && dt.getHours() === h && dt.getMinutes() === mi;
  return ok ? dt.getTime() : Number.NaN;
}

/** Çalışan satırı bayat mı: daemon bayat dediyse ya da damga 2 saati aştıysa; damgası bozuksa canlı sayılmaz. Saatsiz satır daemon kararında kalır. */
export function workerStale(w: WorkerLine, now: number): boolean {
  if (w.stale) return true;
  const m = STAMP.exec(w.text);
  if (!m) return false;
  const t = localMs(+m[1], +m[2], +m[3], +m[4], +m[5]);
  return Number.isNaN(t) || now - t > STALE_MS;
}

export function hasLiveWorker(p: Project, now: number = Date.now()): boolean {
  return p.workers.some((w) => !workerStale(w, now));
}

export function hasStaleWorker(p: Project, now: number = Date.now()): boolean {
  return p.workers.some((w) => workerStale(w, now));
}

/** `YYYY-AA-GG` yerel gece yarısı; diğer biçimler Date.parse; geçersizse -Infinity. */
export function safeDateMs(updated: string | null | undefined): number {
  if (!updated) return Number.NEGATIVE_INFINITY;
  const m = DATE_ONLY.exec(updated);
  const t = m ? localMs(+m[1], +m[2], +m[3]) : Date.parse(updated);
  return Number.isNaN(t) ? Number.NEGATIVE_INFINITY : t;
}

/** Terminal açma engeli: klasörü olmayan projede başlatılamaz. */
export function launchBlockReason(p: Project): string | null {
  return p.folder ? null : "Projenin klasörü tanımlı değil";
}

/** Etkinler önce (canlı çalışanlar en üstte), sonra son güncellenen, eşitlikte ad. */
export function sortProjects(projects: readonly Project[], pins: Record<string, Pin>, now: number): Project[] {
  return [...projects].sort((a, b) => {
    const ba = classifyProject(a, pins[a.id], now) === "aktif" ? 0 : 1;
    const bb = classifyProject(b, pins[b.id], now) === "aktif" ? 0 : 1;
    if (ba !== bb) return ba - bb;

    const wa = hasLiveWorker(a, now) ? 0 : 1;
    const wb = hasLiveWorker(b, now) ? 0 : 1;
    if (wa !== wb) return wa - wb;

    const ta = safeDateMs(a.updated);
    const tb = safeDateMs(b.updated);
    if (ta !== tb) return tb - ta;

    return a.name.localeCompare(b.name, "tr");
  });
}

/** Ctrl+1..9, palet, ana ekran ve Projeler aynı sırayı kullanır. */
export function orderedProjects(projects: readonly Project[], settings: Record<string, unknown>, now: number): Project[] {
  return sortProjects(projects, readPins(settings), now);
}

/**
 * Çalışan satırını okunur parçalara ayırır: "2026-11-17 09:30 · şef · Masa" → { time: "09:30", rest: "şef · Masa" }.
 * Bugünün satırında yalnız saat, başka günde "GG.AA SS:DD" gösterilir; damga yoksa metin olduğu gibi kalır.
 */
export function workerParts(raw: string, now: number = Date.now()): { time: string; rest: string } {
  const text = raw.trim();
  const m = STAMP.exec(text);
  const valid = m && +m[2] >= 1 && +m[2] <= 12 && +m[3] >= 1 && +m[3] <= 31 && +m[4] <= 23 && +m[5] <= 59 && !/^\d/.test(text.slice(m[0].length));
  if (!m || !valid) return { time: "", rest: text };
  const d = new Date(now);
  const sameYear = +m[1] === d.getFullYear();
  const same = sameYear && +m[2] === d.getMonth() + 1 && +m[3] === d.getDate();
  const time = same ? `${m[4]}:${m[5]}` : `${m[3]}.${m[2]}${sameYear ? "" : "." + m[1]} ${m[4]}:${m[5]}`;
  const rest = text.slice(m[0].length).replace(/^[\s·\-–—:]+/, "").trim();
  return { time, rest };
}

/** Çalışan satırındaki `YYYY-AA-GG SS:DD` damgasını milisaniyeye çevirir; yoksa -Infinity. */
export function workerTimestampMs(text: string): number {
  const m = STAMP.exec(text);
  if (!m) return Number.NEGATIVE_INFINITY;
  const t = localMs(+m[1], +m[2], +m[3], +m[4], +m[5]);
  return Number.isNaN(t) ? Number.NEGATIVE_INFINITY : t;
}

/**
 * Projenin en güvenilir "son değişiklik" zamanı:
 * kart güncelleme / devir tarihi (`updated`) ile canlı/kayıtlı çalışan damgalarının (`workers`) en yenisi.
 */
export function projectLastChangedMs(p: Project): number {
  let latest = safeDateMs(p.updated);
  for (const w of p.workers) {
    const wt = workerTimestampMs(w.text);
    if (wt > latest) latest = wt;
  }
  return latest;
}

/**
 * Projenin "Sıradaki" (next_action) adımı bayat mı?
 * Görev panosuyla aynı 3 günlük (`OLD_TASK_MS`) bayatlık kuralını uygular; canlı çalışan varsa bayat sayılmaz,
 * tarihsiz projede de kırpılmaz. Bayat öğeler ana ekranda öne çıkmaz.
 */
export function isNextActionStale(p: Project, now: number = Date.now()): boolean {
  if (hasLiveWorker(p, now)) return false;
  const last = projectLastChangedMs(p);
  return Number.isFinite(last) && now - last > OLD_TASK_MS;
}

/** En son değişen projeleri en üste sıralar; eşitlikte canlı çalışan, sonra Türkçe ad. */
export function recentProjects(projects: readonly Project[], now: number = Date.now()): Project[] {
  return [...projects].sort((a, b) => {
    const ta = projectLastChangedMs(a);
    const tb = projectLastChangedMs(b);
    if (ta !== tb) return tb - ta;

    const wa = hasLiveWorker(a, now) ? 0 : 1;
    const wb = hasLiveWorker(b, now) ? 0 : 1;
    if (wa !== wb) return wa - wb;

    return a.name.localeCompare(b.name, "tr");
  });
}

/** Varsayılan olarak en son değişen 5 projeyi, `showAll` açıkken tümünü döndürür. */
export function selectVisibleProjects(
  projects: readonly Project[],
  showAll: boolean,
  limit: number = RECENT_PROJECT_LIMIT,
  now: number = Date.now(),
): Project[] {
  const sorted = recentProjects(projects, now);
  return showAll ? sorted : sorted.slice(0, Math.max(0, limit));
}

/** Satır içi kısa tarih: aynı yılda "15 Kas", farklı yılda "10 Oca 2025". */
export function formatShortDate(updated: string | null | undefined, now: number = Date.now()): string {
  if (!updated || !updated.trim()) return "";
  const trimmed = updated.trim();
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(trimmed);
  if (m) {
    const y = +m[1];
    const mo = +m[2];
    const d = +m[3];
    if (!Number.isNaN(localMs(y, mo, d)) && mo >= 1 && mo <= 12) {
      const curYear = new Date(now).getFullYear();
      return y === curYear ? `${d} ${SHORT_MONTHS[mo - 1]}` : `${d} ${SHORT_MONTHS[mo - 1]} ${y}`;
    }
  }
  return trimmed;
}
