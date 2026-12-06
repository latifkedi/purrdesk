// Terminal yaşam döngüsü, sekme/bölme düzeni, mühürleme, şablon ve worktree eylemleri.
import { client } from "../connection";
import type { JsonValue, LaunchTemplate, Terminal } from "../../lib/protocol.gen";
import type { ControlError } from "../../lib/socket";
import { useStore } from "../../lib/store";
import type { BrowserPageState, LaunchTarget } from "../../lib/store";
import {
  addPane, currentLayout, focusPane, isPagePane, LAYOUT_KEY, MAX_PANES, nearestTerminalId, paneIdForPage, parseLayout,
  removePane, renameTab, stripEphemeralPanes,
} from "../../terminal/layout";
import type { Layout, SplitDir } from "../../terminal/layout";
import { notifyActionError } from "./errorNotice";

export type AgentProfile = "claude" | "agy" | "codex" | "pwsh";

/**
 * Protokolde şef klasörü alanı yok: `project_id` boşsa "şef olarak aç" sayılır (daemon `chef_dir`'e çözmeli).
 * Bu eşleme tek yerde; daemon alanı gelince yalnız burası değişir.
 */
export function launchParams(
  profile: string,
  target: LaunchTarget,
  worktreeId?: string | null,
  accountId?: string | null,
  hidden?: boolean,
) {
  return {
    profile,
    project_id: target.kind === "project" ? target.projectId : null,
    ...(worktreeId ? { worktree_id: worktreeId } : {}),
    ...(accountId ? { account_id: accountId } : {}),
    ...(hidden ? { hidden: true } : {}),
  };
}

/** P30 (K21): terminali gizli yap / gizliliği kaldır. */
export async function setTerminalHidden(id: string, hidden: boolean): Promise<Terminal> {
  const t = await client.request("terminal.set_hidden", { id, hidden });
  useStore.getState().pushEvent("terminal.updated", t);
  return t;
}

function allAlivePaneIds(s = useStore.getState()): string[] {
  return [...s.terminals.map((t) => t.id), ...s.browserPages.map((p) => paneIdForPage(p.id))];
}

function ephemeralPaneIds(pages: readonly BrowserPageState[]): Set<string> {
  const out = new Set<string>();
  for (const p of pages) {
    if (p.incognito || p.excluded) out.add(paneIdForPage(p.id));
  }
  return out;
}

let lastPersistedLayoutJson: string | null = null;

/** Testler için son saklanan düzen önbelleğini sıfırlar. */
export function resetLayoutPersistCache(): void {
  lastPersistedLayoutJson = null;
}

/** Gösterilen düzen: saklanan kayıt + canlı terminaller ve tarayıcı bölmeleri. */
export function liveLayout(): Layout {
  const s = useStore.getState();
  return currentLayout(s.settings, allAlivePaneIds(s));
}

/**
 * Düzeni bellekte günceller; `incognito` ve `excluded` bölmeleri soyarak `settings.set` ile saklar.
 * Kayıt başarısız olursa düzen bellekte kalır ve kullanıcı bilgilendirilir.
 */
export function commitLayout(next: Layout, opts?: { skipPersist?: boolean; skipPersistIfUnchanged?: boolean }): void {
  const before = useStore.getState();
  const ephemeral = ephemeralPaneIds(before.browserPages);
  const prevPersistedJson = lastPersistedLayoutJson
    ?? JSON.stringify(stripEphemeralPanes(parseLayout(before.settings[LAYOUT_KEY]), ephemeral));
  useStore.setState((s) => ({ settings: { ...s.settings, [LAYOUT_KEY]: next } }));
  syncSelection();
  if (opts?.skipPersist) return;
  const persisted = stripEphemeralPanes(next, ephemeral);
  const json = JSON.stringify(persisted);
  if ((opts?.skipPersistIfUnchanged || ephemeral.size > 0) && json === prevPersistedJson) return;
  lastPersistedLayoutJson = json;
  client.request("settings.set", { key: LAYOUT_KEY, value: persisted as unknown as JsonValue })
    .catch((e) => notifyActionError(e, "Terminal düzeni kaydedilemedi"));
}

