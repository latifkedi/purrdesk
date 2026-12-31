// v3 imleç ışığı: kartın üstünde imlecin yerini --mx/--my olarak yazar (murekkep.css ışığı buradan çizer).
// Tek belge dinleyicisi, kare başına en çok bir yazım; hareketi azalt açıkken ve dokunmatikte hiç çalışmaz.
export const SPOT_SELECTOR = ".home-card, .box, .card, .launch-box, .usage-card, .strip-slot";

export function spotPosition(rect: Pick<DOMRect, "left" | "top">, x: number, y: number): { mx: string; my: string } {
  return { mx: `${Math.round(x - rect.left)}px`, my: `${Math.round(y - rect.top)}px` };
}

export function startSpotlight(doc: Document = document): () => void {
  let frame = 0;
  let last: PointerEvent | null = null;
  const reduced = () => doc.documentElement.dataset.reduceMotion === "true"
    || (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches);
  const paint = () => {
    frame = 0;
    const e = last;
    if (!e || reduced()) return;
    const at = e.target as Element | null;
    // Ana ekran kartının içindeki liste değil kartın kendisi aydınlanır.
    const el = (at?.closest?.(".home-card") ?? at?.closest?.(SPOT_SELECTOR)) as HTMLElement | null;
    if (!el) return;
    const { mx, my } = spotPosition(el.getBoundingClientRect(), e.clientX, e.clientY);
    el.style.setProperty("--mx", mx);
    el.style.setProperty("--my", my);
  };
  const onMove = (e: PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    last = e;
    if (!frame) frame = requestAnimationFrame(paint);
  };
  doc.addEventListener("pointermove", onMove, { passive: true });
  return () => {
    doc.removeEventListener("pointermove", onMove);
    if (frame) cancelAnimationFrame(frame);
  };
}
