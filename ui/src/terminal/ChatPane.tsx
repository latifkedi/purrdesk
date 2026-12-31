// Deneysel sohbet görünümü: terminalin üstüne açılan katman. Terminal (xterm) altta canlı kalır; bu katman yalnız
// ajanın oturum dökümünü baloncuk olarak gösterir ve yazılan istemi terminale gönderir. İzin isteği terminal ekranından
// okunur ve yanıt orada, seçenek işaretlendiği görülerek verilir (ChatPermission); okunamıyorsa terminalde yanıtlanır.
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ArrowDown, ArrowUp, Check, ClipboardCopy, Copy, CornerDownLeft, MessageSquareText, Search, Square, SquareTerminal, X } from "lucide-react";
import { client } from "../app/connection";
import { Icon } from "../components/ui";
import { RichText } from "../components/RichText";
import { useStore } from "../lib/store";
import { t, uiLocale } from "../lib/dil";
import { foldSearch } from "../lib/format";
import { formatClock } from "../lib/sohbet";
import type { SlashItem, SohbetMessage } from "../lib/protocol.gen";
import { agentForTerminal, ASK_TOOLS, archiveIdFor, chatInserters, chatItemMatches, chatToMarkdown, composerState, fetchNew, fetchOlder, isSlashCommand, keepItems, latestTodos, mergeByIdx, readDraft, readKept, reducedScrollBehavior, rememberPrompt, resumeCommand, saveDraft, saveKept, SENT_TTL_MS, slashSuggestions, stateAfterInterrupt, stepPromptHistory, stillWaiting, toChatItems, withoutSent, trimCount } from "./chatView";
import type { SlashCommand } from "./chatView";
import type { ChatItem, SentPrompt, ToolCall } from "./chatView";
import { ChatPermission } from "./ChatPermission";
import { Tools } from "./ChatSteps";
import { commandText, stepName } from "./toolSteps";
import { hasOnlyImage, interruptTerminal, pasteImageToTerminal, screenAsks, sendPromptToTerminal } from "./termPool";
import { enqueuePrompt, holdQueue, noteDirectSend, QUEUE_LIMIT } from "./promptQueue";
import { hasUnsentInput } from "./terminalInput";
import { sendProblem } from "./agentSend";
import { EndedActions } from "./EndedActions";
import { PromptQueueList } from "./PromptQueueList";
import { copyText } from "../lib/buildInfo";
import { comboHint } from "../lib/shortcuts";
import { ContextBadge } from "../components/ContextBadge";
import { contextLevel } from "../lib/p27";
import { formatToolName } from "../lib/agents";
import { profileTool } from "../lib/accounts";

const PAGE = 200;
const POLL_MS = 2500;
/** Ajan çalışırken: yalnız bu oturumun dosyasına eklenen satırlar okunduğu için sık sorulabilir. */
const POLL_BUSY_MS = 700;
/** Biten oturumun terminalinde yeni açılan ajan, süreç yoklaması yenilenecek kadar beklenir: eski süreç yeni sanılmasın. */
const RELAUNCH_MS = 8000;
const START_MS = 15_000;

/** Oturumun dökümü, ajanın kendi dosyasından. Dosya henüz açılmadıysa (ilk istem yazılmadı) boş konuşmadır. */
const readTranscript = (id: string, sid: string, session: string | null) => async (offset: number, limit: number) => {
  const d = await client.request("sohbet.canli", { id, provider: sid.startsWith("codex:") ? "codex" : "claude", session_id: session ?? "", offset, limit });
  if (d.private) throw Object.assign(new Error("private"), { code: "private" });
  return d;
};

/** Bekleyen adımın girdisinin tamamı: komut olduğu gibi, öteki araçlarda okunur JSON. */
function fullInput(messages: readonly SohbetMessage[], call: ToolCall | undefined): string {
  if (!call) return "";
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.kind !== "tool_call" || (m.tool_name || "tool") !== call.name || !m.tool_input_json || (m.ts ?? null) !== (call.ts ?? null)) continue;
    try {
      const v = JSON.parse(m.tool_input_json) as Record<string, unknown>;
      return commandText(v.command ?? v.cmd) ?? JSON.stringify(v, null, 2);
    } catch { return m.tool_input_json; }
  }
  return call.summary;
}

/** Aranan metni konuşmada işaretler (CSS Custom Highlight): metne dokunulmaz, React ağacı değişmez. */
function markText(root: HTMLElement | null, query: string): void {
  const css = (globalThis as { CSS?: { highlights?: Map<string, unknown> } }).CSS;
  if (!css?.highlights || typeof Highlight === "undefined") return;
  css.highlights.delete("sohbet-bul");
  const q = foldSearch(query);
  if (!root || !q) return;
  const ranges: Range[] = [];
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n && ranges.length < 2000; n = walk.nextNode()) {
    const raw = n.nodeValue ?? "", text = foldSearch(raw);
    if (text.length !== raw.length) continue;
    for (let i = text.indexOf(q); i >= 0; i = text.indexOf(q, i + q.length)) {
      const r = new Range();
      r.setStart(n, i);
      r.setEnd(n, i + q.length);
      ranges.push(r);
    }
  }
  if (ranges.length) css.highlights.set("sohbet-bul", new Highlight(...ranges));
}

const clock = (ms: number) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  const two = (n: number) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
};
/** Turun başından beri geçen süre; yalnız bu yazı her saniye yenilenir. */
function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const h = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(h);
  }, []);
  return <span className="chat-elapsed" aria-hidden="true">{clock(now - since)}</span>;
}

/** Uzun istem (yapıştırılmış günlük, dosya) konuşmayı itmesin: ilk satırları görünür, tamamı tek tıkla açılır. */
const PROMPT_LINES = 12;
function UserText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 1400 || text.split("\n").length > PROMPT_LINES + 3;
  const part = !long || open ? text : text.split("\n").slice(0, PROMPT_LINES).join("\n").slice(0, 1100);
  return (
    <>
      <RichText text={long && !open ? `${part}…` : part} />
      {long && (
        <button type="button" className="chat-more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? t("Kısalt", "Show less") : t("Tamamını göster", "Show all")}
        </button>
      )}
    </>
  );
}

