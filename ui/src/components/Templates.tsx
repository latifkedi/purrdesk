// P34: başlatma şablonları. Hedefe uyan şablonlar düğme olarak çıkar; "Şablonlar" penceresinde kendi şablonunu ekler/silersin.
// Hazır şablonlar masa.toml'dan gelir (silinemez). Arayüz yol yollamaz: klasörü daemon proje kimliğinden çözer.
import { Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { create } from "zustand";
import { launchTemplate } from "../app/actions";
import { client } from "../app/connection";
import { accountsForTool, defaultAccountId, profileTool, rememberedAccountId } from "../lib/accounts";
import type { AccountSummary, LaunchTemplate, TemplateSaveParams, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { LaunchTarget } from "../lib/store";
import { useShownError } from "../lib/useShownError";
import { templatesFor } from "../lib/worktrees";
import { kasaLang } from "../metin/kasa";
import { profileLabel } from "../metin/profil";
import {
  SABLON_ROLLER, sablonBaslik, sablonEtiket, sablonGirisGerekli, sablonIstem, sablonPlanProfiliYok, sablonProfilEngeli,
  sablonRolEtiket, sablonRolIpucu, sablonRolPlanGerektirir, sablonRolYok, sablonUygunProfiller, type SablonRol,
} from "../metin/sablon";
import { Button, Dialog, Icon, restoreDialogFocus } from "./ui";
import { t as L } from "../lib/dil";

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

const WHERE_LABEL: Record<LaunchTemplate["where"], string> = { project: L("Seçili projede", "In the selected project"), chief: L("Şef klasöründe", "In the chief folder") };

/** Şablonun açılacağı hesap: seçili → varsayılan → ilk; girişi yoksa engel mesajı (şablon düğmesi ve palet ortak). */
export function templateAccountFor(
  profile: string,
  accounts: readonly AccountSummary[],
  selected: Record<string, string>,
  lang = kasaLang(),
  projectId: string | null = null,
): { accountId: string | null; blocked: string | null } {
  const tool = profileTool(profile);
  const accountId = rememberedAccountId(accounts, tool, projectId, useStore.getState().settings)
    ?? defaultAccountId(accounts, tool, selected);
  const acc = accountsForTool(accounts, tool).find((a) => a.id === accountId);
  if (acc?.logged_in === false) return { accountId, blocked: sablonGirisGerekli(acc.label, lang) };
  return { accountId, blocked: null };
}

interface TplForm { editId: string | null; label: string; profile: string; where: LaunchTemplate["where"]; role: SablonRol | ""; prompt: string }
const EMPTY_FORM: TplForm = { editId: null, label: "", profile: "", where: "project", role: "", prompt: "" };
/** Yarım kalan şablon formu: pencere kapanıp açılınca kaldığı yerden sürer (yalnız bellekte; Vazgeç ve kayıt boşaltır). */
let kept: TplForm = EMPTY_FORM;

export function TemplateManagerBody({
  items,
  profiles,
  onClose,
}: {
  items: LaunchTemplate[];
  profiles: ReturnType<typeof useStore.getState>["profiles"];
  onClose(): void;
}) {
  // Düzenlenen şablon bu arada silindiyse yazılan kaybolmaz, yeni şablon olarak kalır.
  const [first] = useState(() => (kept.editId && !items.some((t) => t.id === kept.editId) ? { ...kept, editId: null } : kept));
  const [label, setLabel] = useState(first.label);
  const [profile, setProfile] = useState(first.profile);
  const [where, setWhere] = useState(first.where);
  const [role, setRole] = useState(first.role);
  const [prompt, setPrompt] = useState(first.prompt);
  const [editId, setEditId] = useState(first.editId);
  useEffect(() => { kept = { editId, label, profile, where, role, prompt }; }, [editId, label, profile, where, role, prompt]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const labelRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const lang = kasaLang();
  const usable = profiles.filter((p) => p.available !== false);
  // plan/incele rolü yalnız plan modlu profille eşleşir; uyumsuz profil seçilemez, uygun olan otomatik seçilir
  const compatible = sablonUygunProfiller(role, usable);
  // Seçilmemişse istemi alan ilk profil: listenin başındaki PowerShell ilk mesaj yazdırmıyordu.
  const chosen = compatible.find((p) => p.name === profile) ?? compatible.find((p) => p.first_prompt) ?? compatible[0];
  const canPrompt = chosen?.first_prompt === true;
  const roleBlocked = sablonRolPlanGerektirir(role) && compatible.length === 0;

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
      setError((e as Error).message || L("İşlem başarısız", "Action failed"));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const clear = () => { setEditId(null); setLabel(""); setPrompt(""); setRole(""); setProfile(""); };
  /** Şablonu forma taşır: kendi şablonun düzenlenir, hazır şablon kopyalanır (hazırlar değiştirilemez). */
  const load = (t: LaunchTemplate) => {
    setError("");
    setEditId(t.builtin ? null : t.id);
    setLabel(sablonEtiket(t, lang));
    setProfile(t.profile);
    setWhere(t.where);
    setRole(t.role ?? "");
    setPrompt(sablonIstem(t, lang) ?? "");
    labelRef.current?.focus();
  };
  const add = async () => {
    if (!chosen) return;
    const params: TemplateSaveParams = {
      ...(editId ? { id: editId } : {}), label, profile: chosen.name, where, prompt: canPrompt ? prompt : "", role: role || null,
    };
    if (await run(() => client.request("template.save", params))) clear();
  };

  return (
    <div ref={bodyRef} className="dialog-body stack">
      <ul className="tpl-list" aria-label={L("Şablon listesi", "Template list")}>
        {items.map((t) => {
          const label = sablonEtiket(t, lang);
          const prompt = sablonIstem(t, lang);
          return (
          <li key={t.id} className="tpl-item">
            <span className="tpl-info">
              <span className="tpl-head">
                <span className="tpl-label">{label}</span>
                {t.role && (
                  <span className="tpl-role" data-role={t.role} title={sablonRolIpucu(t.role, lang)}>
                    {sablonRolEtiket(t.role, lang)}
                  </span>
                )}
              </span>
              <span className="meta faint">{WHERE_LABEL[t.where]} · {profileLabel(profiles.find((p) => p.name === t.profile) ?? { name: t.profile, label: t.profile }, lang)}{t.builtin ? L(" · hazır", " · built-in") : ""}</span>
              {prompt && <span className="meta faint tpl-prompt" title={prompt}>{prompt}</span>}
            </span>
            <Button variant="ghost" disabled={busy} onClick={() => load(t)}
              aria-label={t.builtin ? L(`${label} şablonunu kopyala`, `Copy template ${label}`) : L(`${label} şablonunu düzenle`, `Edit template ${label}`)}>
              {t.builtin ? L("Kopyala", "Copy") : L("Düzenle", "Edit")}
            </Button>
            {!t.builtin && (
              <Button variant="ghost" disabled={busy} aria-label={L(`${label} şablonunu sil`, `Delete template ${label}`)}
                onClick={() => void run(() => client.request("template.delete", { id: t.id })).then((ok) => { if (ok && editId === t.id) clear(); })}>{L("Sil", "Delete")}</Button>
            )}
          </li>
          );
        })}
        {items.length === 0 && (
          <li className="tpl-empty">
            <strong className="tpl-empty-title">{L("Henüz başlatma şablonu yok", "No launch templates yet")}</strong>
            <span className="meta">
              {L("Şablonlar, seçtiğin ajan profili ve isteğe bağlı ilk mesajla tek tıkla terminal açmanı sağlar. Aşağıdaki formdan kendi şablonunu ekleyebilirsin.", "Templates open a terminal in one click with the agent profile you pick and an optional first message. Add your own template with the form below.")}
            </span>
            <div>
              <Button variant="ghost" onClick={() => labelRef.current?.focus()}>
                <Icon as={Plus} size={14} />{L("Yeni şablon ekle", "Add new template")}
              </Button>
            </div>
          </li>
        )}
      </ul>
      <form className="tpl-form stack" onSubmit={(e) => { e.preventDefault(); void add(); }} aria-label={editId ? L("Şablonu düzenle", "Edit template") : L("Yeni şablon", "New template")}>
        <span className="section-label">{editId ? L("Şablonu düzenle", "Edit template") : L("Yeni şablon", "New template")}</span>
        <input ref={labelRef} className="input" aria-label={L("Şablon adı", "Template name")} placeholder={L("Şablon adı (ör. Hızlı inceleme)", "Template name (e.g. Quick review)")} maxLength={60} value={label}
          onChange={(e) => setLabel(e.target.value)} />
        <div className="row tpl-selects">
          <select className="select" aria-label={L("Şablon profili", "Template profile")} value={chosen?.name ?? ""} onChange={(e) => setProfile(e.target.value)}>
            {compatible.map((p) => <option key={p.name} value={p.name}>{profileLabel(p, lang)}</option>)}
          </select>
          <select className="select" aria-label={L("Şablon yeri", "Template location")} value={where} onChange={(e) => setWhere(e.target.value as LaunchTemplate["where"])}>
            <option value="project">{WHERE_LABEL.project}</option>
            <option value="chief">{WHERE_LABEL.chief}</option>
          </select>
          <select className="select" aria-label={L("Şablon rolü", "Template role")} value={role}
            onChange={(e) => setRole(e.target.value as SablonRol | "")}>
            <option value="">{sablonRolYok(lang)}</option>
            {SABLON_ROLLER.map((r) => (
              <option key={r} value={r} title={sablonRolIpucu(r, lang)}>{sablonRolEtiket(r, lang)}</option>
            ))}
          </select>
        </div>
        {role && <span className="meta faint tpl-role-hint">{sablonRolIpucu(role, lang)}</span>}
        {roleBlocked && <span className="meta error-text" role="status">{sablonPlanProfiliYok(lang)}</span>}
        <textarea className="input tpl-text" aria-label={L("İlk mesaj", "First message")} rows={3} maxLength={1500} disabled={!canPrompt}
          placeholder={canPrompt ? L("İlk mesaj (tek satır). Yer tutucular: {proje} {klasor} {yonetim}", "First message (one line). Placeholders: {proje} {klasor} {yonetim}") : L("Bu profil ilk mesajı desteklemiyor", "This profile does not support a first message")}
          value={canPrompt ? prompt : ""} onChange={(e) => setPrompt(e.target.value)} />
        {error && <span className="meta error-text" role="alert">{error}</span>}
        <div className="row tpl-actions">
          {editId ? <Button variant="ghost" disabled={busy} onClick={clear}>{L("Vazgeç", "Cancel")}</Button>
            : <Button variant="ghost" onClick={onClose}>{L("Kapat", "Close")}</Button>}
          <Button variant="primary" type="submit" disabled={busy || !label.trim() || !chosen}>{editId ? L("Kaydet", "Save") : L("Ekle", "Add")}</Button>
        </div>
      </form>
    </div>
  );
}

function TemplateManager({ open, onClose }: { open: boolean; onClose(): void }) {
  const items = useTemplateStore((s) => s.items);
  const profiles = useStore((s) => s.profiles);
  return (
    <Dialog open={open} onClose={onClose} title={L("Başlatma şablonları", "Launch templates")} className="tpl-dialog">
      <TemplateManagerBody items={items} profiles={profiles} onClose={onClose} />
    </Dialog>
  );
}

/** Hedefe uyan şablon düğmeleri + "Şablonlar" penceresi. Daemon şablon bilmiyorsa (eski sürüm) hiçbir şey çizmez. */
export function TemplateChips({
  target, stay = false, onOpened, compact = false, manage: canManage = true, heading, worktreeId = null, hidden = false,
}: {
  target: LaunchTarget; stay?: boolean; onOpened?(t: Terminal): void; compact?: boolean; manage?: boolean; heading?: string;
  worktreeId?: string | null; hidden?: boolean;
}) {
  const items = useTemplateStore((s) => s.items);
  const loaded = useTemplateStore((s) => s.loaded);
  const failed = useTemplateStore((s) => s.failed);
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const profiles = useStore((s) => s.profiles);
  const lang = kasaLang();
  const [manage, setManage] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useShownError();
  const online = useStore((s) => s.conn === "online");
  useEffect(() => { void loadTemplates(online && useTemplateStore.getState().failed); }, [online]); // bağlantı yokken okunamayan liste dönünce yeniden istenir
  if (!loaded || failed) return null;
  const list = templatesFor(items, target);
  const noTarget = target.kind === "project" && !target.projectId;
  if (!canManage && list.length === 0) return null;

  const start = async (tpl: LaunchTemplate) => {
    setError("");
    const { accountId: accId, blocked } = templateAccountFor(tpl.profile, accounts, selected, lang,
      tpl.where === "project" && target.kind === "project" ? target.projectId : null);
    if (blocked) { setError(blocked); return; }
    setBusy(tpl.id);
    try {
      const opened = await launchTemplate(tpl, target, { stay, accountId: accId, worktreeId, hidden });
      onOpened?.(opened);
    } catch (e) {
      setError((e as Error).message || L("Şablon açılamadı", "Could not open template"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="tpl-row" data-compact={compact} role="group" aria-label={L("Başlatma şablonları", "Launch templates")}>
      {heading && <span className="section-label tpl-heading">{heading}</span>}
      {list.map((t) => {
        const blocked = sablonProfilEngeli(t.profile, profiles, lang, t.role);
        const prompt = sablonIstem(t, lang);
        return (
          <button key={t.id} type="button" className="btn tpl-chip" disabled={busy !== null || noTarget || blocked !== null}
            title={blocked ? sablonBaslik(t, blocked, lang) : (prompt || sablonBaslik(t, null, lang))}
            aria-label={sablonBaslik(t, blocked, lang)} data-role={t.role ?? undefined}
            data-blocked={blocked ? "true" : undefined} onClick={() => void start(t)}>
            {t.role && (
              <span className="tpl-role" data-role={t.role} title={blocked ? undefined : sablonRolIpucu(t.role, lang)}>
                {sablonRolEtiket(t.role, lang)}
              </span>
            )}
            {busy === t.id ? L("Açılıyor", "Opening") : sablonEtiket(t, lang)}
          </button>
        );
      })}
      {canManage && (
        <button type="button" className="btn" data-variant="ghost" aria-label={L("Şablonları düzenle", "Edit templates")} title={L("Şablonları düzenle", "Edit templates")}
          onClick={() => setManage(true)}>
          <Icon as={Plus} size={14} />{L("Şablonlar", "Templates")}
        </button>
      )}
      {error && <span className="meta error-text" role="alert">{error}</span>}
      {canManage && <TemplateManager open={manage} onClose={() => setManage(false)} />}
    </div>
  );
}
