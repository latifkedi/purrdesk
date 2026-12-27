// Deneysel sohbet görünümü: terminalin üstüne açılan katman. Terminal (xterm) altta canlı kalır; bu katman yalnız
// ajanın oturum dökümünü baloncuk olarak gösterir ve yazılan istemi terminale gönderir. İzin istekleri terminalde
// yanıtlanır (onay arayüzü TUI'nin kendisinde).
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ArrowDown, ArrowUp, Check, ChevronRight, ClipboardCopy, Copy, CornerDownLeft, MessageSquareText, Search, Square, SquareTerminal, Wrench, X } from "lucide-react";
import { client } from "../app/connection";
import { Icon } from "../components/ui";
import { RichText } from "../components/RichText";
import { useStore } from "../lib/store";
import { t, uiLocale } from "../lib/dil";
import { formatClock } from "../lib/sohbet";
import type { SlashItem, SohbetMessage } from "../lib/protocol.gen";
import { agentForTerminal, archiveIdFor, chatInserters, chatItemMatches, chatToMarkdown, composerState, fetchNew, fetchOlder, isSlashCommand, latestTodos, mergeByIdx, readDraft, reducedScrollBehavior, rememberPrompt, resumeCommand, saveDraft, slashSuggestions, stateAfterInterrupt, stepPromptHistory, toChatItems, withoutSent } from "./chatView";
import type { SlashCommand } from "./chatView";
import type { ChatItem } from "./chatView";
import { hasOnlyImage, interruptTerminal, pasteImageToTerminal, sendPromptToTerminal } from "./termPool";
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

const PAGE = 200;
const POLL_MS = 3500;
const INGEST_MS = 3000;
// Arşiv taraması tüm dökümleri gezer: birden çok bölme sohbet görünümündeyken de en çok INGEST_MS'de bir istenir.
const lastIngest = { at: 0 };

const Tools = memo(function Tools({ item }: { item: Extract<ChatItem, { kind: "tools" }> }) {
  const [open, setOpen] = useState(false);
  const names = [...new Set(item.calls.map((c) => c.name))].slice(0, 3).join(", ");
  return (
    <div className="chat-tools" data-open={open || undefined}>
      <button type="button" className="chat-tools-head" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Icon as={Wrench} size={13} />
        <span>{t(`${item.calls.length} araç adımı`, `${item.calls.length} tool step${item.calls.length === 1 ? "" : "s"}`)}</span>
        <span className="meta faint chat-tools-names">{names}</span>
        <span className="chat-tools-chev"><Icon as={ChevronRight} size={13} /></span>
      </button>
      {open && (
        <ol className="chat-tools-list">
          {item.calls.map((c, i) => (
            <li key={i}><b className="mono">{c.name}</b> <span className="meta mono">{c.summary}</span>
              {c.output ? <pre className="chat-tool-out">{c.output}</pre> : null}</li>
          ))}
        </ol>
      )}
    </div>
  );
});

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

const ChatBubble = memo(function ChatBubble({ item, providerName, canPutBack, onPutBack }: {
  item: Extract<ChatItem, { kind: "user" | "assistant" }>;
  providerName: string | null;
  canPutBack: boolean;
  onPutBack: (text: string) => void;
}) {
  return (
    <div className="chat-msg" data-role={item.kind} title={item.ts ? formatClock(item.ts, uiLocale()) : undefined}>
      <div className="chat-bubble">
        {item.kind === "assistant" && providerName && <span className="chat-who">{providerName}</span>}
        <RichText text={item.text} />
        {item.kind === "assistant" && <CopyMessage text={item.text} />}
        {item.kind === "user" && canPutBack && (
          <button type="button" className="chat-msg-copy" aria-label={t("İstemi kutuya al", "Put prompt back in the box")}
            title={t("İstemi kutuya al (düzenleyip yeniden gönder)", "Put prompt back in the box (edit and resend)")}
            onClick={() => onPutBack(item.text)}>
            <Icon as={CornerDownLeft} size={13} />
          </button>
        )}
      </div>
    </div>
  );
});

