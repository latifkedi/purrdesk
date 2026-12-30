// Port ve token kaynağı: Tauri'de `daemon_info` komutu, tarayıcıda (geliştirme/test) adres satırı.
import type { DaemonInfo } from "./socket";
import { t as L } from "./dil";

interface TauriWindow {
  __TAURI_INTERNALS__?: { invoke(cmd: string, args?: unknown): Promise<unknown> };
}

const tauri = () => (typeof window === "undefined" ? undefined : (window as unknown as TauriWindow).__TAURI_INTERNALS__);

export const insideTauri = () => tauri() !== undefined;

let devInfo: DaemonInfo | null = null;
/** Bağlı daemon'un gerçek portu (kullanıcı başına otomatik; sabit 8770 değil). Dış bağlantı denetimi bunu da reddeder. */
let daemonPort: number | null = null;

function remember(info: DaemonInfo | null): DaemonInfo | null {
  if (info) daemonPort = info.port;
  return info;
}

/** Geliştirme: ?port=8780&token=... okunur, adres satırından hemen silinir; yalnız bellekte durur. */
function readDevInfo(): DaemonInfo | null {
  if (devInfo) return devInfo;
  const q = new URLSearchParams(window.location.search);
  const port = Number(q.get("port"));
  const token = q.get("token");
  if (!port || !token) return null;
  devInfo = { port, token };
  window.history.replaceState(window.history.state, "", window.location.pathname + window.location.hash);
  return devInfo;
}

/** Kabuğun daemon'u başlatamadığında verdiği neden (P24): Türkçe neden, başlangıç günlüğü yolu, stderr kuyruğu. */
export interface StartError { reason: string; logPath: string | null; tail: string[] }

/** `daemon_info` reddi: kabuk {reason, log_path, tail} nesnesi ya da (eski/beklenmeyen) düz metin yollar. */
export function parseStartError(e: unknown): StartError {
  if (typeof e === "string" && e.trim()) return { reason: e.trim(), logPath: null, tail: [] };
  const o = e as { reason?: unknown; log_path?: unknown; tail?: unknown } | null;
  if (o && typeof o === "object" && typeof o.reason === "string" && o.reason.trim()) {
    const tail = Array.isArray(o.tail) ? o.tail.filter((l): l is string => typeof l === "string").slice(-20) : [];
    return { reason: o.reason.trim(), logPath: typeof o.log_path === "string" && o.log_path ? o.log_path : null, tail };
  }
  return { reason: L("Daemon başlatılamadı (kabuk neden bildirmedi).", "The daemon could not start (the shell gave no reason)."), logPath: null, tail: [] };
}

/**
 * Daemon her başlangıçta yeni token üretir; bu yüzden her bağlanma denemesinde yeniden sorulur.
 * `onStartError`: Tauri'de başlatma hatası (ya da başarıda null) bildirilir; tarayıcıda hiç çağrılmaz.
 */
export async function getDaemonInfo(onStartError?: (e: StartError | null) => void): Promise<DaemonInfo | null> {
  const t = tauri();
  if (!t) return remember(readDevInfo());
  try {
    const info = (await t.invoke("daemon_info")) as Partial<DaemonInfo> | null;
    const ok = info && info.port && info.token ? { port: info.port, token: info.token } : null;
    onStartError?.(ok ? null : parseStartError(null));
    return remember(ok);
  } catch (e) {
    onStartError?.(parseStartError(e));
    return null;
  }
}

/** Tauri'de pencereyi ve kabuğu kapatır (`quit_app`); tarayıcıda yapacak bir şey yok. */
export async function quitApp(): Promise<void> {
  try {
    await tauri()?.invoke("quit_app");
  } catch {
    /* kabuk izinli değil: uygulama açık kalır */
  }
}

/** Kabuk komutu; hata kodu çağırana geçer. Tauri dışında yapacak bir şey yok. */
export async function invokeShell(cmd: string, args: unknown): Promise<void> {
  await tauri()?.invoke(cmd, args);
}

/** Windows'un klasör/dosya seçme penceresi. Vazgeçilirse ya da kabuk yoksa null. */
export async function pickPath(kind: "folder" | "file"): Promise<string | null> {
  const path = await tauri()?.invoke("yol_sec", { klasor: kind === "folder" });
  return typeof path === "string" && path ? path : null;
}

