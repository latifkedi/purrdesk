// Genel kısayol: Purrdesk arkadayken de çalışan tek birleşim (varsayılan kapalı). Kaydı kabuk yapar (`genel_kisayol`).
import { invokeShell } from "./daemon";
import { t } from "./dil";
import { useStore } from "./store";

export const GLOBAL_HOTKEY_KEY = "global_hotkey";
/** `shell/src-tauri/src/kisayol.rs` içindeki listeyle aynı olmalı. AltGr (Ctrl+Alt) kullanan birleşimler bilerek yok:
 *  AltGr+Boşluk da Ctrl+Alt+Boşluk sayılır, yazı yazarken pencere öne gelirdi. */
export const GLOBAL_HOTKEYS = ["Ctrl+Shift+Space", "Ctrl+Shift+F12", "Win+Alt+P"] as const;

export const globalHotkeyText = (combo: string) => combo.replace("Space", t("Boşluk", "Space"));

/** Ayardaki değer; listede olmayan (bozuk/eski) değer kapalı sayılır. */
export function globalHotkey(raw: unknown): string {
  return (GLOBAL_HOTKEYS as readonly unknown[]).includes(raw) ? (raw as string) : "";
}

let applied = "";
// Kayıtlı ayar açılışta kaydedilemezse nedeni; Ayarlar'da tuş çalışıyormuş gibi görünmesin.
let failure = "";
const watchers = new Set<() => void>();
const setFailure = (text: string) => { failure = text; for (const fn of watchers) fn(); };
export const globalHotkeyFailure = (): string => failure;
export function onGlobalHotkeyFailure(fn: () => void): () => void {
  watchers.add(fn);
  return () => { watchers.delete(fn); };
}
/** Birleşimi kabuğa kaydettirir. Alınamazsa eskisi yerinde kalır ve nedeni gösterilecek metinle atılır. */
export async function applyGlobalHotkey(combo: string): Promise<void> {
  if (combo === applied) return;
  try {
    await invokeShell("genel_kisayol", { combo: combo || null });
    applied = combo;
    setFailure("");
  } catch (e) {
    const code = typeof e === "string" ? e : (e as Error)?.message;
    throw new Error(code === "kisayol_dolu"
      ? t(`${globalHotkeyText(combo)} başka bir programda kullanılıyor. Başka bir birleşim seç.`, `${globalHotkeyText(combo)} is used by another program. Pick another one.`)
      : t("Genel kısayol ayarlanamadı. Purrdesk'i kapatıp yeniden aç.", "Could not set the global shortcut. Close Purrdesk and open it again."), { cause: e });
  }
}

/** Açılışta (ve ayar başka yerden değişince) kabuktaki kaydı ayara eşitler. */
export function startGlobalHotkey(): () => void {
  let seen: string | null = null;
  const sync = () => {
    const s = useStore.getState();
    if (!s.loaded) return;
    const want = globalHotkey(s.settings[GLOBAL_HOTKEY_KEY]);
    if (want === seen) return;
    seen = want;
    applyGlobalHotkey(want).catch((e: Error) => { setFailure(e.message); useStore.getState().set({ notice: e.message }); });
  };
  sync();
  return useStore.subscribe(sync);
}