function CopyMessage({ text }: { text: string }) {
  const [state, setState] = useState<"" | "ok" | "fail">("");
  return (
    <button type="button" className="chat-msg-copy" aria-label={t("Mesajı kopyala", "Copy message")}
      title={state === "ok" ? t("Kopyalandı", "Copied") : state === "fail" ? t("Kopyalanamadı", "Copy failed") : t("Mesajı kopyala", "Copy message")}
      onClick={() => void copyText(text).then((ok) => { setState(ok ? "ok" : "fail"); setTimeout(() => setState(""), 1400); })}>
      <Icon as={state === "ok" ? Check : Copy} size={13} />
    </button>
  );
}

const ChatBubble = memo(function ChatBubble({ item, providerName, hit, isNew, canPutBack, onPutBack }: {
  item: Extract<ChatItem, { kind: "user" | "assistant" }>;
  /** Yalnız turun ilk ajan mesajında: art arda mesajlarda ad yinelenmez. */
  providerName: string | null;
  /** Aramada seçili eşleşme. */
  hit: boolean;
  /** Görünüm açıkken gelen mesaj belirerek girer; açılışta yüklenenler hareket etmez. */
  isNew: boolean;
  canPutBack: boolean;
  onPutBack: (text: string) => void;
}) {
  return (
    <div className="chat-msg" data-role={item.kind} data-idx={item.idx} data-hit={hit || undefined} data-new={isNew || undefined}>
      <div className="chat-bubble">
        {item.kind === "assistant" && providerName && <span className="chat-who">{providerName}{item.ts ? <time>{formatClock(item.ts, uiLocale(), false)}</time> : null}</span>}
        {item.kind === "user" ? <UserText text={item.text} /> : <RichText text={item.text} />}
        {item.kind === "assistant" && <CopyMessage text={item.text} />}
        {item.kind === "user" && canPutBack && (
          <button type="button" className="chat-msg-copy" aria-label={t("İstemi kutuya al", "Put prompt back in the box")}
            title={t("İstemi kutuya al (düzenleyip yeniden gönder)", "Put prompt back in the box (edit and resend)")}
            onClick={() => onPutBack(item.text)}>
            <Icon as={CornerDownLeft} size={13} />
          </button>
        )}
      </div>
      {item.kind === "user" && item.ts ? <time className="chat-time">{formatClock(item.ts, uiLocale(), false)}</time> : null}
    </div>
  );
});

