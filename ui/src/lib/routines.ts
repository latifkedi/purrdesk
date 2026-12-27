// 0.6.0 / #12: Rutinler yardımcıları (saf işlevler; UI ve testler ortak kullanır).
import type { ProfileSummary, Routine, RoutineRun } from "./protocol.gen";
import type { RoutinesCopy } from "../metin/routines";

/** Penceresiz çalışıp istemi alan profiller: Claude'un başlangıç profilleri. Ötekiler terminal ister ya da istemi almaz. */
export function routineProfiles(list: readonly ProfileSummary[]): ProfileSummary[] {
  return list.filter((p) => p.first_prompt && p.available !== false && p.name.startsWith("claude") && !p.name.includes("surdur"));
}

export type RoutineSchedule = "interval" | "cron" | "once";
export type RoutineAction = "command" | "agent";
export type RoutineRunStatus = RoutineRun["status"];
export const ROUTINE_SCHEDULES: readonly RoutineSchedule[] = ["interval", "cron", "once"];

/** Kaydedilmemiş rutin formları (rutin kimliği ya da "new" → alanlar): başka sayfaya ya da rutine geçince yazılan kalır. */
export const routineDrafts = new Map<string, Record<string, unknown>>();

/** Argüman metni: her satır bir argüman; boş satırlar atlanır, boşluklar korunur. */
export function parseArgs(text: string): string[] {
  return text.replace(/\r\n?/g, "\n").split("\n").filter((line) => line.length > 0);
}

export function formatArgs(args: readonly string[]): string {
  return args.join("\n");
}

export function formatInterval(seconds: number, copy: RoutinesCopy): string {
  if (seconds % 86400 === 0) return copy.gun(seconds / 86400);
  if (seconds % 3600 === 0) return copy.saat(seconds / 3600);
  if (seconds % 60 === 0) return copy.dakika(seconds / 60);
  return copy.saniye(seconds);
}

/** "Belirli saatte" zamanlaması: günler 1 = Pazartesi … 7 = Pazar; daemon'a cron ifadesi olarak gider. */
export interface DayTime { time: string; days: number[] }
export const ALL_DAYS: readonly number[] = [1, 2, 3, 4, 5, 6, 7];

/** `M S * * günler` biçimindeki cron ifadesi; daha karmaşıksa null (gelişmiş cron olarak düzenlenir). */
export function cronToDayTime(cron: string | null | undefined): DayTime | null {
  const m = /^(\d{1,2}) (\d{1,2}) \* \* (\*|[0-7](?:[,-][0-7])*)$/.exec((cron ?? "").trim().replace(/\s+/g, " "));
  if (!m || Number(m[1]) > 59 || Number(m[2]) > 23) return null;
  const time = `${m[2].padStart(2, "0")}:${m[1].padStart(2, "0")}`;
  if (m[3] === "*") return { time, days: [...ALL_DAYS] };
  const days = new Set<number>();
  for (const part of m[3].split(",")) {
    const [a, b = a, ...rest] = part.split("-").map(Number);
    if (rest.length > 0 || a > b) return null;
    for (let d = a; d <= b; d++) days.add(d === 0 ? 7 : d);
  }
  return { time, days: [...days].sort((x, y) => x - y) };
}

/** Saat ya da gün eksikse null. */
export function dayTimeToCron({ time, days }: DayTime): string | null {
  const m = /^(\d{2}):(\d{2})/.exec(time);
  if (!m || days.length === 0) return null;
  const list = ALL_DAYS.filter((d) => days.includes(d));
  return `${Number(m[2])} ${Number(m[1])} * * ${list.length === 7 ? "*" : list.map((d) => d % 7).join(",")}`;
}

export function dayTimeLabel({ time, days }: DayTime, copy: RoutinesCopy): string {
  const key = days.join("");
  const which = key === "1234567" ? copy.herGun : key === "12345" ? copy.haftaIci : key === "67" ? copy.haftaSonu
    : days.map((d) => copy.gunler[d - 1]).join(", ");
  return `${which} ${time}`;
}