/** Tepsi menüsü ve kabuk iletişim kutuları arayüz diline uysun (`kabuk_dili`); Tauri dışında güvenli no-op. */
export async function syncShellLang(lang: "tr" | "en"): Promise<void> {
  try {
    await tauri()?.invoke("kabuk_dili", { lang });
  } catch {
    /* eski kabuk komutu bilmiyor: tepsi Windows dilinde kalır */
  }
}

/** Tepsi `quit_all` zamanlayıcısını iptal eder (`cancel_quit_all`); Tauri dışında güvenli no-op. */
export async function cancelQuitAll(): Promise<void> {
  try {
    await tauri()?.invoke("cancel_quit_all");
  } catch {
    /* kabuk komutu desteklemiyorsa ya da tarayıcıdaysa no-op */
  }
}

/** Kabuk izinli değilse sessizce başarısız olur; arayüz dosya açamaz (plan §4.8). */
export async function openLogs(): Promise<boolean> {
  const t = tauri();
  if (!t) return false;
  try {
    await t.invoke("open_logs");
    return true;
  } catch {
    return false;
  }
}

/** G4: IPv4 adresi loopback, özel ağ, link-local, CGNAT veya ayrılmış aralıkta mı? */
function isForbiddenIpv4(a: number, b: number): boolean {
  if (a === 0 || a === 10 || a === 127) return true;
  if (a === 100 && b >= 64 && b <= 127) return true;
  if (a === 169 && b === 254) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  if (a >= 224) return true;
  return false;
}