export function ChatPane({ terminalId, focused = true, onShowTerminal }: { terminalId: string; focused?: boolean; onShowTerminal: () => void }) {
  const agents = useStore((s) => s.agents);
  const exited = useStore((s) => s.terminals.find((x) => x.id === terminalId)?.status === "exited");
  const isPrivate = useStore((s) => s.terminals.find((x) => x.id === terminalId)?.hidden === true);
  // Döküm sohbet arşivinden gelir; arşiv kapalıysa hiç dolmaz.
  const archiveOff = useStore((s) => s.settings["sohbet_arsiv_acik"] === false);
  const reduceMotion = useStore((s) => s.settings["reduce_motion"] === true);
  const agent = useMemo(() => agentForTerminal(agents, terminalId), [agents, terminalId]);
  // Antigravity ve OpenCode dökümü sohbet arşivinde mesaj olarak yok: bu ajanlarda görünüm açıkça desteklenmediğini söyler.
  const otherProvider = useMemo(() => (agent ? null : agents.find((a) => a.terminal_id === terminalId)?.provider ?? null), [agent, agents, terminalId]);
  // Gizli oturumlar sohbet arşivine yazılmaz; döküm hiç gelmeyeceği için hiç sorgulanmaz.
  const sid = agent && !isPrivate && !archiveOff ? archiveIdFor(agent) : null;
  const [messages, setMessages] = useState<SohbetMessage[]>([]);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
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
  const resume = agent?.state === "ended" ? resumeCommand(agent) : null;
  const paneRef = useRef<HTMLElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  // Kullanıcı yukarıdayken yeni içerik gelirse "en alta" düğmesi çıkar; kendiliğinden kaydırılmaz.
  const [behind, setBehind] = useState(false);
  const nextOffset = useRef(0);
  // Uzun oturumda ilk açılış son sayfayı yükler; bu, yüklü ilk satırın arşiv sırasıdır (0 ise baştan yüklü).
  const [firstOffset, setFirstOffset] = useState(0);
  const [olderBusy, setOlderBusy] = useState(false);
  const keepScroll = useRef<{ top: number; height: number } | null>(null);
  const [find, setFind] = useState<string | null>(null);
  const [mdCopied, setMdCopied] = useState(false);
  const findRef = useRef<HTMLInputElement>(null);
  const sidRef = useRef<string | null>(null);
  const stamp = agent?.updated_at ?? 0;

  useEffect(() => {
    if (!sid) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    if (sidRef.current !== sid) { sidRef.current = sid; nextOffset.current = 0; setFirstOffset(0); }
    const get = (offset: number, limit: number) => client.request("sohbet.get", { id: sid, offset, limit });
    const tick = async () => {
      try {
        // Arşiv taraması tüm dökümleri gezer: ajan durumu sık değişse de en çok INGEST_MS'de bir istenir.
        if (Date.now() - lastIngest.at >= INGEST_MS) {
          lastIngest.at = Date.now();
          const r = await client.request("sohbet.ingest", { full: false }).catch(() => null);
          // Tarama arka planda başlar; yeni satırlar arşive düşsün diye kısa bekle (yoksa bir tur geç görünür).
          if (r?.started && alive) await new Promise((res) => setTimeout(res, 900));
        }
        // Henüz sayfa yüklenmediyse uzun oturumun son sayfasından başlar (baştan 200 mesaj değil).
        const d = await fetchNew(get, nextOffset.current, PAGE);
        if (!alive) return;
        nextOffset.current = d.next;
        if (d.first !== null) setFirstOffset(d.first);
        // Yeni satır yoksa aynı dizi kalır: boşuna yeniden çizim ve sahte "Yeni mesajlar" olmaz.
        setMessages((prev) => (d.first !== null ? d.messages : d.messages.length ? mergeByIdx(prev, d.messages) : prev));
        setLoadedFor(sid);
        setLoadNote("");
      } catch {
        if (alive) setLoadNote(t("Oturum dökümü henüz arşivde yok; ajan ilk yanıtı yazınca görünür.", "The session transcript is not in the archive yet; it shows up after the agent's first reply."));
      }
      if (alive && document.visibilityState !== "hidden") timer = setTimeout(tick, POLL_MS);
      else if (alive) timer = setTimeout(tick, POLL_MS * 4);
    };
    void tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
    // stamp: ajan durumu değişince hemen yeniden çek
  }, [sid, stamp]);  

  const items = useMemo(() => (loadedFor === sid ? toChatItems(messages) : []), [messages, loadedFor, sid]);
  const todos = useMemo(() => (loadedFor === sid ? latestTodos(messages) : null), [messages, loadedFor, sid]);

  useEffect(() => {
    const el = listRef.current;
    // Eski mesajlar başa eklendiyse okunan yer kaymasın: yükseklik farkı kadar aşağı itilir.
    if (el && keepScroll.current !== null) {
      // Mutlak değer: tarayıcının kendi kaydırma sabitlemesi (scroll anchoring) de çalıştıysa iki kez kaymaz.
      el.scrollTop = keepScroll.current.top + el.scrollHeight - keepScroll.current.height;
      keepScroll.current = null;
      return;
    }
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
    else if (el && items.length > 0) setBehind(true);
    // Uzayan son mesaj (aynı sayıda öğe) da alta kaydırır; kullanıcı yukarı kaydırdıysa dokunulmaz.
  }, [items]);

  const loadOlder = async () => {
    if (!sid || olderBusy || firstOffset <= 0) return;
    const from = Math.max(0, firstOffset - PAGE);
    setOlderBusy(true);
    try {
      const older = await fetchOlder((offset, limit) => client.request("sohbet.get", { id: sid, offset, limit }), from, firstOffset, PAGE);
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

  const shown = useMemo(() => (find?.trim() ? items.filter((it) => chatItemMatches(it, find)) : items), [items, find]);
  const state = stateAfterInterrupt(composerState(agent), items);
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
  const slash = slashOff ? [] : slashSuggestions(agent?.provider, draft, ownCommands);
  const pick = Math.min(slashPick, Math.max(0, slash.length - 1));
  // Sekme/bölme bu sohbete geçince yazı kutusu odağı alır (terminal görünümündeki gibi); içeride başka öğe odaktaysa dokunulmaz.
  useEffect(() => {
    if (focused && !paneRef.current?.contains(document.activeElement)) inputRef.current?.focus();
  }, [focused]);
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
        joinOk.current = false; noteDirectSend(terminalId); rememberPrompt(terminalId, text); histPos.current = -1; setNote(""); atBottom.current = true;
        // Enter'ın hemen ardından yazılmaya başlandıysa kutuda "giden + yeni" durur: giden kısım düşer, yoksa sonraki
        // istemle ikinci kez giderdi. flushSync: bekleyen Enter (`more`) kutunun yeni hâlini göndersin.
        flushSync(() => setDraftState((cur) => withoutSent(cur, text)));
        saveDraft(terminalId, withoutSent(readDraft(terminalId), text));
      } else if (result === "no-enter") setNote(t("Metin terminale yazıldı ama Enter gönderilemedi; terminali kontrol et. İstem kutuda duruyor.", "The text reached the terminal but Enter was not sent; check the terminal. The prompt is still in the box."));
      else if (result === "blocked") setNote(t("Önceki istemin metni terminalde Enter bekliyor; önce onu terminalde gönder ya da sil.", "The previous prompt is still in the terminal waiting for Enter; send or clear it there first."));
      else setNote(t("Terminal bağlı değil; istem gönderilemedi.", "The terminal is not connected; the prompt was not sent."));
    });
  };
  useEffect(() => { sendRef.current = send; });

  return (
    <section ref={paneRef} className="chat-pane" data-chat-term={terminalId} aria-label={t("Sohbet görünümü (deneysel)", "Chat view (experimental)")}
      onKeyDown={(e) => {
        if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "f") {
          e.preventDefault();
          setFind((v) => v ?? "");
          requestAnimationFrame(() => { findRef.current?.focus(); findRef.current?.select(); });
          return;
        }
        if (e.key === "Escape" && !e.nativeEvent.isComposing) { e.preventDefault(); onShowTerminal(); }
      }}>
      <header className="chat-pane-head">
        <span className="chat-badge">{t("Deneysel", "Experimental")}</span>
        <span className="meta faint">{agent ? `${formatToolName(agent.provider ?? "claude")} · ${agent.session_id.slice(0, 8)}` : t("Ajan yok", "No agent")}</span>
        {agent && <ContextBadge agent={agent} />}
        {agent && contextLevel(agent.context_pct) === "high" && state !== "ended" && !draft && (
          // Bağlam doluyken tek tıkla /compact taslağa yazılır; gönderme kullanıcıda.
          <button type="button" className="btn" data-variant="ghost" onClick={() => setDraft("/compact")}
            title={t("Bağlam dolmak üzere; /compact istem kutusuna yazılır, sen gönderirsin", "Context is nearly full; /compact is put in the prompt box for you to send")}>
            {t("Bağlamı sıkıştır", "Compact context")}
          </button>
        )}
        <span className="chat-pane-spacer" />
        {state === "busy" && (
          <button type="button" className="btn" data-variant="ghost" disabled={stopping} title={t("Ajanın çalışan turunu keser (Esc); oturum açık kalır", "Interrupts the agent's current turn (Esc); the session stays open")}
            onClick={stop}>
            <Icon as={Square} size={13} />{t("Durdur", "Stop")}
          </button>
        )}
        {items.length > 0 && (
          <button type="button" className="btn" data-variant="ghost" title={t("Yüklü dökümü Markdown olarak kopyala", "Copy the loaded transcript as Markdown")}
            onClick={() => void copyText(chatToMarkdown(items, formatToolName(agent?.provider ?? "claude"), t("Sen", "You"))).then((ok) => {
              setNote(ok ? "" : t("Döküm kopyalanamadı.", "Could not copy the transcript."));
              setMdCopied(ok);
              if (ok) setTimeout(() => setMdCopied(false), 1400);
            })}>
            <Icon as={mdCopied ? Check : ClipboardCopy} size={14} />{mdCopied ? t("Kopyalandı", "Copied") : t("Dökümü kopyala", "Copy transcript")}
          </button>
        )}
        <button type="button" className="btn" data-variant="ghost" onClick={onShowTerminal}>
          <Icon as={SquareTerminal} size={14} />{t("Terminale dön", "Back to terminal")}
        </button>
      </header>
      {find !== null && (
        <div className="chat-find" role="search">
          <Icon as={Search} size={13} />
          <input ref={findRef} type="search" className="input" value={find} aria-label={t("Sohbette ara", "Search the chat")}
            placeholder={t("Sohbette ara…", "Search the chat…")} onChange={(e) => setFind(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setFind(null); } }} />
          <span className="meta faint" aria-live="polite">{find.trim() ? t(`${shown.length} eşleşme`, `${shown.length} matches`) : ""}</span>
          <button type="button" className="btn" data-variant="ghost" aria-label={t("Aramayı kapat", "Close search")} onClick={() => setFind(null)}>
            <Icon as={X} size={13} />
          </button>
        </div>
      )}
      <div className="chat-list" ref={listRef} role="log" aria-live="polite"
        onScroll={(e) => {
          const el = e.currentTarget;
          atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
          if (atBottom.current) setBehind(false);
        }}>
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
        {isPrivate && <p className="chat-empty meta">{t("Gizli oturum: döküm arşive yazılmadığı için sohbet görünümü kullanılamaz. Terminalde devam et.", "Private session: the transcript is not archived, so the chat view is not available. Keep working in the terminal.")}</p>}
        {!isPrivate && archiveOff && <p className="chat-empty meta">{t("Sohbet arşivi kapalı, bu yüzden döküm gösterilemiyor. Sohbet Geçmişi ayarlarından açabilirsin.", "The chat archive is off, so the transcript cannot be shown. You can turn it on in Chat history settings.")}</p>}
        {!isPrivate && !archiveOff && !agent && otherProvider && <p className="chat-empty meta">{t(`Sohbet görünümü şimdilik yalnız Claude ve Codex oturumlarında çalışır; bu terminalde ${formatToolName(otherProvider)} var. Terminalde devam et.`, `The chat view only works with Claude and Codex sessions for now; this terminal runs ${formatToolName(otherProvider)}. Keep working in the terminal.`)}</p>}
        {!isPrivate && !archiveOff && !agent && !otherProvider && <p className="chat-empty meta">{t("Sohbet görünümü bu terminalde çalışan bir Claude ya da Codex oturumu bulunca açılır.", "The chat view opens once a Claude or Codex session runs in this terminal.")}</p>}
        {!isPrivate && !archiveOff && agent && items.length === 0 && <p className="chat-empty meta">{loadNote || t("Döküm yükleniyor…", "Loading transcript…")}</p>}
        {find?.trim() && shown.length === 0 && items.length > 0 && <p className="chat-empty meta">{t("Yüklü mesajlarda eşleşme yok.", "No matches in the loaded messages.")}</p>}
        {shown.map((it) => it.kind === "tools"
          ? <Tools key={`t${it.idx}`} item={it} />
          : it.kind === "note"
          ? <p key={`n${it.idx}`} className="chat-turn-note meta faint">{t("Tur durduruldu", "Turn interrupted")}</p>
          : (
            <ChatBubble key={it.idx} item={it} canPutBack={state !== "ended" && state !== "none"}
              providerName={it.kind === "assistant" && agent ? formatToolName(agent.provider ?? "claude") : null}
              onPutBack={putBack} />
          ))}
        {behind && (
          <button type="button" className="chat-jump" onClick={() => {
            const el = listRef.current;
            const reduce = reduceMotion || document.documentElement?.dataset.reduceMotion === "true"
              || (typeof window !== "undefined" && typeof window.matchMedia === "function"
                && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
            if (el) el.scrollTo({ top: el.scrollHeight, behavior: reducedScrollBehavior(reduce) });
            atBottom.current = true;
            setBehind(false);
          }}>
            <Icon as={ArrowDown} size={13} />{t("Yeni mesajlar", "New messages")}
          </button>
        )}
        {state === "busy" && items.length > 0 && <div className="chat-typing" aria-label={t("Ajan çalışıyor", "Agent is working")}><i /><i /><i /></div>}
      </div>
      {state === "permission" && (
        <div className="chat-perm" role="status">
          <span>{t("Ajan izin bekliyor. Onayı terminalde ver.", "The agent is waiting for permission. Answer it in the terminal.")}
            {pendingCall && <span className="meta mono chat-perm-call"> {pendingCall.name}{pendingCall.summary ? ` · ${pendingCall.summary}` : ""}</span>}</span>
          <button type="button" className="btn" onClick={onShowTerminal}>{t("Terminale geç", "Go to terminal")}</button>
        </div>
      )}
      {exited ? (
        <div className="chat-perm chat-ended" role="status">
          <span>{t("Terminal kapandı.", "The terminal has ended.")}</span>
          <EndedActions id={terminalId} />
        </div>
      ) : state === "ended" && (
        <div className="chat-perm chat-ended" role="status">
          <span>{t("Oturum bitti; terminal kabuğa dönmüş olabilir, bu yüzden buradan istem gönderilmez.", "The session has ended; the terminal may be back at the shell, so prompts are not sent from here.")}</span>
          {agent && resume && (
            <button type="button" className="btn" disabled={resuming} title={t(`Terminale yazılır: ${resume}`, `Typed into the terminal: ${resume}`)}
              onClick={() => {
                setResuming(true);
                void sendPromptToTerminal(terminalId, resume).then((r) => {
                  setNote(r === "sent" ? t("Oturum bu terminalde yeniden açılıyor.", "The session is being reopened in this terminal.")
                    : t("Komut gönderilemedi; terminali kontrol et.", "The command could not be sent; check the terminal."));
                  setTimeout(() => setResuming(false), r === "sent" ? 5000 : 0);
                });
              }}>{t("Oturumu sürdür", "Resume session")}</button>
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
        <textarea ref={inputRef} className="chat-input" rows={1} value={draft} disabled={!agent || state === "ended"} autoFocus
          placeholder={!agent ? "" : state === "busy" || state === "permission"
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
              if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && (slashPick > 0 || !isSlashCommand(agent?.provider, draft, ownCommands)))) { e.preventDefault(); acceptSlash(slash[pick]); return; }
              if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setSlashOff(true); return; }
            }
            // Kutu boşken ya da geçmişte gezinirken ↑/↓ önceki istemleri getirir (kabuktaki gibi); yazılan metne dokunmaz.
            if ((e.key === "ArrowUp" || e.key === "ArrowDown") && !e.shiftKey && !e.altKey && (draft === "" || histPos.current >= 0)) {
              const step = stepPromptHistory(terminalId, histPos.current, e.key === "ArrowUp" ? -1 : 1);
              if (step) { e.preventDefault(); histPos.current = step.pos; setDraftState(step.text); saveDraft(terminalId, ""); }
              return;
            }
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
          }} />
        <button type="submit" className="chat-send" aria-label={state === "busy" || state === "permission" ? t("Sıraya ekle", "Add to queue") : t("Gönder", "Send")} disabled={!draft.trim() || state === "ended" || !agent}>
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
