// Madde 12 + 10 + v0.4 P5: ilk açılış animasyonu, Tanışma akışı ve rehber turu için saf mantık (DOM'suz; vitest düğüm ortamında sınanır).
import { TANISMA_STATUS_KEY } from "../components/tanisma/tanismaLogic";
import type { TanismaStatus } from "../components/tanisma/tanismaLogic";
import { LAYOUT_KEY } from "../terminal/layout";

/** Daemon ayar anahtarları (kalıcı kaynak). Yeniden kurulum/sürüm yükseltmede veri silinmediği sürece tekrar oynamaz. */
export const INTRO_KEY = "ilk_acilis_goruldu";
export const TOUR_KEY = "tur_goruldu";
/** v0.4 P5: eski sürümden (v0.3) yükselten kullanıcıya bir kez gösterilen nazik Tanışma daveti görüldü mü? */
export const TANISMA_INVITE_SEEN_KEY = "tanisma_davet_goruldu";
/** localStorage yedekleri (web görünümü temizlenirse daemon ayarı, daemon sıfırlanırsa bu yedek korur). */
export const LOCAL_INTRO = "masa.ilk_acilis_goruldu";
export const LOCAL_TOUR = "masa.tur_goruldu";
/** İlk kurulumda tanıtım oynayınca tur "aday" olur; tamamlanana/atlanana dek kalır. */
export const LOCAL_TOUR_CANDIDATE = "masa.tur_aday";
/** v0.4 P5: ilk kurulumda tanıtım oynayınca Tanışma Sihirbazı "aday" olur (Kurulum bittikten sonra çıkar). */
export const LOCAL_TANISMA_CANDIDATE = "masa.tanisma_aday";
/** v0.4 P5: Tanışma durumu localStorage yedeği ve sekmeler/pencereler arası eşitleme anahtarı. */
export const LOCAL_TANISMA_STATUS = "masa.tanisma_durum";
/** v0.4 P5: v0.3 yükseltme nazik daveti görüldü localStorage yedeği. */
export const LOCAL_TANISMA_INVITE_SEEN = "masa.tanisma_davet_goruldu";
/** v0.4 P5: çoklu pencere/çift açılışta aynı anda iki otomatik Tanışma penceresi açılmasını önleyen kısa kilit. */
export const LOCAL_TANISMA_LOCK = "masa.tanisma_kilit";
/** Yenileme ortasında tur kaldığı adımdan sürsün (pencere başına). */
export const SESSION_TOUR_STEP = "masa.tur_adim";

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function readFlag(store: Store | undefined, key: string): boolean {
  try { return store?.getItem(key) === "1"; } catch { return false; }
}
export function writeFlag(store: Store | undefined, key: string, on: boolean): void {
  try { if (on) store?.setItem(key, "1"); else store?.removeItem(key); } catch { /* özel pencere / kapalı depolama */ }
}
export function safeLocal(): Store | undefined {
  try { return typeof localStorage === "undefined" ? undefined : localStorage; } catch { return undefined; }
}
export function safeSession(): Store | undefined {
  try { return typeof sessionStorage === "undefined" ? undefined : sessionStorage; } catch { return undefined; }
}

/** Bu anahtarlardan biri varsa kullanıcı Masa'yı zaten kullanmış: sürüm yükseltmesinde tanıtım/tur çıkmaz. */
const USED_KEYS = ["ui_state", "project_pins", "setup_dismissed", LAYOUT_KEY];

export type FirstRun = "intro" | "seen" | "existing";

export function decideFirstRun(settings: Record<string, unknown>, local: { intro: boolean }): FirstRun {
  if (settings[INTRO_KEY] === true || local.intro) return "seen";
  if (USED_KEYS.some((k) => settings[k] !== undefined)) return "existing";
  return "intro";
}

/**
 * Tanıtımı başlatma kararı. Daemon ayarları (snapshot) gelmeden KESİN karar verilemez: "wait".
 * Beklerken tanıtım oynatılmaz (mevcut kullanıcı yavaş daemon yüzünden tanıtım görmesin); daemon hiç gelmezse
 * karar verilmez, bir sonraki bağlantıda (loaded) değerlendirilir.
 */
export type IntroPlan = FirstRun | "wait";
export function introPlan(s: { loaded: boolean; settings: Record<string, unknown>; localIntro: boolean }): IntroPlan {
  if (!s.loaded) return "wait";
  return decideFirstRun(s.settings, { intro: s.localIntro });
}

