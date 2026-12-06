// P48/P49 tarayıcı URL doğrulama, temizleme ve hariç tutma eşleşmesi (G3, G4, G8, G9, G11).
// Saf işlevler: DOM veya ağ bağımlılığı yok; Vitest ile doğrudan doğrulanır.
import { isRebindingHost, isSafeHttpUrl } from "../lib/daemon";
import type { BrowserExclusions } from "../lib/protocol.gen";
import { BROWSER_TEXT_MAX } from "./ipc";

/** Varsayılan (silinemez) hariç tutma kalıplarının istemci yedeği (daemon yanıtı gelene dek fail-closed). */
export const DEFAULT_EXCLUSION_PATTERNS: readonly string[] = [
  "turkiye.gov.tr",
  "edevlet.gov.tr",
  "enabiz.gov.tr",
  "mhrs.gov.tr",
  "gib.gov.tr",
  "sgk.gov.tr",
  "uyap.gov.tr",
  "*bank*",
  "garantibbva.com.tr",
  "isbank.com.tr",
  "akbank.com",
  "yapikredi.com.tr",
  "ziraatbank.com.tr",
  "vakifbank.com.tr",
  "halkbank.com.tr",
  "qnb.com.tr",
  "denizbank.com",
  "enpara.com",
  "papara.com",
  "iyzico.com",
  "bitwarden.com",
  "1password.com",
  "keepassxc.org",
  "proton.me",
  "localhost",
  "*.local",
];

/** G8(c): kimlik doğrulama / sıfırlama yolları geçmişe kaydedilmez. */
export const AUTH_PATH_SEGMENTS: readonly string[] = [
  "/oauth",
  "/callback",
  "/auth",
  "/login",
  "/signin",
  "/sso",
  "/saml",
  "/reset-password",
  "/magic-link",
];

