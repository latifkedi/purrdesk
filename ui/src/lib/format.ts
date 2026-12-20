// Kısa, düz Türkçe süre ve durum metinleri (plan §6.3 "Dil").
import type { AgentState } from "./protocol.gen";

/** "violet" tarihsel ad: dikkat (kehribar). "accent": Masa'nın kendi işi (dolu mürekkep, nabızsız). */
export type Tone = "gray" | "green" | "violet" | "red" | "accent";
/** P24: durum noktası renk dışında şekille de ayrışır (renk körlüğü): izin baklava, sıra sende üçgen, hata kare. */
export type Shape = "circle" | "diamond" | "triangle" | "square";

/** "şimdi", "42 sn", "3 dk", "2 sa", "1 g". Zaman damgası milisaniye. */
export function ago(ts: number, now: number): string {
  const s = Math.max(0, Math.floor((now - ts) / 1000));
  if (s < 5) return "şimdi";
  if (s < 60) return `${s} sn`;
  if (s < 3600) return `${Math.floor(s / 60)} dk`;
  if (s < 86400) return `${Math.floor(s / 3600)} sa`;
  return `${Math.floor(s / 86400)} g`;
}

export function formatPct(v: number | null | undefined): string {
  return v == null ? "?" : `%${v.toLocaleString("tr-TR", { maximumFractionDigits: 1 })}`;
}

export const AGENT_LABEL: Record<AgentState, { text: string; tone: Tone; pulse: boolean; shape: Shape }> = {
  starting: { text: "Başlıyor", tone: "gray", pulse: true, shape: "circle" },
  running: { text: "Çalışıyor", tone: "green", pulse: true, shape: "circle" },
  tool: { text: "Araç çalışıyor", tone: "green", pulse: true, shape: "circle" },
  permission: { text: "İzin bekliyor", tone: "violet", pulse: false, shape: "diamond" },
  your_turn: { text: "Sıra sende", tone: "violet", pulse: false, shape: "triangle" },
  error: { text: "Hata", tone: "red", pulse: false, shape: "square" },
  ended: { text: "Bitti", tone: "gray", pulse: false, shape: "circle" },
  interrupted: { text: "Kesildi", tone: "gray", pulse: false, shape: "circle" },
  unknown: { text: "Bilinmiyor", tone: "gray", pulse: false, shape: "circle" },
};

/** P26: görev başlığının kısa hâli: ilk cümle, en çok `max` karakter (kesilirse "…"); `cut` kısaltıldı mı. */
export function shortTitle(title: string, max = 120): { text: string; cut: boolean } {
  const clean = title.replace(/\s+/g, " ").trim();
  const m = /^(.{12,}?[.!?])(\s|$)/.exec(clean);
  let text = m ? m[1] : clean;
  if (text.length > max) text = `${text.slice(0, max - 1).trimEnd()}…`;
  return { text, cut: text !== clean };
}

/** Pano durumu kapalı mı (bitti…, iptal, birleşti): sayılmaz, gösterilmez. */
export function isClosedTaskStatus(status: string): boolean {
  // JS /i "İ"yi "i" saymaz: önce Türkçe küçült (BİTTİ → bitti)
  return /^[`*_~\s]*(bitti|iptal|birle[şs]ti|tamam|kapand[ıi]|done|mühür[a-zçğıöşü]*)(?![a-zçğıöşü0-9])(?!\s+değil)/
    .test(status.toLocaleLowerCase("tr"));
}

/** Görev "eski" mi: 24 sa'ten eski "çalışıyor" (bayat) ya da 3 günden eski başlangıç. Eski görevler katlanır. */
export const OLD_TASK_MS = 3 * 24 * 60 * 60 * 1000;
// "~": tarihsiz kısa maddeye daemonun verdiği taban (bölümdeki en yeni tarih)
const TASK_DATE = /^\s*(~?)(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?/;

export function taskStartedMs(started: string | null | undefined): number | null {
  const m = started ? TASK_DATE.exec(started) : null;
  if (!m) return null;
  if (m[8] && m[5] && m[6]) {
    const tz = m[8] === "Z" ? "Z" : m[8].includes(":") ? m[8] : `${m[8].slice(0, 3)}:${m[8].slice(3)}`;
    const ms = Date.parse(`${m[2]}-${m[3]}-${m[4]}T${m[5]}:${m[6]}:${m[7] ?? "00"}${tz}`);
    return Number.isFinite(ms) ? ms : null;
  }
  const ms = new Date(+m[2], +m[3] - 1, +m[4], +(m[5] ?? 0), +(m[6] ?? 0), +(m[7] ?? 0)).getTime();
  return Number.isFinite(ms) ? ms : null;
}

export function isOldTask(t: { status: string; started?: string | null }, now: number): boolean {
  if (t.status === "bayat") return true;
  const ms = taskStartedMs(t.started);
  return ms !== null && now - ms > OLD_TASK_MS;
}

/** "2026-11-24 08:10" → "24.11 08:10"; tanınmayan biçim olduğu gibi. */
export function taskWhen(started: string | null | undefined): string {
  const m = started ? TASK_DATE.exec(started) : null;
  if (!m) return started ?? "";
  return `${m[1]}${m[4]}.${m[3]}${m[5] ? ` ${m[5]}:${m[6]}` : ""}`;
}

/** Pano "Proje" hücresi: `[[Hedef|takma]]` → takma ad (yoksa hedef); düz metin olduğu gibi. */
export function taskProjectName(cell: string): string {
  const m = /^\s*\[\[([^\]|]+)(?:\|([^\]]+))?\]\]\s*$/.exec(cell);
  return m ? (m[2] ?? m[1]).trim() : cell.trim();
}
