// Sekme ve bölme düzeni: saf işlevler. Sekme = bir ya da birkaç bölme (terminal ya da `page:<id>` tarayıcı sayfası);
// düzen `settings`'te saklanır. Kayıtsız (`incognito`) veya hariç tutulan sekmeler asla `settings`'e yazılmaz.
// Kayıt bozuk ya da bayat olabilir: parseLayout atar, reconcile gerçek bölme listesine uydurur.
import { t as L } from "../lib/dil";
import { bestSplit, boxes, chain, countLeaves, dockLeaf, parseShape, removeLeaf, splitLeaf } from "./tiles";
import type { Drop, Shape } from "./tiles";
export const LAYOUT_KEY = "terminal_layout";
export const PAGE_PREFIX = "page:";
export const MAX_PANES = 4;
export const MAX_NAME = 40;
export const MAX_TABS = 64;
export const MAX_ID = 128;

export function isPagePane(id: string): boolean {
  return id.startsWith(PAGE_PREFIX) && id.length > PAGE_PREFIX.length;
}

export function pageIdOf(paneId: string): string | null {
  return isPagePane(paneId) ? paneId.slice(PAGE_PREFIX.length) : null;
}

export function paneIdForPage(pageId: string): string {
  return `${PAGE_PREFIX}${pageId}`;
}

export interface TabPageMeta {
  id: string;
  title?: string;
  url?: string;
  incognito?: boolean;
  excluded?: boolean;
}

/** cols: yan yana · rows: alt alta. */
export type SplitDir = "cols" | "rows";

export interface Tab {
  id: string;
  /** Boş: terminalin kendi başlığı gösterilir. */
  name: string;
  /** `shape` yokken bütün bölmeler bu yönde eşit dizilir (eski kayıtlar). */
  dir: SplitDir;
  panes: string[];
  focus: string;
  /** Bölmelerin dizilimi ve oranları (tiles.ts). */
  shape?: Shape;
}
export interface Layout { tabs: Tab[] }

export const emptyLayout = (): Layout => ({ tabs: [] });

// eslint-disable-next-line no-control-regex
const ANSI_RE = /\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x1bc/g;
// eslint-disable-next-line no-control-regex
const CTRL_BIDI_RE = /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;

function splitGraphemes(text: string): string[] {
  const Seg = (Intl as unknown as { Segmenter?: new (loc: string, opts: { granularity: string }) => { segment(s: string): Iterable<{ segment: string }> } }).Segmenter;
  if (typeof Seg === "function") {
    return Array.from(new Seg("tr", { granularity: "grapheme" }).segment(text), (s) => s.segment);
  }
  return Array.from(text);
}

/** Ad: denetim karakterleri atılır, kırpılır, MAX_NAME ile sınırlanır (HTML olarak basılmaz; React metin olarak çizer). */
export function clampName(raw: string): string {
  const cleaned = raw.replace(ANSI_RE, "").replace(CTRL_BIDI_RE, "").trim();
  return splitGraphemes(cleaned).slice(0, MAX_NAME).join("").trim();
}

/** Görünen başlığı emoji/birleşik karakterleri bölmeden en çok `maxLen` grafeme kırpar (taşarsa '…'). */
export function truncateDisplay(raw: string, maxLen: number = MAX_NAME): string {
  const cleaned = raw
    .replace(ANSI_RE, "")
    .replace(/[\r\n\t]+/g, " ")
    .replace(CTRL_BIDI_RE, "")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned || maxLen <= 0) return "";
  const clusters = splitGraphemes(cleaned);
  if (clusters.length <= maxLen) return cleaned;
  if (maxLen === 1) return "…";
  return `${clusters.slice(0, maxLen - 1).join("").trimEnd()}…`;
}

/** Sekmenin dizilimi; kayıt yoksa ya da bölme sayısına uymuyorsa eşit dizilim. */
export function shapeOf(t: Pick<Tab, "dir" | "panes" | "shape">): Shape {
  return t.shape !== undefined && countLeaves(t.shape) === t.panes.length ? t.shape : chain(t.dir, t.panes.length);
}

