// Temel bileşenler: düğme, girdi, kart, durum noktası, sekme çubuğu, iletişim kutusu, boş durum, klavye ipucu.
// Hazır kütüphane yok (K3); biçimler design/components.css'te, yalnız token kullanır.
import { soldur } from "../lib/cikis";
import { useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { CircleHelp, GitBranch, Trash2, X } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { ButtonHTMLAttributes, InputHTMLAttributes, KeyboardEvent as ReactKeyboardEvent, ReactNode } from "react";
import type { Shape, Tone } from "../lib/format";
import { workerParts } from "../lib/projects";
import { revealTab, wheelTabs } from "../lib/tabStrip";
import { t as L } from "../lib/dil";
import { SlideMarker } from "./SlideMarker";
import "../design/worktree.css";

/** Durum noktası; `shape` verilmezse CSS tondan şekil seçer (kırmızı kare, kehribar baklava, diğerleri daire). */
export function Dot({ tone = "gray", pulse = false, label, shape }: { tone?: Tone; pulse?: boolean; label?: string; shape?: Shape }) {
  return <span className="dot" data-tone={tone} data-pulse={pulse} data-shape={shape} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true} />;
}

/** "Şu an çalışan" satırının metni: saat ayrı (sabit genişlik), kalan tek satırda ellipsis; tam metin title'da. */
export function WorkerText({ text, now }: { text: string; now?: number }) {
  const { time, rest } = workerParts(text, now);
  return (
    <span className="worker-text" title={text}>
      {time && <span className="worker-time mono">{time}</span>}
      <span className="worker-rest">{rest}</span>
    </span>
  );
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "default" | "primary" | "ghost" | "danger" };
export function Button({ variant = "default", type = "button", className = "", ...rest }: BtnProps) {
  return <button {...rest} className={`btn ${className}`} data-variant={variant} type={type} />;
}

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input className="input" {...props} />;
}

export function Card({ title, children, onClick }: { title?: string; children: ReactNode; onClick?: () => void }) {
  const body = (
    <>
      {title && <h3 className="card-title">{title}</h3>}
      {children}
    </>
  );
  return onClick ? <button type="button" className="card" onClick={onClick}>{body}</button> : <div className="card">{body}</div>;
}

export interface TabItem {
  id: string; label: string; tone?: Tone; pulse?: boolean; shape?: Shape;
  /** Tam başlık metni (tooltip); verilmezse `label` kullanılır. */
  title?: string;
  /** Çoklu seçimde vurgulu sekme. */
  selected?: boolean;
  /** P27: bağlam doluluğu gibi kısa ek (ör. "~%72"); `level` yalnız tonu belirler. */
  badge?: { text: string; level: string; title?: string };
  /** P30: gizli oturum rozeti (kısa metin + açıklama). */
  secret?: { text: string; title: string };
  /** Terminal bir worktree'de açıksa dalı: aynı projenin iki sekmesi karışmasın. */
  branch?: { text: string; title: string };
}
function TabRenameInput({ initial, onFinish }: { initial: string; onFinish(save: boolean, value: string): void }) {
  const [draft, setDraft] = useState(initial);
  const doneRef = useRef(false);
  const commit = (save: boolean) => {
    if (doneRef.current) return;
    doneRef.current = true;
    onFinish(save, draft);
  };
  return (
    <input className="tab tab-edit" aria-label={L("Sekme adı", "Tab name")} value={draft} maxLength={80} autoFocus
      onChange={(e) => setDraft(e.target.value)} onFocus={(e) => e.currentTarget.select()}
      onKeyDown={(e) => {
        if (e.key === "Enter") { e.preventDefault(); commit(true); }
        else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); commit(false); }
      }}
      onBlur={() => commit(true)} />
  );
}

