// v6: ajanın durumu bir bakışta okunur. Çalışan ajan üç çubuklu canlı işaret alır (yalnız scaleY, sonlu tur: --canli-tur);
// diğer durumlar simgeyle ayrışır. Süs değil durum: renk ve şekil birlikte değişir, okuyucu sözü zaten yanındaki yazıdan alır.
import { Check, CornerDownLeft, LockKeyhole, TriangleAlert } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { Shape, Tone } from "../lib/format";
import { Icon } from "./ui";

export type AgentLook = "working" | "permission" | "turn" | "error" | "done" | "idle";

export function agentLook(tone: Tone, shape: Shape | undefined, ended: boolean): AgentLook {
  if (tone === "red") return "error";
  if (ended) return "done";
  if (tone === "green") return "working";
  if (tone === "violet") return shape === "triangle" ? "turn" : "permission";
  return "idle";
}

const LOOK_ICON: Partial<Record<AgentLook, LucideIcon>> = { permission: LockKeyhole, turn: CornerDownLeft, error: TriangleAlert, done: Check };

export function LiveBars() {
  return <span className="canli" aria-hidden="true"><i /><i /><i /></span>;
}

export function LookIcon({ look, size = 12 }: { look: AgentLook; size?: number }) {
  if (look === "working") return <LiveBars />;
  const as = LOOK_ICON[look];
  return as ? <Icon as={as} size={size} /> : null;
}
