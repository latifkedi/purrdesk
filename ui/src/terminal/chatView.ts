// Deneysel sohbet görünümü (orca'nın terminal sohbet izdüşümünden esinli): terminalde çalışan ajanın oturum dökümü,
// Claude Desktop benzeri baloncuklar olarak gösterilir. Kaynak terminal metni değil, sohbet geçmişi arşivi
// (sohbet.get); eski terminal görünümü olduğu gibi kalır, bu yalnız üstüne açılan bir katmandır.
import { foldSearch } from "../lib/format";
import type { Agent, SlashItem, SohbetMessage } from "../lib/protocol.gen";
import { commandText, editsOf, outputText } from "./toolSteps";
import type { FileEdit } from "./toolSteps";

export const CHAT_VIEW_KEY = "experimental_chat_view";

export function chatViewEnabled(settings: Record<string, unknown>): boolean {
  return settings[CHAT_VIEW_KEY] === true;
}

const SUPPORTED = new Set(["claude", "codex"]);

/** Terminaldeki en güncel ajan (Claude ya da Codex); yoksa null. */
export function agentForTerminal(agents: readonly Agent[], terminalId: string): Agent | null {
  let best: Agent | null = null;
  for (const a of agents) {
    if (a.terminal_id !== terminalId || !SUPPORTED.has(a.provider)) continue;
    if (!best || a.updated_at > best.updated_at) best = a;
  }
  return best;
}

/** Sohbet arşivindeki oturum kimliği ("claude:<uuid>"). */
export function archiveIdFor(agent: Pick<Agent, "provider" | "session_id">): string {
  return `${agent.provider}:${agent.session_id.trim().toLowerCase()}`;
}

/** Oturumu kendi terminalinde yeniden açan komut (hesap ortamı ve klasör o kabukta zaten doğru). Kimlik UUID değilse null. */
export function resumeCommand(agent: Pick<Agent, "provider" | "session_id">): string | null {
  const sid = agent.session_id.trim();
  if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(sid)) return null;
  return agent.provider === "codex" ? `codex resume ${sid}` : agent.provider === "claude" ? `claude --resume ${sid}` : null;
}

/** edits: dosya değiştiren adımda ne değişti (fark, gösterilirken hesaplanır). ts: adımın başladığı an. */
export interface ToolCall { name: string; summary: string; output?: string; edits?: FileEdit[]; ts?: number | null }

export type ChatItem =
  | { kind: "user"; idx: number; text: string; ts?: number | null }
  | { kind: "assistant"; idx: number; text: string; ts?: number | null }
  | { kind: "tools"; idx: number; calls: ToolCall[] }
  | { kind: "note"; idx: number; note: "interrupted" };

/** Bir adımın gösterilen en uzun çıktısı (tamamı terminalde ve Sohbet Geçmişi'nde). */
const MAX_OUTPUT = 40_000;

/** Uzun mutlak yol yerine son iki parça (klasör/dosya). */
export const shortPath = (file: string): string => file.split(/[\\/]+/).filter(Boolean).slice(-2).join("/");

function planText(json: string | null | undefined): string {
  try {
    const v = JSON.parse(json ?? "") as { plan?: unknown };
    return typeof v.plan === "string" ? v.plan.trim() : "";
  } catch { return ""; }
}

/** Ajanın kullanıcıya soru sorduğu araçlar: soru terminalde beklerken ajan durumu "çalışıyor" kalabilir. */
export const ASK_TOOLS: ReadonlySet<string> = new Set(["AskUserQuestion", "ExitPlanMode", "request_user_input"]);

