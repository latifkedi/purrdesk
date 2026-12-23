// Kısayol yöneticisi (plan §6.4): tek tablo; paletteki ipuçları da buradan okunur.
// Kullanıcı Ayarlar > Kısayollar'dan değiştirebilir: `shortcuts` ayarı { kimlik: birleşim | "" } ("" = kapalı).
import { t } from "./dil";
import { useStore } from "./store";

export interface Shortcut {
  id: string;
  combo: string; // "Ctrl+Shift+T" biçimi; "" = kapalı
  label: string;
  /** Varsayılan geçerliyken aynı işi yapan ikinci birleşim. */
  also?: string;
}

export const SHORTCUTS_KEY = "shortcuts";

export const SHORTCUTS: Shortcut[] = [
  { id: "palette", combo: "Ctrl+K", label: t("Komut paleti", "Command palette") },
  { id: "project", combo: "Ctrl+1..9", label: t("Projeye git", "Go to project") },
  { id: "tab.next", combo: "Ctrl+Tab", label: t("Sonraki sekme", "Next tab") },
  { id: "tab.prev", combo: "Ctrl+Shift+Tab", label: t("Önceki sekme", "Previous tab") },
  { id: "terminal.new", combo: "Ctrl+Shift+T", label: t("Yeni terminal", "New terminal") },
  { id: "split", combo: "Ctrl+Shift+D", also: "Ctrl+\\", label: t("Yan yana böl", "Split side by side") },
  { id: "pane.next", combo: "Ctrl+Shift+ArrowRight", label: t("Sonraki bölme", "Next pane") },
  { id: "pane.prev", combo: "Ctrl+Shift+ArrowLeft", label: t("Önceki bölme", "Previous pane") },
  { id: "terminal.close", combo: "Ctrl+Shift+W", label: t("Terminali kapat", "Close terminal") },
  { id: "aside", combo: "Ctrl+B", label: t("Yan sütun", "Side column") },
  { id: "attention", combo: "Ctrl+Shift+A", label: t("Dikkat isteyen ajana git", "Go to agent needing attention") },
  { id: "chat.toggle", combo: "Ctrl+Shift+M", label: t("Sohbet görünümünü aç/kapat (deneysel)", "Toggle chat view (experimental)") },
];

/** Kullanıcı değiştiremez: Ctrl+1..9 dokuz tuştur, tek birleşim değildir. */
export const FIXED_SHORTCUTS = new Set(["project"]);
const COMBO = /^Ctrl\+(?:Shift\+)?(?:.|[A-Z][A-Za-z0-9]+)$/u;
/** Terminalin, yazı alanlarının ya da uygulamanın kendi tuşları: kısayol yapılırsa temel bir iş kaybolur. */
const RESERVED = new Set([
  ..."ACDFVWXZ".split("").map((k) => `Ctrl+${k}`), "Ctrl+Shift+C", "Ctrl+Shift+V",
  ..."123456789".split("").map((k) => `Ctrl+${k}`),
]);

/** Birleşim kısayol olabilir mi? Olamazsa nedeni (gösterilecek metin), olabilirse null. */
export function comboProblem(combo: string, id: string, list: readonly Shortcut[] = shortcuts()): string | null {
  const shift = combo.startsWith("Ctrl+Shift+");
  const key = combo.slice(shift ? 11 : 5);
  const editing = !shift && key.length > 1 && key !== "Tab" && !/^F\d+$/.test(key); // Ctrl+Enter, Ctrl+←: yazı alanlarının tuşu
  if (!COMBO.test(combo) || RESERVED.has(combo) || editing || key === " " || ["Dead", "Process", "Unidentified", "AltGraph"].includes(key)) {
    return t(`${comboText(combo)} kullanılamaz: terminalin ya da yazı alanlarının tuşu.`, `${comboText(combo)} can't be used: the terminal or text fields need it.`);
  }
  const other = list.find((s) => s.id !== id && (s.combo === combo || s.also === combo));
  return other ? t(`${comboText(combo)} zaten şunda: ${other.label}.`, `${comboText(combo)} is already used for: ${other.label}.`) : null;
}

