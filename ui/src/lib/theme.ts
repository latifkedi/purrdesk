// Tema (paket A): Ayarlar'da Sistem (varsayılan, prefers-color-scheme'i canlı izler) · Açık · Koyu.
// Kalıcı kaynak daemon ayarı `theme`; açılışta ilk boyamadan önce okunabilsin diye localStorage'a da yansıtılır
// (public/tema.js aynı anahtarla <html data-theme> koyar, FOUC olmaz). Her erişim try/catch: Tauri'siz/özel kipte çökmez.
import { useEffect } from "react";

export type ThemePref = "system" | "light" | "dark";
export type Theme = "light" | "dark";
export const THEME_KEY = "theme";
export const THEME_LOCAL_KEY = "masa.theme";
export const THEME_EVENT = "masa-theme";
/** v0.3 Ayarlar > Görünüm: gövde yazı boyutu (px) ve üst katman cam efekti (false = opak). */
export const FONT_SIZE_KEY = "ui_font_size";
export const GLASS_KEY = "ui_glass";
export const FONT_SIZES = [14, 15, 16] as const;
export type FontSize = (typeof FONT_SIZES)[number];

export function parseFontSize(v: unknown): FontSize {
  const n = typeof v === "string" ? Number(v) : v;
  return (FONT_SIZES as readonly unknown[]).includes(n) ? (n as FontSize) : 15;
}
const LIGHT_QUERY = "(prefers-color-scheme: light)";

export function parseThemePref(v: unknown): ThemePref | null {
  return v === "system" || v === "light" || v === "dark" ? v : null;
}

export function resolveTheme(pref: ThemePref, prefersLight: boolean): Theme {
  return pref === "system" ? (prefersLight ? "light" : "dark") : pref;
}

export function readLocalTheme(): ThemePref {
  try {
    return parseThemePref(typeof localStorage === "undefined" ? null : localStorage.getItem(THEME_LOCAL_KEY)) ?? "system";
  } catch {
    return "system";
  }
}

export function writeLocalTheme(pref: ThemePref): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(THEME_LOCAL_KEY, pref);
  } catch {
    /* localStorage yok ya da dolu: yalnız açılış yanıp sönmesi önlenemez, tema yine uygulanır */
  }
}

function mediaQuery(): MediaQueryList | null {
  try {
    return typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(LIGHT_QUERY) : null;
  } catch {
    return null;
  }
}

interface TauriWindow { __TAURI_INTERNALS__?: { invoke(cmd: string, args?: unknown): Promise<unknown> } }
let nativeTheme: Theme | null = null;

/** "#rrggbb" → [r, g, b, 255]; başka biçim null. */
export function hexToRgba(hex: string): [number, number, number, number] | null {
  const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex.trim());
  return m ? [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16), 255] : null;
}

/** Tauri'de pencere başlık çubuğu ve zemini seçilen temaya uyar (izin: core:window:allow-set-theme /
 *  allow-set-background-color). Tarayıcıda ya da hata olursa sessizce atlanır. */
function syncNativeWindow(theme: Theme): void {
  if (nativeTheme === theme || typeof window === "undefined") return;
  const tauri = (window as unknown as TauriWindow).__TAURI_INTERNALS__;
  if (!tauri) return;
  nativeTheme = theme;
  try {
    void tauri.invoke("plugin:window|set_theme", { label: "main", value: theme }).catch(() => undefined);
    const bg = hexToRgba(getComputedStyle(document.documentElement).getPropertyValue("--bg"));
    if (bg) void tauri.invoke("plugin:window|set_background_color", { label: "main", value: bg }).catch(() => undefined);
  } catch {
    nativeTheme = null; // sonraki çağrı yeniden dener
  }
}

/** <html data-theme> koyar; değiştiyse terminal ve diğer okuyucular için `masa-theme` olayı yayar. */
export function applyTheme(theme: Theme): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (root.dataset.theme === theme) {
    syncNativeWindow(theme); // açılışta tema.js koymuş olabilir; pencere yine eşlensin
    return;
  }
  root.dataset.theme = theme;
  syncNativeWindow(theme);
  try {
    window.dispatchEvent(new Event(THEME_EVENT));
  } catch {
    /* olay kurulamadı: yeni açılan terminaller yine doğru temayla açılır */
  }
}

/** Seçimi hemen uygular ve açılış için saklar (daemon ayarı ayrıca yazılır). */
export function chooseTheme(pref: ThemePref): void {
  writeLocalTheme(pref);
  applyTheme(resolveTheme(pref, mediaQuery()?.matches ?? false));
}

/** App: daemon ayarı (yoksa yerel kopya) → tema; "Sistem"de işletim sistemi değişimini canlı izler. */
export function useTheme(setting: unknown): ThemePref {
  const pref = parseThemePref(setting) ?? readLocalTheme();
  useEffect(() => {
    writeLocalTheme(pref);
    const mq = mediaQuery();
    applyTheme(resolveTheme(pref, mq?.matches ?? false));
    if (pref !== "system" || !mq) return;
    const onChange = () => applyTheme(resolveTheme("system", mq.matches));
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, [pref]);
  return pref;
}
