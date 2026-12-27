// U3: 6 adımlı ilk açılış sihirbazı (Dil, Hitap, Vault, Kod, Ajan araçları, Skill profili).
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import {
  cancelSetup, fetchWizardStatus, inspectVaultPath, installSetupTargets, scanCodeProjects, submitWizard,
} from "../app/actions";
import { openExternalUrl } from "../lib/daemon";
import { uiLang } from "../lib/dil";
import { OBSIDIAN_DOWNLOAD_URL } from "../lib/obsidian";
import type { SetupStatus, WizardToolStatus } from "../lib/protocol.gen";
import {
  canAdvanceWizard, initialWizardDraft, isFailure, isRunning, lastFor, nextWizardStep, onedriveWarning, phaseText, prevWizardStep, readWizardDraft,
  SKILL_PROFILES, stepIndex, storeWizardDraft, vaultModeNotice, WIZARD_STEPS, WIZARD_TOOL_LABEL,
} from "../lib/setup";
import type { SetupTarget, WizardDraft, WizardStepId } from "../lib/setup";
import { kurulumCopy, type KurulumCopy } from "../metin/kurulum";
import { PathInput } from "./PathInput";
import { Button, Input, radioGroupKeyDown, restoreDialogFocus } from "./ui";

function ObsidianRow({ tool, status, kc, lang }: { tool: WizardToolStatus | undefined; status: SetupStatus | null; kc: KurulumCopy; lang: "tr" | "en" }) {
  const prog = lastFor(status, "obsidian");
  const failed = isFailure(prog);
  const installed = tool?.state === "kurulu" || prog?.phase === "bitti";
  const running = isRunning(prog);
  return (
    <div className="setting-row" data-testid="sihirbaz-obsidian">
      <div className="setting-copy">
        <span className="launch-name">{kc.araclar.obsidianBaslik}</span>
        <span className="meta">
          {installed ? kc.araclar.obsidianKurulu : kc.araclar.obsidianYok}
        </span>
        {prog && !installed && <span className={failed ? "meta error-text" : "meta"} role={failed ? "alert" : "status"}>{phaseText(prog, lang)}</span>}
      </div>
      {!installed && (
        <div className="stack">
          <Button variant="default" disabled={running || !!status?.busy}
            onClick={() => void installSetupTargets(["obsidian"])}>{kc.araclar.kur}</Button>
          <Button variant="ghost" onClick={() => void openExternalUrl(tool?.manual_url ?? OBSIDIAN_DOWNLOAD_URL)}>{kc.araclar.elleKur}</Button>
        </div>
      )}
    </div>
  );
}

const INSTALLABLE = new Set<string>(["claude", "agy"]);

function fallbackTools(status: SetupStatus | null): WizardToolStatus[] {
  const byId = new Map((status?.tools ?? []).map((t) => [t.target, t]));
  const defaults: WizardToolStatus[] = [
    { target: "claude", state: "yok", version: null, path: null, manual_url: "https://code.claude.com/docs/en/setup" },
    { target: "agy", state: "yok", version: null, path: null, manual_url: "https://antigravity.google/docs/getting-started?tab=cli" },
    { target: "codex", state: "yok", version: null, path: null, manual_url: "https://github.com/openai/codex" },
    { target: "opencode", state: "yok", version: null, path: null, manual_url: "https://opencode.ai/docs/" },
    { target: "gemini", state: "yok", version: null, path: null, manual_url: "https://github.com/google-gemini/gemini-cli" },
    { target: "obsidian", state: "yok", version: null, path: null, manual_url: OBSIDIAN_DOWNLOAD_URL },
  ];
  return defaults.map((d) => {
    const found = byId.get(d.target as SetupTarget); // obsidian durum listesinde yok: varsayılan kalır
    return found ? { ...d, state: found.state, version: found.version ?? null, path: found.path ?? null, manual_url: found.manual_url } : d;
  });
}

export interface SetupWizardProps {
  status: SetupStatus | null;
  onDismiss(): void;
  onSwitchClassic?(): void;
  onSubmitting?(active: boolean): void;
  onCompleted(): void;
  /** Kur bittikten sonra "Tamam, devam et" (pencereyi kapatır). */
  onFinish?(): void;
  /** v0.4 P5: Tanışma'dan yönlendirmede sihirbaz belirli bir adımda (ör. vault) açılır. */
  initialStep?: WizardStepId | null;
  /** Test ve başlangıç dili için isteğe bağlı dil ön ayarı. */
  initialLang?: "tr" | "en";
  /** Dil değiştiğinde dış diyalog başlığını güncellemek için geri çağrı. */
  onLangChange?(lang: "tr" | "en"): void;
}

