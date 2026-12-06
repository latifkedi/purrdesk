// WebGL bağlamı LRU havuzu: WebView2'nin sınırlı WebGL bağlam sayısını aşmamak için
// görünür terminallere öncelik verir; sınır aşılınca en eski görünmeyen terminalin
// WebglAddon'ını kapatıp xterm DOM işleyicisine düşürür.

/** WebView2'de güvenli eşzamanlı WebGL bağlam üst sınırı (4-6 aralığı). */
export const MAX_WEBGL_CONTEXTS = 5;

export interface WebglSlot {
  readonly id: string;
  readonly visible: boolean;
}

export interface WebglStepResult {
  /** En eskiden (LRU, 0. indeks) en yeniye (MRU, son indeks) sıralı etkin WebGL yuvaları. */
  readonly slots: WebglSlot[];
  /** Bu adımda `id` için yeni WebGL bağlamı açılmalı mı? */
  readonly created: boolean;
  /** Sınır aşıldığı için WebGL bağlamı boşaltılacak terminal kimlikleri. */
  readonly evicted: string[];
}

export interface WebglAddonLike {
  dispose(): void;
  onContextLoss(listener: () => void): { dispose(): void } | void;
}

export type WebglFallbackReason = "evicted" | "contextlost" | "disposed";

export interface WebglPoolDeps<TAddon extends WebglAddonLike = WebglAddonLike> {
  maxContexts?: number;
  createAddon(id: string): TAddon | null;
  onAttach?(id: string, addon: TAddon): void;
  onFallBackToDom?(id: string, reason: WebglFallbackReason): void;
}

export interface WebglLruPool<TAddon extends WebglAddonLike = WebglAddonLike> {
  touch(id: string, visible: boolean): TAddon | null;
  loseContext(id: string): boolean;
  release(id: string): boolean;
  has(id: string): boolean;
  get(id: string): TAddon | null;
  snapshot(): readonly WebglSlot[];
  size(): number;
}

/**
 * Sınır aşıldığında çıkarılacak kurbanı seçer:
 * Önce en eski görünmeyen (`visible === false`), hepsi görünürse en eski görünür seçilir.
 */
export function pickWebglEvictionId(
  slots: readonly WebglSlot[],
  protectId?: string,
): string | null {
  for (const s of slots) {
    if (!s.visible && s.id !== protectId) return s.id;
  }
  for (const s of slots) {
    if (s.id !== protectId) return s.id;
  }
  return null;
}

/**
 * Saf LRU geçiş fonksiyonu:
 * - Sekme gizlenince (`visible = false`) mevcut WebGL bağlamını hemen kapatmaz (titreme önlenir).
 * - Görünür terminal (`visible = true`) zaten havuzdaysa MRU sonuna taşınır.
 * - Görünür terminal havuzda değilse yeni bağlam açılır; sınır aşılırsa en eski görünmeyen düşürülür.
 */
export function stepWebglLru(
  slots: readonly WebglSlot[],
  id: string,
  visible: boolean,
  maxContexts = MAX_WEBGL_CONTEXTS,
): WebglStepResult {
  if (maxContexts <= 0) {
    return { slots: [], created: false, evicted: slots.map((s) => s.id) };
  }

  const existingIdx = slots.findIndex((s) => s.id === id);
  const evicted: string[] = [];

  if (existingIdx !== -1) {
    const next: WebglSlot[] = [];
    if (visible) {
      for (let i = 0; i < slots.length; i++) {
        if (i !== existingIdx) next.push(slots[i]);
      }
      next.push({ id, visible: true });
    } else {
      for (let i = 0; i < slots.length; i++) {
        next.push(i === existingIdx ? { id, visible: false } : slots[i]);
      }
    }
    while (next.length > maxContexts) {
      const victim = pickWebglEvictionId(next, visible ? id : undefined);
      if (!victim) break;
      const vIdx = next.findIndex((s) => s.id === victim);
      if (vIdx === -1) break;
      next.splice(vIdx, 1);
      evicted.push(victim);
    }
    return { slots: next, created: false, evicted };
  }

  if (!visible) {
    return { slots: [...slots], created: false, evicted: [] };
  }

  const next = [...slots];
  while (next.length >= maxContexts) {
    const victim = pickWebglEvictionId(next, id);
    if (!victim) break;
    const vIdx = next.findIndex((s) => s.id === victim);
    if (vIdx === -1) break;
    next.splice(vIdx, 1);
    evicted.push(victim);
  }
  next.push({ id, visible: true });
  return { slots: next, created: true, evicted };
}

