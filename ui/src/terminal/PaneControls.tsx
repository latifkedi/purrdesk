// Bölmenin pencere başlığı: işaret, ad ve kapatma. Terminalde başlığın her yeri tutamaktır; tarayıcıda sekme şeridi durduğu için
// yalnız küçük tutamak ve kapatma çizilir. Sürüklenince bırakılacak yer önizlenir (kenara yasla ya da
// yer değiştir); klavyede ok tuşları komşu bölmeyle yer değiştirir. HTML sürükle-bırak kabukta kapalı, işaretçi olayları kullanılır.
import { GripHorizontal, Maximize2, Minimize2, X } from "lucide-react";
import { useEffect, useRef } from "react";
import type { KeyboardEvent, MouseEvent, PointerEvent, ReactNode } from "react";
import { commitLayout, liveLayout } from "../app/actions";
import { Icon } from "../components/ui";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import { movePane, nudgePane, shapeOf } from "./layout";
import { dropAt } from "./tiles";
import type { Drop } from "./tiles";

const KEYS = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "top", ArrowDown: "bottom" } as const;

const keepTyping = (e: MouseEvent) => {
  e.preventDefault();
  // Klavyeyle başka bir başlıkta kalmış odak bırakılır; tıklanan bölmenin terminali alır.
  const at = document.activeElement;
  if (at instanceof HTMLElement && at.closest(".pane-bar, .pane-ctl")) at.blur();
};

export function PaneControls({ tabId, paneId, name, dot, maxed, onMax, onClose, onPreview }: {
  tabId: string; paneId: string; /** Terminal bölmesinin adı; verilince pencere başlığı çizilir. */ name?: string; dot?: ReactNode;
  /** Bölme geçici olarak bütün alanı kaplıyor (öteki bölmeler arkada açık kalır). */ maxed: boolean; onMax(): void;
  onClose(): void; onPreview(drop: Drop | null): void;
}) {
  const drag = useRef<{ x: number; y: number; on: boolean; drop: Drop | null } | null>(null);
  const stop = () => {
    if (drag.current?.on) useStore.setState({ paneDrag: false });
    drag.current = null;
    onPreview(null);
  };
  // Sürüklerken bölme kapanırsa ya da Esc'ye basılırsa hiçbir şey taşınmaz.
  const stopRef = useRef(stop);
  useEffect(() => { stopRef.current = stop; });
  useEffect(() => {
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape" && drag.current) { e.stopPropagation(); e.preventDefault(); stopRef.current(); } };
    window.addEventListener("keydown", esc, true);
    return () => { window.removeEventListener("keydown", esc, true); if (drag.current) stopRef.current(); };
  }, []);

  const down = (e: PointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0 || maxed) return;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, on: false, drop: null };
  };
  const move = (e: PointerEvent<HTMLButtonElement>) => {
    const d = drag.current;
    if (!d) return;
    if (!d.on) {
      if (Math.hypot(e.clientX - d.x, e.clientY - d.y) < 6) return;
      d.on = true;
      useStore.setState({ paneDrag: true });
    }
    const grid = e.currentTarget.closest(".pane-grid")?.getBoundingClientRect();
    const tab = liveLayout().tabs.find((x) => x.id === tabId);
    if (!grid || !tab) return;
    const drop = dropAt(shapeOf(tab), e.clientX - grid.left, e.clientY - grid.top, grid.width, grid.height);
    d.drop = drop && drop.index === tab.panes.indexOf(paneId) ? null : drop;
    onPreview(d.drop);
  };
  const up = () => {
    const drop = drag.current?.on ? drag.current.drop : null;
    stop();
    if (drop) commitLayout(movePane(liveLayout(), tabId, paneId, drop));
  };
  const key = (e: KeyboardEvent<HTMLButtonElement>) => {
    const side = KEYS[e.key as keyof typeof KEYS];
    if (!side || maxed) return;
    e.preventDefault();
    commitLayout(nudgePane(liveLayout(), tabId, paneId, side));
  };
  const move1 = t("Bölmeyi taşı", "Move pane");
  const close = t("Bölmeyi kapat", "Close pane");
  const size = maxed ? t("Eski boyuta dön", "Restore size") : t("Ekranı kapla", "Maximize");
  return (
    // Fareyle basmak odağı terminalden almaz: yoksa başlığa tıkladıktan sonra yazılan yazı boşa gider, ok tuşu bölmeyi taşırdı.
    <div className={name === undefined ? "pane-ctl" : "pane-bar"} onMouseDown={keepTyping}>
      <button type="button" className="pane-grip" aria-label={name ? `${move1}: ${name}` : move1} title={t("Sürükleyip istediğin yere bırak (ok tuşları da taşır)", "Drag to where you want it (arrow keys work too)")}
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={stop} onDoubleClick={onMax} onKeyDown={key}>
        {name !== undefined && <>{dot}<span className="pane-name">{name}</span></>}<Icon as={GripHorizontal} size={14} /></button>
      <button type="button" className="pane-max" aria-label={size} title={size} aria-pressed={maxed} onClick={onMax}><Icon as={maxed ? Minimize2 : Maximize2} size={11} /></button>
      <button type="button" className="pane-close" aria-label={close} title={close} onClick={onClose}><Icon as={X} size={12} /></button>
    </div>
  );
}