/** Yalnız `keep`'e uyan bölmeler kalır; kalanlar boşluğu doldurur, odak en yakına geçer. */
export function keepPanes(t: Tab, keep: (id: string) => boolean): Tab {
  if (t.panes.every(keep)) return t;
  let shape = shapeOf(t);
  for (let i = t.panes.length - 1; i >= 0; i--) if (!keep(t.panes[i])) shape = removeLeaf(shape, i);
  const panes = t.panes.filter(keep);
  const { shape: old, ...rest } = t;
  return { ...rest, panes, ...(old !== undefined && panes.length > 1 ? { shape } : {}) };
}

const autoTab = (terminalId: string): Tab => ({ id: `tab-${terminalId}`, name: "", dir: "cols", panes: [terminalId], focus: terminalId });

/** Saklanan değeri güvenle okur: bozuk girdi atlanır, bir terminal en çok bir sekmede, sekme en çok MAX_PANES bölme. */
export function parseLayout(raw: unknown): Layout {
  const out: Tab[] = [];
  const seenTabs = new Set<string>();
  const seenPanes = new Set<string>();
  const tabs = raw && typeof raw === "object" && Array.isArray((raw as { tabs?: unknown }).tabs) ? (raw as { tabs: unknown[] }).tabs : [];
  for (const item of tabs.slice(0, MAX_TABS * 4)) {
    if (out.length >= MAX_TABS) break;
    if (!item || typeof item !== "object") continue;
    const t = item as Record<string, unknown>;
    if (typeof t.id !== "string" || !t.id || t.id.length > MAX_ID || seenTabs.has(t.id) || !Array.isArray(t.panes)) continue;
    const panes: string[] = [];
    for (const p of t.panes) {
      if (typeof p === "string" && p && p.length <= MAX_ID && !seenPanes.has(p) && panes.length < MAX_PANES) { panes.push(p); seenPanes.add(p); }
    }
    if (panes.length === 0) continue;
    seenTabs.add(t.id);
    const shape = t.shape === undefined ? null : parseShape(t.shape, panes.length);
    out.push({
      id: t.id,
      name: typeof t.name === "string" ? clampName(t.name) : "",
      dir: t.dir === "rows" ? "rows" : "cols",
      panes,
      focus: typeof t.focus === "string" && panes.includes(t.focus) ? t.focus : panes[0],
      ...(shape ? { shape } : {}),
    });
  }
  return { tabs: out };
}

/** Düzeni gerçek terminal listesine uydurur: olmayan terminaller düşer, boş sekme kapanır, düzende olmayan terminal kendi sekmesini alır. */
export function reconcile(layout: Layout, terminalIds: string[]): Layout {
  const alive = new Set(terminalIds);
  const tabs: Tab[] = [];
  const placed = new Set<string>();
  for (const t of layout.tabs) {
    const kept = keepPanes(t, (p) => alive.has(p));
    if (kept.panes.length === 0) continue;
    kept.panes.forEach((p) => placed.add(p));
    tabs.push({ ...kept, focus: kept.panes.includes(t.focus) ? t.focus : kept.panes[0] });
  }
  for (const id of terminalIds) if (!placed.has(id)) tabs.push(autoTab(id));
  return { tabs };
}

/** Saklanan düzen + canlı terminaller: ekranda gösterilen düzen. */
export function currentLayout(settings: Record<string, unknown>, terminalIds: string[]): Layout {
  return reconcile(parseLayout(settings[LAYOUT_KEY]), terminalIds);
}

/** Bölmedeki terminalin yerine başkasını koyar; sekmenin adı, sırası ve bölme düzeni kalır. */
export function replacePane(layout: Layout, oldId: string, newId: string): Layout {
  if (oldId === newId || !layout.tabs.some((t) => t.panes.includes(oldId))) return layout;
  const swap = (id: string) => (id === oldId ? newId : id);
  return { tabs: strip(layout, newId).tabs.map((t) => ({ ...t, panes: t.panes.map(swap), focus: swap(t.focus) })) };
}

