// Terminale klavyeden yazılanın izi (yalnız "gönderilmemiş girdi var mı" bayrağı; yazılanın kendisi saklanmaz).
// İstem kuyruğu bunu okur: yarım yazının üstüne istem göndermez, Esc/Ctrl+C ile kesmede duraklar.
import { useStore } from "../lib/store";
import { agentForTerminal } from "./chatView";

// xterm.js'in kendiliğinden yanıtları (odak, cihaz/imleç/kip raporu, fare) kullanıcı girdisi değildir (ws_term.py ile aynı).
// eslint-disable-next-line no-control-regex
const AUTO_REPLY = /\x1b\[[IO]|\x1b\[[?>=]?[0-9;]*(?:[cnRt]|\$y)|\x1b\[<[0-9;]*[Mm]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\/g;

/** Shift+Tab (kip değiştirme), Ctrl+O ve Ctrl+T (döküm, görev listesi): ajanın ekranını değiştirir, kutuya metin yazmaz. */
const VIEW_KEYS = new Set(["\x1b[Z", "\x0f", "\x14"]);

const dirty = new Set<string>();
/** submit: yalın Enter (girdi satırı gönderildi). */
type Listener = (terminalId: string, interrupt: boolean, submit: boolean) => void;
const listeners = new Set<Listener>();

export const hasUnsentInput = (terminalId: string): boolean => dirty.has(terminalId);
export const clearUnsentInput = (terminalId: string): void => { dirty.delete(terminalId); };

export function onTerminalInput(fn: Listener): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** xterm `onData`: Esc ve Ctrl+C kesme; yalın Enter ve Ctrl+C girdiyi boşaltır; gerisi gönderilmemiş girdi sayılır. */
export function noteTerminalInput(terminalId: string, data: string): void {
  const text = data.replace(AUTO_REPLY, "");
  if (!text || VIEW_KEYS.has(text)) return;
  const interrupt = text === "\x1b" || text === "\x1b\x1b" || text === "\x03";
  // İzin penceresindeki seçim tuşları (ör. "1") istem kutusuna yazılmaz.
  if (!interrupt && agentForTerminal(useStore.getState().agents, terminalId)?.state === "permission") return;
  if (text === "\r" || text === "\x03") dirty.delete(terminalId);
  else if (!interrupt) dirty.add(terminalId);
  for (const fn of listeners) fn(terminalId, interrupt, text === "\r");
}

/** Testler için sıfırlama (dinleyiciler kendi aboneliklerini kaldırır). */
export function resetTerminalInput(): void {
  dirty.clear();
}
