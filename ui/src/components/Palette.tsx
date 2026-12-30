// Komut paleti: bulanık komut araması + 0.6.0 #14 küresel arama (tur/oturum/şablon/dosya/alan).
import { SlideMarker } from "./SlideMarker";
import {
  BookOpen, Bot, Clock, Compass, Eye, FileText, FolderKanban, Gauge, Globe, House, LayoutTemplate, ListChecks, MessageSquareText, NotebookPen,
  PanelRight, Settings, SquareTerminal, Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { allBrowserTabs, launchTemplate, openBrowserPage, openTerminal, selectBrowserTab } from "../app/actions";
import { client } from "../app/connection";
import type { AgentProfile } from "../app/actions";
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
import { openSettingsTab, SETTINGS_TABS } from "../lib/settingsTabs";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import type { LaunchTarget } from "../lib/store";
import { ARAMA_TABS, aramaCopy, type AramaTab } from "../metin/arama";
import { sablonEtiket, sablonPaletHint, sablonProfilEngeli, sablonRolEtiket, sablonSefKlasoru } from "../metin/sablon";
import { ProviderBadge, Snippet } from "./History";
import { loadTemplates, templateAccountFor, useTemplateStore } from "./Templates";
import { Dialog, Icon, Kbd } from "./ui";
import { t, t as L, uiLang } from "../lib/dil";

const PALETTE_CAP = 50;
/** `typed`: yalnız yazınca bulunur; boş paletin listesini uzatmaz. */
interface Command { id: string; label: string; typed?: boolean; hint?: string; disabled?: string; res?: SearchGlobalResult; run(): void }

/** Komut kimliğinden grup ve simge. Sorgu boşken liste bu gruplarla başlıklanır; yazınca sıra eşleşme puanınındır. */
type GroupId = "git" | "baslat" | "sablon" | "eylem" | "proje" | "acik";
const GROUPS: readonly { id: GroupId; title: string }[] = [
  { id: "git", title: t("Git", "Go to") },
  { id: "baslat", title: t("Başlat", "Start") },
  { id: "sablon", title: t("Şablonlar", "Templates") },
  { id: "eylem", title: t("Eylemler", "Actions") },
  { id: "acik", title: t("Açık sekmeler", "Open tabs") },
  { id: "proje", title: t("Projeler", "Projects") },
];
const ICONS: Record<string, LucideIcon> = {
  "v.home": House, "v.terminals": SquareTerminal, "v.projects": FolderKanban, "v.chiefs": Users, "v.sohbet": MessageSquareText,
  "v.routines": Clock, "v.settings": Settings, "panel.tasks": ListChecks, "panel.limit": Gauge, note: NotebookPen, handoff: FileText,
  launch: Bot, "browser.open": Globe, "browser.incognito": Eye, "browser.history": BookOpen, aside: PanelRight,
  "a.pwsh": SquareTerminal, "ap.pwsh": SquareTerminal,
};
export function commandGroup(id: string): GroupId {
  const head = id.split(".")[0];
  if (head === "v" || head === "panel" || head === "set") return "git";
  if (head === "a" || head === "ap" || id === "launch") return "baslat";
  if (head === "tp") return "sablon";
  if (head === "p") return "proje";
  if (head === "t" || head === "bp") return "acik";
  return "eylem";
}
const GROUP_ICON: Record<GroupId, LucideIcon> = {
  git: Compass, baslat: Bot, sablon: LayoutTemplate, eylem: Compass, proje: FolderKanban, acik: SquareTerminal,
};
const commandIcon = (id: string): LucideIcon => ICONS[id] ?? (id.startsWith("bp.") ? Globe : id.startsWith("set.") ? Settings : GROUP_ICON[commandGroup(id)]);
/** Gruplar bir arada dursun diye kararlı sıralama (grup içi sıra korunur). */
export function groupCommands<T extends { id: string }>(cmds: readonly T[]): T[] {
  const rank = new Map(GROUPS.map((g, i) => [g.id, i]));
  return [...cmds].sort((x, y) => (rank.get(commandGroup(x.id)) ?? 0) - (rank.get(commandGroup(y.id)) ?? 0));
}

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
    const cxDisabled = profileUnavailable(profiles, "codex") ?? undefined;
    const lang = uiLang();
    const launchTpl = (tpl: (typeof templateItems)[number], target: LaunchTarget, accountId: string | null) => {
      void launchTemplate(tpl, target, { accountId }).catch((e: Error) =>
        useStore.getState().set({ notice: e.message || t("Şablon açılamadı", "Could not open template") }));
    };
    const tplCmd = (tpl: (typeof templateItems)[number], target: LaunchTarget, whereText: string) => {
      const role = tpl.role ? `[${sablonRolEtiket(tpl.role, lang)}] ` : "";
      const acc = templateAccountFor(tpl.profile, accounts, selectedAccounts, lang,
        tpl.where === "project" && target.kind === "project" ? target.projectId : null);
      const blocked = sablonProfilEngeli(tpl.profile, profiles, lang, tpl.role) ?? acc.blocked
        ?? (target.kind === "project" ? (() => {
          const p = projects.find((x) => x.id === target.projectId);
          return p ? launchBlockReason(p) : null;
        })() : null);
      return {
        id: `tp.${tpl.where}.${tpl.id}`, label: `${role}${sablonEtiket(tpl, lang)} — ${whereText}`, hint: sablonPaletHint(lang),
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
      { id: "a.codex", label: t("Codex başlat · şef olarak", "Start Codex · as chief"), disabled: cxDisabled, run: () => launch("codex", { kind: "chief" }) },
      { id: "a.opencode", label: t("OpenCode başlat · şef olarak", "Start OpenCode · as chief"), disabled: ocDisabled, run: () => launch("opencode", { kind: "chief" }) },
      { id: "a.pwsh", label: t("PowerShell başlat · şef olarak", "Start PowerShell · as chief"), run: () => launch("pwsh", { kind: "chief" }) },
      ...(activeProject ? [
        ...([["claude", "Claude"], ["agy", "Antigravity"], ["codex", "Codex"], ["opencode", "OpenCode"], ["pwsh", "PowerShell"]] as const).map(([profile, name]) => ({
          id: `ap.${profile}`, label: t(`${name} başlat · ${activeProject.name}`, `Start ${name} · ${activeProject.name}`),
          disabled: launchBlockReason(activeProject) ?? (profile === "opencode" ? ocDisabled : profile === "codex" ? cxDisabled : undefined),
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
      ...SETTINGS_TABS.map((x) => ({
        id: `set.${x.id}`, label: `${t("Ayarlar", "Settings")} · ${x.label}`, typed: true, run: () => openSettingsTab(x.id),
      })),
      { id: "note", label: t("Hızlı not al (Vault inbox)", "Quick note (vault inbox)"), run: () => set({ paletteOpen: false, noteOpen: true }) },
      { id: "handoff", label: t("Devir notunu göster", "Show handoff note"),
        run: () => {
          set({ asideOpen: true });
          if (activeProject) go("project", { projectId: activeProject.id });
          else go("projects");
        } },
      { id: "launch", label: t("Ajan başlat…", "Start agent…"), hint: comboOf("terminal.new"), run: () => set({ paletteOpen: false, launchOpen: true }) },
      { id: "browser.open", label: t("Tarayıcı sekmesi aç", "Open browser tab"), run: () => { openBrowserPage("", { newTab: true }); } },
      { id: "browser.incognito", label: t("Kayıtsız tarayıcı sekmesi aç", "Open incognito browser tab"), run: () => { openBrowserPage("", { incognito: true, newTab: true }); } },
      { id: "browser.history", label: t("Tarayıcı geçmişi", "Browser history"), run: () => set({ paletteOpen: false, browserHistoryOpen: true }) },
      { id: "aside", label: asideOpen ? t("Yan sütunu gizle", "Hide sidebar") : t("Yan sütunu göster", "Show sidebar"), hint: comboOf("aside"),
        run: () => set({ paletteOpen: false, asideOpen: !asideOpen }) },
    ];
    projects.forEach((p, i) =>
      cmds.push({ id: `p.${p.id}`, label: `${t("Projeye git", "Go to project")} · ${p.name}`, hint: i < 9 ? `Ctrl+${i + 1}` : undefined,
        run: () => go("project", { projectId: p.id }) }));
    terminals.forEach((term) =>
      cmds.push({ id: `t.${term.id}`, label: `${t("Terminale git", "Go to terminal")} · ${term.title}`,
        run: () => go("terminals", { terminalId: term.id, projectId: term.project_id ?? undefined }) }));
    // Bölmenin yalnız önde duran değil bütün web sekmeleri bulunur.
    allBrowserTabs(browserPages).forEach((p) =>
      cmds.push({
        id: `bp.${p.id}`,
        label: `${t("Sayfaya git", "Go to page")} · ${p.incognito ? t("Kayıtsız sekme", "Incognito tab") : (p.title || p.url || t("Tarayıcı", "Browser"))}`,
        run: () => {
          selectBrowserTab(p.id);
          go("terminals", { terminalId: useStore.getState().terminalId ?? undefined }); // zaten öndeyse de palet kapansın
        },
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
  results: SearchGlobalResult[]; counts: Record<string, number>; more: boolean; indexing: boolean; failed: boolean;
} {
  const [res, setRes] = useState<{
    key: string; results: SearchGlobalResult[]; counts: Record<string, number>; more: boolean; indexing: boolean; failed: boolean;
  }>({ key: "", results: [], counts: {}, more: false, indexing: false, failed: false });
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
              more: Boolean(r?.more), indexing: Boolean(r?.indexing), failed: false,
            });
          }
        })
        .catch(() => { if (!cancelled) setRes({ key, results: [], counts: {}, more: false, indexing: false, failed: true }); });
    }, GLOBAL_SEARCH_DEBOUNCE_MS);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [query, tab, ok, key]);
  return ok && res.key === key ? res : { results: [], counts: {}, more: false, indexing: false, failed: false };
}

function PaletteBody() {
  const copy = useMemo(() => aramaCopy(uiLang()), []);
  const commands = useCommands();
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<AramaTab>("all");
  const global = useGlobalHits(query, tab);
  const [picked, setPicked] = useState<string | null>(null); // satır kimliğiyle: geç gelen sonuçlar listeyi kaydırınca seçim değişmez
  const listRef = useRef<HTMLDivElement | null>(null);
  const ran = useRef(false);
  const filtered = useMemo(() => (query.trim() ? fuzzyFilter(commands, query, (c) => c.label) 
    : groupCommands(commands.filter((c) => !c.typed))), [commands, query]);
  const grouped = !query.trim();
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
  const active = Math.max(0, picked === null ? 0 : shown.findIndex((c) => c.id === picked));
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
      setPicked(shown[(active + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length]?.id ?? null);
    } else if (e.key === "Home") {
      e.preventDefault();
      setPicked(null);
    } else if (e.key === "End" && shown.length > 0) {
      e.preventDefault();
      setPicked(shown[shown.length - 1].id);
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
          setPicked(null);
          if (!next.trim()) setTab("all");
        }}
        onKeyDown={onKey}
      />
      {showGlobal && (
        <div className="palette-tabs" role="tablist" aria-label={copy.kategoriEtiket}>
          {ARAMA_TABS.map((k) => (
            <button key={k} type="button" role="tab" className="palette-tab" data-kind={k}
              aria-selected={tab === k} aria-controls="palette-list"
              onClick={() => { setTab(k); setPicked(null); }}>
              <span>{copy.sekmeler[k]}</span>
              <span className="palette-tab-count">{tabCount(k, global.counts)}</span>
            </button>
          ))}
        </div>
      )}
      <div ref={listRef} id="palette-list" className="palette-list" role="listbox" aria-label={t("Komutlar", "Commands")}>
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
            {grouped && !c.res && (i === 0 || commandGroup(shown[i - 1].id) !== commandGroup(c.id)) && (
              <div className="palette-section" role="presentation">{GROUPS.find((g) => g.id === commandGroup(c.id))?.title}</div>
            )}
            {c.res ? (
              <div id={`pc-${c.id}`} role="option" tabIndex={-1} className="palette-item palette-hist"
                aria-selected={i === active} onMouseMove={() => setPicked(c.id)} onClick={() => runCommand(c)}>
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
                onMouseMove={() => setPicked(c.id)} onClick={() => runCommand(c)}>
                <span className="palette-ico" aria-hidden="true"><Icon as={commandIcon(c.id)} size={16} /></span>
                <span className="palette-label">{c.label}</span>
                {c.disabled && <span className="meta faint palette-why">{c.disabled}</span>}
                {c.hint && <Kbd>{c.hint}</Kbd>}
              </div>
            )}
          </Fragment>
        ))}
      </div>
      {shown.length === 0 && (
        <div className="empty palette-item" role="status">{!showGlobal ? copy.komutYok : global.failed ? copy.aramaHatasi : global.indexing ? copy.sonucYokHenuz : copy.sonucYok}</div>
      )}
      {showGlobal && global.more && (
        <div className="meta faint palette-item" role="status">
          {copy.dahaFazla(global.results.length, Math.max(globalTotal, global.results.length))}
        </div>
      )}
      {filtered.length > PALETTE_CAP && (
        <div className="meta faint palette-item" role="status">{L(`${shown.length} / ${filtered.length} komut gösteriliyor · daraltmak için yaz`, `Showing ${shown.length} of ${filtered.length} commands · type to narrow down`)}</div>
      )}
      <div className="palette-foot" aria-hidden="true">
        <span><Kbd>↑</Kbd><Kbd>↓</Kbd> {t("gez", "move")}</span>
        <span><Kbd>Enter</Kbd> {t("aç", "open")}</span>
        <span><Kbd>Esc</Kbd> {t("kapat", "close")}</span>
      </div>
    </>
  );
}