const strip = (layout: Layout, terminalId: string): Layout => ({
  tabs: layout.tabs
    .map((t) => {
      if (!t.panes.includes(terminalId)) return t;
      const idx = t.panes.indexOf(terminalId);
      const kept = keepPanes(t, (p) => p !== terminalId);
      const focus = kept.panes.includes(t.focus) ? t.focus : (kept.panes[Math.min(idx, kept.panes.length - 1)] ?? "");
      return { ...kept, focus };
    })
    .filter((t) => t.panes.length > 0),
});

/**
 * Kapanan veya kaybolan bir terminalin yerine en yakın canlı komşuyu seçer.
 * Önce aynı sekmede kalan en yakın bölme, sekme boşaldıysa en yakın canlı sekmenin odağı döner.
 */
export function nearestTerminalId(
  beforeLayout: Layout,
  targetId: string | null,
  aliveIds: readonly string[],
  recentIds: readonly string[] = [],
): string | null {
  if (aliveIds.length === 0) return null;
  const alive = new Set(aliveIds);
  if (targetId && alive.has(targetId)) return targetId;

  if (targetId) {
    const tabIdx = beforeLayout.tabs.findIndex((t) => t.panes.includes(targetId));
    if (tabIdx !== -1) {
      const tab = beforeLayout.tabs[tabIdx];
      const paneIdx = tab.panes.indexOf(targetId);
      const survivingPanes = tab.panes.filter((p) => alive.has(p));
      if (survivingPanes.length > 0) {
        return survivingPanes[Math.min(paneIdx, survivingPanes.length - 1)];
      }
      const survivingTabs = beforeLayout.tabs
        .map((t) => {
          const panes = t.panes.filter((p) => alive.has(p));
          if (panes.length === 0) return null;
          return { ...t, panes, focus: panes.includes(t.focus) ? t.focus : panes[0] };
        })
        .filter((t): t is Tab => t !== null);
      if (survivingTabs.length > 0) {
        const beforeCount = beforeLayout.tabs
          .slice(0, tabIdx)
          .filter((t) => t.panes.some((p) => alive.has(p))).length;
        return survivingTabs[Math.min(beforeCount, survivingTabs.length - 1)].focus;
      }
    }
  }

  for (const id of recentIds) {
    if (alive.has(id)) return id;
  }
  const next = reconcile(beforeLayout, [...aliveIds]);
  return next.tabs[0]?.focus ?? aliveIds[0] ?? null;
}

function cwdBasename(cwd: string | undefined): string {
  if (!cwd) return "";
  const parts = cwd.split(/[\\/]+/).filter(Boolean);
  return parts.at(-1) ?? "";
}

function hostFromUrl(url: string | undefined): string {
  if (!url) return "";
  try {
    return new URL(url).hostname.replace(/\.+$/, "");
  } catch {
    return "";
  }
}

function pageDisplayName(page: TabPageMeta | undefined): string {
  if (!page) return L("Tarayıcı", "Browser");
  const title = page.title ? clampName(page.title) : "";
  if (title) return title;
  const host = hostFromUrl(page.url);
  if (host) return clampName(host);
  return page.incognito ? L("Kayıtsız sekme", "Incognito tab") : L("Tarayıcı", "Browser");
}

export interface TabTermMeta {
  id: string;
  title: string;
  title_full?: string | null;
  cwd?: string;
  profile?: string;
  project_id?: string | null;
  hidden?: boolean;
}

export interface TabDisplayEntry {
  label: string;
  fullTitle: string;
}

const TOOL_LABELS: Record<string, string> = {
  claude: "Claude",
  agy: "Antigravity",
  antigravity: "Antigravity",
  codex: "Codex",
  opencode: "OpenCode",
  pwsh: "PowerShell",
  powershell: "PowerShell",
};

function toolLabelOf(profile: string): string {
  const low = profile.trim().toLowerCase();
  if (TOOL_LABELS[low]) return TOOL_LABELS[low];
  for (const [k, v] of Object.entries(TOOL_LABELS)) {
    if (low.startsWith(`${k}-`)) return v;
  }
  return profile;
}