function toolSummary(m: SohbetMessage): string {
  if (!m.tool_input_json) return "";
  try {
    const v = JSON.parse(m.tool_input_json) as Record<string, unknown>;
    // Uzun mutlak yollar yerine son iki parça (klasör/dosya) okunur; yapılacaklar listesi sayıyla özetlenir.
    const file = v.file_path ?? v.notebook_path;
    if (typeof file === "string" && file) return shortPath(file);
    if (Array.isArray(v.todos)) {
      const done = v.todos.filter((x) => (x as { status?: string })?.status === "completed").length;
      return `${done}/${v.todos.length}`;
    }
    // Claude'un sorusu (AskUserQuestion): ham JSON yerine soru metni.
    if (Array.isArray(v.questions)) {
      const q = (v.questions as { question?: unknown }[]).flatMap((x) => (typeof x?.question === "string" ? [x.question] : []));
      if (q.length) return q.join(" · ").slice(0, 200);
    }
    if (typeof v.plan === "string") return "";
    const pick = commandText(v.command ?? v.cmd) ?? v.path ?? v.pattern ?? v.url ?? v.query ?? v.description ?? v.prompt;
    if (typeof pick === "string") return pick.split("\n")[0].slice(0, 140);
  } catch { /* ham metin */ }
  if (m.tool_input_json.trim() === "{}") return "";
  return m.tool_input_json.replace(/\s+/g, " ").slice(0, 140);
}

// eslint-disable-next-line no-control-regex
const COLORS = /\x1b\[[0-9;?]*[@-~]/g; // terminal renk kodları

/**
 * Claude Code dökümündeki kullanıcı mesajı iç işaretlerini okunur hâle getirir: "/compact" gibi komutlar
 * <command-name>/<command-args> etiketleriyle, yerel komut çıktısı <local-command-stdout> ile, hatırlatmalar
 * <system-reminder> ile, uzun yapıştırılan metin <pasted_content id="…"> ile yazılır. Komut adı ve argümanı kalır, hatırlatmalar ve boş çıktılar düşer.
 */
export function cleanUserText(text: string): string {
  let t = text.replace(COLORS, "").replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g, "");
  const name = /<command-name>([\s\S]*?)<\/command-name>/.exec(t);
  if (name) {
    const args = /<command-args>([\s\S]*?)<\/command-args>/.exec(t);
    return `${name[1].trim()}${args && args[1].trim() ? ` ${args[1].trim()}` : ""}`;
  }
  t = t.replace(/<local-command-stdout>([\s\S]*?)<\/local-command-stdout>/g, (_m, inner: string) => inner.trim());
  t = t.replace(/<command-message>[\s\S]*?<\/command-message>/g, "");
  // "!" ile çalıştırılan kabuk komutu ve çıktısı.
  t = t.replace(/<bash-input>([\s\S]*?)<\/bash-input>/g, (_m, inner: string) => `! ${inner.trim()}`);
  t = t.replace(/<bash-(stdout|stderr)>([\s\S]*?)<\/bash-\1>/g, (_m, _k, inner: string) => (inner.trim() ? `${inner.trim()}\n` : ""));
  t = t.replace(/<\/?pasted_content\s+id="[^"\n]{1,40}">\n?/g, "");
  return t.trim();
}

/** Sonuç satırının ait olduğu çağrının sırası (`{"call": 12}`); yazmıyorsa null. */
function resultOf(json: string | null | undefined): number | null {
  const m = /^\{"call": ?(\d+)\}$/.exec(json ?? "");
  return m ? Number(m[1]) : null;
}

/** `/rewind` ile geri alınan mesajları çıkarır: daemon, kaçıncı mesaja dönüldüğünü bir işaret satırıyla bildirir. */
export function withoutRewound(messages: readonly SohbetMessage[]): readonly SohbetMessage[] {
  if (!messages.some(isRewind)) return messages;
  const out: SohbetMessage[] = [];
  for (const m of messages) {
    if (!isRewind(m)) { out.push(m); continue; }
    const to = Number(m.text);
    while (out.length && out[out.length - 1].idx >= to) out.pop();
  }
  return out;
}
const isRewind = (m: SohbetMessage) => m.role === "system" && m.tool_name === "rewind";

