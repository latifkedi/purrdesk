// Deneysel sohbet görünümü (orca'nın terminal sohbet izdüşümünden esinli): terminalde çalışan ajanın oturum dökümü,
// Claude Desktop benzeri baloncuklar olarak gösterilir. Kaynak terminal metni değil, sohbet geçmişi arşivi
// (sohbet.get); eski terminal görünümü olduğu gibi kalır, bu yalnız üstüne açılan bir katmandır.
import type { Agent, SohbetMessage } from "../lib/protocol.gen";

export const CHAT_VIEW_KEY = "experimental_chat_view";

export function chatViewEnabled(settings: Record<string, unknown>): boolean {
  return settings[CHAT_VIEW_KEY] === true;
}

const SUPPORTED = new Set(["claude", "codex"]);

/** Terminaldeki en güncel ajan (Claude ya da Codex); yoksa null. */
export function agentForTerminal(agents: readonly Agent[], terminalId: string): Agent | null {
  let best: Agent | null = null;
  for (const a of agents) {
    if (a.terminal_id !== terminalId || !SUPPORTED.has(a.provider)) continue;
    if (!best || a.updated_at > best.updated_at) best = a;
  }
  return best;
}

/** Sohbet arşivindeki oturum kimliği ("claude:<uuid>"). */
export function archiveIdFor(agent: Pick<Agent, "provider" | "session_id">): string {
  return `${agent.provider}:${agent.session_id.trim().toLowerCase()}`;
}

export type ChatItem =
  | { kind: "user"; idx: number; text: string; ts?: number | null }
  | { kind: "assistant"; idx: number; text: string; ts?: number | null }
  | { kind: "tools"; idx: number; calls: { name: string; summary: string; output?: string }[] };

function toolSummary(m: SohbetMessage): string {
  if (!m.tool_input_json) return "";
  try {
    const v = JSON.parse(m.tool_input_json) as Record<string, unknown>;
    const pick = v.command ?? v.file_path ?? v.path ?? v.pattern ?? v.url ?? v.query ?? v.description;
    if (typeof pick === "string") return pick.split("\n")[0].slice(0, 140);
  } catch { /* ham metin */ }
  return m.tool_input_json.replace(/\s+/g, " ").slice(0, 140);
}

/** Arşiv mesajlarını baloncuklara çevirir: art arda araç çağrıları tek bir katlanır satırda toplanır, düşünme gizli. */
export function toChatItems(messages: readonly SohbetMessage[]): ChatItem[] {
  const out: ChatItem[] = [];
  for (const m of messages) {
    if (m.kind === "thinking") continue;
    if (m.kind === "tool_call" || m.kind === "tool_result") {
      const last = out[out.length - 1];
      const group = last && last.kind === "tools" ? last : null;
      if (m.kind === "tool_call") {
        const call = { name: m.tool_name || "tool", summary: toolSummary(m) };
        if (group) group.calls.push(call); else out.push({ kind: "tools", idx: m.idx, calls: [call] });
      } else if (group && group.calls.length) {
        const c = group.calls[group.calls.length - 1];
        if (c.output === undefined) c.output = (m.tool_output_text || "").slice(0, 600);
      }
      continue;
    }
    const text = (m.text || "").trim();
    if (!text) continue;
    out.push({ kind: m.role === "user" ? "user" : "assistant", idx: m.idx, text, ts: m.ts });
  }
  return out;
}

/** Yeni sayfayı eskiyle birleştirir (idx'e göre tekil, sıralı). */
export function mergeByIdx(prev: readonly SohbetMessage[], next: readonly SohbetMessage[]): SohbetMessage[] {
  const map = new Map<number, SohbetMessage>();
  for (const m of prev) map.set(m.idx, m);
  for (const m of next) map.set(m.idx, m);
  return [...map.values()].sort((a, b) => a.idx - b.idx);
}

/** Ajan durumuna göre gönderme izni: izin isteğinde ve çalışırken metin terminale yazılmaz. */
export function composerState(agent: Pick<Agent, "state"> | null): "ready" | "busy" | "permission" | "none" {
  if (!agent) return "none";
  if (agent.state === "permission") return "permission";
  if (agent.state === "running" || agent.state === "tool" || agent.state === "starting") return "busy";
  return "ready";
}
