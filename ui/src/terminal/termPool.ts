// Kalıcı xterm örnek havuzu: sayfalar arası geçişte Terminal ve TermSocket yaşar,
// görünüm kapanınca imleç ve scroll konumu korunur, yalnızca terminal kapatılınca bırakılır.
import { FitAddon } from "@xterm/addon-fit";
import { Unicode11Addon } from "@xterm/addon-unicode11";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { WebglAddon } from "@xterm/addon-webgl";
import { Terminal } from "@xterm/xterm";
import type { ITheme } from "@xterm/xterm";
import { openBrowserUrl } from "../app/actions";
import { getDaemonInfo } from "../lib/daemon";
import { useStore } from "../lib/store";
import { THEME_EVENT } from "../lib/theme";
import { isElementVisible } from "./fitController";
import { terminalKey } from "./keys";
import { TermSocket } from "./termSocket";
import type { TermState } from "./termSocket";
import {
  createWebglLruPool, dropWebglSlot, MAX_WEBGL_CONTEXTS, pickWebglEvictionId, stepWebglLru,
} from "./webglPool";
import type {
  WebglAddonLike, WebglFallbackReason, WebglLruPool, WebglPoolDeps, WebglSlot, WebglStepResult,
} from "./webglPool";
import { WriteQueue } from "./writeQueue";

export {
  createWebglLruPool, dropWebglSlot, MAX_WEBGL_CONTEXTS, pickWebglEvictionId, stepWebglLru,
};
export type {
  WebglAddonLike, WebglFallbackReason, WebglLruPool, WebglPoolDeps, WebglSlot, WebglStepResult,
};

const ANSI = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"] as const;

/** Yalnız geliştirme/test: e2e terminal tamponunu okuyabilsin (WebGL çiziminde metin DOM'da yok). */
export const devTerms: Map<string, Terminal> | null = import.meta.env.DEV ? new Map() : null;
if (devTerms && typeof window !== "undefined") {
  (window as unknown as { __masaTerms?: Map<string, Terminal> }).__masaTerms = devTerms;
}

export interface TermSnapshot {
  state: TermState;
  detail: string;
  exitCode: number | null;
}

export interface PooledTerm {
  id: string;
  stageEl: HTMLDivElement;
  term: Terminal;
  fit: FitAddon;
  webgl: WebglAddon | null;
  sock: TermSocket;
  queue: WriteQueue;
  state: TermState;
  detail: string;
  exitCode: number | null;
  visible: boolean;
  mounted: boolean;
  scroll: { viewportY: number; atBottom: boolean } | null;
  listener: ((snap: TermSnapshot) => void) | null;
  /** P32: Ctrl+F (görünüm bağlar). */
  onFind: (() => void) | null;
}

const pool = new Map<string, PooledTerm>();
let parkEl: HTMLDivElement | null = null;

const webglPool = createWebglLruPool<WebglAddon>({
  maxContexts: MAX_WEBGL_CONTEXTS,
  createAddon: () => new WebglAddon(),
  onAttach: (id, addon) => {
    const inst = pool.get(id);
    if (!inst) throw new Error(`Terminal havuzda yok: ${id}`);
    inst.term.loadAddon(addon);
    inst.webgl = addon;
  },
  onFallBackToDom: (id, reason) => {
    const inst = pool.get(id);
    if (!inst) return;
    inst.webgl = null;
    if (reason !== "disposed" && inst.term.rows > 0) {
      try {
        inst.term.refresh(0, inst.term.rows - 1);
      } catch {
        /* DOM işleyicisine geçişte güvenli yenileme */
      }
    }
  },
});

/** Terminal içindeki bağlantıları varsayılan olarak Masa dahili tarayıcısında açar (yalnız http/https). */
export async function openTerminalLink(uri: string): Promise<boolean> {
  return openBrowserUrl(uri, { preferSplit: true });
}

