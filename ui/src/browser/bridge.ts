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