/** Arşiv mesajlarını baloncuklara çevirir: art arda araç çağrıları tek bir katlanır satırda toplanır, düşünme gizli. */
export function toChatItems(messages: readonly SohbetMessage[]): ChatItem[] {
  const out: ChatItem[] = [];
  const calls = new Map<number, ToolCall>();
  let open: ToolCall[] = []; // bu turda sonucu gelmemiş çağrılar
  for (const m of withoutRewound(messages)) {
    if (m.kind === "thinking") continue;
    if (m.kind === "tool_call" || m.kind === "tool_result") {
      const last = out[out.length - 1];
      const group = last && last.kind === "tools" ? last : null;
      if (m.kind === "tool_call") {
        const name = m.tool_name || "tool";
        const edits = editsOf(name, m.tool_input_json);
        const call: ToolCall = { name, summary: edits ? edits.map((e) => shortPath(e.path)).join(", ") : toolSummary(m) };
        if (edits) call.edits = edits;
        if (m.ts) call.ts = m.ts;
        // Onaya sunulan plan (ExitPlanMode) araç girdisinde durur: okunacak metin olduğu için mesaj gibi gösterilir.
        const plan = name === "ExitPlanMode" ? planText(m.tool_input_json) : "";
        if (plan) out.push({ kind: "assistant", idx: m.idx, text: plan, ts: m.ts });
        if (group && !plan) group.calls.push(call); else out.push({ kind: "tools", idx: m.idx, calls: [call] });
        calls.set(m.idx, call);
        open.push(call);
      } else {
        // Paralel çağrıların sonuçları başka sırayla, araya giren bir mesajdan sonra da gelebilir: arşiv hangi çağrının
        // olduğunu yazar. Yazmıyorsa (eski kayıt) sonuç, bu turda çıktısı gelmemiş ilk çağrınındır.
        const at = resultOf(m.tool_input_json);
        const c = at === null ? open[0] : calls.get(at);
        open = open.filter((x) => x !== c);
        if (c) c.output = outputText(m.tool_output_text || "").slice(0, MAX_OUTPUT);
      }
      continue;
    }
    const raw = (m.text || "").trim();
    // Claude Code kesilen turu kullanıcı mesajı gibi yazar; baloncuk değil, küçük bir not olarak gösterilir.
    if (m.role === "user" && /^\[Request interrupted by user[^\]]*\]$/.test(raw)) {
      out.push({ kind: "note", idx: m.idx, note: "interrupted" });
      continue;
    }
    const text = m.role === "user" ? cleanUserText(raw) : raw;
    if (!text) continue;
    // Claude Code'un kendi yanıtladığı komutun ("/context", "!komut") çıktısı istem değildir: yanıt yerinde, olduğu gibi durur.
    if (m.role === "user" && /^<(?:local-command-stdout|bash-stdout|bash-stderr)>/.test(raw)) {
      const fence = text.includes("```") ? "~~~~" : "```";
      out.push({ kind: "assistant", idx: m.idx, text: text.includes("\n") ? `${fence}\n${text}\n${fence}` : text, ts: m.ts });
      continue;
    }
    if (m.role === "user") open = [];
    out.push({ kind: m.role === "user" ? "user" : "assistant", idx: m.idx, text, ts: m.ts });
  }
  return out;
}

/** Yeni listede değişmeyen öğelerin yerine eski nesneler konur: her yoklamada bütün konuşma yeniden çizilmesin. */
export function keepItems(prev: readonly ChatItem[], next: ChatItem[]): ChatItem[] {
  if (!prev.length) return next;
  const old = new Map(prev.map((it) => [`${it.kind}${it.idx}`, it]));
  let same = prev.length === next.length;
  const out = next.map((it, i) => {
    const o = old.get(`${it.kind}${it.idx}`);
    const equal = o !== undefined && (
      o.kind === "tools" && it.kind === "tools"
        ? o.calls.length === it.calls.length && o.calls.every((c, n) => c.output === it.calls[n].output && c.name === it.calls[n].name && c.summary === it.calls[n].summary)
        : o.kind === "note" || ((o.kind === "user" || o.kind === "assistant") && (it.kind === "user" || it.kind === "assistant") && o.text === it.text));
    const kept = equal ? o : it;
    if (kept !== prev[i]) same = false;
    return kept;
  });
  return same ? (prev as ChatItem[]) : out;
}

