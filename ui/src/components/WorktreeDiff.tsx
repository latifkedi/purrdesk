// Worktree değişiklikleri: dosya listesi + diff, istenirse commit ve ana dala birleştirme. Yol yalnız daemon'un listesinden gelir; diff metni HTML
// olarak yorumlanmaz. Ekleme/silme yalnız renkle değil "+" / "-" işaretiyle de belli olur.
import { useEffect, useMemo, useRef, useState } from "react";
import { checkWorktree, commitWorktree, mergeWorktree, setSetting, worktreeDiff, worktreeFiles, worktreeOverview } from "../app/actions";
import type { WorktreeScope } from "../app/actions";
import { parseDiff } from "../lib/diff";
import type { DiffRow } from "../lib/diff";
import { t } from "../lib/dil";
import type { WorktreeCheckResult, WorktreeDiff as DiffData, WorktreeFile, WorktreeFiles, WorktreeInfo } from "../lib/protocol.gen";
import { copyText } from "../lib/buildInfo";
import { checkFixPrompt, checkText, commitFixPrompt, commitRefusal, conflictPrompt, fileStatusText, mergeBlock, mergePreview, mergeRefusal, readChecks, secretLooking, unmergedPrompt, updateBlock, updateRefusal, WORKTREE_CHECKS_KEY, wtTitle } from "../lib/worktrees";
import type { MergePreview } from "../lib/worktrees";
import { useStore } from "../lib/store";
import { useShownError } from "../lib/useShownError";
import { agentIn, sendProblem, sendToAgent } from "../terminal/agentSend";
import { agentForTerminal, composerState } from "../terminal/chatView";
import { lineTarget, readNotes, writeNotes } from "../lib/reviewNotes";
import type { NoteTarget } from "../lib/reviewNotes";
import { ReviewNotes } from "./ReviewNotes";
import { Button, Dialog, Segmented } from "./ui";
import "../design/worktree.css";

/** Ok tuşu basılı tutulunca her satır için git çalışmasın: seçim durulunca istenir. */
const DIFF_DELAY_MS = 120;
/** worktree_view.py: bağlantı üzerinden worktree dışına çıkan dosyanın içeriği okunmaz. */
const LINK_NOTE = "(bağlantı: gösterilmiyor)";
const MERGE_SHOWN = 6;
const SIGN: Record<DiffRow["kind"], string> = { add: "+", del: "-", ctx: "", hunk: "", note: "" };

type FilesState = { scope: WorktreeScope; data: WorktreeFiles | null; error: string };
type DiffState = { key: string; data: DiffData | null; error: string };

