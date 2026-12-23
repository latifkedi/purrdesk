// K4 + U3: ilk açılış kurulum ekranı ve 6 adımlı sihirbaz saf mantığı. Hiçbir şey kullanıcı onayı olmadan kurulmaz.
import type {
  ProjectSuggestion, SetupConfigStatus, SetupProgress, SetupStatus, SetupToolStatus,
  VaultInspectResult, WizardState, WizardToolStatus,
} from "./protocol.gen";
import { t, t as tr, uiLang, type Lang } from "./dil";
import { setupOnedriveWarning, setupProgressMessage, setupToolNote } from "../metin/setup";

export const SETUP_DISMISSED_KEY = "setup_dismissed";
/** Paket D: kod klasörü yokken pencere kapatıldıysa o yol için bir daha kendiliğinden açılmaz (yol değişirse yine uyarır). */
export const SETUP_CODE_SKIP_KEY = "setup_code_skip";
/** Ajan aracı hedefleri (kurulum penceresi listesi). Obsidian isteğe bağlıdır; yalnız `InstallTarget` ile kurulur. */
export type SetupTarget = SetupToolStatus["target"];
export type InstallTarget = SetupProgress["target"];

export const TARGET_LABEL: Record<SetupTarget, string> = { claude: "Claude Code", agy: "Antigravity (agy)" };
export const LOGIN_HINT: Record<SetupTarget, string> = {
  claude: t("Terminalde `claude` yaz, tarayıcıda hesabınla giriş yap.", "Type `claude` in a terminal and sign in with your account in the browser."),
  agy: t("Antigravity'yi aç ve Google ile giriş yap: terminalde `agy` yaz, tarayıcı açılır.", "Open Antigravity and sign in with Google: type `agy` in a terminal and a browser opens."),
};

const RUNNING = new Set<SetupProgress["phase"]>(["hazirlaniyor", "kuruluyor", "dogrulaniyor"]);
export const isRunning = (p: SetupProgress | undefined): boolean => !!p && RUNNING.has(p.phase);
export const isFailure = (p: SetupProgress | undefined): boolean => p?.phase === "hata" || p?.phase === "atlandi-ag";

/** Kurulması gereken araçlar: yok (hiç kurulu değil). Eski sürüm ekranı kendiliğinden açmaz, yalnız güncelleme önerir. */
export function missingTools(status: SetupStatus | null): SetupToolStatus[] {
  return status ? status.tools.filter((t) => t.state === "yok") : [];
}

/** Vault klasörü bulunamadı (kurulu sürümde masa.local.toml yok ya da yol yanlış): sessiz boş liste yerine görünür uyarı. */
export function vaultMissing(status: SetupStatus | null): boolean {
  return status?.config?.vault_ok === false;
}

/** Kod klasörü bulunamadı (vault tamam olsa bile): pencere yine açılır, kod yolu alanı çıkar. */
export function codeMissing(status: SetupStatus | null): boolean {
  return status?.config?.code_ok === false;
}

/** Otomatik açılış: vault yoksa her açılışta; kod klasörü yoksa o yol için "atla" denmediyse; araç eksikse kullanıcı daha önce kapatmadıysa. Kurulum sürüyorsa açılmaz.
 *  `working`: yoklama geç bitti ve açık terminal var. Araç yoklaması yavaş makinede geç biter; çalışmaya başlamış kullanıcının önüne eksik araç penceresi çıkmaz. */
export function shouldAutoOpen(status: SetupStatus | null, settings: Record<string, unknown>, working = false): boolean {
  if (status?.busy) return false;
  const codeSkipped = status?.config != null && settings[SETUP_CODE_SKIP_KEY] === status.config.code_root; // bu kod yolu için "atla" denmiş
  return vaultMissing(status) || (codeMissing(status) && !codeSkipped) || (!working && missingTools(status).length > 0 && settings[SETUP_DISMISSED_KEY] !== true);
}

/** Dosyası yerinde: kurulu ya da `--version` yanıt vermedi (doğrulanamadı). Yeniden indirme önerilmez. */
export const isPresent = (t: Pick<SetupToolStatus, "state">): boolean => t.state === "kurulu" || t.state === "dogrulanamadi";

