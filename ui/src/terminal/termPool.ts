// Kalıcı xterm örnek havuzu: sayfalar arası geçişte Terminal ve TermSocket yaşar,
// görünüm kapanınca imleç ve scroll konumu korunur, yalnızca terminal kapatılınca bırakılır.
import { FitAddon } from "@xterm/addon-fit";
import { Unicode11Addon } from "@xterm/addon-unicode11";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { WebglAddon } from "@xterm/addon-webgl";
import { Terminal } from "@xterm/xterm";
import type { ITheme } from "@xterm/xterm";
import { asksOnScreen, dialogOnScreen, readTermChoice } from "./termChoice";
import type { TermChoice } from "./termChoice";
import { openBrowserUrl } from "../app/actions";
import { getDaemonInfo } from "../lib/daemon";
import { profileTool } from "../lib/accounts";
import { useStore } from "../lib/store";
import { THEME_EVENT } from "../lib/theme";
import { agentForTerminal, forgetTerminal } from "./chatView";
import { isElementVisible } from "./fitController";
import { terminalKey } from "./keys";
import { createReplayGuard } from "./replayGuard";
import { applyAnchor, captureAnchor } from "./scrollAnchor";
import type { ScrollAnchor } from "./scrollAnchor";
import { clearUnsentInput, noteTerminalInput } from "./terminalInput";
import { TermSocket } from "./termSocket";
import type { InputTrouble, TermState } from "./termSocket";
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
  inputTrouble: InputTrouble | null;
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
  /** Donmuş terminal uyarısı; son bildirimden INPUT_NOTE_MS sonra iner. */
  inputTrouble: InputTrouble | null;
  inputTimer: ReturnType<typeof setTimeout> | null;
  visible: boolean;
  mounted: boolean;
  scroll: { viewportY: number; atBottom: boolean } | null;
  /** Tampondan yeniden kurulumdan önce okunan yer; replay bitince uygulanır. */
  anchor: ScrollAnchor | null;
  listener: ((snap: TermSnapshot) => void) | null;
  /** P32: Ctrl+F (görünüm bağlar). */
  onFind: (() => void) | null;
  /** Sohbet istemi gönderiliyor: Enter'a kadar gelen yazımlar burada bekler; null = gönderim yok. */
  pending: (() => void)[] | null;
}

const INPUT_NOTE_MS = 6000;
const pool = new Map<string, PooledTerm>();
/** Budanan (terminali hâlâ açık) örneklerin okunan yeri: görünüme dönünce geri verilir. */
const parkedAnchors = new Map<string, ScrollAnchor>();
/** Kapatılan örneklerin son boyutu: ekranda olmayan terminale bağlanınca programın ekranı daralmaz. */
const lastSize = new Map<string, { cols: number; rows: number }>();
const DAEMON_SIZE = { cols: 120, rows: 30 }; // daemon terminali bu boyutta açar
/** Enter'ı gidemeyen istem gövdesi: hâlâ girdi satırında duruyorsa ikinci kez yazılmaz. */
/** Enter'ı gitmeyen istem. `before`: yazılmadan önce ekranda aynı metin kaç kez vardı (eski mesajda da geçebilir);
 *  `touched`: o günden beri terminalde silme tuşuna basıldı, metin artık girdi satırında olmayabilir. */
interface Stuck { body: string; before: number; touched: boolean }
const stuckPrompts = new Map<string, Stuck>();
/** Esc, geri silme, Ctrl+U, Ctrl+W: girdi satırını (kısmen) boşaltabilir. */
const ERASE = new Set(["\x1b", "\x1b\x1b", "\x7f", "\x15", "\x17"]);
function noteErase(id: string): void {
  const s = stuckPrompts.get(id);
  if (s) s.touched = true;
}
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
    const buf = inst.term.buffer.active;
    if (saved.atBottom) inst.term.scrollToBottom();
    // xterm okunan yeri gizliyken de izler (tampon baştan kırpılınca satır numarası kayar): eski numara yalnız yer
    // kaybolup dibe inildiyse kullanılır.
    else if (buf.viewportY >= buf.baseY) inst.term.scrollToLine(Math.min(saved.viewportY, buf.baseY));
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

