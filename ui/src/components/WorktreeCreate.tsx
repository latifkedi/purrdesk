// Yeni worktree formu: dal adı + taban dal. Klasörü daemon seçer; ad burada düzeltilmez, kuralı daemon uygular.
import { useEffect, useRef, useState } from "react";
import { createWorktree, worktreeBranches } from "../app/actions";
import { t } from "../lib/dil";
import type { WorktreeBranches } from "../lib/protocol.gen";
import { useShownError } from "../lib/useShownError";
import { createRefusal } from "../lib/worktrees";
import { Button, Dialog } from "./ui";

export interface WorktreeLinks { linked: string[]; skipped: string[]; copied: string[]; notCopied: string[] }

export function WorktreeCreateDialog({ projectId, onClose, onCreated }: {
  projectId: string; onClose(): void; onCreated(branch: string, worktreeId: string | null, links: WorktreeLinks): void;
}) {
  const [branch, setBranch] = useState("");
  const [base, setBase] = useState("");
  const [linkDeps, setLinkDeps] = useState(false);
  const [copyEnv, setCopyEnv] = useState(false);
  const [list, setList] = useState<WorktreeBranches | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useShownError();
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    worktreeBranches(projectId)
      .then((b) => { if (alive.current) setList(b); })
      .catch((e: Error) => { if (alive.current) setError(e.message || t("Dal listesi alınamadı", "Could not load the branches")); });
    return () => { alive.current = false; };
  }, [projectId, setError]);

  const name = branch.trim();
  const submit = async () => {
    if (!name || busy) return;
    setError("");
    setBusy(true);
    try {
      const res = await createWorktree(projectId, name, base || null, linkDeps, copyEnv);
      if (res.state !== "done") setError(createRefusal(res));
      else if (alive.current) onCreated(name, res.worktree_id ?? null, { linked: res.linked ?? [], skipped: res.link_skipped ?? [], copied: res.copied ?? [], notCopied: res.copy_skipped ?? [] });
    } catch (e) {
      setError((e as Error).message || t("Worktree oluşturulamadı.", "Could not create the worktree."));
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const main = list?.default ?? null;
  return (
    <Dialog open onClose={onClose} title={t("Yeni worktree", "New worktree")}>
      <form className="dialog-root" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div className="dialog-body stack">
          <label className="wtc-field">
            <span>{t("Yeni dalın adı", "New branch name")}</span>
            <input className="input mono" value={branch} maxLength={120} spellCheck={false} autoComplete="off" disabled={busy}
              placeholder={t("ör. ozellik/arama", "e.g. feature/search")} onChange={(e) => setBranch(e.target.value)} />
          </label>
          <label className="wtc-field">
            <span>{t("Şu daldan başla", "Start from")}</span>
            <select className="select" value={base} disabled={busy || !list} onChange={(e) => setBase(e.target.value)}>
              <option value="">{main ? t(`${main} (ana klasörün dalı)`, `${main} (main folder's branch)`) : t("Ana klasörün şu anki commit'i", "The main folder's current commit")}</option>
              {list?.branches.filter((b) => b !== main).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </label>
          <label className="wtc-check">
            <input type="checkbox" checked={linkDeps} disabled={busy} onChange={(e) => setLinkDeps(e.target.checked)} />
            <span>
              {t("node_modules ve .venv klasörlerini ana klasörden bağla", "Link node_modules and .venv from the main folder")}
              <span className="meta faint">{t("Yeniden kurulum gerekmez, disk harcanmaz. Bu worktree'de paket kurar ya da silersen ana klasör de değişir.", "No reinstall and no extra disk space. If you install or remove packages in this worktree, the main folder changes too.")}</span>
              {linkDeps && <span className="meta error-text" role="alert">{t("Dikkat: burada sen ya da ajan npm ci çalıştırırsa ana klasörün node_modules'ü boşaltılır. Bu dalda paket değişecekse bağlama.", "Careful: if you or an agent runs npm ci here, the main folder's node_modules is emptied. Don't link if packages will change on this branch.")}</span>}
            </span>
          </label>
          <label className="wtc-check">
            <input type="checkbox" checked={copyEnv} disabled={busy} onChange={(e) => setCopyEnv(e.target.checked)} />
            <span>
              {t(".env dosyalarını kopyala", "Copy .env files")}
              <span className="meta faint">{t("Git'in yok saydığı .env dosyaları ve depodaki .worktreeinclude listesine uyanlar kopyalanır. Sonradan yapılan değişiklikler birbirine geçmez.", "Copies .env files ignored by git, plus files matching the repository's .worktreeinclude list. Later changes are not shared between the copies.")}</span>
            </span>
          </label>
          <span className="meta faint">{t("Kod klasöründeki .worktrees altında ayrı bir klasör açılır. Ana klasördeki commit'lenmemiş değişiklikler oraya gelmez.", "A separate folder is created under .worktrees in your code folder. Uncommitted changes in the main folder are not copied.")}</span>
          {busy && <span className="meta" role="status">{t("Oluşturuluyor. Büyük depoda bir dakika sürebilir.", "Creating. This can take up to a minute in a large repository.")}</span>}
          {error && <span className="meta error-text" role="alert">{error}</span>}
        </div>
        <div className="dialog-actions">
          <Button variant="ghost" onClick={onClose}>{busy ? t("Kapat, arkada sürsün", "Close, keep running") : t("Vazgeç", "Cancel")}</Button>
          <Button variant="primary" type="submit" disabled={busy || !name}>{t("Oluştur", "Create")}</Button>
        </div>
      </form>
    </Dialog>
  );
}
