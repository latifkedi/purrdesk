// P34: worktree satırı metinleri ve şablon süzgeci. Saf işlevler; HTML üretmez (metinler düz metin düğümü olarak basılır).
import { ago } from "./format";
import type { LaunchTemplate, WorktreeInfo } from "./protocol.gen";
import type { LaunchTarget } from "./store";

/** Satır başlığı: dal adı ya da ayrık HEAD (kısa commit ile). */
export function wtTitle(w: WorktreeInfo): string {
  if (w.branch) return w.branch;
  return w.commit ? `ayrık HEAD (${w.commit.hash})` : "ayrık HEAD";
}

/** İkinci satır parçaları: değişen sayısı, son commit, zaman. */
export function wtMeta(w: WorktreeInfo, now: number): string[] {
  if (w.missing) return ["klasör diskte yok"];
  const parts: string[] = [];
  parts.push(w.changed == null ? "durum okunamadı" : w.changed === 0 ? "temiz" : `${w.changed} değişen`);
  if (w.commit) {
    const subject = w.commit.subject.length > 48 ? `${w.commit.subject.slice(0, 47)}…` : w.commit.subject;
    parts.push(`${w.commit.hash} ${subject}`, `${ago(w.commit.ts, now)} önce`);
  }
  return parts;
}

export interface WtFlag { id: string; text: string; tone: "ok" | "warn" | "info" }

/** Rozetler: ana klasör, kilit, birleşme, içindeki terminal. */
export function wtFlags(w: WorktreeInfo): WtFlag[] {
  const out: WtFlag[] = [];
  if (w.is_main) out.push({ id: "main", text: "ana klasör", tone: "info" });
  if (w.locked) out.push({ id: "locked", text: "kilitli", tone: "warn" });
  if (w.prunable) out.push({ id: "prunable", text: "eksik", tone: "warn" });
  if (!w.is_main && w.merged === true) out.push({ id: "merged", text: "birleşmiş", tone: "ok" });
  if (!w.is_main && w.merged === false) out.push({ id: "unmerged", text: "birleşmemiş", tone: "warn" });
  if (w.terminals.length > 0) out.push({ id: "term", text: `terminal ${w.terminals.length}`, tone: "info" });
  return out;
}

/** Sil düğmesinin ipucu. */
export function removeHint(w: WorktreeInfo): string {
  return w.removable ? "Birleşmiş, temiz, kilitsiz: silinebilir" : (w.blocked_reason ?? "Silinemez");
}

/** Anahtar: bu değişince liste yeniden okunur (git durumu, terminal listesi). */
export function refreshKey(gitSig: string, terminalSig: string): string {
  return `${gitSig}#${terminalSig}`;
}

/** Hedefe uyan şablonlar: proje hedefinde "project", şef hedefinde "chief". */
export function templatesFor(items: readonly LaunchTemplate[], target: LaunchTarget): LaunchTemplate[] {
  const want = target.kind === "project" ? "project" : "chief";
  return items.filter((t) => t.where === want);
}
