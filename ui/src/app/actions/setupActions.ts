// K4 + U3: kurulum sihirbazı, vault inceleme, depo tarama ve araç kurulumu eylemleri (yalnız kullanıcı onayıyla).
import { client } from "../connection";
import type {
  ProjectSuggestion, SetupProgress, SetupStatus, SetupWizardSubmitParams, VaultInspectResult, WizardState,
} from "../../lib/protocol.gen";
import { codeMissing, isRunning, mergeRpcStatus, SETUP_CODE_SKIP_KEY, SETUP_DISMISSED_KEY, vaultMissing } from "../../lib/setup";
import type { InstallTarget } from "../../lib/setup";
import { useStore } from "../../lib/store";
import { notifyActionError } from "./errorNotice";
import { setSetting } from "./sessionActions";

export async function refreshSetup(): Promise<SetupStatus | null> {
  try {
    const status = await client.request("setup.status", {});
    if (!Array.isArray(status?.tools)) return null; // bozuk/eski yanıt: ekran hiç açılmaz
    useStore.setState({ setup: status });
    return status;
  } catch {
    return null; // eski daemon: ekran hiç açılmaz
  }
}

/** Seçilen araçları sırayla kurar; her hedef için bitiş olayı (bitti/hata/atlandi-ag/iptal) beklenir. İptalde kuyruk durur. */
export async function installSetupTargets(targets: InstallTarget[]): Promise<void> {
  for (const target of targets) {
    let unsub = () => {};
    const done = new Promise<SetupProgress>((resolve) => {
      unsub = useStore.subscribe((s) => {
        const p = s.setup?.last?.find((x) => x.target === target);
        if (p && !isRunning(p)) resolve(p);
      });
    });
    try {
      // Önceki denemenin sonucu bitiş sayılmasın: yeni deneme başlayana dek son ilerleme temizlenir.
      useStore.setState((s) => ({ setup: s.setup && { ...s.setup, last: (s.setup.last ?? []).filter((x) => x.target !== target), busy: target } }));
      const reply = await client.request("setup.install", { target });
      useStore.setState((s) => ({ setup: mergeRpcStatus(s.setup, reply) }));
      if ((await done).phase === "iptal") return;
    } catch (e) {
      useStore.setState((s) => ({ setup: s.setup && { ...s.setup, busy: null, last: [...(s.setup.last ?? []), { target, phase: "hata", message: (e as Error).message || "Kurulum başlatılamadı" }] } }));
    } finally {
      unsub();
    }
  }
  await refreshSetup();
}

/** Vault (ve isteğe bağlı kod) klasörünü masa.local.toml'a yazdırır; hata iletisini döner, başarıda null. */
export async function configureVault(vaultRoot: string, codeRoot?: string): Promise<string | null> {
  try {
    const reply = await client.request("setup.configure", { vault_root: vaultRoot, code_root: codeRoot?.trim() ? codeRoot : null });
    useStore.setState((s) => ({ setup: s.setup ? { ...mergeRpcStatus(s.setup, reply), config: reply.config } : reply }));
    return null;
  } catch (e) {
    return (e as Error).message || "Ayar kaydedilemedi";
  }
}

export async function cancelSetup(): Promise<void> {
  try {
    const reply = await client.request("setup.cancel", {});
    useStore.setState((s) => ({ setup: mergeRpcStatus(s.setup, reply) }));
  } catch (e) {
    notifyActionError(e, "Kurulum iptal edilemedi");
  }
}

/** Pencereyi kapatır; kurulum sürmüyorsa ya da yeniden başlatma beklenmiyorsa bir daha kendiliğinden açılmaz (Ayarlar'dan açılır).
 * Sihirbaz tamamlanıp bitiş ekranından çıkıldığında (`completed: true`) bayat `restart_needed` olsa bile tercih kaydedilir. */
export async function dismissSetup(opts?: { completed?: boolean }): Promise<void> {
  useStore.setState({ setupOpen: false, setupInitialStep: null });
  const st = useStore.getState().setup;
  if (st?.busy || (!opts?.completed && st?.config?.restart_needed)) return; // kurulum sürerken ya da yeniden başlatma beklenirken "atla" sayılmaz
  try {
    await setSetting(SETUP_DISMISSED_KEY, true);
  } catch (e) {
    notifyActionError(e, "Kurulum tercihi kaydedilemedi");
  }
  if (st && codeMissing(st) && !vaultMissing(st) && st.config) {
    try {
      await setSetting(SETUP_CODE_SKIP_KEY, st.config.code_root);
    } catch (e) {
      notifyActionError(e, "Kod klasörü atlama tercihi kaydedilemedi");
    }
  }
}

/** U3: seçilen vault klasörünü inceler (boş / tanınan / tanınmayan dolu + OneDrive). */
export async function inspectVaultPath(path: string): Promise<{ result: VaultInspectResult | null; error: string | null }> {
  try {
    const result = await client.request("setup.inspect_vault", { path });
    return { result, error: null };
  } catch (e) {
    return { result: null, error: (e as Error).message || "Vault klasörü incelenemedi" };
  }
}

/** U3: kod klasöründeki 1-2 derinlikteki git depolarını tarar. */
export async function scanCodeProjects(
  codeRoot: string,
  vaultRoot?: string | null,
): Promise<{ projects: ProjectSuggestion[]; error: string | null }> {
  try {
    const res = await client.request("setup.scan_code_projects", {
      code_root: codeRoot,
      vault_root: vaultRoot?.trim() ? vaultRoot : null,
    });
    return { projects: res.projects ?? [], error: null };
  } catch (e) {
    return { projects: [], error: (e as Error).message || "Kod klasörü taranamadı" };
  }
}

/** U3: kayıtlı sihirbaz durumunu ve algılanan 4 ajan aracını okur. */
export async function fetchWizardStatus(): Promise<WizardState | null> {
  try {
    return await client.request("setup.wizard_status", {});
  } catch {
    return null;
  }
}

/** v0.4 P5: Vault eksik/kurulmamışken Tanışma Sihirbazı'ndan doğrudan kurulum sihirbazının vault adımına yönlendirir. */
export function openSetupAtVault(): void {
  useStore.setState({ setupOpen: true, setupInitialStep: "vault" });
}

/** U3: sihirbaz seçimlerini uygular (iskelet, proje kartları, masa.local.toml, durum.json); hata iletisi ya da null döner. */
export async function submitWizard(params: SetupWizardSubmitParams): Promise<string | null> {
  try {
    const reply = await client.request("setup.wizard_submit", params);
    useStore.setState((s) => ({ setup: s.setup ? { ...mergeRpcStatus(s.setup, reply), config: reply.config } : reply }));
    return null;
  } catch (e) {
    return (e as Error).message || "Kurulum tamamlanamadı";
  }
}
