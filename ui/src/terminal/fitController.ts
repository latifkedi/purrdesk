// Terminal boyutlandırma ve odak denetleyicisi: gizliyken resize göndermez,
// yalnız görünürken ve satır/sütun gerçekten değiştiyse rAF üzerinden fit + resize yapar.

export interface FitElementLike {
  clientWidth: number;
  clientHeight: number;
  getClientRects?: () => { length: number };
  closest?: (selector: string) => unknown;
}

export interface FitAddonLike {
  proposeDimensions(): { cols: number; rows: number } | undefined;
  fit(): void;
}

export interface TerminalDimsLike {
  cols: number;
  rows: number;
}

export interface FitControllerDeps {
  isVisible(): boolean;
  getElement(): FitElementLike | null;
  fitAddon: FitAddonLike;
  term: TerminalDimsLike;
  onAfterFit?: () => void;
  onFocus?: () => void;
  scheduleRaf?: (cb: () => void) => number;
  cancelRaf?: (id: number) => void;
}

export interface FitController {
  fitIfNeeded(): boolean;
  scheduleFit(shouldFocus?: boolean): void;
  cancel(): void;
}

/** Öğenin yerleşimde gerçekten görünür ve sıfırdan büyük boyutta olup olmadığını denetler. */
export function isElementVisible(el: FitElementLike | null): boolean {
  if (!el || el.clientWidth <= 0 || el.clientHeight <= 0) return false;
  if (typeof el.getClientRects === "function" && el.getClientRects().length === 0) return false;
  if (typeof el.closest === "function" && el.closest("[hidden]") !== null) return false;
  return true;
}

export function createFitController(deps: FitControllerDeps): FitController {
  const schedule = deps.scheduleRaf ?? ((cb) => requestAnimationFrame(cb));
  const cancelFrame = deps.cancelRaf ?? ((id) => cancelAnimationFrame(id));
  let rafId = 0;
  let pendingFocus = false;

  const fitIfNeeded = (): boolean => {
    if (!deps.isVisible()) return false;
    const el = deps.getElement();
    if (!isElementVisible(el)) return false;
    let dims: { cols: number; rows: number } | undefined;
    try {
      dims = deps.fitAddon.proposeDimensions();
    } catch {
      return false;
    }
    if (!dims || !Number.isFinite(dims.cols) || !Number.isFinite(dims.rows)) return false;
    if (dims.cols < 2 || dims.rows < 1) return false;
    if (dims.cols === deps.term.cols && dims.rows === deps.term.rows) return false;
    try {
      deps.fitAddon.fit();
      return true;
    } catch {
      return false;
    }
  };

  const cancel = (): void => {
    if (rafId) {
      cancelFrame(rafId);
      rafId = 0;
    }
    pendingFocus = false;
  };

  const scheduleFit = (shouldFocus = false): void => {
    if (!deps.isVisible()) {
      cancel();
      return;
    }
    pendingFocus = pendingFocus || shouldFocus;
    if (rafId) cancelFrame(rafId);
    rafId = schedule(() => {
      rafId = 0;
      const wantFocus = pendingFocus;
      pendingFocus = false;
      if (!deps.isVisible()) return;
      fitIfNeeded();
      deps.onAfterFit?.();
      if (wantFocus) deps.onFocus?.();
    });
  };

  return { fitIfNeeded, scheduleFit, cancel };
}
