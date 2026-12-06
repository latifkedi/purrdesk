import { useCallback, useSyncExternalStore } from "react";

interface ClockBucket {
  now: number;
  listeners: Set<() => void>;
  timer: ReturnType<typeof setInterval> | null;
}

const clocks = new Map<number, ClockBucket>();

function getBucket(intervalMs: number): ClockBucket {
  let b = clocks.get(intervalMs);
  if (!b) {
    b = { now: Date.now(), listeners: new Set(), timer: null };
    clocks.set(intervalMs, b);
  }
  return b;
}

export function subscribeClock(intervalMs: number, listener: () => void): () => void {
  const b = getBucket(intervalMs);
  if (b.timer === null) {
    b.timer = setInterval(() => {
      b.now = Date.now();
      for (const fn of b.listeners) fn();
    }, intervalMs);
    if (typeof b.timer === "object" && b.timer !== null && "unref" in b.timer) {
      (b.timer as { unref?: () => void }).unref?.();
    }
  }
  b.listeners.add(listener);
  return () => {
    b.listeners.delete(listener);
    if (b.listeners.size === 0 && b.timer !== null) {
      clearInterval(b.timer);
      b.timer = null;
      clocks.delete(intervalMs);
    }
  };
}

/** Test ve tanılama için etkin paylaşılan saat sayacı. */
export function activeClockCount(): number {
  let n = 0;
  for (const b of clocks.values()) {
    if (b.timer !== null) n++;
  }
  return n;
}

/** Geçerli zaman (ms); aynı `intervalMs` için tüm bileşenler tek paylaşılan zamanlayıcıyı kullanır. */
export function useNow(intervalMs = 30_000): number {
  const subscribe = useCallback((onChange: () => void) => subscribeClock(intervalMs, onChange), [intervalMs]);
  const getSnapshot = useCallback(() => getBucket(intervalMs).now, [intervalMs]);
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}
