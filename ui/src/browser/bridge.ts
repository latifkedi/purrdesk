// P48 Tauri IPC köprüsü: ipc.ts sözleşmesindeki komut ve olayları güvenli biçimde çağırır/dinler.
// Tauri dışında (5173 web geliştirme/test kipi) sessizce devre dışı kalır.
import { insideTauri } from "../lib/daemon";
import type { BrowserCommandName, BrowserCommands, BrowserEventName, BrowserEvents } from "./ipc";

interface TauriInternalsLike {
  invoke(cmd: string, args?: unknown): Promise<unknown>;
  transformCallback?: unknown;
}

function internals(): TauriInternalsLike | undefined {
  if (typeof window === "undefined") return undefined;
  return (window as unknown as { __TAURI_INTERNALS__?: TauriInternalsLike }).__TAURI_INTERNALS__;
}

const mountedPages = new Set<string>();

export function isPageMounted(pageId: string): boolean {
  return mountedPages.has(pageId);
}

export function markPageMounted(pageId: string, mounted: boolean): void {
  if (mounted) mountedPages.add(pageId);
  else mountedPages.delete(pageId);
}

/** `browser_mount` yanıtı beklenen sekmeler. Bileşende değil burada: sekme değiştirip dönünce ikinci kez açılmasın. */
const mountingPages = new Set<string>();
/** Açılış sürerken girilen yeni adres: açılış bitince oraya gidilir (yoksa adres kaybolurdu). */
const pendingUrls = new Map<string, string>();

export function isPageMounting(pageId: string): boolean {
  return mountingPages.has(pageId);
}

export function beginPageMount(pageId: string): void {
  mountingPages.add(pageId);
  pendingUrls.delete(pageId);
}

export function notePendingUrl(pageId: string, url: string): void {
  if (mountingPages.has(pageId)) pendingUrls.set(pageId, url);
}

/** Açılış bitti (başarılı ya da değil); beklerken girilen adres varsa onu döndürür. */
export function endPageMount(pageId: string): string | null {
  mountingPages.delete(pageId);
  const url = pendingUrls.get(pageId) ?? null;
  pendingUrls.delete(pageId);
  return url;
}

export function listMountedPages(): string[] {
  return [...mountedPages];
}

/** Tauri kabuğunda bir `browser_*` komutunu çağırır; Tauri dışındaysa null döner. */
export async function invokeBrowser<C extends BrowserCommandName>(
  cmd: C,
  args: BrowserCommands[C]["args"],
): Promise<BrowserCommands[C]["result"] | null> {
  const t = internals();
  if (!t) return null;
  return (await t.invoke(cmd, args)) as BrowserCommands[C]["result"];
}

/** Tauri kabuğunda `browser_*` çağrısı yapar; hata olursa null döner (UI kilitlenmesin). */
export async function tryInvokeBrowser<C extends BrowserCommandName>(
  cmd: C,
  args: BrowserCommands[C]["args"],
): Promise<BrowserCommands[C]["result"] | null> {
  try {
    return await invokeBrowser(cmd, args);
  } catch {
    return null;
  }
}

/**
 * Sekmeyi kabukta açar. Kabukta aynı kimlikle eski bir görünüm kalmışsa (çökme, dil değişince pencere yenilenmesi)
 * `browser_mount` onu yeniden kullanır ve adrese gitmez; bu yüzden önce o kapatılır (yoksa kabukta etkisizdir).
 */
export async function mountBrowserPage(args: BrowserCommands["browser_mount"]["args"]): Promise<void> {
  await tryInvokeBrowser("browser_close", { pageId: args.pageId });
  await invokeBrowser("browser_mount", args);
}

/**
 * Rust kabuğunun `emit_to("main", ...)` ile gönderdiği `masa://browser-*` olayını dinler.
 * Tauri dışında veya yalnızca `invoke` sahtelenen testlerde hata fırlatmadan boş kapatıcı döner.
 */
export async function listenBrowserEvent<E extends BrowserEventName>(
  event: E,
  handler: (payload: BrowserEvents[E]) => void,
): Promise<() => void> {
  if (!insideTauri()) return () => undefined;
  const t = internals();
  // Basit E2E/birim testleri yalnız invoke sahtelerse @tauri-apps/api/event transformCallback ister
  if (!t?.transformCallback) return () => undefined;
  try {
    const { listen } = await import("@tauri-apps/api/event");
    return await listen<BrowserEvents[E]>(event, (ev) => {
      if (ev && ev.payload !== undefined) handler(ev.payload);
    });
  } catch {
    return () => undefined;
  }
}