export function SetupWizard({ status, onDismiss, onSwitchClassic, onSubmitting, onCompleted, onFinish, initialStep = null, initialLang, onLangChange }: SetupWizardProps) {
  const [finished, setFinished] = useState(false);
  const [restored] = useState(readWizardDraft);
  const [draft, setDraft] = useState<WizardDraft>(() => {
    const base = restored ?? { ...initialWizardDraft(null, status?.config ?? null), lang: uiLang() };
    return { ...base, step: initialStep ?? base.step, ...(initialLang ? { lang: initialLang } : {}) };
  });
  const touched = useRef(restored !== null);
  /** Kullanıcı değişikliği: bundan sonra taslak saklanır ve geç gelen durum yanıtı seçimleri ezmez. */
  const edit = (change: (d: WizardDraft) => WizardDraft) => {
    touched.current = true;
    setDraft(change);
  };
  /** Son taranan kod yolu: "0 proje" bildirimi ve Enter'ın taramayı atlaması için. */
  const [scannedPath, setScannedPath] = useState(() => (restored?.projects.length ? restored.codePath.trim() : ""));
  const toolsBeforeTerminalOnly = useRef<string[]>([]);
  useEffect(() => {
    if (touched.current) storeWizardDraft(draft);
  }, [draft]);
  const [tools, setTools] = useState<WizardToolStatus[]>(() => fallbackTools(status));
  const [checkingVault, setCheckingVault] = useState(false);
  const [vaultError, setVaultError] = useState<string | null>(null);
  const [scanningCode, setScanningCode] = useState(false);
  const codePathRef = useRef("");
  useEffect(() => { codePathRef.current = draft.codePath.trim(); }, [draft.codePath]);
  const vaultPathRef = useRef("");
  useEffect(() => { vaultPathRef.current = draft.vaultPath.trim(); }, [draft.vaultPath]);
  const [codeError, setCodeError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [tanismaPending, setTanismaPending] = useState(false);
  const mounted = useRef(true);
  const rootRef = useRef<HTMLDivElement>(null);
  const busy = Boolean(status?.busy);
  const claudeSelected = !draft.onlyTerminal && draft.selectedTools.includes("claude");
  const isolationOn = draft.agentIsolation && claudeSelected;

  useEffect(() => {
    onLangChange?.(draft.lang === "en" ? "en" : "tr");
  }, [draft.lang, onLangChange]);

  useEffect(() => {
    restoreDialogFocus(rootRef.current, finished);
  }, [draft.step, finished, busy, submitting]);

  // Herhangi bir kurulum bitince algılamayı tazele (araç satırı yerel listeden okunur).
  const finishedInstalls = (status?.last ?? []).filter((p) => !isRunning(p)).map((p) => `${p.target}:${p.phase}`).join();
  useEffect(() => {
    if (!finishedInstalls) return;
    void fetchWizardStatus().then((ws) => {
      if (mounted.current && ws?.detected_tools?.length) setTools(ws.detected_tools);
    });
  }, [finishedInstalls]);

  useEffect(() => {
    mounted.current = true;
    void fetchWizardStatus().then((ws) => {
      if (!mounted.current || !ws) return;
      if (ws.detected_tools && ws.detected_tools.length > 0) setTools(ws.detected_tools);
      setTanismaPending(ws.tanisma_bekliyor === true);
      if (restored) return; // yarıda kalan taslak esas
      const saved = initialWizardDraft(ws, status?.config ?? null);
      const lang = initialLang ?? (ws.completed || ws.user_name ? saved.lang : uiLang());
      setDraft((cur) => (touched.current
        // Kullanıcı seçim yaptıysa yalnız boş kalan alanlar doldurulur.
        ? { ...cur, userName: cur.userName || saved.userName, vaultPath: cur.vaultPath || saved.vaultPath, codePath: cur.codePath || saved.codePath }
        : { ...saved, lang, step: cur.step }));
    });
    return () => { mounted.current = false; };
  }, [status?.config, initialLang, restored]);

  const idx = stepIndex(draft.step);
  // Adım geçişinin yönü (geri giderken içerik soldan gelir).
  const [gecis, setGecis] = useState<{ idx: number; yon: "ileri" | "geri" }>({ idx, yon: "ileri" });
  if (gecis.idx !== idx) setGecis({ idx, yon: idx > gecis.idx ? "ileri" : "geri" });
  const kc = kurulumCopy(draft.lang);
  const dl: "tr" | "en" = draft.lang === "en" ? "en" : "tr";
  const notice = vaultModeNotice(draft.inspection, draft.useSubfolder, draft.lang);
  const canNext = canAdvanceWizard(draft) && !checkingVault && !submitting;
  const blockReason = canAdvanceWizard(draft) || checkingVault || submitting ? null
    : !draft.vaultPath.trim() ? kc.vault.yolYaz
    : !draft.inspection ? kc.eylem.bitirNeden
    : draft.inspection.mode === "yeni_iskelet" ? kc.eylem.saltOkunurNeden
    : kc.eylem.altKlasorNeden;

  const handleInspectVault = async () => {
    const trimmed = draft.vaultPath.trim();
    if (!trimmed) {
      setVaultError(kc.vault.yolYaz);
      return;
    }
    setCheckingVault(true);
    setVaultError(null);
    const { result, error } = await inspectVaultPath(trimmed, dl);
    if (!mounted.current) return;
    setCheckingVault(false);
    if (vaultPathRef.current !== trimmed) return; // denetim sürerken yol değişti: sonuç bu klasörün değil
    if (error || !result) {
      edit((d) => ({ ...d, inspection: null, useSubfolder: false }));
      setVaultError(error || (draft.lang === "en" ? "Could not inspect vault folder" : "Vault incelenemedi"));
      return;
    }
    edit((d) => ({ ...d, inspection: result, useSubfolder: false }));
  };

  const handleScanCode = async () => {
    const trimmed = draft.codePath.trim();
    if (!trimmed) {
      setCodeError(kc.kod.yolYaz);
      return;
    }
    setScanningCode(true);
    setCodeError(null);
    const vaultRef = draft.inspection?.mode === "taninan_vault" ? draft.inspection.path : null;
    const { projects, error } = await scanCodeProjects(trimmed, vaultRef, dl);
    if (!mounted.current) return;
    setScanningCode(false);
    if (codePathRef.current !== trimmed) return; // tarama sürerken yol değişti: sonuç artık bu klasörün değil
    if (error) {
      setCodeError(error);
      return;
    }
    setScannedPath(trimmed);
    edit((d) => ({ ...d, projects }));
  };

  const toggleProject = (id: string) => {
    edit((d) => ({
      ...d,
      projects: d.projects.map((p) => (p.id === id && !p.already_in_vault ? { ...p, selected: !p.selected } : p)),
    }));
  };

  const toggleTool = (id: string) => {
    edit((d) => {
      const has = d.selectedTools.includes(id);
      const next = has ? d.selectedTools.filter((x) => x !== id) : [...d.selectedTools, id];
      return { ...d, selectedTools: next, onlyTerminal: next.length === 0 };
    });
  };

  const handleFinish = async () => {
    if (submitting || !canAdvanceWizard(draft)) return;
    setSubmitting(true);
    onSubmitting?.(true);
    setSubmitError(null);
    const err = await submitWizard({
      lang: draft.lang,
      user_name: draft.userName.trim(),
      vault_root: draft.vaultPath.trim(),
      use_subfolder: draft.useSubfolder,
      code_root: draft.codePath.trim() ? draft.codePath.trim() : null,
      projects: draft.projects,
      selected_tools: draft.onlyTerminal ? [] : draft.selectedTools,
      skill_profile: draft.skillProfile,
      link_instructions: draft.linkInstructions && !draft.onlyTerminal,
      agent_isolation: isolationOn,
      tanisma_aktar: tanismaPending && draft.inspection?.mode === "taninan_vault" && draft.tanismaAktar === true,
    });
    if (!mounted.current) { // kaydedilirken pencere kapandı: kurulum yine tamamlandı, taslak bir daha açılmasın
      if (!err) storeWizardDraft(null);
      return;
    }
    setSubmitting(false);
    if (err) {
      onSubmitting?.(false);
      setSubmitError(err);
      return;
    }
    touched.current = false;
    storeWizardDraft(null);
    onCompleted();
    onSubmitting?.(false);
    setFinished(true);
  };

  const nedenText = kc[draft.step].neden;
  const nextStep = nextWizardStep(draft.step);
  const prevStep = prevWizardStep(draft.step);

  /** Enter: metin alanında ve seçili kartta birincil eylem (denetle / tara / ilerle). Kurulumu başlatmaz. */
  const handleEnter = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Enter" || e.nativeEvent.isComposing || e.repeat) return;
    const el = e.target as HTMLElement;
    const textField = el instanceof HTMLInputElement && el.type === "text";
    const chosenCard = el.getAttribute("role") === "radio" && el.getAttribute("aria-checked") === "true";
    if (!textField && !chosenCard) return;
    e.preventDefault();
    if (draft.step === "vault" && !draft.inspection) {
      if (draft.vaultPath.trim() && !checkingVault) void handleInspectVault();
    } else if (draft.step === "kod" && draft.codePath.trim() && scannedPath !== draft.codePath.trim()) {
      if (!scanningCode) void handleScanCode();
    } else if (nextStep && canNext) {
      edit((d) => ({ ...d, step: nextStep }));
    }
  };

  if (finished) {
    const needsManualRestart = Boolean(status?.config?.restart_needed);
    return (
      <div ref={rootRef} className="dialog-root" data-testid="kurulum-sihirbazi">
        <div className="dialog-body stack" data-testid="sihirbaz-bitti" role="status">
          <span className="launch-name">{kc.bitti.baslik}</span>
          <span className="meta">{needsManualRestart ? kc.bitti.govde : kc.bitti.govdeOto}</span>
          <span className="meta faint">{needsManualRestart ? kc.bitti.yeniden : kc.bitti.yenidenOto}</span>
        </div>
        <div className="dialog-actions">
          <Button variant="primary" onClick={onFinish ?? onDismiss}>{kc.bitti.devam}</Button>
        </div>
      </div>
    );
  }

  return (
    <div ref={rootRef} className="dialog-root" data-testid="kurulum-sihirbazi">
      <div className="dialog-body stack" data-adim-yon={gecis.yon} onKeyDown={handleEnter}>
        <div className="wizard-steps" role="list" aria-label={kc.adimlarAria}>
          {WIZARD_STEPS.map((s, i) => (
            <span
              key={s.id}
              role="listitem"
              className="wizard-step"
              data-state={i === idx ? "active" : i < idx ? "done" : "todo"}
              aria-current={i === idx ? "step" : undefined}
              aria-label={`${i + 1}. ${kc.adimlar[s.id]}`}
              title={kc.adimlar[s.id]}
            >
              {i === idx ? `${i + 1}. ${kc.adimlar[s.id]}` : i + 1}
            </span>
          ))}
        </div>

        <span className="sr-only" role="status">{kc.adimSatiri(idx + 1, WIZARD_STEPS.length, kc.adimlar[draft.step])}</span>
        {!finished && (
          <p className="meta wizard-neden" data-testid="sihirbaz-neden">
            <strong>{kc.neden}</strong> {nedenText}
            {draft.step === "kod" && <> {kc.kod.aciklama}</>}
          </p>
        )}

        {draft.step === "dil" && (
          <div className="stack" data-testid="sihirbaz-adim-dil">
            <div className="wizard-profiles" role="radiogroup" aria-label={kc.dil.baslik} onKeyDown={radioGroupKeyDown}>
              <button
                type="button"
                role="radio"
                aria-checked={draft.lang !== "en"}
                tabIndex={draft.lang !== "en" ? 0 : -1}
                className={`card wizard-profile-card${draft.lang !== "en" ? " is-selected" : ""}`}
                onClick={() => edit((d) => ({ ...d, lang: "tr" }))}
              >
                <span className="launch-name">Türkçe (TR)</span>
                <span className="meta">{kc.dil.trAciklama}</span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={draft.lang === "en"}
                tabIndex={draft.lang === "en" ? 0 : -1}
                className={`card wizard-profile-card${draft.lang === "en" ? " is-selected" : ""}`}
                onClick={() => edit((d) => ({ ...d, lang: "en" }))}
              >
                <span className="launch-name">English (EN)</span>
                <span className="meta">{kc.dil.enAciklama}</span>
              </button>
            </div>
          </div>
        )}

        {draft.step === "hitap" && (
          <div className="stack" data-testid="sihirbaz-adim-hitap">
            <label className="stack">
              <span className="launch-name">{kc.hitap.baslik}</span>
              <Input
                aria-label={kc.adimlar.hitap}
                placeholder={kc.hitap.yer}
                value={draft.userName}
                maxLength={60}
                onChange={(e) => edit((d) => ({ ...d, userName: e.target.value }))}
              />
            </label>
            <span className="meta">
              {kc.hitap.dosyaNotu(draft.lang === "en" ? "00-ozet/About me.md" : "00-ozet/Beni tanı.md")}
            </span>
          </div>
        )}

        {draft.step === "vault" && (
          <div className="stack" data-testid="sihirbaz-adim-vault">
            <label className="stack">
              <span className="launch-name">{kc.vault.baslik}</span>
              <PathInput
                aria-label={kc.adimlar.vault}
                placeholder={draft.lang === "en" ? "D:/Notes/Vault" : "D:/Notlarim/Vault"}
                value={draft.vaultPath}
                onChange={(path) => {
                  // "Vault'ta zaten var" işaretleri önceki vault'undu: kalırsa yeni vault'a kart açılamazdı.
                  const staleProjects = draft.projects.some((p) => p.already_in_vault);
                  edit((d) => ({ ...d, vaultPath: path, inspection: null, useSubfolder: false, ...(staleProjects ? { projects: [] } : {}) }));
                  if (staleProjects) setScannedPath("");
                  setVaultError(null);
                }}
              />
            </label>
            <div>
              <Button variant="default" disabled={checkingVault || !draft.vaultPath.trim()} onClick={() => void handleInspectVault()}>
                {checkingVault ? kc.vault.denetleniyor : kc.vault.denetle}
              </Button>
            </div>
            {vaultError && <span className="meta error-text" role="alert">{vaultError}</span>}
            {notice && (
              <div className={`setting-row wizard-notice wizard-notice-${notice.tone}`} role={notice.tone === "error" ? "alert" : "status"} data-testid="sihirbaz-vault-durum">
                <div className="setting-copy">
                  <span className="launch-name">{notice.title}</span>
                  <span className="meta">{notice.detail}</span>
                </div>
              </div>
            )}
            {draft.inspection?.mode === "taninmayan_dolu" && (
              <label className="setting-row" data-testid="sihirbaz-alt-klasor">
                <span className="launch-name">
                  <input
                    type="checkbox"
                    checked={draft.useSubfolder}
                    onChange={(e) => edit((d) => ({ ...d, useSubfolder: e.target.checked }))}
                  />{" "}
                  {kc.vault.altKlasor(draft.inspection.subfolder_suggested || "Masa-vault")}
                </span>
              </label>
            )}
            {draft.inspection?.is_onedrive && onedriveWarning(draft.inspection, dl) && (
              <div className="setting-row wizard-notice wizard-notice-warn" role="alert" data-testid="sihirbaz-onedrive-uyari">
                <div className="setting-copy">
                  <span className="launch-name">{draft.lang === "en" ? "OneDrive warning" : "OneDrive uyarısı"}</span>
                  <span className="meta">{onedriveWarning(draft.inspection, dl)}</span>
                </div>
              </div>
            )}
          </div>
        )}

        {draft.step === "kod" && (
          <div className="stack" data-testid="sihirbaz-adim-kod">
            <label className="stack">
              <span className="launch-name">{kc.kod.baslik}</span>
              <PathInput
                aria-label={kc.adimlar.kod}
                placeholder={draft.lang === "en" ? "D:/Code" : "D:/Kod"}
                value={draft.codePath}
                onChange={(path) => {
                  // Liste önceki klasöründü: yeni yolla birlikte gönderilirse var olmayan projelere kart açılırdı.
                  edit((d) => ({ ...d, codePath: path, projects: [] }));
                  setScannedPath("");
                  setCodeError(null);
                }}
              />
            </label>
            <div>
              <Button variant="default" disabled={scanningCode || !draft.codePath.trim()} onClick={() => void handleScanCode()}>
                {scanningCode ? kc.kod.araniyor : kc.kod.ara}
              </Button>
            </div>
            {codeError && <span className="meta error-text" role="alert">{codeError}</span>}
            {codeError && <span className="meta">{kc.kod.taramaNotu}</span>}
            {!scanningCode && !codeError && draft.projects.length === 0 && scannedPath !== "" && scannedPath === draft.codePath.trim() && (
              <span className="meta" role="status" data-testid="sihirbaz-proje-yok">{kc.kod.bulunamadi}</span>
            )}
            {draft.projects.length > 0 && (
              <div className="stack" data-testid="sihirbaz-proje-listesi">
                <span className="meta" role="status">{kc.kod.sayac(draft.projects.length, draft.projects.filter((p) => p.selected && !p.already_in_vault).length)}</span>
                <span className="meta">
                  {draft.inspection?.mode === "taninan_vault" ? kc.kod.vaultaYazilmaz : kc.kod.kartYazilir}
                </span>
                {draft.projects.map((proj) => (
                  <label key={proj.id} className="setting-row">
                    <span className="setting-copy">
                      <span className="launch-name">
                        <input
                          type="checkbox"
                          checked={Boolean(proj.selected) && !proj.already_in_vault && draft.inspection?.mode !== "taninan_vault"}
                          disabled={Boolean(proj.already_in_vault) || draft.inspection?.mode === "taninan_vault"}
                          onChange={() => toggleProject(proj.id)}
                        />{" "}
                        {proj.name}
                      </span>
                      <span className="meta">
                        {proj.rel_code_path}
                        {proj.default_branch ? ` · ${proj.default_branch}` : ""}
                        {proj.already_in_vault ? (draft.lang === "en" ? " · Already in vault" : " · Vault'ta zaten var") : ""}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            )}
          </div>
        )}

        {draft.step === "araclar" && (
          <div className="stack" data-testid="sihirbaz-adim-araclar">
            <span className="meta">{kc.araclar.baslik}</span>
            <label className="setting-row">
              <span className="launch-name">
                <input
                  type="checkbox"
                  checked={draft.onlyTerminal}
                  onChange={(e) => {
                    const only = e.target.checked;
                    if (only) toolsBeforeTerminalOnly.current = draft.selectedTools;
                    const previous = toolsBeforeTerminalOnly.current;
                    edit((d) => ({
                      ...d,
                      onlyTerminal: only,
                      selectedTools: only ? [] : previous.length ? previous : ["claude", "agy"],
                    }));
                  }}
                />{" "}
                {kc.araclar.yalnizTerminal}
              </span>
            </label>
            {tools.filter((t) => t.target !== "obsidian").map((t) => {
              const checked = !draft.onlyTerminal && draft.selectedTools.includes(t.target);
              const canInstall = INSTALLABLE.has(t.target) && t.state !== "kurulu" && !status?.busy
                && lastFor(status, t.target as SetupTarget)?.phase !== "bitti";
              return (
                <div key={t.target} className="setting-row" data-testid={`sihirbaz-arac-${t.target}`}>
                  <label className="setting-copy">
                    <span className="launch-name">
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={draft.onlyTerminal}
                        onChange={() => toggleTool(t.target)}
                      />{" "}
                      {WIZARD_TOOL_LABEL[t.target]}
                    </span>
                    <span className="meta">
                      {t.state === "kurulu"
                        ? `${kc.araclar.kurulu}${t.version ? ` · ${t.version}` : ""}`
                        : t.state === "eski"
                          ? `${kc.araclar.eski}${t.version ? ` · ${t.version}` : ""}`
                          : t.state === "dogrulanamadi"
                            ? kc.araclar.dogrulanamadi
                            : kc.araclar.yok}
                    </span>
                  </label>
                  <div className="stack">
                    {(() => {
                      const prog = lastFor(status, t.target as SetupTarget);
                      return prog ? <span className={isFailure(prog) ? "meta error-text" : "meta"} role={isFailure(prog) ? "alert" : "status"}>{phaseText(prog, dl)}</span> : null;
                    })()}
                    {canInstall && (
                      <Button variant="default" onClick={() => void installSetupTargets([t.target as SetupTarget])}>{isFailure(lastFor(status, t.target as SetupTarget)) ? kc.hata.tekrar : kc.araclar.kur}</Button>
                    )}
                    {t.state === "yok" && (
                      <Button variant="ghost" onClick={() => void openExternalUrl(t.manual_url)}>{kc.araclar.elleKur}</Button>
                    )}
                  </div>
                </div>
              );
            })}
            {status?.busy && <div><Button variant="ghost" onClick={() => void cancelSetup()}>{kc.araclar.iptal}</Button></div>}
            <ObsidianRow tool={tools.find((t) => t.target === "obsidian")} status={status} kc={kc} lang={dl} />
            <label className="setting-row" data-testid="sihirbaz-talimat-bagla">
              <span className="setting-copy">
                <span className="launch-name">
                  <input
                    type="checkbox"
                    checked={draft.linkInstructions && !draft.onlyTerminal}
                    disabled={draft.onlyTerminal}
                    onChange={(e) => edit((d) => ({ ...d, linkInstructions: e.target.checked }))}
                  />{" "}
                  {kc.araclar.talimatBaslik}
                </span>
                <span className="meta">{kc.araclar.talimatAlt}</span>
              </span>
            </label>
            <label className="setting-row" data-testid="sihirbaz-ajan-yalitim">
              <span className="setting-copy">
                <span className="launch-name">
                  <input
                    type="checkbox"
                    checked={isolationOn}
                    disabled={!claudeSelected}
                    onChange={(e) => edit((d) => ({ ...d, agentIsolation: e.target.checked }))}
                  />{" "}
                  {kc.araclar.yalitimBaslik}
                </span>
                <span className="meta">{kc.araclar.yalitimAlt}</span>
              </span>
            </label>
          </div>
        )}

        {draft.step === "profil" && (
          <div className="stack" data-testid="sihirbaz-adim-profil">
            <span className="meta">{kc.profil.baslik}</span>
            <div className="wizard-profiles" role="radiogroup" aria-label={kc.adimlar.profil} onKeyDown={radioGroupKeyDown}>
              {SKILL_PROFILES.map((prof) => {
                const active = draft.skillProfile === prof.id;
                const pCopy = kc.profil.profiller[prof.id];
                return (
                  <button
                    key={prof.id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    tabIndex={active ? 0 : -1}
                    className={`card wizard-profile-card${active ? " is-selected" : ""}`}
                    onClick={() => edit((d) => ({ ...d, skillProfile: prof.id }))}
                  >
                    <span className="launch-name">{pCopy.ad}</span>
                    <span className="meta">{pCopy.aciklama}</span>
                  </button>
                );
              })}
            </div>
            {tanismaPending && draft.inspection?.mode === "taninan_vault" && (
              <label className="setting-row" data-testid="sihirbaz-tanisma-aktar">
                <span className="setting-copy">
                  <span className="launch-name">
                    <input
                      type="checkbox"
                      checked={draft.tanismaAktar === true}
                      onChange={(e) => edit((d) => ({ ...d, tanismaAktar: e.target.checked }))}
                    />{" "}
                    {kc.tanisma.aktarBaslik}
                  </span>
                  <span className="meta">{kc.tanisma.aktarAlt}</span>
                </span>
              </label>
            )}
            {tanismaPending && draft.inspection && draft.inspection.mode !== "taninan_vault" && (
              <span className="meta" data-testid="sihirbaz-tanisma-otomatik">{kc.tanisma.otomatik}</span>
            )}
            {submitError && (
              <div className="stack" role="alert" data-testid="sihirbaz-hata">
                <span className="meta error-text"><strong>{kc.hata.baslik}:</strong> {submitError}</span>
                <span className="meta">{kc.hata.korundu}</span>
              </div>
            )}
          </div>
        )}
        {blockReason && <span className="meta" role="status" data-testid="sihirbaz-neden-engel">{blockReason}</span>}
      </div>

      <div className="dialog-actions">
        {onSwitchClassic && (
          <Button variant="ghost" disabled={submitting} onClick={onSwitchClassic}>{kc.eylem.araGorunum}</Button>
        )}
        <Button variant="ghost" disabled={submitting} onClick={onDismiss}>{kc.eylem.atla}</Button>
        {prevStep && (
          <Button variant="default" disabled={submitting} onClick={() => edit((d) => ({ ...d, step: prevStep }))}>{kc.eylem.geri}</Button>
        )}
        {nextStep ? (
          <Button variant="primary" disabled={!canNext} onClick={() => edit((d) => ({ ...d, step: nextStep }))}>{kc.eylem.ileri}</Button>
        ) : (
          <Button variant="primary" disabled={!canNext} onClick={() => void handleFinish()}>
            {submitting ? kc.eylem.kaydediliyor : submitError ? kc.hata.tekrar : kc.eylem.bitir}
          </Button>
        )}
      </div>
    </div>
  );
}
