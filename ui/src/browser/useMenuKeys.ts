// Tarayıcı menülerinin ortak davranışı: ilk öğeye odak, ok tuşları, Esc/Tab ve dışarı tıklamayla kapanma.
import { useEffect } from "react";
import type { RefObject } from "react";

export function useMenuKeys(open: boolean, menu: RefObject<HTMLElement | null>, close: () => void, opener?: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLButtonElement>("[role^='menuitem']:not(:disabled)")?.focus();
    const down = (e: MouseEvent) => {
      const at = e.target as Node;
      if (!menu.current?.contains(at) && !opener?.current?.contains(at)) close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" || e.key === "Tab") {
        e.preventDefault();
        e.stopPropagation();
        close();
        opener?.current?.focus();
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
      if (!step) return;
      const all = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);
      if (all.length === 0) return;
      e.preventDefault();
      const at = all.indexOf(document.activeElement as HTMLButtonElement);
      all[(at + step + all.length) % all.length].focus();
    };
    window.addEventListener("mousedown", down);
    window.addEventListener("keydown", key, true);
    window.addEventListener("blur", close);
    return () => {
      window.removeEventListener("mousedown", down);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("blur", close);
    };
  }, [open, menu, close, opener]);
}
