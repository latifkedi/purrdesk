// P34: proje çalışma alanında "Worktree'ler": dal, değişen sayısı, son commit, birleşme, kilit, içindeki terminal.
// "Sil" yalnız daemon'un silinebilir dediği satırda etkindir; onay diyaloğu var, yeniden denetim daemon'da (asla --force).
// Metinler düz metin düğümü. Eski/uyumsuz daemon'da (worktree.list yok) git durumundaki yalın liste gösterilir.
import { useCallback, useEffect, useRef, useState } from "react";
import { listWorktrees, pruneWorktrees, removeWorktree } from "../app/actions";
import { profileUnavailable } from "../lib/accounts";
import type { GitStatus, WorktreeInfo, WorktreeList, WorktreePruneResult } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { keptText, prunable, removedText, removeHint, wtFlags, wtMeta, wtTitle, linkNotes } from "../lib/worktrees";
import { worktreeEngelText } from "../metin/daemon";
import { AGENTS, LaunchButton, useLauncher } from "./Launch";
import { TemplateChips } from "./Templates";
import { Button, Dialog } from "./ui";
import { WorktreeCreateDialog } from "./WorktreeCreate";
import { WorktreeDiffDialog } from "./WorktreeDiff";
import { t, t as L } from "../lib/dil";

type Load = { phase: "loading" } | { phase: "failed" } | { phase: "ready"; data: WorktreeList };

/** Worktree'de açılacak aracı seçtirir (kurulu araçlar; çok hesaplı araçta hesap oku). Satırın altında açılır. */
function OpenWith({ projectId, worktreeId, title, onOpened }: { projectId: string; worktreeId: string; title: string; onOpened(): void }) {
  const profiles = useStore((s) => s.profiles);
  const launcher = useLauncher({ stay: true, worktreeId });
  const usable = AGENTS.filter((a) => profileUnavailable(profiles, a.profile) === null);
  return (
    <div className="wt-open" role="group" aria-label={t(`${title} içinde açılacak araç`, `Tool to open in ${title}`)}>
      {usable.map((a) => (
        <LaunchButton key={a.profile} agent={a} target={{ kind: "project", projectId }} launcher={launcher} variant="chip" onOpened={onOpened} />
      ))}
      {usable.length === 0 && <span className="meta">{t("Kurulu araç bulunamadı. Ayarlar > Araçlar'a bak.", "No installed tool found. See Settings > Tools.")}</span>}
      <TemplateChips target={{ kind: "project", projectId }} worktreeId={worktreeId} stay compact manage={false} onOpened={onOpened} />
      {launcher.error && <span className="meta error-text" role="alert">{launcher.error}</span>}
    </div>
  );
}