const TRIM_OVER = 1500;
const TRIM_TO = 800;
/** Saatlerce açık kalan oturumda eski satırlar sayfadan düşer (0: gerek yok); düğmeyle arşivden geri gelir. Kesim bir istemin
 *  başına denk gelir ki adım grupları bölünmesin. */
export function trimCount(messages: readonly SohbetMessage[]): number {
  if (messages.length <= TRIM_OVER) return 0;
  const from = messages.length - TRIM_TO;
  for (let i = from; i > 0; i--) if (messages[i].role === "user" && messages[i].kind === "text") return i;
  return from;
}

/** Terminale dönüp gelince konuşma yeniden yüklenmesin: son açılan oturumların yüklü dökümü ve okunan yeri (bellekte). */
export interface KeptChat { messages: SohbetMessage[]; first: number; next: number; scroll: number | null; items: ChatItem[] }
const kept = new Map<string, KeptChat>();
const KEPT_MAX = 6;
export const readKept = (sid: string): KeptChat | null => kept.get(sid) ?? null;
export function saveKept(sid: string, v: KeptChat | null): void {
  kept.delete(sid);
  if (!v) return;
  kept.set(sid, v);
  if (kept.size > KEPT_MAX) kept.delete(kept.keys().next().value!);
}

/** Terminale yazılan ama dökümde henüz görünmeyen istem. after: gönderildiği andaki son satırın sırası. */
export interface SentPrompt { text: string; sid: string | null; after: number; at: number }
/** Karşılığı hiç gelmezse (ajan istemi başka biçimde yazdıysa) bekleyen balon bu süre sonunda kalkar. */
export const SENT_TTL_MS = 90_000;
/** Dökümde karşılığı gelen (ya da çoktan gelmiş olması gereken) istemi listeden düşürür: aynı istem iki kez görünmesin. */
export function stillWaiting(sent: readonly SentPrompt[], items: readonly ChatItem[]): SentPrompt[] {
  const users = items.filter((it) => it.kind === "user");
  let from = -1;
  return sent.filter((p) => {
    // Her istem ayrı bir kullanıcı satırıyla eşleşir: aynı metin iki kez gönderildiyse ikisi de sayılır.
    const hit = users.find((u) => u.idx > Math.max(p.after, from));
    if (hit) { from = hit.idx; return false; }
    return true;
  });
}

/** Yeni sayfayı eskiyle birleştirir (idx'e göre tekil, sıralı). */
export function mergeByIdx(prev: readonly SohbetMessage[], next: readonly SohbetMessage[]): SohbetMessage[] {
  const map = new Map<number, SohbetMessage>();
  for (const m of prev) map.set(m.idx, m);
  for (const m of next) map.set(m.idx, m);
  return [...map.values()].sort((a, b) => a.idx - b.idx);
}

export interface ChatPage { messages: SohbetMessage[]; total: number }

/** [from, to) aralığını getirir. Yanıt satır sınırından ya da 4 MB bütçesinden dolayı kısa gelebilir; eksik kalmasın
 *  diye gelen kadar ilerlenir. `to` verilmezse arşivin sonuna kadar. */
async function fetchRange(get: (offset: number, limit: number) => Promise<ChatPage>, from: number, to: number | null, page: number) {
  const messages: SohbetMessage[] = [];
  let at = from;
  for (;;) {
    const d = await get(at, to === null ? page : Math.min(page, to - at));
    messages.push(...d.messages);
    at += d.messages.length;
    if (d.messages.length === 0 || at >= (to ?? d.total)) return { messages, next: at };
  }
}

/** Daha eski sayfa: [from, to). */
export async function fetchOlder(get: (offset: number, limit: number) => Promise<ChatPage>, from: number, to: number, page = 200): Promise<SohbetMessage[]> {
  return (await fetchRange(get, from, to, page)).messages;
}

/** Yeni mesajları getirir. `next` 0 ise (ilk açılış) son sayfadan başlar; arşiv kısaldıysa (oturum baştan yazıldı)
 *  ilk açılış gibi davranır. `first` null değilse liste baştan kurulur ve yüklü ilk satırın sırasıdır. */