function getParkEl(): HTMLDivElement | null {
  if (typeof document === "undefined") return null;
  if (!parkEl || !parkEl.isConnected) {
    parkEl = document.createElement("div");
    parkEl.hidden = true;
    parkEl.setAttribute("aria-hidden", "true");
    parkEl.dataset.termPark = "true";
    document.body.appendChild(parkEl);
  }
  return parkEl;
}

export function readTheme(): { theme: ITheme; font: string } {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string) => css.getPropertyValue(name).trim();
  const theme: ITheme = {
    background: v("--terminal-bg"), foreground: v("--term-fg"), cursor: v("--term-cursor"),
    cursorAccent: v("--terminal-bg"), selectionBackground: v("--term-selection"),
  };
  const t = theme as Record<string, string>;
  for (const c of ANSI) {
    t[c] = v(`--ansi-${c}`);
    t[`bright${c[0].toUpperCase()}${c.slice(1)}`] = v(`--ansi-bright-${c}`);
  }
  return { theme, font: v("--font-mono") };
}

/** Tema değişince (Ayarlar ya da işletim sistemi) açık terminaller yeni renkleri alır; içerik ve scroll korunur. */
export function applyThemeToPool(): void {
  const { theme } = readTheme();
  for (const inst of pool.values()) {
    try {
      inst.term.options.theme = theme;
    } catch {
      /* kapanmakta olan örnek: atla */
    }
  }
}
if (typeof window !== "undefined") window.addEventListener(THEME_EVENT, applyThemeToPool);

export function saveScrollState(inst: PooledTerm): void {
  try {
    const buf = inst.term.buffer.active;
    inst.scroll = {
      viewportY: buf.viewportY,
      atBottom: buf.viewportY >= buf.baseY,
    };
  } catch {
    inst.scroll = null;
  }
}

export function restoreScrollAndRefresh(inst: PooledTerm): void {
  const saved = inst.scroll;
  inst.scroll = null;
  if (saved) {
    if (saved.atBottom) inst.term.scrollToBottom();
    else inst.term.scrollToLine(Math.min(saved.viewportY, inst.term.buffer.active.baseY));
  }
  if (inst.term.rows > 0) inst.term.refresh(0, inst.term.rows - 1);
}

/** Görünürlük değiştiğinde kaydırma durumunu ve WebGL LRU önceliğini günceller. */
export function setTermVisible(id: string, visible: boolean): void {
  const inst = pool.get(id);
  if (!inst) return;
  if (!visible && inst.visible) saveScrollState(inst);
  inst.visible = visible;
  webglPool.touch(id, visible);
}

