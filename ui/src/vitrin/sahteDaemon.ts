// Vitrin: gerçek daemon olmadan arayüzü göstermek için tarayıcı içi sahte daemon (tools/mock_daemon.py'nin JS karşılığı).
// Yalnız vitrin.html girişinde yüklenir; uygulama paketine girmez. Ağ yok: veriler protocol/fixtures/valid'den.
import termOutput from "../../../protocol/fixtures/term_output.txt?raw";

type Json = Record<string, unknown>;
const fixtures = import.meta.glob("../../../protocol/fixtures/valid/response.*.json", { eager: true, import: "default" }) as Record<string, Json>;
const results: Record<string, unknown> = {};
for (const [path, body] of Object.entries(fixtures)) {
  const cmd = path.split("/").pop()!.replace(/^response\./, "").replace(/\.json$/, "");
  results[cmd] = (body as { data?: unknown }).data;
}
results.hello = { protocol_version: 1, daemon_version: "vitrin" };

const FIXTURE_DAY = Date.UTC(2026, 10, 12);
const shift = (p: Json): Json => {
  const days = Math.floor((Date.now() - FIXTURE_DAY) / 86_400_000);
  if (days <= 0 || typeof p.updated !== "string") return p;
  const d = new Date(`${p.updated}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return p;
  d.setUTCDate(d.getUTCDate() + days);
  return { ...p, updated: d.toISOString().slice(0, 10) };
};
const snap = results.snapshot as Json;
results.snapshot = {
  ...snap,
  settings: { ...((snap.settings as Json) ?? {}), setup_dismissed: true, ilk_acilis_goruldu: true, tur_goruldu: true, tanisma_davet_goruldu: true },
  projects: (snap.projects as Json[]).map(shift),
};
const projectIds = new Set(((results.snapshot as Json).projects as Json[]).map((p) => p.id));

class SahteSoket extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSING = 2;
  readonly CLOSED = 3;
  readyState = 0;
  binaryType: BinaryType = "blob";
  readonly url: string;
  protocol = "";
  extensions = "";
  bufferedAmount = 0;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  private readonly term: boolean;

  constructor(url: string | URL) {
    super();
    this.url = String(url);
    this.term = this.url.includes("/ws/term/");
    setTimeout(() => {
      this.readyState = 1;
      const ev = new Event("open");
      this.onopen?.(ev);
      this.dispatchEvent(ev);
    }, 30);
  }

  private emit(data: unknown): void {
    if (this.readyState !== 1) return;
    const ev = new MessageEvent("message", { data });
    this.onmessage?.(ev);
    this.dispatchEvent(ev);
  }

  send(raw: string | ArrayBufferLike | Blob | ArrayBufferView): void {
    if (this.term) {
      if (typeof raw !== "string") return;
      const frame = JSON.parse(raw) as { type?: string };
      if (frame.type === "attach") {
        const bytes = new TextEncoder().encode(`\x1bc${termOutput.replace(/\r?\n/g, "\r\n")}`);
        setTimeout(() => this.emit(bytes.buffer), 20);
      }
      return;
    }
    if (typeof raw !== "string") return;
    const req = JSON.parse(raw) as { id: string; cmd: string; data?: Json };
    const reply = (body: Json) => setTimeout(() => this.emit(JSON.stringify(body)), 10);
    if (req.cmd === "project.get" && !projectIds.has(req.data?.project_id)) {
      reply({ v: 1, id: req.id, ok: false, error: { code: "not_found", message: "proje yok" } });
      return;
    }
    if (!(req.cmd in results)) {
      reply({ v: 1, id: req.id, ok: false, error: { code: "bad_request", message: "vitrinde yok" } });
      return;
    }
    reply({ v: 1, id: req.id, ok: true, data: results[req.cmd] });
  }

  close(): void {
    if (this.readyState === 3) return;
    this.readyState = 3;
    const ev = new CloseEvent("close", { code: 1000 });
    this.onclose?.(ev);
    this.dispatchEvent(ev);
  }
}

export function sahteDaemonKur(): void {
  (window as unknown as { WebSocket: unknown }).WebSocket = SahteSoket;
  const q = new URLSearchParams(window.location.search);
  if (!q.get("port")) {
    q.set("port", "1");
    q.set("token", "vitrin");
    window.history.replaceState(null, "", `${window.location.pathname}?${q.toString()}${window.location.hash}`);
  }
  for (const [k, v] of [["masa.ilk_acilis_goruldu", "1"], ["masa.tur_goruldu", "1"], ["masa.tanisma_durum", "reddedildi"]]) {
    try { window.localStorage.setItem(k, v); } catch { /* özel kip */ }
  }
}