/** Kutuların varsayılanı: kurulu olmayan (yok/eski) araçlar işaretli; doğrulanamayan işaretsiz (elle seçilirse yalnız yeniden doğrulanır). */
export function defaultSelection(status: SetupStatus | null): Record<SetupTarget, boolean> {
  const sel: Record<SetupTarget, boolean> = { claude: false, agy: false };
  for (const t of status?.tools ?? []) sel[t.target] = !isPresent(t);
  return sel;
}

export function selectedTargets(sel: Record<SetupTarget, boolean>, status: SetupStatus | null): SetupTarget[] {
  return (status?.tools ?? []).filter((t) => sel[t.target] && t.state !== "kurulu").map((t) => t.target);
}

export function lastFor(status: SetupStatus | null, target: InstallTarget): SetupProgress | undefined {
  return status?.last?.find((p) => p.target === target);
}

/** `setup.progress` olayını duruma işler (son ilerleme + meşgul hedef). */
export function applyProgress(status: SetupStatus | null, prog: SetupProgress): SetupStatus | null {
  if (!status) return status;
  const last = [...(status.last ?? []).filter((p) => p.target !== prog.target), prog];
  const busy = isRunning(prog) ? prog.target : status.busy === prog.target ? null : status.busy ?? null;
  return { ...status, last, busy };
}

export function toolText(t: SetupToolStatus): string {
  if (t.state === "kurulu") return `${tr("Kurulu", "Installed")}${t.version ? ` · ${t.version}` : ""}`;
  if (t.state === "eski") return `${tr("Eski sürüm", "Old version")}${t.version ? ` · ${t.version}` : ""} · ${tr("güncellenecek", "will be updated")}`;
  if (t.state === "dogrulanamadi") return tr("Doğrulanamadı · sürüm yanıt vermedi", "Couldn't verify · version check didn't answer");
  return tr("Yok", "Not installed");
}

export function phaseText(p: SetupProgress | undefined, lang: Lang = uiLang()): string | null {
  if (!p) return null;
  const coded = setupProgressMessage(p.message_code, p.message_params, p.message, lang);
  if (coded) return coded;
  return phaseFallback(p.phase, lang);
}

function phaseFallback(phase: SetupProgress["phase"], lang: Lang): string {
  const tr = (trText: string, enText: string) => (lang === "en" ? enText : trText);
  switch (phase) {
    case "hazirlaniyor": return tr("Hazırlanıyor", "Preparing");
    case "kuruluyor": return tr("Kuruluyor", "Installing");
    case "dogrulaniyor": return tr("Doğrulanıyor", "Verifying");
    case "bitti": return tr("Bitti", "Done");
    case "iptal": return tr("İptal edildi", "Cancelled");
    case "atlandi-ag": return tr("Ağ yok, atlandı", "No network, skipped");
    default: return tr("Hata", "Error");
  }
}

/** Araç notu: makine okunur kod varsa seçili dilde, yoksa daemon'ın ham `note`u. */
export function noteText(tool: SetupToolStatus, lang: Lang = uiLang()): string | null {
  return setupToolNote(tool.note_code, tool.note_params, tool.note, lang);
}

/** OneDrive uyarısı: kod varsa seçili dilde, yoksa ham `onedrive_warning`. */
export function onedriveWarning(res: VaultInspectResult, lang: Lang = uiLang()): string | null {
  return setupOnedriveWarning(res.onedrive_code, res.onedrive_params, res.onedrive_warning, lang);
}

/** Kur düğmesi etiketi: önceki deneme başarısızsa "Tekrar dene". */
export function installLabel(status: SetupStatus | null, targets: SetupTarget[]): string {
  return targets.some((x) => isFailure(lastFor(status, x))) ? t("Tekrar dene", "Try again") : t("Kur", "Install");
}

/** RPC yanıtı (install/cancel) olaylardan daha eski olabilir: araç listesi yanıttan, busy ve son ilerleme olaylardan gelir. */
export function mergeRpcStatus(current: SetupStatus | null, reply: SetupStatus): SetupStatus {
  return current ? { ...reply, busy: current.busy ?? null, last: current.last ?? [] } : reply;
}

// --- U3: 6 adımlı kurulum sihirbazı durum makinesi ---

export type WizardStepId = "dil" | "hitap" | "vault" | "kod" | "araclar" | "profil";
export type SkillProfileId = "minimal" | "yazilim" | "web" | "oyun";
export type WizardToolId = WizardToolStatus["target"];