/** Ayardaki değişiklikler; bilinmeyen kimlik, bozuk ya da başka kısayolla çakışan birleşim yok sayılır (varsayılan kalır). */
export function mergeShortcuts(raw: unknown): Shortcut[] {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return SHORTCUTS;
  const over = raw as Record<string, unknown>;
  // Değişen satırlar önce varsayılansız yerleştirilir: iki kısayolun yer değiştirmesi çakışma sayılmaz.
  const changed = (id: string) => !FIXED_SHORTCUTS.has(id) && Object.hasOwn(over, id) && typeof over[id] === "string";
  const list = SHORTCUTS.map((s) => (changed(s.id) ? { ...s, combo: "", also: undefined } : s));
  for (const s of list) {
    const want = changed(s.id) ? (over[s.id] as string) : "";
    if (want && comboProblem(want, s.id, list) === null) s.combo = want;
  }
  for (const s of list) {
    if (!changed(s.id) || s.combo || over[s.id] === "") continue;
    const own = SHORTCUTS.find((x) => x.id === s.id)!;
    if (comboProblem(own.combo, s.id, list) === null) Object.assign(s, own); // geçersiz ayar: varsayılana dön
  }
  return list;
}

let cachedRaw: unknown;
let cached: Shortcut[] = SHORTCUTS;
/** Geçerli tablo (varsayılan + kullanıcının değişiklikleri). */
export function shortcuts(): Shortcut[] {
  const raw = useStore.getState().settings[SHORTCUTS_KEY];
  if (raw !== cachedRaw) { cachedRaw = raw; cached = mergeShortcuts(raw); }
  return cached;
}

const KEY_TEXT: Record<string, string> = { ArrowLeft: "←", ArrowRight: "→", ArrowUp: "↑", ArrowDown: "↓", Escape: "Esc" };
/** Gösterim: "Ctrl+Shift+ArrowRight" → "Ctrl+Shift+→". */
export const comboText = (combo: string) => combo.replace(/[A-Z][a-z]+[A-Za-z]*$/, (k) => KEY_TEXT[k] ?? k);

export const comboOf = (id: string) => comboText(shortcuts().find((s) => s.id === id)?.combo ?? "");
/** Düğme ipucu eki: " (Ctrl+K)"; kısayol kapalıysa boş. */
export const comboHint = (id: string) => { const c = comboOf(id); return c ? ` (${c})` : ""; };

/** Klavye olayını "Ctrl+Shift+T" biçimine çevirir; yalnız Ctrl'li birleşimler. */
export function eventCombo(e: Pick<KeyboardEvent, "ctrlKey" | "shiftKey" | "altKey" | "metaKey" | "key">): string | null {
  if (!e.ctrlKey || e.altKey || e.metaKey) return null;
  // Türkçe klavyede ı ve i ayrı tuşlardır; büyük harfe çevrilince ikisi de I olurdu.
  const key = e.key.length === 1 && e.key !== "ı" ? e.key.toUpperCase() : e.key;
  if (["Control", "Shift", "Alt", "Meta"].includes(key)) return null;
  return `Ctrl+${e.shiftKey ? "Shift+" : ""}${key}`;
}

/** Birleşimi kısayol kimliğine çevirir; `arg` Ctrl+1..9 için rakamdır. */
export function resolveShortcut(combo: string): { id: string; arg?: number } | null {
  const digit = /^Ctrl\+([1-9])$/.exec(combo);
  if (digit) return { id: "project", arg: Number(digit[1]) };
  const hit = shortcuts().find((s) => s.combo === combo || s.also === combo);
  return hit ? { id: hit.id } : null;
}

export interface ShortcutContext {
  view: string;
  paletteOpen: boolean;
  noteOpen: boolean;
  launchOpen: boolean;
  /** Herhangi bir modal/pencere açık (isAnyOverlayOpen). */
  anyOverlayOpen?: boolean;
  /** Terminal kapatma onayı açık (isCloseConfirmOpen). */
  closeConfirmOpen?: boolean;
}

/** Genel kısayol şu an çalışabilir mi? Palet her zaman serbest; yan sütun yalnız proje görünümünde; diyalog açıkken diğerleri engelli. */
export function shortcutAllowed(id: string, c: ShortcutContext): boolean {
  if (id === "palette") return true;
  if (c.paletteOpen || c.noteOpen || c.launchOpen || c.anyOverlayOpen || c.closeConfirmOpen) return false;
  return id === "aside" ? c.view === "project" : true;
}
