// Komut paleti: bulanık komut araması + 0.6.0 #14 küresel arama (tur/oturum/şablon/dosya/alan).
import { SlideMarker } from "./SlideMarker";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { launchTemplate, openBrowserPage, openTerminal } from "../app/actions";
import { client } from "../app/connection";
import type { AgentProfile } from "../app/actions";
import { paneIdForPage } from "../terminal/layout";
import { profileUnavailable } from "../lib/accounts";
import { fuzzyFilter } from "../lib/fuzzy";
import {
  GLOBAL_SEARCH_DEBOUNCE_MS, GLOBAL_SEARCH_LIMIT, globalResultHint, globalResultTitle, globalSearchQueryOk,
  resultAction, tabCount,
} from "../lib/arama";
import type { SearchGlobalParams, SearchGlobalResult } from "../lib/protocol.gen";
import { launchBlockReason, orderedProjects } from "../lib/projects";
import { PANELS } from "../lib/panels";
import { comboOf } from "../lib/shortcuts";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import type { LaunchTarget } from "../lib/store";
import { kasaLang } from "../metin/kasa";
import { ARAMA_TABS, aramaCopy, type AramaTab } from "../metin/arama";
import { sablonPaletHint, sablonProfilEngeli, sablonRolEtiket, sablonSefKlasoru } from "../metin/sablon";
import { ProviderBadge, Snippet } from "./History";
import { loadTemplates, templateAccountFor, useTemplateStore } from "./Templates";
import { Dialog, Kbd } from "./ui";
import { t } from "../lib/dil";

const PALETTE_CAP = 50;
interface Command { id: string; label: string; hint?: string; disabled?: string; res?: SearchGlobalResult; run(): void }

/** Palet kapanınca hata göremeyeceğinden başarısız terminal açma üst çubukta bildirilir. */
const launch = (profile: AgentProfile, target: LaunchTarget) => {
  const s = useStore.getState();
  const stay = s.view === "project" && target.kind === "project" && target.projectId === s.projectId;
  void openTerminal(profile, target, { stay }).catch((e: Error) =>
    useStore.getState().set({ notice: e.message || t("Terminal açılamadı", "Could not open terminal") }));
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
  const profiles = useStore((s) => s.profiles);
  const accounts = useStore((s) => s.accounts);
  const selectedAccounts = useStore((s) => s.selectedAccounts);
  const templateItems = useTemplateStore((s) => s.items);
  const templatesLoaded = useTemplateStore((s) => s.loaded);
  const { go, set } = useStore.getState();
  return useMemo(() => {
    const activeProject = projects.find((p) => p.id === projectId) ?? projects[0];
    const ocDisabled = profileUnavailable(profiles, "opencode") ?? undefined;
    const lang = kasaLang();
    const launchTpl = (tpl: (typeof templateItems)[number], target: LaunchTarget, accountId: string | null) => {
      void launchTemplate(tpl, target, { accountId }).catch((e: Error) =>
        useStore.getState().set({ notice: e.message || t("Şablon açılamadı", "Could not open template") }));
    };
    const tplCmd = (tpl: (typeof templateItems)[number], target: LaunchTarget, whereText: string) => {
      const role = tpl.role ? `[${sablonRolEtiket(tpl.role, lang)}] ` : "";
      const acc = templateAccountFor(tpl.profile, accounts, selectedAccounts, lang);
      const blocked = sablonProfilEngeli(tpl.profile, profiles, lang, tpl.role) ?? acc.blocked
        ?? (target.kind === "project" ? (() => {
          const p = projects.find((x) => x.id === target.projectId);
          return p ? launchBlockReason(p) : null;
        })() : null);
      return {
        id: `tp.${tpl.where}.${tpl.id}`, label: `${role}${tpl.label} — ${whereText}`, hint: sablonPaletHint(lang),
        disabled: blocked ?? undefined, run: () => launchTpl(tpl, target, acc.accountId),
      };
    };
    const cmds: Command[] = [
      { id: "v.home", label: t("Ana ekran", "Home"), run: () => go("home") },
      { id: "v.terminals", label: t("Ajanlar ve terminaller", "Agents and terminals"), run: () => go("terminals") },
      { id: "v.projects", label: t("Projeler", "Projects"), run: () => go("projects") },
      ...PANELS.filter((p) => p.route.view === "panel").map((p) => ({
        id: `panel.${p.id}`, label: `Panel · ${p.title}`, run: () => go("panel", { panelId: p.id }),
      })),
      { id: "a.claude", label: t("Claude başlat · şef olarak", "Start Claude · as chief"), run: () => launch("claude", { kind: "chief" }) },
      { id: "a.agy", label: t("Antigravity başlat · şef olarak", "Start Antigravity · as chief"), run: () => launch("agy", { kind: "chief" }) },
      { id: "a.opencode", label: t("OpenCode başlat · şef olarak", "Start OpenCode · as chief"), disabled: ocDisabled, run: () => launch("opencode", { kind: "chief" }) },
      { id: "a.pwsh", label: t("PowerShell başlat · şef olarak", "Start PowerShell · as chief"), run: () => launch("pwsh", { kind: "chief" }) },
      ...(activeProject ? [
        ...([["claude", "Claude"], ["agy", "Antigravity"], ["opencode", "OpenCode"], ["pwsh", "PowerShell"]] as const).map(([profile, name]) => ({
          id: `ap.${profile}`, label: `${name} başlat · ${activeProject.name}`,
          disabled: launchBlockReason(activeProject) ?? (profile === "opencode" ? ocDisabled : undefined),
          run: () => launch(profile, { kind: "project", projectId: activeProject.id }),
        })),
      ] : []),
      ...(templatesLoaded ? [
        ...templateItems.filter((t) => t.where === "chief")
          .map((t) => tplCmd(t, { kind: "chief" }, sablonSefKlasoru(lang))),
        ...(activeProject ? templateItems.filter((t) => t.where === "project")
          .map((t) => tplCmd(t, { kind: "project", projectId: activeProject.id }, activeProject.name)) : []),
      ] : []),
      { id: "v.chiefs", label: t("Şefler", "Chiefs"), run: () => go("chiefs") },
      { id: "v.sohbet", label: t("Sohbet Geçmişi", "Chat history"), run: () => go("sohbet") },
      { id: "v.routines", label: t("Rutinler", "Routines"), run: () => go("routines") },
      { id: "v.settings", label: t("Ayarlar", "Settings"), run: () => go("settings") },
      { id: "note", label: t("Hızlı not al (Vault inbox)", "Quick note (vault inbox)"), run: () => set({ paletteOpen: false, noteOpen: true }) },
      { id: "handoff", label: t("Devir notunu göster", "Show handoff note"),
        run: () => {
          set({ asideOpen: true });
          if (activeProject) go("project", { projectId: activeProject.id });
          else go("projects");
        } },
      { id: "launch", label: t("Ajan başlat…", "Start agent…"), hint: comboOf("terminal.new"), run: () => set({ paletteOpen: false, launchOpen: true }) },
      { id: "browser.open", label: t("Tarayıcı sekmesi aç", "Open browser tab"), run: () => { openBrowserPage("", { newTab: true }); } },
      { id: "browser.incognito", label: t("Kayıtsız tarayıcı sekmesi aç", "Open private browser tab"), run: () => { openBrowserPage("", { incognito: true, newTab: true }); } },
      { id: "browser.history", label: t("Tarayıcı geçmişi", "Browser history"), run: () => set({ paletteOpen: false, browserHistoryOpen: true }) },
      { id: "aside", label: asideOpen ? t("Yan sütunu gizle", "Hide sidebar") : t("Yan sütunu göster", "Show sidebar"), hint: comboOf("aside"),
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
        label: `Sayfaya git · ${p.incognito ? t("Kayıtsız sekme", "Private tab") : (p.title || p.url || t("Tarayıcı", "Browser"))}`,
        run: () => go("terminals", { terminalId: paneIdForPage(p.id) }),
      }));
    return cmds;
  }, [projects, terminals, browserPages, projectId, asideOpen, profiles, accounts, selectedAccounts, templateItems,
      templatesLoaded, go, set]);
}

