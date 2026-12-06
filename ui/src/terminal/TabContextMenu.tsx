// Terminal sekme bağlam menüsü: yeniden adlandır, kapat, seçili/diğer/sağdaki/tüm sekmeleri kapat.
import { useEffect, useRef } from "react";
import { TR } from "../metin/tr";
import "./terminalClose.css";

export interface TabMenuState {
  tabId: string;
  x: number;
  y: number;
}

export interface TabContextMenuProps {
  menu: TabMenuState | null;
  totalTabs: number;
  hasRightTabs: boolean;
  selectedCount: number;
  inSelection: boolean;
  onClose(): void;
  onRename(tabId: string): void;
  onCloseTab(tabId: string): void;
  onCloseSelected(): void;
  onCloseOthers(tabId: string): void;
  onCloseRight(tabId: string): void;
  onCloseAll(): void;
}

export function TabContextMenu({
  menu, totalTabs, hasRightTabs, selectedCount, inSelection,
  onClose, onRename, onCloseTab, onCloseSelected, onCloseOthers, onCloseRight, onCloseAll,
}: TabContextMenuProps) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menu) return;
    const first = ref.current?.querySelector<HTMLButtonElement>("button:not(:disabled)");
    first?.focus();
    const onPointerDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      const items = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);
      if (items.length === 0) return;
      e.preventDefault();
      const idx = items.indexOf(document.activeElement as HTMLButtonElement);
      const step = e.key === "ArrowDown" ? 1 : -1;
      items[(idx + step + items.length) % items.length].focus();
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown, true);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown, true);
    };
  }, [menu, onClose]);

  if (!menu) return null;

  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  const vh = typeof window !== "undefined" ? window.innerHeight : 720;
  const left = Math.max(8, Math.min(menu.x, vw - 220));
  const top = Math.max(8, Math.min(menu.y, vh - 220));

  const run = (fn: () => void) => {
    onClose();
    fn();
  };

  return (
    <div ref={ref} className="tab-ctx-menu" role="menu" aria-label={TR.terminal.sekmeMenuEtiket}
      style={{ left: `${left}px`, top: `${top}px` }}>
      <button type="button" role="menuitem" className="tab-ctx-item"
        onClick={() => run(() => onRename(menu.tabId))}>
        {TR.terminal.menuAdlandir}
      </button>
      <div className="tab-ctx-sep" role="separator" />
      {inSelection && selectedCount > 1 ? (
        <button type="button" role="menuitem" className="tab-ctx-item"
          onClick={() => run(onCloseSelected)}>
          {TR.terminal.menuSeciliKapat(selectedCount)}
        </button>
      ) : (
        <button type="button" role="menuitem" className="tab-ctx-item"
          onClick={() => run(() => onCloseTab(menu.tabId))}>
          {TR.terminal.menuKapat}
        </button>
      )}
      <button type="button" role="menuitem" className="tab-ctx-item" disabled={totalTabs <= 1}
        onClick={() => run(() => onCloseOthers(menu.tabId))}>
        {TR.terminal.menuDigerleriniKapat}
      </button>
      <button type="button" role="menuitem" className="tab-ctx-item" disabled={!hasRightTabs}
        onClick={() => run(() => onCloseRight(menu.tabId))}>
        {TR.terminal.menuSagidakileriKapat}
      </button>
      <button type="button" role="menuitem" className="tab-ctx-item tab-ctx-danger" disabled={totalTabs === 0}
        onClick={() => run(onCloseAll)}>
        {TR.terminal.menuTumunuKapat}
      </button>
    </div>
  );
}