/** `onClose` verilirse her sekmenin yanında kapat düğmesi olur; orta tıklama da kapatır. */
export function TabBar({ tabs, active, onSelect, onClose, onRename, onContextMenu, onMultiSelect, renamingId, onRenameDone, label }: {
  tabs: TabItem[]; active: string | null; onSelect(id: string): void; onClose?(id: string): void;
  /** Çift tık (ya da F2) ile ad verme; Enter kaydeder, Esc iptal eder. Boş ad kaydedilmez (üst katman eskisini korur). */
  onRename?(id: string, name: string): void;
  onContextMenu?(id: string, e: React.MouseEvent): void;
  onMultiSelect?(id: string, e: React.MouseEvent): void;
  /** Dışarıdan (ör. sekme menüsü "Yeniden adlandır") ad düzenleme hedefi. */
  renamingId?: string | null;
  onRenameDone?(): void;
  label: string;
}) {
  const [localEditing, setLocalEditing] = useState<string | null>(null);
  const editing = localEditing ?? renamingId ?? null;
  const move = (e: React.KeyboardEvent, i: number) => {
    if (e.key === "F2" && onRename) { e.preventDefault(); setLocalEditing(tabs[i].id); return; }
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step || tabs.length === 0) return;
    e.preventDefault();
    const next = tabs[(i + step + tabs.length) % tabs.length];
    onSelect(next.id);
    (e.currentTarget.closest("[role=tablist]")?.querySelector(`[data-tab="${CSS.escape(next.id)}"]`) as HTMLElement | null)?.focus();
  };
  const finish = (id: string, save: boolean, value: string) => {
    setLocalEditing((cur) => (cur === id ? null : cur));
    if (renamingId === id) onRenameDone?.();
    if (save) onRename?.(id, value);
  };
  const listRef = useRef<HTMLDivElement>(null);
  const inkRef = useRef<HTMLSpanElement>(null);
  const labelsKey = tabs.map((t) => `${t.id}:${t.label}`).join("|");
  // P25 §4: seçili sekmenin alt çizgisi tek gösterge; sekmeler arasında yalnız transform ile kayar (120 ms).
  // Ölçü doğrudan DOM'a yazılır (yeniden çizim yok); ilk yerleşimde kayma olmaz.
  useLayoutEffect(() => {
    const list = listRef.current;
    const ink = inkRef.current;
    if (!list || !ink) return;
    const place = () => {
      const tab = active ? list.querySelector<HTMLElement>(`[data-tab="${CSS.escape(active)}"]`) : null;
      const box = (tab?.closest(".tab-wrap") as HTMLElement | null) ?? tab;
      if (!box || box.offsetWidth === 0) { ink.style.opacity = "0"; list.removeAttribute("data-ink"); return; }
      const y = box.offsetTop + box.offsetHeight - ink.offsetHeight;
      // Genişlik ölçekle değil width ile: 1 px'lik öğe %125'te tek fiziksel piksele yuvarlanır, büyütülünce çizgi kısa kalırdı.
      ink.style.width = `${box.offsetWidth}px`;
      ink.style.transform = `translate(${box.offsetLeft}px, ${y}px)`;
      ink.style.opacity = "1";
      list.setAttribute("data-ink", "true");
    };
    place();
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(place) : null;
    ro?.observe(list);
    // Liste boyutu değişmeden sekmeler genişleyebilir (geç yüklenen yazı tipi, yazı boyutu, rozet): her sekme izlenir.
    for (const tab of list.querySelectorAll(".tab")) ro?.observe(tab.closest(".tab-wrap") ?? tab);
    const frame = requestAnimationFrame(() => ink.setAttribute("data-ready", "true"));
    return () => { ro?.disconnect(); cancelAnimationFrame(frame); };
  }, [active, labelsKey, editing]);
  // Seçim değişince (Ctrl+Tab, yeni sekme) şeridin dışında kalan sekme görünür yapılır; elle kaydırma sonra bozulmaz.
  useLayoutEffect(() => {
    const list = listRef.current;
    const tab = active ? list?.querySelector<HTMLElement>(`[data-tab="${CSS.escape(active)}"]`) : null;
    if (list && tab) revealTab(list, tab.closest<HTMLElement>(".tab-wrap") ?? tab);
  }, [active, tabs.length]);
  // Yeni açılan sekme kısa bir girişle gelir (@starting-style); ilk çizimde var olan sekmeler oynamaz.
  useEffect(() => { listRef.current?.setAttribute("data-settled", "true"); }, []);
  return (
    <div className="tabs" role="tablist" aria-label={label} ref={listRef} onWheel={wheelTabs}>
      <span className="tab-ink" ref={inkRef} aria-hidden="true" />
      {tabs.map((t, i) => {
        const tab = editing === t.id ? (
          <TabRenameInput key={t.id} initial={t.label} onFinish={(save, val) => finish(t.id, save, val)} />
        ) : (
          <button key={t.id} type="button" role="tab" className="tab" data-tab={t.id} aria-selected={t.id === active}
            title={t.title ?? t.label}
            tabIndex={t.id === active ? 0 : -1}
            onClick={(e) => {
              if ((e.ctrlKey || e.metaKey || e.shiftKey) && onMultiSelect) {
                e.preventDefault();
                onMultiSelect(t.id, e);
                return;
              }
              if (t.id !== active) onSelect(t.id);
            }}
            onKeyDown={(e) => {
              if (e.key === "Delete" && onClose) {
                e.preventDefault();
                onClose(t.id);
                return;
              }
              move(e, i);
            }}
            onDoubleClick={onRename ? () => setLocalEditing(t.id) : undefined}
            onContextMenu={onContextMenu ? (e) => { e.preventDefault(); onContextMenu(t.id, e); } : undefined}
            onAuxClick={onClose ? (e) => { if (e.button === 1) { e.preventDefault(); onClose(t.id); } } : undefined}>
            {t.tone && <Dot tone={t.tone} pulse={t.pulse} shape={t.shape} />}
            <span className="tab-label">{t.label}</span>
            {t.branch && (
              <span className="tab-branch mono" title={t.branch.title}>
                <Icon as={GitBranch} size={12} /><span className="sr-only">{L("dal", "branch")} </span><span className="tab-branch-text">{t.branch.text}</span>
              </span>
            )}
            {t.secret && <span className="secret-badge" title={t.secret.title}>{t.secret.text}</span>}
            {t.badge && <span className="ctx-badge tab-ctx mono" data-level={t.badge.level} title={t.badge.title}>{t.badge.text}</span>}
          </button>
        );
        if (!onClose) return tab;
        return (
          <span key={t.id} className="tab-wrap" role="presentation" data-active={t.id === active}
            data-multi-selected={t.selected ? "true" : undefined}>
            {tab}
            <button type="button" className="tab-close" aria-label={L(`${t.label} sekmesini kapat`, `Close tab ${t.label}`)} title={L("Kapat", "Close")}
              aria-keyshortcuts="Delete" onClick={() => onClose(t.id)}><Icon as={X} size={12} /></button>
          </span>
        );
      })}
    </div>
  );
}