export const WIZARD_STEPS: readonly { id: WizardStepId; title: string }[] = [
  { id: "dil", title: t("Dil", "Language") },
  { id: "hitap", title: t("Hitap", "Name") },
  { id: "vault", title: t("Vault yeri", "Vault location") },
  { id: "kod", title: t("Kod klasörü", "Code folder") },
  { id: "araclar", title: t("Ajan araçları", "Agent tools") },
  { id: "profil", title: t("Skill profili", "Skill profile") },
];

export const WIZARD_TOOL_LABEL: Record<WizardToolId, string> = {
  claude: "Claude Code",
  agy: "Antigravity (agy)",
  codex: "Codex",
  opencode: "OpenCode",
  gemini: "Gemini CLI",
  obsidian: "Obsidian",
};

export const SKILL_PROFILES: readonly { id: SkillProfileId; label: string; desc: string }[] = [
  { id: "minimal", label: "Minimal", desc: t("Yalnız temel oturum ve devir kuralları.", "Only the basic session and handoff rules.") },
  { id: "yazilim", label: t("Yazılım", "Software"), desc: t("Genel yazılım geliştirme, test ve inceleme akışları.", "General software development, testing and review flows.") },
  { id: "web", label: "Web", desc: t("Arayüz, API ve modern web projeleri için profiller.", "Profiles for UI, API and modern web projects.") },
  { id: "oyun", label: t("Oyun", "Games"), desc: t("Oyun motoru, sahne ve yayın kontrol akışları.", "Game engine, scene and release-check flows.") },
];

export interface WizardDraft {
  step: WizardStepId;
  lang: string;
  userName: string;
  vaultPath: string;
  inspection: VaultInspectResult | null;
  useSubfolder: boolean;
  codePath: string;
  projects: ProjectSuggestion[];
  selectedTools: string[];
  onlyTerminal: boolean;
  skillProfile: SkillProfileId;
  linkInstructions: boolean;
  /** Karar 26.11 23:00: Claude deny bloğu; önerilir (işaretli gelir), uyarıyla gösterilir, kullanıcı kaldırabilir. */
  agentIsolation: boolean;
  /** saha(a): bekleyen Tanışma cevaplarını tanınan vault'a yaz (varsayılan kapalı; yalnız açık onay). */
  tanismaAktar?: boolean;
}

export function initialWizardDraft(saved?: WizardState | null, config?: SetupConfigStatus | null): WizardDraft {
  const savedVault = saved?.vault_root?.trim() || "";
  const cfgVault = config?.vault_ok ? config.vault_root : "";
  const savedCode = saved?.code_root?.trim() || "";
  const cfgCode = config?.code_ok ? config.code_root : "";
  const tools = saved?.selected_tools ? [...saved.selected_tools] : ["claude", "agy"];
  return {
    step: "dil",
    lang: saved?.lang || "tr",
    userName: saved?.user_name || "",
    vaultPath: savedVault || cfgVault,
    inspection: null,
    useSubfolder: false,
    codePath: savedCode || cfgCode,
    projects: saved?.project_suggestions ? saved.project_suggestions.map((x) => ({ ...x })) : [],
    selectedTools: tools,
    onlyTerminal: tools.length === 0,
    skillProfile: saved?.skill_profile || "yazilim",
    linkInstructions: false,
    agentIsolation: true,
  };
}

/** Yarıda kalan sihirbaz: pencere kapanınca ilerleme kaybolmasın diye yerel depoda tutulur, kurulum bitince silinir. */
export const WIZARD_DRAFT_KEY = "masa.kurulum_taslak";

export function readWizardDraft(): WizardDraft | null {
  try {
    const d = JSON.parse(localStorage.getItem(WIZARD_DRAFT_KEY) ?? "null") as Partial<WizardDraft> | null;
    if (!d || !WIZARD_STEPS.some((s) => s.id === d.step)) return null;
    if (typeof d.vaultPath !== "string" || typeof d.codePath !== "string" || typeof d.userName !== "string") return null;
    if (!Array.isArray(d.selectedTools) || !Array.isArray(d.projects)) return null;
    // Tanışma aktarımı açık onaydır: her açılışta yeniden işaretlenir.
    return { ...initialWizardDraft(), ...d, tanismaAktar: undefined };
  } catch {
    return null; // depo yok ya da bozuk kayıt
  }
}