function FileList({ files, selected, onSelect }: { files: WorktreeFile[]; selected: string; onSelect(path: string): void }) {
  const box = useRef<HTMLDivElement>(null);
  const move = (e: React.KeyboardEvent) => {
    const i = files.findIndex((f) => f.path === selected);
    const next = e.key === "ArrowDown" ? i + 1 : e.key === "ArrowUp" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? files.length - 1 : null;
    if (next === null) return;
    e.preventDefault();
    const to = Math.max(0, Math.min(files.length - 1, next));
    onSelect(files[to].path);
    (box.current?.children[to] as HTMLElement | undefined)?.focus();
  };
  return (
    <div className="wtd-files" role="listbox" aria-label={t("Değişen dosyalar", "Changed files")} ref={box} onKeyDown={move}>
      {files.map((f) => {
        const on = f.path === selected;
        return (
          <div key={f.path} role="option" aria-selected={on} tabIndex={on ? 0 : -1} className="wtd-file" title={f.path}
            onClick={() => onSelect(f.path)}>
            <span className="wtd-status mono" data-status={f.status} title={fileStatusText(f.status)}>{f.status}</span>
            <span className="sr-only">{fileStatusText(f.status)}</span>
            <span className="wtd-path mono"><bdi>{f.path}</bdi></span>
            <span className="wtd-count mono">
              {f.binary ? t("ikili", "binary") : (
                <>
                  {f.additions != null && <span className="wtd-plus">+{f.additions}</span>}
                  {f.deletions != null && <span className="wtd-minus">-{f.deletions}</span>}
                </>
              )}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function DiffBody({ data, onNote }: { data: DiffData; onNote(target: NoteTarget): void }) {
  const rows = useMemo(() => (data.binary ? [] : parseDiff(data.diff)), [data]);
  return (
    <>
      {data.truncated && (
        <p className="meta wtd-note" role="note">{t("Diff çok büyük: yalnız başı gösteriliyor. Tamamı için terminalde git diff kullan.", "This diff is very large: only the beginning is shown. Use git diff in a terminal for the rest.")}</p>
      )}
      {data.binary ? (
        <p className="meta wtd-note">{t("İkili dosya: metin farkı yok.", "Binary file: no text diff.")}</p>
      ) : rows.length === 0 ? (
        <p className="meta wtd-note">{t("Gösterilecek satır farkı yok.", "No line changes to show.")}</p>
      ) : (
        // Numaraya tıklamak o satıra not açar (klavyede: "Dosyaya not"). Binlerce satırda tek dinleyici.
        <div className="wtd-lines mono" onClick={(e) => {
          const cell = (e.target as HTMLElement).closest<HTMLElement>(".wtd-no");
          const target = cell && lineTarget(data.path, rows[Number(cell.parentElement?.dataset.i)]);
          if (target) onNote(target);
        }}>
          {rows.map((r, i) => (
            <div key={i} className="wtd-line" data-kind={r.kind} data-i={i}>
              {/* Numaralar CSS ile basılır: satırlar seçilip kopyalanınca metne karışmaz. */}
              <span className="wtd-no" data-n={r.oldNo ?? ""} />
              <span className="wtd-no" data-n={r.newNo ?? ""} />
              <span className="wtd-sign">{SIGN[r.kind]}</span>
              <span className="wtd-text">{r.kind === "note" && r.text === LINK_NOTE ? t(LINK_NOTE, "(link: not shown)") : r.text}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

/** Hazır istemi bu klasördeki ajana gönderir; ajan yoksa ya da istenirse panoya kopyalar. */
function AskAgent({ w, terminalId, prompt, label }: { w: WorktreeInfo; terminalId?: string; prompt: string; label: string }) {
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; bad: boolean } | null>(null);
  const agent = agentIn(w, terminals, agents, terminalId);
  const send = async () => {
    if (!agent) return;
    setBusy(true);
    const result = await sendToAgent(agent, prompt);
    setBusy(false);
    const problem = sendProblem(result);
    setStatus({ bad: problem !== null, text: problem ?? (result === "queued" ? t("Ajan çalışıyor; istem sıraya alındı.", "The agent is working; the prompt is queued.") : t("Ajana gönderildi.", "Sent to the agent.")) });
  };
  return (
    <>
      {agent && <Button disabled={busy} onClick={() => void send()}>{label}</Button>}
      <Button variant={agent ? "ghost" : "default"} onClick={() => {
        void copyText(prompt).then((ok) => setStatus({ bad: !ok, text: ok
          ? t("Kopyalandı. Bu worktree'deki ajana yapıştır.", "Copied. Paste it to the agent in this worktree.")
          : t("Panoya kopyalanamadı.", "Could not copy to the clipboard.") }));
      }}>{t("İstemi kopyala", "Copy prompt")}</Button>
      {status && <span className={status.bad ? "meta error-text" : "meta faint"} role={status.bad ? "alert" : "status"}>{status.text}</span>}
    </>
  );
}

/** Verilen terminallerden kaçında ajan açık? */
function openAgents(terminals: readonly string[]): number {
  const { agents, terminals: all } = useStore.getState();
  return terminals.filter((id) => {
    const state = agentForTerminal(agents, id)?.state;
    // Yeni açılmış, henüz yazılmamış ajanın oturumu bilinmez; süreci bilinir.
    if (state === undefined) return Boolean(all.find((x) => x.id === id)?.agent);
    return state !== undefined && state !== "ended" && state !== "interrupted";
  }).length;
}

/** Ana dala birleştirme ya da ana dalı worktree'ye alma: önce onay satırı, sonra sonuç. Denetimleri daemon yineler; push
 *  yapılmaz, çakışırsa geri alınır. */
function MergeAction({ projectId, w, base, count, why, hideWhy = false, update = false, agents = 0, checkFailed = false, onDone }: {
  projectId: string; w: WorktreeInfo; base: string; count: number; why: string; hideWhy?: boolean; update?: boolean; agents?: number; checkFailed?: boolean; onDone(commits: number): void;
}) {
  const [step, setStep] = useState<"idle" | "ask" | "busy">("idle");
  const [error, setError] = useShownError();
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const run = async () => {
    setStep("busy");
    setError("");
    try {
      const res = await mergeWorktree(projectId, w.id, base, update ? "from_base" : "into_base");
      if (res.state === "done") { onDone(res.commits ?? count); return; }
      setError((update ? updateRefusal : mergeRefusal)(res, base));
    } catch (e) {
      setError((e as Error).message || t("Birleştirilemedi.", "Could not merge."));
    }
    if (alive.current) setStep("idle");
  };
  return (
    <div className="wtd-act">
      {step === "idle" ? (
        <>
          <Button disabled={Boolean(why)} onClick={() => { setError(""); setStep("ask"); }}>
            {update ? t(`${base} dalındaki yenilikleri al`, `Update from ${base}`) : t(`${base} dalına birleştir`, `Merge into ${base}`)}
          </Button>
          {why && !hideWhy && <span className="meta faint">{why}</span>}
        </>
      ) : (
        <>
          <span className="meta">{update
            ? t(`${base} dalından ${count} commit bu worktree'nin dalına eklenir (git merge). Burada çalışan ajan varsa dosyaları değişir.`,
              `${count === 1 ? "1 commit" : `${count} commits`} from ${base} will be added to this worktree's branch (git merge). If an agent is working here, its files will change.`)
            : t(`${count} commit ana klasördeki ${base} dalına eklenir (git merge). Uzak depoya gönderilmez.`,
              `${count === 1 ? "1 commit is" : `${count} commits are`} added to ${base} in the main folder (git merge). Nothing is pushed.`)}
            {!update && agents > 0 && <>{" "}<strong>{t(`Ana klasörde ${agents} ajan açık: çalıştığı dosyalar altında değişir.`,
              agents === 1 ? "1 agent is open in the main folder: its files will change under it." : `${agents} agents are open in the main folder: their files will change under them.`)}</strong></>}
            {!update && checkFailed && <>{" "}<strong>{t("Son kontrol başarısız oldu.", "The last check failed.")}</strong></>}</span>
          <Button variant="ghost" disabled={step === "busy"} onClick={() => setStep("idle")}>{t("Vazgeç", "Cancel")}</Button>
          <Button variant="primary" disabled={step === "busy"} onClick={() => void run()}>{step === "busy" ? t("Birleştiriliyor", "Merging") : update ? t("Al", "Update") : t("Birleştir", "Merge")}</Button>
        </>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </div>
  );
}

const CHECK_POLL_MS = 1500;
const CHECK_MAX = 500;

/** Birleştirmeden önce projenin kendi komutu (test, lint, derleme) bu worktree'de koşar. Komut proje başına saklanır; koşu
 *  daemon'da sürer, pencere kapanıp açılınca sonuç yine görünür. Düşen kontrol birleştirmeyi engellemez, yalnız uyarır. */
function CheckAction({ projectId, w, terminalId, onResult }: {
  projectId: string; w: WorktreeInfo; terminalId?: string; onResult(failed: boolean): void;
}) {
  const checks = useStore((s) => s.settings[WORKTREE_CHECKS_KEY]);
  const saved = readChecks({ [WORKTREE_CHECKS_KEY]: checks })[projectId] ?? "";
  const [draft, setDraft] = useState<string | null>(null); // null: düzenlenmiyor
  const [res, setRes] = useState<WorktreeCheckResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  const report = useRef(onResult);
  useEffect(() => { report.current = onResult; });
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const show = (r: WorktreeCheckResult) => {
    if (!alive.current) return;
    setRes(r);
    setError("");
    report.current(r.state === "done" && !r.ok && !r.stopped);
  };
  const ask = async (action: "run" | "stop", command: string | null = null) => {
    try { show(await checkWorktree(projectId, w.id, action, command)); }
    catch (e) { if (alive.current) setError((e as Error).message || t("Kontrol başlatılamadı.", "Could not start the check.")); }
  };
  const running = res?.state === "running";
  // Pencere açılınca bir kez, koşu sürerken aralıklı sorulur; okunamazsa sessiz kalır (kullanıcı bir şey istemedi).
  useEffect(() => {
    const look = async () => {
      try { show(await checkWorktree(projectId, w.id, "status")); } catch { /* bağlantı koptu: sonraki yoklama dener */ }
    };
    if (!running) { void look(); return; }
    const timer = setInterval(() => void look(), CHECK_POLL_MS);
    return () => clearInterval(timer);
  }, [running, projectId, w.id]);
  const run = async (command: string) => {
    setBusy(true);
    await ask("run", command);
    if (alive.current) setBusy(false);
  };
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const command = (draft ?? "").trim();
    const others = Object.entries(readChecks(useStore.getState().settings)).filter(([id]) => id !== projectId);
    setBusy(true);
    try {
      await setSetting(WORKTREE_CHECKS_KEY, Object.fromEntries(command ? [...others, [projectId, command]] : others));
      if (alive.current) { setDraft(null); setError(""); }
    } catch (err) {
      if (alive.current) setError((err as Error).message || t("Komut kaydedilemedi.", "Could not save the command."));
    }
    if (alive.current) setBusy(false);
  };
  if (draft !== null) {
    return (
      <form className="wtd-act wtd-commit" onSubmit={(e) => void save(e)}>
        <input className="input mono" value={draft} maxLength={CHECK_MAX} autoFocus placeholder="npm test" onChange={(e) => setDraft(e.target.value)}
          aria-label={t("Birleştirmeden önce çalışacak komut", "Command to run before merging")} />
        <Button type="button" variant="ghost" onClick={() => { setDraft(null); setError(""); }}>{t("Vazgeç", "Cancel")}</Button>
        <Button type="submit" variant="primary" disabled={busy || (!draft.trim() && !saved)}>{t("Kaydet", "Save")}</Button>
        <span className="meta faint">{t("Bu projenin bütün worktree'lerinde kullanılır. Yalnız sen düğmeye basınca, worktree klasöründe çalışır.",
          "Used for all worktrees of this project. It runs only when you press the button, in the worktree folder.")}</span>
        {error && <span className="meta error-text" role="alert">{error}</span>}
      </form>
    );
  }
  const failed = res?.state === "done" && !res.ok && !res.stopped;
  return (
    <div className="wtd-act">
      {saved ? (
        <>
          {running ? <Button onClick={() => void ask("stop")}>{t("Kontrolü durdur", "Stop the check")}</Button>
            : <Button disabled={busy} onClick={() => void run(saved)}>{t("Kontrolü çalıştır", "Run the check")}</Button>}
          <span className="meta mono faint">{saved}</span>
          {!running && <Button variant="ghost" onClick={() => setDraft(saved)}>{t("Komutu değiştir", "Change command")}</Button>}
        </>
      ) : (
        <Button variant="ghost" onClick={() => setDraft("")}>{t("Birleştirmeden önce çalışacak kontrol ekle", "Add a check to run before merging")}</Button>
      )}
      {running && <span className="meta" role="status">{t("Kontrol çalışıyor. Pencereyi kapatabilirsin.", "The check is running. You can close this window.")}</span>}
      {res?.state === "done" && <span className={failed ? "meta error-text" : "meta"} role={failed ? "alert" : "status"}>{checkText(res)}</span>}
      {failed && res.output && <AskAgent key={res.finished_at ?? 0} w={w} terminalId={terminalId} prompt={checkFixPrompt(res.command ?? saved, res.output)}
        label={t("Ajana düzelttir", "Let the agent fix it")} />}
      {res?.state === "done" && res.output && (
        <details className="wtd-check-out"><summary className="meta">{t("Çıktının sonu", "End of the output")}</summary><pre className="mono">{res.output}</pre></details>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </div>
  );
}

const MESSAGE_MAX = 2000;
/** Yazılan commit mesajı (klasör → metin): kapsam değişince ya da pencere kapanınca kaybolmaz; yalnız bellekte. */
const commitDrafts = new Map<string, string>();

/** Listede görünen dosyaların hepsini tek commit yapar. Liste daemon'da değiştiyse commit olmaz, liste yenilenir. */
function CommitAction({ projectId, w, terminalId, files, onDone, onStale }: {
  projectId: string; w: WorktreeInfo; terminalId?: string; files: WorktreeFile[]; onDone(n: number): void; onStale(): void;
}) {
  const [message, setMessage] = useState(() => commitDrafts.get(w.path) ?? "");
  const write = (text: string) => {
    if (text) commitDrafts.set(w.path, text); else commitDrafts.delete(w.path);
    setMessage(text);
  };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useShownError();
  const [refused, setRefused] = useState(""); // git'in ret satırı (kanca)
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const secrets = secretLooking(files.filter((f) => f.status !== "D").map((f) => f.path));
  const conflicted = files.some((f) => f.status === "U");
  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || conflicted || !message.trim()) return;
    setBusy(true);
    setError("");
    setRefused("");
    try {
      const res = await commitWorktree(projectId, w.id, message.trim(), files.map((f) => f.path));
      if (res.state === "done") {
        // Pencere bu arada kapanıp yeni mesaj yazıldıysa o silinmez.
        if (commitDrafts.get(w.path) === message) commitDrafts.delete(w.path);
        if (alive.current) setMessage("");
        onDone(res.files ?? files.length);
      } else {
        setError(commitRefusal(res));
        if (!alive.current) return;
        setRefused(res.reason === "failed" ? res.detail ?? "" : "");
        if (res.reason === "changed" || res.reason === "nothing") onStale();
      }
    } catch (err) {
      setError((err as Error).message || t("Commit yapılamadı.", "Could not commit."));
    }
    if (alive.current) setBusy(false);
  };
  return (
    <form className="wtd-act wtd-commit" onSubmit={(e) => void run(e)}>
      <input type="text" className="input" value={message} maxLength={MESSAGE_MAX} disabled={busy} autoComplete="off"
        aria-label={t("Commit mesajı", "Commit message")} placeholder={t("Commit mesajı: ne değişti?", "Commit message: what changed?")}
        onChange={(e) => write(e.target.value)} />
      <Button type="submit" disabled={busy || conflicted || !message.trim()}>
        {busy ? t("Commit'leniyor", "Committing") : t(`${files.length} dosyayı commit'le`, files.length === 1 ? "Commit 1 file" : `Commit ${files.length} files`)}
      </Button>
      {conflicted && (
        <>
          <span className="meta">{t("Önce çakışmayı çöz.", "Resolve the conflicts first.")}</span>
          <AskAgent w={w} terminalId={terminalId} prompt={unmergedPrompt(files.filter((f) => f.status === "U").map((f) => f.path))}
            label={t("Çakışmayı ajana çözdür", "Let the agent resolve the conflicts")} />
        </>
      )}
      {secrets.length > 0 && (
        <span className="meta" role="note">
          {t("Şifre ya da anahtar içerebilir:", "May contain a password or key:")} <span className="mono">{secrets.slice(0, 3).join(", ")}{secrets.length > 3 ? " …" : ""}</span>
        </span>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
      {refused && <AskAgent key={refused} w={w} terminalId={terminalId} prompt={commitFixPrompt(refused)} label={t("Ajana düzelttir", "Let the agent fix it")} />}
    </form>
  );
}

export function WorktreeDiffDialog({ projectId, w, terminalId, onClose, onMerged, onRemove }: {
  projectId: string; w: WorktreeInfo; terminalId?: string; onClose(): void; onMerged?(): void; onRemove?(): void;
}) {
  // Temiz ama commit'li worktree'de çalışma klasörü boş olurdu: doğrudan dalın değişiklikleriyle açılır.
  const [scope, setScope] = useState<WorktreeScope>(!w.is_main && w.changed === 0 ? "branch" : "work");
  const [round, setRound] = useState(0);
  const [files, setFiles] = useState<FilesState | null>(null);
  const [picked, setPicked] = useState("");
  const [diff, setDiff] = useState<DiffState | null>(null);
  const [loading, setLoading] = useState(true);
  const [base, setBase] = useState("");
  const [merge, setMerge] = useState<MergePreview | null>(null);
  const [act, setAct] = useState<{ base: string; ahead: number; why: string; agents: number } | null>(null);
  const [pull, setPull] = useState<{ base: string; behind: number; why: string } | null>(null);
  const [merged, setMerged] = useState("");
  const [finished, setFinished] = useState(false); // dal ana dala geçti: worktree silinebilir
  const [baseBranch, setBaseBranch] = useState("");
  const [checkFailed, setCheckFailed] = useState(false);
  const [noteOn, setNoteOn] = useState<NoteTarget | null>(null);
  const [notes, setNotes] = useState(() => readNotes(w.path));
  const pane = useRef<HTMLDivElement>(null);

  // Pencere açıkken klasördeki ajan bir tur bitirdiyse görünen liste eskimiştir. Kendiliğinden değişmez: kullanıcı o an
  // gördüğü dosyaları commit'liyor olabilir.
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const agent = agentIn(w, terminals, agents, terminalId);
  const turn = agent ? `${agent.session_id} ${agent.turns_done ?? 0}` : "";
  const [seenTurn, setSeenTurn] = useState(turn);
  const outdated = turn !== "" && turn !== seenTurn && composerState(agent) === "ready";
  const refresh = () => { setSeenTurn(turn); setLoading(true); setRound((r) => r + 1); };
  const changeScope = (s: WorktreeScope) => {
    if (s === scope) return;
    setScope(s);
    setLoading(true);
  };

  useEffect(() => {
    let off = false;
    worktreeFiles(projectId, w.id, scope)
      .then((data) => { if (!off) setFiles({ scope, data, error: "" }); })
      .catch((e: Error) => {
        // Eldeki liste silinmez (bağlantı koptuğunda okunan diff kaybolmasın); yalnız hata eklenir.
        if (!off) setFiles((old) => ({ scope, data: old?.scope === scope ? old.data : null, error: e.message || t("Dosya listesi alınamadı", "Could not load the file list") }));
      })
      .finally(() => { if (!off) setLoading(false); });
    return () => { off = true; };
  }, [projectId, w.id, scope, round]);

  useEffect(() => {
    if (w.is_main) return;
    let off = false;
    worktreeOverview(projectId, true)
      .then((o) => {
        const me = o.items.find((i) => i.info.id === w.id);
        if (off || !me) return;
        const from = o.base_branch ?? "HEAD";
        setBase(me.ahead == null || me.behind == null ? from
          : t(`${from} dalına göre ${me.ahead} önde, ${me.behind} geride`, `${me.ahead} ahead, ${me.behind} behind ${from}`));
        setMerge(mergePreview(me, from));
        setBaseBranch(o.base_branch ?? "");
        const block = mergeBlock(me);
        const from_ = updateBlock(me);
        setPull(o.base_branch && from_.show ? { base: o.base_branch, behind: me.behind ?? 0, why: from_.why } : null);
        setAct(o.base_branch && block.show ? { base: o.base_branch, ahead: me.ahead ?? 0, why: block.why,
          agents: openAgents(o.items.find((i) => i.info.is_main)?.info.terminals ?? []) } : null);
      })
      .catch(() => { /* yalnız ek bilgi: dosya listesi zaten kendi hatasını gösterir */ });
    return () => { off = true; };
  }, [projectId, w.id, w.is_main, round]);

  const list = files?.scope === scope ? files.data?.files ?? [] : [];
  const selected = list.some((f) => f.path === picked) ? picked : list[0]?.path ?? "";
  // `files` nesnesi anahtarın parçası: yenileyince aynı dosyanın diff'i de tazelenir.
  const key = selected ? `${scope}\0${selected}` : "";
  useEffect(() => {
    if (!key) return;
    let off = false;
    const timer = setTimeout(() => {
      worktreeDiff(projectId, w.id, scope, selected)
        .then((data) => { if (!off) setDiff({ key, data, error: "" }); })
        .catch((e: Error) => { if (!off) setDiff((old) => ({ key, data: old?.key === key ? old.data : null, error: e.message || t("Diff alınamadı", "Could not load the diff") })); });
    }, DIFF_DELAY_MS);
    return () => { off = true; clearTimeout(timer); };
  }, [projectId, w.id, scope, selected, key, files]);
  useEffect(() => { pane.current?.scrollTo?.(0, 0); }, [key]);

  const current = diff?.key === key ? diff : null;
  const listError = files?.scope === scope ? files.error : "";
  return (
    <Dialog open onClose={onClose} className="wtd-dialog" title={t(`Değişiklikler: ${wtTitle(w)}`, `Changes: ${wtTitle(w)}`)}>
      <div className="wtd-bar">
        {!w.is_main && (
          <Segmented<WorktreeScope> label={t("Kapsam", "Scope")} value={scope} onChange={changeScope}
            options={[{ id: "work", label: t("Commit'lenmemiş", "Uncommitted") }, { id: "branch", label: t("Dalın commit'leri", "Branch commits") }]} />
        )}
        <span className="meta faint wtd-base">{base}</span>
        {selected && <Button variant="ghost" title={t("Satıra not için satır numarasına tıkla", "Click a line number to note a line")}
          onClick={() => setNoteOn({ path: selected, line: null, removed: false, code: "" })}>{t("Dosyaya not", "Note on file")}</Button>}
        <Button variant={outdated ? "default" : "ghost"} disabled={loading} onClick={refresh}>{loading ? t("Okunuyor", "Reading")
          : outdated ? t("Ajan bitirdi, yenile", "The agent finished, refresh") : t("Yenile", "Refresh")}</Button>
        <Button variant="ghost" onClick={onClose}>{t("Kapat", "Close")}</Button>
      </div>
      {merge && (
        <p className="meta wtd-note wtd-merge" data-conflict={merge.files.length > 0 || undefined} role="note">
          {merge.text}
          {merge.files.length > 0 && <span className="mono">{" "}{merge.files.slice(0, MERGE_SHOWN).join(", ")}{merge.files.length > MERGE_SHOWN ? " …" : ""}</span>}
        </p>
      )}
      {merge && merge.files.length > 0 && baseBranch && (
        <div className="wtd-act">
          <AskAgent key={`${baseBranch}\0${merge.files.join("\0")}`} w={w} terminalId={terminalId} prompt={conflictPrompt(baseBranch, merge.files)}
            label={t("Çakışmayı ajana çözdür", "Let the agent resolve the conflicts")} />
        </div>
      )}
      {!w.is_main && !w.missing && <CheckAction projectId={projectId} w={w} terminalId={terminalId} onResult={setCheckFailed} />}
      {act && (
        <MergeAction key={act.base} projectId={projectId} w={w} base={act.base} count={act.ahead} why={act.why} agents={act.agents} checkFailed={checkFailed}
          onDone={(n) => {
            setMerged(t(`${n} commit ${act.base} dalına birleştirildi. Worktree artık gerekmiyorsa listeden silebilirsin.`,
              `${n === 1 ? "1 commit" : `${n} commits`} merged into ${act.base}. If you no longer need this worktree, you can remove it from the list.`));
            setAct(null);
            setFinished(true);
            onMerged?.();
            refresh();
          }} />
      )}
      {pull && (
        <MergeAction key={`al-${pull.base}`} projectId={projectId} w={w} base={pull.base} count={pull.behind} why={pull.why} hideWhy={Boolean(act?.why)} update
          onDone={(n) => {
            setMerged(t(`${pull.base} dalından ${n} commit bu dala alındı.`, `${n === 1 ? "1 commit" : `${n} commits`} from ${pull.base} added to this branch.`));
            setPull(null);
            onMerged?.();
            refresh();
          }} />
      )}
      {files?.scope === "work" && scope === "work" && list.length > 0 && w.branch && !files.data?.truncated && (
        <CommitAction projectId={projectId} w={w} terminalId={terminalId} files={list} onStale={refresh}
          onDone={(n) => {
            setFinished(false);
            setMerged(t(`${n} dosya ${w.branch} dalına commit'lendi. Uzak depoya gönderilmedi.`, `${n === 1 ? "1 file" : `${n} files`} committed to ${w.branch}. Nothing was pushed.`));
            onMerged?.();
            refresh();
          }} />
      )}
      <ReviewNotes w={w} terminalId={terminalId} target={noteOn} notes={notes} onTarget={setNoteOn}
        onNotes={(n) => { writeNotes(w.path, n); setNotes(n); }} />
      {merged && (
        <div className="wtd-act">
          <span className="meta" role="status">{merged}</span>
          {finished && onRemove && list.length === 0 && <Button onClick={onRemove}>{t("Worktree'yi sil", "Remove worktree")}</Button>}
        </div>
      )}
      {listError && <p className="meta error-text wtd-note" role="alert">{listError}</p>}
      {list.length === 0 ? (
        !listError && (
          <p className="meta wtd-note" role="status">
            {files?.scope !== scope ? t("Okunuyor", "Reading")
              : scope === "work" ? t("Commit'lenmemiş değişiklik yok.", "No uncommitted changes.")
                : t("Bu dalda ana daldan farklı commit yok.", "This branch has no commits that differ from the main branch.")}
          </p>
        )
      ) : (
        <div className="wtd-split">
          <div className="wtd-side">
            <span className="section-label" role="status">
              {t(`${list.length}${files?.data?.truncated ? "+" : ""} dosya`, `${list.length}${files?.data?.truncated ? "+" : ""} files`)}
            </span>
            <FileList files={list} selected={selected} onSelect={setPicked} />
            {files?.data?.truncated && <span className="meta faint">{t("Liste kesildi: ilk dosyalar gösteriliyor.", "List cut: showing the first files.")}</span>}
          </div>
          <div className="wtd-pane" role="region" aria-label={t(`${selected} farkı`, `Diff of ${selected}`)} tabIndex={0} ref={pane}
            aria-busy={!current}>
            {current?.error && <p className="meta error-text wtd-note" role="alert">{current.error}</p>}
            {current?.data ? <DiffBody data={current.data} onNote={setNoteOn} />
              : !current && <p className="meta faint wtd-note">{t("Okunuyor", "Reading")}</p>}
          </div>
        </div>
      )}
    </Dialog>
  );
}