/** `endedThisSession`: bu oturumda tur zaten bitti/atlandı/yapılamadı; bayrak yazılamasa bile (özel mod + daemon hatası) tekrar başlamaz. */
export function tourDue(settings: Record<string, unknown>, local: { tour: boolean; candidate: boolean; endedThisSession?: boolean }): boolean {
  if (local.endedThisSession) return false;
  if (settings[TOUR_KEY] === true || local.tour) return false;
  return local.candidate;
}

/** Tanıtımı atlatan tuşlar (yalnız odak tanıtım içindeyken geçerli). */
export const isSkipKey = (key: string): boolean => key === "Escape" || key === " " || key === "Spacebar" || key === "Enter";

export interface IntroTiming { holdAt: number; fadeMs: number }
/** Animasyon süresi 2-3 sn (toplam ≈ holdAt + fadeMs); azaltılmış harekette tek kare + kısa solma. */
export function introTiming(reduced: boolean): IntroTiming {
  return reduced ? { holdAt: 900, fadeMs: 250 } : { holdAt: 2400, fadeMs: 450 };
}

/**
 * Animasyon bitince arayüz yalnız daemon hazırsa açılır. Başlatılıyor beklemesi sürerken son kare tutulur;
 * hata/uyuşmazlık/bağlantı yok durumlarında beklemez (altındaki hata ekranı görünür).
 */
export function introCanRelease(s: { loaded: boolean; conn: string; starting: boolean }): boolean {
  if (s.loaded) return true;
  if (s.starting) return false;
  return s.conn !== "connecting" && s.conn !== "online";
}

// ---- Rehber turu ----

export interface TourStep {
  id: string;
  selector: string;
  title: string;
  body: string;
  /** Adım açılırken gidilecek görünüm (yoksa bulunulan sayfada kalır). */
  view?: "home" | "panels" | "panel" | "settings" | "terminals" | "projects";
  panelId?: string;
  /** true: hedef tur başında DOM'da yoksa adım baştan elenir (ör. başka pakette gelen Worktree sayfası). */
  optional?: boolean;
}

export const TOUR_STEPS: TourStep[] = [
  { id: "home", selector: '[data-tour="home-projects"]', view: "home", title: "Ana ekran ve proje kartları",
    body: "Vault'taki projelerin burada kart olarak görünür. Karttan projeyi açar, çalışan ajanlarını ve son durumunu görürsün." },
  { id: "terminals", selector: '[data-tour="nav-terminals"]', title: "Terminaller",
    body: "Claude, Antigravity ve Codex ajanları burada terminalde çalışır. Soldaki “Yeni terminal” düğmesiyle yenisini açarsın." },
  { id: "sidebar", selector: '[data-tour="sidebar"]', title: "Yan panel",
    body: "Ana ekran, terminaller, projeler, paneller, şefler, notlar ve ayarlar arasında buradan geçersin." },
  { id: "panels", selector: '[data-tour="panel-tabs"], [data-tour="data-page"]', view: "panels", panelId: "haber", title: "Paneller: haber ve piyasa",
    body: "Haberler kategori sekmelerine, piyasa BIST, S&P 500, kripto ve döviz gruplarına ayrılır. Sekmeleri ok tuşlarıyla da gezebilirsin." },
  { id: "ideas", selector: '[data-tour="panel-ideas"]', view: "panel", panelId: "ideas", title: "Fikirler",
    body: "Bir ajana “fikir: …” diye başlayan bir cümle yazarsan fikir burada demlenmeye bırakılır; hemen plana dönmez." },
  { id: "limit", selector: '[data-tour="panel-limit"]', view: "panel", panelId: "limit", title: "Limit ve API bütçesi",
    body: "Hesapların beş saatlik ve haftalık kullanımı burada. Kendi API anahtarını Ayarlar'dan ekleyip bütçe sınırı koyabilirsin." },
  { id: "settings", selector: '[data-tour="settings-page"]', view: "settings", title: "Ayarlar",
    body: "Tema, bildirimler, hesaplar ve API anahtarları burada. Bu turu ve açılış tanıtımını da buradan yeniden başlatabilirsin." },
];

export const STEP_BY_ID: Record<string, TourStep> = Object.fromEntries(TOUR_STEPS.map((s) => [s.id, s]));

/** Tur başındaki adım listesi: yalnız `optional` olup hedefi olmayanlar elenir. */
export function initialStepIds(steps: TourStep[], exists: (selector: string) => boolean): string[] {
  return steps.filter((s) => !s.optional || exists(s.selector)).map((s) => s.id);
}

/**
 * Hedefi bulunamayan adımı listeden çıkarır. Yön ileriyse aynı sıradaki (yani bir sonraki) adıma, geriyse bir öncekine düşer.
 * `pos: null` = gidecek adım kalmadı (turu bitir).
 */
