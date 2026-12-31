// Ana ekran ajan şeridi (P26): her oturum TEK satır. Dikkat isteyen ajan listede üstte ve rozetli (ayrı kutuda
// tekrar edilmez); bitmiş/kesilmiş oturumlar katlı "Bitenler (N)" altında, Temizle ile gizlenir. Boşken yer kaplamaz.
import { ArrowRight, ChevronDown, ChevronRight, MessageSquareText } from "lucide-react";
import { memo, useMemo, useState } from "react";
import { openAgentTarget } from "../../app/actions";
import { AccountBadge, NextAccountButton } from "../../components/AccountBadge";
import { agentLook, LiveBars, LookIcon } from "../../components/AgentPulse";
import { Dot, Icon } from "../../components/ui";
import { accountLabelForAgent } from "../../lib/accounts";
import {
  attentionGoLabel,
  describeAgentRow,
  isFinishedAgent,
  normalizeTsMs,
  readTabNames,
  sortAgents,
  sortAttention,
} from "../../lib/agents";
import type { AgentRowView } from "../../lib/agents";
import { ago } from "../../lib/format";
import type { ActivityItem, Agent, AttentionItem, Project, Terminal } from "../../lib/protocol.gen";
import { TR } from "../../metin/tr";
import { activityText, lastActivityFor } from "./homeView";
import { useStore } from "../../lib/store";
import { ContextBadge } from "../../components/ContextBadge";
import { useNow } from "../../lib/useNow";
import { CardBody } from "./CardBody";
import { chatViewEnabled, openChatPanes } from "../../terminal/chatView";
import { t, t as L, uiLocale } from "../../lib/dil";

export interface StripRow {
  key: string;
  agent: Agent | null;
  attention: AttentionItem | null;
  row: AgentRowView;
}

/** Aynı ad+rozet+saat iki kez görünürse ayırt etmek için "#n" eklenir. */
function numberDuplicates(rows: StripRow[]): StripRow[] {
  const counts = new Map<string, number>();
  const keyOf = (r: StripRow) => `${r.row.name}|${r.row.badge}|${r.row.startClock}`;
  for (const r of rows) counts.set(keyOf(r), (counts.get(keyOf(r)) ?? 0) + 1);
  const seen = new Map<string, number>();
  return rows.map((r) => {
    const k = keyOf(r);
    if ((counts.get(k) ?? 0) <= 1) return r;
    const idx = (seen.get(k) ?? 0) + 1;
    seen.set(k, idx);
    return { ...r, row: { ...r.row, name: `${r.row.name} · #${idx}` } };
  });
}

/**
 * Şerit satırları: canlı ajanlar (dikkat isteyenler önce, izin > hata > sıra sende) + ajan kaydı olmayan dikkat
 * öğeleri; bitenler ayrı. Bir oturum kimliği en çok bir kez görünür.
 */
export function buildStripRows(
  agents: Agent[], attention: AttentionItem[], terminals: Map<string, Terminal>, projects: Map<string, Project>,
  tabNames: Map<string, string>, hidden: ReadonlySet<string> = new Set(),
): { live: StripRow[]; finished: StripRow[] } {
  const attnBySession = new Map(sortAttention(attention).map((a) => [a.session_id, a]));
  const live: StripRow[] = [];
  const finished: StripRow[] = [];
  const seen = new Set<string>();
  for (const a of sortAgents(agents)) {
    if (seen.has(a.session_id)) continue;
    seen.add(a.session_id);
    const att = attnBySession.get(a.session_id) ?? null;
    const row = describeAgentRow(att ? { ...a, state: att.state } : a, terminals, projects, tabNames);
    const item = { key: a.session_id, agent: a, attention: att, row };
    if (isFinishedAgent(a) && !att) {
      if (!hidden.has(a.session_id)) finished.push(item);
    } else live.push(item);
  }
  for (const att of attnBySession.values()) {
    if (seen.has(att.session_id)) continue;
    seen.add(att.session_id);
    live.push({
      key: att.session_id, agent: null, attention: att,
      row: describeAgentRow({ session_id: att.session_id, state: att.state, terminal_id: att.terminal_id,
        project_id: att.project_id }, terminals, projects, tabNames, att.since),
    });
  }
  // dikkat isteyenler dikkat sırasıyla (izin > hata > sıra sende; aynı türde en eski önce), sonra diğerleri
  const order = new Map([...attnBySession.keys()].map((sid, i) => [sid, i]));
  const rank = (r: StripRow) => (r.attention ? order.get(r.key) ?? 0 : Number.MAX_SAFE_INTEGER);
  live.sort((x, y) => rank(x) - rank(y));
  return { live: numberDuplicates(live), finished: numberDuplicates(finished) };
}

