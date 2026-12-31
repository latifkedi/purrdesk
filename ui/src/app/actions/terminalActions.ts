// Terminal yaşam döngüsü, sekme/bölme düzeni, mühürleme, şablon ve worktree eylemleri.
import { client } from "../connection";
import type { JsonValue, LaunchTemplate, Terminal, WorktreeCheckResult, WorktreeCommitResult, WorktreeCreateResult, WorktreeMergeParams, WorktreeMergeResult, WorktreeFilesParams, WorktreeRemoveResult } from "../../lib/protocol.gen";
import { PROJECT_ACCOUNTS_KEY, profileTool, readProjectAccounts, rememberedAccountId, splitProfile } from "../../lib/accounts";
import { openBrowserPage } from "./browserActions";
import { setSetting } from "./sessionActions";
import type { ControlError } from "../../lib/socket";
import { useStore } from "../../lib/store";
import type { LaunchTarget } from "../../lib/store";
import {
  addPane, currentLayout, ephemeralPaneIds, focusPane, isPagePane, LAYOUT_KEY, MAX_PANES, nearestTerminalId, paneIdForPage, parseLayout,
  removePane, renameTab, replacePane, stripEphemeralPanes,
} from "../../terminal/layout";
import type { Layout } from "../../terminal/layout";
import { carryChat } from "../../terminal/chatView";
import { notifyActionError } from "./errorNotice";
import { t, uiLang } from "../../lib/dil";

export type AgentProfile = "claude" | "agy" | "codex" | "opencode" | "pwsh";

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
    .catch((e) => notifyActionError(e, t("Terminal düzeni kaydedilemedi", "Couldn't save the terminal layout")));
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
  // Hesap verilmediyse (palet, worktree) projede hatırlanan hesap; o da yoksa daemon global varsayılanı kullanır.
  const s = useStore.getState();
  const accountId = opts?.accountId
    ?? (target.kind === "project" ? rememberedAccountId(s.accounts, profileTool(profile), target.projectId, s.settings) : null);
  const t = await client.request("terminal.open", launchParams(profile, target, opts?.worktreeId, accountId, opts?.hidden));
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  const cur = useStore.getState();
  const stay = opts?.stay ?? (cur.view === "project" && target.kind === "project" && target.projectId === cur.projectId);
  if (stay) cur.set({ terminalId: t.id, launchOpen: false });
  else cur.go("terminals", { terminalId: t.id });
  return t;
}

/** Menüden açıkça seçilen hesabı proje + araç için hatırlar; proje dışı açılışta bir şey yazmaz. */
export function rememberProjectAccount(profile: string, target: LaunchTarget, accountId: string): void {
  const tool = profileTool(profile);
  if (!tool || target.kind !== "project" || !target.projectId) return;
  const map = readProjectAccounts(useStore.getState().settings);
  if (map[target.projectId]?.[tool] === accountId) return;
  setSetting(PROJECT_ACCOUNTS_KEY, { ...map, [target.projectId]: { ...map[target.projectId], [tool]: accountId } })
    .catch((e) => notifyActionError(e, t("Hesap seçimi kaydedilemedi", "Couldn't save the account choice")));
}

/** P27: Mühürle ve kapat (yalnız Claude). Ajan çalışıyorsa daemon bitmesini bekler, sonra devir istemini yazar. */
export async function sealTerminal(id: string): Promise<void> {
  try {
    useStore.getState().pushEvent("terminal.updated", await client.request("terminal.seal", { id }));
  } catch (e) {
    notifyActionError(e, t("Mühürlenemedi", "Couldn't seal"));
  }
}

export async function cancelSeal(id: string): Promise<void> {
  try {
    useStore.getState().pushEvent("terminal.updated", await client.request("terminal.seal_cancel", { id }));
  } catch (e) {
    if ((e as ControlError).code !== "not_found") {
      notifyActionError(e, t("Mühürleme iptal edilemedi", "Couldn't cancel sealing"));
    }
  }
}

/** Mühürlenen terminalin yerine aynı bölmede temiz oturum açar: gizlilik, plan modu, hesap ve klasör korunur. */
export function cleanStart(id: string): Promise<void> {
  return reopenTerminal(id, false);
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
    // kapanış sürerken gelen başlık olayı sekmeyi geri eklemiş olabilir
    if (useStore.getState().terminals.some((t) => t.id === id)) {
      useStore.setState((s) => ({ terminals: s.terminals.filter((t) => t.id !== id) }));
    }
  } catch (e) {
    if ((e as ControlError).code !== "not_found") {
      notifyActionError(e, t("Terminal kapatılamadı", "Couldn't close the terminal"));
    }
  }
}

const restarting = new Set<string>();
/** Çıkmış terminalde sürdürülebilecek Claude ya da Codex oturumu; yoksa null (gizli oturum arşivde olmadığı için sürdürülemez). */
export function resumableSession(id: string, s: Pick<ReturnType<typeof useStore.getState>, "terminals" | "agents"> = useStore.getState()): string | null {
  const term = s.terminals.find((t) => t.id === id);
  if (!term || term.hidden || !["claude", "codex"].includes(profileTool(term.profile) ?? "")) return null;
  const mine = s.agents.filter((a) => a.terminal_id === id).sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0))[0];
  return mine?.session_id ?? null;
}

