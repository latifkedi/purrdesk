// Paket D: hava konumu yardımcıları (saf). Karşılaştırma daemon'daki weather.fold ile aynı kuralla: Türkçe İ/I, ı/i,
// şapka ve büyük/küçük harf duyarsız; boşluk sadeleşir.
import type { DataPanel, WeatherPlace } from "./protocol.gen";

const ASCII: Record<string, string> = { ı: "i", ş: "s", ğ: "g", ü: "u", ö: "o", ç: "c", â: "a", î: "i", û: "u" };

export function foldPlace(value: string): string {
  const low = value.normalize("NFC").replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase();
  return low.replace(/[ışğüöçâîû]/g, (c) => ASCII[c] ?? c).split(/\s+/).filter(Boolean).join(" ");
}

export const samePlace = (a: string | null | undefined, b: string | null | undefined): boolean =>
  a != null && b != null && foldPlace(a) === foldPlace(b);

/** "Çankaya" + alt satır "Ankara, Türkiye"; il merkezinde il adı tekrar yazılmaz. */
export function placeDetail(p: WeatherPlace): string {
  const parts = [p.admin1 && !samePlace(p.admin1, p.name) ? p.admin1 : null, p.country].filter(Boolean);
  return parts.join(", ");
}

/** Hedeflenen şehir adı hiç eşleşmezse (ör. API farklı ad döndürürse) beklemenin üst süresi (ms). */
export const WEATHER_PENDING_TIMEOUT_MS = 60_000;

export interface WeatherPendingBaseline {
  targetCity: string;
  lastError: string | null;
  lastErrorAt: number | null;
  generatedAt: number | null;
}

/**
 * Hava şehir değişikliğinde "yenileniyor" durumunun sürüp sürmeyeceğini hesaplar.
 * - Hedeflenen şehir (`targetCity`) verisi gelince bekleme biter.
 * - Yeni bir hata oluştuğunda (`last_error` / `last_error_at`) bekleme biter.
 * - Hızlı iki şehir seçiminde `generated_at` güncellense bile gelen şehir `targetCity` ile uyuşmuyorsa
 *   (ilk şehrin geç gelen yanıtıysa) hemen sıfırlanmaz; üst süre aşımı (`WEATHER_PENDING_TIMEOUT_MS`) korur.
 */
export function isWeatherWaiting(
  targetCity: string | null,
  pendingAt: number | null,
  currentLocation: string,
  panel: Pick<DataPanel, "last_error" | "last_error_at" | "generated_at">,
  baseline?: WeatherPendingBaseline | null,
  now: number = Date.now(),
): boolean {
  if (targetCity === null) return false;
  if (samePlace(targetCity, currentLocation)) return false;
  if (pendingAt != null && now - pendingAt >= WEATHER_PENDING_TIMEOUT_MS) return false;
  if (baseline && samePlace(baseline.targetCity, targetCity)) {
    if (panel.last_error && (panel.last_error !== baseline.lastError || panel.last_error_at !== baseline.lastErrorAt)) {
      return false;
    }
  }
  if (pendingAt != null) {
    if (panel.last_error && (panel.last_error_at == null || panel.last_error_at >= pendingAt)) return false;
  } else if (panel.last_error) {
    return false;
  }
  return true;
}

/** Arama gecikmesi: yazarken her tuşta istek gitmesin. */
export const SEARCH_DEBOUNCE_MS = 300;