/** G10(3): sıfır genişlikli ve BiDi kontrol karakterleri. */
const BIDI_AND_ZW_RE = /[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g;
// eslint-disable-next-line no-control-regex
const CONTROL_TEST_RE = /[\u0000-\u001f\u007f]/;
// eslint-disable-next-line no-control-regex
const CONTROL_REPLACE_RE = /[\u0000-\u001f\u007f]/g;

/** G11: yerel dosya yolu, UNC, ozel/ veya .depolar/ dizgesi tespiti (fail-closed). */
export function containsForbiddenLocalPath(raw: string): boolean {
  if (!raw) return false;
  const s = raw.normalize("NFKC");
  if (/(?:^|[\s"'(<])file:/i.test(s) || /^file:/i.test(s.trim())) return true;
  if (/(?:^|[\s"'(<])[a-zA-Z]:\\/.test(s)) return true;
  if (s.includes("\\\\")) return true;
  // ASCII küçük harf + Türkçe ö/Ö kontrolü
  const lower = s.toLocaleLowerCase("tr-TR");
  if (/(?:^|[/\\])(?:ozel|özel|\.depolar)(?:[/\\]|$)/.test(lower)) return true;
  return false;
}

/** G3/G4/G11: adres çubuğu girdisini doğrular ve http(s) URL'sine normalize eder. */
export function normalizeAddressInput(
  raw: string,
): { ok: true; url: string } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (!trimmed) return { ok: false, error: "Adres boş olamaz." };
  if (trimmed.length > 2048) return { ok: false, error: "Adres çok uzun." };
  if (/\s/.test(trimmed) || CONTROL_TEST_RE.test(trimmed)) {
    return { ok: false, error: "Adreste boşluk veya geçersiz karakter var." };
  }
  if (containsForbiddenLocalPath(trimmed)) {
    return { ok: false, error: "Yerel dosya yolları ve özel dizinler yasaktır." };
  }

  let candidate = trimmed;
  const schemeMatch = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(trimmed);
  if (schemeMatch) {
    const scheme = schemeMatch[1].toLowerCase();
    if (scheme !== "http" && scheme !== "https") {
      return { ok: false, error: `Desteklenmeyen şema (${scheme}:) — yalnız http:// ve https:// açılabilir.` };
    }
  } else {
    // Şemasız girdi: yalnız geçerli alan adı biçimindeyse https:// ekle
    if (trimmed.startsWith("/") || trimmed.includes("\\")) {
      return { ok: false, error: "Yalnız http:// ve https:// adresleri açılabilir." };
    }
    candidate = `https://${trimmed}`;
  }

  // Kimlik bilgisi (user:pass@) açık hata verdirsin (G8a)
  try {
    const parsed = new URL(candidate);
    if (parsed.username || parsed.password) {
      return { ok: false, error: "Kimlik bilgisi (kullanıcı:parola@) içeren adresler reddedilir." };
    }
    if (isRebindingHost(parsed.hostname)) {
      return { ok: false, error: "Yerel adrese çözümlenen adlar (nip.io, sslip.io vb.) güvenlik nedeniyle engellenir." };
    }
  } catch {
    return { ok: false, error: "Geçerli bir web adresi değil." };
  }

  if (!isSafeHttpUrl(candidate)) {
    return { ok: false, error: "Yerel ağ, loopback veya yasaklı adreslere erişilemez." };
  }
  if (containsForbiddenLocalPath(candidate)) {
    return { ok: false, error: "Yerel dosya yolları ve özel dizinler yasaktır." };
  }
  return { ok: true, url: candidate };
}

/** G8(b): ?query ve #fragment bölümlerini tamamen soyar (yalnız scheme://host[:port]/path). */
export function stripQueryFragment(rawUrl: string): string {
  try {
    const u = new URL(rawUrl.trim());
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return `${u.origin}${u.pathname}`;
  } catch {
    return "";
  }
}

/** URL origin'ini döndürür; geçersizse null. */
export function originOf(rawUrl: string): string | null {
  try {
    const u = new URL(rawUrl.trim());
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    return u.origin;
  } catch {
    return null;
  }
}

/** IDNA/Punycode + ASCII küçük harf + portsuz/son noktasız host (Türkçe I→ı hatasına düşmez). */
export function normalizeHost(rawHostOrUrl: string): string {
  const s = rawHostOrUrl.trim();
  if (!s) return "";
  try {
    const u = /^https?:\/\//i.test(s) ? new URL(s) : new URL(`https://${s}`);
    return u.hostname.replace(/\.+$/, "").toLowerCase();
  } catch {
    return "";
  }
}

/** G9(1): ham IPv4 / IPv6 / sayısal IP literal tespiti. */
export function isRawIpHost(host: string): boolean {
  if (!host) return false;
  if (host.startsWith("[") && host.endsWith("]")) return true;
  if (host.includes(":")) return true;
  if (/^\d+(?:\.\d+){0,3}$/.test(host)) return true;
  if (/^0x[0-9a-f]+$/i.test(host)) return true;
  return false;
}

function escapeRegex(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * G9(2-3): IDNA/Punycode normalize + tam etiket sınırı hariç tutma eşleşmesi.
 * - `turkiye.gov.tr` veya `*.turkiye.gov.tr` -> `turkiye.gov.tr` ve `giris.turkiye.gov.tr` eşleşir,
 *   `not-turkiye.gov.tr` eşleşmez.
 * - `*bank*` gibi orta jokerli kalıplar yalnız ana alan adı etiketlerinde denetlenir.
 */
export function matchesExclusionPattern(rawHost: string, rawPattern: string): boolean {
  const host = normalizeHost(rawHost);
  if (!host) return false;
  const pat = rawPattern.trim();
  if (!pat) return false;

  // Orta joker (ör. *bank*)
  if (pat.includes("*") && !pat.startsWith("*.")) {
    const asciiPat = pat.toLowerCase().replace(/\.+$/, "");
    const re = new RegExp(`^${asciiPat.split("*").map(escapeRegex).join(".*")}$`, "i");
    const labels = host.split(".").filter(Boolean);
    return labels.some((label) => re.test(label));
  }

  const stripped = pat.startsWith("*.") ? pat.slice(2) : pat;
  const normPat = normalizeHost(stripped);
  if (!normPat) return false;
  return host === normPat || host.endsWith(`.${normPat}`);
}

/** G9: URL hariç tutulan alan adına mı ait? Bozuk URL veya ham IP fail-closed (true). */
export function isHostExcluded(rawUrl: string, exclusions: BrowserExclusions | null): boolean {
  if (!rawUrl.trim()) return false;
  const host = normalizeHost(rawUrl);
  if (!host || isRawIpHost(host)) return true;
  // Bozuk/eksik daemon yanıtı (ör. {}) fail-closed: istemci yedeği kullanılır, istisna fırlatılmaz.
  const patterns = Array.isArray(exclusions?.defaults) && Array.isArray(exclusions?.custom)
    ? [...exclusions.defaults, ...exclusions.custom]
    : DEFAULT_EXCLUSION_PATTERNS;
  return patterns.some((p) => matchesExclusionPattern(host, p));
}

/** G8(c): URL yolu kimlik doğrulama segmenti içeriyor mu? */
export function isAuthPath(rawUrl: string): boolean {
  try {
    const path = new URL(rawUrl.trim()).pathname.toLowerCase();
    return AUTH_PATH_SEGMENTS.some((seg) => path === seg || path.startsWith(`${seg}/`) || path.includes(`${seg}/`) || path.endsWith(seg));
  } catch {
    return true;
  }
}

/** G8(d): başlığı kontrol karakterlerinden arındırır ve 160 karakterle sınırlar. */
export function sanitizeTitle(raw: string): string {
  return Array.from(raw.replace(CONTROL_REPLACE_RE, " ").replace(/\s+/g, " ").trim()).slice(0, 160).join("").trim();
}

/** G10(3): görünür metinden BiDi/sıfır genişlikli karakterleri temizler ve 12.288 karakterle keser. */
export function sanitizeSharedText(raw: string, maxChars = BROWSER_TEXT_MAX): string {
  const cleaned = raw.replace(BIDI_AND_ZW_RE, "").replace(/\r\n?/g, "\n").trim();
  if (cleaned.length <= maxChars) return cleaned;
  return cleaned.slice(0, maxChars);
}

/** Kullanıcı özel hariç tutma girdisini doğrular (ör. `ornek.com`, `*.ornek.com`). */
export function normalizeExclusionPatternInput(raw: string): string | null {
  const trimmed = raw.trim().replace(/^https?:\/\//i, "").split("/")[0]?.trim() ?? "";
  if (!trimmed || trimmed.length > 253 || /\s/.test(trimmed)) return null;
  if (trimmed.startsWith("*.")) {
    const rest = normalizeHost(trimmed.slice(2));
    return rest ? `*.${rest}` : null;
  }
  if (trimmed.includes("*")) {
    // Sadece harf/rakam/tire/yıldız izinli
    const clean = trimmed.toLowerCase();
    return /^[a-z0-9*-]+$/.test(clean) && /[a-z0-9]{2,}/.test(clean) ? clean : null;
  }
  const host = normalizeHost(trimmed);
  return host && host.includes(".") ? host : null;
}