function isBareProfileTitle(title: string, profile: string): boolean {
  const t = title.trim().toLowerCase();
  const p = profile.trim().toLowerCase();
  return !t || t === p || t in TOOL_LABELS;
}

/**
 * Sekme etiketi ve tam tooltip metni üretir.
 * Öncelik: kullanıcı sekme adı (`t.name`) > oturum başlığı (`term.title`) > araç + proje.
 * Aynı başlıklı sekmeleri klasör adı veya sıra numarasıyla ayırt eder (gizli oturumda klasör sızdırmaz).
 */
export function tabDisplayInfo(
  tabs: readonly Tab[],
  terminals: readonly TabTermMeta[],
  pages: readonly TabPageMeta[] = [],
  projects: readonly { id: string; name: string }[] = [],
): Map<string, TabDisplayEntry> {
  const byId = new Map(terminals.map((t) => [t.id, t]));
  const pageById = new Map(pages.map((p) => [p.id, p]));
  const projById = new Map(projects.map((p) => [p.id, p.name]));

  const resolveBase = (t: Tab): { base: string; fullTitle: string; hidden: boolean } => {
    if (t.name) {
      const n = truncateDisplay(t.name, MAX_NAME) || "Terminal";
      return { base: n, fullTitle: t.name, hidden: false };
    }
    const first = t.panes[0];
    if (first && isPagePane(first)) {
      const page = pageById.get(pageIdOf(first)!);
      const label = pageDisplayName(page);
      const full = page?.incognito ? label : (page?.title?.trim() || page?.url?.trim() || label);
      return { base: label, fullTitle: full, hidden: Boolean(page?.incognito) };
    }
    const term = byId.get(first);
    if (!term) return { base: "Terminal", fullTitle: "Terminal", hidden: false };
    const hidden = Boolean(term.hidden);
    if (term.profile && isBareProfileTitle(term.title, term.profile)) {
      const tool = toolLabelOf(term.profile);
      if (hidden) return { base: tool, fullTitle: tool, hidden: true };
      const loc = term.project_id ? (projById.get(term.project_id) ?? term.project_id) : L("Şef", "Chief");
      const fallback = truncateDisplay(`${tool} · ${loc}`, MAX_NAME) || tool;
      return { base: fallback, fullTitle: `${tool} · ${loc}`, hidden: false };
    }
    const raw = term.title || "Terminal";
    const base = truncateDisplay(raw, MAX_NAME) || "Terminal";
    const fullTitle = (!hidden && term.title_full) ? term.title_full : raw;
    return { base, fullTitle, hidden };
  };

  const folderOf = (t: Tab, hidden: boolean) => {
    if (hidden) return "";
    const target = byId.get(t.focus) ?? byId.get(t.panes[0]);
    if (target?.hidden) return "";
    if (target?.project_id && projById.has(target.project_id)) return projById.get(target.project_id) ?? "";
    return cwdBasename(target?.cwd);
  };

  const resolved = new Map<string, { base: string; fullTitle: string; folder: string; hidden: boolean }>();
  const baseCounts = new Map<string, number>();
  const pairCounts = new Map<string, number>();
  for (const t of tabs) {
    const { base, fullTitle, hidden } = resolveBase(t);
    const folder = folderOf(t, hidden);
    resolved.set(t.id, { base, fullTitle, folder, hidden });
    baseCounts.set(base, (baseCounts.get(base) ?? 0) + 1);
    const pairKey = `${base}\0${folder}`;
    pairCounts.set(pairKey, (pairCounts.get(pairKey) ?? 0) + 1);
  }

  const pairSeen = new Map<string, number>();
  const out = new Map<string, TabDisplayEntry>();
  for (const t of tabs) {
    const info = resolved.get(t.id)!;
    const { base, fullTitle, folder } = info;
    if ((baseCounts.get(base) ?? 0) <= 1) {
      out.set(t.id, { label: base, fullTitle });
      continue;
    }
    const pairKey = `${base}\0${folder}`;
    const pairTotal = pairCounts.get(pairKey) ?? 0;
    const baseHasFolder = Boolean(folder) && base.toLocaleLowerCase("tr").includes(folder.toLocaleLowerCase("tr"));
    const prefix = folder && !baseHasFolder ? `${base} · ${folder}` : base;
    if (pairTotal <= 1 && folder && !baseHasFolder) {
      out.set(t.id, { label: prefix, fullTitle: fullTitle === base ? prefix : `${fullTitle} · ${folder}` });
    } else {
      const n = (pairSeen.get(pairKey) ?? 0) + 1;
      pairSeen.set(pairKey, n);
      out.set(t.id, { label: `${prefix} #${n}`, fullTitle });
    }
  }
  return out;
}

