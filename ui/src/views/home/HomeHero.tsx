// v0.3 ana ekran üst katmanı: canlı cümle + Odak kartı (seni bekleyen ajan) ve halka kullanım göstergesi.
// Veri store'dan; izin yanıtı için daemon komutu olmadığından tek eylem "Terminale git" (sahte İzin ver/Reddet yok).
import { ArrowRight, Gauge, Plus } from "lucide-react";
import { useMemo } from "react";
import { openAgentTarget } from "../../app/actions";
import { Dot, Icon } from "../../components/ui";
import { RollNumber, RollText } from "../../components/RollNumber";
import { attentionGoLabel, describeAgentRow, normalizeTsMs, readTabNames, sortAttention } from "../../lib/agents";
import { ago, formatPct, isClosedTaskStatus } from "../../lib/format";
import { limitSummary } from "../../lib/limitView";
import { comboOf } from "../../lib/shortcuts";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { TR } from "../../metin/tr";
import { heroDate, homeCounts, lastActivityFor, activityText, liveSentence, ringValue } from "./homeView";
import type { ActivityItem } from "../../lib/protocol.gen";
import { t as L, uiLocale } from "../../lib/dil";

function FocusCard({ activity, now }: { activity: readonly ActivityItem[]; now: number }) {
  const attention = useStore((s) => s.attention);
  const agents = useStore((s) => s.agents);
  const terminals = useStore((s) => s.terminals);
  const projects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const top = useMemo(() => sortAttention(attention)[0] ?? null, [attention]);
  if (!top) return null;
  const agent = agents.find((a) => a.session_id === top.session_id);
  const row = describeAgentRow(agent ? { ...agent, state: top.state } : { session_id: top.session_id, state: top.state,
    terminal_id: top.terminal_id, project_id: top.project_id },
  new Map(terminals.map((t) => [t.id, t])), new Map(projects.map((p) => [p.id, p])), readTabNames(settings), top.since);
  const last = lastActivityFor(top.session_id, activity);
  const detail = last && (last.kind === "permission.request" || last.kind === "waiting.user" || last.kind.endsWith("error"))
    ? activityText(last) : row.stateText;
  const more = attention.length - 1;
  const goLabel = attentionGoLabel(top, (id) => projects.some((p) => p.id === id));
  return (
    <div className="focus-card" data-tone={row.tone} role="group" aria-label={TR.ana.odakEtiket}>
      <div className="focus-main">
        <span className="focus-who">
          <Dot tone={row.tone} shape={row.shape} />
          <b>{row.name}</b>
          <span className="focus-badge">{row.badge}</span>
          <span className="focus-since mono" title={TR.ana.bekliyorSuredir}>{ago(normalizeTsMs(top.since), now)}</span>
          {more > 0 && <span className="meta faint focus-more" title={comboOf("attention") ? `${TR.ana.digerBekleyen(more)} (${comboOf("attention")})` : undefined}>· {TR.ana.digerBekleyen(more)}</span>}
        </span>
        <span className="focus-what mono" title={row.tooltip}>{detail}</span>
      </div>
      <div className="focus-actions">
        {goLabel ? (
          <button type="button" className="btn" data-variant="attn" onClick={() => openAgentTarget(top)}
            aria-label={`${row.name}: ${goLabel.toLocaleLowerCase(uiLocale())}`}>
            {goLabel}<Icon as={ArrowRight} size={15} />
          </button>
        ) : <span className="meta">{L("Açtığın pencereden yanıtla", "Reply in the window you opened it from")}</span>}
      </div>
    </div>
  );
}

export function HomeHero({ activity }: { activity: readonly ActivityItem[] }) {
  const agents = useStore((s) => s.agents);
  const attention = useStore((s) => s.attention);
  const projects = useStore((s) => s.projects);
  const tasks = useStore((s) => s.tasks);
  const terminals = useStore((s) => s.terminals);
  const now = useNow();
  const counts = homeCounts(agents, attention);
  const openTaskCount = tasks.filter((t) => !isClosedTaskStatus(t.status)).length;
  const openTerms = terminals.filter((t) => t.status === "running").length;
  return (
    <section className="home-hero" aria-label={TR.ana.ozet} data-attn={counts.waiting > 0} data-isik={counts.waiting > 0 ? "bekliyor" : counts.working > 0 ? "calisiyor" : undefined}>
      <div className="hero-top">
        <p className="hero-date">{heroDate(now)}</p>
        <button type="button" className="btn hero-launch" data-variant={counts.waiting > 0 ? "default" : "primary"} onClick={() => useStore.getState().set({ launchOpen: true })}>
          <Icon as={Plus} size={15} />{L("Ajan başlat", "Start agent")}
        </button>
      </div>
      <h1 className="page-title page-title-home">
        <span className="sr-only">{L("Ana ekran: ", "Home: ")}</span>{liveSentence(counts)}
      </h1>
      <FocusCard activity={activity} now={now} />
      <dl className="hero-stats">
        <div data-live={counts.working > 0 || undefined}><dt>{TR.ana.calisanAjan}</dt><dd><RollNumber value={counts.working} /></dd></div>
        <div><dt>{TR.ana.acikTerminal}</dt><dd><RollNumber value={openTerms} /></dd></div>
        <div><dt>{TR.ana.proje}</dt><dd><RollNumber value={projects.length} /></dd></div>
        <div><dt>{TR.ana.acikGorev}</dt><dd><RollNumber value={openTaskCount} /></dd></div>
      </dl>
    </section>
  );
}

