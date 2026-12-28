// v3 kayan işaret: kapsayıcıdaki seçili öğenin arkasına tek bir dolgu yerleştirir ve seçim değişince oraya kayar
// (ör. komut paletinde etkin satır; yatay kullanımda --ind-x/--ind-w: dilimli seçim). Kapsayıcı position: relative olmalı. Yalnız transform kayar; ilk çizimde ve
// boyut değişiminde animasyonsuz yerleşir. Hareketi azalt açıkken süre token'ı kısalır (murekkep.css).
import { useLayoutEffect, useRef, useState } from "react";

export function SlideMarker({ selector, active, className = "" }: { selector: string; active: string | number | null; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const first = useRef(true);
  const [pos, setPos] = useState({ x: 0, w: 0, y: 0, h: 0, on: false, instant: true });
  useLayoutEffect(() => {
    const box = ref.current?.parentElement;
    if (!box) return;
    const place = (instant: boolean) => {
      const el = box.querySelector<HTMLElement>(selector);
      setPos(el ? { x: el.offsetLeft, w: el.offsetWidth, y: el.offsetTop, h: el.offsetHeight, on: true, instant } : (p) => ({ ...p, on: false, instant }));
    };
    place(first.current);
    first.current = false;
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => place(true));
    ro.observe(box);
    return () => ro.disconnect();
  }, [selector, active]);
  return (
    <span ref={ref} className={`slide-marker ${className}`.trim()} aria-hidden="true" data-on={pos.on} data-instant={pos.instant || undefined}
      style={{ "--ind-x": `${pos.x}px`, "--ind-w": `${pos.w}px`, "--ind-y": `${pos.y}px`, "--ind-h": `${pos.h}px` } as React.CSSProperties} />
  );
}