/** Aynı adlı sekmeler için kısa ayırt edici (klasör adı veya sıra no) ekler. `page:<id>` bölmelerini de adlandırır. */
export function tabDisplayLabels(
  tabs: readonly Tab[],
  terminals: readonly TabTermMeta[],
  pages: readonly TabPageMeta[] = [],
  projects: readonly { id: string; name: string }[] = [],
): Map<string, string> {
  const info = tabDisplayInfo(tabs, terminals, pages, projects);
  const out = new Map<string, string>();
  for (const [id, v] of info) out.set(id, v.label);
  return out;
}

const insertAt = (list: readonly string[], at: number, id: string) => [...list.slice(0, at), id, ...list.slice(at)];

/** Sekmeye bölme ekler, yerini kendisi seçer (yeni terminal odaklanır). Terminal başka sekmede ayrı sekme olarak duruyorsa oradan alınır. */
export function addPane(layout: Layout, tabId: string, terminalId: string, aspect = 1.7): Layout {
  const target = layout.tabs.find((t) => t.id === tabId);
  if (!target || target.panes.includes(terminalId) || target.panes.length >= MAX_PANES) return layout;
  const base = strip(layout, terminalId);
  return {
    tabs: base.tabs.map((t) => {
      if (t.id !== tabId) return t;
      const shape = shapeOf(t);
      const { index, side } = bestSplit(shape, aspect);
      return { ...t, shape: splitLeaf(shape, index, side), panes: insertAt(t.panes, index + 1, terminalId), focus: terminalId };
    }),
  };
}

/** Bölmeyi sekmenin içinde başka yere taşır: bir bölmenin kenarına, bütün alanın kenarına ya da yer değiştirerek. */
export function movePane(layout: Layout, tabId: string, paneId: string, drop: Drop): Layout {
  const t = layout.tabs.find((x) => x.id === tabId);
  const from = t?.panes.indexOf(paneId) ?? -1;
  // Sürüklerken hedef bölme kapanmış olabilir: olmayan yere bırakılmaz.
  if (!t || from < 0 || t.panes.length < 2 || drop.index === from || drop.index >= t.panes.length) return layout;
  const put = (next: Partial<Tab>): Layout => ({ tabs: layout.tabs.map((x) => (x.id === tabId ? { ...x, ...next, focus: paneId } : x)) });
  if (drop.side === "swap") {
    const panes = [...t.panes];
    [panes[from], panes[drop.index]] = [panes[drop.index], panes[from]];
    return put({ panes });
  }
  const rest = removeLeaf(shapeOf(t), from);
  const panes = t.panes.filter((p) => p !== paneId);
  const before = drop.side === "left" || drop.side === "top";
  if (drop.index < 0) return put({ shape: dockLeaf(rest, drop.side), panes: before ? [paneId, ...panes] : [...panes, paneId] });
  const at = panes.indexOf(t.panes[drop.index]);
  return put({ shape: splitLeaf(rest, at, drop.side), panes: insertAt(panes, before ? at : at + 1, paneId) });
}

