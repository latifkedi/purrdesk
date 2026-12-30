// P48 dahili tarayıcı: Tauri IPC ve olay adları için TEK kaynak (şartname §3.2).
// Yalnız tür ve sabit; davranış yok. Kabuk (shell/src-tauri/src/browser.rs) ve arayüz aynı adları kullanır.
// Komutlar yalnız "main" görünümünden çağrılır; sayfa metni sınırı 12 288 karakterdir.

export const BROWSER_TEXT_MAX = 12288;
export const MAX_BROWSER_TABS = 10;
export const BROWSER_KEEP_ALIVE = 4;
export const BROWSER_SHARE_TTL_MS = 15 * 60 * 1000;

/** Mantıksal (DPI'dan bağımsız) piksel konumu ve boyutu. */
export interface BrowserBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** H2: kasadan tarayıcıya doldurma meta sonucu (şifre burada asla yer almaz). */
export interface BrowserFillResult {
  cancelled: boolean;
  filledUsername: boolean;
  filledPassword: boolean;
  site: string;
}

/** `invoke(ad, argümanlar)` için komut adları ve imzaları (Rust: `#[tauri::command] async fn`, snake_case). */
export interface BrowserCommands {
  browser_mount: { args: { pageId: string; url: string; incognito: boolean; visible: boolean } & BrowserBounds; result: string };
  browser_navigate: { args: { pageId: string; url: string }; result: string };
  browser_go_back: { args: { pageId: string }; result: void };
  browser_go_forward: { args: { pageId: string }; result: void };
  browser_reload: { args: { pageId: string }; result: void };
  browser_stop: { args: { pageId: string }; result: void };
  browser_set_bounds: { args: { pageId: string } & BrowserBounds; result: void };
  browser_set_visible: { args: { pageId: string; visible: boolean }; result: void };
  browser_set_muted: { args: { pageId: string; muted: boolean }; result: void };
  /** Görünür düz metin, en çok BROWSER_TEXT_MAX karakter. */
  browser_extract_text: { args: { pageId: string }; result: string };
  /** Üst çerçevede görünür şifre alanı var mı. */
  browser_has_password_field: { args: { pageId: string }; result: boolean };
  /** H2: K1 gerçek girdi onayıyla kasadan üst çerçeveye form doldurma. */
  browser_kasa_fill: {
    args: { pageId: string; entryId: string; entryHost: string; label: string };
    result: BrowserFillResult;
  };
  /** v0.3 (6): erişilebilirlik/snapshot tabanlı ref numaralı sayfa özeti. */
  browser_agent_snapshot: { args: { pageId: string }; result: string };
  /** v0.3 (6): ref numaralı öğeye tıkla / yaz (şifre yasak) / kaydır. */
  browser_agent_act: {
    args: { pageId: string; action: "click" | "type" | "submit" | "scroll"; refId: string; text: string; deltaY: number };
    result: string;
  };
  /** v0.3 (6): harici CDP portu açmadan süreç içi PNG ekran görüntüsü (base64). */
  browser_agent_screenshot: { args: { pageId: string }; result: string };
  browser_close: { args: { pageId: string }; result: void };
  /** Klavye odağını sayfaya verir. */
  browser_focus: { args: { pageId: string }; result: void };
  browser_set_zoom: { args: { pageId: string; factor: number }; result: void };
  /** Menü ya da pencere açılırken sayfanın yerinde duracak JPEG (base64); şifre görülen sayfada verilmez. */
  browser_still: { args: { pageId: string }; result: string };
}

export type BrowserCommandName = keyof BrowserCommands;

export const BROWSER_COMMANDS = [
  "browser_mount", "browser_navigate", "browser_go_back", "browser_go_forward", "browser_reload", "browser_stop",
  "browser_set_bounds", "browser_set_visible", "browser_set_muted", "browser_extract_text",
  "browser_has_password_field", "browser_kasa_fill", "browser_agent_snapshot", "browser_agent_act",
  "browser_agent_screenshot", "browser_close", "browser_focus", "browser_set_zoom", "browser_still",
] as const satisfies readonly BrowserCommandName[];

export const BROWSER_EVENT_STATE = "masa://browser-state";
/** Sekmenin ikincil durumu: simge, ses, yakınlaştırma, klavye odağı (yalnız değişen alan gelir). */
export const BROWSER_EVENT_DETAIL = "masa://browser-detail";
export const BROWSER_EVENT_NEW_TAB = "masa://browser-new-tab";
export const BROWSER_EVENT_BLOCKED = "masa://browser-blocked";
export const BROWSER_EVENT_CRASHED = "masa://browser-crashed";
export const BROWSER_EVENT_SHORTCUT = "masa://browser-shortcut";
export const BROWSER_EVENT_RELAYOUT = "masa://browser-relayout";
/** Kapanışta kabuk gönderir: açık sekmelerin kalış süreleri 500 ms içinde daemon'a yazılmalıdır. */
export const BROWSER_EVENT_SHUTDOWN = "masa://browser-shutdown";
/** `masa://browser-crashed` olayında sayfa kendi kendini kapattığında (`window.close()`) gelen neden. */
export const BROWSER_CLOSED_BY_PAGE = "closed_by_page";
/** Aynı olayda sayfa takıldığında (süreç yaşıyor, kendine gelebilir) gelen neden. */
export const BROWSER_UNRESPONSIVE = "render_process_unresponsive";

export type BrowserBlockedKind = "navigation" | "download" | "external_scheme" | "popup";
export type BrowserShortcutKey =
  | "Ctrl+K" | "Ctrl+L" | "Ctrl+T" | "Ctrl+W" | "Ctrl+Shift+T" | "Alt+Left" | "Alt+Right" | "F5"
  | "Ctrl+Tab" | "Ctrl+Shift+Tab" | "Ctrl+H" | "Ctrl+D";

/** Rust → "main" olay yükleri (alan adları camelCase). */
export interface BrowserEvents {
  "masa://browser-state": {
    pageId: string; url: string; title: string; loading: boolean;
    canGoBack: boolean; canGoForward: boolean; error: string | null;
  };
  "masa://browser-detail": { pageId: string; favicon?: string; audible?: boolean; muted?: boolean; zoom?: number; focused?: boolean };
  /** `background`: Ctrl ile tıklandı; sekme arkada açılır. */
  "masa://browser-new-tab": { fromPageId: string; url: string; background?: boolean };
  "masa://browser-blocked": { pageId: string; kind: BrowserBlockedKind; url: string; reason: string };
  "masa://browser-crashed": { pageId: string; reason: string };
  "masa://browser-shortcut": { pageId: string; key: BrowserShortcutKey };
  "masa://browser-relayout": Record<string, never>;
  "masa://browser-shutdown": Record<string, never>;
}

export type BrowserEventName = keyof BrowserEvents;
