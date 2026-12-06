// Otomatik güncelleme eylemleri: sürüm denetimi, doğrulanmış kurulum ve tercih kaydı.
import { setSetting } from "./sessionActions";
import { useStore } from "../../lib/store";
import {
  UPDATER_AUTO_KEY,
  UPDATER_CHANNEL_KEY,
  checkForUpdates,
  installUpdate,
  isAutoUpdateEnabled,
  parseUpdaterChannel,
} from "../../lib/updater";
import type { UpdateCheckResult, UpdateInstallResult, UpdaterChannel } from "../../lib/updater";

export function currentUpdaterChannel(): UpdaterChannel {
  return parseUpdaterChannel(useStore.getState().settings[UPDATER_CHANNEL_KEY]);
}

export async function checkAppUpdate(channel?: UpdaterChannel): Promise<UpdateCheckResult> {
  return checkForUpdates(channel ?? currentUpdaterChannel());
}

export async function installAppUpdate(channel?: UpdaterChannel): Promise<UpdateInstallResult> {
  return installUpdate(channel ?? currentUpdaterChannel());
}

export async function setAutoUpdateCheck(enabled: boolean): Promise<void> {
  await setSetting(UPDATER_AUTO_KEY, enabled);
}

export async function setUpdaterChannel(channel: UpdaterChannel): Promise<void> {
  await setSetting(UPDATER_CHANNEL_KEY, channel);
}

/** Açılışta çağrılmak üzere: otomatik denetim açık değilse ağa çıkmadan null döner. */
export async function runAutoUpdateCheckIfEnabled(): Promise<UpdateCheckResult | null> {
  const settings = useStore.getState().settings;
  if (!isAutoUpdateEnabled(settings)) return null;
  const channel = parseUpdaterChannel(settings[UPDATER_CHANNEL_KEY]);
  return checkForUpdates(channel);
}
