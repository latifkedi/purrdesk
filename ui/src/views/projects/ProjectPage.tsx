// Proje çalışma alanı: sol 320 px sütun (devir özeti, git durumu, son 5 karar) + sağda projenin terminalleri.
// Vault/git metinleri yalnız React metin düğümü olarak basılır; HTML yorumlanmaz.
import { FolderSearch, Pencil, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { client } from "../../app/connection";
import { AccountBadge } from "../../components/AccountBadge";
import { HistoryList } from "../../components/History";
import { ObsidianButton } from "../../components/ObsidianButton";
import { VaultWriteDialog } from "../../components/VaultWriteDialog";
import { WorktreeSection } from "../../components/Worktrees";
import { TR } from "../../metin/tr";
import { AGENTS, LaunchButton, LaunchPanel, useLauncher } from "../../components/Launch";
import { Dot, WorkerText, EmptyState, Icon, stepIndexByKey } from "../../components/ui";
import { SlideMarker } from "../../components/SlideMarker";
import { accountLabelForTerminal } from "../../lib/accounts";
import { terminalAgentDot } from "../../lib/agents";
import type { GitStatus, Handoff, Project, Terminal, VaultEditParams } from "../../lib/protocol.gen";
import { pickMounted } from "../../lib/keepAlive";
import { projectNote } from "../../lib/obsidian";
import { workerStale } from "../../lib/projects";
import { revealTab, wheelTabs } from "../../lib/tabStrip";
import { isAnyOverlayOpen, useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { comboOf, eventCombo, resolveShortcut } from "../../lib/shortcuts";
import { isCloseConfirmOpen, requestTerminalClose } from "../../terminal/closeGuard";
import { TerminalCloseDialog } from "../../terminal/TerminalCloseDialog";
import { TerminalView } from "../../terminal/TerminalView";
import { KEEP_ALIVE } from "../terminals/Terminals";
import { PinControl } from "./Projects";
import { t, t as L } from "../../lib/dil";
import { ChatPane, ChatToggle } from "../../terminal/ChatPane";
import { chatViewEnabled, onChatPanesChange, openChatPanes } from "../../terminal/chatView";

const LONG_HANDOFF_CHARS = 280;

/** Yazılan "sıradaki adım" taslakları (proje kimliği → metin): başka sayfaya geçince ya da yan sütun gizlenince kaybolmaz. */
const nextDrafts = new Map<string, string>();

/**
 * Kutu gövdesi: kendi içinde dikey kayar (sınırlı yükseklik), taşıyorsa "Tamamını gör" sınırı genişletir.
 * Her kutu aynı mantığı kullanır (Devir özeti, Son kararlar). Kaydırma zinciri açık (overscroll auto): gövdenin ucuna
 * gelince tekerlek yan sütunu/sayfayı kaydırır, iç içe kaydırma tuzağı olmaz.
 */
function BoxBody({ children, long = false, label }: { children: ReactNode; long?: boolean; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);
  const measure = useCallback(() => {
    const el = ref.current;
    if (el && !expanded) setOverflowing(el.scrollHeight - el.clientHeight > 1);
  }, [expanded]);
  useLayoutEffect(() => {
    measure();
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [measure, children]);
  const toggle = long || overflowing || expanded;
  return (
    <>
      <div ref={ref} className="box-body" data-expanded={expanded} tabIndex={toggle ? 0 : undefined}
        role={toggle ? "group" : undefined} aria-label={toggle ? label : undefined}>
        {children}
      </div>
      {toggle && (
        <div>
          <button type="button" className="btn" data-variant="ghost" aria-expanded={expanded}
            onClick={() => setExpanded((e) => !e)}>
            {expanded ? t("Daralt", "Show less") : t("Tamamını gör", "See all")}
          </button>
        </div>
      )}
    </>
  );
}

function HandoffBox({
  project, handoff, loading, error, onRetry,
}: {
  project: Project; handoff: Handoff | null | undefined; loading: boolean; error: string; onRetry(): void;
}) {
  const [edit, setEdit] = useState<VaultEditParams | null>(null);
  const [nextDraft, setNextDraft] = useState<string | null>(() => nextDrafts.get(project.id) ?? null);
  const closeDraft = () => { nextDrafts.delete(project.id); setNextDraft(null); };
  const now = useNow();
  const fields: [string, string][] = handoff ? [
    [t("Aktif hedef", "Active goal"), handoff.active_goal ?? ""],
    [t("Son adım", "Last step"), handoff.last_step ?? ""],
    [t("Sıradaki adım", "Next step"), handoff.next_step ?? ""],
    [t("Açık soru", "Open question"), handoff.open_question ?? ""],
  ].filter(([, v]) => v.trim().length > 0) as [string, string][] : [];
  const nextStep = (!loading || handoff) && handoff?.next_step?.trim() ? handoff.next_step : "";
  const raw = handoff?.raw?.trim() ?? "";
  const totalLen = fields.reduce((acc, [, v]) => acc + v.length, 0) + (fields.length === 0 ? raw.length : 0);
  const isLong = totalLen > LONG_HANDOFF_CHARS;

  return (
    <section className="box" aria-label={t("Devir özeti", "Handoff summary")}>
      <div className="row">
        <h2 className="section-label">{t("Devir özeti", "Handoff summary")}</h2>
        {project.updated && <span className="meta faint">{project.updated}</span>}
        {/* Satırın ortasında asılı kalıyordu; kutunun başlığında, sağ uçta durur. */}
        {nextStep && nextDraft === null && (
          <button type="button" className="btn vw-inline box-edit" data-variant="ghost" onClick={() => setNextDraft(nextStep)}
            title={t("Sıradaki adımı düzenle", "Edit the next step")}>
            <Icon as={Pencil} size={13} />{TR.yazma.duzenle}
          </button>
        )}
      </div>

      {loading && !handoff && (
        <div className="skeleton" aria-busy="true" aria-label={t("Devir yükleniyor", "Loading handoff")}><i /><i /><i /></div>
      )}

      {!loading && error && !handoff && (
        <div className="stack" role="alert">
          <span className="meta error-text">{error}</span>
          <div><button type="button" className="btn" onClick={onRetry}>{t("Yeniden dene", "Try again")}</button></div>
        </div>
      )}

      {(!loading || handoff) && (fields.length > 0 || raw) && (
        <BoxBody long={isLong} label={t("Devir özeti (kaydırılabilir)", "Handoff summary (scrollable)")}>
        {fields.length > 0 ? (
        <dl className="kv">
          {fields.map(([k, v]) => (
            <div key={k} className="kv-pair">
              <dt>{k}</dt>
              <dd>
                <p className="long-text">{v}</p>
              </dd>
            </div>
          ))}
        </dl>
        ) : (
        <p className="long-text">{raw}</p>
        )}
        </BoxBody>
      )}
      {(!loading || handoff) && fields.length === 0 && !raw && !error && <span className="faint">{t("Devir notu yok", "No handoff note")}</span>}

      {nextDraft !== null && (
        <div className="stack vw-edit">
          <label className="section-label" htmlFor="vw-next">{TR.yazma.siradakiEtiket}</label>
          <textarea id="vw-next" className="input" rows={3} maxLength={2000} value={nextDraft}
            onChange={(e) => { nextDrafts.set(project.id, e.target.value); setNextDraft(e.target.value); }} />
          <div className="row">
            <button type="button" className="btn" data-variant="primary" disabled={!nextDraft.trim()}
              onClick={() => setEdit({ kind: "handoff.next_step", project_id: project.id, value: nextDraft })}>{TR.yazma.onizle}</button>
            <button type="button" className="btn" data-variant="ghost" onClick={closeDraft}>{TR.yazma.vazgec}</button>
          </div>
        </div>
      )}

      {project.workers.length > 0 && (
        <div className="proj-workers">
          <span className="section-label">{t("Şu an çalışan", "Working now")}</span>
          {project.workers.map((w) => (
            <span key={w.text} className="worker-line" data-stale={workerStale(w, now)} title={w.text}>
              <Dot tone={workerStale(w, now) ? "gray" : "green"} />
              <WorkerText text={w.text} now={now} />
              {workerStale(w, now) && <span className="stale-tag">{t("eski (>2sa)", "old (>2h)")}</span>}
              {workerStale(w, now) && (
                <button type="button" className="btn vw-inline" data-variant="ghost" title={TR.yazma.silBaslik}
                  aria-label={`${TR.yazma.sil}: ${w.text}`}
                  onClick={() => setEdit({ kind: "worker.remove", project_id: project.id, target: w.text })}>{TR.yazma.sil}</button>
              )}
            </span>
          ))}
        </div>
      )}
      <VaultWriteDialog edit={edit} onClose={() => setEdit(null)}
        onDone={() => {
          // Yazma sürerken pencere kapanıp taslak değiştirildiyse yeni metin kalır.
          if (edit?.kind === "handoff.next_step" && (nextDrafts.get(project.id) ?? edit.value) === edit.value) closeDraft();
        }} />
    </section>
  );
}

function GitBox({ projectId, git }: { projectId: string; git: GitStatus | null | undefined }) {
  return (
    <section className="box" aria-label={t("Git durumu", "Git status")}>
      <h2 className="section-label">{t("Git durumu", "Git status")}</h2>
      {!git ? (
        <span className="faint">{t("Git bilgisi yok", "No git info")}</span>
      ) : (
        <>
          <dl className="kv">
            <dt>{t("Dal", "Branch")}</dt><dd className="mono">{git.detached ? t("ayrık HEAD", "detached HEAD") : (git.branch ?? "?")}</dd>
            <dt>{t("İleri / geri", "Forward / back")}</dt><dd>{git.ahead} / {git.behind}</dd>
            <dt>{t("Değişen dosya", "Changed files")}</dt><dd>{git.changed}</dd>
          </dl>
          <WorktreeSection key={projectId} projectId={projectId} git={git} />
        </>
      )}
    </section>
  );
}

function DecisionsBox({ decisions }: { decisions: string[] }) {
  const recent = decisions.slice(-5);
  return (
    <section className="box" aria-label={t("Son kararlar", "Recent decisions")}>
      <h2 className="section-label">{t("Son kararlar", "Recent decisions")}</h2>
      {recent.length === 0 ? (
        <span className="faint">{t("Karar kaydı yok", "No decisions recorded")}</span>
      ) : (
        <BoxBody label={t("Son kararlar (kaydırılabilir)", "Recent decisions (scrollable)")}>
          <ul className="dec-list">
            {recent.map((d, idx) => (
              <li key={`${idx}-${d.slice(0, 24)}`} className="dec-item meta">{d}</li>
            ))}
          </ul>
        </BoxBody>
      )}
    </section>
  );
}

function ProjectTerminals({
  project, terminals, activeId, stageVisible, onSelect,
}: {
  project: Project; terminals: Terminal[]; activeId: string | null; stageVisible: boolean; onSelect(id: string): void;
}) {
  const go = useStore((s) => s.go);
  const agents = useStore((s) => s.agents);
  const accounts = useStore((s) => s.accounts);
  const recent = useStore((s) => s.recentProjectTerms);
  const touchProjectTerm = useStore((s) => s.touchProjectTerm);
  const launcher = useLauncher({ stay: true });
  const chatOn = useStore((s) => chatViewEnabled(s.settings));
  const [chatIds, setChatIds] = useState<ReadonlySet<string>>(() => new Set(openChatPanes));
  useEffect(() => onChatPanesChange(() => setChatIds(new Set(openChatPanes))), []);
  const setChat = (tid: string, on: boolean) => {
    if (on) openChatPanes.add(tid); else openChatPanes.delete(tid);
    setChatIds(new Set(openChatPanes));
  };
  const hasFolder = Boolean(project.folder?.trim());
  const target = { kind: "project", projectId: project.id } as const;
  const current = terminals.find((t) => t.id === activeId) ?? terminals[0] ?? null;
  // Yalnız etkin terminal ve son kullanılanlar (en çok KEEP_ALIVE) bağlı kalır; gerisi sökülür, dönünce daemon tamponundan gelir.
  const validIds = useMemo(() => terminals.map((t) => t.id), [terminals]);
  const currentId = current?.id ?? null;
  const mounted = useMemo(
    () => pickMounted(validIds, currentId, recent, KEEP_ALIVE),
    [validIds, currentId, recent],
  );
  useEffect(() => {
    if (currentId) touchProjectTerm(currentId, validIds, KEEP_ALIVE);
  }, [currentId, validIds, touchProjectTerm]);

  const stripRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const list = stripRef.current;
    const box = list?.querySelector<HTMLElement>('.tab-wrap[data-active="true"]');
    if (list && box) revealTab(list, box);
  }, [currentId, terminals.length]);

  const closeProjectTerm = useCallback((t: Terminal) => {
    requestTerminalClose([t.id], { labels: new Map([[t.id, t.title || "Terminal"]]) });
  }, []);

  useEffect(() => {
    if (!stageVisible || !current) return;
    const onKey = (e: KeyboardEvent) => {
      const combo = eventCombo(e);
      const isCtrlW = combo === "Ctrl+W";
      const hit = combo ? resolveShortcut(combo) : null;
      const s = useStore.getState();
      const chatKey = hit?.id === "chat.toggle" && chatOn;
      if ((!isCtrlW && hit?.id !== "terminal.close" && !chatKey) || isAnyOverlayOpen(s) || s.quitConfirmOpen || isCloseConfirmOpen()) return;
      e.preventDefault();
      if (chatKey) { setChat(current.id, !openChatPanes.has(current.id)); return; }
      closeProjectTerm(current);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stageVisible, current, closeProjectTerm, chatOn]);

  if (!current) {
    if (!hasFolder) {
      return (
        <section className="proj-term" aria-label={t("Proje terminalleri", "Project terminals")}>
          <div className="proj-term-head">
            <span className="section-label">{L("Terminaller", "Terminals")}</span>
            <span className="meta faint">{t("Açık terminal yok", "No open terminals")}</span>
          </div>
          <div className="proj-term-empty" role="region" aria-label={t("Proje klasörü tanımlı değil", "No project folder set")}>
            <div className="stack" data-testid="proje-klasor-yok">
              <EmptyState
                title={t("Bu proje kartında klasör tanımlı değil", "This project card has no folder")}
                hint={t("Bu projede terminal açmak için proje kartının üst bilgisine (frontmatter) klasör ekle veya şef terminalini kullan.", "To open a terminal in this project, add a folder to the project card's front matter or use the chief terminal.")}
              />
              <div>
                <button
                  type="button"
                  className="btn"
                  data-variant="primary"
                  onClick={() => { useStore.getState().set({ launchTarget: { kind: "chief" } }); go("terminals"); }}
                >
                  {t("Şef terminaline git", "Go to the chief terminal")}
                </button>
              </div>
            </div>
          </div>
        </section>
      );
    }
    return (
      <section className="proj-term" aria-label={t("Proje terminalleri", "Project terminals")}>
        <div className="proj-term-head">
          <span className="section-label">{L("Terminaller", "Terminals")}</span>
          <span className="meta faint">{t("Açık terminal yok", "No open terminals")}</span>
        </div>
        <div className="proj-term-empty" role="region" aria-label={t("Bu projede ajan aç", "Open an agent in this project")}>
          <LaunchPanel fixed={target} stay onOpened={(t) => onSelect(t.id)} />
        </div>
      </section>
    );
  }

  return (
    <section className="proj-term" aria-label={t("Proje terminalleri", "Project terminals")}>
      <div className="proj-term-head">
        <div className="tabs" role="tablist" ref={stripRef} onWheel={wheelTabs} aria-label={t("Proje terminal sekmeleri", "Project terminal tabs")}>
          <SlideMarker selector='.tab-wrap[data-active="true"]' active={current.id} className="tab-ind" />
          {terminals.map((t, ti) => {
            const dot = terminalAgentDot(t, agents);
            const fullTitle = (!t.hidden && t.title_full) ? t.title_full : t.title;
            return (
              <div key={t.id} className="tab-wrap" data-active={t.id === current.id}>
                <button type="button" role="tab" className="tab" aria-selected={t.id === current.id}
                  aria-controls="proj-term-stage" tabIndex={t.id === current.id ? 0 : -1}
                  title={fullTitle}
                  onClick={() => onSelect(t.id)}
                  onKeyDown={(e) => {
                    const next = stepIndexByKey(e.key, ti, terminals.length);
                    if (next === null) return;
                    e.preventDefault();
                    onSelect(terminals[next].id);
                    e.currentTarget.closest('[role="tablist"]')?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
                  }}
                  onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); closeProjectTerm(t); } }}>
                  <Dot tone={dot.tone} pulse={dot.pulse} shape={dot.shape} />
                  <span className="tab-label">{t.title}</span>
                  <AccountBadge label={accountLabelForTerminal(t, accounts)} />
                </button>
                <button type="button" className="tab-close" aria-label={L(`${t.title} terminalini kapat`, `Close terminal ${t.title}`)}
                  onClick={() => closeProjectTerm(t)}>
                  <Icon as={X} size={12} />
                </button>
              </div>
            );
          })}
        </div>
        <div className="pane-tools" role="region" aria-label={t("Bu projede ajan aç", "Open an agent in this project")}>
          {hasFolder && AGENTS.map((a) => (
            <LaunchButton key={a.profile} agent={a} target={target} launcher={launcher} variant="chip"
              onOpened={(t) => onSelect(t.id)} />
          ))}
          <button type="button" className="btn" data-variant="ghost"
            onClick={() => go("terminals", { terminalId: current.id })}>
            {t("Tüm terminaller", "All terminals")}
          </button>
        </div>
      </div>
      {launcher.error && <div className="view-pad"><span className="meta error-text" role="alert">{launcher.error}</span></div>}
      <div className="proj-term-stage" id="proj-term-stage" role="tabpanel">
        {terminals.filter((t) => mounted.includes(t.id)).map((t) => (
          <TerminalView key={t.id} id={t.id} visible={stageVisible && t.id === current.id}
            focused={stageVisible && t.id === current.id && !(chatOn && chatIds.has(t.id))}
            ended={t.status === "exited" ? { code: t.exit_code ?? null } : null} />
        ))}
        {/* Deneysel sohbet görünümü proje sayfasındaki terminalde de açılır (Terminaller sayfasıyla aynı seçim). */}
        {chatOn && stageVisible && chatIds.has(current.id) && <ChatPane key={current.id} terminalId={current.id} onShowTerminal={() => setChat(current.id, false)} />}
        {chatOn && stageVisible && !chatIds.has(current.id) && <ChatToggle terminalId={current.id} onOpen={() => setChat(current.id, true)} />}
      </div>
      <TerminalCloseDialog />
    </section>
  );
}

