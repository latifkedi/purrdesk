// Madde 10: adım adım rehber turu. Kütüphanesiz: hedefi vurgulayan spot + açıklama kartı, odak tuzağı, Esc = atla.
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { Button, handleDialogKeyDown } from "../components/ui";
import { useStore } from "../lib/store";
import {
  SESSION_TOUR_STEP, STEP_BY_ID, TOUR_STEPS, dropStep, initialStepIds, needsScroll, padRect, placeCard, rectVisible, safeSession,
} from "./logic";
import type { Rect } from "./logic";

/** unavailable: hiçbir adımın hedefi bulunamadı (görüldü sayılmaz). */
export type TourEnd = "done" | "skipped" | "external" | "unavailable";

const FIND_TIMEOUT_MS = 6000; // soğuk/yavaş diskte tembel sayfa için toleranslı

/** Tur dışında açık başka bir modal (palet, diyalog) var mı: varsa Esc ve odak onundur. */
const otherModalOpen = (root: Element | null): boolean =>
  Array.from(document.querySelectorAll('[aria-modal="true"]')).some((el) => !root?.contains(el));

const toRect = (el: Element): Rect => {
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, width: r.width, height: r.height };
};

/** Hedef DOM'da (tembel yüklenen sayfada da) görünür olana dek bekler; süre dolarsa null. */
function waitForTarget(selector: string, timeoutMs: number, cancelled: () => boolean): Promise<Element | null> {
  return new Promise((resolve) => {
    const started = Date.now();
    const tick = () => {
      if (cancelled()) return resolve(null);
      const el = document.querySelector(selector);
      if (el && rectVisible(toRect(el))) return resolve(el);
      if (Date.now() - started >= timeoutMs) return resolve(null);
      setTimeout(tick, 80);
    };
    tick();
  });
}

function routeMatches(step: { view?: string; panelId?: string }): boolean {
  const st = useStore.getState();
  if (!step.view) return true;
  if (st.view !== step.view) return false;
  return step.panelId === undefined || st.panelId === step.panelId;
}

