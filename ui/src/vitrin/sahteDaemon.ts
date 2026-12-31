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
// Vitrin: deneysel sohbet görünümü açık gelsin, t1'deki Claude oturumunun örnek dökümü olsun.
{
  const sn = results.snapshot as Json;
  sn.settings = { ...(sn.settings as Json), experimental_chat_view: true };
  sn.agents = (sn.agents as Json[]).map((a) => (a.terminal_id === "t1" ? { ...a, state: "your_turn", context_pct: 87 } : a));
  const cal = (sn.agents as Json[])[0];
  (sn.agents as Json[]).push({ ...cal, session_id: "s-calisan", provider: "codex", state: "running", attention: false, context_pct: 34, project_id: "projeler-beta", terminal_id: "t3", subagents: 0, updated_at: Date.now() - 40_000, started_at: Date.now() - 1_500_000 });
}
const now = Date.now();
const demo: Json[] = [
  { idx: 0, role: "user", kind: "text", ts: now - 402_000, text: "Terminal bölmelerinin ayracını sürüklenebilir yap, boyutlar hatırlansın." },
  { idx: 1, role: "assistant", kind: "text", ts: now - 396_000, text: "Önce bölme düzenini okuyorum, sonra **ayraç bileşenini** ekleyeceğim." },
  { idx: 2, role: "assistant", kind: "tool_call", ts: now - 392_000, tool_name: "TodoWrite", tool_input_json: "{\"todos\": [{\"content\": \"Bölme ayracını incele\", \"status\": \"completed\"}, {\"content\": \"Sürüklemeyi düzelt\", \"status\": \"completed\"}, {\"content\": \"Testleri çalıştır\", \"status\": \"in_progress\"}, {\"content\": \"Değişikliği özetle\", \"status\": \"pending\"}]}" },
  { idx: 3, role: "user", kind: "tool_result", ts: now - 391_000, tool_output_text: "Todos have been modified successfully." },
  { idx: 4, role: "assistant", kind: "tool_call", ts: now - 390_000, tool_name: "Read", tool_input_json: "{\"file_path\": \"ui/src/views/terminals/Terminals.tsx\"}" },
  { idx: 5, role: "user", kind: "tool_result", ts: now - 389_000, tool_output_text: "520 satır okundu" },
  { idx: 6, role: "assistant", kind: "tool_call", ts: now - 388_000, tool_name: "Grep", tool_input_json: "{\"pattern\": \"pane-divider\"}" },
  { idx: 7, role: "user", kind: "tool_result", ts: now - 387_000, tool_output_text: "ui/src/terminal/PaneDivider.tsx\nui/src/design/layout.css" },
  { idx: 8, role: "assistant", kind: "tool_call", ts: now - 380_000, tool_name: "Edit", tool_input_json: "{\"file_path\": \"ui/src/terminal/tiles.ts\", \"old_string\": \"export function moveDivider(sizes: number[], i: number, delta: number) {\\n  sizes[i] += delta;\\n  sizes[i + 1] -= delta;\\n  return sizes;\\n}\", \"new_string\": \"export function moveDivider(sizes: number[], i: number, delta: number) {\\n  const pair = sizes[i] + sizes[i + 1];\\n  const next = Math.min(pair - MIN_SHARE, Math.max(MIN_SHARE, sizes[i] + delta));\\n  return [...sizes.slice(0, i), next, pair - next, ...sizes.slice(i + 2)];\\n}\"}" },
  { idx: 9, role: "user", kind: "tool_result", ts: now - 379_000, tool_output_text: "The file has been updated." },
  { idx: 10, role: "assistant", kind: "tool_call", ts: now - 370_000, tool_name: "Bash", tool_input_json: "{\"command\": \"npx vitest run src/terminal\"}" },
  { idx: 11, role: "user", kind: "tool_result", ts: now - 361_000, tool_output_text: "Exit code 1\n × boyutlar sekme başına saklanır\n   AssertionError: expected 0.5 to be 0.62\n Tests  1 failed | 57 passed (58)" },
  { idx: 12, role: "assistant", kind: "text", ts: now - 355_000, text: "Bir test düştü: oranlar kaydediliyor ama sekme değişince eskisi okunuyor. Anahtarı sekmeye göre ayırıyorum." },
  { idx: 13, role: "assistant", kind: "tool_call", ts: now - 340_000, tool_name: "Edit", tool_input_json: "{\"file_path\": \"ui/src/terminal/PaneDivider.tsx\", \"old_string\": \"const KEY = \\\"masa.bolme\\\";\", \"new_string\": \"const keyFor = (tab: string) => `masa.bolme.${tab}`;\"}" },
  { idx: 14, role: "user", kind: "tool_result", ts: now - 339_000, tool_output_text: "The file has been updated." },
  { idx: 15, role: "assistant", kind: "tool_call", ts: now - 330_000, tool_name: "Bash", tool_input_json: "{\"command\": \"npx vitest run\"}" },
  { idx: 16, role: "user", kind: "tool_result", ts: now - 300_000, tool_output_text: "Tests  1228 passed (1228)" },
  { idx: 17, role: "assistant", kind: "text", ts: now - 290_000, text: "## Bitti\n\nAyraç artık sürüklenebiliyor:\n\n- Sürükleme başlangıç oranlarından **mutlak** hesaplanıyor.\n- Klavyeyle de çalışıyor:\n  - `←` ve `→` oranı %2 değiştirir\n  - `Home` ya da çift tıklama bölmeleri eşitler\n- Oranlar sürükleme bitince `localStorage`'a yazılıyor.\n\n| Durum | Önce | Şimdi |\n|---|---|---:|\n| En küçük bölme | sınırsız | %15 |\n| Kayıt | uygulama başına | sekme başına |\n| Test | 57 | **58** |\n\nAsıl hesap şu:\n\n```ts\nexport function moveDivider(sizes: number[], i: number, delta: number) {\n  const pair = sizes[i] + sizes[i + 1];\n  const next = Math.min(pair - MIN_SHARE, Math.max(MIN_SHARE, sizes[i] + delta));\n  return [...sizes.slice(0, i), next, pair - next, ...sizes.slice(i + 2)];\n}\n```\n\nBütün testler geçti (1228/1228)." },
];
results["sohbet.get"] = {
  session: { id: "claude:s-masa", provider: "claude", title: "Bölme ayracı", message_count: demo.length },
  messages: demo, total: demo.length, more: false,
};
results["terminal.transcript"] = { found: true, private: false, messages: demo, total: demo.length, more: false };
results["sohbet.ingest"] = { started: false, already_running: false };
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