const R_OUT = 70;
const R_IN = 54;
const R_TICK = 81;
const C = (r: number) => 2 * Math.PI * r;

function Arc({ r, pct, cls }: { r: number; pct: number | null; cls: string }) {
  const { frac, level } = ringValue(pct);
  const len = C(r);
  return (
    <>
      <circle className="ring-track" cx="84" cy="84" r={r} />
      {frac != null && frac > 0 && (
        <circle className={`ring-arc ${cls}`} data-level={level} cx="84" cy="84" r={r}
          strokeDasharray={`${len} ${len}`} style={{ "--ring-off": `${len * (1 - frac)}`, "--ring-len": `${len}` } as React.CSSProperties} />
      )}
    </>
  );
}

/** Halka kullanım göstergesi: dış halka 5 saatlik pencere, iç halka haftalık. Ölçüm yoksa boş halka + bağlantı. */
export function UsageRing() {
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const limit = useStore((s) => s.limit);
  const go = useStore((s) => s.go);
  const now = useNow();
  const sum = limitSummary(accounts, selected, limit, now);
  const none = sum.source === "none";
  const tickFrac = none ? 0 : ringValue(sum.fivePct).frac ?? 0;
  return (
    <section className="usage-card" aria-label={TR.ana.kullanim} data-stale={sum.stale || undefined}>
      <div className="usage-head">
        <h2 className="section-label">{TR.ana.kullanim}</h2>
        <span className="meta faint">{none ? TR.ana.olcumYok : `${sum.who ? `${sum.who} · ` : ""}${sum.time}${sum.stale ? ` · ${TR.ana.eskiOlcum}` : ""}`}</span>
      </div>
      <div className="usage-ring">
        <svg viewBox="0 0 168 168" role="img" aria-label={none ? TR.ana.olcumYok
          : L(`5 saat ${formatPct(sum.fivePct)}, hafta ${formatPct(sum.weekPct)}`, `5 hours ${formatPct(sum.fivePct)}, week ${formatPct(sum.weekPct)}`)}>
          <defs>
            <linearGradient id="halka-murekkep" x1="0" y1="0" x2="1" y2="1"><stop className="ring-s1" offset="0" /><stop className="ring-s2" offset="1" /></linearGradient>
            {/* Ölçek çizgileri doluluk kadar yanar: maske 5 saatlik yayla birlikte dolar. */}
            <mask id="halka-olcek"><circle className="ring-tick-mask" cx="84" cy="84" r={R_TICK}
              strokeDasharray={`${C(R_TICK)} ${C(R_TICK)}`} style={{ "--ring-off": `${C(R_TICK) * (1 - tickFrac)}`, "--ring-len": `${C(R_TICK)}` } as React.CSSProperties} /></mask>
          </defs>
          <circle className="ring-ticks" cx="84" cy="84" r={R_TICK} pathLength={60} />
          {tickFrac > 0 && <g mask="url(#halka-olcek)"><circle className="ring-ticks ring-ticks-on" cx="84" cy="84" r={R_TICK} pathLength={60} /></g>}
          <Arc r={R_OUT} pct={none ? null : sum.fivePct} cls="ring-five" />
          <Arc r={R_IN} pct={none ? null : sum.weekPct} cls="ring-week" />
        </svg>
        <span className="usage-center" aria-hidden="true">
          <b>{none ? "—" : <RollText text={formatPct(sum.fivePct)} />}</b>
          <small>{TR.ana.besSaat}</small>
        </span>
      </div>
      <ul className="usage-legend">
        <li><i className="lg-five" />{TR.ana.besSaat}<b className="mono">{none ? "—" : formatPct(sum.fivePct)}</b></li>
        <li><i className="lg-week" />{TR.ana.hafta}<b className="mono">{none ? "—" : formatPct(sum.weekPct)}</b></li>
      </ul>
      <button type="button" className="btn usage-go" data-variant="ghost" onClick={() => go("panel", { panelId: "limit" })}>
        <Icon as={Gauge} size={15} />{TR.ana.limitSayfasi}
      </button>
    </section>
  );
}