export type IntervalUnit = 1 | 60 | 3600 | 86400;
/** Saniyeyi tam bölünen en büyük birime çevirir (3600 → 1 saat). */
export function splitInterval(seconds: number): { value: number; unit: IntervalUnit } {
  const unit = ([86400, 3600, 60] as const).find((u) => seconds > 0 && seconds % u === 0) ?? 1;
  return { value: seconds / unit, unit };
}

export function scheduleLabel(r: Pick<Routine, "schedule" | "interval_s" | "cron" | "run_at">, copy: RoutinesCopy): string {
  if (r.schedule === "interval") return `${copy.aralik} · ${formatInterval(r.interval_s ?? 0, copy)}`;
  if (r.schedule === "cron") {
    const at = cronToDayTime(r.cron);
    return at ? dayTimeLabel(at, copy) : `${copy.cron} · ${r.cron ?? ""}`;
  }
  return r.run_at ? `${copy.tek} · ${formatWhenShort(r.run_at, copy)}` : copy.tek;
}

/** Kullanıcıya görünen ad; bilinmeyen profil kendi adıyla kalır. */
export function agentProfileLabel(name: string, copy: RoutinesCopy): string {
  if (name === "claude" || name === "claude-ilk") return "Claude Code";
  if (name === "claude-plan-ilk") return `Claude Code (plan, ${copy.salt})`;
  return name === "claude-duzenle-ilk" ? `Claude Code (${copy.duzenler})` : name;
}

export function actionLabel(r: Pick<Routine, "action" | "command" | "args" | "profile">, copy: RoutinesCopy): string {
  if (r.action === "agent") return `${copy.ajan} · ${agentProfileLabel(r.profile ?? "", copy)}`;
  const args = r.args ?? [];
  const tail = args.length > 0 ? ` ${args.join(" ")}` : "";
  return `${copy.komut} · ${r.command ?? ""}${tail}`;
}

export function runStatusLabel(status: RoutineRunStatus | null | undefined, copy: RoutinesCopy): string {
  return status ? copy.durumlar[status] ?? status : copy.hicCalismadi;
}

export function statusTone(r: Pick<Routine, "running" | "enabled" | "last_status">): "accent" | "green" | "red" | "gray" {
  if (r.running || r.last_status === "running") return "accent";
  if (!r.enabled) return "gray";
  if (r.last_status === "ok") return "green";
  if (r.last_status === "error" || r.last_status === "timeout") return "red";
  return "gray";
}

/** datetime-local değeri (yerel) ↔ Unix ms. Boş/geçersiz → null. */
export function toDatetimeLocal(ms: number | null | undefined): string {
  if (!ms || ms <= 0) return "";
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fromDatetimeLocal(value: string): number | null {
  if (!value) return null;
  const ms = new Date(value).getTime();
  return Number.isFinite(ms) && ms >= 0 ? ms : null;
}

export function formatWhenShort(ms: number | null | undefined, copy: RoutinesCopy): string {
  if (!ms || ms <= 0) return copy.planliDegil;
  try {
    return new Date(ms).toLocaleString(copy.dil === "en" ? "en-GB" : "tr-TR", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
  }
}

export function summarizeOutput(text: string | null | undefined, max = 240): string {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  return `${clean.slice(0, Math.max(0, max - 1)).trimEnd()}…`;
}

/** Her çalışma `updated_at`i değiştirir; ona göre sıralansaydı satırlar tıklarken yer değiştirirdi. */
export function sortRoutines(list: readonly Routine[]): Routine[] {
  return [...list].sort((a, b) => Number(b.enabled) - Number(a.enabled) || b.created_at - a.created_at || a.name.localeCompare(b.name, "tr-TR"));
}

export function lastRunOf(runs: readonly RoutineRun[]): RoutineRun | null {
  return runs.length > 0 ? runs[0] : null;
}

export function isBusyError(e: unknown): boolean {
  return (e as { code?: string } | null)?.code === "busy";
}
