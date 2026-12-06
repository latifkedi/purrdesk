// Komut paleti: bulanık arama, klavye gezinmesi, projeye/terminale/devire gitme ve ajan açma eylemleri.
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { openBrowserPage, openTerminal } from "../app/actions";
import { client } from "../app/connection";
import type { AgentProfile } from "../app/actions";
import { paneIdForPage } from "../terminal/layout";
import { fuzzyFilter } from "../lib/fuzzy";
import { HISTORY_DEBOUNCE_MS, HISTORY_PALETTE_LIMIT, historyQueryOk, sessionTitle, shortWhen } from "../lib/history";
import type { HistoryHit } from "../lib/protocol.gen";
import { launchBlockReason, orderedProjects } from "../lib/projects";
import { PANELS } from "../lib/panels";
import { comboOf } from "../lib/shortcuts";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import type { LaunchTarget } from "../lib/store";
import { Snippet } from "./History";
import { Dialog, Kbd } from "./ui";

const PALETTE_CAP = 50;
interface Command { id: string; label: string; hint?: string; disabled?: string; hit?: HistoryHit; run(): void }

/** Palet kapanınca hata göremeyeceğinden başarısız terminal açma üst çubukta bildirilir. */
const launch = (profile: AgentProfile, target: LaunchTarget) => {
  const s = useStore.getState();
  const stay = s.view === "project" && target.kind === "project" && target.projectId === s.projectId;
  void openTerminal(profile, target, { stay }).catch((e: Error) =>
    useStore.getState().set({ notice: e.message || "Terminal açılamadı" }));
};

function useCommands(): Command[] {
  const rawProjects = useStore((s) => s.projects);
  const settings = useStore((s) => s.settings);
  const now = useNow();
  const projects = useMemo(() => orderedProjects(rawProjects, settings, now), [rawProjects, settings, now]);
  const terminals = useStore((s) => s.terminals);
  const browserPages = useStore((s) => s.browserPages);
  const projectId = useStore((s) => s.projectId);
  const asideOpen = useStore((s) => s.asideOpen);
  const { go, set } = useStore.getState();
  return useMemo(() => {
    const activeProject = projects.find((p) => p.id === projectId) ?? projects[0];
    const cmds: Command[] = [
      { id: "v.home", label: "Ana ekran", run: () => go("home") },
      { id: "v.terminals", label: "Ajanlar ve terminaller", run: () => go("terminals") },
      { id: "v.projects", label: "Projeler", run: () => go("projects") },
      ...PANELS.filter((p) => p.route.view === "panel").map((p) => ({
        id: `panel.${p.id}`, label: `Panel · ${p.title}`, run: () => go("panel", { panelId: p.id }),
      })),
      { id: "a.claude", label: "Claude başlat · şef olarak", run: () => launch("claude", { kind: "chief" }) },
      { id: "a.agy", label: "Antigravity başlat · şef olarak", run: () => launch("agy", { kind: "chief" }) },
      { id: "a.pwsh", label: "PowerShell başlat · şef olarak", run: () => launch("pwsh", { kind: "chief" }) },
      ...(activeProject ? [
        ...([["claude", "Claude"], ["agy", "Antigravity"], ["pwsh", "PowerShell"]] as const).map(([profile, name]) => ({
          id: `ap.${profile}`, label: `${name} başlat · ${activeProject.name}`,
          disabled: launchBlockReason(activeProject) ?? undefined,
          run: () => launch(profile, { kind: "project", projectId: activeProject.id }),
        })),
      ] : []),
      { id: "v.panels", label: "Paneller", run: () => go("panels") },
      { id: "v.chiefs", label: "Şefler", run: () => go("chiefs") },
      { id: "v.notes", label: "Notlar", run: () => go("notes") },
      { id: "v.settings", label: "Ayarlar", run: () => go("settings") },
      { id: "note", label: "Hızlı not al (Vault inbox)", run: () => set({ paletteOpen: false, noteOpen: true }) },
      { id: "handoff", label: "Devir notunu göster",
        run: () => {
          set({ asideOpen: true });
          if (activeProject) go("project", { projectId: activeProject.id });
          else go("projects");
        } },
      { id: "launch", label: "Ajan başlat…", hint: comboOf("terminal.new"), run: () => set({ paletteOpen: false, launchOpen: true }) },
      { id: "browser.open", label: "Tarayıcı sekmesi aç", run: () => { openBrowserPage("", { newTab: true }); } },
      { id: "browser.incognito", label: "Kayıtsız tarayıcı sekmesi aç", run: () => { openBrowserPage("", { incognito: true, newTab: true }); } },
      { id: "browser.history", label: "Tarayıcı geçmişi", run: () => set({ paletteOpen: false, browserHistoryOpen: true }) },
      { id: "aside", label: asideOpen ? "Yan sütunu gizle" : "Yan sütunu göster", hint: comboOf("aside"),
        run: () => set({ paletteOpen: false, asideOpen: !asideOpen }) },
    ];
    projects.forEach((p, i) =>
      cmds.push({ id: `p.${p.id}`, label: `Projeye git · ${p.name}`, hint: i < 9 ? `Ctrl+${i + 1}` : undefined,
        run: () => go("project", { projectId: p.id }) }));
    terminals.forEach((t) =>
      cmds.push({ id: `t.${t.id}`, label: `Terminale git · ${t.title}`,
        run: () => go("terminals", { terminalId: t.id, projectId: t.project_id ?? undefined }) }));
    browserPages.forEach((p) =>
      cmds.push({
        id: `bp.${p.id}`,
        label: `Sayfaya git · ${p.incognito ? "Kayıtsız sekme" : (p.title || p.url || "Tarayıcı")}`,
        run: () => go("terminals", { terminalId: paneIdForPage(p.id) }),
      }));
    return cmds;
  }, [projects, terminals, browserPages, projectId, asideOpen, go, set]);
}

