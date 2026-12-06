// Tauri v2 otomatik güncelleme yardımcıları ve IPC sarmalayıcıları (yalnız main görünümü).
import { insideTauri } from "./daemon";

export const UPDATER_AUTO_KEY = "updater_auto_check";
export const UPDATER_CHANNEL_KEY = "updater_channel";

export type UpdaterChannel = "stable" | "preview";

export interface UpdateCheckResult {
  configured: boolean;
  available: boolean;
  current_version: string;
  version: string | null;
  date: string | null;
  body: string | null;
  channel: UpdaterChannel;
  reason: string | null;
}

export interface UpdateInstallResult {
  installed: boolean;
  version: string | null;
  daemon_stopped: boolean;
}

interface TauriWindow {
  __TAURI_INTERNALS__?: { invoke(cmd: string, args?: unknown): Promise<unknown> };
}

const tauri = () => (typeof window === "undefined" ? undefined : (window as unknown as TauriWindow).__TAURI_INTERNALS__);

export function parseUpdaterChannel(raw: unknown): UpdaterChannel {
  return raw === "preview" ? "preview" : "stable";
}

export function isAutoUpdateEnabled(settings: Record<string, unknown>): boolean {
  return settings[UPDATER_AUTO_KEY] !== false;
}

export async function checkForUpdates(channel: UpdaterChannel = "stable"): Promise<UpdateCheckResult> {
  const t = tauri();
  if (!t || !insideTauri()) {
    return {
      configured: false,
      available: false,
      current_version: "",
      version: null,
      date: null,
      body: null,
      channel,
      reason: "tauri_disinda",
    };
  }
  const raw = (await t.invoke("updater_check", { channel })) as Partial<UpdateCheckResult> | null;
  return {
    configured: Boolean(raw?.configured),
    available: Boolean(raw?.available),
    current_version: typeof raw?.current_version === "string" ? raw.current_version : "",
    version: typeof raw?.version === "string" ? raw.version : null,
    date: typeof raw?.date === "string" ? raw.date : null,
    body: typeof raw?.body === "string" ? raw.body : null,
    channel: parseUpdaterChannel(raw?.channel ?? channel),
    reason: typeof raw?.reason === "string" ? raw.reason : null,
  };
}

export async function installUpdate(channel: UpdaterChannel = "stable"): Promise<UpdateInstallResult> {
  const t = tauri();
  if (!t || !insideTauri()) {
    return { installed: false, version: null, daemon_stopped: false };
  }
  const raw = (await t.invoke("updater_install", { channel })) as Partial<UpdateInstallResult> | null;
  return {
    installed: Boolean(raw?.installed),
    version: typeof raw?.version === "string" ? raw.version : null,
    daemon_stopped: Boolean(raw?.daemon_stopped),
  };
}