export async function fetchNew(get: (offset: number, limit: number) => Promise<ChatPage>, next: number, page = 200): Promise<{ messages: SohbetMessage[]; first: number | null; next: number }> {
  const head = await get(next, page);
  if (next > 0 && head.total >= next) {
    const at = next + head.messages.length;
    if (head.messages.length === 0 || at >= head.total) return { messages: head.messages, first: null, next: at };
    const rest = await fetchRange(get, at, null, page);
    return { messages: [...head.messages, ...rest.messages], first: null, next: rest.next };
  }
  const first = Math.max(0, head.total - page);
  const all = await fetchRange(get, first, null, page);
  return { messages: all.messages, first, next: all.next };
}

/** Sohbet listesinde yumuşak kaydırma hareketi azalt ayarına uyar; azaltılmışsa anında kaydırır. */
export function reducedScrollBehavior(reduced: boolean): ScrollBehavior {
  return reduced ? "auto" : "smooth";
}

/** Ajan durumuna göre gönderme izni: izin isteğinde ve çalışırken metin terminale yazılmaz. */
export function composerState(agent: Pick<Agent, "state"> | null): "ready" | "busy" | "permission" | "ended" | "none" {
  if (!agent) return "none";
  // Oturum bittiyse terminal kabuğa dönmüş olabilir: yazılan metin komut olarak çalışmasın.
  if (agent.state === "ended" || agent.state === "interrupted") return "ended";
  if (agent.state === "permission") return "permission";
  if (agent.state === "running" || agent.state === "tool" || agent.state === "starting") return "busy";
  return "ready";
}

/** Kullanıcı turu kesince Claude Code hiçbir olay bildirmez, ajan durumu "çalışıyor"da kalır. Dökümün son satırı kesilme
 *  notuysa tur bitmiştir: "çalışıyor" göstergesi ve Durdur düğmesi takılı kalmasın. */
export function stateAfterInterrupt(state: ReturnType<typeof composerState>, items: readonly ChatItem[]): ReturnType<typeof composerState> {
  return state === "busy" && items[items.length - 1]?.kind === "note" ? "ready" : state;
}

/** Sohbet görünümünde terminale geçip dönünce yarım istem kaybolmasın: terminal başına taslak (oturum belleğinde). */
const drafts = new Map<string, string>();
export function readDraft(terminalId: string): string {
  return drafts.get(terminalId) ?? "";
}
export function saveDraft(terminalId: string, text: string): void {
  if (text) drafts.set(terminalId, text);
  else drafts.delete(terminalId);
}

/** Kutudaki metinden az önce gönderilen kısmı düşer; ardından yazılan yeni metin kalır. */
export function withoutSent(draft: string, sent: string): string {
  return draft.startsWith(sent) ? draft.slice(sent.length).trimStart() : draft;
}

export interface SlashCommand { cmd: string; tr: string; en: string; args?: string }

// Yalnız oturumu bitirmeyen, ajanın kendi TUI'sinde açılan yaygın komutlar (/exit, /quit bilerek yok).
const CLAUDE_SLASH: readonly SlashCommand[] = [
  { cmd: "/compact", tr: "Bağlamı sıkıştır", en: "Compact the context" },
  { cmd: "/clear", tr: "Konuşmayı temizle", en: "Clear the conversation" },
  { cmd: "/context", tr: "Bağlam kullanımını göster", en: "Show context usage" },
  { cmd: "/cost", tr: "Oturum maliyeti", en: "Session cost" },
  { cmd: "/model", tr: "Modeli değiştir", en: "Change the model" },
  { cmd: "/review", tr: "Kod incelemesi iste", en: "Ask for a code review" },
  { cmd: "/memory", tr: "Hafıza dosyalarını düzenle", en: "Edit memory files" },
  { cmd: "/init", tr: "CLAUDE.md oluştur", en: "Create CLAUDE.md" },
  { cmd: "/status", tr: "Durum ve hesap", en: "Status and account" },
  { cmd: "/help", tr: "Yardım", en: "Help" },
];
const CODEX_SLASH: readonly SlashCommand[] = [
  { cmd: "/compact", tr: "Bağlamı sıkıştır", en: "Compact the context" },
  { cmd: "/new", tr: "Yeni konuşma", en: "New conversation" },
  { cmd: "/model", tr: "Modeli değiştir", en: "Change the model" },
  { cmd: "/approvals", tr: "Onay kipi", en: "Approval mode" },
  { cmd: "/review", tr: "Kod incelemesi iste", en: "Ask for a code review" },
  { cmd: "/diff", tr: "Değişiklikleri göster", en: "Show the diff" },
  { cmd: "/status", tr: "Durum ve hesap", en: "Status and account" },
  { cmd: "/init", tr: "AGENTS.md oluştur", en: "Create AGENTS.md" },
];