export function ProjectPage() {
  const project = useStore((s) => s.projects.find((p) => p.id === s.projectId));
  const detail = useStore((s) => (s.projectId ? s.details[s.projectId] : undefined));
  const terminals = useStore((s) => s.terminals);
  const storeTermId = useStore((s) => s.terminalId);
  const asideOpen = useStore((s) => s.asideOpen);
  const set = useStore((s) => s.set);

  const [fetchState, setFetchState] = useState<{ id: string; error: string; done: boolean }>({
    id: "", error: "", done: false,
  });
  const [retryKey, setRetryKey] = useState(0);
  // Anlık görüntü ayrıntı taşımaz: kopukken değişen devir/git bilgisi yeniden bağlanınca istenir.
  const snapshotSeq = useStore((s) => s.snapshotSeq);
  const [localTermId, setLocalTermId] = useState<string | null>(null);
  const [tab, setTab] = useState<"work" | "history">("work");

  const id = project?.id ?? "";
  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    client.request("project.get", { project_id: id })
      .then((d) => {
        if (cancelled) return;
        useStore.getState().pushEvent("project.updated", d);
        setFetchState({ id, error: "", done: true });
      })
      .catch((e: Error) => {
        if (cancelled) return;
        setFetchState({ id, error: e.message || t("Proje ayrıntısı alınamadı", "Could not load project details"), done: true });
      });
    return () => { cancelled = true; };
  }, [id, retryKey, snapshotSeq]);

  const settled = fetchState.id === id && fetchState.done;
  const loading = Boolean(id && !detail && !settled);
  const loadError = settled ? fetchState.error : "";
  const onRetry = () => {
    setFetchState({ id, error: "", done: false });
    setRetryKey((k) => k + 1);
  };

  if (!project) {
    return <div className="view-pad"><EmptyState icon={FolderSearch} title={t("Proje bulunamadı", "Project not found")} hint={t("Proje listesinden yeniden seç.", "Pick it again from the project list.")} /></div>;
  }

  const description = project.description?.trim() ?? "";
  const onViewTabKey = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    const next = stepIndexByKey(e.key, idx, 2);
    if (next === null) return;
    e.preventDefault();
    setTab(next === 0 ? "work" : "history");
    e.currentTarget.closest('[role="tablist"]')?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };
  const projectTerms = terminals.filter((t) => t.project_id === project.id);
  const activeTermId =
    (storeTermId && projectTerms.some((t) => t.id === storeTermId) ? storeTermId : null) ??
    (localTermId && projectTerms.some((t) => t.id === localTermId) ? localTermId : null) ??
    projectTerms[0]?.id ?? null;

  return (
    <div className="view-pad proj-page">
      <div className="page-head">
        <div className="proj-title-wrap">
          <h1 className="page-title" title={project.name}>{project.name}</h1>
          <p className="meta">
            {[project.phase, project.status].filter(Boolean).join(" · ") || t("Durum yok", "No status")}
            {project.next_action ? ` · ${project.next_action}` : ""}
          </p>
          {description
            ? <p className="proj-desc" data-testid="proje-aciklama">{description}</p>
            : <p className="proj-desc faint" data-testid="proje-aciklama-yok">{t("Açıklama yok", "No description")}</p>}
        </div>
        <div className="proj-head-actions">
          <div className="tabs proj-tabs" role="tablist" aria-label={t("Proje görünümü", "Project view")}>
            <SlideMarker selector='.tab[aria-selected="true"]' active={tab} className="tab-ind" />
            <button type="button" role="tab" className="tab" aria-selected={tab === "work"}
              aria-controls="proj-workspace-panel" tabIndex={tab === "work" ? 0 : -1}
              onClick={() => setTab("work")} onKeyDown={(e) => onViewTabKey(e, 0)}>
              {t("Çalışma alanı", "Workspace")}
            </button>
            <button type="button" role="tab" className="tab" aria-selected={tab === "history"}
              aria-controls="proj-history-panel" tabIndex={tab === "history" ? 0 : -1}
              onClick={() => setTab("history")} onKeyDown={(e) => onViewTabKey(e, 1)}>
              {t("Geçmiş", "History")}
            </button>
          </div>
          <button type="button" className="btn" onClick={() => set({ asideOpen: !asideOpen })}
            aria-pressed={asideOpen} aria-label={asideOpen ? t("Yan sütunu gizle", "Hide sidebar") : t("Yan sütunu göster", "Show sidebar")}>
            {asideOpen ? t("Yan sütunu gizle", "Hide sidebar") : t("Yan sütunu göster", "Show sidebar")}
            {comboOf("aside") && <span className="kbd">{comboOf("aside")}</span>}
          </button>
          <ObsidianButton note={projectNote(project)} label={t("Obsidian'da aç", "Open in Obsidian")} />
          <PinControl key={project.id} project={project} />
        </div>
      </div>

      {/* key: proje değişince önceki projenin oturumları ve sayfa sırası yeni projeye taşınmasın. */}
      {tab === "history" && <div className="proj-history" id="proj-history-panel" role="tabpanel"><HistoryList key={project.id} projectId={project.id} /></div>}
      <div className="proj-workspace" id="proj-workspace-panel" role="tabpanel" data-aside={asideOpen} hidden={tab === "history"}>
        {asideOpen && (
          <aside className="proj-aside" aria-label={t("Proje bağlamı", "Project context")}>
            {/* key: proje değişince yazılmakta olan "sıradaki adım" taslağı yeni projenin kartına yazılmasın. */}
            <HandoffBox key={project.id} project={project} handoff={detail?.handoff} loading={loading}
              error={loadError} onRetry={onRetry} />
            <GitBox projectId={project.id} git={detail?.git} />
            <DecisionsBox decisions={detail?.decisions ?? []} />
          </aside>
        )}
        {/* key: bir projede çıkan açma hatası öbür projenin terminalleri üstünde kalmasın. */}
        <ProjectTerminals key={project.id} project={project} terminals={projectTerms}
          activeId={activeTermId} stageVisible={tab === "work"}
          onSelect={(tid) => { setLocalTermId(tid); set({ terminalId: tid }); }} />
      </div>
    </div>
  );
}
