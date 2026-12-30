// Tarayıcı "⋯" menüsü: yakınlaştırma, ses, adres kopyalama, kapanan sekme, kasa, geçmiş, kayıtsız sekme, dış tarayıcı.
import {
  Copy, ExternalLink, EyeOff, History, KeyRound, Minus, MoreHorizontal, Plus, RotateCcw, SquareTerminal, Undo2, Volume2, VolumeX,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { openBrowserTab, reopenClosedBrowserTab, reopenLastSession, terminalBesidePane, toggleBrowserMute, zoomBrowserPage } from "../app/actions";
import { Icon } from "../components/ui";
import { copyText } from "../lib/buildInfo";
import { isSafeHttpUrl, openExternalUrl } from "../lib/daemon";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { lastSessionTabs } from "./closedTabs";

export function BrowserMore({ page, paneId, fillDisabled, onFill }: {
  page: BrowserPageState; paneId: string; fillDisabled: boolean; onFill(): void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const closed = useStore((s) => s.browserClosed);
  const zoom = Math.round((page.zoom ?? 1) * 100);
  const lastCount = open ? lastSessionTabs().length : 0;
  const beside = open ? terminalBesidePane(paneId) : null;
  const external = isSafeHttpUrl(page.url);

  useEffect(() => {
    if (!open) return;
    box.current?.querySelector<HTMLButtonElement>("[role^='menuitem']:not(:disabled)")?.focus();
    const down = (e: MouseEvent) => { if (!box.current?.parentElement?.contains(e.target as Node)) setOpen(false); };
    const away = () => setOpen(false);
    const key = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape" || e.key === "Tab") {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        btn.current?.focus();
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
      if (!step) return;
      const all = Array.from(box.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);
      if (all.length === 0) return;
      e.preventDefault();
      const at = all.indexOf(document.activeElement as HTMLButtonElement);
      all[(at + step + all.length) % all.length].focus();
    };
    window.addEventListener("mousedown", down);
    window.addEventListener("keydown", key, true);
    window.addEventListener("blur", away);
    return () => {
      window.removeEventListener("mousedown", down);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("blur", away);
    };
  }, [open]);

  const item = (icon: LucideIcon, label: string, run: () => void, opts: { hint?: string; disabled?: boolean; narrow?: boolean } = {}) => (
    <button type="button" role="menuitem" className="tab-ctx-item browser-more-item" data-narrow={opts.narrow || undefined} disabled={opts.disabled}
      onClick={() => { setOpen(false); run(); }}>
      <Icon as={icon} size={14} /><span>{label}</span>{opts.hint && <kbd className="meta faint">{opts.hint}</kbd>}
    </button>
  );
  const sep = <div className="tab-ctx-sep" role="separator" />;

  return (
    <div className="browser-more">
      <button ref={btn} type="button" className="btn browser-icon-btn" data-variant="ghost" aria-haspopup="menu" aria-expanded={open}
        aria-label={t("Tarayıcı menüsü", "Browser menu")} title={t("Tarayıcı menüsü", "Browser menu")} onClick={() => setOpen((v) => !v)}>
        <Icon as={MoreHorizontal} size={16} />
      </button>
      {open && (
        <div ref={box} className="tab-ctx-menu browser-more-menu" role="menu" aria-label={t("Tarayıcı menüsü", "Browser menu")}>
          <div className="browser-zoom" role="group" aria-label={t("Yakınlaştırma", "Zoom")}>
            <span>{t("Yakınlaştırma", "Zoom")}</span>
            <button type="button" className="btn browser-icon-btn" data-variant="ghost" disabled={!page.url} aria-label={t("Küçült", "Zoom out")}
              title={`${t("Küçült", "Zoom out")} (Ctrl+-)`} onClick={() => zoomBrowserPage(page.id, -1)}><Icon as={Minus} size={14} /></button>
            <button type="button" className="btn browser-zoom-value" data-variant="ghost" disabled={!page.url || zoom === 100}
              title={t("Yüzde 100'e dön (Ctrl+0)", "Reset to 100% (Ctrl+0)")} onClick={() => zoomBrowserPage(page.id, 0)}>{t(`%${zoom}`, `${zoom}%`)}</button>
            <button type="button" className="btn browser-icon-btn" data-variant="ghost" disabled={!page.url} aria-label={t("Büyüt", "Zoom in")}
              title={`${t("Büyüt", "Zoom in")} (Ctrl++)`} onClick={() => zoomBrowserPage(page.id, 1)}><Icon as={Plus} size={14} /></button>
          </div>
          {sep}
          {item(page.muted ? Volume2 : VolumeX, page.muted ? t("Sekmenin sesini aç", "Unmute tab") : t("Sekmenin sesini kapat", "Mute tab"),
            () => toggleBrowserMute(page.id), { disabled: !page.url })}
          {item(Copy, t("Adresi kopyala", "Copy address"), () => {
            void copyText(page.url).then((ok) => useStore.getState().set({
              notice: ok ? t("Adres kopyalandı.", "Address copied.") : t("Panoya kopyalanamadı.", "Could not copy to the clipboard."),
            }));
          }, { disabled: !page.url })}
          {beside && item(SquareTerminal, t("Adresi yandaki terminale yaz", "Type address into the terminal"), () => {
            // Yalnız yazılır, Enter basılmaz: ajana ne soracağını kullanıcı ekler.
            void Promise.all([import("../terminal/termPool"), import("../terminal/chatView")]).then(([pool, chat]) => {
              const toChat = chat.openChatPanes.has(beside) ? chat.chatInserters.get(beside) : undefined;
              if (toChat) toChat(`${page.url} `);
              else if (!pool.pasteToTerminal(beside, `${page.url} `)) return;
              useStore.getState().go("terminals", { terminalId: beside });
            });
          }, { disabled: !page.url || page.incognito })}
          {item(ExternalLink, TR.tarayici.disTarayici, () => { if (external) void openExternalUrl(page.url); }, { disabled: !external })}
          {sep}
          {item(Undo2, t("Kapanan sekmeyi aç", "Reopen closed tab"), () => { reopenClosedBrowserTab(paneId); }, { disabled: closed.length === 0 })}
          {lastCount > 0 && item(RotateCcw, t(`Önceki oturumu aç (${lastCount} sekme)`, `Reopen last session (${lastCount} tabs)`), () => reopenLastSession(paneId))}
          {item(EyeOff, TR.tarayici.kayitsizAc, () => { openBrowserTab(paneId, "", { incognito: true }); })}
          {item(History, TR.tarayici.gecmis, () => useStore.getState().set({ browserHistoryOpen: true }), { hint: "Ctrl+H" })}
          {item(KeyRound, TR.tarayici.kasadanDoldur, onFill, { disabled: fillDisabled, narrow: true })}
        </div>
      )}
    </div>
  );
}