export function Palette() {
  const open = useStore((s) => s.paletteOpen);
  useEffect(() => {
    if (!open) return;
    // B7: ilk okuma başarısız olduysa palet yeniden açılışta zorla yeniden dener
    void (useTemplateStore.getState().failed ? loadTemplates(true) : loadTemplates());
  }, [open]);
  const close = () => useStore.getState().set({ paletteOpen: false });
  return (
    <Dialog open={open} onClose={close} title={t("Komut paleti", "Command palette")} hideTitle className="palette">
      <PaletteBody />
    </Dialog>
  );
}

/** #14: palet sorgusunu birleşik küresel aramada arar (gecikmeli; eski yanıt yenisini ezmez). */
function useGlobalHits(query: string, tab: AramaTab): {
  results: SearchGlobalResult[]; counts: Record<string, number>; more: boolean; indexing: boolean;
} {
  const [res, setRes] = useState<{
    key: string; results: SearchGlobalResult[]; counts: Record<string, number>; more: boolean; indexing: boolean;
  }>({ key: "", results: [], counts: {}, more: false, indexing: false });
  const ok = globalSearchQueryOk(query);
  const key = `${query}\u0000${tab}`;
  useEffect(() => {
    if (!ok) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      const params: SearchGlobalParams = { query, limit: GLOBAL_SEARCH_LIMIT };
      if (tab !== "all") params.kind = tab;
      client.request("search.global", params)
        .then((r) => {
          if (!cancelled) {
            setRes({
              key, results: Array.isArray(r?.results) ? r.results : [],
              counts: r?.counts && typeof r.counts === "object" ? r.counts : {},
              more: Boolean(r?.more), indexing: Boolean(r?.indexing),
            });
          }
        })
        .catch(() => { if (!cancelled) setRes({ key, results: [], counts: {}, more: false, indexing: false }); });
    }, GLOBAL_SEARCH_DEBOUNCE_MS);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [query, tab, ok, key]);
  return ok && res.key === key ? res : { results: [], counts: {}, more: false, indexing: false };
}

