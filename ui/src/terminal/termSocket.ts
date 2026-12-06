// Terminal soketi istemcisi (plan §4.3, §4.5): /ws/term/{id}, ilk metin çerçevesi attach; ikili giriş/çıkış.
// Kopunca titreşimli artan beklemeyle yeniden bağlanır; tek seferde tek soket (eski soket bırakılır).
import type { ErrorCode } from "../lib/protocol.gen";
import { jitteredDelay, STABLE_MS } from "../lib/socket";
import type { DaemonInfo } from "../lib/socket";

/** connecting: ilk bağlanış · online: çıktı akıyor · offline: kopuk, yeniden deneniyor · son üçü kalıcı. */
export type TermState = "connecting" | "online" | "offline" | "exited" | "unauthorized" | "not_found" | "failed";

export interface TermHandlers {
  onData(bytes: Uint8Array): void;
  /** Sunucu `resync` yolladı: ekran sıfırlanır, ardından tampon baştan gelir. */
  onReset(): void;
  onState(state: TermState, detail?: string): void;
  onExit(code: number | null): void;
}

const FINAL: ReadonlySet<TermState> = new Set(["exited", "unauthorized", "not_found", "failed"]);
const encoder = new TextEncoder();

/** onBinary dizgesi: her karakter bir bayt (xterm sözleşmesi). */
export function binaryStringBytes(s: string): Uint8Array {
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i) & 0xff;
  return out;
}

export class TermSocket {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private stableTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  /** Her connect() bir numara alır; getInfo beklerken yenisi başlarsa eskisi vazgeçer (çift soket yarışı). */
  private gen = 0;
  private state: TermState = "connecting";
  private size: { cols: number; rows: number };

  constructor(
    private readonly id: string,
    private readonly getInfo: () => Promise<DaemonInfo | null>,
    private readonly handlers: TermHandlers,
    size: { cols: number; rows: number },
  ) {
    this.size = size;
  }

  get current(): TermState { return this.state; }

  start(): void {
    void this.connect();
  }

  /** Sekme kapanınca: soket kapanır, zamanlayıcılar silinir, bir daha bağlanmaz. */
  dispose(): void {
    this.disposed = true;
    this.clearTimers();
    const ws = this.ws;
    this.ws = null;
    ws?.close();
  }

  /** Ekranı tampondan yeniden kur: soket bırakılır, hemen yeniden bağlanılır (sunucu sıfırlama + tampon yollar). */
  reattach(): void {
    if (this.disposed || FINAL.has(this.state)) return;
    this.clearTimers();
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    void this.connect();
  }

  write(text: string): void {
    this.sendBytes(encoder.encode(text));
  }

  writeBinary(s: string): void {
    this.sendBytes(binaryStringBytes(s));
  }

  resize(cols: number, rows: number): void {
    if (cols < 1 || rows < 1) return;
    if (cols === this.size.cols && rows === this.size.rows) return;
    this.size = { cols, rows };
    this.sendText({ type: "resize", cols, rows });
  }

  private sendBytes(b: Uint8Array): void {
    if (this.ws?.readyState === WebSocket.OPEN && this.state === "online" && b.length) this.ws.send(b);
  }

  private sendText(frame: object): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(frame));
  }

  private setState(s: TermState, detail?: string): void {
    this.state = s;
    this.handlers.onState(s, detail);
  }

  private async connect(): Promise<void> {
    if (this.disposed || FINAL.has(this.state)) return;
    const gen = ++this.gen;
    const info = await this.getInfo();
    if (this.disposed || gen !== this.gen) return;
    if (!info) return this.retry();
    const ws = new WebSocket(`ws://127.0.0.1:${info.port}/ws/term/${encodeURIComponent(this.id)}`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => {
      if (this.ws !== ws) return;
      ws.send(JSON.stringify({ type: "attach", token: info.token, cols: this.size.cols, rows: this.size.rows }));
    };
    ws.onmessage = (ev) => { if (this.ws === ws) this.onMessage(ev.data); };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (this.stableTimer) clearTimeout(this.stableTimer);
      if (!this.disposed && !FINAL.has(this.state)) this.retry();
    };
  }

  private onMessage(data: unknown): void {
    if (data instanceof ArrayBuffer) {
      if (this.state !== "online" && !FINAL.has(this.state)) {
        this.setState("online");
        this.stableTimer = setTimeout(() => { this.attempt = 0; }, STABLE_MS);
      }
      this.handlers.onData(new Uint8Array(data));
      return;
    }
    let frame: { type?: string; code?: ErrorCode; message?: string; exit_code?: number | null };
    try {
      frame = JSON.parse(String(data));
    } catch {
      return;
    }
    if (frame.type === "resync") this.handlers.onReset();
    else if (frame.type === "exit") {
      this.setState("exited");
      this.handlers.onExit(frame.exit_code ?? null);
    } else if (frame.type === "error") {
      const code = frame.code;
      if (code === "unauthorized") this.setState("unauthorized", frame.message);
      else if (code === "not_found") this.setState("not_found", frame.message);
      else if (this.state === "online") return; // geçersiz tek çerçeve: oturum sürer
      else this.setState("failed", frame.message);
    }
  }

  private retry(): void {
    this.setState(this.attempt === 0 && this.state === "connecting" ? "connecting" : "offline");
    this.retryTimer = setTimeout(() => void this.connect(), jitteredDelay(this.attempt++));
  }

  private clearTimers(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.stableTimer) clearTimeout(this.stableTimer);
    this.retryTimer = this.stableTimer = null;
  }
}
