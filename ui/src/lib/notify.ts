// Masaüstü bildirim denetleyicisi (K13): yalnız izin/sıra sende, odaksızken, 60 sn/ajan sınırlı, sessiz.
import { AGENT_LABEL } from "./format";
import { projectDisplayName } from "./agents";
import { notifyDesktop } from "./daemon";
import type { Agent, AgentState, AttentionItem, Project } from "./protocol.gen";

export const NOTIFY_COOLDOWN_MS = 60_000;
export type NotifyState = "permission" | "your_turn";

export interface DesktopNotice {
  sessionId: string;
  state: NotifyState;
  title: string;
  body: string;
  terminalId: string | null;
  projectId: string | null;
}

export function isNotifyState(s: AgentState): s is NotifyState {
  return s === "permission" || s === "your_turn";
}

interface Candidate {
  session_id: string;
  state: AgentState;
  project_id?: string | null;
  terminal_id?: string | null;
}

function collectCandidates(agents: Agent[], attention: AttentionItem[]): Candidate[] {
  const byId = new Map<string, Candidate>();
  for (const x of attention) {
    byId.set(x.session_id, {
      session_id: x.session_id,
      state: x.state,
      project_id: x.project_id ?? null,
      terminal_id: x.terminal_id ?? null,
    });
  }
  for (const a of agents) {
    byId.set(a.session_id, {
      session_id: a.session_id,
      state: a.state,
      project_id: a.project_id ?? null,
      terminal_id: a.terminal_id ?? null,
    });
  }
  return [...byId.values()];
}

export interface NotificationController {
  seed(agents: Agent[], attention: AttentionItem[]): void;
  evaluate(args: {
    agents: Agent[];
    attention: AttentionItem[];
    projects: Project[];
    settings: Record<string, unknown>;
  }): DesktopNotice[];
  reset(): void;
}

export function createNotificationController(deps: {
  isFocused: () => boolean;
  emit: (notice: DesktopNotice) => void;
  now?: () => number;
}): NotificationController {
  const prevStates = new Map<string, AgentState>();
  const lastSentAt = new Map<string, number>();
  const now = deps.now ?? (() => Date.now());
  let seeded = false;

  return {
    seed(agents, attention) {
      prevStates.clear();
      for (const c of collectCandidates(agents, attention)) {
        prevStates.set(c.session_id, c.state);
      }
      seeded = true;
    },
    evaluate({ agents, attention, projects, settings }) {
      const candidates = collectCandidates(agents, attention);
      const enabled = settings.notifications !== false;
      const focused = deps.isFocused();
      const projMap = new Map(projects.map((p) => [p.id, p]));
      const sent: DesktopNotice[] = [];
      const ts = now();

      for (const c of candidates) {
        const prev = prevStates.get(c.session_id);
        prevStates.set(c.session_id, c.state);
        if (!seeded || !enabled || focused) continue;
        if (!isNotifyState(c.state) || prev === c.state) continue;
        const last = lastSentAt.get(c.session_id);
        if (last !== undefined && ts - last < NOTIFY_COOLDOWN_MS) continue;

        lastSentAt.set(c.session_id, ts);
        const label = AGENT_LABEL[c.state].text;
        const proj = projectDisplayName(c.project_id, projMap, !c.terminal_id);
        const notice: DesktopNotice = {
          sessionId: c.session_id,
          state: c.state,
          title: `Purrdesk · ${proj}`,
          body: label,
          terminalId: c.terminal_id ?? null,
          projectId: c.project_id ?? null,
        };
        deps.emit(notice);
        sent.push(notice);
      }
      seeded = true;
      return sent;
    },
    reset() {
      prevStates.clear();
      lastSentAt.clear();
      seeded = false;
    },
  };
}

export function sendDesktopNotice(
  notice: DesktopNotice,
  onActivate: (n: DesktopNotice) => void,
): void {
  if (typeof window === "undefined") return;
  void notifyDesktop({
    title: notice.title,
    body: notice.body,
    sessionId: notice.sessionId,
    terminalId: notice.terminalId,
    projectId: notice.projectId,
  }).then((handled) => {
    if (handled) return;
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        const n = new Notification(notice.title, {
          body: notice.body,
          silent: true,
          tag: `masa-${notice.sessionId}`,
        });
        n.onclick = () => {
          window.focus();
          onActivate(notice);
          n.close?.();
        };
      } catch {
        /* tarayıcı ortamında bildirim engelli */
      }
    }
  });
}
