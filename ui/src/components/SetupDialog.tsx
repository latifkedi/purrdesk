// K4 + U3: ilk açılış kurulumu ve 6 adımlı vault/proje sihirbazı. Sorulmadan hiçbir şey inmez.
import { useEffect, useState } from "react";
import { cancelSetup, configureVault, dismissSetup, installSetupTargets, refreshSetup } from "../app/actions";
import { openExternalUrl } from "../lib/daemon";
import {
  codeMissing, defaultSelection, installLabel, isFailure, isRunning, lastFor, LOGIN_HINT,
  isPresent, phaseText, selectedTargets, shouldStartInWizard, TARGET_LABEL, toolText, vaultMissing,
} from "../lib/setup";
import type { SetupTarget } from "../lib/setup";
import { useStore } from "../lib/store";
import { kurulumCopy, type KurulumLang } from "../metin/kurulum";
import { SetupWizard } from "./SetupWizard";
import { Button, Dialog, Input, restoreDialogFocus } from "./ui";

export function SetupDialog() {
  const open = useStore((s) => s.setupOpen);
  const status = useStore((s) => s.setup);
  const initialStep = useStore((s) => s.setupInitialStep);
  const [sel, setSel] = useState<Record<SetupTarget, boolean>>({ claude: true, agy: true });
  const [wizardOverride, setWizardOverride] = useState<boolean | null>(null);
  useEffect(() => {
    if (open) {
      void refreshSetup().then((st) => st && setSel(defaultSelection(st)));
    }
  }, [open]);
  const [vaultPath, setVaultPath] = useState("");
  const [codePath, setCodePath] = useState("");
  const [vaultError, setVaultError] = useState<string | null>(null);
  const cfg = status?.config ?? null;
  const busy = !!status?.busy;
  const targets = selectedTargets(sel, status);
  const allDone = !!status && status.tools.every(isPresent);
  const restartNeeded = Boolean(cfg?.restart_needed);
  // Kur sürerken (busy/submitting) ya da bitince (wizardDone) sihirbaz kapanmaz: taslak ve bitiş ekranı diyalogda kalır.
  const [wizardDone, setWizardDone] = useState(false);
  const [wizardSubmitting, setWizardSubmitting] = useState(false);
  const [wizardLang, setWizardLang] = useState<KurulumLang>("tr");
  const showWizard = wizardDone || wizardSubmitting || (!restartNeeded && (wizardOverride ?? (initialStep !== null || shouldStartInWizard(status))));
  useEffect(() => {
    if (!open || typeof document === "undefined") return;
    restoreDialogFocus(document.querySelector<HTMLElement>(".setup-dialog"), !showWizard);
  }, [open, showWizard, busy]);
  const closeDialog = (opts?: { completed?: boolean }) => {
    setWizardOverride(null);
    setWizardDone(false);
    setWizardSubmitting(false);
    setWizardLang("tr");
    void dismissSetup(opts);
  };

  const dialogTitle = showWizard ? kurulumCopy(wizardLang).baslik : "İlk kurulum";

  return (
    <Dialog open={open} onClose={() => closeDialog(wizardDone ? { completed: true } : undefined)} title={dialogTitle} className="setup-dialog">
      {showWizard ? (
        <SetupWizard
          status={status}
          onDismiss={() => closeDialog()}
          onSwitchClassic={() => setWizardOverride(false)}
          onSubmitting={setWizardSubmitting}
          onCompleted={() => setWizardDone(true)}
          onFinish={() => closeDialog({ completed: true })}
          onLangChange={setWizardLang}
          initialStep={initialStep}
        />
      ) : (
        <>
          <div className="dialog-body stack" data-testid="kurulum-ekrani">
            {cfg && (vaultMissing(status) || codeMissing(status) || cfg.restart_needed) && (
              <div className="setting-row" data-testid="kurulum-vault" role="alert">
                <div className="setting-copy">
                  <span className="launch-name">{cfg.restart_needed ? "Klasör ayarı kaydedildi" : vaultMissing(status) ? "Vault klasörü bulunamadı" : "Kod klasörü bulunamadı"}</span>
                  <span className="meta">
                    {cfg.restart_needed
                      ? "Değişiklik Purrdesk yeniden açılınca geçerli olur: sistem tepsisindeki Purrdesk simgesinden çık, sonra yeniden aç."
                      : vaultMissing(status)
                        ? `Proje ve notlar bu yüzden görünmüyor (aranan: ${cfg.vault_root}). Vault klasörünün tam yolunu yaz.`
                        : `Kod klasörü görünmüyor (aranan: ${cfg.code_root}). Kod klasörünün tam yolunu yaz.`}
                  </span>
                </div>
                {!cfg.restart_needed && (
                  <div className="stack">
                    {vaultMissing(status) && (
                      <Input aria-label="Vault klasörü" placeholder="D:/Notlarim/Vault" value={vaultPath}
                        onChange={(e) => { setVaultPath(e.target.value); setVaultError(null); }} />
                    )}
                    {codeMissing(status) && (
                      <Input aria-label="Kod klasörü" placeholder="D:/Kod" value={codePath}
                        onChange={(e) => { setCodePath(e.target.value); setVaultError(null); }} />
                    )}
                    {vaultError && <span className="meta error-text" role="alert">{vaultError}</span>}
                    <Button variant="primary"
                      disabled={vaultMissing(status) ? !vaultPath.trim() : !codePath.trim()}
                      onClick={() => void configureVault(vaultMissing(status) ? vaultPath : cfg.vault_root, codeMissing(status) ? codePath : undefined).then(setVaultError)}>
                      Yolu kaydet
                    </Button>
                  </div>
                )}
              </div>
            )}
            {cfg && cfg.accounts === 0 && (
              <span className="meta faint" data-testid="kurulum-hesap">
                AI hesabı tanımlı değil. Ayarlar &gt; AI hesapları bölümünden hesap ekleyebilirsin.
              </span>
            )}
            <span className="meta">
              Purrdesk, Claude Code ve Antigravity ile çalışır. Seçtiklerin resmi kurulum betikleriyle, pencere açmadan kurulur.
              Sen onaylamadan hiçbir şey indirilmez.
            </span>
            {(status?.tools ?? []).map((t) => {
              const prog = lastFor(status, t.target);
              const failed = isFailure(prog);
              const installed = t.state === "kurulu";
              return (
                <div key={t.target} className="setup-tool-row" data-testid={`kurulum-${t.target}`}>
                  <div className="setup-tool-head">
                    {installed ? (
                      <span className="setup-tool-label launch-name">
                        <span>{TARGET_LABEL[t.target]}</span>
                        <span className="setup-installed-badge" data-testid={`kurulu-rozet-${t.target}`}>Kurulu ✓</span>
                      </span>
                    ) : (
                      <label className="setup-tool-label launch-name">
                        <input
                          type="checkbox"
                          checked={sel[t.target]}
                          disabled={busy}
                          aria-label={`${TARGET_LABEL[t.target]} kur`}
                          onChange={(e) => setSel({ ...sel, [t.target]: e.target.checked })}
                        />
                        <span>{TARGET_LABEL[t.target]}</span>
                      </label>
                    )}
                    {(failed || (t.state === "yok" && !busy && prog?.phase !== "bitti")) && (
                      <Button variant="ghost" onClick={() => void openExternalUrl(t.manual_url)}>Elle kurulum</Button>
                    )}
                  </div>
                  <div className="setup-tool-meta">
                    <span className="meta">{toolText(t)}</span>
                    {t.note && !installed && <span className="meta faint">{t.note}</span>}
                    {prog && <span className={failed ? "meta error-text" : "meta"} role={failed ? "alert" : "status"}>{phaseText(prog)}</span>}
                    {installed && <span className="meta faint setup-tool-hint">{LOGIN_HINT[t.target]}</span>}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="dialog-actions">
            {busy ? (
              <Button onClick={() => void cancelSetup()}>İptal</Button>
            ) : (
              <>
                {!restartNeeded && (
                  <Button variant="ghost" onClick={() => setWizardOverride(true)}>Kurulum sihirbazı</Button>
                )}
                <Button variant={allDone ? "primary" : "ghost"} onClick={() => closeDialog()}>{allDone || restartNeeded ? "Kapat" : "Atla"}</Button>
                {!allDone && (
                  <Button variant="primary" disabled={targets.length === 0} onClick={() => void installSetupTargets(targets)}>
                    {installLabel(status, targets)}
                  </Button>
                )}
              </>
            )}
          </div>
          {status?.tools.some((t) => isRunning(lastFor(status, t.target))) && <span className="sr-only" role="status">Kurulum sürüyor</span>}
        </>
      )}
    </Dialog>
  );
}