export function acquireTermInstance(id: string, hostEl: HTMLElement, visible: boolean): PooledTerm {
  const existing = pool.get(id);
  if (existing) {
    existing.visible = visible;
    existing.mounted = true;
    if (existing.stageEl.parentElement !== hostEl) hostEl.appendChild(existing.stageEl);
    webglPool.touch(id, visible);
    return existing;
  }

  const stageEl = document.createElement("div");
  stageEl.className = "xterm-stage";
  hostEl.appendChild(stageEl);

  const { theme, font } = readTheme();
  const term = new Terminal({
    theme, fontFamily: font, fontSize: 13, lineHeight: 1.15, cursorBlink: true, scrollback: 5000,
    allowTransparency: false, macOptionIsMeta: false, allowProposedApi: true,
  });
  const fit = new FitAddon();
  const unicode11 = new Unicode11Addon();
  const webLinks = new WebLinksAddon((_event, uri) => {
    void openTerminalLink(uri);
  });
  term.loadAddon(fit);
  term.loadAddon(unicode11);
  term.unicode.activeVersion = "11";
  term.loadAddon(webLinks);
  term.open(stageEl);
  stageEl.addEventListener("webglcontextlost", () => {
    webglPool.loseContext(id);
  }, true);

  const inst: PooledTerm = {
    id, stageEl, term, fit, webgl: null,
    sock: null as unknown as TermSocket,
    queue: null as unknown as WriteQueue,
    state: "connecting", detail: "", exitCode: null,
    visible, mounted: true, scroll: null, listener: null, onFind: null,
  };
  pool.set(id, inst);
  webglPool.touch(id, visible);

  if (visible && isElementVisible(hostEl)) {
    try {
      const dims = fit.proposeDimensions();
      if (dims && dims.cols >= 2 && dims.rows >= 1 && (dims.cols !== term.cols || dims.rows !== term.rows)) {
        fit.fit();
      }
    } catch {
      /* ilk boyama henüz hazır değil; rAF sonrasında ölçülür */
    }
  }

  const sock = new TermSocket(id, getDaemonInfo, {
    onData: (b) => queue.push(b),
    onReset: () => { queue.clear(); term.reset(); },
    onState: (s, d) => {
      inst.state = s;
      inst.detail = d ?? "";
      inst.listener?.({ state: inst.state, detail: inst.detail, exitCode: inst.exitCode });
    },
    onExit: (code) => {
      inst.exitCode = code;
      inst.listener?.({ state: inst.state, detail: inst.detail, exitCode: inst.exitCode });
    },
  }, { cols: term.cols, rows: term.rows });

  const queue = new WriteQueue((d, done) => term.write(d, done), () => sock.reattach());
  inst.sock = sock;
  inst.queue = queue;

  term.onData((d) => sock.write(d));
  term.onBinary((d) => sock.writeBinary(d));
  term.onResize(({ cols, rows }) => {
    if (inst.visible) sock.resize(cols, rows);
  });
  term.attachCustomKeyEventHandler((e) => {
    const action = terminalKey(e, term.hasSelection());
    if (action === "term") return true;
    if (action === "find") {
      if (e.type === "keydown") {
        e.preventDefault();
        inst.onFind?.();
      }
      return false;
    }
    if (action === "copy" && e.type === "keydown") {
      const text = term.getSelection();
      void navigator.clipboard?.writeText(text).catch(() => undefined);
      term.clearSelection();
      e.preventDefault();
    }
    return false;
  });

  devTerms?.set(id, term);
  sock.start();
  return inst;
}

export function releaseTermInstance(id: string, hostEl: HTMLElement | null): void {
  const inst = pool.get(id);
  if (!inst) return;
  saveScrollState(inst);
  inst.visible = false;
  inst.mounted = false;
  inst.listener = null;
  webglPool.touch(id, false);
  if (hostEl && inst.stageEl.parentElement === hostEl) {
    getParkEl()?.appendChild(inst.stageEl);
  }
}

export function disposeTermInstance(id: string): void {
  const inst = pool.get(id);
  if (!inst) return;
  pool.delete(id);
  devTerms?.delete(id);
  inst.listener = null;
  inst.visible = false;
  inst.mounted = false;
  inst.sock.dispose();
  inst.queue.clear();
  webglPool.release(id);
  inst.webgl?.dispose();
  inst.webgl = null;
  inst.term.dispose();
  inst.stageEl.remove();
}

export function pruneTermPool(keepIds: ReadonlySet<string>): void {
  for (const [id, inst] of pool) {
    if (!keepIds.has(id) && !inst.mounted) {
      disposeTermInstance(id);
    }
  }
}

useStore.subscribe((state, prev) => {
  if (state.terminals === prev.terminals || pool.size === 0) return;
  const alive = new Set(state.terminals.map((t) => t.id));
  for (const id of Array.from(pool.keys())) {
    if (!alive.has(id)) disposeTermInstance(id);
  }
});

/** Deneysel sohbet görünümü: metni terminale yazar ve gönderir. Çok satırlı metin köşeli yapıştırma (bracketed
 *  paste) ile gider ki ajan satırları tek istem sayar. Terminal havuzda değilse ya da bağlı değilse false. */
export function sendPromptToTerminal(id: string, text: string): boolean {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online") return false;
  const body = text.replace(/\r\n?/g, "\n").trim();
  if (!body) return false;
  inst.sock.write(body.includes("\n") ? `\x1b[200~${body}\x1b[201~` : body);
  setTimeout(() => inst.sock.write("\r"), 30);
  return true;
}