/** Ok tuşuyla taşıma: o yöndeki en yakın bölmeyle yer değiştirir. */
export function nudgePane(layout: Layout, tabId: string, paneId: string, side: "left" | "right" | "top" | "bottom"): Layout {
  const t = layout.tabs.find((x) => x.id === tabId);
  const from = t?.panes.indexOf(paneId) ?? -1;
  if (!t || from < 0) return layout;
  const all = boxes(shapeOf(t));
  const me = all[from];
  const flat = side === "left" || side === "right";
  const gap = (b: (typeof all)[number]) => (side === "left" ? me.x - b.x : side === "right" ? b.x - me.x : side === "top" ? me.y - b.y : b.y - me.y);
  const off = (b: (typeof all)[number]) => Math.abs(flat ? b.y + b.h / 2 - me.y - me.h / 2 : b.x + b.w / 2 - me.x - me.w / 2);
  const best = all.map((b, i) => ({ i, b })).filter(({ i, b }) => i !== from && gap(b) > 0.01 && off(b) < (flat ? me.h + b.h : me.w + b.w) / 2 - 0.01)
    .sort((p, q) => gap(p.b) - gap(q.b) || off(p.b) - off(q.b))[0];
  return best ? movePane(layout, tabId, paneId, { index: best.i, side: "swap" }) : layout;
}

export function setShape(layout: Layout, tabId: string, shape: Shape): Layout {
  return { tabs: layout.tabs.map((t) => (t.id === tabId && countLeaves(shape) === t.panes.length ? { ...t, shape } : t)) };
}

export function focusPane(layout: Layout, tabId: string, terminalId: string): Layout {
  const cur = layout.tabs.find((t) => t.id === tabId);
  if (!cur || !cur.panes.includes(terminalId) || cur.focus === terminalId) return layout;
  return { tabs: layout.tabs.map((t) => (t.id === tabId ? { ...t, focus: terminalId } : t)) };
}

/** Boş ad eskisini korur. */
export function renameTab(layout: Layout, tabId: string, raw: string): Layout {
  const name = clampName(raw);
  if (!name) return layout;
  return { tabs: layout.tabs.map((t) => (t.id === tabId ? { ...t, name } : t)) };
}

export function removePane(layout: Layout, terminalId: string): Layout {
  return strip(layout, terminalId);
}

/** Odağı bölmeler arasında döndürür (Ctrl+Shift+Sağ/Sol). */
export function cycleFocus(layout: Layout, tabId: string, step: 1 | -1): Layout {
  const t = layout.tabs.find((x) => x.id === tabId);
  if (!t || t.panes.length < 2) return layout;
  const next = t.panes[(t.panes.indexOf(t.focus) + step + t.panes.length) % t.panes.length];
  return focusPane(layout, tabId, next);
}

/** Kaydedilmeyen (`incognito` / `excluded`) sayfaların bölme kimlikleri. */
export function ephemeralPaneIds(pages: readonly Pick<TabPageMeta, "id" | "incognito" | "excluded">[]): Set<string> {
  return new Set(pages.filter((p) => p.incognito || p.excluded).map((p) => paneIdForPage(p.id)));
}

/** Yeniden bağlanınca: kayıtlı düzen, ekrandakinin kaydedilmeyen bölmesiz haliyse (odak sayılmaz) ekrandaki kalır;
 * yoksa kayıtsız sayfayı da gösteren sekme ikiye bölünürdü. */
export function keepLiveLayout(live: unknown, saved: unknown, ephemeral: ReadonlySet<string>): boolean {
  if (ephemeral.size === 0) return false;
  const shape = (l: Layout) => JSON.stringify(l.tabs.map((t) => [t.id, t.name, shapeOf(t), t.panes]));
  return shape(stripEphemeralPanes(parseLayout(live), ephemeral)) === shape(parseLayout(saved));
}

/** `incognito` veya `excluded` tarayıcı bölmelerini kalıcı düzenden çıkarır (settings'e yazılmaz). */
export function stripEphemeralPanes(layout: Layout, ephemeralPaneIds: ReadonlySet<string>): Layout {
  if (ephemeralPaneIds.size === 0) return layout;
  const tabs: Tab[] = [];
  for (const t of layout.tabs) {
    const kept = keepPanes(t, (p) => !ephemeralPaneIds.has(p));
    if (kept.panes.length === 0) continue;
    tabs.push({ ...kept, focus: kept.panes.includes(t.focus) ? t.focus : kept.panes[0] });
  }
  return { tabs };
}
