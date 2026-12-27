// Oturum geri yükleme, çıkış, ayar ve görünüm durumu kalıcılığı eylemleri.
import { client } from "../connection";
import { mergeRestoredLayout } from "../../lib/p27";
import { PINS_KEY, readPins, withPin } from "../../lib/projects";
import type { Pin } from "../../lib/projects";
import type { JsonValue } from "../../lib/protocol.gen";
import { toUiState, UI_STATE_KEY } from "../../lib/route";
import type { Route } from "../../lib/route";
import { useStore } from "../../lib/store";
import { paneIdForPage, reconcile, removePane } from "../../terminal/layout";
import { movePaneSizes } from "../../terminal/paneSizes";
import { notifyActionError } from "./errorNotice";
import { commitLayout, liveLayout } from "./terminalActions";
import { t } from "../../lib/dil";
import { daemonText } from "../../metin/daemon";

/**
 * P27: son düzeni geri yükler. Daemon terminalleri aynı profil/proje/hesapla açar (Claude: --resume); açılanlar
 * kayıtlı sekme düzeniyle mevcut düzenin sonuna eklenir. Açılamayanlar ve farklar üst çubukta listelenir.
 */
let restoring = false;
export async function restoreLayout(): Promise<{ opened: number; failed: string[] } | null> {
  if (restoring) return null;
  restoring = true;
  try {
    const res = await client.request("restore.run", {});
    const s = useStore.getState();
    for (const o of res.opened) s.pushEvent("terminal.opened", o.terminal);
    useStore.setState({ restore: null });
    // açılan terminaller canlı düzende kendi sekmelerine düşmüştür: önce çıkarılır, sonra kayıtlı bölme düzeniyle eklenir
    const base = res.opened.reduce((l, o) => removePane(l, o.terminal.id), liveLayout());
    const after = useStore.getState();
    movePaneSizes(res.layout);
    const aliveIds = [...after.terminals.map((t) => t.id), ...after.browserPages.map((p) => paneIdForPage(p.id))];
    commitLayout(reconcile(mergeRestoredLayout(base, res.layout), aliveIds));
    const offerItems = new Map((s.restore?.items ?? []).map((i) => [i.key, i.title]));
    const failed = res.failed.map((f) => `${offerItems.get(f.key) ?? f.key}: ${daemonText(f.reason)}`);
    const notes = res.opened.flatMap((o) => (o.note ? [`${o.terminal.title} (${daemonText(o.note)})`] : []));
    if (failed.length || notes.length) {
      useStore.getState().set({ notice: [failed.length ? t(`Açılamadı: ${failed.join(" · ")}`, `Couldn't open: ${failed.join(" · ")}`) : "", notes.join(" · ")].filter(Boolean).join(" — ") });
    }
    if (res.opened[0]) useStore.getState().go("terminals", { terminalId: res.opened[0].terminal.id });
    return { opened: res.opened.length, failed };
  } catch (e) {
    notifyActionError(e, t("Son düzen geri yüklenemedi", "Couldn't restore the last layout"));
    return null;
  } finally {
    restoring = false;
  }
}

export async function dismissRestore(): Promise<void> {
  useStore.setState({ restore: null });
  try {
    await client.request("restore.dismiss", {});
  } catch (e) {
    notifyActionError(e, t("Geri yükleme kapatma kaydedilemedi", "Couldn't save dismissing the restore"));
  }
}

let quitting = false;
/** Tepsi "Çık ve terminalleri kapat": daemon terminalleri öldürerek kapanır; en çok 3 sn beklenir (kabuk sonra çıkar). */
export async function quitAndCloseTerminals(): Promise<void> {
  if (quitting) return;
  quitting = true;
  try {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const limit = new Promise<void>((resolve) => { timer = setTimeout(resolve, 3000); });
    try {
      await Promise.race([client.request("daemon.shutdown", { kill_terminals: true }), limit]);
    } finally {
      clearTimeout(timer);
    }
  } finally {
    quitting = false;
  }
}

export async function setSetting(key: string, value: JsonValue): Promise<void> {
  const before = useStore.getState().settings;
  useStore.setState({ settings: { ...before, [key]: value } });
  try {
    await client.request("settings.set", { key, value });
  } catch (e) {
    // Yalnız bu anahtar geri alınır: arada değişen başka ayarlar (ör. art arda iki anahtar) ezilmez.
    const now = { ...useStore.getState().settings };
    if (now[key] === value) {
      if (key in before) now[key] = before[key]; else delete now[key];
      useStore.setState({ settings: now });
    }
    throw e;
  }
}

/** Arka planda son aktif görünümü kaydeder; bağlantı kopuksa sessiz no-op. */
export function persistUiState(route: Pick<Route, "view" | "projectId" | "panelId">): void {
  const next = toUiState(route);
  useStore.setState((s) => ({ settings: { ...s.settings, [UI_STATE_KEY]: next } }));
  client.request("settings.set", { key: UI_STATE_KEY, value: next as unknown as JsonValue }).catch(() => undefined);
}

export async function setProjectPin(projectId: string, pin: Pin): Promise<void> {
  const next = withPin(readPins(useStore.getState().settings), projectId, pin);
  await setSetting(PINS_KEY, next);
}
