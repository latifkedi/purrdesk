// U3: 6 adımlı ilk açılış sihirbazı (Dil, Hitap, Vault, Kod, Ajan araçları, Skill profili).
import { useEffect, useRef, useState } from "react";
import {
  cancelSetup, fetchWizardStatus, inspectVaultPath, installSetupTargets, scanCodeProjects, submitWizard,
} from "../app/actions";
import { openExternalUrl } from "../lib/daemon";
import { OBSIDIAN_DOWNLOAD_URL } from "../lib/obsidian";
import type { SetupStatus, WizardToolStatus } from "../lib/protocol.gen";
import {
  canAdvanceWizard, initialWizardDraft, isFailure, isRunning, lastFor, nextWizardStep, phaseText, prevWizardStep, SKILL_PROFILES,
  stepIndex, vaultModeNotice, WIZARD_STEPS, WIZARD_TOOL_LABEL,
} from "../lib/setup";
import type { SetupTarget, WizardDraft, WizardStepId } from "../lib/setup";
import { kurulumCopy, type KurulumCopy } from "../metin/kurulum";
import { Button, Input, restoreDialogFocus } from "./ui";

function ObsidianRow({ tool, status, kc }: { tool: WizardToolStatus | undefined; status: SetupStatus | null; kc: KurulumCopy }) {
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
        {prog && !installed && <span className={failed ? "meta error-text" : "meta"} role={failed ? "alert" : "status"}>{phaseText(prog)}</span>}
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
  const [draft, setDraft] = useState<WizardDraft>(() => ({
    ...initialWizardDraft(null, status?.config ?? null),
    step: initialStep ?? "dil",
    ...(initialLang ? { lang: initialLang } : {}),
  }));
  const [tools, setTools] = useState<WizardToolStatus[]>(() => fallbackTools(status));
  const [checkingVault, setCheckingVault] = useState(false);
  const [vaultError, setVaultError] = useState<string | null>(null);
  const [scanningCode, setScanningCode] = useState(false);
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

  // Obsidian kurulumu bitince algılamayı tazele (durum listesinde yalnız sihirbaz algılaması taşır).
  const obsidianPhase = lastFor(status, "obsidian")?.phase;
  useEffect(() => {
    if (obsidianPhase !== "bitti") return;
    void fetchWizardStatus().then((ws) => {
      if (mounted.current && ws?.detected_tools?.length) setTools(ws.detected_tools);
    });
  }, [obsidianPhase]);

  useEffect(() => {
    mounted.current = true;
    void fetchWizardStatus().then((ws) => {
      if (!mounted.current || !ws) return;
      if (ws.detected_tools && ws.detected_tools.length > 0) setTools(ws.detected_tools);
      setTanismaPending(ws.tanisma_bekliyor === true);
      setDraft((cur) => {
        // Kullanıcı zaten yazmaya başladıysa üstüne yazma
        if (cur.vaultPath || cur.userName || cur.step !== (initialStep ?? "dil")) return cur;
        return { ...initialWizardDraft(ws, status?.config ?? null), step: cur.step };
      });
    });
    return () => { mounted.current = false; };
  }, [status?.config, initialStep]);

  const idx = stepIndex(draft.step);
  const kc = kurulumCopy(draft.lang);
  const notice = vaultModeNotice(draft.inspection, draft.useSubfolder, draft.lang);
  const canNext = canAdvanceWizard(draft) && !checkingVault && !submitting;

  const handleInspectVault = async () => {
    const trimmed = draft.vaultPath.trim();
    if (!trimmed) {
      setVaultError(kc.vault.yolYaz);
      return;
    }
    setCheckingVault(true);
    setVaultError(null);
    const { result, error } = await inspectVaultPath(trimmed);
    if (!mounted.current) return;
    setCheckingVault(false);
    if (error || !result) {
      setDraft((d) => ({ ...d, inspection: null, useSubfolder: false }));
      setVaultError(error || (draft.lang === "en" ? "Could not inspect vault folder" : "Vault incelenemedi"));
      return;
    }
    setDraft((d) => ({ ...d, inspection: result, useSubfolder: false }));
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
    const { projects, error } = await scanCodeProjects(trimmed, vaultRef);
    if (!mounted.current) return;
    setScanningCode(false);
    if (error) {
      setCodeError(error);
      return;
    }
    setDraft((d) => ({ ...d, projects }));
  };

  const toggleProject = (id: string) => {
    setDraft((d) => ({
      ...d,
      projects: d.projects.map((p) => (p.id === id && !p.already_in_vault ? { ...p, selected: !p.selected } : p)),
    }));
  };

  const toggleTool = (id: string) => {
    setDraft((d) => {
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
    if (!mounted.current) return;
    setSubmitting(false);
    if (err) {
      onSubmitting?.(false);
      setSubmitError(err);
      return;
    }
    onCompleted();
    onSubmitting?.(false);
    setFinished(true);
  };

  const nedenText = kc[draft.step].neden;
  const nextStep = nextWizardStep(draft.step);
  const prevStep = prevWizardStep(draft.step);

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
      <div className="dialog-body stack">
        <div className="wizard-steps" role="list" aria-label={kc.adimlarAria}>
          {WIZARD_STEPS.map((s, i) => (
            <span
              key={s.id}
              role="listitem"
              className="wizard-step"
              data-state={i === idx ? "active" : i < idx ? "done" : "todo"}
            >
              {i + 1}. {kc.adimlar[s.id]}
            </span>
          ))}
        </div>

        <span className="meta faint">{kc.adimSatiri(idx + 1, WIZARD_STEPS.length, kc.adimlar[draft.step])}</span>
        {!finished && (
          <p className="meta wizard-neden" data-testid="sihirbaz-neden">
            <strong>{kc.neden}</strong> {nedenText}
            {draft.step === "kod" && <> {kc.kod.aciklama}</>}
          </p>
        )}

        {draft.step === "dil" && (
          <div className="stack" data-testid="sihirbaz-adim-dil">
            <div className="wizard-profiles" role="radiogroup" aria-label={kc.dil.baslik}>
              <button
                type="button"
                role="radio"
                aria-checked={draft.lang !== "en"}
                className={`card wizard-profile-card${draft.lang !== "en" ? " is-selected" : ""}`}
                onClick={() => setDraft((d) => ({ ...d, lang: "tr" }))}
              >
                <span className="launch-name">Türkçe (TR)</span>
                <span className="meta">{kc.dil.trAciklama}</span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={draft.lang === "en"}
                className={`card wizard-profile-card${draft.lang === "en" ? " is-selected" : ""}`}
                onClick={() => setDraft((d) => ({ ...d, lang: "en" }))}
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
                onChange={(e) => setDraft((d) => ({ ...d, userName: e.target.value }))}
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
              <Input
                aria-label={kc.adimlar.vault}
                placeholder="D:/Notlarim/Vault"
                value={draft.vaultPath}
                onChange={(e) => {
                  setDraft((d) => ({ ...d, vaultPath: e.target.value, inspection: null, useSubfolder: false }));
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
                    onChange={(e) => setDraft((d) => ({ ...d, useSubfolder: e.target.checked }))}
                  />{" "}
                  {kc.vault.altKlasor(draft.inspection.subfolder_suggested || "Masa-vault")}
                </span>
              </label>
            )}
            {draft.inspection?.is_onedrive && draft.inspection.onedrive_warning && (
              <div className="setting-row wizard-notice wizard-notice-warn" role="alert" data-testid="sihirbaz-onedrive-uyari">
                <div className="setting-copy">
                  <span className="launch-name">{draft.lang === "en" ? "OneDrive warning" : "OneDrive uyarısı"}</span>
                  <span className="meta">{draft.inspection.onedrive_warning}</span>
                </div>
              </div>
            )}
          </div>
        )}

        {draft.step === "kod" && (
          <div className="stack" data-testid="sihirbaz-adim-kod">
            <label className="stack">
              <span className="launch-name">{kc.kod.baslik}</span>
              <Input
                aria-label={kc.adimlar.kod}
                placeholder="D:/Kod"
                value={draft.codePath}
                onChange={(e) => {
                  setDraft((d) => ({ ...d, codePath: e.target.value }));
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
            {draft.projects.length > 0 && (
              <div className="stack" data-testid="sihirbaz-proje-listesi">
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
                  onChange={(e) => setDraft((d) => ({
                    ...d,
                    onlyTerminal: e.target.checked,
                    selectedTools: e.target.checked ? [] : ["claude", "agy"],
                  }))}
                />{" "}
                {kc.araclar.yalnizTerminal}
              </span>
            </label>
            {tools.filter((t) => t.target !== "obsidian").map((t) => {
              const checked = !draft.onlyTerminal && draft.selectedTools.includes(t.target);
              const canInstall = INSTALLABLE.has(t.target) && t.state !== "kurulu" && !status?.busy;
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
                      return prog ? <span className={isFailure(prog) ? "meta error-text" : "meta"} role={isFailure(prog) ? "alert" : "status"}>{phaseText(prog)}</span> : null;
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
            <ObsidianRow tool={tools.find((t) => t.target === "obsidian")} status={status} kc={kc} />
            <label className="setting-row" data-testid="sihirbaz-talimat-bagla">
              <span className="setting-copy">
                <span className="launch-name">
                  <input
                    type="checkbox"
                    checked={draft.linkInstructions && !draft.onlyTerminal}
                    disabled={draft.onlyTerminal}
                    onChange={(e) => setDraft((d) => ({ ...d, linkInstructions: e.target.checked }))}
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
                    onChange={(e) => setDraft((d) => ({ ...d, agentIsolation: e.target.checked }))}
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
            <div className="wizard-profiles" role="radiogroup" aria-label={kc.adimlar.profil}>
              {SKILL_PROFILES.map((prof) => {
                const active = draft.skillProfile === prof.id;
                const pCopy = kc.profil.profiller[prof.id];
                return (
                  <button
                    key={prof.id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    className={`card wizard-profile-card${active ? " is-selected" : ""}`}
                    onClick={() => setDraft((d) => ({ ...d, skillProfile: prof.id }))}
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
                      onChange={(e) => setDraft((d) => ({ ...d, tanismaAktar: e.target.checked }))}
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
      </div>

      <div className="dialog-actions">
        {onSwitchClassic && (
          <Button variant="ghost" disabled={submitting} onClick={onSwitchClassic}>{kc.eylem.araGorunum}</Button>
        )}
        <Button variant="ghost" disabled={submitting} onClick={onDismiss}>{kc.eylem.atla}</Button>
        {prevStep && (
          <Button variant="default" disabled={submitting} onClick={() => setDraft((d) => ({ ...d, step: prevStep }))}>{kc.eylem.geri}</Button>
        )}
        {nextStep ? (
          <Button variant="primary" disabled={!canNext} onClick={() => setDraft((d) => ({ ...d, step: nextStep }))}>{kc.eylem.ileri}</Button>
        ) : (
          <Button variant="primary" disabled={!canNext} onClick={() => void handleFinish()}>
            {submitting ? kc.eylem.kaydediliyor : submitError ? kc.hata.tekrar : kc.eylem.bitir}
          </Button>
        )}
      </div>
    </div>
  );
}