const SLASH_MAX = 60; // liste kayar

/** "/" ile başlayan, boşluksuz taslakta komut önerileri. Kullanıcının kendi komutları (`own`) önce gelir ve adın ortasından da
 *  bulunur; aynı adlı yerleşik komutun yerini alır. Başka durumda boş liste. */
export function slashSuggestions(provider: string | null | undefined, draft: string, own: readonly SlashItem[] = []): SlashCommand[] {
  if (!/^\/[\p{L}\p{N}_:.-]*$/u.test(draft)) return [];
  const list = (provider ?? "claude").toLowerCase().startsWith("codex") ? CODEX_SLASH : CLAUDE_SLASH;
  const q = draft.toLowerCase();
  const names = new Set(own.map((c) => c.cmd.toLowerCase()));
  const mine = own.filter((c) => c.cmd.toLowerCase() !== q && c.cmd.toLowerCase().includes(q.slice(1)))
    .sort((a, b) => Number(b.cmd.toLowerCase().startsWith(q)) - Number(a.cmd.toLowerCase().startsWith(q)))
    .map((c): SlashCommand => ({ cmd: c.cmd, tr: c.description ?? "", en: c.description ?? "", args: c.args ?? "" }));
  const builtin = list.filter((c) => c.cmd.startsWith(q) && c.cmd !== q && !names.has(c.cmd));
  // Yalnız "/" yazılıyken yerleşikler de görünsün: çok sayıda skill listeyi doldurup onları gizlemesin.
  return (q === "/" ? [...builtin, ...mine] : [...mine, ...builtin]).slice(0, SLASH_MAX);
}

/** Taslak bilinen bir komutun tam adı mı? Öyleyse Enter öneriyi seçmez, yazılanı gönderir ("/review" yerine "/pr-review" gitmesin). */
export function isSlashCommand(provider: string | null | undefined, draft: string, own: readonly SlashItem[] = []): boolean {
  const list: readonly { cmd: string }[] = (provider ?? "claude").toLowerCase().startsWith("codex") ? CODEX_SLASH : CLAUDE_SLASH;
  const q = draft.trim().toLowerCase();
  return list.some((c) => c.cmd === q) || own.some((c) => c.cmd.toLowerCase() === q);
}

/** Gönderilen istemler (terminal başına, en çok 50, oturum belleğinde): boş kutuda ↑/↓ ile geri çağrılır. */
const sentHistory = new Map<string, string[]>();
export function rememberPrompt(terminalId: string, text: string): void {
  const v = text.trim();
  if (!v) return;
  const list = (sentHistory.get(terminalId) ?? []).filter((x) => x !== v);
  list.push(v);
  sentHistory.set(terminalId, list.slice(-50));
}
/** pos: -1 = taslak (geçmişte değil). dir -1 = daha eski, +1 = daha yeni. Yeni konum ve metni döner; hareket yoksa null. */
export function stepPromptHistory(terminalId: string, pos: number, dir: -1 | 1): { pos: number; text: string } | null {
  const list = sentHistory.get(terminalId) ?? [];
  if (list.length === 0) return null;
  const cur = pos < 0 ? list.length : pos;
  const next = cur + dir;
  if (next < 0) return null;
  if (next >= list.length) return pos < 0 ? null : { pos: -1, text: "" };
  return { pos: next, text: list[next] };
}