export function Palette() {
  const open = useStore((s) => s.paletteOpen);
  const close = () => useStore.getState().set({ paletteOpen: false });
  return (
    <Dialog open={open} onClose={close} title="Komut paleti" hideTitle className="palette">
      <PaletteBody />
    </Dialog>
  );
}

/** P29: palet sorgusunu geçmişte arar (gecikmeli; eski yanıt yenisini ezmez). */
function useHistoryHits(query: string): { hits: HistoryHit[]; indexing: boolean } {
  const [res, setRes] = useState<{ q: string; hits: HistoryHit[]; indexing: boolean }>({ q: "", hits: [], indexing: false });
  const ok = historyQueryOk(query);
  useEffect(() => {
    if (!ok) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      client.request("history.search", { query, limit: HISTORY_PALETTE_LIMIT })
        .then((r) => { if (!cancelled) setRes({ q: query, hits: r.hits, indexing: r.indexing }); })
        .catch(() => { if (!cancelled) setRes({ q: query, hits: [], indexing: false }); });
    }, HISTORY_DEBOUNCE_MS);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [query, ok]);
  return ok && res.q === query ? res : { hits: [], indexing: false };
}

function PaletteBody() {
  const commands = useCommands();
  const [query, setQuery] = useState("");
  const history = useHistoryHits(query);
  const [index, setIndex] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);
  const ran = useRef(false);
  const filtered = useMemo(() => fuzzyFilter(commands, query, (c) => c.label), [commands, query]);
  const historyCmds = useMemo<Command[]>(() => history.hits.map((h) => ({
    id: `h.${h.session_id}.${h.seq}`, label: sessionTitle(h), hint: shortWhen(h.ts) || undefined, hit: h,
    run: () => useStore.getState().set({ historySession: h.session_id }),
  })), [history.hits]);
  const shown = useMemo(() => [...filtered.slice(0, PALETTE_CAP), ...historyCmds], [filtered, historyCmds]);
  const firstHistory = Math.min(filtered.length, PALETTE_CAP);
  const active = Math.min(index, Math.max(0, shown.length - 1));
  const activeId = shown[active] ? `pc-${shown[active].id}` : undefined;

  useEffect(() => {
    if (!activeId || !listRef.current) return;
    const el = document.getElementById(activeId);
    if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" });
  }, [activeId]);

  // Komut seçilince palet hemen kapanır; art arda Enter/tık ikinci kez çalıştırmaz.
  const runCommand = (c: Command) => {
    if (c.disabled || ran.current) return;
    ran.current = true;
    useStore.getState().set({ paletteOpen: false });
    c.run();
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setIndex((active + (e.key === "ArrowDown" ? 1 : Math.max(1, shown.length) - 1)) % Math.max(1, shown.length));
    } else if (e.key === "Home") {
      e.preventDefault();
      setIndex(0);
    } else if (e.key === "End" && shown.length > 0) {
      e.preventDefault();
      setIndex(shown.length - 1);
    } else if (e.key === "Enter" && shown[active]) {
      e.preventDefault();
      runCommand(shown[active]);
    }
  };

  return (
    <>
      <input
        className="input palette-input" role="combobox" aria-expanded="true" aria-controls="palette-list"
        aria-activedescendant={activeId} aria-label="Komut ara"
        placeholder="Projeye git, terminal aç, geçmişte ara, not al…" value={query}
        onChange={(e) => { setQuery(e.target.value); setIndex(0); }} onKeyDown={onKey}
      />
      <div ref={listRef} id="palette-list" className="palette-list" role="listbox" aria-label="Komutlar">
        {shown.map((c, i) => (
          <Fragment key={c.id}>
            {i === firstHistory && c.hit && (
              <div className="palette-section meta faint" role="presentation">
                Geçmiş{history.indexing ? " · dizinleniyor" : ""}
              </div>
            )}
            {c.hit ? (
              <div id={`pc-${c.id}`} role="option" tabIndex={-1} className="palette-item palette-hist"
                aria-selected={i === active} onMouseMove={() => setIndex(i)} onClick={() => runCommand(c)}>
                <span className="palette-hist-text">
                  <span className="palette-hist-title">{c.label}</span>
                  <Snippet parts={c.hit.snippet} />
                </span>
                {c.hint && <span className="meta faint">{c.hint}</span>}
              </div>
            ) : (
              <div id={`pc-${c.id}`} role="option" tabIndex={-1} className="palette-item"
                aria-selected={i === active} aria-disabled={c.disabled ? true : undefined} title={c.disabled}
                onMouseMove={() => setIndex(i)} onClick={() => runCommand(c)}>
                <span>{c.label}</span>
                {c.disabled && <span className="meta faint">{c.disabled}</span>}
                {c.hint && <Kbd>{c.hint}</Kbd>}
              </div>
            )}
          </Fragment>
        ))}
      </div>
      {shown.length === 0 && <div className="empty palette-item" role="status">Eşleşen komut yok</div>}
      {filtered.length > PALETTE_CAP && (
        <div className="meta faint palette-item" role="status">{shown.length} / {filtered.length} komut gösteriliyor · daraltmak için yaz</div>
      )}
    </>
  );
}