export function dropStep(ids: string[], pos: number, dir: 1 | -1): { ids: string[]; pos: number | null } {
  const next = ids.filter((_, i) => i !== pos);
  if (next.length === 0) return { ids: next, pos: null };
  if (dir === 1) return pos >= next.length ? { ids: next, pos: null } : { ids: next, pos };
  return { ids: next, pos: Math.max(0, pos - 1) };
}

export interface Rect { left: number; top: number; width: number; height: number }
export const rectVisible = (r: Rect | null | undefined): r is Rect => !!r && r.width > 0 && r.height > 0;

export interface Placement { left: number; top: number; side: "bottom" | "top" | "right" | "left" | "center" }

/** Açıklama kartının konumu: önce altı, üstü, sağı, solu dener; sığmazsa görünür alana sıkıştırır. */
export function placeCard(
  target: Rect | null, card: { w: number; h: number }, vp: { w: number; h: number }, gap = 14, margin = 8,
): Placement {
  const clampX = (x: number) => Math.min(Math.max(margin, x), Math.max(margin, vp.w - card.w - margin));
  const clampY = (y: number) => Math.min(Math.max(margin, y), Math.max(margin, vp.h - card.h - margin));
  if (!target) return { left: clampX((vp.w - card.w) / 2), top: clampY((vp.h - card.h) / 2), side: "center" };
  const cx = target.left + target.width / 2 - card.w / 2;
  const cy = target.top + target.height / 2 - card.h / 2;
  const fits = {
    bottom: target.top + target.height + gap + card.h + margin <= vp.h,
    top: target.top - gap - card.h >= margin,
    right: target.left + target.width + gap + card.w + margin <= vp.w,
    left: target.left - gap - card.w >= margin,
  };
  if (fits.bottom) return { left: clampX(cx), top: target.top + target.height + gap, side: "bottom" };
  if (fits.top) return { left: clampX(cx), top: target.top - gap - card.h, side: "top" };
  if (fits.right) return { left: target.left + target.width + gap, top: clampY(cy), side: "right" };
  if (fits.left) return { left: target.left - gap - card.w, top: clampY(cy), side: "left" };
  // Hedef çok büyük (pencerenin çoğunu kaplıyor): kart altta ortalı, hedefin üstüne biner.
  return { left: clampX(cx), top: clampY(vp.h - card.h - margin), side: "bottom" };
}

export function padRect(r: Rect, pad = 6): Rect {
  return { left: r.left - pad, top: r.top - pad, width: r.width + pad * 2, height: r.height + pad * 2 };
}

/** Hedef pencere dışındaysa kaydırılmalı mı. */
export function needsScroll(r: Rect, vp: { w: number; h: number }): boolean {
  return r.top < 0 || r.left < 0 || r.top + r.height > vp.h || r.left + r.width > vp.w;
}

// ---- v0.4 P5: Tanışma ilk açılış akışı, kalıcılık, yükseltme daveti ve çoklu pencere eşitlemesi ----

const VALID_TANISMA_STATUS = new Set<string>(["baslamadi", "devam_ediyor", "tamamlandi", "reddedildi"]);

export function asTanismaStatus(raw: unknown): TanismaStatus | null {
  return typeof raw === "string" && VALID_TANISMA_STATUS.has(raw) ? (raw as TanismaStatus) : null;
}

export function readLocalTanismaStatus(store: Store | undefined): TanismaStatus | null {
  try {
    return asTanismaStatus(store?.getItem(LOCAL_TANISMA_STATUS));
  } catch {
    return null;
  }
}

export function writeLocalTanismaStatus(store: Store | undefined, status: TanismaStatus): void {
  try {
    store?.setItem(LOCAL_TANISMA_STATUS, status);
  } catch {
    // özel pencere / kapalı depolama: daemon ayarı tek kaynak olarak sürer
  }
}

/**
 * Tanışma durumunu öncelik sırasıyla çözer:
 * 1) Canlı daemon yanıtı (`daemonStatus`) — oturum içinde `tanisma.get/save_draft/finish/dismiss`'ten gelen son durum
 * 2) Daemon kalıcı ayarı (`settings[TANISMA_STATUS_KEY]`) — `localStorage` temizlense/kapalı olsa bile öncelikli
 * 3) `localStorage` yedeği (`localStatus`) — daemon ayarı yoksa yedek koruma
 * 4) Varsayılan `"baslamadi"`
 */