/** Dikkat satırlarının giriş sırası (P25 §4: en fazla 6 öğe kademeli, sonrası gecikmesiz). */
const STAGGER_MAX = 5;

const PROVIDER_MARK: Record<string, string> = { claude: "CC", antigravity: "AG", codex: "CX", opencode: "OC" };

export const STRIP_LIVE_LIMIT = 50;

const Row = memo(function Row({ r, now, index = 0, last = null, term, accountLabel, goLabel }: {
  r: StripRow; now: number; index?: number; last?: ActivityItem | null;
  term: Terminal | undefined; accountLabel: string | null; goLabel: string | null;
}) {
  const a = r.agent;
  const chatOn = useStore((s) => chatViewEnabled(s.settings));
  const chatTerm = chatOn && r.attention && r.attention.state !== "permission" ? r.attention.terminal_id : null;
  const ts = normalizeTsMs(r.attention?.since ?? a?.updated_at ?? 0);
  const open = () => openAgentTarget(a ?? r.attention ?? {});
  // v0.3: A düzeni (iki satır): kim + nerede | şu an ne yapıyor + kısa son çıktı (yalnız olay türü ve araç adı).
  const provider = a?.provider ?? null;
  const look = agentLook(r.row.tone, r.row.shape, r.row.ended);
  // "Proje · Purrdesk dışında açılmış oturum": altındaki rozet aynı şeyi söylediği için kartta yalnız proje adı kalır.
  const name = r.row.external ? r.row.name.replace(` · ${L("Purrdesk dışında açılmış oturum", "session opened outside Purrdesk")}`, "") : r.row.name;
  return (
    <div role="listitem" className="agent-row hoverable" data-ended={r.row.ended} data-external={r.row.external}
      data-provider={provider ?? undefined} data-look={look}
      data-attn={r.attention ? r.row.tone : undefined}
      style={r.attention ? ({ "--i": Math.min(index, STAGGER_MAX) } as React.CSSProperties) : undefined}>
      <button type="button" className="agent-row-main" onClick={open} title={r.row.tooltip}>
        <span className="agent-mark mono" data-provider={provider ?? "ext"} aria-hidden="true">{provider ? PROVIDER_MARK[provider] ?? "··" : "··"}
          {look !== "idle" && look !== "working" && <span className="mark-badge"><LookIcon look={look} size={10} /></span>}</span>
        <span className="agent-id">
          <span className="agent-name">{name}</span>
          <span className="agent-id-sub">
            <span className="meta faint agent-role" data-external={r.row.external}>{r.row.badge}</span>
            {r.row.startClock && <span className="meta mono faint agent-start" title={t("Başlangıç saati", "Start time")}>{r.row.startClock}</span>}
            <AccountBadge label={accountLabel} />
          </span>
        </span>
        <span className="agent-now">
          <span className="agent-now-state">
            <span className="state-chip" data-tone={r.row.tone}>
              {look === "working" ? <LiveBars /> : <Dot tone={r.row.tone} pulse={r.row.pulse} shape={r.row.shape} />}
              {r.attention
                ? <span className="attn-kind">{r.row.stateText}</span>
                : <span className="meta agent-state">{r.row.stateText}</span>}
            </span>
            <ContextBadge agent={a} />
            {a && a.subagents > 0 && <span className="meta agent-sub" title={L("Alt ajan sayısı", "Number of subagents")}>+{a.subagents}<span className="agent-sub-word"> {L("alt ajan", a.subagents === 1 ? "subagent" : "subagents")}</span></span>}
          </span>
          {a?.error_reason
            ? <span className="meta error-text agent-err agent-last" title={a.error_reason}>{a.error_reason}</span>
            : last && <span className="meta mono agent-last" title={TR.ana.sonCikti}>{activityText(last)} · {ago(normalizeTsMs(last.ts), now)}</span>}
        </span>
        <span className="meta mono agent-age">{ago(ts, now)}</span>
      </button>
      {a && <NextAccountButton terminal={term} agent={a} />}
      {/* v5: ekranın tek dolu düğmesi odak kartında; satır eylemleri sessiz. Satırın kendisi de aynı yere gider. */}
      {chatTerm && (
        <button type="button" className="btn attn-chat" data-variant="ghost" onClick={() => { openChatPanes.add(chatTerm); open(); }}
          aria-label={`${r.row.name}: ${t("sohbette aç", "open in chat")}`} title={t("Sohbette aç", "Open in chat")}>
          <Icon as={MessageSquareText} size={15} />
        </button>
      )}
      {goLabel && (
        <button type="button" className="btn attn-go" data-variant="ghost" onClick={open}
          aria-label={`${r.row.name}: ${goLabel.toLocaleLowerCase(uiLocale())}`}>{goLabel}<Icon as={ArrowRight} size={14} /></button>
      )}
    </div>
  );
});