/** Süreci bitmiş terminalin yerine, aynı bölmede yenisini açar: `resume` ile aynı oturum, yoksa aynı araç ve klasör. */
export async function reopenTerminal(id: string, resume: boolean): Promise<void> {
  const s = useStore.getState();
  const old = s.terminals.find((t) => t.id === id);
  if (!old || restarting.has(id)) return;
  restarting.add(id);
  try {
    const sid = resume ? resumableSession(id) : null;
    const t = sid
      ? await client.request("history.continue", { id: sid })
      : await client.request("terminal.open", launchParams(splitProfile(old.profile, s.profiles),
        old.project_id ? { kind: "project", projectId: old.project_id } : { kind: "chief" },
        old.worktree_id, old.account_id, old.hidden));
    useStore.getState().pushEvent("terminal.opened", t);
    carryChat(id, t.id);
    commitLayout(replacePane(liveLayout(), id, t.id));
    useStore.setState({ terminalId: t.id }); // düğme bu bölmede tıklandı: seçim yerinde kalır (proje sayfasında da)
    await closeTerminal(id);
  } finally {
    restarting.delete(id);
  }
}

/** Bölme alanının eni / boyu: yeni bölmenin yeri buna göre seçilir. */
export function paneAspect(): number {
  const r = typeof document === "undefined" ? null : document.querySelector(".pane-grid:not([hidden])")?.getBoundingClientRect();
  return r && r.width > 0 && r.height > 0 ? r.width / r.height : 1.7;
}

