// İlk açılış: daemon henüz hazır değilken hata ekranı yerine "başlatılıyor" gösterilir (P22).
import type { ConnState } from "./socket";

/** Kabuk daemon'u başlatırken (ilk kurulumda .venv hazırlığı dahil) hata göstermeden beklenen üst sınır. */
export const STARTUP_GRACE_MS = 40_000;

/** Bu süreden sonra "başlatılıyor" ekranına "ilk kurulumda uzun sürebilir" notu eklenir. */
export const STARTUP_SLOW_MS = 8_000;

/**
 * Henüz hiç bağlanılmadıysa: bağlanma denemesi sürerken ya da (yalnız Tauri'de) pencere açılalı
 * STARTUP_GRACE_MS dolmadıysa "başlatılıyor"; ondan sonra gerçek hata ekranı.
 * Kabuk başlatma hatası bildirdiyse (startFailed) beklemeden hata ekranı.
 * Bir kez bağlanıldıysa (everOnline) hiçbir zaman başlatılıyor ekranı yok: kopma eski kurala göre işlenir.
 */
export function isStarting(conn: ConnState, everOnline: boolean, elapsedMs: number, inTauri: boolean, startFailed = false): boolean {
  if (everOnline) return false;
  if (!inTauri) return false; // tarayıcıda eski davranış: "Bağlanıyor" / hata ekranı
  if (startFailed) return false; // P24: kabuk kesin neden bildirdi; beklemeden göster
  if (conn === "connecting") return true;
  return conn === "offline" && elapsedMs < STARTUP_GRACE_MS;
}
