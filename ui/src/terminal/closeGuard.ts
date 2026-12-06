// Canlı ajan/süreç çalışan terminalleri kapatırken tek koruma katmanı (madde 4).
// Tüm kapatma yolları (sekme X, orta tık, bölme X, Ctrl+W / Ctrl+Shift+W, sekme menüsü, çoklu seçim, proje sayfası)
// bu modülden geçer.
import { useSyncExternalStore } from "react";
import { closePane, notifyActionError, setSetting } from "../app/actions";
import { profileTool } from "../lib/accounts";
import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { isPagePane, pageIdOf } from "./layout";

/** Ayarlar > Tercihler anahtarı: false olmadıkça canlı ajan kapatırken onay diyaloğu açılır. */
export const CONFIRM_CLOSE_KEY = "confirm_terminal_close";

export function isConfirmCloseEnabled(settings: Record<string, unknown> | null | undefined): boolean {
  return settings?.[CONFIRM_CLOSE_KEY] !== false;
}

/**
 * Kapatma onayı gerekiyor mu?
 * - Çıkmış terminal: hayır.
 * - Bağlı ajan etkin (ended/interrupted değil): evet.
 * - Daemon alt süreç/iş bildiriyorsa (`has_active_process`): evet.
 * - Ajan profili (claude/agy/codex) ve tüm bağlı ajanlar bitmemişse: evet.
 * - Boş kabuk (pwsh, bağlı ajan yok, alt süreç yok): hayır.
 */
export function isTerminalLiveForClose(
  term: Pick<Terminal, "id" | "profile" | "status" | "has_active_process"> | undefined,
  agents: readonly Pick<Agent, "terminal_id" | "state">[],
): boolean {
  if (!term || term.status !== "running") return false;
  const linked = agents.filter((a) => a.terminal_id === term.id);
  if (linked.some((a) => a.state !== "ended" && a.state !== "interrupted")) return true;
  if (term.has_active_process === true) return true;
  if (profileTool(term.profile) !== null) {
    if (linked.length > 0 && linked.every((a) => a.state === "ended" || a.state === "interrupted")) return false;
    return true;
  }
  return false;
}

export interface LiveCloseTarget {
  id: string;
  label: string;
}

export interface CloseConfirmState {
  paneIds: string[];
  live: LiveCloseTarget[];
  labels: ReadonlyMap<string, string>;
  onConfirmed?: () => void;
}

export function evaluateCloseTargets(
  paneIds: readonly string[],
  terminals: readonly Terminal[],
  agents: readonly Agent[],
  browserPages: readonly Pick<BrowserPageState, "id">[],
  labels?: ReadonlyMap<string, string>,
): { existingPaneIds: string[]; live: LiveCloseTarget[] } {
  const termById = new Map(terminals.map((t) => [t.id, t]));
  const pageIds = new Set(browserPages.map((p) => p.id));
  const seen = new Set<string>();
  const existingPaneIds: string[] = [];
  const live: LiveCloseTarget[] = [];

  for (const id of paneIds) {
    if (!id || seen.has(id)) continue;
    seen.add(id);
    if (isPagePane(id)) {
      const pid = pageIdOf(id);
      if (pid && pageIds.has(pid)) existingPaneIds.push(id);
      continue;
    }
    const term = termById.get(id);
    if (!term) continue;
    existingPaneIds.push(id);
    if (isTerminalLiveForClose(term, agents)) {
      live.push({ id, label: labels?.get(id) || term.title || "Terminal" });
    }
  }
  return { existingPaneIds, live };
}

let current: CloseConfirmState | null = null;
let submitting = false;
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function getCloseConfirm(): CloseConfirmState | null {
  return current;
}

export function isCloseConfirmOpen(): boolean {
  return current !== null;
}

export function useCloseConfirm(): CloseConfirmState | null {
  return useSyncExternalStore(subscribe, getCloseConfirm, getCloseConfirm);
}

