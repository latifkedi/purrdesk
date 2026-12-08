// Ajan, dikkat sırası, dış oturum, limit ve proje durumu yardımcıları.
import { AGENT_LABEL, type Shape, type Tone } from "./format";
import type {
  Agent, AttentionItem, AttentionState, Confidence, Limit, Project, Terminal,
} from "./protocol.gen";

export const ATTENTION_PRIORITY: Record<AttentionState, number> = {
  permission: 0,
  error: 1,
  your_turn: 2,
};

const AGENT_RANK: Record<Agent["state"], number> = {
  permission: 0,
  error: 1,
  your_turn: 2,
  running: 3,
  tool: 4,
  starting: 5,
  interrupted: 6,
  unknown: 7,
  ended: 8,
};

export const LIMIT_STALE_MS = 30 * 60 * 1000;

export function normalizeTsMs(ts: number): number {
  return ts > 0 && ts < 1e12 ? ts * 1000 : ts;
}

export function isExternalSession(item: { terminal_id?: string | null; confidence?: Confidence }): boolean {
  return !item.terminal_id;
}

/** P26: bitmiş ya da kesilmiş oturum (ana listede değil, katlı "Bitenler" altında). */
export function isFinishedAgent(a: Pick<Agent, "state">): boolean {
  return a.state === "ended" || a.state === "interrupted";
}

/** Dikkat sırası: izin > hata > sıra sende; aynı türde en eski önce. */
export function sortAttention(items: AttentionItem[]): AttentionItem[] {
  return [...items].sort(
    (a, b) =>
      ATTENTION_PRIORITY[a.state] - ATTENTION_PRIORITY[b.state]
      || a.since - b.since
      || a.session_id.localeCompare(b.session_id),
  );
}

/** Ajan şeridi sırası: dikkat gerekenler üstte, çalışanlar sonra, bitenler altta. */
export function sortAgents(items: Agent[]): Agent[] {
  return [...items].sort(
    (a, b) =>
      AGENT_RANK[a.state] - AGENT_RANK[b.state]
      || b.updated_at - a.updated_at
      || a.session_id.localeCompare(b.session_id),
  );
}

const TOOL_NAMES: Record<string, string> = {
  claude: "Claude",
  agy: "Antigravity",
  antigravity: "Antigravity",
  pwsh: "PowerShell",
  powershell: "PowerShell",
  codex: "Codex",
};

export function formatToolName(raw: string | null | undefined): string {
  if (!raw || !raw.trim()) return "Claude";
  const key = raw.trim().toLocaleLowerCase("tr");
  return TOOL_NAMES[key] ?? raw.trim();
}

export function folderBasename(path: string | null | undefined): string | null {
  if (!path) return null;
  const cleaned = path.trim().replace(/[\\/]+$/, "");
  if (!cleaned) return null;
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  const last = parts[parts.length - 1];
  if (!last || /^[a-zA-Z]:$/.test(last)) return null;
  return last;
}

export function readTabNames(settings: Record<string, unknown> | null | undefined): Map<string, string> {
  const map = new Map<string, string>();
  if (!settings || typeof settings !== "object") return map;
  const raw = settings.terminal_layout;
  if (!raw || typeof raw !== "object" || !Array.isArray((raw as { tabs?: unknown }).tabs)) return map;
  for (const item of (raw as { tabs: unknown[] }).tabs) {
    if (!item || typeof item !== "object") continue;
    const t = item as { name?: unknown; panes?: unknown };
    const name = typeof t.name === "string" ? t.name.trim() : "";
    if (!name || !Array.isArray(t.panes)) continue;
    for (const p of t.panes) {
      if (typeof p === "string" && p) map.set(p, name);
    }
  }
  return map;
}

export function parseTerminalTitle(title: string | null | undefined): { tool: string | null; customTitle: string | null } {
  const trimmed = title?.trim() ?? "";
  if (!trimmed) return { tool: null, customTitle: null };
  const pair = /^(claude(?:-[a-z]+)?|agy|antigravity|pwsh|powershell|codex(?:-[a-z]+)?)\s*·\s*(.+)$/i.exec(trimmed);
  if (pair) {
    const rawTool = pair[1].split("-")[0];
    const tool = formatToolName(rawTool);
    const target = pair[2].trim();
    const lower = target.toLocaleLowerCase("tr");
    if (lower === "şef" || lower === "sef") return { tool, customTitle: null };
    return { tool, customTitle: target };
  }
  const bareTool = /^(claude(?:-[a-z]+)?|agy|antigravity|pwsh|powershell|codex(?:-[a-z]+)?)$/i.exec(trimmed);
  if (bareTool) return { tool: formatToolName(bareTool[1].split("-")[0]), customTitle: null };
  const autoTerm = /^(claude|agy|antigravity|pwsh|powershell|codex)\s+terminal$/i.exec(trimmed);
  if (autoTerm) return { tool: formatToolName(autoTerm[1]), customTitle: null };
  const lower = trimmed.toLocaleLowerCase("tr");
  if (lower === "şef" || lower === "sef") return { tool: null, customTitle: null };
  return { tool: null, customTitle: trimmed };
}

