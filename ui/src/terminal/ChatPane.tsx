// Deneysel sohbet görünümü: terminalin üstüne açılan katman. Terminal (xterm) altta canlı kalır; bu katman yalnız
// ajanın oturum dökümünü baloncuk olarak gösterir ve yazılan istemi terminale gönderir. İzin istekleri terminalde
// yanıtlanır (onay arayüzü TUI'nin kendisinde).
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ChevronRight, SquareTerminal, Wrench } from "lucide-react";
import { client } from "../app/connection";
import { Icon } from "../components/ui";
import { splitCodeBlocks } from "../lib/sohbet";
import { useStore } from "../lib/store";
import { t } from "../lib/dil";
import type { SohbetMessage } from "../lib/protocol.gen";
import { agentForTerminal, archiveIdFor, composerState, mergeByIdx, toChatItems } from "./chatView";
import type { ChatItem } from "./chatView";
import { sendPromptToTerminal } from "./termPool";

const PAGE = 200;
const POLL_MS = 3500;

function Text({ text }: { text: string }) {
  const blocks = useMemo(() => splitCodeBlocks(text), [text]);
  return (
    <>
      {blocks.map((b, i) => b.kind === "code"
        ? <pre key={i} className="chat-code"><code>{b.value}</code></pre>
        : <p key={i} className="chat-text">{b.value.trim()}</p>)}
    </>
  );
}

function Tools({ item }: { item: Extract<ChatItem, { kind: "tools" }> }) {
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
}

export function ChatPane({ terminalId, onShowTerminal }: { terminalId: string; onShowTerminal: () => void }) {
  const agents = useStore((s) => s.agents);
  const agent = useMemo(() => agentForTerminal(agents, terminalId), [agents, terminalId]);
  const sid = agent ? archiveIdFor(agent) : null;
  const [messages, setMessages] = useState<SohbetMessage[]>([]);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const listRef = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const nextOffset = useRef(0);
  const sidRef = useRef<string | null>(null);
  const stamp = agent?.updated_at ?? 0;

  useEffect(() => {
    if (!sid) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let fresh = false;
    if (sidRef.current !== sid) { sidRef.current = sid; nextOffset.current = 0; fresh = true; }
    const tick = async () => {
      try {
        await client.request("sohbet.ingest", { full: false }).catch(() => null);
        let d = await client.request("sohbet.get", { id: sid, offset: nextOffset.current, limit: PAGE });
        // İlk açılışta uzun oturumun son sayfası gösterilir (baştan 200 mesaj değil).
        if (fresh && d.total > PAGE) d = await client.request("sohbet.get", { id: sid, offset: d.total - PAGE, limit: PAGE });
        if (!alive) return;
        nextOffset.current = Math.max(nextOffset.current, d.total);
        const first = fresh;
        fresh = false;
        setMessages((prev) => (first ? d.messages : mergeByIdx(prev, d.messages)));
        setLoadedFor(sid);
        setNote("");
      } catch {
        if (alive) setNote(t("Oturum dökümü henüz arşivde yok; ajan ilk yanıtı yazınca görünür.", "The session transcript is not in the archive yet; it shows up after the agent's first reply."));
      }
      if (alive && document.visibilityState !== "hidden") timer = setTimeout(tick, POLL_MS);
      else if (alive) timer = setTimeout(tick, POLL_MS * 4);
    };
    void tick();
    return () => { alive = false; if (timer) clearTimeout(timer); };
    // stamp: ajan durumu değişince hemen yeniden çek
  }, [sid, stamp]); // eslint-disable-line react-hooks/exhaustive-deps

  const items = useMemo(() => (loadedFor === sid ? toChatItems(messages) : []), [messages, loadedFor, sid]);

  useEffect(() => {
    const el = listRef.current;
    if (el && atBottom.current) el.scrollTop = el.scrollHeight;
  }, [items.length]);

  const state = composerState(agent);
  const send = () => {
    if (state === "permission" || state === "none") return;
    if (sendPromptToTerminal(terminalId, draft)) { setDraft(""); atBottom.current = true; }
    else setNote(t("Terminal bağlı değil; istem gönderilemedi.", "The terminal is not connected; the prompt was not sent."));
  };

  return (
    <section className="chat-pane" aria-label={t("Sohbet görünümü (deneysel)", "Chat view (experimental)")}>
      <header className="chat-pane-head">
        <span className="chat-badge">{t("Deneysel", "Experimental")}</span>
        <span className="meta faint">{agent ? `${agent.provider} · ${agent.session_id.slice(0, 8)}` : t("Ajan yok", "No agent")}</span>
        <span className="chat-pane-spacer" />
        <button type="button" className="btn" data-variant="ghost" onClick={onShowTerminal}>
          <Icon as={SquareTerminal} size={14} />{t("Terminale dön", "Back to terminal")}
        </button>
      </header>
      <div className="chat-list" ref={listRef} role="log" aria-live="polite"
        onScroll={(e) => { const el = e.currentTarget; atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
        {!agent && <p className="chat-empty meta">{t("Sohbet görünümü bu terminalde çalışan bir Claude ya da Codex oturumu bulunca açılır.", "The chat view opens once a Claude or Codex session runs in this terminal.")}</p>}
        {agent && items.length === 0 && <p className="chat-empty meta">{note || t("Döküm yükleniyor…", "Loading transcript…")}</p>}
        {items.map((it) => it.kind === "tools"
          ? <Tools key={`t${it.idx}`} item={it} />
          : (
            <div key={it.idx} className="chat-msg" data-role={it.kind}>
              <div className="chat-bubble"><Text text={it.text} /></div>
            </div>
          ))}
        {state === "busy" && items.length > 0 && <div className="chat-typing" aria-label={t("Ajan çalışıyor", "Agent is working")}><i /><i /><i /></div>}
      </div>
      {state === "permission" && (
        <div className="chat-perm" role="status">
          <span>{t("Ajan izin bekliyor. Onayı terminalde ver.", "The agent is waiting for permission. Answer it in the terminal.")}</span>
          <button type="button" className="btn" onClick={onShowTerminal}>{t("Terminale geç", "Go to terminal")}</button>
        </div>
      )}
      {note && items.length > 0 && <p className="meta faint chat-note">{note}</p>}
      <form className="chat-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea className="chat-input" rows={1} value={draft} disabled={!agent}
          placeholder={agent ? t("Ajana yaz… (Enter gönderir, Shift+Enter yeni satır)", "Message the agent… (Enter sends, Shift+Enter new line)") : ""}
          aria-label={t("İstem", "Prompt")}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
        <button type="submit" className="chat-send" aria-label={t("Gönder", "Send")} disabled={!draft.trim() || state === "permission" || !agent}>
          <Icon as={ArrowUp} size={16} />
        </button>
      </form>
    </section>
  );
}
