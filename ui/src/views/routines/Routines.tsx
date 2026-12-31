// 0.6.0 / #12: Rutinler görünümü — liste, oluştur/düzenle, aç/kapa, "Şimdi Çalıştır", son çalışma geçmişi ve çıktı özeti.
// Tüm metinler React metin düğümü olarak basılır (HTML yorumlanmaz); çıktı özeti daemon tarafında maskelenir.
import { ComponentCard } from "../panels/ComponentCard";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Bot, Clock, History, Pencil, Play, Plus, Power, Square, SquareTerminal as TerminalIcon, Trash2 } from "lucide-react";
import { client } from "../../app/connection";
import { accountsForTool, profileTool } from "../../lib/accounts";
import { continueHistory, setSetting } from "../../app/actions";
import { PathInput } from "../../components/PathInput";
import { RichText } from "../../components/RichText";
import { Button, Dot, EmptyState, Icon } from "../../components/ui";
import { LiveBars } from "../../components/AgentPulse";
import type { ProfileSummary, Routine, RoutineCreateParams, RoutineRun, RoutineUpdateParams } from "../../lib/protocol.gen";
import {
  actionLabel, agentProfileLabel, ALL_DAYS, cronToDayTime, dayTimeToCron, formatArgs, fromDatetimeLocal, parseArgs, runStatusLabel, scheduleLabel,
  routineDrafts, routineProfiles, sortRoutines, splitInterval, statusTone, toDatetimeLocal,
} from "../../lib/routines";
import type { IntervalUnit, RoutineAction, RoutineSchedule } from "../../lib/routines";
import type { RoutinesCopy } from "../../metin/routines";
import { routinesCopy } from "../../metin/routines";
import { copyText } from "../../lib/buildInfo";
import { routineHataText } from "../../metin/daemon";
import { useStore } from "../../lib/store";
import { t } from "../../lib/dil";

const POLL_MS = 2500;

function errMessage(e: unknown, fallback: string): string {
  return e instanceof Error && e.message.trim() ? e.message.trim() : fallback;
}

function numOr(value: string, fallback: number): number {
  const n = Number(value);
  return Number.isFinite(n) && Number.isInteger(n) ? n : fallback;
}

/** "Bugün", "Yarın" ya da kısa tarih ("4 Oca"). */
export function nextDay(ms: number, locale: string, now = Date.now()): string {
  const day = (v: number) => new Date(v).toDateString();
  if (day(ms) === day(now)) return t("Bugün", "Today");
  if (day(ms) === day(now + 86_400_000)) return t("Yarın", "Tomorrow");
  return new Date(ms).toLocaleDateString(locale, { day: "numeric", month: "short" });
}

const isPast = (ms: number | null | undefined): boolean => (ms ?? 0) <= Date.now();

/** "daily" arayüzde ayrı seçenek; daemon'a cron ifadesi olarak gider. */
type FormSchedule = RoutineSchedule | "daily";

interface FormProps {
  initial: Routine | null;
  profiles: readonly ProfileSummary[];
  copy: RoutinesCopy;
  onCancel(): void;
  onDone(): void;
}

const draftKey = (r: Routine | "new" | null): string => (r === null || r === "new" ? "new" : r.id);
/** Son açık form; sayfadan çıkıp dönünce kaydedilmemiş taslağı varsa yeniden açılır. */
let lastEditing: Routine | "new" | null = null;