/** IPv6 adresini 8 adet 16-bit parçaya çözer; geçersizse null. */
function parseIpv6Hextets(raw: string): number[] | null {
  const addr = raw.toLowerCase();
  if (!addr || addr.includes("%")) return null;
  const halves = addr.split("::");
  if (halves.length > 2) return null;
  const parsePart = (part: string): number[] | null => {
    if (!part) return [];
    const tokens = part.split(":");
    const out: number[] = [];
    for (let i = 0; i < tokens.length; i++) {
      const tok = tokens[i];
      if (tok.includes(".")) {
        if (i !== tokens.length - 1) return null;
        const v4 = tok.split(".").map(Number);
        if (v4.length !== 4 || v4.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
        out.push((v4[0] << 8) | v4[1], (v4[2] << 8) | v4[3]);
      } else {
        if (!/^[0-9a-f]{1,4}$/.test(tok)) return null;
        out.push(parseInt(tok, 16));
      }
    }
    return out;
  };
  const left = parsePart(halves[0]);
  const right = halves.length === 2 ? parsePart(halves[1]) : [];
  if (!left || !right) return null;
  if (halves.length === 1) return left.length === 8 ? left : null;
  const missing = 8 - left.length - right.length;
  if (missing < 1) return null;
  return [...left, ...Array<number>(missing).fill(0), ...right];
}

/** Yerel adrese çözülen ad hizmetleri (DNS rebinding); Rust kabuğundaki url.rs `REBIND_SUFFIXES` ile aynı liste. */
export const REBIND_SUFFIXES = ["nip.io", "sslip.io", "xip.io", "localtest.me", "lvh.me", "traefik.me", "localhost.run"] as const;

export function isRebindingHost(rawHostname: string): boolean {
  const host = rawHostname.replace(/\.+$/, "").toLowerCase();
  return REBIND_SUFFIXES.some((d) => host === d || host.endsWith(`.${d}`));
}

/** G4: hostname loopback, özel ağ, link-local, *.localhost, *.local veya yasaklı IP mi? */
function isForbiddenHost(rawHostname: string): boolean {
  const host = rawHostname.replace(/\.+$/, "").toLowerCase();
  if (!host) return true;
  if (host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local")) return true;
  if (isRebindingHost(host)) return true;

  // IPv6 (WHATWG URL parantez içinde döndürür)
  if (host.startsWith("[") && host.endsWith("]")) {
    const h = parseIpv6Hextets(host.slice(1, -1));
    if (!h) return true;
    const allZero = h.every((x) => x === 0);
    const loopback = h.slice(0, 7).every((x) => x === 0) && h[7] === 1;
    if (allZero || loopback) return true;
    if ((h[0] & 0xfe00) === 0xfc00) return true; // fc00::/7 (ULA)
    if ((h[0] & 0xffc0) === 0xfe80) return true; // fe80::/10 (link-local)
    if ((h[0] & 0xff00) === 0xff00) return true; // ff00::/8 (multicast)
    // IPv4-mapped ::ffff:a.b.c.d
    if (h.slice(0, 5).every((x) => x === 0) && h[5] === 0xffff) {
      const a = (h[6] >> 8) & 0xff;
      const b = h[6] & 0xff;
      return isForbiddenIpv4(a, b);
    }
    return false;
  }

  // IPv4 (URL ayrıştırıcısı onluk/sekizlik/onaltılık biçimleri noktalı dörtlüye çevirir)
  const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (v4) {
    const nums = v4.slice(1).map(Number);
    if (nums.some((n) => n < 0 || n > 255)) return true;
    return isForbiddenIpv4(nums[0], nums[1]);
  }
  return false;
}

/** P14b + P48 (G3, G4): Yalnız genel http:// ve https:// adreslerini kabul eder; yasaklı şemalar, loopback, özel IP, eski sabit daemon portu (8770) ve bağlı daemon'un gerçek portu reddedilir. */
/** Bu bilgisayardaki geliştirme sayfası (localhost, 127.0.0.1, [::1]) mı? Purrdesk'in kendi servisinin portu sayılmaz. */
export function isLocalPageUrl(url: string): boolean {
  try {
    const u = new URL(url.trim());
    const port = u.port || (u.protocol === "https:" ? "443" : "80");
    return (u.protocol === "http:" || u.protocol === "https:") && !u.username && !u.password
      && ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname) && port !== "8770" && (daemonPort === null || port !== String(daemonPort));
  } catch {
    return false;
  }
}

export function isSafeHttpUrl(url: string): boolean {
  const u = url.trim();
  if (!u || u.length > 2048 || /\s/.test(u) || u.includes("\\")) return false;
  for (let i = 0; i < u.length; i++) {
    const code = u.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return false;
  }
  if (!/^https?:\/\//i.test(u)) return false;
  try {
    const parsed = new URL(u);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    if (!parsed.hostname || parsed.hostname.startsWith(".") || parsed.username || parsed.password) return false;
    if (parsed.port === "8770" || (daemonPort !== null && parsed.port === String(daemonPort))) return false;
    if (isForbiddenHost(parsed.hostname)) return false;
    return true;
  } catch {
    return false;
  }
}

export interface DesktopNotificationPayload {
  title: string;
  body: string;
  sessionId: string;
  terminalId: string | null;
  projectId: string | null;
}

/** Tauri kabuğunda sessiz masaüstü bildirimi gönderir; tarayıcıda false döner. */
export async function notifyDesktop(payload: DesktopNotificationPayload): Promise<boolean> {
  const t = tauri();
  if (!t) return false;
  try {
    await t.invoke("send_notification", payload);
    return true;
  } catch {
    return false;
  }
}

/** P14b: Haber başlığı adresini varsayılan tarayıcıda açar (yalnız http/https). */
export async function openExternalUrl(url: string): Promise<boolean> {
  if (!isSafeHttpUrl(url)) return false;
  const clean = url.trim();
  const t = tauri();
  if (t) {
    try {
      await t.invoke("open_url", { url: clean });
      return true;
    } catch {
      return false;
    }
  }
  if (typeof window !== "undefined" && typeof window.open === "function") {
    window.open(clean, "_blank", "noopener,noreferrer");
    return true;
  }
  return false;
}

/** W2-E madde 20: Obsidian'da vault'u (ve isteğe bağlı notu) açar. Hata iletisi (kurulu değil dahil) döner, başarıda null. */
export async function openObsidian(vault: string, file?: string | null): Promise<string | null> {
  const t = tauri();
  if (!t) return L("Obsidian bağlantısı yalnız Purrdesk uygulamasında açılır.", "Obsidian links only open in the Purrdesk app.");
  try {
    await t.invoke("open_obsidian", { vault, file: file ?? null });
    return null;
  } catch (e) {
    return typeof e === "string" ? e : (e as Error)?.message || L("Obsidian açılamadı", "Could not open Obsidian");
  }
}