export const FOCUSABLE =
  "button:not(:disabled), input:not([type='hidden']):not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, " +
  "[contenteditable]:not([contenteditable='false']), [href], [tabindex]:not([tabindex='-1'])";

export function handleDialogKeyDown(
  e: Pick<React.KeyboardEvent, "key" | "shiftKey" | "preventDefault" | "stopPropagation">,
  container: Pick<HTMLElement, "querySelectorAll" | "focus"> | null,
  onClose: () => void,
): void {
  if (e.key === "Escape") { e.stopPropagation(); onClose(); return; }
  if (e.key !== "Tab") return;
  const items = Array.from(container?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
  if (items.length === 0) {
    e.preventDefault();
    container?.focus();
    return;
  }
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && (document.activeElement === first || document.activeElement === container)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && (document.activeElement === last || !items.includes(document.activeElement as HTMLElement))) {
    e.preventDefault();
    first.focus();
  }
}

interface OpenDialogEntry {
  token: symbol;
  getEl?: () => HTMLElement | null;
}

const openDialogStack: OpenDialogEntry[] = [];
const dialogStackListeners = new Set<() => void>();

export const DIALOG_BASE_Z = 90;
export const DIALOG_MAX_DEPTH = 25; // 90 + 25*2 + 1 = 141 < tour (150) < intro (200)