export interface RequestCloseOptions {
  /** Bölme/terminal kimliği -> görünen başlık eşlemesi. */
  labels?: ReadonlyMap<string, string>;
  /** Onay gerekmiyorsa doğrudan kapatma yerine özel akış (ör. 5 sn geri alma şeridi). */
  onDirectClose?: (existingPaneIds: string[]) => void;
  /** Kapatma onaylandıktan veya doğrudan uygulandıktan sonra çağrılır. */
  onConfirmed?: () => void;
}

export type CloseRequestOutcome = "confirm" | "closed" | "busy" | "empty";

/**
 * Bir veya birden çok bölmeyi/sekme grubunu güvenli biçimde kapatır.
 * Onay penceresi zaten açıksa (art arda hızlı kapatma) yeni istek yutulur ve önceki iptal/onay edilmez.
 */
export function requestTerminalClose(
  paneIds: readonly string[],
  opts?: RequestCloseOptions,
): CloseRequestOutcome {
  if (current !== null || submitting) return "busy";
  const s = useStore.getState();
  const { existingPaneIds, live } = evaluateCloseTargets(
    paneIds, s.terminals, s.agents, s.browserPages, opts?.labels,
  );
  if (existingPaneIds.length === 0) return "empty";

  if (live.length === 0 || !isConfirmCloseEnabled(s.settings)) {
    if (opts?.onDirectClose) {
      opts.onDirectClose(existingPaneIds);
    } else {
      for (const id of existingPaneIds) void closePane(id);
    }
    opts?.onConfirmed?.();
    return "closed";
  }

  current = {
    paneIds: existingPaneIds,
    live,
    labels: opts?.labels ?? new Map(),
    onConfirmed: opts?.onConfirmed,
  };
  emit();
  return "confirm";
}

export function cancelCloseConfirm(): void {
  if (current === null) return;
  current = null;
  emit();
}

/**
 * Diyalog açıkken terminal kendiliğinden kapandıysa/çıktıysa ya da çıkış onayı açıldıysa diyalogu tazeler veya kapatır.
 */
export function reconcileCloseConfirm(
  terminals: readonly Terminal[],
  agents: readonly Agent[],
  browserPages: readonly Pick<BrowserPageState, "id">[],
  quitConfirmOpen: boolean,
): void {
  if (current === null) return;
  if (quitConfirmOpen) {
    current = null;
    emit();
    return;
  }
  const { existingPaneIds, live } = evaluateCloseTargets(
    current.paneIds, terminals, agents, browserPages, current.labels,
  );
  if (live.length === 0 || existingPaneIds.length === 0) {
    current = null;
    emit();
    return;
  }
  const samePanes = existingPaneIds.length === current.paneIds.length
    && existingPaneIds.every((id, i) => id === current!.paneIds[i]);
  const sameLive = live.length === current.live.length
    && live.every((x, i) => x.id === current!.live[i].id && x.label === current!.live[i].label);
  if (!samePanes || !sameLive) {
    current = { ...current, paneIds: existingPaneIds, live };
    emit();
  }
}

/** Kullanıcı onayladı: gerekirse "Bir daha sorma" ayarını kaydeder ve hâlâ mevcut olan hedefleri kapatır. */
export async function confirmCloseNow(dontAskAgain: boolean): Promise<void> {
  if (current === null || submitting) return;
  submitting = true;
  const req = current;
  current = null;
  emit();
  try {
    if (dontAskAgain) {
      setSetting(CONFIRM_CLOSE_KEY, false).catch((e) => notifyActionError(e, "Ayar kaydedilemedi"));
    }
    const s = useStore.getState();
    const { existingPaneIds } = evaluateCloseTargets(req.paneIds, s.terminals, s.agents, s.browserPages, req.labels);
    await Promise.allSettled(existingPaneIds.map((id) => closePane(id)));
    req.onConfirmed?.();
  } finally {
    submitting = false;
  }
}

/** Testler için dahili durumu sıfırlar. */
export function resetCloseGuardForTest(): void {
  current = null;
  submitting = false;
  emit();
}
