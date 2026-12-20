// P34: proje çalışma alanında "Worktree'ler": dal, değişen sayısı, son commit, birleşme, kilit, içindeki terminal.
// "Sil" yalnız daemon'un silinebilir dediği satırda etkindir; onay diyaloğu var, yeniden denetim daemon'da (asla --force).
// Metinler düz metin düğümü. Eski/uyumsuz daemon'da (worktree.list yok) git durumundaki yalın liste gösterilir.
import { useCallback, useEffect, useRef, useState } from "react";
import { listWorktrees, openTerminal, removeWorktree } from "../app/actions";
import type { GitStatus, WorktreeInfo, WorktreeList } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { removeHint, wtFlags, wtMeta, wtTitle } from "../lib/worktrees";
import { Button, Dialog } from "./ui";
import { t } from "../lib/dil";

type Load = { phase: "loading" } | { phase: "failed" } | { phase: "ready"; data: WorktreeList };

function PlainList({ projectId, git }: { projectId: string; git: GitStatus }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const open = async (worktreeId: string) => {
    setError("");
    setBusy(worktreeId);
    try {
      await openTerminal("claude", { kind: "project", projectId }, { stay: true, worktreeId });
    } catch (e) {
      setError((e as Error).message || t("Worktree terminali açılamadı", "Could not open the worktree terminal"));
    } finally {
      setBusy(null);
    }
  };
  if (git.worktrees.length === 0) return null;
  return (
    <div className="stack">
      <span className="section-label">Çalışma ağaçları ({git.worktrees.length})</span>
      <ul className="wt-list">
        {git.worktrees.map((w) => (
          <li key={w.id} className="wt-row">
            <span className="wt-info mono meta" title={`${w.branch ?? "ayrık"} · ${w.path}`}>{w.branch ?? "ayrık"} · {w.path}</span>
            <button type="button" className="btn" disabled={busy !== null} onClick={() => void open(w.id)}
              aria-label={`${w.branch ?? w.id} için terminal aç`}>
              {busy === w.id ? t("Açılıyor", "Opening") : t("Aç", "Open")}
            </button>
          </li>
        ))}
      </ul>
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </div>
  );
}

function ConfirmRemove({ w, busy, error, onCancel, onConfirm }: {
  w: WorktreeInfo; busy: boolean; error: string; onCancel(): void; onConfirm(): void;
}) {
  return (
    <Dialog open onClose={busy ? () => undefined : onCancel} title={t("Worktree'yi sil", "Remove worktree")}>
      <div className="dialog-body stack">
        <p style={{ margin: 0 }}>
          <b className="mono">{wtTitle(w)}</b> worktree'si silinecek. Dal ana dala birleşmiş, klasör temiz ve kilitsiz;
          commit'ler ana dalda kalır.
        </p>
        <span className="meta mono wt-path" title={w.path}>{w.path}</span>
        <span className="meta faint">Önce klasördeki bağlantılar (ör. node_modules) ayrılır, sonra <span className="mono">git worktree remove</span> ve
          birleşmiş dal için <span className="mono">git branch -d</span> çalışır. Zorla silme yok.</span>
        {error && <span className="meta error-text" role="alert">{error}</span>}
      </div>
      <div className="dialog-actions">
        <Button variant="ghost" disabled={busy} onClick={onCancel}>{t("Vazgeç", "Cancel")}</Button>
        <button type="button" className="btn" data-variant="danger" disabled={busy} onClick={onConfirm}>{busy ? "Siliniyor" : "Sil"}</button>
      </div>
    </Dialog>
  );
}

export function WorktreeSection({ projectId, git }: { projectId: string; git: GitStatus }) {
  const terminals = useStore((s) => s.terminals);
  const titles = new Map(terminals.map((t) => [t.id, t.title]));
  const now = useNow(30_000);
  const [load, setLoad] = useState<Load>({ phase: "loading" });
  const [busyOpen, setBusyOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState<WorktreeInfo | null>(null);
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
        if (typeof data?.available !== "boolean" || !Array.isArray(data.items)) throw new Error("beklenmeyen yanıt");
        setLoad({ phase: "ready", data });
      })
      .catch(() => { if (mine === seq.current) setLoad((l) => (l.phase === "ready" ? l : { phase: "failed" })); });
  }, [projectId]);
  useEffect(() => {
    reload(); // sig bilinçli bağımlılık: değişince yeniden oku (proje değişince bileşen key ile sıfırlanır)
  }, [sig, reload]);

  if (load.phase !== "ready") return <PlainList projectId={projectId} git={git} />;
  if (!load.data.available) return null; // git yok / depo değil: bölüm gizli
  const { items, truncated } = load.data;

  const open = async (w: WorktreeInfo) => {
    setError("");
    setBusyOpen(w.id);
    try {
      await openTerminal("claude", { kind: "project", projectId }, { stay: true, worktreeId: w.id });
    } catch (e) {
      setError((e as Error).message || t("Worktree terminali açılamadı", "Could not open the worktree terminal"));
    } finally {
      setBusyOpen(null);
    }
  };
  const doRemove = async () => {
    if (!confirm) return;
    setRemoving(true);
    setRemoveError("");
    try {
      const res = await removeWorktree(projectId, confirm.id);
      setNotice(res.message);
      setConfirm(null);
      reload();
    } catch (e) {
      setRemoveError((e as Error).message || "Silinemedi");
      reload();
    } finally {
      setRemoving(false);
    }
  };

  return (
    <div className="stack wt-section" aria-label="Worktree'ler" role="group">
      <div className="wt-bar">
        <span className="section-label">Worktree'ler ({items.length}{truncated ? "+" : ""})</span>
        <button type="button" className="btn" data-variant="ghost" onClick={reload} aria-label={t("Worktree listesini yenile", "Refresh the worktree list")}>Yenile</button>
      </div>
      <ul className="wt-list wt-rich">
        {items.map((w) => {
          const title = wtTitle(w);
          return (
            <li key={w.id} className="wt-item" data-main={w.is_main} data-removable={w.removable}>
              <div className="wt-head">
                <span className="wt-name mono" title={`${title} · ${w.path}`}>{title}</span>
                <span className="wt-actions">
                  <button type="button" className="btn" disabled={busyOpen !== null || w.missing}
                    aria-label={`${title} için terminal aç`} onClick={() => void open(w)}>
                    {busyOpen === w.id ? t("Açılıyor", "Opening") : t("Aç", "Open")}
                  </button>
                  {!w.is_main && (
                    <button type="button" className="btn" data-variant="ghost" disabled={!w.removable}
                      aria-label={`${title} worktree'sini sil`} title={removeHint(w)}
                      onClick={() => { setRemoveError(""); setConfirm(w); }}>
                      Sil
                    </button>
                  )}
                </span>
              </div>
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
              {!w.is_main && !w.removable && w.blocked_reason && <span className="meta faint wt-why">{w.blocked_reason}</span>}
            </li>
          );
        })}
      </ul>
      {truncated && <span className="meta faint">{t("Liste kesildi: ilk 100 worktree gösteriliyor.", "List cut: showing the first 100 worktrees.")}</span>}
      {notice && <span className="meta wt-notice" role="status">{notice}</span>}
      {error && <span className="meta error-text" role="alert">{error}</span>}
      {confirm && (
        <ConfirmRemove w={confirm} busy={removing} error={removeError}
          onCancel={() => setConfirm(null)} onConfirm={() => void doRemove()} />
      )}
    </div>
  );
}