function notifyDialogStack(): void {
  for (const fn of dialogStackListeners) fn();
}

export function subscribeDialogStack(fn: () => void): () => void {
  dialogStackListeners.add(fn);
  return () => { dialogStackListeners.delete(fn); };
}

export function getDialogDepth(token: symbol): number {
  const idx = openDialogStack.findIndex((entry) => entry.token === token);
  return idx >= 0 ? idx : 0;
}

/** İç içe diyalog katmanlaması: derinlik arttıkça hem .overlay hem .dialog önceki diyaloğun üstüne çıkar. */
export function dialogLayerZ(depth: number): { overlayZ: number; dialogZ: number } {
  const clamped = Math.max(0, Math.min(DIALOG_MAX_DEPTH, Math.floor(depth)));
  const overlayZ = DIALOG_BASE_Z + clamped * 2;
  return { overlayZ, dialogZ: overlayZ + 1 };
}

const useIsoLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined" && typeof document.createElement === "function"
    ? useLayoutEffect
    : useEffect;

/** Portal hedefi: `#root` (Intro'nun `inert` korumasına uyar, `.app` katmanlarından dışarıdadır); yoksa `document.body`. */
export function getDialogPortalTarget(): HTMLElement | null {
  if (typeof document === "undefined") return null;
  const appRoot = typeof document.getElementById === "function" ? document.getElementById("root") : null;
  if (appRoot && appRoot.nodeType === 1) return appRoot;
  return document.body?.nodeType === 1 ? document.body : null;
}

/** `#root` ya da kapsayıcının herhangi bir atası `inert` ise diyalog odak çalmaz ve pencere Escape'i yakalamaz. */
export function isDialogHostInert(el: HTMLElement | null): boolean {
  if (typeof document === "undefined") return false;
  const appRoot = typeof document.getElementById === "function" ? document.getElementById("root") : null;
  if (appRoot && ((appRoot as HTMLElement & { inert?: boolean }).inert || appRoot.hasAttribute?.("inert"))) {
    return true;
  }
  let cur: (HTMLElement & { inert?: boolean }) | null = el;
  while (cur) {
    if (cur.inert || cur.hasAttribute?.("inert")) return true;
    cur = cur.parentElement as (HTMLElement & { inert?: boolean }) | null;
  }
  return false;
}

/** Diyalog içindeki etkin düğme DOM'dan kalkınca odak body'ye düşerse yeni birincil düğmeye ya da kapsayıcıya taşır. */
export function restoreDialogFocus(container: HTMLElement | null, preferPrimary = false): boolean {
  if (!container || typeof document === "undefined" || isDialogHostInert(container)) return false;
  const active = document.activeElement as HTMLElement | null;
  if (active && container.contains(active) && active !== document.body) return false;
  const target =
    (preferPrimary ? container.querySelector<HTMLElement>('.dialog-actions button[data-variant="primary"]:not(:disabled), .dialog-actions button:not(:disabled)') : null)
    ?? container.querySelector<HTMLElement>(FOCUSABLE)
    ?? container.closest<HTMLElement>('[role="dialog"]')
    ?? container;
  target?.focus();
  return Boolean(target);
}

/** `#root.inert` kalktığında (ör. Intro kapanınca) arka planda açılmış en üst diyaloğa odağı verir. */
export function focusTopDialog(): boolean {
  for (let i = openDialogStack.length - 1; i >= 0; i--) {
    const el = openDialogStack[i].getEl?.() ?? null;
    if (!el || isDialogHostInert(el)) continue;
    const first = el.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? el).focus();
    return true;
  }
  return false;
}

/** Pencere düzeyinde Escape: odak DOM'dan kalkan düğme nedeniyle body'ye düştüğünde de yalnız en üstteki diyalogu kapatır. */
export function handleWindowDialogEscape(
  e: Pick<KeyboardEvent, "key" | "defaultPrevented" | "preventDefault" | "stopPropagation">,
  token: symbol,
  container: HTMLElement | null,
  onClose: () => void,
): boolean {
  if (e.key !== "Escape" || e.defaultPrevented) return false;
  if (isDialogHostInert(container)) return false;
  if (openDialogStack[openDialogStack.length - 1]?.token !== token) return false;
  if (container && typeof document !== "undefined" && container.contains(document.activeElement)) return false;
  e.preventDefault();
  e.stopPropagation();
  onClose();
  return true;
}

