// W2-H: Masa kasası eylemleri. Arayüz şifreyi hiç almaz: kopyalamayı daemon panoya kendisi yapar ve süre dolunca siler.
// Ana parola yalnız istek gövdesinde gider; durumda, depoda, logda ya da hata metninde tutulmaz.
// Denetim 1 K1 + O4: hassas komutlar (onay, kopyalama, hatırlanan kilit, ayar, silme, kurulum, liste, içe aktarım) önce kabuktan (Tauri)
// tek kullanımlık onay belirteci alır: kabuk yerel Windows onay penceresi gösterir (kopyalamada pencere odakta olmalı).
// WS token'ı tek başına yetmez; tarayıcıdan (geliştirme) bu komutlar çalışmaz.
import { client } from "../connection";
import { invokeBrowser } from "../../browser/bridge";
import type { BrowserFillResult } from "../../browser/ipc";
import type {
  KasaCopyResult, KasaEntryList, KasaFillCandidatesResult, KasaImportResult, KasaStatus,
} from "../../lib/protocol.gen";
import { ControlError } from "../../lib/socket";
import { useStore } from "../../lib/store";
import { kasaGirdiText } from "../../metin/kasa";
import { markBrowserPagePasswordField } from "./browserActions";
import { t } from "../../lib/dil";
import { kasaHataText } from "../../metin/daemon";

export type KasaGrantAction = "approve" | "copy" | "unlock_remembered" | "settings" | "delete" | "setup" | "list" | "import";

/** Kullanıcı kabuğun onay penceresinde İptal'e bastı: hata gösterilmez. */
export class KasaCancelled extends Error {}

interface TauriWindow { __TAURI_INTERNALS__?: { invoke(cmd: string, args?: unknown): Promise<unknown> } }

/** Kabuktan onay belirteci (Rust `kasa_onay`). Belirteç saklanmaz, yalnız tek isteğe eklenir. */
export async function kasaGrant(action: KasaGrantAction, target: string, label: string): Promise<string> {
  const tauri = (globalThis as unknown as TauriWindow).__TAURI_INTERNALS__;  // tarayıcıda globalThis === window
  if (!tauri) throw new ControlError("confirm_required", t("Bu işlem yalnız Purrdesk uygulamasında (kullanıcı onayıyla) yapılabilir.", "This can only be done in the Purrdesk app (with your approval)."));
  let g: unknown;
  try {
    g = await tauri.invoke("kasa_onay", { action, target, label });
  } catch (e) {
    throw new ControlError("confirm_required", typeof e === "string" && e ? e : t("Kasa onayı alınamadı.", "Couldn't get password safe approval."));
  }
  if (typeof g !== "string" || !g) throw new KasaCancelled(t("İptal edildi", "Cancelled"));
  return g;
}

export const settingsTarget = (idle: number | null, clip: number | null) => `${idle ?? "-"}:${clip ?? "-"}`;

const keep = (st: KasaStatus): KasaStatus => {
  useStore.setState({ kasa: st });
  return st;
};

export const kasaStatus = async () => keep(await client.request("kasa.status", {}));
export const kasaSetup = async (password: string, idleMinutes: number) => {
  const grant = await kasaGrant("setup", "", "");
  return keep(await client.request("kasa.setup", { password, idle_minutes: idleMinutes, grant }));
};
export const kasaUnlock = async (password: string, remember: boolean) =>
  keep(await client.request("kasa.unlock", { password, remember }));
export const kasaUnlockRemembered = async () => {
  const grant = await kasaGrant("unlock_remembered", "", "");
  return keep(await client.request("kasa.unlock_remembered", { grant }));
};
export const kasaForgetDevice = async () => keep(await client.request("kasa.forget_device", {}));
export const kasaLock = async () => keep(await client.request("kasa.lock", {}));
export const kasaSettings = async (idleMinutes: number, clipboardSeconds: number) => {
  const grant = await kasaGrant("settings", settingsTarget(idleMinutes, clipboardSeconds),
    t(`Boşta kilit ${idleMinutes} dk · pano temizleme ${clipboardSeconds} sn`, `Idle lock ${idleMinutes} min · clipboard clear ${clipboardSeconds} s`));
  return keep(await client.request("kasa.settings", { idle_minutes: idleMinutes, clipboard_seconds: clipboardSeconds, grant }));
};
export const kasaChangePassword = async (oldPassword: string, newPassword: string) =>
  keep(await client.request("kasa.change_password", { old_password: oldPassword, new_password: newPassword }));
