// Masaüstü bildirim denetleyicisi (K13): izin/sıra sende (60 sn/ajan sınırlı) ve hata (araya biten tur girene dek bir kez),
// odaksızken, sessiz. Metne yalnız araç adı, kullanıcının verdiği terminal adı ve durum girer: istem, terminal
// içeriği, hata nedeni ve otomatik başlık (istem içerebilir) girmez.
import { AGENT_LABEL } from "./format";
import { formatToolName, projectDisplayName } from "./agents";
import { notifyDesktop } from "./daemon";
import type { Agent, AgentState, AttentionItem, Project, Terminal } from "./protocol.gen";

export const NOTIFY_COOLDOWN_MS = 60_000;
export type NotifyState = "permission" | "your_turn" | "error";

export interface DesktopNotice {
  sessionId: string;
  state: NotifyState;
  title: string;
  body: string;
  terminalId: string | null;
  projectId: string | null;
}

export function isNotifyState(s: AgentState): s is NotifyState {
  return s === "permission" || s === "your_turn" || s === "error";
}

interface Candidate {
  session_id: string;
  state: AgentState;
  project_id?: string | null;
  terminal_id?: string | null;
  provider?: string | null;
  /** Kullanıcının kendisi kestiği (Esc) ya da zaten gördüğü oturum bildirim istemez. */
  quiet?: boolean;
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
      provider: a.provider,
      quiet: a.attention === false,
    });
  }
  return [...byId.values()];
}

interface EvaluateArgs {
  agents: Agent[];
  attention: AttentionItem[];
  projects: Project[];
  terminals?: readonly Pick<Terminal, "id" | "user_title">[];
  settings: Record<string, unknown>;
}

export interface NotificationController {
  seed(agents: Agent[], attention: AttentionItem[]): void;
  evaluate(args: EvaluateArgs): DesktopNotice[];
  reset(): void;
}

/** "Araç · kullanıcının verdiği ad (yoksa kısa oturum kimliği) · durum". */
function noticeBody(c: Candidate, userTitle: string | null | undefined, state: NotifyState): string {
  const name = (userTitle ?? "").replace(/\s+/g, " ").trim().slice(0, 60) || c.session_id.slice(0, 8);
  return [c.provider ? formatToolName(c.provider) : null, name, (AGENT_LABEL[state] ?? AGENT_LABEL.unknown).text].filter(Boolean).join(" · ");
}

export function createNotificationController(deps: {
  isFocused: () => boolean;
  emit: (notice: DesktopNotice) => void;
  now?: () => number;
}): NotificationController {
  const prevStates = new Map<string, AgentState>();
  const lastSentAt = new Map<string, number>();
  // reset() (yeniden bağlanma) temizlemez: aynı hata ikinci kez bildirilmez.
  const errorSent = new Set<string>();
  /** 60 sn sınırına takılan bildirim düşmez: süre dolunca ajan hâlâ aynı durumda bekliyorsa gönderilir. */
  const delayed = new Map<string, ReturnType<typeof setTimeout>>();
  let latest: EvaluateArgs | null = null;
  const now = deps.now ?? (() => Date.now());
  let seeded = false;

  const clearDelayed = (sid: string) => {
    clearTimeout(delayed.get(sid));
    delayed.delete(sid);
  };
  const send = (c: Candidate, state: NotifyState, { projects, terminals }: EvaluateArgs): DesktopNotice => {
    clearDelayed(c.session_id);
    lastSentAt.set(c.session_id, now());
    const notice: DesktopNotice = {
      sessionId: c.session_id,
      state,
      title: `Purrdesk · ${projectDisplayName(c.project_id, new Map(projects.map((p) => [p.id, p])), !c.terminal_id)}`,
      body: noticeBody(c, terminals?.find((x) => x.id === c.terminal_id)?.user_title, state),
      terminalId: c.terminal_id ?? null,
      projectId: c.project_id ?? null,
    };
    deps.emit(notice);
    return notice;
  };
  const sendLater = (sid: string, state: NotifyState, ms: number) => {
    delayed.set(sid, setTimeout(() => {
      delayed.delete(sid);
      if (!latest || latest.settings.notifications === false || deps.isFocused()) return;
      const c = collectCandidates(latest.agents, latest.attention).find((x) => x.session_id === sid);
      if (c && !c.quiet && c.state === state) send(c, state, latest);
    }, ms));
  };

  return {
    seed(agents, attention) {
      prevStates.clear();
      for (const c of collectCandidates(agents, attention)) {
        prevStates.set(c.session_id, c.state);
      }
      seeded = true;
    },
    evaluate(args) {
      const { agents, attention, settings } = args;
      latest = args;
      const candidates = collectCandidates(agents, attention);
      const enabled = settings.notifications !== false;
      const focused = deps.isFocused();
      const sent: DesktopNotice[] = [];
      const ts = now();

      for (const c of candidates) {
        const prev = prevStates.get(c.session_id);
        prevStates.set(c.session_id, c.state);
        if (prev !== c.state) clearDelayed(c.session_id);
        // Araya tamamlanmış bir tur girdiyse sonraki hata yenidir (ör. sabahki limit ile akşamki limit).
        if (c.state === "your_turn" && prev !== undefined && prev !== "error") errorSent.delete(c.session_id);
        if (!seeded || !enabled || focused) continue;
        if (c.quiet || !isNotifyState(c.state) || prev === c.state) continue;
        // Hata bir kez bildirildiği için 60 sn sınırına takılıp kaybolmaz.
        if (c.state === "error") {
          if (errorSent.has(c.session_id)) continue;
          errorSent.add(c.session_id);
        } else {
          const last = lastSentAt.get(c.session_id);
          if (last !== undefined && ts - last < NOTIFY_COOLDOWN_MS) {
            sendLater(c.session_id, c.state, NOTIFY_COOLDOWN_MS - (ts - last));
            continue;
          }
        }
        sent.push(send(c, c.state, args));
      }
      seeded = true;
      return sent;
    },
    reset() {
      for (const sid of [...delayed.keys()]) clearDelayed(sid);
      latest = null;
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
