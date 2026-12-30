// Adres kutusu: kilit simgesi, alan adını öne çıkaran görünüm, yazarken öneriler (açık sekmeler + geçmiş) ve arama.
import { ArrowUpRight, Clock, Lock, LockOpen, PanelsTopLeft, Search, Star } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent, ReactNode } from "react";
import { allBrowserTabs, selectBrowserTab, toggleBookmark } from "../app/actions";
import { client } from "../app/connection";
import { Icon } from "../components/ui";
import { t } from "../lib/dil";
import type { BrowserVisit } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { readBookmarks } from "./bookmarks";
import { getSearchEngine, searchUrl } from "./search";
import { SiteIcon } from "./SiteIcon";
import { buildSuggestions, shortUrl } from "./suggest";
import type { Suggestion } from "./suggest";

const SEARCH_DEBOUNCE_MS = 120;

/** Odakta değilken: alan adı koyu, gerisi soluk; şema yalnız güvensizse görünür. */
function AddressView({ url }: { url: string }) {
  const m = /^(https?:\/\/)([^/?#]+)(.*)$/i.exec(url);
  if (!m) return <span className="browser-url-view" aria-hidden="true">{url}</span>;
  const secure = m[1].toLowerCase() === "https://";
  return (
    <span className="browser-url-view" aria-hidden="true">
      {!secure && <i data-unsafe="true">{m[1]}</i>}<strong>{m[2].replace(/^www\./i, "")}</strong><i>{m[3] === "/" ? "" : m[3]}</i>
    </span>
  );
}

export function BrowserAddress({ page, focusKey, onGo, onError, onSuggest, onLeave, badges }: {
  page: BrowserPageState;
  /** Değişince kutu odak alır (boş yeni sekme). */
  focusKey: string | null;
  onGo(raw: string): Promise<boolean>;
  onError(msg: string): void;
  /** Öneri listesi açık mı: açıkken sayfa listenin altında kalmalı. */
  onSuggest(open: boolean): void;
  /** Kutudan Esc ya da gönderimle çıkıldı: klavye sayfaya döner. */
  onLeave(): void;
  badges: ReactNode;
}) {
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const fresh = useRef(false);
  const [draft, setDraft] = useState("");
  const [focusTab, setFocusTab] = useState<string | null>(null);
  const [typed, setTyped] = useState(false);
  const [pick, setPick] = useState(-1);
  const [visits, setVisits] = useState<Pick<BrowserVisit, "url" | "title">[]>([]);
  const panes = useStore((s) => s.browserPages);
  const settings = useStore((s) => s.settings);

  const focused = focusTab === page.id;
  const shown = focused ? draft : page.url;
  const engine = getSearchEngine(settings);
  const bookmarks = useMemo(() => readBookmarks(settings), [settings]);
  const saved = bookmarks.some((b) => b.url === page.url);

  const items = useMemo(
    () => (focused && typed ? buildSuggestions(draft, allBrowserTabs(panes).filter((p) => p.incognito === page.incognito), [...bookmarks, ...visits], page.id, new Set(bookmarks.map((b) => b.url))) : []),
    [focused, typed, draft, panes, visits, bookmarks, page.id, page.incognito],
  );
  const open = items.length > 0;
  useEffect(() => { onSuggest(open); }, [open, onSuggest]);

  useEffect(() => {
    if (focusKey) inputRef.current?.focus();
  }, [focusKey]);

  // Geçmiş: odakta son ziyaretler, iki harften sonra tam metin araması eklenir. Yazılan yalnız yerel daemon'a gider.
  const addVisits = useCallback((rows: { url: string; title: string }[]) => {
    setVisits((cur) => [...cur, ...rows.filter((r) => !cur.some((c) => c.url === r.url && c.title === r.title))].slice(-200));
  }, []);
  useEffect(() => {
    if (!focused) return;
    let gone = false;
    client.request("browser.visit.recent", { limit: 50 }).then((r) => { if (!gone) addVisits(r.visits ?? []); }).catch(() => undefined);
    return () => { gone = true; };
  }, [focused, addVisits]);
  const query = focused && typed ? draft.trim() : "";
  useEffect(() => {
    if (query.length < 2) return;
    let gone = false;
    const id = setTimeout(() => {
      client.request("browser.visit.search", { query, limit: 20 })
        .then((r) => { if (!gone) addVisits((r.hits ?? []).map((h) => h.visit)); }).catch(() => undefined);
    }, SEARCH_DEBOUNCE_MS);
    return () => { gone = true; clearTimeout(id); };
  }, [query, addVisits]);

  const leave = useCallback((toPage: boolean) => {
    setFocusTab(null);
    setTyped(false);
    setPick(-1);
    inputRef.current?.blur();
    if (toPage) onLeave();
  }, [onLeave]);

  const go = async (raw: string) => {
    onError("");
    if (await onGo(raw)) leave(true);
    else setTyped(false); // hata şeridi görünsün, liste kapansın; yazılan kutuda kalır
  };
  const choose = (s: Suggestion) => {
    if (s.kind === "tab") {
      leave(false);
      selectBrowserTab(s.tabId);
    } else void go(s.kind === "search" ? searchUrl(s.query, engine.base) : s.url);
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (pick >= 0 && items[pick]) choose(items[pick]);
    else void go(shown);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      // İlk Esc listeyi kapatıp adresi geri getirir, ikincisi sayfaya döner.
      if (typed) { setDraft(page.url); setTyped(false); setPick(-1); requestAnimationFrame(() => inputRef.current?.select()); } else leave(true);
      return;
    }
    if (!open || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    e.preventDefault();
    const n = items.length + 1; // -1 = yazılanın kendisi
    setPick((cur) => ((cur + 1 + (e.key === "ArrowDown" ? 1 : -1) + n) % n) - 1);
  };

  const secure = page.url.toLowerCase().startsWith("https://");
  const lead = focused || !page.url
    ? { icon: Search, tone: "idle", text: t(`Adres yaz ya da ${engine.inTr} ara`, `Type an address or search ${engine.label}`) }
    : secure
      ? { icon: Lock, tone: "ok", text: t("Bağlantı şifreli (https)", "The connection is encrypted (https)") }
      : { icon: LockOpen, tone: "warn", text: t("Bağlantı şifreli değil (http): parola yazma.", "The connection isn't encrypted (http): don't type passwords.") };

  return (
    <form className="browser-url-form" onSubmit={onSubmit}>
      <div className="browser-url-box" data-focused={focused || undefined}>
        <span className="browser-url-lead" data-tone={lead.tone} title={lead.text}><Icon as={lead.icon} size={13} /></span>
        <span className="browser-url-field">
          <input
            ref={inputRef}
            type="text"
            className="input browser-url-input"
            role="combobox"
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={pick >= 0 && open ? `${listId}-${pick}` : undefined}
            aria-label={TR.tarayici.adresEtiket}
            data-page-url={page.id}
            data-plain={!focused && page.url ? true : undefined}
            placeholder={lead.text}
            value={shown}
            autoComplete="off"
            spellCheck={false}
            onFocus={(e) => {
              setFocusTab(page.id);
              setDraft(page.url);
              fresh.current = true;
              e.currentTarget.select();
            }}
            onMouseUp={(e) => {
              // İlk tıklama adresin tümünü seçer; bırakınca seçim bozulmasın. Sürükleyerek seçim korunur.
              const el = e.currentTarget;
              if (fresh.current && el.selectionStart === el.selectionEnd) el.select();
              fresh.current = false;
            }}
            onBlur={() => { setFocusTab(null); setTyped(false); setPick(-1); }}
            onKeyDown={onKeyDown}
            onChange={(e) => {
              // Odak kutudayken sekme değişirse onFocus yeniden gelmez; yazılanın görünmesi için burada da işaretlenir.
              if (!focused) setFocusTab(page.id);
              fresh.current = false;
              setDraft(e.target.value);
              setTyped(true);
              setPick(-1);
              onError("");
            }}
          />
          {!focused && page.url && <AddressView url={page.url} />}
        </span>
        {badges}
        {page.url && !focused && (
          <button type="button" className="browser-star" aria-pressed={saved}
            aria-label={saved ? t("Yer imlerinden çıkar", "Remove bookmark") : t("Yer imlerine ekle", "Add bookmark")}
            title={saved ? t("Yer imlerinden çıkar (Ctrl+D)", "Remove bookmark (Ctrl+D)") : t("Yer imlerine ekle (Ctrl+D)", "Add bookmark (Ctrl+D)")}
            onClick={() => void toggleBookmark(page.url, page.title)}>
            <Icon as={Star} size={14} />
          </button>
        )}
      </div>
      {open && (
        <ul id={listId} className="browser-suggest" role="listbox" aria-label={t("Öneriler", "Suggestions")} data-testid="browser-suggest">
          {items.map((s, i) => (
            <li key={`${s.kind}-${"url" in s ? s.url : s.query}`} id={`${listId}-${i}`} role="option" aria-selected={i === pick}
              className="browser-suggest-row" data-kind={s.kind}
              // Tıklama kutunun odağını düşürüp listeyi kapatmasın
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(s)}>
              <span className="browser-suggest-icon">
                {s.kind === "search" ? <Icon as={Search} size={14} /> : s.kind === "go" ? <Icon as={ArrowUpRight} size={14} />
                  : <SiteIcon url={s.url} letter />}
              </span>
              <span className="browser-suggest-main">
                {s.kind === "search" ? s.query : s.kind === "go" ? shortUrl(s.url) : s.title || shortUrl(s.url)}
              </span>
              <span className="browser-suggest-side">
                {s.kind === "search" ? t(`${engine.inTr} ara`, `Search ${engine.label}`)
                  : s.kind === "go" ? t("Adrese git", "Go to address")
                    : s.kind === "tab" ? <><Icon as={PanelsTopLeft} size={12} />{t("Açık sekmeye geç", "Switch to tab")}</>
                      : <><Icon as={s.saved ? Star : Clock} size={12} /><span>{shortUrl(s.url)}</span></>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </form>
  );
}
