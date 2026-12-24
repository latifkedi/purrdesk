// Kontrol soketi istemcisi (plan §4.3-4.4): hello, artan beklemeli yeniden bağlanma, istek/yanıt, olay akışı.
import { PROTOCOL_VERSION } from "./protocol.gen";
import type { Commands, ErrorCode, Events, HelloResult, Snapshot } from "./protocol.gen";
import { controlErrorText } from "../metin/daemon";
import { t as L } from "./dil";

export type ConnState = "connecting" | "online" | "offline" | "mismatch" | "unauthorized";
export interface DaemonInfo { port: number; token: string }

export const BACKOFF_FIRST_MS = 500;
export const BACKOFF_MAX_MS = 5000;
const REQUEST_TIMEOUT_MS = 10_000;
/** Büyük dosya okuyan, çok terminal açan ya da dış süreci bekleyen işler: 10 saniyede "Yanıt gelmedi" demek yanlış olur,
 *  iş arkada sürer ve kullanıcı ikinci kez başlatır. */
const LONG_REQUEST_MS = 120_000;
const LONG_COMMANDS: ReadonlySet<string> = new Set<keyof Commands>([
  "icerial.preview", "icerial.commit", "sohbet.export", "diag.export", "restore.run", "quota.local", "session.summarize",
  "setup.scan_code_projects", "setup.wizard_submit", "mcp.external.tools", "kasa.import",
]);

/** 0,5 sn'den başlayıp ikiye katlanan, 5 sn'de duran bekleme. */
export function backoffDelay(attempt: number): number {
  return Math.min(BACKOFF_MAX_MS, BACKOFF_FIRST_MS * 2 ** Math.max(0, attempt));
}

/** Bağlantı bu kadar ayakta kalırsa bekleme sayacı sıfırlanır (hello'dan hemen sonra kopan daemon sönümlenir). */
export const STABLE_MS = 10_000;

/** Titreşimli bekleme: [taban/2, taban] arası; aynı anda kopan soketler aynı anda saldırmaz. */
export function jitteredDelay(attempt: number, rand: () => number = Math.random): number {
  const base = backoffDelay(attempt);
  return Math.round(base / 2 + rand() * (base / 2));
}

/** Snapshot'ın arayüzün dizi/nesne varsayımlarını karşıladığı denetlenir (bozuk yük pencereyi boşaltmasın). */
export function isSnapshot(x: unknown): x is Snapshot {
  const o = x as Record<string, unknown> | null;
  return !!o && typeof o === "object" && ["projects", "terminals", "agents", "tasks", "attention"].every((k) => Array.isArray(o[k]))
    && typeof o.settings === "object" && o.settings !== null && !Array.isArray(o.settings);
}

export class ControlError extends Error {
  readonly code: ErrorCode | "timeout" | "closed";
  readonly messageCode: string | null;
  readonly messageParams: Record<string, string> | null;
  constructor(code: ControlError["code"], message: string, messageCode: string | null = null, messageParams: Record<string, string> | null = null) {
    super(message);
    this.code = code;
    this.messageCode = messageCode;
    this.messageParams = messageParams;
  }
}

export interface ClientHandlers {
  onState(state: ConnState, detail?: string): void;
  onSnapshot(snapshot: Snapshot): void;
  onEvent<K extends keyof Events>(name: K, data: Events[K]): void;
  /** Ayarlar > Sürüm: daemon ve protokol sürümü (hello yanıtı). */
  onHello?(result: HelloResult): void;
  /** Paket C: medya HTTP uçları için bağlanılan yerel daemon portu. */
  onPort?(port: number): void;
}

interface Pending {
  resolve(data: unknown): void;
  reject(err: ControlError): void;
  timer: ReturnType<typeof setTimeout>;
}

export class ControlClient {
  private ws: WebSocket | null = null;
  private pending = new Map<string, Pending>();
  private attempt = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private stableTimer: ReturnType<typeof setTimeout> | null = null;
  private nextId = 1;
  private stopped = true;
  private epoch = 0;
  private unauthorized = false;

  constructor(
    private readonly getInfo: () => Promise<DaemonInfo | null>,
    private readonly handlers: ClientHandlers,
  ) {}

  start(): void {
    this.stopped = false;
    void this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.epoch++;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.detach();
  }

  /** Eski soketi bırakır: onclose artık yeniden bağlanma başlatmaz, bekleyen istekler düşer. */
  private detach(): void {
    const old = this.ws;
    this.ws = null;
    this.clearStable();
    this.failPending();
    old?.close();
  }

  /** Elle yeniden dene: bekleme süresini atlar ve sayacı sıfırlar. */
  retryNow(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.epoch++;
    this.detach();
    this.attempt = 0;
    this.stopped = false;
    this.unauthorized = false;
    void this.connect();
  }