export function ChatPane({ terminalId, focused = true, onShowTerminal }: { terminalId: string; focused?: boolean; onShowTerminal: () => void }) {
  const agents = useStore((s) => s.agents);
  const exited = useStore((s) => s.terminals.find((x) => x.id === terminalId)?.status === "exited");
  const isPrivate = useStore((s) => s.terminals.find((x) => x.id === terminalId)?.hidden === true);
  const reduceMotion = useStore((s) => s.settings["reduce_motion"] === true);
  // Terminalde şu an çalışan ajan süreci; oturumu henüz bilinmiyor olabilir (Claude Code dosyasını sonradan açar).
  const running0 = useStore((s) => s.terminals.find((x) => x.id === terminalId)?.agent ?? null);
  const known = useMemo(() => agentForTerminal(agents, terminalId), [agents, terminalId]);
  const over = known?.state === "ended" || known?.state === "interrupted" ? known.updated_at : null;
  const [relaunched, setRelaunched] = useState<number | null>(null); // bu anda biten oturumun ardından yeni ajan açılmış
  useEffect(() => {
    if (over === null || !running0) return;
    const h = setTimeout(() => setRelaunched(over), Math.max(0, over + RELAUNCH_MS - Date.now()));
    return () => clearTimeout(h);
  }, [over, running0]);
  const fresh0 = running0 !== null && !exited && (known === null || (over !== null && relaunched === over)) ? running0 : null;
  const agent = fresh0 ? null : known;
  const provider = agent?.provider ?? fresh0;
  // Claude ya da Codex terminali yeni açıldı: ajanın süreci görünene kadar "ajan yok" denmez, kabuğa ikinci kez yazılmaz.
  const bornAt = useStore((s) => { const x = s.terminals.find((y) => y.id === terminalId); return x?.profile && profileTool(x.profile) !== null ? x.started_at : 0; });
  const [starting, setStarting] = useState(() => Date.now() - bornAt < START_MS);
  useEffect(() => {
    if (!starting) return;
    const h = setTimeout(() => setStarting(false), Math.max(0, bornAt + START_MS - Date.now()));
    return () => clearTimeout(h);
  }, [starting, bornAt]);
  // Antigravity ve OpenCode dökümü sohbet arşivinde mesaj olarak yok: bu ajanlarda görünüm açıkça desteklenmediğini söyler.
  const otherProvider = useMemo(() => (provider ? null : agents.find((a) => a.terminal_id === terminalId)?.provider ?? null), [provider, agents, terminalId]);
  // Gizli oturumun dökümü verilmez; hiç sorgulanmaz.
  const sid = agent && !isPrivate ? archiveIdFor(agent) : null;
  const session = agent?.session_id ?? null;
  // Terminale dönüp gelince konuşma bellekteki hâliyle hemen açılır, yalnız yeni satırlar istenir.
  const [first] = useState(() => (sid ? readKept(sid) : null));
  const [messages, setMessages] = useState<SohbetMessage[]>(first?.messages ?? []);
  const [loadedFor, setLoadedFor] = useState<string | null>(first ? sid : null);
  // Taslak terminal başına saklanır: terminale geçip dönünce yarım istem kaybolmaz.
  const [draft, setDraftState] = useState(() => readDraft(terminalId));
  const draftRef = useRef(draft);
  useEffect(() => { draftRef.current = draft; });
  const setDraft = useCallback((v: string) => { setDraftState(v); saveDraft(terminalId, v); }, [terminalId]);
  const [slashPick, setSlashPick] = useState(0);
  const histPos = useRef(-1);
  const sending = useRef(false);
  const again = useRef(false); // gönderim sürerken Enter'a basıldı
  const joinOk = useRef(false); // terminaldeki gönderilmemiş yazıyı kullanıcı biliyor: istem onun sonuna eklenebilir
  const sendRef = useRef<() => void>(() => undefined);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // loadNote: dökümün yüklenme durumu (her yoklamada yenilenir). note: kullanıcının yaptığı işin sonucu; yoklama silmez.
  const [loadNote, setLoadNote] = useState("");
  const [note, setNote] = useState("");
  const [stopping, setStopping] = useState(false);
  const [resuming, setResuming] = useState(false);
  const resume = over !== null && agent ? resumeCommand(agent) : null;
  const paneRef = useRef<HTMLElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const atBottom = useRef(first?.scroll == null);
  const scrollTop = useRef(first?.scroll ?? 0);
  // Kullanıcı yukarıdayken kendiliğinden kaydırılmaz: "en alta" düğmesi çıkar, bu arada gelen mesajlar sayılır.
  const [away, setAway] = useState(first?.scroll != null);
  const [seen, setSeen] = useState<number | null>(null); // yukarı çıkıldığında görülen son satır
  const lastIdx = useRef(-1);
  const nextOffset = useRef(first?.next ?? 0);
  // Uzun oturumda ilk açılış son sayfayı yükler; bu, yüklü ilk satırın arşiv sırasıdır (0 ise baştan yüklü).
  const [firstOffset, setFirstOffset] = useState(first?.first ?? 0);
  const [sent, setSent] = useState<SentPrompt[]>([]);
  const [olderBusy, setOlderBusy] = useState(false);
  const keepScroll = useRef<{ top: number; height: number } | null>(null);
  const [find, setFind] = useState<string | null>(null);
  const finding = useRef(false);
  useEffect(() => { finding.current = find !== null; }, [find]);
  const [mdCopied, setMdCopied] = useState(false);
  const findRef = useRef<HTMLInputElement>(null);
  const sidRef = useRef<string | null>(first ? sid : null);
  const stamp = agent?.updated_at ?? 0;
  const working = useRef(false);
  const keep = useRef<{ messages: SohbetMessage[]; first: number; items: ChatItem[] }>({ messages: [], first: 0, items: [] });

  useEffect(() => {
    if (!sid) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    if (sidRef.current !== sid) {
      const old = readKept(sid);
      sidRef.current = sid;
      nextOffset.current = old?.next ?? 0;
      queueMicrotask(() => {
        if (!alive) return;
        setFirstOffset(old?.first ?? 0);
        if (old) { setMessages(old.messages); setLoadedFor(sid); }
      });
    }
    const get = readTranscript(terminalId, sid, session);
    const tick = async () => {
      const began = Date.now();
      try {
        // Henüz sayfa yüklenmediyse uzun oturumun son sayfasından başlar (baştan 200 mesaj değil).
        const d = await fetchNew(get, nextOffset.current, PAGE);
        if (!alive) return;
        nextOffset.current = d.next;
        if (d.first !== null) setFirstOffset(d.first);
        // Yeni satır yoksa aynı dizi kalır: boşuna yeniden çizim ve sahte "Yeni mesajlar" olmaz.
        setMessages((prev) => (d.first !== null ? d.messages : d.messages.length ? mergeByIdx(prev, d.messages) : prev));
        setLoadedFor(sid);
        setLoadNote("");
        // Uzayan oturum: kullanıcı alttayken ve aramıyorken en eski satırlar bellekten ve sayfadan düşer.
        const cur = keep.current.messages;
        const drop = d.first === null && atBottom.current && !finding.current ? trimCount(cur) : 0;
        if (drop > 0) {
          const from = cur[drop].idx;
          setMessages((prev) => prev.filter((m) => m.idx >= from));
          setFirstOffset((n) => n + drop);
        }
      } catch (e) {
        if (alive) {
          // Oturum artık bu terminalde değilse bellekteki kopya da gösterilmez.
          if ((e as { code?: string } | null)?.code === "not_found") { saveKept(sid, null); nextOffset.current = 0; setLoadedFor(null); }
          setLoadNote((e as { code?: string } | null)?.code === "private"
            ? t("Bu klasör özel: konuşma sohbet görünümünde gösterilmez. Terminalde devam et.", "This folder is private: the conversation is not shown in the chat view. Keep working in the terminal.")
            : t("Konuşma şu an okunamıyor, yeniden deneniyor. Yazdıkların yine gider.", "The conversation cannot be read right now, retrying. What you write still goes through."));
        }
      }
      // Çok büyük dökümde okuma uzarsa aralık da uzar: sürenin en çok beşte biri okumaya gider.
      const pause = document.visibilityState === "hidden" ? POLL_MS * 4 : working.current ? POLL_BUSY_MS : POLL_MS;
      if (alive) timer = setTimeout(tick, Math.max(pause, Math.min(15_000, (Date.now() - began) * 4)));
    };
    void tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
    // stamp: ajan durumu değişince hemen yeniden çek
  }, [sid, session, terminalId, stamp]);

  const [itemsFor, setItemsFor] = useState<{ messages: SohbetMessage[] | null; items: ChatItem[] }>({ messages: null, items: [] });
  const current = loadedFor === sid ? messages : null;
  // Değişmeyen mesajlar aynı nesne kalır (keepItems): uzun konuşmada her yoklamada yalnız yeni gelen çizilir.
  if (itemsFor.messages !== current) setItemsFor({ messages: current, items: current ? keepItems(itemsFor.items, toChatItems(current)) : [] });
  const items = itemsFor.items;
  const todos = useMemo(() => (current ? latestTodos(current) : null), [current]);
  /** Görünüm açılırken yüklü olan son satır; sonrakiler "yeni"dir. */
  const [openedAt, setOpenedAt] = useState<number | null>(null);
  if (openedAt === null && items.length) setOpenedAt(items[items.length - 1].idx);

  useEffect(() => { keep.current = { messages, first: firstOffset, items }; });
  useEffect(() => {
    if (!sid) return;
    return () => {
      const k = keep.current;
      if (sidRef.current === sid && k.items.length) saveKept(sid, { ...k, next: nextOffset.current, scroll: atBottom.current ? null : scrollTop.current });
    };
  }, [sid]);

  const toEnd = useCallback(() => {
    const el = listRef.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, []);
  const restored = useRef(first?.scroll == null);
  useLayoutEffect(() => {
    const el = listRef.current;
    if (items.length) lastIdx.current = items[items.length - 1].idx;
    if (!el) return;
    // Eski mesajlar başa eklendiyse okunan yer kaymasın: yükseklik farkı kadar aşağı itilir.
    if (keepScroll.current !== null) {
      // Mutlak değer: tarayıcının kendi kaydırma sabitlemesi (scroll anchoring) de çalıştıysa iki kez kaymaz.
      el.scrollTop = keepScroll.current.top + el.scrollHeight - keepScroll.current.height;
      keepScroll.current = null;
      return;
    }
    if (!restored.current && items.length) { restored.current = true; el.scrollTop = scrollTop.current; return; }
    toEnd();
  }, [items, toEnd]);
  // Gönderilen istem dökümde görününce beklemeden düşer. /clear sonrası yeni oturumda ilk satırdan aranır.
  const waiting = useMemo(() => (sent.length ? stillWaiting(sent.map((p) => (p.sid === sid ? p : { ...p, after: -1 })), items) : sent), [sent, items, sid]);
  useEffect(() => {
    if (!sent.length) return;
    const h = setTimeout(() => setSent([]), SENT_TTL_MS);
    return () => clearTimeout(h);
  }, [sent]);
  useLayoutEffect(toEnd, [waiting, toEnd]);
  // Uzayan mesaj, açılan plan ya da büyüyen yazı kutusu alttaki satırı saklamasın: alttaysa altta kalır.
  useEffect(() => {
    if (typeof ResizeObserver === "undefined" || !listRef.current || !bodyRef.current) return;
    const ro = new ResizeObserver(toEnd);
    ro.observe(listRef.current);
    ro.observe(bodyRef.current);
    return () => ro.disconnect();
  }, [toEnd]);
  const fresh = away && seen !== null ? items.filter((it) => it.idx > seen && it.kind !== "note").length : 0;

  const loadOlder = async () => {
    if (!sid || olderBusy || firstOffset <= 0) return;
    const from = Math.max(0, firstOffset - PAGE);
    setOlderBusy(true);
    try {
      const older = await fetchOlder(readTranscript(terminalId, sid, session), from, firstOffset, PAGE);
      if (sidRef.current !== sid) return;
      const el = listRef.current;
      keepScroll.current = el ? { top: el.scrollTop, height: el.scrollHeight } : null;
      setMessages((prev) => mergeByIdx(older, prev));
      setFirstOffset(from);
    } catch {
      setNote(t("Eski mesajlar yüklenemedi.", "Could not load older messages."));
    } finally {
      setOlderBusy(false);
    }
  };

  // Arama konuşmayı süzmez: eşleşmeler yerinde işaretlenir, Enter ve Shift+Enter aralarında gezer.
  const query = find?.trim() ?? "";
  const hits = useMemo(() => (query ? items.filter((it) => chatItemMatches(it, query)).map((it) => it.idx) : []), [items, query]);
  const [hitAt, setHitAt] = useState<number | null>(null); // seçili eşleşmenin satır sırası; null = en yenisi
  const hit = hits.length ? (hitAt !== null && hits.includes(hitAt) ? hitAt : hits[hits.length - 1]) : null;
  const goHit = (dir: -1 | 1) => {
    if (hit === null) return;
    setHitAt(hits[(hits.indexOf(hit) + dir + hits.length) % hits.length]);
  };
  useEffect(() => {
    if (hit !== null) listRef.current?.querySelector(`[data-idx="${hit}"]`)?.scrollIntoView?.({ block: "center" });
  }, [hit]);
  useEffect(() => markText(bodyRef.current, query), [query, items, hit]);
  const state = fresh0 ? "ready" : stateAfterInterrupt(composerState(agent), items);
  useEffect(() => { working.current = state === "busy" || state === "permission" || waiting.length > 0; });
  // Dökümde yeni bir kesme kaydı belirdiyse (terminalde Esc) kuyruk duraklar; açılışta zaten orada olan sayılmaz.
  const noteSeen = useRef<number | null>(null);
  useEffect(() => {
    const last = items[items.length - 1];
    if (!last) return;
    if (noteSeen.current !== null && last.kind === "note" && last.idx > noteSeen.current) holdQueue(terminalId, "stopped");
    noteSeen.current = last.idx;
  }, [items, terminalId]);
  // İzin beklerken dökümdeki son araç çağrısı (çıktısı yoksa) büyük olasılıkla onay bekleyen adımdır (çıkarım; TUI kesin olanı gösterir).
  const lastItem = items[items.length - 1];
  const pendingCall = state === "permission" && lastItem?.kind === "tools" ? lastItem.calls.find((c) => c.output === undefined) : undefined;
  const running = state === "busy" && lastItem?.kind === "tools" ? lastItem.calls.find((c) => c.output === undefined) : undefined;
  const asking = running !== undefined && ASK_TOOLS.has(running.name);
  const turnStart = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) { const it = items[i]; if (it.kind === "user") return it.ts ?? null; }
    return null;
  }, [items]);
  const [slashOff, setSlashOff] = useState(false);
  // Kullanıcının kendi komutları: kutuya "/" yazılınca okunur (arada dosya eklenmiş olabilir). Alınamazsa yerleşikler yeter.
  const [ownCommands, setOwnCommands] = useState<SlashItem[]>([]);
  const wantsCommands = draft.startsWith("/");
  useEffect(() => {
    if (!wantsCommands) return;
    let off = false;
    client.request("terminal.commands", { id: terminalId })
      .then((r) => { if (!off && Array.isArray(r?.items)) setOwnCommands(r.items); })
      .catch(() => undefined);
    return () => { off = true; };
  }, [wantsCommands, terminalId]);
  const slash = slashOff ? [] : slashSuggestions(provider, draft, ownCommands);
  const pick = Math.min(slashPick, Math.max(0, slash.length - 1));
  // Sekme/bölme bu sohbete geçince yazı kutusu odağı alır (terminal görünümündeki gibi); içeride başka öğe odaktaysa dokunulmaz.
  useEffect(() => {
    if (focused && !paneRef.current?.contains(document.activeElement) && !document.activeElement?.closest(".pane-bar, .pane-ctl")) inputRef.current?.focus();
  }, [focused]);
  // İzin kartı ya da Durdur düğmesi kapanınca odak boşa düşer: yazmaya kaldığın yerden devam edilir.
  useEffect(() => {
    if (focused && document.activeElement === document.body) inputRef.current?.focus();
  }, [focused, state]);
  useEffect(() => {
    if (!stopping) return;
    const h = setTimeout(() => setStopping(false), 3000);
    return () => clearTimeout(h);
  }, [stopping]);
  const stop = () => {
    // Art arda iki Esc, Claude Code'da geri sarma menüsünü açar: durum güncellenene kadar ikinci basış gönderilmez.
    if (stopping) return;
    if (interruptTerminal(terminalId)) { holdQueue(terminalId, "stopped"); setStopping(true); setNote(""); }
    else setNote(t("Terminal bağlı değil; durdurulamadı.", "The terminal is not connected; could not interrupt."));
  };
  const acceptSlash = (c: SlashCommand) => { setDraft(c.args ? `${c.cmd} ` : c.cmd); setSlashPick(0); };
  const putBack = useCallback((text: string) => {
    rememberPrompt(terminalId, draftRef.current);
    setDraft(text);
    histPos.current = -1;
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [terminalId, setDraft]);
  useEffect(() => {
    // Bırakılan dosyanın yolu taslağın sonuna eklenir.
    chatInserters.set(terminalId, (text) => {
      const cur = draftRef.current;
      setDraft(cur && !/\s$/.test(cur) ? `${cur} ${text}` : cur + text);
      inputRef.current?.focus();
    });
    return () => { chatInserters.delete(terminalId); };
  }, [terminalId, setDraft]);
  const send = () => {
    // Boş taslakta Enter sessizce yok sayılır ("terminal bağlı değil" uyarısı yanlış olurdu).
    if (!draft.trim() || state === "none" || state === "ended") return;
    // Ajan meşgul ya da izin bekliyor: istem terminale yazılmaz, görünür kuyruğa girer.
    if (state === "busy" || state === "permission") {
      if (enqueuePrompt(terminalId, draft)) { histPos.current = -1; setDraft(""); setNote(""); }
      else setNote(t(`Kuyruk dolu (en çok ${QUEUE_LIMIT}).`, `The queue is full (at most ${QUEUE_LIMIT}).`));
      return;
    }
    // Önceki istemin Enter'ı henüz yazılıyor: bu basış unutulmaz, o bitince kutudaki yeni metin gönderilir.
    if (sending.current) { again.current = true; return; }
    // Klasöre güven, giriş yöntemi gibi açılış soruları: yazılan istem ve Enter o soruyu yanıtlardı.
    if (fresh0 && screenAsks(terminalId)) { setNote(sendProblem("asking") ?? ""); return; }
    // Terminalde yarım yazı varsa istem ona yapışıp tek mesaj olarak giderdi: önce söylenir, ikinci basış onaydır.
    if (hasUnsentInput(terminalId) && !joinOk.current) { joinOk.current = true; setNote(sendProblem("draft") ?? ""); return; }
    sending.current = true;
    const text = draft;
    // Kutu yalnız Enter de yazılınca boşalır; o arada yazılan yeni metne dokunulmaz.
    void sendPromptToTerminal(terminalId, text).then((result) => {
      sending.current = false;
      const more = again.current && result === "sent" && draftRef.current !== text;
      again.current = false;
      if (more) setTimeout(() => sendRef.current(), 0);
      if (result === "sent") {
        joinOk.current = false; noteDirectSend(terminalId); rememberPrompt(terminalId, text); histPos.current = -1; setNote(""); atBottom.current = true; setAway(false);
        // Dökümde görünmesi birkaç saniye sürer: istem hemen konuşmaya yazılır. "/" komutları dökümde istem olarak görünmeyebilir.
        if (!text.trim().startsWith("/")) setSent((p) => [...p, { text: text.trim(), sid, after: lastIdx.current, at: Date.now() }]);
        // Enter'ın hemen ardından yazılmaya başlandıysa kutuda "giden + yeni" durur: giden kısım düşer, yoksa sonraki
        // istemle ikinci kez giderdi. flushSync: bekleyen Enter (`more`) kutunun yeni hâlini göndersin.
        flushSync(() => setDraftState((cur) => withoutSent(cur, text)));
        saveDraft(terminalId, withoutSent(readDraft(terminalId), text));
      } else if (result === "no-enter") setNote(t("Metin terminale yazıldı ama Enter gönderilemedi; terminali kontrol et. İstem kutuda duruyor.", "The text reached the terminal but Enter was not sent; check the terminal. The prompt is still in the box."));
      else if (result === "asking") setNote(sendProblem("asking") ?? "");
      else if (result === "blocked") setNote(t("Önceki istemin metni terminalde Enter bekliyor; önce onu terminalde gönder ya da sil.", "The previous prompt is still in the terminal waiting for Enter; send or clear it there first."));
      else setNote(t("Terminal bağlı değil; istem gönderilemedi.", "The terminal is not connected; the prompt was not sent."));
    });
  };
  useEffect(() => { sendRef.current = send; });
  /** Ajanı bu terminalin kabuğunda açan komut. */
  const typeInShell = (command: string, done = "") => {
    setResuming(true);
    void sendPromptToTerminal(terminalId, command).then((r) => {
      setNote(r === "sent" ? done : t("Komut gönderilemedi; terminali kontrol et.", "The command could not be sent; check the terminal."));
      setTimeout(() => setResuming(false), r === "sent" ? 5000 : 0);
    });
  };
  const openFind = () => {
    setFind((v) => v ?? "");
    requestAnimationFrame(() => { findRef.current?.focus(); findRef.current?.select(); });
  };
  const jump = () => {
    const el = listRef.current;
    const reduce = reduceMotion || document.documentElement?.dataset.reduceMotion === "true"
      || (typeof window !== "undefined" && typeof window.matchMedia === "function"
        && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: reducedScrollBehavior(reduce) });
  };

  return (
    <section ref={paneRef} className="chat-pane" data-chat-term={terminalId} aria-label={t("Sohbet görünümü (deneysel)", "Chat view (experimental)")}
      onKeyDown={(e) => {
        if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "f") {
          e.preventDefault();
          openFind();
          return;
        }
        if (e.key === "Escape" && !e.nativeEvent.isComposing) { e.preventDefault(); onShowTerminal(); }
      }}>
      <header className="chat-pane-head">
        <span className="chat-badge">{t("Deneysel", "Experimental")}</span>
        <span className="chat-pane-agent" title={agent ? t(`Oturum ${agent.session_id}`, `Session ${agent.session_id}`) : undefined}>{provider ? formatToolName(provider) : t("Ajan yok", "No agent")}</span>
        {agent && <ContextBadge agent={agent} />}
        {agent && contextLevel(agent.context_pct) === "high" && state !== "ended" && !draft && (
          // Bağlam doluyken tek tıkla /compact taslağa yazılır; gönderme kullanıcıda.
          <button type="button" className="btn" data-variant="ghost" onClick={() => { setDraft("/compact"); inputRef.current?.focus(); }}
            title={t("Bağlam dolmak üzere; /compact istem kutusuna yazılır, sen gönderirsin", "Context is nearly full; /compact is put in the prompt box for you to send")}>
            {t("Bağlamı sıkıştır", "Compact context")}
          </button>
        )}
        <span className="chat-pane-spacer" />
        {items.length > 0 && (
          <>
            <button type="button" className="chat-tool" aria-label={t("Sohbette ara", "Search the chat")} title={t("Sohbette ara (Ctrl+F)", "Search the chat (Ctrl+F)")} aria-pressed={find !== null}
              onClick={() => { if (find !== null) setFind(null); else openFind(); }}>
              <Icon as={Search} size={14} />
            </button>
            <button type="button" className="chat-tool" aria-label={t("Dökümü kopyala", "Copy transcript")} title={mdCopied ? t("Kopyalandı", "Copied") : t("Yüklü dökümü Markdown olarak kopyala", "Copy the loaded transcript as Markdown")}
              onClick={() => void copyText(chatToMarkdown(items, formatToolName(provider ?? "claude"), t("Sen", "You"))).then((ok) => {
                setNote(ok ? "" : t("Döküm kopyalanamadı.", "Could not copy the transcript."));
                setMdCopied(ok);
                if (ok) setTimeout(() => setMdCopied(false), 1400);
              })}>
              <Icon as={mdCopied ? Check : ClipboardCopy} size={14} />
            </button>
          </>
        )}
        <button type="button" className="btn" data-variant="ghost" onClick={onShowTerminal} title={t("Terminale dön (Esc)", "Back to terminal (Esc)")}>
          <Icon as={SquareTerminal} size={14} />{t("Terminale dön", "Back to terminal")}
        </button>
      </header>
      {find !== null && (
        <div className="chat-find" role="search">
          <Icon as={Search} size={13} />
          <input ref={findRef} type="search" className="input" value={find} aria-label={t("Sohbette ara", "Search the chat")}
            placeholder={t("Sohbette ara…", "Search the chat…")} onChange={(e) => { setFind(e.target.value); setHitAt(null); }}
            onKeyDown={(e) => {
              if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setFind(null); inputRef.current?.focus(); }
              else if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); goHit(e.shiftKey ? 1 : -1); }
            }} />
          <span className="meta faint" aria-live="polite">{!query ? "" : hit === null ? t("eşleşme yok", "no matches") : `${hits.length - hits.indexOf(hit)}/${hits.length}`}</span>
          <button type="button" className="chat-tool" disabled={hits.length < 2} aria-label={t("Önceki eşleşme", "Previous match")} title={t("Önceki eşleşme (Enter)", "Previous match (Enter)")} onClick={() => goHit(-1)}><Icon as={ArrowUp} size={14} /></button>
          <button type="button" className="chat-tool" disabled={hits.length < 2} aria-label={t("Sonraki eşleşme", "Next match")} title={t("Sonraki eşleşme (Shift+Enter)", "Next match (Shift+Enter)")} onClick={() => goHit(1)}><Icon as={ArrowDown} size={14} /></button>
          <button type="button" className="btn" data-variant="ghost" aria-label={t("Aramayı kapat", "Close search")} onClick={() => { setFind(null); inputRef.current?.focus(); }}>
            <Icon as={X} size={13} />
          </button>
        </div>
      )}
      <div className="chat-scroll">
      <div className="chat-list" ref={listRef} role="log" aria-live="polite" tabIndex={-1}
        onScroll={(e) => {
          const el = e.currentTarget;
          scrollTop.current = el.scrollTop;
          atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
          if (atBottom.current) { setAway(false); setSeen(null); }
          else if (!away) { setAway(true); setSeen(lastIdx.current); }
        }}>
      <div className="chat-body" ref={bodyRef}>
        {todos && (
          // Ajanın son planı listenin üstünde yapışık durur; açılınca adımlar görünür.
          <details className="chat-plan">
            <summary className="meta">
              {t("Plan", "Plan")} · {todos.filter((x) => x.status === "completed").length}/{todos.length}
              {(() => { const cur = todos.find((x) => x.status === "in_progress"); return cur ? <span className="faint"> · {cur.text}</span> : null; })()}
            </summary>
            <ol>
              {todos.map((x, i) => <li key={i} data-status={x.status}>{x.text}</li>)}
            </ol>
          </details>
        )}
        {!isPrivate && agent && items.length > 0 && firstOffset > 0 && (
          <button type="button" className="btn chat-older" data-variant="ghost" disabled={olderBusy} onClick={() => void loadOlder()}>
            {olderBusy ? t("Yükleniyor…", "Loading…") : t(`Daha eski mesajlar (${firstOffset})`, `Older messages (${firstOffset})`)}
          </button>
        )}
        {isPrivate && <p className="chat-empty meta">{t("Gizli oturum: konuşması sohbet görünümünde gösterilmez. Terminalde devam et.", "Private session: its conversation is not shown in the chat view. Keep working in the terminal.")}</p>}
        {!isPrivate && !provider && otherProvider && <p className="chat-empty meta">{t(`Sohbet görünümü şimdilik yalnız Claude ve Codex oturumlarında çalışır; bu terminalde ${formatToolName(otherProvider)} var. Terminalde devam et.`, `The chat view only works with Claude and Codex sessions for now; this terminal runs ${formatToolName(otherProvider)}. Keep working in the terminal.`)}</p>}
        {!isPrivate && !provider && !otherProvider && !exited && starting && <p className="chat-empty meta" role="status">{t("Ajan açılıyor…", "The agent is starting…")}</p>}
        {!isPrivate && !provider && !otherProvider && !exited && !starting && (
          <div className="chat-empty">
            <Icon as={MessageSquareText} size={20} />
            <p>{t("Bu terminalde açık bir ajan yok.", "No agent is running in this terminal.")}</p>
            <p className="meta faint">{t("Sohbet etmek için Claude'u burada açabilirsin; açılınca yazı kutusu kendiliğinden etkinleşir.", "Open Claude here to chat; the box below turns on by itself once it is running.")}</p>
            <button type="button" className="btn" disabled={resuming} onClick={() => typeInShell("claude")}>{resuming ? t("Açılıyor…", "Opening…") : t("Claude'u aç", "Open Claude")}</button>
          </div>
        )}
        {!isPrivate && provider && items.length === 0 && waiting.length === 0 && (fresh0 || (current && !loadNote && state !== "ended")
          ? (
            <div className="chat-empty">
              <Icon as={MessageSquareText} size={20} />
              <p>{t("Bu oturumda henüz mesaj yok. İlk istemini aşağıya yaz.", "No messages in this session yet. Write your first prompt below.")}</p>
              <p className="meta faint"><kbd>/</kbd> {t("komutlar", "commands")} · <kbd>↑</kbd> {t("önceki istem", "previous prompt")} · <kbd>Shift+Enter</kbd> {t("yeni satır", "new line")}</p>
            </div>
          )
          : <p className="chat-empty meta">{loadNote || t("Döküm yükleniyor…", "Loading transcript…")}</p>)}
        {items.map((it, i) => {
          if (it.kind === "tools") return <Tools key={`t${it.idx}`} item={it} live={state === "busy" && it === lastItem} hit={hit === it.idx} find={hits.includes(it.idx)} />;
          if (it.kind === "note") return <p key={`n${it.idx}`} className="chat-turn-note meta faint">{t("Tur durduruldu", "Turn interrupted")}</p>;
          // Ajan adı yalnız turun başında yazılır; aradaki mesaj ve adımlarda yinelenmez.
          const opens = it.kind === "assistant" && (i === 0 || items[i - 1].kind === "user" || items[i - 1].kind === "note");
          return (
            <ChatBubble key={it.idx} item={it} hit={hit === it.idx} isNew={openedAt !== null && it.idx > openedAt} canPutBack={state !== "ended" && state !== "none"}
              providerName={opens && agent ? formatToolName(agent.provider ?? "claude") : null} onPutBack={putBack} />
          );
        })}
        {waiting.map((p) => (
          <div key={`s${p.at}`} className="chat-msg" data-role="user" data-new="true" data-pending="true">
            <div className="chat-bubble"><UserText text={p.text} /></div>
            <span className="chat-time">{t("İletildi", "Sent")}</span>
          </div>
        ))}
      </div>
      </div>
      {away && items.length > 0 && (
        <button type="button" className="chat-jump" data-new={fresh > 0 || undefined} onClick={jump}>
          <Icon as={ArrowDown} size={13} />{fresh > 0 ? t(`${fresh} yeni`, `${fresh} new`) : t("En alta", "To the end")}
        </button>
      )}
      </div>
      {state === "busy" && (
        <div className="chat-status">
          <span className="chat-typing" aria-hidden="true"><i /><i /><i /></span>
          <span className="chat-status-text"><span role="status">{t("Çalışıyor", "Working")}</span>
            {turnStart ? <Elapsed since={turnStart} /> : null}
            {running && <span className="mono faint chat-status-step" title={running.summary}>{stepName(running.name)} {running.summary}</span>}</span>
          <button type="button" className="btn" data-variant="ghost" disabled={stopping} title={t("Ajanın çalışan turunu keser (Esc); oturum açık kalır", "Interrupts the agent's current turn (Esc); the session stays open")}
            onClick={stop}>
            <Icon as={Square} size={12} />{stopping ? t("Durduruluyor…", "Stopping…") : t("Durdur", "Stop")}
          </button>
        </div>
      )}
      {(state === "permission" || asking || fresh0 || state === "ready") && !exited && (
        <ChatPermission terminalId={terminalId} asking={state !== "permission"} quiet={state === "ready" && !fresh0} call={state === "permission" ? pendingCall : undefined} full={fullInput(messages, pendingCall)} onShowTerminal={onShowTerminal} onNote={setNote} />
      )}
      {exited ? (
        <div className="chat-ended" role="status">
          <span>{t("Terminal kapandı.", "The terminal has ended.")}</span>
          <EndedActions id={terminalId} />
        </div>
      ) : state === "ended" && (
        <div className="chat-ended" role="status">
          <span>{t("Oturum bitti; terminal kabuğa dönmüş olabilir, bu yüzden buradan istem gönderilmez.", "The session has ended; the terminal may be back at the shell, so prompts are not sent from here.")}</span>
          {agent && resume && (
            <button type="button" className="btn" disabled={resuming} title={t(`Terminale yazılır: ${resume}`, `Typed into the terminal: ${resume}`)}
              onClick={() => typeInShell(resume, t("Oturum bu terminalde yeniden açılıyor.", "The session is being reopened in this terminal."))}>{t("Oturumu sürdür", "Resume session")}</button>
          )}
        </div>
      )}
      {note && <p className="meta faint chat-note" role="status">{note}</p>}
      <PromptQueueList terminalId={terminalId} canSend={state === "ready" || state === "busy"}
        onFail={() => setNote(t("Şu an gönderilemedi; istem kuyrukta duruyor.", "Could not send right now; the prompt is still queued."))} />
      <form className="chat-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        {slash.length > 0 && (
          <ul className="chat-slash" role="listbox" id={`chat-slash-${terminalId}`} aria-label={t("Komut önerileri", "Command suggestions")}>
            {slash.map((c, i) => (
              <li key={c.cmd} role="option" aria-selected={i === pick} id={`chat-slash-${terminalId}-${i}`}
                ref={i === pick ? (el) => el?.scrollIntoView?.({ block: "nearest" }) : undefined}
                onMouseDown={(e) => { e.preventDefault(); acceptSlash(c); }}>
                <span className="mono">{c.cmd}{c.args ? ` ${c.args}` : ""}</span><span className="meta faint">{t(c.tr, c.en)}</span>
              </li>
            ))}
          </ul>
        )}
        <textarea ref={inputRef} className="chat-input" rows={1} value={draft} disabled={!provider || state === "ended"} autoFocus
          placeholder={!provider ? "" : state === "busy" || state === "permission"
            ? t("Sıraya yaz… (Enter kuyruğa alır, Shift+Enter yeni satır)", "Queue a message… (Enter queues, Shift+Enter new line)")
            : t("Ajana yaz… (Enter gönderir, Shift+Enter yeni satır)", "Message the agent… (Enter sends, Shift+Enter new line)")}
          aria-label={t("İstem", "Prompt")}
          role="combobox" aria-expanded={slash.length > 0} aria-controls={slash.length > 0 ? `chat-slash-${terminalId}` : undefined}
          aria-activedescendant={slash.length > 0 ? `chat-slash-${terminalId}-${pick}` : undefined} aria-autocomplete="list"
          onPaste={(e) => {
            if (!hasOnlyImage(e.clipboardData)) return;
            e.preventDefault();
            // Meşgul ya da onay bekleyen ajanın ekranına tuş gönderilmez.
            const clean = !hasUnsentInput(terminalId);
            const added = state === "ready" && pasteImageToTerminal(terminalId);
            if (added && clean) joinOk.current = true; // terminalde bekleyen yalnız bu görsel: istemle birlikte gitmesi istenen şey
            setNote(added
              ? t("Görsel ajanın kutusuna eklendi; sonraki istemle birlikte gider.", "The image was added to the agent's box; it goes with your next prompt.")
              : t("Görsel şu an eklenemedi. Ajan beklerken yeniden dene ya da dosyayı buraya sürükle.", "The image could not be added now. Try again when the agent is waiting, or drag the file here."));
          }}
          onChange={(e) => { setDraft(e.target.value); setSlashOff(false); setSlashPick(0); histPos.current = -1; }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (slash.length > 0) {
              // Öneri listesi açıkken oklar seçer, Tab/Enter seçileni yazar, Esc listeyi kapatır (terminale dönmez).
              if (e.key === "ArrowDown") { e.preventDefault(); setSlashPick((pick + 1) % slash.length); return; }
              if (e.key === "ArrowUp") { e.preventDefault(); setSlashPick((pick - 1 + slash.length) % slash.length); return; }
              if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && (slashPick > 0 || !isSlashCommand(provider, draft, ownCommands)))) { e.preventDefault(); acceptSlash(slash[pick]); return; }
              if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setSlashOff(true); return; }
            }
            // Kutu boşken ya da geçmişte gezinirken ↑/↓ önceki istemleri getirir (kabuktaki gibi); yazılan metne dokunmaz.
            if ((e.key === "ArrowUp" || e.key === "ArrowDown") && !e.shiftKey && !e.altKey && (draft === "" || histPos.current >= 0)) {
              const step = stepPromptHistory(terminalId, histPos.current, e.key === "ArrowUp" ? -1 : 1);
              if (step) { e.preventDefault(); histPos.current = step.pos; setDraftState(step.text); saveDraft(terminalId, ""); }
              return;
            }
            // Yazı kutusundan çıkmadan konuşmada gezinme.
            if ((e.key === "PageUp" || e.key === "PageDown") && !e.shiftKey && !e.altKey && !e.ctrlKey) {
              e.preventDefault();
              listRef.current?.scrollBy({ top: (e.key === "PageUp" ? -0.85 : 0.85) * listRef.current.clientHeight });
              return;
            }
            if (e.key === "End" && e.ctrlKey && !draft) { e.preventDefault(); jump(); return; }
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
          }} />
        <button type="submit" className="chat-send" aria-label={state === "busy" || state === "permission" ? t("Sıraya ekle", "Add to queue") : t("Gönder", "Send")} disabled={!draft.trim() || state === "ended" || !provider}>
          <Icon as={ArrowUp} size={16} />
        </button>
      </form>
    </section>
  );
}

/** Bölmenin sağ üstündeki sohbet düğmesi. Ajan sıranın sende olduğunu bildirince (yanıtını bitirdi ya da izin bekliyor)
 *  düğme görünür kalır ve bir nokta taşır; böylece terminale bakmıyorken de yeni yanıt fark edilir. */
export function ChatToggle({ terminalId, onOpen }: { terminalId: string; onOpen: () => void }) {
  const waiting = useStore((s) => {
    const a = agentForTerminal(s.agents, terminalId);
    return a?.state === "your_turn" || a?.state === "permission";
  });
  const label = `${waiting
    ? t("Sohbet görünümü (deneysel) · ajan seni bekliyor", "Chat view (experimental) · the agent is waiting for you")
    : t("Sohbet görünümü (deneysel)", "Chat view (experimental)")}${comboHint("chat.toggle")}`;
  return (
    <button type="button" className="pane-chat-toggle" data-waiting={waiting || undefined} aria-label={label} title={label} onClick={onOpen}>
      <Icon as={MessageSquareText} size={12} />
    </button>
  );
}