function PaletteBody() {
  const copy = useMemo(() => aramaCopy(), []);
  const commands = useCommands();
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<AramaTab>("all");
  const global = useGlobalHits(query, tab);
  const [index, setIndex] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);
  const ran = useRef(false);
  const filtered = useMemo(() => fuzzyFilter(commands, query, (c) => c.label), [commands, query]);
  const showGlobal = globalSearchQueryOk(query);
  const executeResult = (r: SearchGlobalResult) => {
    const act = resultAction(r);
    const st = useStore.getState();
    if (!act) return;
    if (act.kind === "history") {
      st.set({ historySession: act.sessionId, historySeq: act.seq });
    } else if (act.kind === "sohbet") {
      st.set({ sohbetTarget: { sessionId: act.sessionId, idx: act.idx } });
      st.go("sohbet");
    } else if (act.kind === "project") {
      st.go("project", { projectId: act.projectId });
    } else if (act.kind === "template") {
      const tpl = useTemplateStore.getState().items.find((t) => t.id === act.templateId);
      const cmd = tpl ? commands.find((c) => c.id === `tp.${tpl.where}.${tpl.id}`) : undefined;
      if (cmd && !cmd.disabled) cmd.run();
      else st.set({ notice: copy.sablonUygunYok });
    }
  };
  const globalCmds: Command[] = showGlobal ? global.results.map((r) => ({
    id: `g.${r.id}`, label: globalResultTitle(r), hint: globalResultHint(r) || undefined, res: r,
    run: () => executeResult(r),
  })) : [];
  const cmdShown = filtered.slice(0, PALETTE_CAP);
  const shown = [...globalCmds, ...cmdShown];
  const firstCommand = globalCmds.length;
  const active = Math.min(index, Math.max(0, shown.length - 1));
  const activeId = shown[active] ? `pc-${shown[active].id}` : undefined;
  const globalTotal = tabCount(tab, global.counts);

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
        aria-activedescendant={activeId} aria-label={t("Komut ara", "Search commands")}
        placeholder={copy.yerTutucu} value={query}
        onChange={(e) => {
          const next = e.target.value;
          setQuery(next);
          setIndex(0);
          if (!next.trim()) setTab("all");
        }}
        onKeyDown={onKey}
      />
      {showGlobal && (
        <div className="palette-tabs" role="tablist" aria-label={copy.kategoriEtiket}>
          {ARAMA_TABS.map((k) => (
            <button key={k} type="button" role="tab" className="palette-tab" data-kind={k}
              aria-selected={tab === k} aria-controls="palette-list"
              onClick={() => { setTab(k); setIndex(0); }}>
              <span>{copy.sekmeler[k]}</span>
              <span className="palette-tab-count">{tabCount(k, global.counts)}</span>
            </button>
          ))}
        </div>
      )}
      <div ref={listRef} id="palette-list" className="palette-list" role="listbox" aria-label="Komutlar">
        <SlideMarker selector='.palette-item[aria-selected="true"]' active={active} className="palette-marker" />
        {shown.map((c, i) => (
          <Fragment key={c.id}>
            {showGlobal && i === 0 && firstCommand > 0 && (
              <div className="palette-section meta faint" role="presentation">
                {copy.sonuclar}{global.indexing ? ` · ${copy.dizinleniyor}` : ""}
              </div>
            )}
            {showGlobal && i === firstCommand && firstCommand > 0 && (
              <div className="palette-section meta faint" role="presentation">{copy.komutlar}</div>
            )}
            {c.res ? (
              <div id={`pc-${c.id}`} role="option" tabIndex={-1} className="palette-item palette-hist"
                aria-selected={i === active} onMouseMove={() => setIndex(i)} onClick={() => runCommand(c)}>
                <span className="palette-hist-text">
                  <span className="palette-hist-title">
                    {c.res.provider && <ProviderBadge provider={c.res.provider} />}
                    <span className="palette-kind" data-kind={c.res.kind}>{copy.sonucTur[c.res.kind]}</span>
                    <span className="palette-hist-name">{c.label}</span>
                  </span>
                  {c.res.subtitle && <span className="meta faint palette-hist-sub">{c.res.subtitle}</span>}
                  <Snippet parts={c.res.snippet} />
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
      {shown.length === 0 && (
        <div className="empty palette-item" role="status">{showGlobal ? copy.sonucYok : copy.komutYok}</div>
      )}
      {showGlobal && global.more && (
        <div className="meta faint palette-item" role="status">
          {copy.dahaFazla(global.results.length, Math.max(globalTotal, global.results.length))}
        </div>
      )}
      {filtered.length > PALETTE_CAP && (
        <div className="meta faint palette-item" role="status">{shown.length} / {filtered.length} komut gösteriliyor · daraltmak için yaz</div>
      )}
    </>
  );
}