export function HomeStrips({ activity }: { activity?: readonly ActivityItem[] } = {}) {
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const projects = useStore((s) => s.projects);
  const terminals = useStore((s) => s.terminals);
  const accounts = useStore((s) => s.accounts);
  const settings = useStore((s) => s.settings);
  const now = useNow();
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const [showFinished, setShowFinished] = useState(false);

  const projMap = useMemo(() => new Map(projects.map((p) => [p.id, p])), [projects]);
  const termMap = useMemo(() => new Map(terminals.map((t) => [t.id, t])), [terminals]);
  const tabNames = useMemo(() => readTabNames(settings), [settings]);
  const { live, finished } = useMemo(
    () => buildStripRows(agents, attention, termMap, projMap, tabNames, hidden),
    [agents, attention, termMap, projMap, tabNames, hidden],
  );
  const attnCount = live.filter((r) => r.attention).length;
  const visibleLive = live.slice(0, STRIP_LIVE_LIMIT);
  const hiddenLive = live.length - visibleLive.length;
  const rowProps = (r: StripRow) => {
    const a = r.agent;
    const term = a?.terminal_id ? termMap.get(a.terminal_id) : undefined;
    const accountLabel = a ? accountLabelForAgent(a, terminals, accounts) : null;
    const last = activity ? lastActivityFor(r.key, activity) : null;
    // Satır tıklaması a ?? attention ile gider; söz de aynı hedeften.
    const goLabel = r.attention ? attentionGoLabel(a ?? r.attention, (id) => projMap.has(id)) : null;
    return { term, accountLabel, last, goLabel };
  };

  if (live.length === 0 && finished.length === 0) return null;
  return (
    <section className="home-card" aria-label={t("Durum şeritleri", "Status strips")}>
      <div className="home-card-head">
        <h2>{TR.ana.ajanlar}</h2>
        <span className="meta faint">
          {live.length} {t("etkin", "active")}{attnCount > 0 ? ` · ${attnCount} ${t("seni bekliyor", "waiting for you")}` : ""}
        </span>
      </div>
      <CardBody>
      {live.length > 0 && (
        <div className="strip-slot" role="region" aria-label={t("Ajan şeridi", "Agent strip")} data-attn={attnCount > 0}>
          <div className="agent-strip-list list-motion" role="list">
            {visibleLive.map((r, i) => <Row key={r.key} r={r} now={now} index={i} {...rowProps(r)} />)}
          </div>
          {hiddenLive > 0 && (
            <span className="meta faint" role="note">
              {t(`${hiddenLive} ajan daha gösterilmiyor`, `${hiddenLive} more agents not shown`)}
            </span>
          )}
        </div>
      )}
      {finished.length > 0 && (
        <div className="strip-finished list-motion" role="region" aria-label={t("Biten oturumlar", "Finished sessions")}>
          <div className="row">
            <button type="button" className="btn" data-variant="ghost" aria-expanded={showFinished}
              onClick={() => setShowFinished((v) => !v)}>
              <Icon as={showFinished ? ChevronDown : ChevronRight} size={14} />{t(`Bitenler (${finished.length})`, `Finished (${finished.length})`)}
            </button>
            <button type="button" className="btn" data-variant="ghost" title={t("Biten ve kesilen oturumları listeden kaldır", "Remove finished and stopped sessions from the list")}
              onClick={() => {
                setHidden(new Set([...hidden, ...finished.map((r) => r.key)]));
                setShowFinished(false);
              }}>
              {t("Temizle", "Clear")}
            </button>
          </div>
          {showFinished && (
            <div className="agent-strip-list list-motion" role="list">
              {finished.map((r) => <Row key={r.key} r={r} now={now} {...rowProps(r)} />)}
            </div>
          )}
        </div>
      )}
      </CardBody>
    </section>
  );
}