/** Saf yardımcı: `webglcontextlost` veya terminal kapanışında yuvayı havuzdan düşürür. */
export function dropWebglSlot(
  slots: readonly WebglSlot[],
  id: string,
): { slots: WebglSlot[]; removed: boolean } {
  const idx = slots.findIndex((s) => s.id === id);
  if (idx === -1) return { slots: [...slots], removed: false };
  const next = [...slots];
  next.splice(idx, 1);
  return { slots: next, removed: true };
}

/** Saf LRU geçişlerini `WebglAddon` yaşam döngüsüne bağlayan denetleyici. */
export function createWebglLruPool<TAddon extends WebglAddonLike = WebglAddonLike>(
  deps: WebglPoolDeps<TAddon>,
): WebglLruPool<TAddon> {
  const maxContexts = deps.maxContexts ?? MAX_WEBGL_CONTEXTS;
  let slots: WebglSlot[] = [];
  const addons = new Map<string, TAddon>();
  const lossSub = new Map<string, { dispose(): void } | void>();

  const disposeEntry = (id: string, reason: WebglFallbackReason): boolean => {
    const sub = lossSub.get(id);
    lossSub.delete(id);
    try {
      sub?.dispose();
    } catch {
      /* dinleyici temizliği hatası yutulur */
    }
    const addon = addons.get(id);
    if (!addon) return false;
    addons.delete(id);
    try {
      addon.dispose();
    } catch {
      /* bozuk WebGL bağlamı dispose hatası yutulur */
    }
    deps.onFallBackToDom?.(id, reason);
    return true;
  };

  const loseContext = (id: string): boolean => {
    const dropped = dropWebglSlot(slots, id);
    slots = dropped.slots;
    const hadAddon = disposeEntry(id, "contextlost");
    return dropped.removed || hadAddon;
  };

  const release = (id: string): boolean => {
    const dropped = dropWebglSlot(slots, id);
    slots = dropped.slots;
    const hadAddon = disposeEntry(id, "disposed");
    return dropped.removed || hadAddon;
  };

  const touch = (id: string, visible: boolean): TAddon | null => {
    const step = stepWebglLru(slots, id, visible, maxContexts);
    slots = step.slots;

    for (const victimId of step.evicted) {
      disposeEntry(victimId, "evicted");
    }

    if (step.created) {
      let addon: TAddon | null = null;
      try {
        addon = deps.createAddon(id);
      } catch {
        addon = null;
      }
      if (!addon) {
        slots = dropWebglSlot(slots, id).slots;
        deps.onFallBackToDom?.(id, "contextlost");
        return null;
      }
      addons.set(id, addon);
      try {
        const sub = addon.onContextLoss(() => {
          if (addons.get(id) === addon) loseContext(id);
        });
        lossSub.set(id, sub);
        deps.onAttach?.(id, addon);
      } catch {
        slots = dropWebglSlot(slots, id).slots;
        disposeEntry(id, "contextlost");
        return null;
      }
    }

    return addons.get(id) ?? null;
  };

  return {
    touch,
    loseContext,
    release,
    has: (id) => addons.has(id),
    get: (id) => addons.get(id) ?? null,
    snapshot: () => slots,
    size: () => addons.size,
  };
}
