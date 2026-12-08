// saha(e): dahili tarayıcı sekmesi açılamadığında sade TR/EN yönlendirme. Kabuk (browser.rs) iletiyi
// `[tarayici:<neden>]` etiketiyle başlatır; teknik hata kodu yalnız kabuk loguna yazılır, burada gösterilmez.
import { kasaLang } from "./kasa";

export type TarayiciNeden = "webview2-eski" | "webview2-yok" | "zaman-asimi" | "kanca";
type Lang = "tr" | "en";

/** Microsoft'un resmi WebView2 Runtime indirme sayfası (Evergreen Bootstrapper / Standalone Installer). */
export const WEBVIEW2_INDIRME_URL = "https://developer.microsoft.com/microsoft-edge/webview2/";

const TR: Record<TarayiciNeden, string> = {
  "webview2-eski":
    "Dahili tarayıcı açılamadı: bilgisayardaki Microsoft Edge WebView2 Runtime eski. Windows Update'i çalıştır ya da aşağıdaki düğmeyle WebView2 Runtime'ın güncel sürümünü (Evergreen) indirip kur, sonra Purrdesk'i yeniden başlat.",
  "webview2-yok":
    "Dahili tarayıcı açılamadı: Microsoft Edge WebView2 Runtime bulunamadı ya da bozuk. Onarmak için: Ayarlar > Uygulamalar > Yüklü uygulamalar > Microsoft Edge WebView2 Runtime > Değiştir > Onar. Listede yoksa aşağıdaki düğmeyle indirip kur, sonra Purrdesk'i yeniden başlat.",
  "zaman-asimi":
    "Tarayıcı zamanında açılamadı. İlk açılışta tarayıcı profili hazırlanırken (yavaş disk ya da antivirüs taraması) bu olabilir. Biraz bekleyip \"Tekrar dene\"ye bas.",
  kanca:
    "Tarayıcının güvenlik ayarları kurulamadığı için sekme güvenlik amacıyla açılmadı. \"Tekrar dene\"ye bas; sürerse Purrdesk'i yeniden başlat.",
};

const EN: Record<TarayiciNeden, string> = {
  "webview2-eski":
    "The built-in browser could not open: Microsoft Edge WebView2 Runtime on this computer is out of date. Run Windows Update or use the button below to download and install the latest (Evergreen) WebView2 Runtime, then restart Purrdesk.",
  "webview2-yok":
    "The built-in browser could not open: Microsoft Edge WebView2 Runtime is missing or damaged. To repair it: Settings > Apps > Installed apps > Microsoft Edge WebView2 Runtime > Modify > Repair. If it is not listed, download and install it with the button below, then restart Purrdesk.",
  "zaman-asimi":
    "The browser did not open in time. This can happen on first launch while the browser profile is being set up (slow disk or antivirus scan). Wait a moment and press \"Try again\".",
  kanca:
    "The browser's security settings could not be applied, so the tab was not opened for safety. Press \"Try again\"; if it keeps happening, restart Purrdesk.",
};

const ETIKET = /^\[tarayici:(webview2-eski|webview2-yok|zaman-asimi|kanca)\]/;

/** Etiketli kabuk iletisinin nedenini döndürür; etiket yoksa null. */
export function tarayiciNeden(raw: string): TarayiciNeden | null {
  const m = ETIKET.exec(raw.trim());
  return m ? (m[1] as TarayiciNeden) : null;
}

/** Etiketli kabuk iletisini sade metne çevirir; etiket yoksa null. */
export function tarayiciText(raw: string, lang: Lang = kasaLang()): string | null {
  const neden = tarayiciNeden(raw);
  return neden ? (lang === "en" ? EN : TR)[neden] : null;
}

/** Düğme etiketleri. */
export function tarayiciDugme(lang: Lang = kasaLang()): { tekrar: string; indir: string } {
  return lang === "en" ? { tekrar: "Try again", indir: "Download WebView2" } : { tekrar: "Tekrar dene", indir: "WebView2'yi indir" };
}
