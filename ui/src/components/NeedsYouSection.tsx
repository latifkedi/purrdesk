// Onay öncelikli katlanabilir dikkat kuyruğu (Orca BotNeedsYouSection modeli):
// Onay bekleyen (`permission`) satırlar asla katlanmaz ve her zaman en üstte sabitlenir;
// diğer dikkat satırları (sıra sende / hata) `limit` (varsayılan 5) aşılınca katlanır.
import { ArrowRight, ChevronDown, ChevronRight, MessageSquareText, X } from "lucide-react";
import { useMemo, useState } from "react";
import { openAgentTarget } from "../app/actions";
import { Dot, Icon } from "./ui";
import { describeAgentRow, normalizeTsMs, readTabNames, sortAttention } from "../lib/agents";
import { ago } from "../lib/format";
import type { ActivityItem, Agent, AttentionItem, Project, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { activityText, lastActivityFor } from "../views/home/homeView";
import { t, t as L } from "../lib/dil";
import { chatViewEnabled, openChatPanes } from "../terminal/chatView";

export const NEEDS_YOU_FOLD_LIMIT = 5;

export interface PartitionedNeedsYou {
  approvals: AttentionItem[];
  others: AttentionItem[];
}

/** Onay bekleyenleri (`permission`) üstte ayırır; diğerlerini (hata / sıra sende) kendi önceliğinde tutar. */
export function partitionNeedsYou(items: readonly AttentionItem[]): PartitionedNeedsYou {
  const sorted = sortAttention([...items]);
  const approvals: AttentionItem[] = [];
  const others: AttentionItem[] = [];
  for (const item of sorted) {
    if (item.state === "permission") approvals.push(item);
    else others.push(item);
  }
  return { approvals, others };
}

export function NeedsYouSection({
  items,
  activity = [],
  limit = NEEDS_YOU_FOLD_LIMIT,
  onSkip,
  onOpen,
}: {
  items?: readonly AttentionItem[];
  activity?: readonly ActivityItem[];
  limit?: number;
  onSkip?: (item: AttentionItem) => void;
  onOpen?: (item: AttentionItem) => void;
}) {
  const storeAttention = useStore((s) => s.attention);
  const chatOn = useStore((s) => chatViewEnabled(s.settings));
  const agents = useStore((s) => s.agents);
  const terminals = useStore((s) => s.terminals);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const now = useNow();
  const [expanded, setExpanded] = useState(false);

  const source = items ?? storeAttention;
  const { approvals, others } = useMemo(() => partitionNeedsYou(source), [source]);

  const termMap = useMemo(() => new Map<string, Terminal>(terminals.map((t) => [t.id, t])), [terminals]);
  const projMap = useMemo(() => new Map<string, Project>(projects.map((p) => [p.id, p])), [projects]);
  const agentMap = useMemo(() => new Map<string, Agent>(agents.map((a) => [a.session_id, a])), [agents]);
  const tabNames = useMemo(() => readTabNames(settings), [settings]);

  if (approvals.length === 0 && others.length === 0) return null;

  const hiddenCount = Math.max(0, others.length - limit);
  const visibleOthers = expanded ? others : others.slice(0, limit);
  const visible = [...approvals, ...visibleOthers];
  const openTarget = onOpen ?? ((att: AttentionItem) => openAgentTarget(att));

  return (
    <section className="needs-you-section" aria-label={t("Senden bekleyenler", "Waiting for you")} data-testid="needs-you-section">
      <div className="group-head">
        <span className="row">
          <Dot tone="violet" shape="diamond" />
          <h2 className="section-label">{t("Senden bekleyenler", "Waiting for you")}</h2>
          <span className="meta">
            {approvals.length > 0 ? `${approvals.length} ${L("onay", approvals.length === 1 ? "approval" : "approvals")} · ` : ""}
            {approvals.length + others.length} {t("öğe", approvals.length + others.length === 1 ? "item" : "items")}
          </span>
        </span>
      </div>

      <ul className="needs-you-list list-motion" role="list">
        {visible.map((att) => {
          const agent = agentMap.get(att.session_id);
          const row = describeAgentRow(
            agent
              ? { ...agent, state: att.state }
              : { session_id: att.session_id, state: att.state, terminal_id: att.terminal_id, project_id: att.project_id },
            termMap,
            projMap,
            tabNames,
            att.since,
          );
          const last = lastActivityFor(att.session_id, activity);
          const detail = last && (last.kind === "permission.request" || last.kind === "waiting.user" || last.kind.endsWith("error"))
            ? activityText(last)
            : row.stateText;
          const isApproval = att.state === "permission";

          return (
            <li
              key={att.session_id}
              className={`needs-you-row hoverable ${isApproval ? "security-chrome" : ""}`.trim()}
              data-approval={isApproval}
              data-tone={row.tone}
            >
              <button
                type="button"
                className="needs-you-main"
                onClick={() => openTarget(att)}
                title={row.tooltip}
              >
                <Dot tone={row.tone} pulse={row.pulse} shape={row.shape} />
                <span className="needs-you-id">
                  <span className="needs-you-name">{row.name}</span>
                  <span className="meta faint">{row.badge}</span>
                </span>
                <span className="needs-you-detail mono">{detail}</span>
                <span className="meta mono faint">{ago(normalizeTsMs(att.since), now)}</span>
              </button>
              <div className="needs-you-actions">
                {onSkip && !isApproval && (
                  <button
                    type="button"
                    className="btn"
                    data-variant="ghost"
                    data-role="cancel"
                    onClick={() => onSkip(att)}
                    aria-label={`${row.name}: ${t("atla", "skip")}`}
                  >
                    <Icon as={X} size={14} />{t("Atla", "Skip")}
                  </button>
                )}
                {chatOn && !isApproval && att.terminal_id && (
                  // Sıra sendeyse yanıt sohbet görünümünde okunup oradan yazılabilir.
                  <button
                    type="button"
                    className="btn"
                    data-variant="ghost"
                    onClick={() => { if (att.terminal_id) openChatPanes.add(att.terminal_id); openTarget(att); }}
                    aria-label={`${row.name}: ${t("sohbette aç", "open in chat")}`}
                  >
                    <Icon as={MessageSquareText} size={14} />{t("Sohbette aç", "Open in chat")}
                  </button>
                )}
                <button
                  type="button"
                  className="btn"
                  data-variant={isApproval ? "attn" : "default"}
                  onClick={() => openTarget(att)}
                  aria-label={`${row.name}: ${t("terminale git", "go to terminal")}`}
                >
                  {t("Terminale git", "Go to terminal")}<Icon as={ArrowRight} size={14} />
                </button>
              </div>
            </li>
          );
        })}
      </ul>

      {hiddenCount > 0 && (
        <div className="needs-you-fold">
          <button
            type="button"
            className="btn"
            data-variant="ghost"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            <Icon as={expanded ? ChevronDown : ChevronRight} size={14} />
            {expanded ? t("Daha az göster", "Show less") : t(`${hiddenCount} bekleyen daha göster`, `Show ${hiddenCount} more waiting`)}
          </button>
        </div>
      )}
    </section>
  );
}
