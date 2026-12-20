// Ana ekran ajan şeridi (P26): her oturum TEK satır. Dikkat isteyen ajan listede üstte ve rozetli (ayrı kutuda
// tekrar edilmez); bitmiş/kesilmiş oturumlar katlı "Bitenler (N)" altında, Temizle ile gizlenir. Boşken yer kaplamaz.
import { ChevronDown, ChevronRight } from "lucide-react";
import { useMemo, useState } from "react";
import { openAgentTarget } from "../../app/actions";
import { AccountBadge, NextAccountButton } from "../../components/AccountBadge";
import { Dot, Icon } from "../../components/ui";
import { accountLabelForAgent } from "../../lib/accounts";
import {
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
import { t } from "../../lib/dil";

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

function Row({ r, now, index = 0, activity }: { r: StripRow; now: number; index?: number; activity?: readonly ActivityItem[] }) {
  const terminals = useStore((s) => s.terminals);
  const accounts = useStore((s) => s.accounts);
  const a = r.agent;
  const term = a?.terminal_id ? terminals.find((t) => t.id === a.terminal_id) : undefined;
  const accountLabel = a ? accountLabelForAgent(a, terminals, accounts) : null;
  const ts = normalizeTsMs(r.attention?.since ?? a?.updated_at ?? 0);
  const open = () => openAgentTarget(a ?? r.attention ?? {});
  // v0.3: A düzeni (iki satır): kim + nerede | şu an ne yapıyor + kısa son çıktı (yalnız olay türü ve araç adı).
  const last = activity ? lastActivityFor(r.key, activity) : null;
  const provider = a?.provider ?? null;
  return (
    <div role="listitem" className="agent-row hoverable" data-ended={r.row.ended} data-external={r.row.external}
      data-provider={provider ?? undefined}
      data-attn={r.attention ? r.row.tone : undefined}
      style={r.attention ? ({ "--i": Math.min(index, STAGGER_MAX) } as React.CSSProperties) : undefined}>
      <button type="button" className="agent-row-main" onClick={open} title={r.row.tooltip}>
        <span className="agent-mark mono" data-provider={provider ?? "ext"} aria-hidden="true">{provider ? PROVIDER_MARK[provider] ?? "··" : "··"}</span>
        <span className="agent-id">
          <span className="agent-name">{r.row.name}</span>
          <span className="agent-id-sub">
            <span className="meta faint agent-role" data-external={r.row.external}>{r.row.badge}</span>
            {r.row.startClock && <span className="meta mono faint agent-start" title={t("Başlangıç saati", "Start time")}>{r.row.startClock}</span>}
            <AccountBadge label={accountLabel} />
          </span>
        </span>
        <span className="agent-now">
          <span className="agent-now-state">
            <Dot tone={r.row.tone} pulse={r.row.pulse} shape={r.row.shape} />
            {r.attention
              ? <span className="attn-kind">{r.row.stateText}</span>
              : <span className="meta agent-state">{r.row.stateText}</span>}
            <ContextBadge agent={a} />
            {a && a.subagents > 0 && <span className="meta agent-sub">+{a.subagents} alt ajan</span>}
          </span>
          {a?.error_reason
            ? <span className="meta error-text agent-err agent-last" title={a.error_reason}>{a.error_reason}</span>
            : last && <span className="meta mono agent-last" title={TR.ana.sonCikti}>{activityText(last)} · {ago(normalizeTsMs(last.ts), now)}</span>}
        </span>
        <span className="meta mono agent-age">{ago(ts, now)}</span>
      </button>
      {a && <NextAccountButton terminal={term} agent={a} />}
      {/* P25 §6: dikkat satırında tek birincil eylem (kehribar); satırın kendisi de aynı yere gider */}
      {r.attention && (
        <button type="button" className="btn attn-go" data-variant="primary" onClick={open}
          aria-label={`${r.row.name}: terminale git`}>{t("Terminale git", "Go to terminal")}</button>
      )}
    </div>
  );
}

export function HomeStrips({ activity }: { activity?: readonly ActivityItem[] } = {}) {
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const projects = useStore((s) => s.projects);
  const terminals = useStore((s) => s.terminals);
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

  if (live.length === 0 && finished.length === 0) return null;
  return (
    <div className="home-strips list-motion" aria-label={t("Durum şeritleri", "Status strips")}>
      {live.length > 0 && (
        <div className="strip-slot strip-stack" role="region" aria-label={t("Ajan şeridi", "Agent strip")} data-attn={attnCount > 0}>
          <div className="strip-head">
            <span className="row">
              <Dot tone={attnCount > 0 ? live[0].row.tone : "green"} pulse={attnCount === 0}
                shape={attnCount > 0 ? live[0].row.shape : undefined} />
              <h2 className="section-label">{TR.ana.ajanlar}</h2>
              <span className="meta">
                {live.length} etkin ajan{attnCount > 0 ? ` · ${attnCount} senden bir şey bekliyor` : ""}
              </span>
            </span>
          </div>
          <div className="agent-strip-list list-motion" role="list">
            {live.map((r, i) => <Row key={r.key} r={r} now={now} index={i} activity={activity} />)}
          </div>
        </div>
      )}
      {finished.length > 0 && (
        <div className="strip-finished list-motion" role="region" aria-label={t("Biten oturumlar", "Finished sessions")}>
          <div className="row">
            <button type="button" className="btn" data-variant="ghost" aria-expanded={showFinished}
              onClick={() => setShowFinished((v) => !v)}>
              <Icon as={showFinished ? ChevronDown : ChevronRight} size={14} />Bitenler ({finished.length})
            </button>
            <button type="button" className="btn" data-variant="ghost" title={t("Biten ve kesilen oturumları listeden kaldır", "Remove finished and stopped sessions from the list")}
              onClick={() => {
                setHidden(new Set([...hidden, ...finished.map((r) => r.key)]));
                setShowFinished(false);
              }}>
              Temizle
            </button>
          </div>
          {showFinished && (
            <div className="agent-strip-list list-motion" role="list">
              {finished.map((r) => <Row key={r.key} r={r} now={now} activity={activity} />)}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