/** Açık bir modal diyalog var mı? (bağlam menüsü gibi ikincil katmanlar Esc'i diyaloga bırakır.) */
export function isAnyDialogOpen(): boolean {
  return openDialogStack.length > 0;
}

/** Pencere düzeyinde Tab tuzağı: odak body'ye/arka plana kaçtığında da yalnız en üst diyalog içinde tutar. */
export function handleWindowDialogTab(
  e: Pick<KeyboardEvent, "key" | "shiftKey" | "defaultPrevented" | "preventDefault" | "stopPropagation">,
  token: symbol,
  container: HTMLElement | null,
): boolean {
  if (e.key !== "Tab" || e.defaultPrevented || !container) return false;
  if (isDialogHostInert(container)) return false;
  if (openDialogStack[openDialogStack.length - 1]?.token !== token) return false;
  handleDialogKeyDown(e, container, () => undefined);
  return true;
}

export function registerDialogToken(token: symbol, getEl?: () => HTMLElement | null): () => void {
  const existing = openDialogStack.findIndex((entry) => entry.token === token);
  if (existing >= 0) openDialogStack.splice(existing, 1);
  openDialogStack.push({ token, getEl });
  notifyDialogStack();
  return () => {
    const idx = openDialogStack.findIndex((entry) => entry.token === token);
    if (idx >= 0) {
      openDialogStack.splice(idx, 1);
      notifyDialogStack();
    }
  };
}

/** Diyalogun ilk odağı. İlk öğe seçili olmayan bir radyoysa grubun seçili olanı (radyo grubunda sekme durağı odur). */
function firstFocusable(container: HTMLElement): HTMLElement | null {
  const first = container.querySelector<HTMLElement>(FOCUSABLE);
  if (first?.getAttribute("role") !== "radio" || first.getAttribute("aria-checked") !== "false") return first;
  return first.closest('[role="radiogroup"]')?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]') ?? first;
}

export function Dialog({ open, onClose, title, hideTitle = false, className = "", tone, children }: {
  open: boolean; onClose(): void; title: string; hideTitle?: boolean; className?: string;
  /** Onay penceresi: başlığın solunda simge kutusu (geri dönüşü olmayan işte kırmızı, soruda nötr). */
  tone?: "danger" | "ask"; children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();
  const [token] = useState(() => Symbol("dialog"));
  const depth = useSyncExternalStore(subscribeDialogStack, () => getDialogDepth(token), () => 0);
  const { overlayZ, dialogZ } = dialogLayerZ(depth);
  useEffect(() => {
    onCloseRef.current = onClose;
  });
  useIsoLayoutEffect(() => {
    if (!open) return;
    const el = ref.current;
    const perde = el?.previousElementSibling ?? null;
    const unregister = registerDialogToken(token, () => ref.current);
    return () => {
      unregister();
      const host = getDialogPortalTarget();
      soldur(perde, host);
      soldur(el, host, 0.985);
    };
  }, [open, token]);
  useEffect(() => {
    if (!open) return;
    const inertNow = isDialogHostInert(ref.current);
    const prev = inertNow ? null : (document.activeElement as HTMLElement | null);
    if (!inertNow) {
      const first = ref.current && firstFocusable(ref.current);
      (first ?? ref.current)?.focus();
    }
    const onWinKey = (e: KeyboardEvent) => {
      if (handleWindowDialogEscape(e, token, ref.current, () => onCloseRef.current())) return;
      handleWindowDialogTab(e, token, ref.current);
    };
    const onFocusIn = () => {
      if (openDialogStack[openDialogStack.length - 1]?.token !== token) return;
      const el = ref.current;
      if (!el || isDialogHostInert(el)) return;
      const active = document.activeElement;
      if (active && el.contains(active)) return;
      restoreDialogFocus(el, true);
    };
    window.addEventListener("keydown", onWinKey);
    if (typeof document.addEventListener === "function") document.addEventListener("focusin", onFocusIn);
    return () => {
      window.removeEventListener("keydown", onWinKey);
      if (typeof document.removeEventListener === "function") document.removeEventListener("focusin", onFocusIn);
      if (!isDialogHostInert(prev)) prev?.focus();
    };
  }, [open, token]);
  if (!open) return null;
  const onKey = (e: React.KeyboardEvent) => handleDialogKeyDown(e, ref.current, onClose);
  const content = (
    <>
      <div className="overlay" style={{ zIndex: overlayZ }} onClick={onClose} />
      <div ref={ref} className={`dialog ${className}`} style={{ zIndex: dialogZ }} data-dialog-depth={depth} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} onKeyDown={onKey}>
        {tone && !hideTitle ? (
          <div className="dialog-head dialog-head-tone" data-tone={tone}>
            <span className="dialog-ico" aria-hidden="true"><Icon as={tone === "danger" ? Trash2 : CircleHelp} size={18} /></span>
            <h2 id={titleId} className="card-title">{title}</h2>
          </div>
        ) : <h2 id={titleId} className={hideTitle ? "sr-only" : "card-title dialog-head"}>{title}</h2>}
        {children}
      </div>
    </>
  );
  const portalTarget = getDialogPortalTarget();
  return portalTarget ? createPortal(content, portalTarget) : content;
}