export function storeWizardDraft(draft: WizardDraft | null): void {
  try {
    if (draft) localStorage.setItem(WIZARD_DRAFT_KEY, JSON.stringify(draft));
    else localStorage.removeItem(WIZARD_DRAFT_KEY);
  } catch {
    // kapalı depo: ilerleme yalnız açık pencerede kalır
  }
}

export function stepIndex(step: WizardStepId): number {
  return WIZARD_STEPS.findIndex((s) => s.id === step);
}

export function nextWizardStep(step: WizardStepId): WizardStepId | null {
  const i = stepIndex(step);
  return i >= 0 && i + 1 < WIZARD_STEPS.length ? WIZARD_STEPS[i + 1].id : null;
}

export function prevWizardStep(step: WizardStepId): WizardStepId | null {
  const i = stepIndex(step);
  return i > 0 ? WIZARD_STEPS[i - 1].id : null;
}

export function isVaultStepReady(draft: Pick<WizardDraft, "vaultPath" | "inspection" | "useSubfolder">): boolean {
  if (!draft.vaultPath.trim() || !draft.inspection) return false;
  if (draft.inspection.mode === "taninan_vault") return true;
  if (draft.inspection.mode === "yeni_iskelet") return draft.inspection.can_write !== false;
  return draft.useSubfolder === true;
}

export function canAdvanceWizard(draft: WizardDraft): boolean {
  if (draft.step === "vault" || draft.step === "profil") return isVaultStepReady(draft);
  return true;
}

export interface VaultNotice {
  tone: "ok" | "warn" | "error";
  title: string;
  detail: string;
}

export function vaultModeNotice(res: VaultInspectResult | null, useSubfolder: boolean, lang: string = "tr"): VaultNotice | null {
  if (!res) return null;
  const en = lang === "en";
  if (res.mode === "yeni_iskelet") {
    if (res.can_write === false) {
      return {
        tone: "error",
        title: en ? "Folder is read-only" : "Klasör salt okunur",
        detail: en
          ? "No write permission for this folder. Choose another writable local folder."
          : "Bu klasöre yazma izni yok. Yazılabilir başka bir yerel klasör seç.",
      };
    }
    return {
      tone: "ok",
      title: en ? "Empty folder — new vault skeleton will be created" : "Boş klasör — yeni vault iskeleti kurulacak",
      detail: en
        ? "Standard folders (00-ozet, sistem, projeler, skills) and a sample project card will be created."
        : "Standart klasörler (00-ozet, sistem, projeler, skills) ve örnek proje kartı oluşturulacak.",
    };
  }
  if (res.mode === "taninan_vault") {
    return {
      tone: "ok",
      title: en ? "Existing vault detected, no files will be modified" : "Mevcut vault algılandı, tek dosya değiştirilmeyecek",
      detail: en
        ? (res.has_skills
          ? "Your existing vault and skills directory will be connected read-only."
          : "Your existing vault will be connected without modifying any files.")
        : (res.has_skills
          ? "Var olan vault ve skill dizini korunarak salt-okunur bağlanacak."
          : "Var olan vault dosyalarına dokunulmadan bağlanacak."),
    };
  }
  const sub = res.subfolder_suggested || "Masa-vault";
  return {
    tone: useSubfolder ? "ok" : "warn",
    title: en ? "Folder already contains other files" : "Klasör başka dosyalarla dolu",
    detail: en
      ? (useSubfolder
        ? `Existing files will not be touched; the skeleton will be created in '${sub}'.`
        : `To protect existing files, we will not write directly here. Create '${sub}' inside it?`)
      : (useSubfolder
        ? `Var olan dosyalarına dokunulmayacak; iskelet altında '${sub}' klasörüne kurulacak.`
        : `Mevcut dosyaları korumak için bu klasöre doğrudan yazılmaz. Altında '${sub}' klasörü oluşturulsun mu?`),
  };
}

/** Vault eksikse ve yeniden başlatma beklenmiyorsa iletişim kutusu doğrudan 6 adımlı sihirbazla açılır. */
export function shouldStartInWizard(status: SetupStatus | null): boolean {
  return vaultMissing(status) && !status?.config?.restart_needed;
}