/** Seçili terminali, onu içeren sekmenin odağına eşitler (bölme kapanınca/odak değişince görünüm sıçramasın). */
function syncSelection(preferTab?: string): void {
  const s = useStore.getState();
  const tabs = liveLayout().tabs;
  if (tabs.length === 0) {
    if (s.terminalId !== null) useStore.setState({ terminalId: null });
    return;
  }
  const tab = tabs.find((t) => t.panes.includes(s.terminalId ?? "")) ?? tabs.find((t) => t.id === preferTab) ?? tabs[0];
  if (tab && tab.focus !== s.terminalId) useStore.setState({ terminalId: tab.focus });
}

export function hasTerminalAttention(id: string): boolean {
  return useStore.getState().agents.some((a) => a.terminal_id === id && a.attention);
}

/** Odaklanan terminal için daemon'daki dikkat bayrağını temizler (arka plan eşitlemesi; hata sessiz no-op). */
export function focusTerminalAction(id: string): void {
  if (isPagePane(id)) return;
  client.request("terminal.focus", { id }).catch(() => undefined);
}

/** Bölmeye odaklanır; seçili terminal de güncellenir. */
export function focusPaneAction(tabId: string, id: string): void {
  const prevId = useStore.getState().terminalId;
  const live = liveLayout();
  const next = focusPane(live, tabId, id);
  if (next !== live) commitLayout(next, { skipPersistIfUnchanged: isPagePane(id) });
  useStore.setState({ terminalId: id });
  if (!isPagePane(id) && prevId === id && hasTerminalAttention(id)) focusTerminalAction(id);
}

export async function openTerminal(
  profile: string,
  target: LaunchTarget,
  opts?: { stay?: boolean; worktreeId?: string | null; accountId?: string | null; hidden?: boolean },
): Promise<Terminal> {
  const t = await client.request("terminal.open", launchParams(profile, target, opts?.worktreeId, opts?.accountId, opts?.hidden));
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  const cur = useStore.getState();
  const stay = opts?.stay ?? (cur.view === "project" && target.kind === "project" && target.projectId === cur.projectId);
  if (stay) cur.set({ terminalId: t.id, launchOpen: false });
  else cur.go("terminals", { terminalId: t.id });
  return t;
}

/** P27: Mühürle ve kapat (yalnız Claude). Ajan çalışıyorsa daemon bitmesini bekler, sonra devir istemini yazar. */
export async function sealTerminal(id: string): Promise<void> {
  try {
    useStore.getState().pushEvent("terminal.updated", await client.request("terminal.seal", { id }));
  } catch (e) {
    notifyActionError(e, "Mühürlenemedi");
  }
}

export async function cancelSeal(id: string): Promise<void> {
  try {
    useStore.getState().pushEvent("terminal.updated", await client.request("terminal.seal_cancel", { id }));
  } catch (e) {
    if ((e as ControlError).code !== "not_found") {
      notifyActionError(e, "Mühürleme iptal edilemedi");
    }
  }
}

/** Mühürlenen terminalin yerine aynı proje + hesapta yeni (temiz) Claude oturumu açar ve eski sekmeyi kaldırır. */
export async function cleanStart(id: string): Promise<Terminal | null> {
  const old = useStore.getState().terminals.find((t) => t.id === id);
  if (!old) return null;
  const target: LaunchTarget = old.project_id ? { kind: "project", projectId: old.project_id } : { kind: "chief" };
  const t = await openTerminal("claude", target, { worktreeId: old.worktree_id ?? null, accountId: old.account_id ?? null });
  await closeTerminal(id);
  return t;
}

/**
 * Terminali iyimser olarak kapatır: arayüzden ve düzenden hemen kaldırır, arka planda daemon'a bildirir.
 * Daemon hatası (not_found hariç) olursa sekmeyi geri getirmez, yalnız üst çubukta bildirim gösterir.
 */
export async function closeTerminal(id: string): Promise<void> {
  const before = liveLayout();
  const remaining = useStore.getState().terminals.filter((t) => t.id !== id);
  const remainingPages = useStore.getState().browserPages.map((p) => paneIdForPage(p.id));
  const next = removePane(before, id);
  const curId = useStore.getState().terminalId;
  const nextSelected = curId === id
    ? nearestTerminalId(before, id, [...remaining.map((t) => t.id), ...remainingPages])
    : curId;

  useStore.setState({ terminals: remaining, terminalId: nextSelected });
  commitLayout(next);

  try {
    await client.request("terminal.close", { id, force: false });
  } catch (e) {
    if ((e as ControlError).code !== "not_found") {
      notifyActionError(e, "Terminal kapatılamadı");
    }
  }
}

