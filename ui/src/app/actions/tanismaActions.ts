// v0.4 P3 + P5: Tanışma Sihirbazı RPC eylemleri ve kalıcı durum eşitlemesi (yalnız yerel daemon'a; cevap metinleri loglanmaz).
import { client } from "../connection";
import type {
  TanismaDismissResult,
  TanismaFinishParams,
  TanismaFinishResult,
  TanismaGetResult,
  TanismaSaveDraftParams,
  TanismaSaveDraftResult,
} from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { TANISMA_STATUS_KEY } from "../../components/tanisma/tanismaLogic";
import type { TanismaLang, TanismaStatus } from "../../components/tanisma/tanismaLogic";
import {
  LOCAL_TANISMA_CANDIDATE,
  LOCAL_TANISMA_INVITE_SEEN,
  safeLocal,
  TANISMA_INVITE_SEEN_KEY,
  writeFlag,
  writeLocalTanismaStatus,
} from "../../onboarding/logic";
import { setSetting } from "./sessionActions";

export type TanismaIntent = "resume" | "restart" | "review";

function syncTanismaPersistence(status: TanismaStatus, opts: { writeDaemonSetting?: boolean; clearCandidate?: boolean } = {}): void {
  useStore.setState({ tanismaStatus: status });
  const local = safeLocal();
  writeLocalTanismaStatus(local, status);
  if (opts.clearCandidate) {
    writeFlag(local, LOCAL_TANISMA_CANDIDATE, false);
  }
  if (opts.writeDaemonSetting) {
    void setSetting(TANISMA_STATUS_KEY, status).catch(() => undefined);
  }
}

export function openTanisma(opts?: { intent?: TanismaIntent; auto?: boolean }): void {
  useStore.setState({
    tanismaOpen: true,
    tanismaIntent: opts?.intent ?? "resume",
    tanismaAutoOpened: Boolean(opts?.auto),
    tanismaDismissWarningOpen: false,
  });
}

export function closeTanisma(): void {
  useStore.setState({
    tanismaOpen: false,
    tanismaAutoOpened: false,
    tanismaDismissWarningOpen: false,
  });
}

export function openTanismaDismissWarning(): void {
  useStore.setState({ tanismaDismissWarningOpen: true });
}

export function closeTanismaDismissWarning(): void {
  useStore.setState({ tanismaDismissWarningOpen: false });
}

export async function markTanismaInviteSeen(): Promise<void> {
  writeFlag(safeLocal(), LOCAL_TANISMA_INVITE_SEEN, true);
  try {
    await setSetting(TANISMA_INVITE_SEEN_KEY, true);
  } catch {
    // Yerel bayrak zaten yazıldı; daemon hatası kullanıcıyı engellemez.
  }
}

export async function fetchTanisma(lang?: TanismaLang): Promise<{ data: TanismaGetResult | null; error: string | null }> {
  try {
    const data = await client.request("tanisma.get", lang ? { lang } : {});
    if (data?.state?.status) {
      useStore.setState({ tanismaStatus: data.state.status });
      if (data.state.status !== "baslamadi") {
        writeLocalTanismaStatus(safeLocal(), data.state.status);
      }
    }
    return { data, error: null };
  } catch (e) {
    return { data: null, error: (e as Error).message || "Tanışma soruları yüklenemedi" };
  }
}

export async function saveTanismaDraft(
  params: TanismaSaveDraftParams,
): Promise<{ data: TanismaSaveDraftResult | null; error: string | null }> {
  try {
    const data = await client.request("tanisma.save_draft", params);
    if (data?.state?.status) {
      syncTanismaPersistence(data.state.status, {
        writeDaemonSetting: true,
        clearCandidate: data.state.status !== "baslamadi",
      });
    }
    return { data, error: null };
  } catch (e) {
    return { data: null, error: (e as Error).message || "Taslak kaydedilemedi" };
  }
}

export async function finishTanisma(
  params: TanismaFinishParams,
): Promise<{ data: TanismaFinishResult | null; error: string | null }> {
  try {
    const data = await client.request("tanisma.finish", params);
    writeFlag(safeLocal(), LOCAL_TANISMA_INVITE_SEEN, true);
    void setSetting(TANISMA_INVITE_SEEN_KEY, true).catch(() => undefined);
    if (data?.state?.status) {
      syncTanismaPersistence(data.state.status, { writeDaemonSetting: true, clearCandidate: true });
    }
    return { data, error: null };
  } catch (e) {
    return { data: null, error: (e as Error).message || "Tanışma kaydedilemedi" };
  }
}

export async function dismissTanisma(
  reason?: string,
): Promise<{ data: TanismaDismissResult | null; error: string | null }> {
  try {
    const data = await client.request("tanisma.dismiss", reason ? { reason } : {});
    syncTanismaPersistence(data?.state?.status ?? "reddedildi", { writeDaemonSetting: true, clearCandidate: true });
    writeFlag(safeLocal(), LOCAL_TANISMA_INVITE_SEEN, true);
    void setSetting(TANISMA_INVITE_SEEN_KEY, true).catch(() => undefined);
    return { data, error: null };
  } catch (e) {
    return { data: null, error: (e as Error).message || "Tanışma durumu güncellenemedi" };
  }
}

/**
 * v0.4 P5: Uyarı onaylandıktan sonra reddetme kararını kalıcı olarak kaydeder ve sihirbazı kapatır.
 * Hem daemon (`tanisma.dismiss` + `settings.set tanisma_durum="reddedildi"`) hem `localStorage` güncellenir.
 */
export async function confirmDismissTanisma(reason = "user_dismiss"): Promise<{ ok: boolean; error: string | null }> {
  const local = safeLocal();
  writeLocalTanismaStatus(local, "reddedildi");
  writeFlag(local, LOCAL_TANISMA_CANDIDATE, false);
  writeFlag(local, LOCAL_TANISMA_INVITE_SEEN, true);
  useStore.setState({
    tanismaStatus: "reddedildi",
    tanismaOpen: false,
    tanismaAutoOpened: false,
    tanismaDismissWarningOpen: false,
  });

  const [rpcRes] = await Promise.all([
    client.request("tanisma.dismiss", { reason }).then(
      () => ({ error: null as string | null }),
      (e: Error) => ({ error: e.message || "Tanışma durumu güncellenemedi" }),
    ),
    setSetting(TANISMA_STATUS_KEY, "reddedildi").catch(() => undefined),
    setSetting(TANISMA_INVITE_SEEN_KEY, true).catch(() => undefined),
  ]);
  return { ok: rpcRes.error === null, error: rpcRes.error };
}