/** Sohbet görünümünde açık bölmeler (uygulama açıkken). Terminaller sayfası açılışta buradan okur; başka yerden
 *  (ör. "Senden bekleyenler") bir bölmeyi sohbette açmak için de kullanılır. */
export const openChatPanes = new Set<string>();

/** Açık sohbet kutularına metin ekleyen işlevler (terminal kimliği → ekle). */
export const chatInserters = new Map<string, (text: string) => void>();

const chatListeners = new Set<() => void>();
/** Açık sohbet bölmeleri sayfa dışından değişince haber verir (`carryChat`). */
export function onChatPanesChange(cb: () => void): () => void {
  chatListeners.add(cb);
  return () => { chatListeners.delete(cb); };
}
/** Bitmiş terminalin yerine yenisi açılınca yarım istem, istem geçmişi ve sohbet görünümü yeni terminale geçer. */
export function carryChat(from: string, to: string): void {
  const draft = readDraft(from);
  if (draft && !readDraft(to)) saveDraft(to, draft);
  const sent = sentHistory.get(from);
  if (sent && !sentHistory.has(to)) sentHistory.set(to, sent);
  if (openChatPanes.has(from)) { openChatPanes.add(to); chatListeners.forEach((cb) => cb()); }
}

/** Terminal kapandığında o terminale ait oturum içi sohbet verilerini bellekten düşürür. */
export function forgetTerminal(terminalId: string): void {
  drafts.delete(terminalId);
  sentHistory.delete(terminalId);
  openChatPanes.delete(terminalId);
}

export interface AgentTodo { text: string; status: "pending" | "in_progress" | "completed" }

/** Ajanın son yapılacaklar listesi (Claude TodoWrite, Codex update_plan); yoksa null. Yalnız dökümden okunur. */
export function latestTodos(all: readonly SohbetMessage[]): AgentTodo[] | null {
  const messages = withoutRewound(all);
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.kind !== "tool_call" || !m.tool_input_json) continue;
    if (m.tool_name !== "TodoWrite" && m.tool_name !== "update_plan") continue;
    try {
      const v = JSON.parse(m.tool_input_json) as { todos?: unknown; plan?: unknown };
      const raw = Array.isArray(v.todos) ? v.todos : Array.isArray(v.plan) ? v.plan : null;
      if (!raw) continue;
      const out: AgentTodo[] = [];
      for (const x of raw as Record<string, unknown>[]) {
        const text = typeof x.content === "string" ? x.content : typeof x.step === "string" ? x.step : "";
        const st = x.status === "completed" || x.status === "in_progress" ? x.status : "pending";
        if (text.trim()) out.push({ text: text.trim().slice(0, 200), status: st });
      }
      return out.length ? out : null;
    } catch {
      continue;
    }
  }
  return null;
}

/** Sohbet içi arama: metin, araç adı, özeti ve çıktısında büyük/küçük harf ve ı/i farkı gözetmeden eşleşir. */
export function chatItemMatches(item: ChatItem, query: string): boolean {
  const q = foldSearch(query.trim());
  if (!q) return true;
  if (item.kind === "note") return false;
  if (item.kind === "tools") return item.calls.some((c) => foldSearch(`${c.name} ${c.summary} ${c.output ?? ""}`).includes(q));
  return foldSearch(item.text).includes(q);
}

/** Yüklü dökümü Markdown olarak verir (kopyalayıp nota ya da hataya yapıştırmak için). Araç adımları tek satır özetlenir. */
export function chatToMarkdown(items: readonly ChatItem[], agentName: string, you: string): string {
  const out: string[] = [];
  for (const it of items) {
    if (it.kind === "user") out.push(`**${you}:**\n\n${it.text}`);
    else if (it.kind === "assistant") out.push(`**${agentName}:**\n\n${it.text}`);
    else if (it.kind === "tools") out.push(it.calls.map((c) => `- \`${c.name}\`${c.summary ? ` ${c.summary}` : ""}`).join("\n"));
  }
  return out.join("\n\n") + (out.length ? "\n" : "");
}
