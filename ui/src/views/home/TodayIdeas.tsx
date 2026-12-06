// v0.3 ana ekran sağ sütunu: Bugün zaman çizelgesi (gerçek etkinlik kaydından) ve fikir hızlı ekleme.
// Etkinlik bir kez activity.list ile yüklenir, sonra canlı olaylar (store.activity) üstüne eklenir. Veri yoksa boş durum.
import { Lightbulb, SendHorizontal } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { openAgentTarget } from "../../app/actions";
import { client } from "../../app/connection";
import { Dot, Icon } from "../../components/ui";
import { formatStartClock } from "../../lib/agents";
import { useIdeas } from "../../lib/ideas";
import type { ActivityItem } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { TR } from "../../metin/tr";
import { todayTimeline } from "./homeView";

const ACTIVITY_LOAD = 100;

/** Kayıtlı etkinlik (bir kez) + canlı olaylar; kimliğe göre tekilleştirilir. Eski daemon'da yalnız canlı olaylar. */
export function useHomeActivity(): ActivityItem[] {
  const live = useStore((s) => s.activity);
  const conn = useStore((s) => s.conn);
  const [loaded, setLoaded] = useState<ActivityItem[]>([]);
  useEffect(() => {
    if (conn !== "online") return;
    let alive = true;
    client.request("activity.list", { limit: ACTIVITY_LOAD })
      .then((r) => { if (alive && Array.isArray(r?.items)) setLoaded(r.items); })
      .catch(() => { /* eski daemon ya da kopma: canlı olaylarla yetinilir */ });
    return () => { alive = false; };
  }, [conn]);
  return useMemo(() => {
    const seen = new Set<string>();
    const out: ActivityItem[] = [];
    for (const it of [...live, ...loaded]) {
      if (seen.has(it.id)) continue;
      seen.add(it.id);
      out.push(it);
    }
    return out;
  }, [live, loaded]);
}

export function TodayTimeline({ activity }: { activity: readonly ActivityItem[] }) {
  const projects = useStore((s) => s.projects);
  const now = useNow();
  const entries = useMemo(() => todayTimeline(activity, now), [activity, now]);
  const pname = (id: string | null) => (id ? projects.find((p) => p.id === id)?.name ?? null : null);
  return (
    <section className="today-card" aria-label={TR.ana.bugun}>
      <div className="group-head">
        <h2 className="section-label">{TR.ana.bugun}</h2>
        <span className="meta faint">{entries.length > 0 ? TR.ana.olaySayisi(entries.length) : ""}</span>
      </div>
      {entries.length === 0 ? (
        <div className="today-empty">
          <span className="today-empty-mark" aria-hidden="true" />
          <span>
            <strong>{TR.ana.bugunBos}</strong>
            <span className="meta faint">{TR.ana.bugunBosIpucu}</span>
          </span>
        </div>
      ) : (
        <ol className="timeline">
          {entries.map((e) => {
            const proj = pname(e.projectId);
            const canOpen = Boolean(e.terminalId || e.projectId);
            const body = (
              <>
                <span className="tl-time mono">{formatStartClock(e.ts)}</span>
                <span className="tl-node" aria-hidden="true"><Dot tone={e.tone} /></span>
                <span className="tl-text">
                  <b>{e.text}</b>
                  {proj && <span className="meta faint">{proj}</span>}
                </span>
              </>
            );
            return (
              <li key={e.id} className="tl-item" data-tone={e.tone}>
                {canOpen ? (
                  <button type="button" className="tl-row" title={TR.ana.olayaGit}
                    onClick={() => openAgentTarget({ terminal_id: e.terminalId, project_id: e.projectId })}>{body}</button>
                ) : <div className="tl-row">{body}</div>}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

/** Fikir hızlı ekleme: Enter ile "demleniyor" olarak bırakılır (idea.add). Son iki demlenen fikir altta. */
export function IdeaQuick() {
  const ideas = useIdeas((s) => s.ideas);
  const loaded = useIdeas((s) => s.loaded);
  const load = useIdeas((s) => s.load);
  const add = useIdeas((s) => s.add);
  const go = useStore((s) => s.go);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => { void load(); }, [load]);
  const brewing = ideas.filter((i) => i.status === "demleniyor");
  const submit = async () => {
    const title = text.trim();
    if (!title || busy) return;
    setBusy(true);
    setError("");
    try {
      await add(title.slice(0, 200), "", "demleniyor");
      setText("");
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : TR.ana.fikirHata);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="idea-card" aria-label={TR.kabuk.fikirler}>
      <div className="group-head">
        <h2 className="section-label"><Icon as={Lightbulb} size={17} />{TR.kabuk.fikirler}</h2>
        <span className="meta faint">{loaded ? TR.ana.demleniyor(brewing.length) : "…"}</span>
        <button type="button" className="btn idea-all" data-variant="ghost" onClick={() => go("panel", { panelId: "ideas" })}>{TR.ana.tumu}</button>
      </div>
      <form className="idea-form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <input className="input idea-input" value={text} maxLength={200} placeholder={TR.ana.fikirYer}
          aria-label={TR.ana.fikirYer} onChange={(e) => { setText(e.target.value); setSaved(false); }} />
        <button type="submit" className="btn idea-send" data-variant="primary" disabled={!text.trim() || busy} aria-label={TR.ana.fikirBirak}>
          <Icon as={SendHorizontal} size={16} />
        </button>
      </form>
      {error && <span className="meta error-text" role="alert">{error}</span>}
      {saved && !error && <span className="meta idea-saved" role="status">{TR.ana.fikirKaydedildi}</span>}
      {brewing.length > 0 && (
        <ul className="idea-list">
          {brewing.slice(0, 3).map((i) => <li key={i.id} title={i.title}><span className="idea-bubble">{i.title}</span></li>)}
        </ul>
      )}
    </section>
  );
}