export function resolveTanismaStatus(
  settings: Record<string, unknown>,
  daemonStatus: TanismaStatus | null | undefined,
  localStatus: TanismaStatus | null | undefined,
): TanismaStatus {
  if (daemonStatus) return daemonStatus;
  const fromDaemonSetting = asTanismaStatus(settings[TANISMA_STATUS_KEY]);
  if (fromDaemonSetting) return fromDaemonSetting;
  if (localStatus) return localStatus;
  return "baslamadi";
}

export type TanismaFlow = "wait" | "auto_open" | "gentle_invite" | "resume_banner" | "none";

export interface TanismaFlowInput {
  loaded: boolean;
  settings: Record<string, unknown>;
  daemonStatus?: TanismaStatus | null;
  localStatus?: TanismaStatus | null;
  localCandidate: boolean;
  localInviteSeen: boolean;
  localIntro: boolean;
  endedThisSession?: boolean;
}

/**
 * v0.4 P5 akış kararı:
 * - Daemon ayarları gelmeden (`!loaded`) karar verilmez: `"wait"`.
 * - `"tamamlandi"` veya `"reddedildi"` ise tekrar zorla açılmaz: `"none"`.
 * - `"devam_ediyor"` ise modal zorlamaz; göze batmayan `"resume_banner"` önerir.
 * - `"baslamadi"` iken:
 *   - Sıfır kurulumda (`localCandidate` veya `decideFirstRun === "intro"`): `"auto_open"` (Intro → Setup → Tanışma → Tour).
 *   - Eski sürümden yükseltmede (`USED_KEYS`/`ilk_acilis_goruldu` var, `tanisma_durum` ayarı yok): bir kez `"gentle_invite"`, zorlama yok.
 */
export function decideTanismaFlow(input: TanismaFlowInput): TanismaFlow {
  if (!input.loaded) return "wait";
  const status = resolveTanismaStatus(input.settings, input.daemonStatus, input.localStatus);
  if (status === "tamamlandi" || status === "reddedildi") return "none";
  if (status === "devam_ediyor") return "resume_banner";

  const firstRun = decideFirstRun(input.settings, { intro: input.localIntro });
  const isFresh = input.localCandidate || firstRun === "intro";
  if (isFresh) {
    return input.endedThisSession ? "none" : "auto_open";
  }

  const inviteSeen = input.settings[TANISMA_INVITE_SEEN_KEY] === true || input.localInviteSeen;
  const hadExplicitSetting = asTanismaStatus(input.settings[TANISMA_STATUS_KEY]) !== null;
  if (!inviteSeen && !hadExplicitSetting) {
    return "gentle_invite";
  }
  return "none";
}

/** Çoklu pencere / çift açılış koruması: kısa süreli lider kilidi (varsayılan 15 sn). */
export const TANISMA_LOCK_TTL_MS = 15_000;

export function tryAcquireTanismaLock(
  store: Store | undefined,
  ownerId: string,
  nowMs = Date.now(),
  ttlMs = TANISMA_LOCK_TTL_MS,
): boolean {
  if (!store) return true;
  try {
    const raw = store.getItem(LOCAL_TANISMA_LOCK);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<{ owner: string; at: number }>;
      if (typeof parsed.owner === "string" && typeof parsed.at === "number") {
        if (parsed.owner !== ownerId && nowMs - parsed.at < ttlMs && nowMs >= parsed.at - 5000) {
          return false;
        }
      }
    }
    store.setItem(LOCAL_TANISMA_LOCK, JSON.stringify({ owner: ownerId, at: nowMs }));
    return true;
  } catch {
    return true;
  }
}

export function releaseTanismaLock(store: Store | undefined, ownerId: string): void {
  if (!store) return;
  try {
    const raw = store.getItem(LOCAL_TANISMA_LOCK);
    if (!raw) return;
    const parsed = JSON.parse(raw) as Partial<{ owner: string }>;
    if (parsed.owner === ownerId) store.removeItem(LOCAL_TANISMA_LOCK);
  } catch {
    // sessizce geç
  }
}

/**
 * v0.4 P5: Esc / pencere X / dış tıklama ile kapatırken reddetme uyarısı gerekir mi?
 * Tamamlanmış ya da zaten reddedilmiş kayıtta uyarı yok (yeniden açan kullanıcı yalnız kapatır);
 * yarım kalmışsa yalnız kendiliğinden açılan pencerede sorulur (Ayarlar'dan açıp ara veren kişiye baskı yok).
 */
export function shouldWarnOnTanismaClose(status: TanismaStatus | null | undefined, autoOpened: boolean): boolean {
  if (status === "tamamlandi" || status === "reddedildi") return false;
  if (status === "devam_ediyor") return autoOpened;
  return true;
}