function PlainList({ projectId, git, openFor, setOpenFor }: {
  projectId: string; git: GitStatus; openFor: string | null; setOpenFor(id: string | null): void;
}) {
  if (git.worktrees.length === 0) return null;
  return (
    <div className="stack">
      <span className="section-label">{t("Çalışma ağaçları", "Worktrees")} ({git.worktrees.length})</span>
      <ul className="wt-list">
        {git.worktrees.map((w) => (
          <li key={w.id} className="wt-row">
            <span className="wt-info mono meta" title={`${w.branch ?? t("ayrık", "detached")} · ${w.path}`}>{w.branch ?? t("ayrık", "detached")} · {w.path}</span>
            <button type="button" className="btn" aria-expanded={openFor === w.id} onClick={() => setOpenFor(openFor === w.id ? null : w.id)}
              aria-label={t(`${w.branch ?? w.id} için terminal aç`, `Open terminal for ${w.branch ?? w.id}`)}>
              {t("Aç", "Open")}
            </button>
            {openFor === w.id && <OpenWith projectId={projectId} worktreeId={w.id} title={w.branch ?? w.id} onOpened={() => setOpenFor(null)} />}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ConfirmRemove({ w, busy, error, onCancel, onConfirm }: {
  w: WorktreeInfo; busy: boolean; error: string; onCancel(): void; onConfirm(): void;
}) {
  return (
    <Dialog open onClose={busy ? () => undefined : onCancel} title={t("Worktree'yi sil", "Remove worktree")} tone="danger">
      <div className="dialog-body stack">
        <p style={{ margin: 0 }}>
          {t("Silinecek worktree:", "Worktree to remove:")} <b className="mono">{wtTitle(w)}</b>. {t("Dal ana dala birleşmiş, klasör temiz ve kilitsiz; commit'ler ana dalda kalır.", "The branch is merged into the main branch and the folder is clean and unlocked; the commits stay on the main branch.")}
        </p>
        <span className="meta mono wt-path" title={w.path}>{w.path}</span>
        <span className="meta faint">{t("Önce klasördeki bağlantılar (ör. node_modules) ayrılır, sonra", "Links in the folder (such as node_modules) are detached first, then")} <span className="mono">git worktree remove</span>{t(" ve birleşmiş dal için ", " runs, and for a merged branch ")}
          <span className="mono">git branch -d</span>{t(" çalışır. Zorla silme yok.", ". Nothing is force-deleted.")}</span>
        {error && <span className="meta error-text" role="alert">{error}</span>}
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" disabled={busy} onClick={onCancel}>{t("Vazgeç", "Cancel")}</Button>
        <button type="button" className="btn" data-variant="danger" disabled={busy} onClick={onConfirm}>{busy ? t("Siliniyor", "Removing") : t("Sil", "Remove")}</button>
      </div>
    </Dialog>
  );
}

/** Onay ve sonuç aynı pencerede: korunan kayıtların nedeni okunmadan kaybolmasın. Liste pencere açılırken sabitlenir. */
function PruneDialog({ projectId, items, onClose }: { projectId: string; items: WorktreeInfo[]; onClose(): void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<WorktreePruneResult | null>(null);
  const names = new Map(items.map((w) => [w.id, wtTitle(w)]));
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      setResult(await pruneWorktrees(projectId, items.map((w) => w.id)));
    } catch (e) {
      setError((e as Error).message || t("Temizlenemedi", "Could not clean up"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open onClose={busy ? () => undefined : onClose} title={t("Eksik kayıtları temizle", "Clean up missing entries")}>
      <div className="dialog-body stack">
        {result ? (
          <>
            <span role="status">{t(`${result.removed} kayıt temizlendi.`, `Entries cleaned up: ${result.removed}.`)}</span>
            {result.kept.length > 0 && <span className="meta">{t("Korunanlar:", "Kept:")}</span>}
          </>
        ) : (
          <span>{t("Bu worktree'lerin klasörü diskte yok. Yalnız git'teki kayıtları silinir; dallar ve commit'ler kalır.", "The folders of these worktrees are gone from disk. Only their git entries are removed; branches and commits stay.")}</span>
        )}
        {(!result || result.kept.length > 0) && (
          <ul className="wtp-list">
            {result
              ? result.kept.map((k) => <li key={k.worktree_id}><span className="mono">{names.get(k.worktree_id) ?? k.branch ?? k.worktree_id}</span><span className="meta">{keptText(k.reason)}</span></li>)
              : items.map((w) => <li key={w.id}><span className="mono">{wtTitle(w)}</span><span className="meta mono wt-path" title={w.path}>{w.path}</span></li>)}
          </ul>
        )}
        {result?.still_locked && <span className="meta error-text" role="alert">{t("Korunan bir kaydın geçici kilidi kaldırılamadı. Terminalde git worktree unlock çalıştır.", "A temporary lock on a kept entry could not be removed. Run git worktree unlock in a terminal.")}</span>}
        {error && <span className="meta error-text" role="alert">{error}</span>}
      </div>
      <div className="dialog-actions">
        {result ? <Button variant="primary" onClick={onClose}>{t("Kapat", "Close")}</Button> : (
          <>
            <Button variant="ghost" disabled={busy} onClick={onClose}>{t("Vazgeç", "Cancel")}</Button>
            <button type="button" className="btn" data-variant="danger" disabled={busy} onClick={() => void run()}>{busy ? t("Temizleniyor", "Cleaning up") : t("Kayıtları temizle", "Clean up entries")}</button>
          </>
        )}
      </div>
    </Dialog>
  );
}

export function WorktreeSection({ projectId, git }: { projectId: string; git: GitStatus }) {
  const terminals = useStore((s) => s.terminals);
  const titles = new Map(terminals.map((t) => [t.id, t.title]));
  const now = useNow(30_000);
  const [load, setLoad] = useState<Load>({ phase: "loading" });
  // Yalın listeyle ortak: tam liste gelince açık seçim kapanmasın.
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<WorktreeInfo | null>(null);
  const [creating, setCreating] = useState(false);
  const [pruning, setPruning] = useState<WorktreeInfo[] | null>(null);
  const [diffOf, setDiffOf] = useState<WorktreeInfo | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState("");
  const [notice, setNotice] = useState("");
  const seq = useRef(0);

  // Git durumu ya da terminal listesi değişince yeniden okunur (daemon git yoklaması zaten sınırlı).
  const sig = `${git.branch ?? ""}|${git.changed}|${git.worktrees.map((w) => w.id).join(",")}|${terminals.map((t) => `${t.id}${t.status}`).join(",")}`;
  const reload = useCallback(() => {
    const mine = ++seq.current;
    listWorktrees(projectId)
      .then((data) => {
        if (mine !== seq.current) return;
        if (typeof data?.available !== "boolean" || !Array.isArray(data.items)) throw new Error(L("beklenmeyen yanıt", "unexpected response"));
        setLoad({ phase: "ready", data });
      })
      .catch(() => { if (mine === seq.current) setLoad((l) => (l.phase === "ready" ? l : { phase: "failed" })); });
  }, [projectId]);
  useEffect(() => {
    reload(); // sig bilinçli bağımlılık: değişince yeniden oku (proje değişince bileşen key ile sıfırlanır)
  }, [sig, reload]);

  if (load.phase !== "ready") return <PlainList projectId={projectId} git={git} openFor={openFor} setOpenFor={setOpenFor} />;
  if (!load.data.available) return null; // git yok / depo değil: bölüm gizli
  const { items, truncated } = load.data;
  const gone = prunable(items);

  const doRemove = async () => {
    if (!confirm) return;
    setRemoving(true);
    setRemoveError("");
    try {
      const res = await removeWorktree(projectId, confirm.id);
      setNotice(removedText(res));
      setConfirm(null);
      reload();
    } catch (e) {
      setRemoveError((e as Error).message || t("Silinemedi", "Could not remove"));
      reload();
    } finally {
      setRemoving(false);
    }
  };

  return (
    <div className="stack wt-section" aria-label={t("Worktree'ler", "Worktrees")} role="group">
      <div className="wt-bar">
        <span className="section-label">{t("Worktree'ler", "Worktrees")} ({items.length}{truncated ? "+" : ""})</span>
        <span className="wt-actions">
          <Button variant="ghost" onClick={reload} aria-label={t("Worktree listesini yenile", "Refresh the worktree list")}>{t("Yenile", "Refresh")}</Button>
          <Button onClick={() => setCreating(true)}>{t("Yeni worktree", "New worktree")}</Button>
        </span>
      </div>
      <ul className="wt-list wt-rich">
        {items.map((w) => {
          const title = wtTitle(w);
          return (
            <li key={w.id} className="wt-item" data-main={w.is_main} data-removable={w.removable}>
              <div className="wt-head">
                <span className="wt-name mono" title={`${title} · ${w.path}`}>{title}</span>
                <span className="wt-actions">
                  <button type="button" className="btn" disabled={w.missing || w.prunable} aria-expanded={openFor === w.id}
                    aria-label={t(`${title} için terminal aç`, `Open terminal for ${title}`)} onClick={() => setOpenFor(openFor === w.id ? null : w.id)}>
                    {t("Aç", "Open")}
                  </button>
                  <button type="button" className="btn" data-variant="ghost" disabled={w.missing || w.prunable}
                    aria-label={t(`${title} değişikliklerini göster`, `Show changes in ${title}`)} onClick={() => setDiffOf(w)}>
                    {t("Değişiklikler", "Changes")}
                  </button>
                  {!w.is_main && (
                    <button type="button" className="btn" data-variant="ghost" disabled={!w.removable}
                      aria-label={t(`${title} worktree'sini sil`, `Delete worktree ${title}`)} title={removeHint(w)}
                      onClick={() => { setRemoveError(""); setConfirm(w); }}>
                      {t("Sil", "Remove")}
                    </button>
                  )}
                </span>
              </div>
              {openFor === w.id && !w.missing && <OpenWith projectId={projectId} worktreeId={w.id} title={title} onOpened={() => setOpenFor(null)} />}
              <span className="wt-meta meta">{wtMeta(w, now).join(" · ")}</span>
              <span className="wt-flags">
                {wtFlags(w).map((f) => <span key={f.id} className="wt-flag" data-tone={f.tone}>{f.text}</span>)}
                {w.terminals.map((id) => (
                  <button key={id} type="button" className="wt-flag wt-term" data-tone="info" title={t("Bu terminale git", "Go to this terminal")}
                    onClick={() => useStore.getState().set({ terminalId: id })}>
                    {titles.get(id) ?? id}
                  </button>
                ))}
              </span>
              {!w.is_main && !w.removable && w.blocked_reason && <span className="meta faint wt-why">{worktreeEngelText(w.blocked_reason)}</span>}
            </li>
          );
        })}
      </ul>
      {truncated && <span className="meta faint">{t("Liste kesildi: ilk 100 worktree gösteriliyor.", "List cut: showing the first 100 worktrees.")}</span>}
      {gone.length > 0 && (
        <Button variant="ghost" className="wt-prune" onClick={() => setPruning(gone)}>{t(`Eksik kayıtları temizle (${gone.length})`, `Clean up missing entries (${gone.length})`)}</Button>
      )}
      {notice && <span className="meta wt-notice" role="status">{notice}</span>}
      {creating && (
        <WorktreeCreateDialog projectId={projectId} onClose={() => { setCreating(false); reload(); }}
          onCreated={(branch, id, links) => {
            setCreating(false);
            setOpenFor(id);
            setNotice([
              t(`${branch} için worktree hazır. Açmak için araç seç.`, `The worktree for ${branch} is ready. Pick a tool to open it.`),
              ...linkNotes(links),
            ].join(" "));
            reload();
          }} />
      )}
      {pruning && <PruneDialog projectId={projectId} items={pruning} onClose={() => { setPruning(null); reload(); }} />}
      {diffOf && <WorktreeDiffDialog projectId={projectId} w={diffOf} onClose={() => setDiffOf(null)} onMerged={reload}
        onRemove={() => { setDiffOf(null); setRemoveError(""); setConfirm(items.find((x) => x.id === diffOf.id) ?? diffOf); }} />}
      {confirm && (
        <ConfirmRemove w={confirm} busy={removing} error={removeError}
          onCancel={() => setConfirm(null)} onConfirm={() => void doRemove()} />
      )}
    </div>
  );
}