  request<C extends keyof Commands>(cmd: C, params: Commands[C]["params"]): Promise<Commands[C]["result"]> {
    return this.send(cmd, params) as Promise<Commands[C]["result"]>;
  }

  private send(cmd: string, data: unknown): Promise<unknown> {
    const ws = this.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new ControlError("closed", L("Bağlantı yok", "Not connected")));
    }
    const id = String(this.nextId++);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new ControlError("timeout", L("Yanıt gelmedi", "No response")));
      }, LONG_COMMANDS.has(cmd) ? LONG_REQUEST_MS : REQUEST_TIMEOUT_MS);
      this.pending.set(id, { resolve, reject, timer });
      ws.send(JSON.stringify({ v: PROTOCOL_VERSION, id, cmd, data }));
    });
  }

  private async connect(): Promise<void> {
    const epoch = this.epoch;
    if (!this.unauthorized) this.handlers.onState(this.attempt === 0 ? "connecting" : "offline");
    const info = await this.getInfo();
    if (this.stopped || epoch !== this.epoch) return;
    if (!info) return this.scheduleRetry();
    this.handlers.onPort?.(info.port);
    const ws = new WebSocket(`ws://127.0.0.1:${info.port}/ws/control`);
    this.ws = ws;
    ws.onopen = () => void this.handshake(info.token);
    ws.onmessage = (ev) => { if (this.ws === ws) this.onMessage(ev.data); };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.clearStable();
      this.failPending();
      if (!this.stopped) this.scheduleRetry();
    };
  }

  private async handshake(token: string): Promise<void> {
    try {
      const hello = (await this.send("hello", { token, protocol_version: PROTOCOL_VERSION })) as HelloResult;
      this.handlers.onHello?.(hello);
      // Sayaç hemen değil, bağlantı STABLE_MS ayakta kalınca sıfırlanır: hemen kopan daemon sönümlenir.
      this.clearStable();
      this.stableTimer = setTimeout(() => { this.attempt = 0; }, STABLE_MS);
      this.unauthorized = false;
      // Olay geri oynatma yok: her bağlanışta yeni snapshot (plan §4.4).
      const snap = (await this.request("snapshot", {})) as Snapshot;
      if (!isSnapshot(snap)) throw new ControlError("internal", "Bozuk snapshot");
      this.handlers.onState("online");
      this.handlers.onSnapshot(snap);
    } catch (err) {
      const e = err as ControlError;
      if (e.code === "version_mismatch") {
        this.stopped = true;
        this.handlers.onState("mismatch", e.message);
      } else if (e.code === "unauthorized") {
        this.unauthorized = true;
        this.handlers.onState("unauthorized", e.message);
      }
      // Diğer hatalarda ws.onclose yeniden bağlanmayı yürütür.
      this.ws?.close();
    }
  }

  private onMessage(raw: unknown): void {
    let msg: Record<string, unknown>;
    try {
      msg = JSON.parse(String(raw));
    } catch {
      return;
    }
    if (typeof msg !== "object" || msg === null) return;
    if (typeof msg.event === "string") {
      try {
        this.handlers.onEvent(msg.event as keyof Events, msg.data as never);
      } catch {
        // Beklenmeyen biçimli olay tek başına atlanır; arayüz düşmez.
      }
      return;
    }
    const p = typeof msg.id === "string" ? this.pending.get(msg.id) : undefined;
    if (!p) return;
    clearTimeout(p.timer);
    this.pending.delete(msg.id as string);
    if (msg.ok === true) p.resolve(msg.data);
    else {
      const err = (msg.error ?? {}) as { code?: ErrorCode; message?: string; message_code?: string; message_params?: Record<string, string> };
      const code = typeof err.message_code === "string" ? err.message_code : null;
      const params = err.message_params && typeof err.message_params === "object" ? err.message_params : null;
      p.reject(new ControlError(
        err.code ?? "internal", controlErrorText(code, params, err.message ?? L("Bilinmeyen hata", "Unknown error")), code, params,
      ));
    }
  }

  private failPending(): void {
    for (const p of this.pending.values()) {
      clearTimeout(p.timer);
      p.reject(new ControlError("closed", L("Bağlantı koptu", "Connection lost")));
    }
    this.pending.clear();
  }

  private scheduleRetry(): void {
    if (!this.unauthorized) this.handlers.onState("offline");
    this.retryTimer = setTimeout(() => void this.connect(), jitteredDelay(this.attempt++));
  }

  private clearStable(): void {
    if (this.stableTimer) clearTimeout(this.stableTimer);
    this.stableTimer = null;
  }
}