function RoutineForm({ initial, profiles, copy, onCancel, onDone }: FormProps) {
  const id = draftKey(initial);
  const [draft] = useState(() => routineDrafts.get(id));
  const kept = <T,>(field: string, first: T): T => (draft && field in draft ? draft[field] as T : first);
  const [name, setName] = useState(kept("name", initial?.name ?? ""));
  const [description, setDescription] = useState(kept("description", initial?.description ?? ""));
  const firstDaily = initial?.schedule === "cron" ? cronToDayTime(initial.cron) : null;
  const [schedule, setSchedule] = useState<FormSchedule>(kept("schedule", !initial || firstDaily ? "daily" : initial.schedule));
  const [time, setTime] = useState(kept("time", firstDaily?.time ?? "09:00"));
  const [days, setDays] = useState<readonly number[]>(kept("days", firstDaily?.days ?? ALL_DAYS));
  const firstInterval = splitInterval(initial?.interval_s ?? 3600);
  const [every, setEvery] = useState(kept("every", String(firstInterval.value)));
  const [unit, setUnit] = useState<IntervalUnit>(kept("unit", firstInterval.unit));
  const [cron, setCron] = useState(kept("cron", initial?.cron ?? "0 9 * * *"));
  const [runAt, setRunAt] = useState(kept("runAt", toDatetimeLocal(initial?.run_at ?? initial?.next_run_at ?? null)));
  const [action, setAction] = useState<RoutineAction>(kept("action", initial?.action ?? "command"));
  const [command, setCommand] = useState(kept("command", initial?.command ?? ""));
  const [argsText, setArgsText] = useState(kept("argsText", formatArgs(initial?.args ?? [])));
  const [profile, setProfile] = useState(kept("profile", initial?.profile ?? profiles[0]?.name ?? ""));
  const [prompt, setPrompt] = useState(kept("prompt", initial?.prompt ?? ""));
  const allAccounts = useStore((s) => s.accounts);
  const [accountId, setAccountId] = useState(kept("accountId", initial?.account_id ?? ""));
  const accounts = accountsForTool(allAccounts, profileTool(profile));
  const [cwd, setCwd] = useState(kept("cwd", initial?.cwd ?? ""));
  const [timeoutS, setTimeoutS] = useState(kept("timeoutS", String(initial?.timeout_s ?? 300)));
  const [maxFailures, setMaxFailures] = useState(kept("maxFailures", String(initial?.max_failures ?? 3)));
  const [enabled, setEnabled] = useState(kept("enabled", initial?.enabled ?? true));
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const fields = JSON.stringify({ name, description, schedule, time, days, every, unit, cron, runAt, action, command, argsText, profile, prompt, accountId, cwd, timeoutS, maxFailures, enabled });
  const [untouched] = useState(draft ? "" : fields);
  useEffect(() => {
    if (fields !== untouched) routineDrafts.set(id, JSON.parse(fields) as Record<string, unknown>);
    else routineDrafts.delete(id);
  }, [id, fields, untouched]);

  const submit = async () => {
    if (busy) return;
    setErr("");
    const inRange = (v: string, lo: number, hi: number) => { const n = numOr(v, NaN); return n >= lo && n <= hi; };
    if (!name.trim()) { setErr(copy.gecBos); return; }
    const intervalS = numOr(every, NaN) * unit;
    if (schedule === "interval" && !(intervalS >= 1 && intervalS <= 31_536_000)) { setErr(copy.gecAralik); return; }
    const dailyCron = schedule === "daily" ? dayTimeToCron({ time, days: [...days] }) : null;
    if (schedule === "daily" && !dailyCron) { setErr(copy.gecSaat); return; }
    if (schedule === "once") {
      const at = fromDatetimeLocal(runAt);
      if (at === null) { setErr(copy.gecZaman); return; }
      // Açık bir rutinde geçmiş saat sessizce "hiç çalışmayan" rutin üretirdi; kapalı rutin eski saatiyle kaydedilebilir.
      if (enabled && at <= Date.now()) { setErr(copy.gecGecmis); return; }
    }
    if (schedule === "cron" && !cron.trim()) { setErr(copy.bosOlamaz(copy.cronIfade)); return; }
    if (action === "command" && !command.trim()) { setErr(copy.bosOlamaz(copy.komutAdi)); return; }
    if (action === "agent" && !profile.trim()) { setErr(copy.bosOlamaz(copy.profil)); return; }
    if (action === "agent" && !prompt.trim()) { setErr(copy.bosOlamaz(copy.istem)); return; }
    if (action === "agent" && !cwd.trim()) { setErr(copy.ajanKlasor); return; }
    if (!inRange(timeoutS, 1, 86_400)) { setErr(copy.gecZamanAsimi); return; }
    if (!inRange(maxFailures, 1, 20)) { setErr(copy.gecHata); return; }
    const base = {
      name: name.trim(),
      description: description.trim(),
      schedule: schedule === "daily" ? "cron" as const : schedule,
      interval_s: schedule === "interval" ? intervalS : null,
      cron: schedule === "cron" ? cron.trim() : dailyCron,
      run_at: schedule === "once" ? fromDatetimeLocal(runAt) : null,
      action,
      command: action === "command" ? command.trim() : null,
      args: action === "command" ? parseArgs(argsText) : [],
      profile: action === "agent" ? profile.trim() : null,
      account_id: action === "agent" && accountId ? accountId : null,
      prompt: action === "agent" ? prompt.trim() : null,
      cwd: cwd.trim() ? cwd.trim() : null,
      timeout_s: numOr(timeoutS, 300),
      enabled,
      max_failures: numOr(maxFailures, 3),
    };
    setBusy(true);
    try {
      if (initial) {
        const patch: RoutineUpdateParams = { id: initial.id, ...base };
        await client.request("routines.update", patch);
      } else {
        const params: RoutineCreateParams = base;
        await client.request("routines.create", params);
      }
      routineDrafts.delete(id);
      onDone();
    } catch (e) {
      setErr(errMessage(e, copy.hataKaydet));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="box routine-form" aria-label={initial ? copy.duzenle : copy.yeni}
      onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <div className="routine-form-grid">
        <label className="routine-field">
          <span className="meta">{copy.ad}</span>
          <input className="input" aria-label={copy.ad} placeholder={copy.adYer} maxLength={120} value={name}
            onChange={(e) => setName(e.target.value)} autoFocus />
        </label>
        <label className="routine-field routine-field-wide">
          <span className="meta">{copy.aciklama}</span>
          <input className="input" aria-label={copy.aciklama} placeholder={copy.aciklamaYer} maxLength={500} value={description}
            onChange={(e) => setDescription(e.target.value)} />
        </label>
        <label className="routine-field">
          <span className="meta">{copy.zamanlama}</span>
          <select className="select" aria-label={copy.zamanlama} value={schedule}
            onChange={(e) => setSchedule(e.target.value as FormSchedule)}>
            <option value="daily">{copy.saatte}</option>
            <option value="interval">{copy.aralik}</option>
            <option value="once">{copy.tek}</option>
            <option value="cron">{copy.cron}</option>
          </select>
        </label>
        {schedule === "daily" && (
          <>
            <label className="routine-field">
              <span className="meta">{copy.saatEtiket}</span>
              <input className="input" aria-label={copy.saatEtiket} type="time" value={time} onChange={(e) => setTime(e.target.value)} />
            </label>
            <div className="routine-field routine-field-wide" role="group" aria-label={copy.gunEtiket}>
              <span className="meta">{copy.gunEtiket}</span>
              <div className="routine-days">
                {ALL_DAYS.map((d) => (
                  <button key={d} type="button" className="btn" aria-pressed={days.includes(d)}
                    onClick={() => setDays(days.includes(d) ? days.filter((x) => x !== d) : [...days, d])}>{copy.gunler[d - 1]}</button>
                ))}
              </div>
            </div>
          </>
        )}
        {schedule === "interval" && (
          <div className="routine-field">
            <span className="meta">{copy.aralikDeger}</span>
            <div className="routine-every">
              <input className="input" aria-label={copy.aralikDeger} type="number" min={1} value={every} onChange={(e) => setEvery(e.target.value)} />
              <select className="select" aria-label={copy.aralikBirim} value={unit} onChange={(e) => setUnit(Number(e.target.value) as IntervalUnit)}>
                {([60, 3600, 86400, 1] as const).map((u) => <option key={u} value={u}>{copy.birimler[u]}</option>)}
              </select>
            </div>
          </div>
        )}
        {schedule === "cron" && (
          <label className="routine-field">
            <span className="meta">{copy.cronIfade}</span>
            <input className="input" aria-label={copy.cronIfade} placeholder={copy.cronIpucu} maxLength={128} value={cron}
              onChange={(e) => setCron(e.target.value)} />
          </label>
        )}
        {schedule === "once" && (
          <label className="routine-field">
            <span className="meta">{copy.tekZaman}</span>
            <input className="input" aria-label={copy.tekZaman} type="datetime-local" value={runAt}
              onChange={(e) => setRunAt(e.target.value)} />
          </label>
        )}
        <label className="routine-field">
          <span className="meta">{copy.tur}</span>
          <select className="select" aria-label={copy.tur} value={action}
            onChange={(e) => {
              const next = e.target.value as RoutineAction;
              setAction(next);
              // Ajan işi 5 dakikaya sığmaz; kullanıcı süreyi değiştirmediyse öneri türe göre değişir.
              setTimeoutS((v) => (next === "agent" && v === "300" ? "1800" : next === "command" && v === "1800" ? "300" : v));
            }}>
            <option value="command">{copy.komut}</option>
            <option value="agent">{copy.ajan}</option>
          </select>
        </label>
        {action === "command" ? (
          <>
            <label className="routine-field routine-field-wide">
              <span className="meta">{copy.komutAdi}</span>
              <input className="input" aria-label={copy.komutAdi} placeholder={copy.komutYer} maxLength={1000} value={command}
                onChange={(e) => setCommand(e.target.value)} />
            </label>
            <label className="routine-field routine-field-wide">
              <span className="meta">{copy.argumanlar}</span>
              <textarea className="input routine-textarea" aria-label={copy.argumanlar} placeholder={copy.argumanIpucu}
                rows={3} value={argsText} onChange={(e) => setArgsText(e.target.value)} />
            </label>
          </>
        ) : (
          <>
            <label className="routine-field">
              <span className="meta">{copy.profil}</span>
              <select className="select" aria-label={copy.profil} value={profile} onChange={(e) => setProfile(e.target.value)}>
                {!profiles.some((p) => p.name === profile) && profile && <option value={profile}>{profile}</option>}
                {profiles.map((p) => <option key={p.name} value={p.name}>{agentProfileLabel(p.name, copy) === p.name ? p.label : agentProfileLabel(p.name, copy)}</option>)}
              </select>
              <span className="meta faint">{profiles.length === 0 ? copy.ajanYok : profile === "claude-duzenle-ilk" ? copy.ajanNotDuzenler : copy.ajanNot}</span>
            </label>
            {(accounts.length > 1 || accountId) && (
              <label className="routine-field">
                <span className="meta">{copy.hesap}</span>
                <select className="select" aria-label={copy.hesap} value={accountId} onChange={(e) => setAccountId(e.target.value)}>
                  <option value="">{copy.hesapVarsayilan}</option>
                  {accountId && !accounts.some((a) => a.id === accountId) && <option value={accountId}>{copy.hesapSilinmis}</option>}
                  {accounts.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
                </select>
              </label>
            )}
            <label className="routine-field routine-field-wide">
              <span className="meta">{copy.istem}</span>
              <textarea className="input routine-textarea" aria-label={copy.istem} placeholder={copy.istemYer} rows={3}
                value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            </label>
          </>
        )}
        <label className="routine-field routine-field-wide">
          <span className="meta">{copy.calismaDizini}</span>
          <PathInput aria-label={copy.calismaDizini} placeholder={action === "agent" ? undefined : copy.calismaDiziniIpucu} maxLength={1024} value={cwd} onChange={setCwd} />
        </label>
        <label className="routine-field">
          <span className="meta">{copy.zamanAsimi}</span>
          <input className="input" aria-label={copy.zamanAsimi} type="number" min={1} max={86400} value={timeoutS}
            onChange={(e) => setTimeoutS(e.target.value)} />
        </label>
        <label className="routine-field">
          <span className="meta">{copy.enFazlaHata}</span>
          <input className="input" aria-label={copy.enFazlaHata} type="number" min={1} max={20} value={maxFailures}
            onChange={(e) => setMaxFailures(e.target.value)} />
        </label>
        <label className="routine-check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          <span>{enabled ? copy.etkin : copy.pasif}</span>
        </label>
      </div>
      {err && <span className="meta error-text" role="alert">{err}</span>}
      <div className="row routine-form-actions">
        <span className="note-spacer" />
        <Button variant="ghost" onClick={() => { routineDrafts.delete(id); onCancel(); }} disabled={busy}>{copy.vazgec}</Button>
        <Button variant="primary" type="submit" disabled={busy}>{copy.kaydet}</Button>
      </div>
    </form>
  );
}

/** Ajanın yanıtı: sohbet görünümündeki gibi biçimli, tek tıkla kopyalanır. */
function AgentAnswer({ run, copy }: { run: RoutineRun; copy: RoutinesCopy }) {
  const text = run.output_summary ?? "";
  const [resume, setResume] = useState<{ busy: boolean; error: string }>({ busy: false, error: "" });
  const [state, setState] = useState<"" | "ok" | "fail">("");
  return (
    <div className="routine-output-wrap">
      <div className="routine-answer-head">
        <span className="meta faint">{copy.yanit}</span>
        <span className="note-spacer" />
        {run.session_id && run.status === "ok" && (
          <Button variant="ghost" disabled={resume.busy} title={copy.surdurIpucu} onClick={() => {
            setResume({ busy: true, error: "" });
            continueHistory(run.session_id!).catch((e: unknown) => setResume({
              busy: false,
              // Geçmiş dakikada bir taranır: yeni biten oturum henüz listede olmayabilir.
              error: Date.now() - (run.finished_at ?? 0) < 120_000 && (e as { code?: string }).code === "not_found" ? copy.surdurErken : errMessage(e, copy.hataSurdur),
            }));
          }}>{copy.surdur}</Button>
        )}
        <Button variant="ghost" onClick={() => void copyText(text).then((ok) => { setState(ok ? "ok" : "fail"); setTimeout(() => setState(""), 1400); })}>
          {state === "ok" ? copy.kopyalandi : state === "fail" ? copy.kopyalanamadi : copy.kopyala}
        </Button>
      </div>
      {resume.error && <p className="meta error-text routine-run-error" role="alert">{resume.error}</p>}
      <div className="routine-answer" tabIndex={0} role="group" aria-label={copy.yanit}><RichText text={text} /></div>
    </div>
  );
}

export function RunHistory({ runs, copy, agent }: { runs: readonly RoutineRun[]; copy: RoutinesCopy; agent?: boolean }) {
  if (runs.length === 0) return <p className="meta faint routine-no-runs">{copy.gecmisYok}</p>;
  return (
    <ul className="routine-runs" aria-label={copy.gecmis}>
      {runs.map((run) => {
        const tone = run.status === "ok" ? "green" : run.status === "running" ? "accent" : run.status === "error" || run.status === "timeout" ? "red" : "gray";
        return (
          <li key={run.id} className="routine-run" data-status={run.status}>
            <div className="routine-run-head">
              <Dot tone={tone} />
              <b>{runStatusLabel(run.status, copy)}</b>
              <span className="meta faint">{new Date(run.started_at).toLocaleString(copy.dil === "en" ? "en-GB" : "tr-TR")}</span>
              <span className="meta faint">· {copy.tetikleme[run.trigger]}</span>
              {typeof run.duration_ms === "number" && <span className="meta faint">· {copy.sureMs(run.duration_ms)}</span>}
              {typeof run.exit_code === "number" && run.exit_code !== 0 && <span className="meta faint">· {copy.cikisKodu(run.exit_code)}</span>}
            </div>
            {run.error && run.status !== "cancelled" && <p className="meta error-text routine-run-error">{copy.hata}: {routineHataText(run.error, copy.dil === "en" ? "en" : "tr")}</p>}
            {run.output_summary && (agent ? <AgentAnswer run={run} copy={copy} /> : (
              <div className="routine-output-wrap">
                <span className="meta faint">{copy.cikti}</span>
                <pre className="routine-output">{run.output_summary}</pre>
              </div>
            ))}
          </li>
        );
      })}
    </ul>
  );
}

export function Routines() {
  const copy = useMemo(() => routinesCopy(), []);
  const profileDefs = useStore((s) => s.profiles);
  const profiles = useMemo(() => routineProfiles(profileDefs), [profileDefs]);
  const [routines, setRoutines] = useState<Routine[]>([]);
  const accounts = useStore((s) => s.accounts);
  const [killSwitch, setKillSwitch] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<Routine | "new" | null>(() => (lastEditing && routineDrafts.has(draftKey(lastEditing)) ? lastEditing : null));
  useEffect(() => { lastEditing = editing; }, [editing]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [runs, setRuns] = useState<Record<string, RoutineRun[]>>({});
  const [runsError, setRunsError] = useState<{ id: string; text: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await client.request("routines.list", {});
      setRoutines(sortRoutines(res.routines ?? []));
      setKillSwitch(Boolean(res.kill_switch));
      setLoaded(true);
      setError("");
    } catch (e) {
      setLoaded(true);
      setError(errMessage(e, copy.hataYukle));
    }
  }, [copy]);

  const loadRuns = useCallback(async (id: string) => {
    try {
      const res = await client.request("routines.runs", { id, limit: 20 });
      setRuns((prev) => ({ ...prev, [id]: res.runs ?? [] }));
      setRunsError(null);
    } catch (e) {
      // Okunmuş liste kalır; hiç okunamadıysa "henüz çalışmadı" yerine neden yazılır.
      setRunsError({ id, text: errMessage(e, t("Geçmiş okunamadı", "Could not read history")) });
    }
  }, []);

  useEffect(() => {
    const kick = setTimeout(() => void load(), 0);
    const t = setInterval(() => {
      if (typeof document === "undefined" || document.visibilityState !== "hidden") {
        void load();
        if (expanded) void loadRuns(expanded);
      }
    }, POLL_MS);
    return () => { clearTimeout(kick); clearInterval(t); };
  }, [load, loadRuns, expanded]);

  useEffect(() => {
    if (!expanded) return undefined;
    const kick = setTimeout(() => void loadRuns(expanded), 0);
    return () => clearTimeout(kick);
  }, [expanded, loadRuns]);

  const toggleEnabled = async (r: Routine) => {
    // Saati geçmiş tek seferlik rutini açmak onu o an çalıştırırdı; formdaki gibi önce yeni saat istenir.
    if (!r.enabled && r.schedule === "once" && isPast(r.run_at)) {
      const draft = routineDrafts.get(r.id);
      if (draft) routineDrafts.set(r.id, { ...draft, enabled: true });
      setEditing({ ...r, enabled: true });
      setNotice(copy.gecGecmis);
      return;
    }
    setBusyId(r.id);
    setNotice("");
    try {
      await client.request("routines.update", { id: r.id, enabled: !r.enabled });
      // Açık form ve bekleyen taslak eski anahtarı taşımasın: kaydedince rutini sessizce geri açardı (ya da kapatırdı).
      const draft = routineDrafts.get(r.id);
      if (draft) routineDrafts.set(r.id, { ...draft, enabled: !r.enabled });
      setEditing((cur) => (cur !== null && cur !== "new" && cur.id === r.id ? { ...cur, enabled: !r.enabled } : cur));
      await load();
    } catch (e) {
      setNotice(errMessage(e, copy.hataKaydet));
    } finally {
      setBusyId(null);
    }
  };

  const runNow = async (r: Routine) => {
    setBusyId(r.id);
    setNotice("");
    try {
      await client.request("routines.run_now", { id: r.id });
      setExpanded(r.id);
      await Promise.all([load(), loadRuns(r.id)]);
    } catch (e) {
      setNotice(errMessage(e, copy.hataCalistir));
    } finally {
      setBusyId(null);
    }
  };

  const stop = async (r: Routine) => {
    setBusyId(r.id);
    setNotice("");
    try {
      await client.request("routines.stop", { id: r.id });
      await Promise.all([load(), loadRuns(r.id)]);
    } catch (e) {
      setNotice(errMessage(e, copy.hataDurdur));
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (r: Routine) => {
    setBusyId(r.id);
    setNotice("");
    try {
      await client.request("routines.delete", { id: r.id });
      setConfirmId(null);
      routineDrafts.delete(r.id);
      if (editing !== "new" && editing?.id === r.id) setEditing(null);
      if (expanded === r.id) setExpanded(null);
      await load();
    } catch (e) {
      setNotice(errMessage(e, copy.hataSil));
    } finally {
      setBusyId(null);
    }
  };

  const toggleKillSwitch = async () => {
    setBusyId("__kill__");
    setNotice("");
    try {
      await setSetting("routines_kill_switch", !killSwitch);
      await load();
    } catch (e) {
      setNotice(errMessage(e, copy.hataKaydet));
    } finally {
      setBusyId(null);
    }
  };

  const editingRoutine = editing === "new" ? null : editing;

  return (
    <div className="view-pad routine-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">{copy.baslik}</h1>
          <p className="meta">{copy.altBaslik}</p>
        </div>
        <div className="row">
          <Button variant="primary" onClick={() => { setEditing("new"); setNotice(""); }}>
            <Icon as={Plus} size={15} />{copy.yeni}
          </Button>
        </div>
      </div>

      <section className="box routine-kill" data-on={killSwitch || undefined} aria-label={copy.killSwitch}>
        <div className="row routine-kill-row">
          <Dot tone={killSwitch ? "red" : "gray"} shape="square" />
          <div className="stack routine-kill-text">
            <b>{killSwitch ? copy.killSwitchAcik : copy.killSwitchKapali}</b>
            <span className="meta">{copy.killSwitchAciklama}</span>
          </div>
          <Button variant={killSwitch ? "primary" : "ghost"} disabled={busyId === "__kill__"} onClick={() => void toggleKillSwitch()}>
            <Icon as={Power} size={14} />{killSwitch ? copy.killSwitchKapat : copy.killSwitchDurdur}
          </Button>
        </div>
      </section>

      {error && <p className="meta error-text" role="alert">{error}</p>}
      {notice && <p className="meta error-text" role="alert">{notice}</p>}

      {editing !== null && (
        <RoutineForm key={editing === "new" ? "new" : `${editing.id}:${editing.enabled}`} initial={editingRoutine} profiles={profiles} copy={copy}
          onCancel={() => { setEditing(null); setNotice(""); }}
          onDone={() => { setEditing((cur) => (cur === editing ? null : cur)); setNotice(""); void load(); }} />
      )}

      {!loaded && routines.length === 0 ? (
        <p className="meta faint" role="status">{copy.yukleniyor}</p>
      ) : routines.length === 0 ? (
        <EmptyState icon={Clock} title={copy.bosBaslik} hint={copy.bosIpucu} />
      ) : (
        <ul className="routine-list" aria-label={copy.baslik}>
          {routines.map((r) => {
            const open = expanded === r.id;
            const busy = busyId === r.id;
            const history = runs[r.id];
            return (
              <li key={r.id} className="box routine-item" data-running={r.running || undefined} data-enabled={r.enabled}>
                <div className="routine-head">
                  {/* Sıradaki çalışma: kalkış panosu gibi, saat büyük. */}
                  <span className="routine-clock" data-off={!r.enabled || !r.next_run_at || undefined} title={r.enabled && r.next_run_at ? new Date(r.next_run_at).toLocaleString(copy.dil === "en" ? "en-GB" : "tr-TR") : undefined}>
                    <small>{copy.sonraki}</small>
                    <b>{r.enabled && r.next_run_at ? new Date(r.next_run_at).toLocaleTimeString(copy.dil === "en" ? "en-GB" : "tr-TR", { hour: "2-digit", minute: "2-digit" }) : "--:--"}</b>
                    <small>{r.enabled && r.next_run_at ? nextDay(r.next_run_at, copy.dil === "en" ? "en-GB" : "tr-TR") : copy.planliDegil}</small>
                  </span>
                  <span className="routine-mark" data-state={r.running ? "running" : !r.enabled ? "off" : statusTone(r) === "red" ? "error" : "on"}>
                    {r.running ? <LiveBars /> : <Icon as={r.action === "agent" ? Bot : TerminalIcon} size={17} />}
                    <Dot tone={statusTone(r)} shape={r.running || r.last_status === "running" ? "circle" : undefined}
                      label={runStatusLabel(r.last_status, copy)} />
                  </span>
                  <div className="routine-title-wrap">
                    <b className="routine-name">{r.name}</b>
                    {r.description && <span className="meta routine-desc">{r.description}</span>}
                  </div>
                  <div className="row routine-actions">
                    {r.running && <span className="account-badge" role="status">{copy.calisiyor}</span>}
                    <span className="account-badge" title={copy.zamanlama}>{scheduleLabel(r, copy)}</span>
                    <span className="account-badge" title={copy.tur}>{actionLabel(r, copy)}</span>
                    {r.account_id && <span className="account-badge" title={copy.hesap}>{accounts.find((a) => a.id === r.account_id)?.label ?? copy.hesapSilinmis}</span>}
                    <Button variant="ghost" disabled={busy} onClick={() => void toggleEnabled(r)}
                      aria-label={`${r.enabled ? copy.kapa : copy.ac}: ${r.name}`} title={r.enabled ? copy.kapa : copy.ac}>
                      <Icon as={Power} size={14} />{r.enabled ? copy.etkin : copy.pasif}
                    </Button>
                    {r.running ? (
                      <Button variant="default" disabled={busy} onClick={() => void stop(r)}
                        aria-label={`${copy.durdur}: ${r.name}`} title={copy.durdurIpucu}>
                        <Icon as={Square} size={14} />{copy.durdur}
                      </Button>
                    ) : (
                      <Button variant="default" disabled={busy || killSwitch} onClick={() => void runNow(r)}
                        aria-label={`${copy.simdiCalistir}: ${r.name}`} title={copy.simdiCalistir}>
                        <Icon as={Play} size={14} />{copy.simdiCalistir}
                      </Button>
                    )}
                    <Button variant="ghost" disabled={busy} onClick={() => { setEditing(r); setNotice(""); }}
                      aria-label={`${copy.duzenle}: ${r.name}`} title={copy.duzenle}>
                      <Icon as={Pencil} size={14} />
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => setExpanded(open ? null : r.id)}
                      aria-expanded={open} aria-label={`${copy.gecmis}: ${r.name}`} title={copy.gecmis}>
                      <Icon as={History} size={14} />
                    </Button>
                    {confirmId === r.id ? (
                      <>
                        <Button variant="danger" disabled={busy} onClick={() => void remove(r)}>{copy.sil}</Button>
                        <Button variant="ghost" disabled={busy} onClick={() => setConfirmId(null)}>{copy.vazgec}</Button>
                      </>
                    ) : (
                      <Button variant="ghost" disabled={busy} onClick={() => setConfirmId(r.id)}
                        aria-label={`${copy.sil}: ${r.name}`} title={copy.silOnay}>
                        <Icon as={Trash2} size={14} />
                      </Button>
                    )}
                  </div>
                </div>
                <div className="meta routine-meta">
                  <span>{copy.sonCalisma}: {r.last_run_at ? `${new Date(r.last_run_at).toLocaleString(copy.dil === "en" ? "en-GB" : "tr-TR")} (${runStatusLabel(r.last_status, copy)})` : copy.hicCalismadi}</span>
                  {(r.failure_count ?? 0) > 0 && <span className="error-text">{copy.hata}: {r.failure_count}</span>}
                </div>
                {r.last_error && r.last_status !== "cancelled" && <p className="meta error-text routine-last-error">{copy.hata}: {routineHataText(r.last_error, copy.dil === "en" ? "en" : "tr")}</p>}
                {open && (
                  <div className="routine-history">
                    <div className="row">
                      <b className="section-label">{copy.gecmis}</b>
                      <span className="note-spacer" />
                      <Button variant="ghost" onClick={() => setExpanded(null)}>{copy.gecmisKapat}</Button>
                    </div>
                    {history ? <RunHistory runs={history} copy={copy} agent={r.action === "agent"} />
                      : runsError?.id === r.id ? <p className="meta error-text" role="alert">{runsError.text}</p>
                        : <p className="meta faint" role="status">{t("Geçmiş yükleniyor", "Loading history")}</p>}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {/* v3: Paneller sayfası kalktı; sistem bileşenleri (yan süreçler) otomasyonla birlikte burada. */}
      <ComponentCard />
    </div>
  );
}