export function acquireTermInstance(id: string, hostEl: HTMLElement, visible: boolean, size?: { cols: number; rows: number }): PooledTerm {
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
    // Gizli sekmede ölçülecek yer yok: xterm'in 80x24'üyle bağlanmak programın ekranını daraltıp yeniden sardırırdı.
    ...(size ?? lastSize.get(id) ?? DAEMON_SIZE), theme, fontFamily: font, fontSize: 14, lineHeight: 1.2, fontWeightBold: "600", cursorBlink: true, scrollback: 5000,
    // Kaydırma çubuğunun genişliği; FitAddon sütun hesabında aynı değeri düşer (varsayılan 14).
    overviewRuler: { width: 10 },
    // ConPTY (1.22+) boyut değişince ekranı yeniden çizmez, kendi tamponunu sarar; imleç satırı da aynı sarılmalı.
    reflowCursorLine: true, allowTransparency: false, macOptionIsMeta: false, allowProposedApi: true,
  });
  const guard = createReplayGuard(term);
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
    state: "connecting", detail: "", exitCode: null, inputTrouble: null, inputTimer: null,
    visible, mounted: true, scroll: null, anchor: parkedAnchors.get(id) ?? null, listener: null, onFind: null, pending: null,
  };
  parkedAnchors.delete(id);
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

  const notify = () => inst.listener?.({
    state: inst.state, detail: inst.detail, exitCode: inst.exitCode, inputTrouble: inst.inputTrouble,
  });
  const sock = new TermSocket(id, getDaemonInfo, {
    onData: (b, replay) => queue.push(b, replay),
    onReset: () => { inst.anchor ??= captureAnchor(term); queue.clear(); term.reset(); },
    onState: (s, d) => {
      inst.state = s;
      inst.detail = d ?? "";
      notify();
    },
    onExit: (code) => {
      inst.exitCode = code;
      notify();
    },
    onInputTrouble: (kind) => {
      inst.inputTrouble = kind;
      if (inst.inputTimer) clearTimeout(inst.inputTimer);
      inst.inputTimer = setTimeout(() => {
        inst.inputTrouble = inst.inputTimer = null;
        notify();
      }, INPUT_NOTE_MS);
      notify();
    },
  }, { cols: term.cols, rows: term.rows });

  const queue = new WriteQueue((d, done, replay) => {
    if (!replay) return term.write(d, done);
    // Tampon tam sıfırlamayla başlar; yukarı kaydırılmış okuma yeri kaybolmasın.
    const anchor = inst.anchor ?? captureAnchor(term);
    inst.anchor = null;
    guard.begin();
    term.write(d, () => {
      const focus = guard.end();
      if (anchor) applyAnchor(term, anchor);
      if (focus) send(focus);
      done();
    });
  }, () => sock.reattach());
  inst.sock = sock;
  inst.queue = queue;

  const inOrder = (write: () => void) => { if (inst.pending) inst.pending.push(write); else write(); };
  const send = (d: string) => inOrder(() => {
    if (d === "\r" || d === "\x03") stuckPrompts.delete(id); // kullanıcı kalan metni kendisi gönderdi ya da sildi
    else if (ERASE.has(d)) noteErase(id);
    noteTerminalInput(id, d);
    sock.type(d);
  });
  // Panoda yalnız görsel varsa yapıştırılacak metin yoktur: Claude Code görseli panodan kendi tuşuyla (Alt+V) okur.
  stageEl.addEventListener("paste", (e) => {
    if (!hasOnlyImage(e.clipboardData) || !readsClipboardImage(id)) return;
    e.preventDefault();
    e.stopPropagation();
    send(PASTE_IMAGE);
  }, true);
  term.onData((d) => { if (!guard.swallows(d)) send(d); });
  term.onBinary((d) => inOrder(() => sock.writeBinary(d)));
  term.onResize(({ cols, rows }) => {
    if (inst.visible) sock.resize(cols, rows);
  });
  term.attachCustomKeyEventHandler((e) => {
    // xterm Shift+Enter'ı yalın Enter gibi yollar: yarım istem giderdi. Ajanların yeni satır tuşu Alt+Enter'dır.
    if (isNewlineKey(e) && takesNewline(id)) {
      if (e.type === "keydown") { e.preventDefault(); send(NEWLINE); }
      return false;
    }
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
  answered.delete(id);
  const inst = pool.get(id);
  if (!inst) return;
  pool.delete(id);
  devTerms?.delete(id);
  inst.listener = null;
  inst.visible = false;
  inst.mounted = false;
  inst.sock.dispose();
  if (useStore.getState().terminals.some((t) => t.id === id)) lastSize.set(id, { cols: inst.term.cols, rows: inst.term.rows });
  if (inst.inputTimer) clearTimeout(inst.inputTimer);
  inst.queue.clear();
  webglPool.release(id);
  inst.webgl?.dispose();
  inst.webgl = null;
  inst.term.dispose();
  inst.stageEl.remove();
}

/** Ekranda olmasa da budanmayacak terminaller (istem kuyruğu olanlar: soket kapanırsa kuyruk ilerleyemez). */
const pinned = new Set<string>();
type PinOwner = "queue" | "limit" | "send";
export function pinTermInstance(id: string, on: boolean, owner: PinOwner = "queue"): void {
  if (on) pinned.add(`${owner} ${id}`); else pinned.delete(`${owner} ${id}`);
}

export function pruneTermPool(keepIds: ReadonlySet<string>): void {
  for (const [id, inst] of pool) {
    if (!keepIds.has(id) && !inst.mounted && !inst.pending && !(["queue", "limit", "send"] as const).some((o) => pinned.has(`${o} ${id}`))) {
      const anchor = inst.anchor ?? captureAnchor(inst.term);
      if (anchor) parkedAnchors.set(id, anchor);
      disposeTermInstance(id);
    }
  }
}

useStore.subscribe((state, prev) => {
  if (state.terminals === prev.terminals) return;
  const alive = new Set(state.terminals.map((t) => t.id));
  for (const t of prev.terminals) {
    if (alive.has(t.id)) continue;
    forgetTerminal(t.id);
    lastPrompt.delete(t.id);
    cut.delete(t.id);
    parkedAnchors.delete(t.id);
    stuckPrompts.delete(t.id);
    lastSize.delete(t.id);
  }
  for (const id of Array.from(pool.keys())) {
    if (!alive.has(id)) disposeTermInstance(id);
  }
});

/** sent: gövde ve Enter yazıldı · failed: hiçbir şey yazılmadı · no-enter: gövde yazıldı, Enter gitmedi ·
 *  blocked: önceki istemin metni girdi satırında duruyor, üstüne yazılmadı · asking: ajanın bir penceresi açık, yazılan onu yanıtlardı. */
export type SendResult = "sent" | "failed" | "no-enter" | "blocked" | "asking";
/** Gövdeyle Enter arası. Tek okumada gelen uzun metin + Enter'ı ajan yapıştırma sayıp göndermiyor (manager.py ile aynı). */
export const ENTER_DELAY_MS = 150;

/** Claude Code ve Codex uzun yapıştırmayı girdi satırında bu yer tutucuyla gösterir. */
const PASTE_MARK = /\[Pasted (?:text|content)\b/i;

/** Gövde ekranda (son satırlarda) kaç kez duruyor? Boşluk ve çerçeve çizgileri sayılmaz. */
function countOnScreen(term: Terminal, body: string): number {
  const buf = term.buffer.active;
  let screen = "";
  for (let y = buf.baseY; y < buf.baseY + term.rows; y++) screen += buf.getLine(y)?.translateToString(true) ?? "";
  const marks = body.length > 400 || body.includes("\n") ? screen.split(PASTE_MARK).length - 1 : 0;
  const bare = (s: string) => s.replace(/[\s\u2500-\u257f]/g, "");
  const tail = bare(body).slice(-40);
  return marks + (tail ? bare(screen).split(tail).length - 1 : 0);
}

/** Deneysel sohbet görünümü: metni terminale yazar, ayrı ve gecikmeli Enter ile gönderir. Çok satırlı metin köşeli
 *  yapıştırma (bracketed paste) ile gider ki ajan satırları tek istem sayar. Arada başka yazım ya da ikinci gönderim
 *  giremez; terminal ya da soket bağlantısı değiştiyse Enter yazılmaz. */
const CONNECT_MS = 8_000;
/** Ekranda hiç açılmamış ya da budanmış terminale görünmeden bağlanır. Bağlıysa hemen, ekranı kurulunca true. */
export async function connectTermInstance(id: string): Promise<boolean> {
  if (!useStore.getState().terminals.some((t) => t.id === id && t.status === "running")) return false;
  let inst = pool.get(id);
  if (!inst) {
    const park = getParkEl();
    if (!park) return false;
    inst = acquireTermInstance(id, park, false, lastSize.get(id) ?? DAEMON_SIZE);
    inst.mounted = false;
  }
  const until = Date.now() + CONNECT_MS;
  while (pool.get(id) === inst && inst.exitCode === null && Date.now() < until) {
    if (inst.state === "online" && inst.queue.idle) return true;
    await new Promise((r) => setTimeout(r, 50));
  }
  return false;
}

/** `sendPromptToTerminal`, terminal o an ekranda olmasa da (değişiklik penceresi proje sayfasından açılabilir). */
export async function sendPromptAnywhere(id: string, text: string): Promise<SendResult> {
  pinTermInstance(id, true, "send");
  try {
    return await connectTermInstance(id) ? await sendPromptToTerminal(id, text) : "failed";
  } finally {
    pinTermInstance(id, false, "send");
  }
}

export function sendPromptToTerminal(id: string, text: string): Promise<SendResult> {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online" || inst.pending) return Promise.resolve("failed");
  // eslint-disable-next-line no-control-regex
  const body = text.replace(/\r\n?/g, "\n").replace(/[\x00-\x08\x0b-\x1f\x7f]/g, "").trim();
  if (!body) return Promise.resolve("failed");
  if (screenDialog(id)) return Promise.resolve("asking");
  // Sekme karakteri de yapıştırma olarak gider: tek başına Tab tuşu sayılır (tamamlama, kip değiştirme).
  const connection = inst.sock.connection;
  // Önceki denemede Enter gitmediyse metin girdi satırındadır: aynı istemde yalnız Enter yazılır, başkası eklenmez.
  const left = stuckPrompts.get(id);
  if (left !== undefined && !inst.queue.idle) return Promise.resolve("failed"); // ekran henüz yeniden kuruluyor
  const seen = left === undefined ? 0 : countOnScreen(inst.term, left.body);
  const waiting = left !== undefined && seen > (left.touched ? left.before : 0);
  if (waiting && left.body !== body) return Promise.resolve("blocked");
  stuckPrompts.delete(id);
  if (!waiting) clearRestored(id, inst);
  lastPrompt.set(id, body);
  const before = waiting ? left.before : countOnScreen(inst.term, body);
  if (!waiting && !inst.sock.write(/[\n\t]/.test(body) ? `\x1b[200~${body}\x1b[201~` : body)) return Promise.resolve("failed");
  const held: (() => void)[] = [];
  inst.pending = held;
  return new Promise((resolve) => setTimeout(() => {
    inst.pending = null;
    const ok = pool.get(id) === inst && inst.sock.connection === connection && inst.exitCode === null && inst.sock.write("\r");
    if (ok) clearUnsentInput(id);
    else if (pool.get(id) === inst && inst.exitCode === null) stuckPrompts.set(id, { body, before, touched: false });
    for (const write of held) write();
    resolve(ok ? "sent" : "no-enter");
  }, ENTER_DELAY_MS));
}

const NEWLINE = "\x1b\r"; // Alt+Enter
const isNewlineKey = (e: KeyboardEvent) => e.key === "Enter" && e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey && !e.isComposing;
/** Terminalde ajan mı çalışıyor (kabukta elle açılmış olabilir)? Kabukta ya da ajan çıkınca tuş olduğu gibi kalır. */
function takesNewline(id: string): boolean {
  const s = useStore.getState();
  const state = agentForTerminal(s.agents, id)?.state;
  if (state !== undefined && state !== "ended" && state !== "interrupted") return true;
  const term = s.terminals.find((x) => x.id === id);
  return state === undefined ? Boolean(term?.agent) || profileTool(term?.profile ?? "") !== null : false;
}

const PASTE_IMAGE = "\x1bv"; // Alt+V
/** Panoda görsel var, düz metin yok (ör. ekran görüntüsü). Metin de varsa olağan yapıştırma sürer. */
export function hasOnlyImage(data: Pick<DataTransfer, "items" | "types"> | null): boolean {
  if (!data || data.types.includes("text/plain")) return false;
  return Array.from(data.items).some((x) => x.kind === "file" && x.type.startsWith("image/"));
}
/** Yalnız Claude Code'un panodan görsel tuşu biliniyor; öteki araçlarda tuş uydurulmaz. */
function readsClipboardImage(id: string): boolean {
  const term = useStore.getState().terminals.find((x) => x.id === id);
  return term?.agent === "claude" || profileTool(term?.profile ?? "") === "claude";
}
/** Sohbet kutusuna yapıştırılan görseli ajanın kendi kutusuna ekletir; sonraki istemle birlikte gider. */
export function pasteImageToTerminal(id: string): boolean {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online" || inst.pending || inst.exitCode !== null || !readsClipboardImage(id)) return false;
  noteTerminalInput(id, PASTE_IMAGE);
  return inst.sock.write(PASTE_IMAGE);
}

/** Metni terminalin girdi satırına yapıştırır (Enter yok); pano yapıştırmasıyla aynı yoldan gider. */
export function pasteToTerminal(id: string, text: string): boolean {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online" || inst.exitCode !== null) return false;
  inst.term.paste(text);
  inst.term.focus();
  return true;
}

/** Sohbet görünümündeki "Durdur": ajanın kendi kesme tuşu Esc terminale yazılır (Claude Code ve Codex çalışan turu
 *  keser; oturumu kapatmaz). Terminal havuzda değilse ya da bağlı değilse false. */
export function interruptTerminal(id: string): boolean {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online") return false;
  noteErase(id);
  cut.add(id);
  if (!inst.pending) return inst.sock.write("\x1b");
  inst.pending.push(() => { inst.sock.write("\x1b"); });
  return true;
}

/** Terminalin görünen satırları; ekran henüz kuruluyorsa null. */
function screenLines(id: string): string[] | null {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online" || inst.exitCode !== null || !inst.queue.idle) return null;
  const buf = inst.term.buffer.active;
  const lines: string[] = [];
  for (let y = buf.baseY; y < buf.baseY + inst.term.rows; y++) {
    const line = buf.getLine(y);
    const text = line?.translateToString(true) ?? "";
    // Dar terminalde uzun satırı terminalin kendisi böler: parçalar tek satırdır.
    if (line?.isWrapped && lines.length) lines[lines.length - 1] += text; else lines.push(text);
  }
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines;
}

/** Ajanın terminalde o an sorduğu seçim (izin isteği); ekran henüz kuruluyorsa ya da biçim tanınmıyorsa null. */
export function screenChoice(id: string): TermChoice | null {
  const lines = screenLines(id);
  return lines && readTermChoice(lines);
}

/** Ekranda işaretli bir seçim listesi açık mı (klasöre güven, giriş yöntemi…)? Sorusu okunamasa da olur: o sırada yazılan
 *  metin ve Enter soruyu yanıtlardı. */
export const screenAsks = (id: string): boolean => asksOnScreen(screenLines(id) ?? []);
export const screenDialog = (id: string): boolean => dialogOnScreen(screenLines(id) ?? []);

/** Claude Code limit dolunca "ne yapmak istersin" menüsü açar. Limit sıfırlanınca oturumu sürdürecek istem menüye yazılmasın
 *  diye yalnız bu menü Esc ile kapatılır; başka pencereye dokunulmaz. */
export async function closeLimitMenu(id: string): Promise<void> {
  const inst = pool.get(id);
  if (!inst || inst.pending || !screenDialog(id) || !screenChoice(id)?.options.some((o) => /\bwait for (?:the )?limit\b/i.test(o))) return;
  inst.sock.write("\x1b");
  for (let i = 0; i < 20 && screenDialog(id); i++) await new Promise((r) => setTimeout(r, 50));
}

/** Claude Code, yanıt başlamadan kesilen istemi kendi kutusuna geri yazar: sonraki istem onun sonuna yapışıp tek mesaj
 *  olarak giderdi. Kesilen istem kutuda duruyorsa silinir (Ctrl+U, satır başına bir). */
const lastPrompt = new Map<string, string>();
const cut = new Set<string>();
function clearRestored(id: string, inst: { sock: { write(data: string): boolean } }): void {
  const body = lastPrompt.get(id);
  if (!cut.delete(id) || !body) return;
  const head = body.split("\n")[0].trim().slice(0, 24);
  const box = (screenLines(id) ?? []).slice(-14).some((l) => /^[\s│┃]*[❯›>]\s?/.test(l) && l.replace(/^[\s│┃]*[❯›>]\s*/, "").startsWith(head));
  if (box) inst.sock.write("\x15".repeat(Math.min(40, body.split("\n").length + 1)));
}

/** Yanıtı yazılmış ama ekrandan henüz kalkmamış soru. Ajan yavaşsa ikinci bir Enter sıradaki soruya giderdi: bu kayıt
 *  durdukça aynı soruya yeniden yanıt yazılmaz. Soru ekrandan kalkınca ya da ajanın durumu değişince silinir. */
const answered = new Map<string, { key: string; state: string | undefined; misses: number }>();
const stateOf = (id: string) => agentForTerminal(useStore.getState().agents, id)?.state;
/** Sohbet kartının yokladığı soru; `locked`: yanıtı gitti, terminalin işlemesi bekleniyor. */
export function pollChoice(id: string): { choice: TermChoice | null; locked: boolean } {
  const choice = screenChoice(id);
  const a = answered.get(id);
  if (a) {
    // Tek boş okuma yarım çizilmiş ekran olabilir: soru art arda iki okumada yoksa kalkmıştır.
    if (choice?.key === a.key) a.misses = 0; else a.misses++;
    if (a.misses >= 2 || stateOf(id) !== a.state) answered.delete(id);
  }
  return { choice, locked: choice !== null && answered.get(id)?.key === choice.key };
}

/** sent: seçenek işaretlendi, ekrandan doğrulandı, Enter yazıldı · changed: soru ekranda artık aynı değil, onay yazılmadı ·
 *  failed: terminal bağlı değil ya da işaret istenen seçeneğe gelmedi, onay yazılmadı. */
export type AnswerResult = "sent" | "changed" | "failed";
const STEP_MS = 1500;
/** Enter'dan önce ekran bu kadar süre aynı kalmalı: çizim sürerken onay yazılmaz. */
const SETTLE_MS = 120;
/** Sohbet görünümünden izin yanıtı. Rakam tuşu yazılmaz: oklarla istenen seçeneğe gidilir, her adımda ekran yeniden okunur ve
 *  Enter ancak aynı soruda istenen seçenek işaretli görününce yazılır. Soru değiştiyse hiçbir onay gitmez. */
/** asking: ajan kendi soru aracıyla soruyor; o sırada durumu "izin bekliyor" değil "çalışıyor" görünebilir. */
export async function answerChoice(id: string, key: string, index: number, asking = false): Promise<AnswerResult> {
  const inst = pool.get(id);
  if (!inst || inst.state !== "online" || inst.pending || inst.exitCode !== null) return "failed";
  const connection = inst.sock.connection;
  const alive = () => pool.get(id) === inst && inst.sock.connection === connection && inst.exitCode === null;
  const permission = () => {
    const s = agentForTerminal(useStore.getState().agents, id)?.state;
    return asking || s === "permission";
  };
  const held: (() => void)[] = [];
  inst.pending = held; // arada başka yazım ya da istem araya giremez
  try {
    let now = screenChoice(id);
    if (!now || now.key !== key || index < 0 || index >= now.options.length) return "changed";
    const before = answered.get(id);
    if (before?.key === key && before.state === stateOf(id)) return "failed";
    while (now.selected !== index) {
      const from: number = now.selected;
      const app = inst.term.modes?.applicationCursorKeysMode ? "O" : "[";
      if (!alive() || !inst.sock.write(`\x1b${app}${index > from ? "B" : "A"}`)) return "failed";
      const until = Date.now() + STEP_MS;
      do {
        await new Promise((r) => setTimeout(r, 30));
        if (!alive()) return "failed";
        now = screenChoice(id);
        if (now && now.key !== key) return "changed";
      } while ((!now || now.selected === from) && Date.now() < until);
      // İşaret kımıldamadı ya da beklenenden başka yöne gitti: tahminle Enter yazılmaz.
      if (!now || Math.abs(index - now.selected) >= Math.abs(index - from)) return "failed";
    }
    await new Promise((r) => setTimeout(r, SETTLE_MS));
    if (!alive()) return "failed";
    now = screenChoice(id);
    if (!now || now.key !== key || now.selected !== index || !permission()) return "changed";
    if (!inst.sock.write("\r")) return "failed";
    answered.set(id, { key, state: stateOf(id), misses: 0 });
    return "sent";
  } finally {
    if (inst.pending === held) inst.pending = null;
    for (const write of held) write();
  }
}