export function Tour({ onEnd, reduced }: { onEnd(why: TourEnd): void; reduced: boolean }) {
  const [init] = useState(() => {
    const exists = (sel: string) => document.querySelector(sel) !== null;
    const all = initialStepIds(TOUR_STEPS, exists);
    const list = all.length > 0 ? all : TOUR_STEPS.map((s) => s.id);
    const saved = safeSession()?.getItem(SESSION_TOUR_STEP);
    const at = saved ? list.indexOf(saved) : -1;
    return { ids: list, pos: at > 0 ? at : 0 };
  });
  const [ids, setIds] = useState<string[]>(init.ids);
  const [pos, setPos] = useState<number>(init.pos);
  const [seek, setSeek] = useState(0); // aynı adımı yeniden aratmak için (rota değişince)
  // Bulunan hedef adım+arama anahtarına bağlı tutulur: adım değişince eski hedef kendiliğinden düşer.
  const [found, setFound] = useState<{ key: string; el: Element; rect: Rect } | null>(null);
  const [cardSize, setCardSize] = useState<{ w: number; h: number } | null>(null);
  const [vp, setVp] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));
  const dirRef = useRef<1 | -1>(1);
  const cardRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [skipped, setSkipped] = useState(0); // hedefi bulunamayıp atlanan adım sayısı (kullanıcıya bildirilir)
  const titleId = useId();
  const bodyId = useId();
  const progressId = useId();
  const onEndRef = useRef(onEnd);
  useEffect(() => { onEndRef.current = onEnd; });

  const step = STEP_BY_ID[ids[pos]];
  const key = `${step?.id ?? ""}:${seek}`;
  const target = found && found.key === key ? found.el : null;
  const rect = found && found.key === key ? found.rect : null;
  const view = useStore((s) => s.view);
  const panelId = useStore((s) => s.panelId);

  // Adım kalıcı (yenileme ortasında kaldığı yerden sürer).
  useEffect(() => {
    if (step) try { safeSession()?.setItem(SESSION_TOUR_STEP, step.id); } catch { /* yok say */ }
  }, [step]);

  const finish = useCallback((why: TourEnd) => {
    try { safeSession()?.removeItem(SESSION_TOUR_STEP); } catch { /* yok say */ }
    onEndRef.current(why);
  }, []);

  // Adım açılınca: gerekirse sayfaya git, hedefi bekle, yoksa adımı atla.
  useEffect(() => {
    if (!step) { finish("done"); return; }
    let dead = false;
    if (!routeMatches(step)) {
      const st = useStore.getState();
      st.go(step.view!, step.panelId ? { panelId: step.panelId } : undefined);
    }
    void waitForTarget(step.selector, FIND_TIMEOUT_MS, () => dead).then((el) => {
      if (dead) return;
      if (!el) {
        const r = dropStep(ids, pos, dirRef.current);
        setSkipped((n) => n + 1);
        if (r.pos === null) { finish(r.ids.length === 0 ? "unavailable" : "done"); return; }
        setIds(r.ids); setPos(r.pos);
        return;
      }
      if (needsScroll(toRect(el), { w: window.innerWidth, h: window.innerHeight })) {
        el.scrollIntoView({ block: "center", inline: "center", behavior: "auto" });
      }
      setFound({ key, el, rect: toRect(el) });
    });
    return () => { dead = true; };
    // ids/pos birlikte adımı belirler; seek rota değişiminde yeniden arama tetikler.
  }, [step, seek]); // eslint-disable-line react-hooks/exhaustive-deps

  // Konum güncelleme: pencere boyutu, kaydırma, hedef boyutu, düzen kayması.
  useEffect(() => {
    if (!target) return;
    let raf = 0;
    const update = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        if (!target.isConnected) { setSeek((n) => n + 1); return; }
        const next = toRect(target);
        if (!rectVisible(next)) { setSeek((n) => n + 1); return; } // hedef boyutsuzlaştı (gizlendi/dar pencere): yeniden ara, bulunamazsa atla
        setFound((prev) => {
          if (!prev || prev.el !== target) return prev;
          const r = prev.rect;
          return r.left === next.left && r.top === next.top && r.width === next.width && r.height === next.height ? prev : { ...prev, rect: next };
        });
        setVp({ w: window.innerWidth, h: window.innerHeight });
      });
    };
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    ro?.observe(target);
    const poll = setInterval(update, 500); // tembel yüklenen içerik düzeni kaydırabilir
    update(); // rota değişti ise hedef düşmüş olabilir: yeniden aranır (adım korunur)
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
      ro?.disconnect();
      clearInterval(poll);
    };
  }, [target, view, panelId]);

  // Esc her yerden turu atlar (odak kart dışında kalsa bile).
  useEffect(() => {
    const onEsc = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (otherModalOpen(rootRef.current)) return; // üstte başka diyalog (palet vb.) varsa Esc onundur, tur kapanmaz
      e.preventDefault();
      e.stopImmediatePropagation();
      finish("skipped");
    };
    window.addEventListener("keydown", onEsc, true);
    return () => window.removeEventListener("keydown", onEsc, true);
  }, [finish]);

  // Başka pencerede tur bitti/atlandı: bu pencere de kapanır.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === "masa.tur_goruldu" && e.newValue === "1") finish("external");
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [finish]);

  // Odak: açılışta karta, kapanışta eski öğeye.
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    return () => { try { prev?.focus?.(); } catch { /* öğe kalkmış olabilir */ } };
  }, []);
  useLayoutEffect(() => {
    if (!cardRef.current || !rect) return;
    setCardSize({ w: cardRef.current.offsetWidth, h: cardRef.current.offsetHeight });
  }, [rect, step, vp]);
  useEffect(() => {
    if (!rect) return;
    // Her adımda odak başlığa: ekran okuyucu başlığı (ve aria-describedby ile gövdeyi) okur. Ok tuşları/Tab kartta çalışır.
    (titleRef.current ?? cardRef.current)?.focus({ preventScroll: true });
  }, [step, !!rect]); // eslint-disable-line react-hooks/exhaustive-deps

  // Odak tuzağı: arka plana tıklanınca ya da Shift+Tab ile kart dışına çıkan odak karta geri alınır (üstte başka modal yoksa).
  useEffect(() => {
    const onFocusIn = (e: FocusEvent) => {
      const t = e.target as Node | null;
      if (!rect || !t || rootRef.current?.contains(t) || otherModalOpen(rootRef.current)) return;
      (titleRef.current ?? cardRef.current)?.focus({ preventScroll: true });
    };
    document.addEventListener("focusin", onFocusIn);
    return () => document.removeEventListener("focusin", onFocusIn);
  }, [rect]);

  const last = pos >= ids.length - 1;
  const next = () => {
    if (last) { finish("done"); return; }
    dirRef.current = 1; setPos(pos + 1);
  };
  const back = () => {
    if (pos === 0) return;
    dirRef.current = -1; setPos(pos - 1);
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowRight") { e.preventDefault(); next(); return; }
    if (e.key === "ArrowLeft") { e.preventDefault(); back(); return; }
    handleDialogKeyDown(e, cardRef.current, () => undefined); // Esc pencere düzeyinde ele alınır (odak kartta olmasa da)
  };

  if (!step) return null;
  const spot = rectVisible(rect) ? padRect(rect) : null;
  const place = rect && cardSize ? placeCard(spot, cardSize, vp) : null; // spot yoksa kart ortada görünür (asla görünmez kalmaz)

  return (
    <div ref={rootRef} className="tour-root" data-reduced={reduced} data-testid="tour">
      <div className="tour-backdrop" data-spot={spot ? "true" : "false"} aria-hidden="true"
        onMouseDown={(e) => e.preventDefault() /* tıklama odağı body'ye düşürmesin */} />
      {spot && (
        <div className="tour-spot" data-testid="tour-spot" aria-hidden="true"
          style={{ left: spot.left, top: spot.top, width: spot.width, height: spot.height }} />
      )}
      <div ref={cardRef} className="tour-card" role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={`${progressId} ${bodyId}`}
        tabIndex={-1} onKeyDown={onKey} data-side={place?.side ?? "center"} data-step={step.id}
        style={{ left: place?.left ?? 0, top: place?.top ?? 0, opacity: place ? 1 : 0 }}>
        <p id={progressId} className="tour-progress meta faint">Adım {pos + 1}/{ids.length}</p>
        <h2 id={titleId} ref={titleRef} tabIndex={-1} className="tour-title">{step.title}</h2>
        <p id={bodyId} className="tour-body">{step.body}</p>
        {skipped > 0 && <p className="tour-note meta faint" role="status">{skipped} adım bu ekranda bulunamadığı için atlandı.</p>}
        <div className="tour-actions">
          <Button variant="ghost" onClick={() => finish("skipped")}>Atla</Button>
          <span className="tour-spacer" />
          <Button onClick={back} disabled={pos === 0}>Geri</Button>
          <Button variant="primary" data-tour-primary="" onClick={next}>{last ? "Bitir" : "İleri"}</Button>
        </div>
      </div>
    </div>
  );
}
