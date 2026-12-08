// Madde 12: ilk açılış girişi. Saf CSS animasyonu; tıklama / Esc / boşluk ile atlanır. Daemon hazır olmadan arayüz açılmaz.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { focusTopDialog } from "../components/ui";
import { BrandMark } from "./BrandMark";
import { introTiming, isSkipKey } from "./logic";

type Phase = "play" | "hold" | "out";

const PARTICLES = [
  { x: -34, y: 6, d: 0.2, s: 3 }, { x: -22, y: 14, d: 0.5, s: 2 }, { x: -10, y: 4, d: 0.9, s: 2 }, { x: 4, y: 12, d: 0.35, s: 3 },
  { x: 14, y: 2, d: 0.75, s: 2 }, { x: 24, y: 10, d: 0.15, s: 2 }, { x: 34, y: 5, d: 0.6, s: 3 }, { x: -2, y: 16, d: 1.1, s: 2 },
];

export function Intro({ reduced, ready, onDone }: { reduced: boolean; ready: boolean; onDone(): void }) {
  const timing = introTiming(reduced);
  const [phase, setPhase] = useState<Phase>("play");
  const rootRef = useRef<HTMLDivElement>(null);
  const doneRef = useRef(onDone);
  useEffect(() => { doneRef.current = onDone; });
  // Animasyon bitti: daemon hazırsa solarak kapan, değilse son kare tutulur.
  const leaving = phase === "out" || (phase === "hold" && ready);

  useEffect(() => {
    if (phase !== "play") return;
    const t = setTimeout(() => setPhase("hold"), timing.holdAt);
    return () => clearTimeout(t);
  }, [phase, timing.holdAt]);

  useEffect(() => {
    if (!leaving) return;
    const t = setTimeout(() => doneRef.current(), timing.fadeMs);
    return () => clearTimeout(t);
  }, [leaving, timing.fadeMs]);

  // Odak yönetimi: açılışta odak intro'ya alınır, arkadaki arayüz inert olur (Tab/Enter/ekran okuyucu arkaya gidemez);
  // kapanınca eski odak geri verilir. Intro portalla body'ye taşındığı için inert kökü (#root) etkilemez.
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const appRoot = document.getElementById("root");
    if (appRoot) appRoot.inert = true;
    rootRef.current?.focus({ preventScroll: true });
    return () => {
      if (appRoot) appRoot.inert = false;
      if (!focusTopDialog()) {
        try { if (prev?.isConnected) prev.focus({ preventScroll: true }); } catch { /* öğe kalkmış olabilir */ }
      }
    };
  }, []);

  // Atlama: tıklama (aşağıda), Esc, boşluk, Enter. YALNIZ odak intro içindeyken yakalanır; başka yerde (ör. form alanı)
  // yazmayı engellemez. Tuş başka kısayola gitmesin diye yakalama aşamasında tüketilir.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!isSkipKey(e.key)) return;
      const at = document.activeElement; // arka plan inert: odak ya intro içinde ya da body'de (hiçbir yerde değil)
      if (!(at === document.body || at === null || rootRef.current?.contains(at))) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      setPhase("out");
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const waiting = phase === "hold" && !ready;
  const shown: Phase = leaving ? "out" : phase;
  return createPortal(
    <div ref={rootRef} tabIndex={-1} className="intro" data-phase={shown} data-reduced={reduced} data-testid="intro"
      style={{ ["--intro-fade" as string]: `${timing.fadeMs}ms` }}
      role="dialog" aria-modal="true" aria-label="Purrdesk açılışı"
      onClick={() => setPhase("out")}>
      <p className="sr-only" role="status">{waiting ? "Purrdesk başlatılıyor." : "Purrdesk açılıyor."} Atlamak için Esc, boşluk ya da Enter tuşuna bas.</p>
      <div className="intro-glow" aria-hidden="true" />
      <div className="intro-particles" aria-hidden="true">
        {PARTICLES.map((p, i) => (
          <i key={i} style={{ ["--x" as string]: `${p.x}vmin`, ["--y" as string]: `${p.y}vmin`, ["--d" as string]: `${p.d}s`, ["--s" as string]: `${p.s}px` }} />
        ))}
      </div>
      <div className="intro-center">
        <BrandMark animated={!reduced} />
        <span className="intro-line" aria-hidden="true" />
        <p className="intro-note" data-show={waiting} aria-hidden={!waiting}>Purrdesk başlatılıyor…</p>
      </div>
      <p className="intro-skip" aria-hidden="true">Atlamak için tıkla ya da Esc</p>
    </div>,
    document.body,
  );
}