const splitting = new Set<string>();
/** Sekmeyi böler: odaktaki terminalin profil, proje, worktree ve gizliliğiyle yeni terminal açılır. Sekme başına tek uçuşta bölme; await sonrası sınır aşılmışsa terminal kapatılır. */
export async function splitTab(tabId: string): Promise<void> {
  if (splitting.has(tabId)) return;
  const s = useStore.getState();
  const tab = liveLayout().tabs.find((t) => t.id === tabId);
  if (!tab || tab.panes.length >= MAX_PANES) return;
  // Odakta tarayıcı bölmesi varsa sekmedeki terminal örnek alınır; sekmede hiç terminal yoksa yeni tarayıcı bölmesi açılır.
  const src = [tab.focus, ...tab.panes].map((id) => s.terminals.find((t) => t.id === id)).find((t) => t !== undefined);
  if (!src) {
    if (isPagePane(tab.focus)) openBrowserPage("", { inTabId: tabId, useHomepage: true });
    return;
  }
  splitting.add(tabId);
  try {
    const t = await client.request("terminal.open", {
      profile: splitProfile(src.profile, s.profiles),
      project_id: src.project_id ?? null,
      ...(src.worktree_id ? { worktree_id: src.worktree_id } : {}),
      ...(src.hidden ? { hidden: true } : {}),
      ...(src.account_id ? { account_id: src.account_id } : {}),
    });
    useStore.getState().pushEvent("terminal.opened", t);
    const live = liveLayout();
    const next = addPane(live, tabId, t.id, paneAspect());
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
  // Kapanmış terminalin eski bildirimi başka bir terminali açmaz; projesine gider.
  if (target.terminal_id && s.terminals.some((t) => t.id === target.terminal_id)) {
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

/** Yeni worktree'nin çıkabileceği yerel dallar. */
export function worktreeBranches(projectId: string) {
  return client.request("worktree.branches", { project_id: projectId });
}

export const CREATE_POLL_MS = 800;
/** Daemon'daki git sınırından (60 sn) uzun: normalde son sözü daemon söyler. */
export const CREATE_GIVE_UP_MS = 90_000;

/** Worktree oluşturur. Yol yollanmaz. Uzun sürerse daemon "running" döner; aynı istek yinelenerek sonuç alınır. */
export async function createWorktree(projectId: string, branch: string, base: string | null, linkDeps = false, copyEnv = false): Promise<WorktreeCreateResult> {
  const until = Date.now() + CREATE_GIVE_UP_MS;
  for (;;) {
    const res = await client.request("worktree.create", { project_id: projectId, branch, base, link_deps: linkDeps, copy_env: copyEnv });
    if (res.state !== "running") return res;
    if (Date.now() > until) throw new Error(t("Hâlâ sürüyor. Birazdan listeyi yenile.", "Still running. Refresh the list in a moment."));
    await new Promise((r) => setTimeout(r, CREATE_POLL_MS));
  }
}

export type MergeDirection = NonNullable<WorktreeMergeParams["direction"]>;

/** Worktree dalını ana klasörün dalına birleştirir (`from_base`: ana dalı worktree'ye alır). `base`: kullanıcının gördüğü ana dal. "running" ise aynı istek yinelenir. */
export async function mergeWorktree(projectId: string, worktreeId: string, base: string, direction: MergeDirection = "into_base"): Promise<WorktreeMergeResult> {
  const until = Date.now() + CREATE_GIVE_UP_MS;
  for (;;) {
    const res = await client.request("worktree.merge", { project_id: projectId, worktree_id: worktreeId, base, direction });
    if (res.state !== "running") return res;
    if (Date.now() > until) throw new Error(t("Hâlâ sürüyor. Birazdan listeyi yenile.", "Still running. Refresh the list in a moment."));
    await new Promise((r) => setTimeout(r, CREATE_POLL_MS));
  }
}

/** Worktree'deki (ya da ana klasördeki) değişiklikleri commit'ler. `files`: kullanıcının gördüğü liste; daemon'unkiyle aynı olmalı. */
export async function commitWorktree(projectId: string, worktreeId: string, message: string, files: string[]): Promise<WorktreeCommitResult> {
  const until = Date.now() + CREATE_GIVE_UP_MS;
  for (;;) {
    const res = await client.request("worktree.commit", { project_id: projectId, worktree_id: worktreeId, message, files });
    if (res.state !== "running") return res;
    if (Date.now() > until) throw new Error(t("Hâlâ sürüyor. Birazdan yenile.", "Still running. Refresh in a moment."));
    await new Promise((r) => setTimeout(r, CREATE_POLL_MS));
  }
}

/** Birleştirmeden önceki kontrol komutu: koşu daemon'da sürer, pencere kapansa da sonucu `status` ile alınır. */
export function checkWorktree(projectId: string, worktreeId: string, action: "run" | "status" | "stop", command: string | null = null): Promise<WorktreeCheckResult> {
  return client.request("worktree.check", { project_id: projectId, worktree_id: worktreeId, action, command });
}

/** work: çalışma klasörü (HEAD'e göre); branch: ana daldan ayrıldığından beri commit'lenenler. */
export type WorktreeScope = NonNullable<WorktreeFilesParams["scope"]>;

/** Worktree'nin taban dalı ve önde/geride sayıları (salt okunur). */
export function worktreeOverview(projectId: string, refresh = false) {
  return client.request("worktree.overview", { project_id: projectId, refresh });
}

export function worktreeFiles(projectId: string, worktreeId: string, scope: WorktreeScope) {
  return client.request("worktree.files", { project_id: projectId, worktree_id: worktreeId, scope });
}

/** Tek dosyanın diff'i; `path` yalnız daemon'un kendi listesinden gelen yoldur. */
export function worktreeDiff(projectId: string, worktreeId: string, scope: WorktreeScope, path: string) {
  return client.request("worktree.diff", { project_id: projectId, worktree_id: worktreeId, scope, path });
}

/** Daemon'daki silme sınırından (10 dk) uzun: büyük klasörde (node_modules) silme dakikalar sürebilir. */
export const REMOVE_GIVE_UP_MS = 11 * 60_000;

/** P34: worktree'yi güvenli sil (daemon yeniden denetler: birleşmiş, temiz, kilitsiz, terminalsiz). "running" ise aynı istek yinelenir. */
export async function removeWorktree(projectId: string, worktreeId: string): Promise<WorktreeRemoveResult> {
  const until = Date.now() + REMOVE_GIVE_UP_MS;
  for (;;) {
    const res = await client.request("worktree.remove", { project_id: projectId, worktree_id: worktreeId });
    if (res.state !== "running") return res;
    if (Date.now() > until) throw new Error(t("Hâlâ sürüyor. Birazdan listeyi yenile.", "Still running. Refresh the list in a moment."));
    await new Promise((r) => setTimeout(r, CREATE_POLL_MS));
  }
}

/** Klasörü diskte olmayan, onaylanan kayıtları temizler. Daemon yeniden denetler; klasör ve dal silinmez. */
export function pruneWorktrees(projectId: string, worktreeIds: string[]) {
  return client.request("worktree.prune", { project_id: projectId, worktree_ids: worktreeIds });
}

/** P34: başlatma şablonuyla terminal aç (klasör ve ilk mesaj daemon'da çözülür; arayüz yol yollamaz). */
export async function launchTemplate(
  tpl: LaunchTemplate,
  target: LaunchTarget,
  opts?: { stay?: boolean; accountId?: string | null; worktreeId?: string | null; hidden?: boolean },
): Promise<Terminal> {
  const t = await client.request("template.launch", {
    template_id: tpl.id,
    ...(tpl.where === "project" && target.kind === "project" ? { project_id: target.projectId, ...(opts?.worktreeId ? { worktree_id: opts.worktreeId } : {}) } : {}),
    ...(opts?.accountId ? { account_id: opts.accountId } : {}),
    ...(opts?.hidden ? { hidden: true } : {}),
    lang: uiLang(),
  });
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  const cur = useStore.getState();
  const stay = opts?.stay ?? (cur.view === "project" && tpl.where === "project" && target.kind === "project" && target.projectId === cur.projectId);
  if (stay) cur.set({ terminalId: t.id, launchOpen: false });
  else cur.go("terminals", { terminalId: t.id });
  return t;
}
