// Tek bir terminalin xterm görünümü: kalıcı havuzdan alınan Terminal/soket, gizliyken resize engeli,
// rAF üzerinden boyutlandırma, dönüşte imleç/scroll koruma ve klavye odağı.
import "@xterm/xterm/css/xterm.css";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useStore } from "../lib/store";
import { createFitController } from "./fitController";
import { EndedActions } from "./EndedActions";
import { TermFind } from "./TermFind";
import type { FitController } from "./fitController";
import {
  acquireTermInstance, devTerms, pruneTermPool, releaseTermInstance, restoreScrollAndRefresh, setTermVisible,
} from "./termPool";
import type { PooledTerm } from "./termPool";
import type { InputTrouble, TermState } from "./termSocket";
import { t } from "../lib/dil";

export { devTerms };
export const RESIZE_DELAY_MS = 75;
const BLOCKING: ReadonlySet<TermState> = new Set(["unauthorized", "not_found", "failed"]);

const MESSAGE: Partial<Record<TermState, string>> = {
  connecting: t("Bağlanıyor…", "Connecting…"),
  offline: t("Bağlantı koptu · yeniden bağlanıyor", "Connection lost · reconnecting"),
  unauthorized: t("Terminale bağlanılamadı: yetki reddedildi (token geçersiz). Purrdesk'i yeniden başlat.", "Could not connect to the terminal: access denied (invalid token). Restart Purrdesk."),
  not_found: t("Bu terminal daemon'da yok (daemon yeniden başlamış olabilir). Sekmeyi kapatıp yenisini aç.", "This terminal is not in the daemon (it may have restarted). Close the tab and open a new one."),
  failed: t("Terminale bağlanılamadı", "Could not connect to the terminal"),
};

export const INPUT_NOTE: Record<InputTrouble, string> = {
  delayed: t("Terminal geç yanıt veriyor. Girdin sırada, yeniden yapıştırma.", "The terminal is slow to respond. Your input is queued, don't paste it again."),
  dropped: t("Terminal yanıt vermiyor. Son girdi iletilmedi.", "The terminal is not responding. Your last input was not sent."),
};

/** `ended`: kontrol soketinden gelen durum (terminal.exited); terminal soketi exit yollamadan önce de gösterilir. */
export function TerminalView({ id, visible, focused = true, panes = 1, ended = null }: {
  id: string; visible: boolean; focused?: boolean; /** Sekmedeki bölme sayısı: bölme kapanınca odak yeniden verilir. */ panes?: number; ended?: { code: number | null } | null;
}) {
  const host = useRef<HTMLDivElement>(null);
  const visibleRef = useRef(visible);
  const focusedRef = useRef(focused);

  const instRef = useRef<PooledTerm | null>(null);
  const fitRef = useRef<FitController | null>(null);
  const [state, setState] = useState<TermState>("connecting");
  const [detail, setDetail] = useState("");
  const [exitCode, setExitCode] = useState<number | null>(null);
  const [trouble, setTrouble] = useState<InputTrouble | null>(null);
  const [findInst, setFindInst] = useState<PooledTerm | null>(null);
  const info = useStore((s) => s.terminals.find((t) => t.id === id));

  useLayoutEffect(() => {
    visibleRef.current = visible;
    focusedRef.current = focused;
  }, [visible, focused]);

  useEffect(() => {
    const el = host.current!;
    const inst = acquireTermInstance(id, el, visibleRef.current);
    instRef.current = inst;
    inst.onFind = () => setFindInst(inst);  // P32: Ctrl+F
    setState(inst.state);
    setDetail(inst.detail);
    setExitCode(inst.exitCode);
    setTrouble(inst.inputTrouble);
    inst.listener = (snap) => {
      setState(snap.state);
      setDetail(snap.detail);
      setExitCode(snap.exitCode);
      setTrouble(snap.inputTrouble);
    };

    const fitCtrl = createFitController({
      isVisible: () => visibleRef.current,
      getElement: () => host.current,
      fitAddon: inst.fit,
      term: inst.term,
      onAfterFit: () => restoreScrollAndRefresh(inst),
      onFocus: () => {
        // Klavyeyle bölme başlığına gelindiyse (taşı, büyüt, kapat) odak terminale kaçırılmaz.
        if (visibleRef.current && focusedRef.current && !document.activeElement?.closest(".pane-bar, .pane-ctl")) inst.term.focus();
      },
    });
    fitRef.current = fitCtrl;

    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    const clearResizeTimer = () => {
      if (resizeTimer !== null) {
        clearTimeout(resizeTimer);
        resizeTimer = null;
      }
    };

    const ro = new ResizeObserver((entries) => {
      if (!visibleRef.current) {
        clearResizeTimer();
        return;
      }
      const rect = entries[0]?.contentRect;
      if (rect && (rect.width <= 0 || rect.height <= 0)) return;
      clearResizeTimer();
      resizeTimer = setTimeout(() => {
        resizeTimer = null;
        if (visibleRef.current) fitCtrl.scheduleFit(false);
      }, RESIZE_DELAY_MS);
    });
    ro.observe(el);

    if (visibleRef.current) fitCtrl.scheduleFit(focusedRef.current);

    return () => {
      clearResizeTimer();
      fitRef.current = null;
      if (instRef.current) instRef.current.onFind = null;
      instRef.current = null;
      fitCtrl.cancel();
      ro.disconnect();
      releaseTermInstance(id, el);
      // Görünümden çıkan terminal parkta açık soket/xterm/WebGL tutmaz; dönünce daemon tamponundan yeniden kurulur.
      pruneTermPool(new Set());
    };
  }, [id]);

  useEffect(() => {
    setTermVisible(id, visible);
    if (!visible) {
      fitRef.current?.cancel();
      return;
    }
    fitRef.current?.scheduleFit(focused);
  }, [id, visible, focused, panes]);

  const code = exitCode ?? ended?.code ?? null;
  const message = state === "exited" || (ended && !BLOCKING.has(state))
    ? `${t("Süreç çıktı", "Process exited")}${code != null ? ` · ${t("çıkış kodu", "exit code")} ${code}` : ""}`
    : state === "online" ? (trouble ? INPUT_NOTE[trouble] : "") : `${MESSAGE[state] ?? ""}${state === "failed" && detail ? `: ${detail}` : ""}`;
  const blocking = BLOCKING.has(state);
  const finished = state === "exited" || (ended !== null && !blocking);
  return (
    <div className="xterm-box" hidden={!visible} data-term={id} data-state={state}>
      <div ref={host} className="xterm-host" />
      {findInst && (
        <TermFind inst={findInst} terminalId={id} projectId={info?.project_id ?? null} profile={info?.profile ?? ""}
          hidden={info?.hidden ?? false} onClose={() => { setFindInst(null); findInst.term.focus(); }} />
      )}
      {message && (
        <div className={blocking ? "term-note term-note-block" : "term-note"} role={blocking ? "alert" : "status"}>
          <span>{message}</span>
          {finished && info && <EndedActions id={id} />}
        </div>
      )}
    </div>
  );
}
