// Kısayol yöneticisi (plan §6.4): tek tablo; paletteki ipuçları da buradan okunur.
export interface Shortcut {
  id: string;
  combo: string; // "Ctrl+Shift+T" biçimi
  label: string;
}

export const SHORTCUTS: Shortcut[] = [
  { id: "palette", combo: "Ctrl+K", label: "Komut paleti" },
  { id: "project", combo: "Ctrl+1..9", label: "Projeye git" },
  { id: "tab.next", combo: "Ctrl+Tab", label: "Sonraki sekme" },
  { id: "tab.prev", combo: "Ctrl+Shift+Tab", label: "Önceki sekme" },
  { id: "terminal.new", combo: "Ctrl+Shift+T", label: "Yeni terminal" },
  { id: "split", combo: "Ctrl+\\", label: "Yan yana böl" },
  { id: "pane.next", combo: "Ctrl+Shift+ArrowRight", label: "Sonraki bölme" },
  { id: "pane.prev", combo: "Ctrl+Shift+ArrowLeft", label: "Önceki bölme" },
  { id: "terminal.close", combo: "Ctrl+Shift+W", label: "Terminali kapat" },
  { id: "aside", combo: "Ctrl+B", label: "Yan sütun" },
  { id: "attention", combo: "Ctrl+Shift+A", label: "Dikkat isteyen ajana git" },
];

export const comboOf = (id: string) => SHORTCUTS.find((s) => s.id === id)?.combo ?? "";

/** Klavye olayını "Ctrl+Shift+T" biçimine çevirir; yalnız Ctrl'li birleşimler. */
export function eventCombo(e: Pick<KeyboardEvent, "ctrlKey" | "shiftKey" | "altKey" | "metaKey" | "key">): string | null {
  if (!e.ctrlKey || e.altKey || e.metaKey) return null;
  const key = e.key.length === 1 ? e.key.toUpperCase() : e.key;
  if (["Control", "Shift", "Alt", "Meta"].includes(key)) return null;
  return `Ctrl+${e.shiftKey ? "Shift+" : ""}${key}`;
}

/** Birleşimi kısayol kimliğine çevirir; `arg` Ctrl+1..9 için rakamdır. */
export function resolveShortcut(combo: string): { id: string; arg?: number } | null {
  const digit = /^Ctrl\+([1-9])$/.exec(combo);
  if (digit) return { id: "project", arg: Number(digit[1]) };
  const hit = SHORTCUTS.find((s) => s.combo === combo);
  return hit ? { id: hit.id } : null;
}

export interface ShortcutContext { view: string; paletteOpen: boolean; noteOpen: boolean; launchOpen: boolean }

/** Genel kısayol şu an çalışabilir mi? Palet her zaman serbest; yan sütun yalnız proje görünümünde; diyalog açıkken diğerleri engelli. */
export function shortcutAllowed(id: string, c: ShortcutContext): boolean {
  if (id === "palette") return true;
  if (c.paletteOpen || c.noteOpen || c.launchOpen) return false;
  return id === "aside" ? c.view === "project" : true;
}