/** Boş durum: tek kalıp. `icon` verilirse ortalanmış büyük biçim; `action` en fazla bir düğme. */
export function EmptyState({ title, hint, icon, action, tone }: { title: string; hint?: string; icon?: LucideIcon; action?: ReactNode; tone?: "error" }) {
  return (
    <div className="empty" data-size={icon ? "lg" : undefined} data-tone={tone}>
      {icon && <span className="empty-ico" aria-hidden="true"><Icon as={icon} size={22} /></span>}
      <strong>{title}</strong>
      {hint && <span className="empty-hint">{hint}</span>}
      {action}
    </div>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

/** Tek ikon ailesi (lucide), tek çizgi kalınlığı. */
export function Icon({ as: C, size = 16 }: { as: LucideIcon; size?: number }) {
  return <C size={size} strokeWidth={1.5} aria-hidden="true" />;
}

/** Açık/kapalı ayarı: tek anahtar (role=switch). Sıra ve anlam her yerde aynı: sağ = açık. */
export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange(v: boolean): void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" className="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}>
      <i aria-hidden="true" />
    </button>
  );
}

/** Radyo grubunda ok/Home/End tuşları seçimi komşu seçeneğe taşır. */
export function radioGroupKeyDown(e: ReactKeyboardEvent<HTMLElement>): void {
  const radios = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]:not(:disabled)'));
  const at = radios.indexOf(e.target as HTMLElement);
  if (at < 0) return;
  const to = stepIndexByKey(e.key, at, radios.length);
  if (to === null) return;
  e.preventDefault();
  radios[to].focus();
  radios[to].click();
}

/** Ok/Home/End tuşunun hedef seçenek sırası; gezinme tuşu değilse null. */
export function stepIndexByKey(key: string, index: number, count: number): number | null {
  if (count <= 0) return null;
  if (key === "ArrowRight" || key === "ArrowDown") return (index + 1) % count;
  if (key === "ArrowLeft" || key === "ArrowUp") return (index - 1 + count) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
}

/** Üç seçenekli denetim gibi küçük radyo grubu. */
export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: { id: T; label: string }[]; onChange(v: T): void; label: string;
}) {
  return (
    <div className="seg" role="radiogroup" aria-label={label} onKeyDown={radioGroupKeyDown}>
      <SlideMarker selector='[aria-checked="true"]' active={value} className="seg-ind" />
      {options.map((o) => (
        <button key={o.id} type="button" role="radio" aria-checked={o.id === value} tabIndex={o.id === value ? 0 : -1} onClick={() => onChange(o.id)}>{o.label}</button>
      ))}
    </div>
  );
}
