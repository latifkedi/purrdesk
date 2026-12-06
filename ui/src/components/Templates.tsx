// P34: başlatma şablonları. Hedefe uyan şablonlar düğme olarak çıkar; "Şablonlar" penceresinde kendi şablonunu ekler/silersin.
// Hazır şablonlar masa.toml'dan gelir (silinemez). Arayüz yol yollamaz: klasörü daemon proje kimliğinden çözer.
import { Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { create } from "zustand";
import { launchTemplate } from "../app/actions";
import { client } from "../app/connection";
import { accountsForTool, defaultAccountId, profileTool } from "../lib/accounts";
import type { LaunchTemplate, TemplateSaveParams, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { LaunchTarget } from "../lib/store";
import { templatesFor } from "../lib/worktrees";
import { Button, Dialog, Icon, restoreDialogFocus } from "./ui";

interface TplState { items: LaunchTemplate[]; loaded: boolean; failed: boolean }

export const useTemplateStore = create<TplState>(() => ({ items: [], loaded: false, failed: false }));

let inflight: Promise<void> | null = null;

/** Şablon listesini bir kez okur (daemon eskiyse sessizce boş kalır). */
export function loadTemplates(force = false): Promise<void> {
  if (!force && useTemplateStore.getState().loaded) return Promise.resolve();
  inflight ??= client.request("template.list", {})
    .then((r) => useTemplateStore.setState(Array.isArray(r?.items) ? { items: r.items, loaded: true, failed: false } : { items: [], loaded: true, failed: true }))
    .catch(() => useTemplateStore.setState({ items: [], loaded: true, failed: true }))
    .finally(() => { inflight = null; });
  return inflight;
}

const WHERE_LABEL: Record<LaunchTemplate["where"], string> = { project: "Seçili projede", chief: "Şef klasöründe" };

export function TemplateManagerBody({
  items,
  profiles,
  onClose,
}: {
  items: LaunchTemplate[];
  profiles: ReturnType<typeof useStore.getState>["profiles"];
  onClose(): void;
}) {
  const [label, setLabel] = useState("");
  const [profile, setProfile] = useState("");
  const [where, setWhere] = useState<LaunchTemplate["where"]>("project");
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const labelRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const usable = profiles.filter((p) => p.available !== false);
  const chosen = usable.find((p) => p.name === profile) ?? usable[0];
  const canPrompt = chosen?.first_prompt === true;

  useEffect(() => {
    restoreDialogFocus(bodyRef.current);
  }, [items.length, busy]);

  const run = async (fn: () => Promise<{ items: LaunchTemplate[] }>) => {
    setBusy(true);
    setError("");
    try {
      useTemplateStore.setState({ items: (await fn()).items });
      return true;
    } catch (e) {
      setError((e as Error).message || "İşlem başarısız");
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    if (!chosen) return;
    const params: TemplateSaveParams = { label, profile: chosen.name, where, prompt: canPrompt ? prompt : "" };
    if (await run(() => client.request("template.save", params))) { setLabel(""); setPrompt(""); }
  };

  return (
    <div ref={bodyRef} className="dialog-body stack">
      <ul className="tpl-list" aria-label="Şablon listesi">
        {items.map((t) => (
          <li key={t.id} className="tpl-item">
            <span className="tpl-info">
              <span className="tpl-label">{t.label}</span>
              <span className="meta faint">{WHERE_LABEL[t.where]} · {t.profile}{t.builtin ? " · hazır" : ""}</span>
              {t.prompt && <span className="meta faint tpl-prompt" title={t.prompt}>{t.prompt}</span>}
            </span>
            {!t.builtin && (
              <Button variant="ghost" disabled={busy} aria-label={`${t.label} şablonunu sil`}
                onClick={() => void run(() => client.request("template.delete", { id: t.id }))}>Sil</Button>
            )}
          </li>
        ))}
        {items.length === 0 && (
          <li className="tpl-empty">
            <strong className="tpl-empty-title">Henüz başlatma şablonu yok</strong>
            <span className="meta">
              Şablonlar, seçtiğin ajan profili ve isteğe bağlı ilk mesajla tek tıkla terminal açmanı sağlar. Aşağıdaki formdan kendi şablonunu ekleyebilirsin.
            </span>
            <div>
              <Button variant="ghost" onClick={() => labelRef.current?.focus()}>
                <Icon as={Plus} size={14} />Yeni şablon ekle
              </Button>
            </div>
          </li>
        )}
      </ul>
      <form className="tpl-form stack" onSubmit={(e) => { e.preventDefault(); void add(); }} aria-label="Yeni şablon">
        <span className="section-label">Yeni şablon</span>
        <input ref={labelRef} className="input" aria-label="Şablon adı" placeholder="Şablon adı (ör. Hızlı inceleme)" maxLength={60} value={label}
          onChange={(e) => setLabel(e.target.value)} />
        <div className="row tpl-selects">
          <select className="select" aria-label="Şablon profili" value={chosen?.name ?? ""} onChange={(e) => setProfile(e.target.value)}>
            {usable.map((p) => <option key={p.name} value={p.name}>{p.label}</option>)}
          </select>
          <select className="select" aria-label="Şablon yeri" value={where} onChange={(e) => setWhere(e.target.value as LaunchTemplate["where"])}>
            <option value="project">{WHERE_LABEL.project}</option>
            <option value="chief">{WHERE_LABEL.chief}</option>
          </select>
        </div>
        <textarea className="input tpl-text" aria-label="İlk mesaj" rows={3} maxLength={1500} disabled={!canPrompt}
          placeholder={canPrompt ? "İlk mesaj (tek satır). Yer tutucular: {proje} {klasor} {yonetim}" : "Bu profil ilk mesajı desteklemiyor"}
          value={canPrompt ? prompt : ""} onChange={(e) => setPrompt(e.target.value)} />
        {error && <span className="meta error-text" role="alert">{error}</span>}
        <div className="row tpl-actions">
          <Button variant="ghost" onClick={onClose}>Kapat</Button>
          <Button variant="primary" type="submit" disabled={busy || !label.trim() || !chosen}>Ekle</Button>
        </div>
      </form>
    </div>
  );
}

function TemplateManager({ open, onClose }: { open: boolean; onClose(): void }) {
  const items = useTemplateStore((s) => s.items);
  const profiles = useStore((s) => s.profiles);
  return (
    <Dialog open={open} onClose={onClose} title="Başlatma şablonları" className="tpl-dialog">
      <TemplateManagerBody items={items} profiles={profiles} onClose={onClose} />
    </Dialog>
  );
}

/** Hedefe uyan şablon düğmeleri + "Şablonlar" penceresi. Daemon şablon bilmiyorsa (eski sürüm) hiçbir şey çizmez. */
export function TemplateChips({
  target, stay = false, onOpened, compact = false, manage: canManage = true, heading,
}: {
  target: LaunchTarget; stay?: boolean; onOpened?(t: Terminal): void; compact?: boolean; manage?: boolean; heading?: string;
}) {
  const items = useTemplateStore((s) => s.items);
  const loaded = useTemplateStore((s) => s.loaded);
  const failed = useTemplateStore((s) => s.failed);
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const [manage, setManage] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { void loadTemplates(); }, []);
  if (!loaded || failed) return null;
  const list = templatesFor(items, target);
  const noTarget = target.kind === "project" && !target.projectId;
  if (!canManage && list.length === 0) return null;

  const start = async (tpl: LaunchTemplate) => {
    setError("");
    const tool = profileTool(tpl.profile);
    const accId = defaultAccountId(accounts, tool, selected);
    const acc = accountsForTool(accounts, tool).find((a) => a.id === accId);
    if (acc?.logged_in === false) { setError(`${acc.label}: giriş yapılmamış`); return; }
    setBusy(tpl.id);
    try {
      const opened = await launchTemplate(tpl, target, { stay, accountId: accId });
      onOpened?.(opened);
    } catch (e) {
      setError((e as Error).message || "Şablon açılamadı");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="tpl-row" data-compact={compact} role="group" aria-label="Başlatma şablonları">
      {heading && <span className="section-label tpl-heading">{heading}</span>}
      {list.map((t) => (
        <button key={t.id} type="button" className="btn tpl-chip" disabled={busy !== null || noTarget}
          title={t.prompt || t.label} onClick={() => void start(t)}>
          {busy === t.id ? "Açılıyor" : t.label}
        </button>
      ))}
      {canManage && (
        <button type="button" className="btn" data-variant="ghost" aria-label="Şablonları düzenle" title="Şablonları düzenle"
          onClick={() => setManage(true)}>
          <Icon as={Plus} size={14} />Şablonlar
        </button>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
      {canManage && <TemplateManager open={manage} onClose={() => setManage(false)} />}
    </div>
  );
}
