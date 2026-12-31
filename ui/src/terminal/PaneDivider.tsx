// Bölme ayracı: sürükleyerek ya da klavyeyle (ok tuşları, Home = ortala) iki komşu alanı yeniden boyutlandırır; çift tıklama ortalar.
// Sürükleme sırasında ızgara data-resizing alır: bölmelerin içi (xterm, tarayıcı) imleci yutmaz.
import type { CSSProperties, KeyboardEvent, PointerEvent } from "react";
import { useRef } from "react";
import type { Divider } from "./tiles";
import { t } from "../lib/dil";

const pct = (v: number) => `${Math.round(v * 100000) / 1000}%`;

export function PaneDivider({ at, onMove, onDone }: { at: Divider; onMove(ratio: number): void; onDone(ratio: number): void }) {
  const cols = at.dir === "cols";
  const drag = useRef<{ from: number; size: number; ratio: number } | null>(null);
  const down = (e: PointerEvent<HTMLDivElement>) => {
    const grid = e.currentTarget.parentElement;
    if (!grid || e.button !== 0) return;
    const r = grid.getBoundingClientRect();
    const size = cols ? r.width * at.box.w : r.height * at.box.h;
    if (size <= 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { from: (cols ? r.left + r.width * at.box.x : r.top + r.height * at.box.y), size, ratio: at.ratio };
    grid.dataset.resizing = at.dir;
    e.currentTarget.dataset.dragging = "true";
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    d.ratio = ((cols ? e.clientX : e.clientY) - d.from) / d.size;
    onMove(d.ratio);
  };
  const up = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    delete e.currentTarget.parentElement?.dataset.resizing;
    delete e.currentTarget.dataset.dragging;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    onDone(d.ratio);
  };
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.key === (cols ? "ArrowLeft" : "ArrowUp") ? -1 : e.key === (cols ? "ArrowRight" : "ArrowDown") ? 1 : 0;
    if (!step && e.key !== "Home") return;
    e.preventDefault();
    onDone(step ? at.ratio + step * (e.shiftKey ? 0.1 : 0.03) : 0.5);
  };
  const { x, y, w, h } = at.box;
  const style: CSSProperties = cols ? { left: pct(x + w * at.ratio), top: pct(y), height: pct(h) } : { top: pct(y + h * at.ratio), left: pct(x), width: pct(w) };
  return (
    <div className="split-divider pane-divider" data-dir={at.dir} role="separator" tabIndex={0} style={style}
      aria-orientation={cols ? "vertical" : "horizontal"} aria-label={t("Bölme boyutu", "Pane size")}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(at.ratio * 100)}
      title={t("Sürükle: boyutlandır · çift tıkla: ortala", "Drag: resize · double-click: center")}
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up} onDoubleClick={() => onDone(0.5)} onKeyDown={key} />
  );
}