// O4: liste de kabuk belirteci ister (sessiz: diyalog yok); yazma token'ı olan ajan kayıt dizinini çıkaramaz.
export const kasaList = async (query: string): Promise<KasaEntryList> => {
  const grant = await kasaGrant("list", "", "");
  return client.request("kasa.list", { query, limit: 1000, grant });
};
export const kasaCopy = async (id: string, field: "password" | "username"): Promise<KasaCopyResult> => {
  const grant = await kasaGrant("copy", `${id}:${field}`, "");
  return client.request("kasa.copy", { id, field, grant });
};
export const kasaApprove = async (site: string) => {
  const grant = await kasaGrant("approve", site, site);
  return client.request("kasa.approve", { site, grant });
};
export const kasaRevoke = (site: string) => client.request("kasa.revoke", { site });
export const kasaDelete = async (id: string, name: string) => {
  const grant = await kasaGrant("delete", id, name);
  return client.request("kasa.delete", { id, grant });
};
/** Onay penceresinde gösterilecek dosya adı (tam yol değil). */
export const fileLabel = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;
// O4: içe aktarım yerel onay penceresi ister; belirteç tam olarak bu yola bağlıdır.
export const kasaImport = async (path: string, exportPassword?: string): Promise<KasaImportResult> => {
  const grant = await kasaGrant("import", path, fileLabel(path));
  const payload: { path: string; format: "auto"; grant: string; export_password?: string } = {
    path, format: "auto", grant,
  };
  if (exportPassword) payload.export_password = exportPassword;
  return client.request("kasa.import", payload);
};
export const kasaDeleteSource = (path: string) => client.request("kasa.import.delete_source", { path });

/** H2: açık sayfa için eşleşen kasa kayıt adaylarını (şifresiz meta) getirir. */
export const kasaFillCandidates = (url: string): Promise<KasaFillCandidatesResult> =>
  client.request("kasa.fill.candidates", { url });

/** H2: kabukta K1 kullanıcı onayı alıp şifreyi doğrudan WebView2 üst çerçevesine doldurur. */
export async function kasaFillBrowserPage(
  pageId: string,
  entryId: string,
  entryHost: string,
  label: string,
  /** Yalnız bu sitede daha önce onaylandıysa doldurur; pencere açmaz, onaysızsa `cancelled` döner. */
  quiet = false,
): Promise<BrowserFillResult> {
  const res = await invokeBrowser("browser_kasa_fill", { pageId, entryId, entryHost, label, quiet });
  if (!res) {
    throw new ControlError("confirm_required", t("Şifre doldurma yalnız Purrdesk masaüstü uygulamasında çalışır.", "Password fill only works in the Purrdesk desktop app."));
  }
  if (res.filledPassword) markBrowserPagePasswordField(pageId);
  return res;
}

/** H2: bekleyen ajan doldurma şeridini kapatır. */
export function dismissKasaFillPrompt(requestId: string): void {
  useStore.setState((s) => ({
    kasaFillPrompts: s.kasaFillPrompts.filter((p) => p.request_id !== requestId),
  }));
}

/** Kullanıcıya gösterilecek kısa metin; daemon iletisi zaten içerik taşımaz, yine de uzunluk sınırlanır. */
export function kasaErrorText(e: unknown, fallback: string): string {
  if (e instanceof KasaCancelled) return "";
  // saha(c): kabuk girdi koruması reddi (AV/EDR kancası, enjekte girdi, RDP): nedeni sade TR/EN metinle söyle.
  // Tarayıcı doldurma yolunda hata düz metin (ControlError değil) gelir; onu da tanı.
  const raw = e instanceof Error ? e.message : typeof e === "string" ? e : "";
  const guard = kasaGirdiText(raw);
  if (guard) return guard;
  if (e instanceof ControlError) {
    if (e.code === "locked") return t("Kasa kilitli; yeniden açın.", "The password safe is locked; unlock it again.");
    if (e.code === "timeout" || e.code === "closed") return t("Daemon'a ulaşılamadı.", "Couldn't reach the daemon.");
    return kasaHataText(e.message || fallback).slice(0, 200);
  }
  return fallback;
}

/** "14:05'te kilitlenir" / "1 dk içinde". */
export function locksAtText(locksAt: number | null | undefined, now: number): string {
  if (locksAt == null) return "";
  const left = Math.max(0, Math.round((locksAt - now) / 60000));
  return left <= 1 ? t("1 dk içinde kilitlenir", "Locks within 1 min") : t(`${left} dk sonra kilitlenir`, `Locks in ${left} min`);
}

export function importSummary(r: KasaImportResult): string {
  const parts = [t(`${r.added} yeni kayıt`, `${r.added} new entr${r.added === 1 ? "y" : "ies"}`)];
  if (r.detected_format) parts.push(t(`biçim: ${r.detected_format}`, `format: ${r.detected_format}`));
  if (r.duplicates) parts.push(t(`${r.duplicates} yinelenen atlandı`, `${r.duplicates} duplicates skipped`));
  if (r.skipped_non_login) parts.push(t(`${r.skipped_non_login} giriş olmayan (kart/not/kimlik) atlandı`, `${r.skipped_non_login} non-login items (card/note/identity) skipped`));
  if (r.skipped_invalid) parts.push(t(`${r.skipped_invalid} eksik/geçersiz atlandı`, `${r.skipped_invalid} incomplete/invalid skipped`));
  return parts.join(" · ");
}

/** Yapıştırılan yolun tırnaklarını ve boşluklarını soyar ("Yol olarak kopyala" tırnaklı verir). */
export function cleanPath(raw: string): string {
  return raw.trim().replace(/^"(.*)"$/, "$1").trim();
}