const splitting = new Set<string>();
/** Sekmeyi böler: odaktaki terminalin profil ve projesiyle yeni terminal açılır. Sekme başına tek uçuşta bölme; await sonrası sınır aşılmışsa terminal kapatılır. */
export async function splitTab(tabId: string, dir: SplitDir): Promise<void> {
  if (splitting.has(tabId)) return;
  const s = useStore.getState();
  const tab = liveLayout().tabs.find((t) => t.id === tabId);
  const src = tab && s.terminals.find((t) => t.id === tab.focus);
  if (!tab || !src || tab.panes.length >= MAX_PANES) return;
  splitting.add(tabId);
  try {
    const t = await client.request("terminal.open", {
      profile: src.profile,
      project_id: src.project_id ?? null,
      ...(src.account_id ? { account_id: src.account_id } : {}),
    });
    useStore.getState().pushEvent("terminal.opened", t);
    const live = liveLayout();
    const next = addPane(live, tabId, t.id, dir);
    if (next === live) {
      await closeTerminal(t.id);
      return;
    }
    commitLayout(next);
  } finally {
    splitting.delete(tabId);
  }
}

export function renameTabAction(tabId: string, name: string): void {
  const before = liveLayout();
  const next = renameTab(before, tabId, name);
  if (next === before) return;
  commitLayout(next);
  const tab = next.tabs.find((t) => t.id === tabId);
  if (tab && tab.panes.length === 1 && !isPagePane(tab.panes[0]) && tab.name) {
    client.request("terminal.rename", { id: tab.panes[0], title: tab.name })
      .then((t) => useStore.getState().pushEvent("terminal.updated", t))
      .catch(() => undefined);
  }
}

/** Ajan / dikkat / bildirim hedefini güvenli biçimde açar. Dış oturumda terminal yoksa hata üretmez. */
export function openAgentTarget(target: { terminal_id?: string | null; project_id?: string | null }): void {
  const s = useStore.getState();
  if (target.terminal_id) {
    s.go("terminals", { terminalId: target.terminal_id, projectId: target.project_id ?? undefined });
    return;
  }
  if (target.project_id && s.projects.some((p) => p.id === target.project_id)) {
    s.go("project", { projectId: target.project_id });
  }
}

/** P29: geçmiş oturumu doğru hesapta `claude --resume` ile sürdürür ve terminale geçer. */
export async function continueHistory(sessionId: string): Promise<Terminal> {
  const t = await client.request("history.continue", { id: sessionId });
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  useStore.getState().set({ historySession: null });
  useStore.getState().go("terminals", { terminalId: t.id, projectId: t.project_id ?? undefined });
  return t;
}

/** P34: worktree listesi (yalnız bu projenin; yol yollanmaz). */
export function listWorktrees(projectId: string) {
  return client.request("worktree.list", { project_id: projectId });
}

/** P34: worktree'yi güvenli sil (daemon yeniden denetler: birleşmiş, temiz, kilitsiz, terminalsiz). */
export function removeWorktree(projectId: string, worktreeId: string) {
  return client.request("worktree.remove", { project_id: projectId, worktree_id: worktreeId });
}

/** P34: başlatma şablonuyla terminal aç (klasör ve ilk mesaj daemon'da çözülür; arayüz yol yollamaz). */
export async function launchTemplate(
  tpl: LaunchTemplate,
  target: LaunchTarget,
  opts?: { stay?: boolean; accountId?: string | null },
): Promise<Terminal> {
  const t = await client.request("template.launch", {
    template_id: tpl.id,
    ...(tpl.where === "project" && target.kind === "project" ? { project_id: target.projectId } : {}),
    ...(opts?.accountId ? { account_id: opts.accountId } : {}),
  });
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  const cur = useStore.getState();
  const stay = opts?.stay ?? (cur.view === "project" && tpl.where === "project" && target.kind === "project" && target.projectId === cur.projectId);
  if (stay) cur.set({ terminalId: t.id, launchOpen: false });
  else cur.go("terminals", { terminalId: t.id });
  return t;
}