export function agentToolLabel(
  item: { provider?: string | null },
  terminal?: Pick<Terminal, "profile" | "title"> | null,
): string {
  if (terminal?.profile) return formatToolName(terminal.profile);
  const parsed = parseTerminalTitle(terminal?.title);
  if (parsed.tool) return parsed.tool;
  return formatToolName(item.provider ?? "claude");
}

export function formatStartClock(ts: number | null | undefined): string {
  if (ts == null || !Number.isFinite(ts) || ts <= 0) return "";
  const ms = normalizeTsMs(ts);
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

export function agentDisplayName(
  agent: {
    session_id: string;
    terminal_id?: string | null;
    project_id?: string | null;
    provider?: string | null;
    desktop?: boolean;
  },
  terminals: Map<string, Terminal>,
  projects?: Map<string, Project>,
  tabNames?: Map<string, string>,
): string {
  if (!agent.terminal_id && agent.desktop) {
    const proj = agent.project_id ? projects?.get(agent.project_id) : undefined;
    return proj?.name ? `${proj.name} · Claude Desktop` : "Claude Desktop oturumu";
  }
  if (!agent.terminal_id) {
    const proj = agent.project_id ? projects?.get(agent.project_id) : undefined;
    const loc = proj?.name ?? folderBasename(proj?.folder) ?? (agent.project_id || null);
    return loc ? `${loc} · Purrdesk dışında açılmış oturum` : "Purrdesk dışında açılmış oturum";
  }

  const t = terminals.get(agent.terminal_id);
  const pid = agent.project_id ?? t?.project_id ?? null;
  const proj = pid ? projects?.get(pid) : undefined;
  // P26: Masa'dan projesiz (şef) açılan terminal "Şef" adını alır (klasör adı "yonetim" değil)
  const cwdName = folderBasename(t?.cwd);
  const chiefName = !cwdName || cwdName.toLocaleLowerCase("tr") === "yonetim" ? "Şef" : `Şef · ${cwdName}`;
  const location = proj?.name ?? folderBasename(proj?.folder) ?? (t && !pid ? chiefName : cwdName) ?? (pid || null);
  const customTab = tabNames?.get(agent.terminal_id)?.trim() || null;
  const parsed = parseTerminalTitle(t?.title);
  const tabLabel = customTab ?? parsed.customTitle;

  if (location && tabLabel) {
    const locLow = location.toLocaleLowerCase("tr");
    const tabLow = tabLabel.toLocaleLowerCase("tr");
    if (tabLow === locLow) return location;
    if (tabLow.includes(locLow)) return tabLabel;
    return `${location} · ${tabLabel}`;
  }
  if (location) return location;
  if (tabLabel) return tabLabel;
  return `${agentToolLabel(agent, t)} oturumu`;
}

export function projectDisplayName(
  projectId: string | null | undefined,
  projects: Map<string, Project>,
  external: boolean,
  toolOrProfile?: string | null,
): string {
  if (projectId) return projects.get(projectId)?.name ?? projectId;
  return external ? "Purrdesk dışı" : formatToolName(toolOrProfile ?? "claude");
}

export function agentActionHint(
  item: {
    session_id: string;
    state: Agent["state"];
    terminal_id?: string | null;
    project_id?: string | null;
    error_reason?: string | null;
  },
  external: boolean = isExternalSession(item),
): string {
  const idSuffix = `Oturum kimliği: ${item.session_id}`;
  if (external) {
    const target = item.project_id ? "tıkla, proje sayfasını aç" : "açtığın dış pencereden kontrol et";
    switch (item.state) {
      case "your_turn":
        return `Purrdesk dışında açılmış oturum senden yanıt bekliyor; ${target} · ${idSuffix}`;
      case "permission":
        return `Purrdesk dışında açılmış oturum izin bekliyor; ${target} · ${idSuffix}`;
      case "error":
        return `Purrdesk dışında açılmış oturum hata verdi${item.error_reason ? ` (${item.error_reason})` : ""}; ${target} · ${idSuffix}`;
      case "ended":
        return `Purrdesk dışında açılmış oturum tamamlandı · ${idSuffix}`;
      default:
        return `Purrdesk dışında açılmış oturum; ${target} · ${idSuffix}`;
    }
  }
  switch (item.state) {
    case "your_turn":
      return `Ajan senden yanıt bekliyor; tıkla, terminaline geç · ${idSuffix}`;
    case "permission":
      return `Ajan izin onayı bekliyor; tıkla, terminaline geç · ${idSuffix}`;
    case "error":
      return `Ajan hata verdi${item.error_reason ? ` (${item.error_reason})` : ""}; tıkla, terminaline geç · ${idSuffix}`;
    case "tool":
      return `Ajan araç çalıştırıyor; tıkla, terminaline geç · ${idSuffix}`;
    case "running":
    case "starting":
      return `Ajan çalışıyor; tıkla, terminaline geç · ${idSuffix}`;
    case "ended":
      return `Oturum tamamlandı; tıkla, terminaline geç · ${idSuffix}`;
    case "interrupted":
      return `Oturum kesildi; tıkla, terminaline geç · ${idSuffix}`;
    default:
      return `Tıkla, terminaline geç · ${idSuffix}`;
  }
}

export interface AgentRowView {
  name: string;
  badge: string;
  startClock: string;
  stateText: string;
  tone: Tone;
  pulse: boolean;
  shape: Shape;
  external: boolean;
  ended: boolean;
  tooltip: string;
}

export function describeAgentRow(
  item: {
    session_id: string;
    state: Agent["state"];
    terminal_id?: string | null;
    project_id?: string | null;
    provider?: string | null;
    started_at?: number | null;
    error_reason?: string | null;
    desktop?: boolean;
  },
  terminals: Map<string, Terminal>,
  projects: Map<string, Project>,
  tabNames?: Map<string, string>,
  fallbackStartTs?: number | null,
): AgentRowView {
  const external = isExternalSession(item);
  const t = item.terminal_id ? terminals.get(item.terminal_id) : undefined;
  const label = AGENT_LABEL[item.state] ?? AGENT_LABEL.unknown;
  const name = agentDisplayName(item, terminals, projects, tabNames);
  // P28: Masa dışı Antigravity/Codex penceresi sağlayıcı rozetiyle (Claude dışı oturum "Masa dışı" diye karışmasın)
  const badge = external
    ? (item.desktop ? "Desktop" : item.provider && item.provider !== "claude" ? formatToolName(item.provider) : "Purrdesk dışı")
    : agentToolLabel(item, t);
  const startClock = formatStartClock(item.started_at ?? t?.started_at ?? fallbackStartTs);
  const tooltip = agentActionHint(item, external);
  return {
    name,
    badge,
    startClock,
    stateText: label.text,
    tone: label.tone,
    pulse: label.pulse,
    shape: label.shape,
    external,
    ended: item.state === "ended" || item.state === "interrupted",
    tooltip,
  };
}

export function projectAgentDots(
  projectId: string,
  agents: Agent[],
  attention: AttentionItem[],
): { tone: Tone; pulse: boolean; shape: Shape; state: Agent["state"]; sessionId: string }[] {
  const active = sortAgents(agents.filter((a) => a.project_id === projectId && a.state !== "ended"));
  if (active.length > 0) {
    return active.map((a) => ({
      tone: AGENT_LABEL[a.state].tone,
      pulse: AGENT_LABEL[a.state].pulse,
      shape: AGENT_LABEL[a.state].shape,
      state: a.state,
      sessionId: a.session_id,
    }));
  }
  const attn = sortAttention(attention.filter((x) => x.project_id === projectId));
  return attn.map((x) => ({
    tone: AGENT_LABEL[x.state].tone,
    pulse: AGENT_LABEL[x.state].pulse,
    shape: AGENT_LABEL[x.state].shape,
    state: x.state,
    sessionId: x.session_id,
  }));
}

export interface LimitView {
  visible: boolean;
  fiveHourPct: number | null;
  weeklyPct: number | null;
  stale: boolean;
  timeText: string;
}

export function readLimitView(limit: Limit | null | undefined, now: number): LimitView {
  if (!limit || (limit.five_hour_pct == null && limit.weekly_pct == null)) {
    return { visible: false, fiveHourPct: null, weeklyPct: null, stale: false, timeText: "--:--" };
  }
  const measuredMs = limit.measured_at != null ? normalizeTsMs(limit.measured_at) : null;
  const stale = Boolean(limit.stale) || (measuredMs !== null && now - measuredMs > LIMIT_STALE_MS);
  const timeText = measuredMs !== null
    ? (() => {
        const d = new Date(measuredMs);
        const hh = String(d.getHours()).padStart(2, "0");
        const mm = String(d.getMinutes()).padStart(2, "0");
        return `${hh}:${mm}`;
      })()
    : "--:--";
  return {
    visible: true,
    fiveHourPct: limit.five_hour_pct ?? null,
    weeklyPct: limit.weekly_pct ?? null,
    stale,
    timeText,
  };
}

/** Terminal sekmesi için bağlı ajanın durum noktası ve nabzı. */
export function terminalAgentDot(
  terminal: Pick<Terminal, "id" | "status"> | undefined,
  agents: readonly Agent[],
): { tone: Tone; pulse: boolean; shape: Shape } {
  if (!terminal || terminal.status === "exited") return { tone: "gray", pulse: false, shape: "circle" };
  const bound = agents.find((a) => a.terminal_id === terminal.id);
  if (!bound) return { tone: "green", pulse: false, shape: "circle" };
  const label = AGENT_LABEL[bound.state] ?? AGENT_LABEL.unknown;
  return { tone: label.tone, pulse: label.pulse, shape: label.shape };
}
