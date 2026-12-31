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

/** Ajan tarayıcı eylemi kodunu seçili dilde fiile çevirir (bilinmeyen kod olduğu gibi kalır). */
const EYLEM_TR: Record<string, string> = {
  click: "tıklıyor", type: "yazıyor", scroll: "kaydırıyor", navigate: "geziniyor",
  screenshot: "ekran görüntüsü alıyor", snapshot: "sayfayı okuyor", wait: "bekliyor", back: "geri dönüyor", key: "tuşa basıyor", batch: "adımları yapıyor", hover: "üzerine geliyor",
};
const EYLEM_EN: Record<string, string> = {
  click: "clicking", type: "typing", scroll: "scrolling", navigate: "navigating",
  screenshot: "taking a screenshot", snapshot: "reading the page", wait: "waiting", back: "going back", key: "pressing a key", batch: "doing several steps",
};
export function ajanEylem(action: string, lang: Lang = kasaLang()): string {
  return (lang === "en" ? EYLEM_EN : EYLEM_TR)[action] ?? action;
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

// Kabuk gezinme hatası: `sayfa yüklenemedi (<WebView2 COREWEBVIEW2_WEB_ERROR_STATUS>)`. Boş siyah chrome-error
// sayfası yerine panelde okunur hata kartı çizmek için kodu tür/neden/ipucuna çevirir.
export type TarayiciHataTuru =
  | "sertifika-adi" | "sertifika-suresi" | "sertifika-gecersiz" | "sertifika-iptal" | "istemci-sertifikasi"
  | "sunucu-erisilemez" | "zaman-asimi" | "gecersiz-yanit" | "baglanti-kesildi" | "baglanti-sifirlandi"
  | "ag-kopuk" | "baglanilamadi" | "alan-adi-yok" | "yonlendirme" | "kimlik-dogrulama" | "beklenmeyen" | "bilinmeyen";

export interface TarayiciSayfaHatasi {
  tur: TarayiciHataTuru;
  kod: number | null;
  sertifika: boolean;
  neden: string;
  ipucu: string;
}

const HATA_KODU: Record<number, TarayiciHataTuru> = {
  0: "bilinmeyen",
  1: "sertifika-adi",
  2: "sertifika-suresi",
  3: "istemci-sertifikasi",
  4: "sertifika-iptal",
  5: "sertifika-gecersiz",
  6: "sunucu-erisilemez",
  7: "zaman-asimi",
  8: "gecersiz-yanit",
  9: "baglanti-kesildi",
  10: "baglanti-sifirlandi",
  11: "ag-kopuk",
  12: "baglanilamadi",
  13: "alan-adi-yok",
  15: "yonlendirme",
  16: "beklenmeyen",
  17: "kimlik-dogrulama",
  18: "kimlik-dogrulama",
};

const SERTIFIKA = new Set<TarayiciHataTuru>([
  "sertifika-adi", "sertifika-suresi", "sertifika-gecersiz", "sertifika-iptal", "istemci-sertifikasi",
]);

type HataMetni = { neden: string; ipucu: string };

const HATA_TR: Record<TarayiciHataTuru, HataMetni> = {
  "sertifika-adi": {
    neden: "Sertifika bu adres için geçersiz: sertifika adı alan adıyla eşleşmiyor.",
    ipucu: "Adres yanlış yazılmış olabilir; doğru adresi deneyin (ör. adresteki www. önekini kaldırın).",
  },
  "sertifika-suresi": {
    neden: "Sitenin güvenlik sertifikasının süresi dolmuş.",
    ipucu: "Sitenin adresini kontrol edin veya daha sonra yeniden deneyin.",
  },
  "sertifika-gecersiz": {
    neden: "Sitenin güvenlik sertifikası geçersiz veya güvenilmiyor.",
    ipucu: "Sitenin adresini kontrol edin; sorun sürerse site sahibine bildirin.",
  },
  "sertifika-iptal": {
    neden: "Sitenin güvenlik sertifikası iptal edilmiş.",
    ipucu: "Sitenin adresini kontrol edin veya daha sonra yeniden deneyin.",
  },
  "istemci-sertifikasi": {
    neden: "Bu site için istemci sertifikası geçersiz veya eksik.",
    ipucu: "Sitenin adresini kontrol edin; sorun sürerse site sahibine bildirin.",
  },
  "sunucu-erisilemez": {
    neden: "Sunucuya ulaşılamadı.",
    ipucu: "İnternet bağlantınızı ve adresi kontrol edip yeniden deneyin.",
  },
  "zaman-asimi": {
    neden: "Bağlantı zaman aşımına uğradı.",
    ipucu: "İnternet bağlantınızı kontrol edip yeniden deneyin.",
  },
  "gecersiz-yanit": {
    neden: "Sunucudan geçersiz yanıt geldi.",
    ipucu: "Adresi kontrol edip yeniden deneyin.",
  },
  "baglanti-kesildi": {
    neden: "Bağlantı kesildi.",
    ipucu: "İnternet bağlantınızı kontrol edip yeniden deneyin.",
  },
  "baglanti-sifirlandi": {
    neden: "Bağlantı sıfırlandı.",
    ipucu: "İnternet bağlantınızı kontrol edip yeniden deneyin.",
  },
  "ag-kopuk": {
    neden: "Ağ bağlantısı kesildi.",
    ipucu: "İnternet bağlantınızı kontrol edip yeniden deneyin.",
  },
  "baglanilamadi": {
    neden: "Sunucuya bağlanılamadı.",
    ipucu: "İnternet bağlantınızı ve adresi kontrol edip yeniden deneyin.",
  },
  "alan-adi-yok": {
    neden: "Alan adı çözümlenemedi; böyle bir adres bulunamadı.",
    ipucu: "Adres yanlış yazılmış olabilir; doğru adresi deneyin.",
  },
  "yonlendirme": {
    neden: "Site yönlendirmesi tamamlanamadı.",
    ipucu: "Adresi kontrol edip yeniden deneyin.",
  },
  "kimlik-dogrulama": {
    neden: "Bu sayfa oturum açma veya ara sunucu kimlik doğrulaması istiyor.",
    ipucu: "Sayfayı dış tarayıcıda açıp oturum açmayı deneyebilirsiniz.",
  },
  "beklenmeyen": {
    neden: "Sayfa yüklenirken beklenmeyen bir hata oluştu.",
    ipucu: "Adresi kontrol edip yeniden deneyin.",
  },
  "bilinmeyen": {
    neden: "Sayfa yüklenemedi.",
    ipucu: "Adres yanlış yazılmış olabilir; doğru adresi kontrol edip yeniden deneyin.",
  },
};

const HATA_EN: Record<TarayiciHataTuru, HataMetni> = {
  "sertifika-adi": {
    neden: "The certificate is not valid for this address: the certificate name does not match the host.",
    ipucu: "The address may be mistyped; try the correct address (for example, remove the www. prefix).",
  },
  "sertifika-suresi": {
    neden: "The site's security certificate has expired.",
    ipucu: "Check the site address or try again later.",
  },
  "sertifika-gecersiz": {
    neden: "The site's security certificate is invalid or not trusted.",
    ipucu: "Check the site address; if the problem persists, report it to the site owner.",
  },
  "sertifika-iptal": {
    neden: "The site's security certificate has been revoked.",
    ipucu: "Check the site address or try again later.",
  },
  "istemci-sertifikasi": {
    neden: "The client certificate for this site is invalid or missing.",
    ipucu: "Check the site address; if the problem persists, report it to the site owner.",
  },
  "sunucu-erisilemez": {
    neden: "The server could not be reached.",
    ipucu: "Check your internet connection and the address, then try again.",
  },
  "zaman-asimi": {
    neden: "The connection timed out.",
    ipucu: "Check your internet connection and try again.",
  },
  "gecersiz-yanit": {
    neden: "The server returned an invalid response.",
    ipucu: "Check the address and try again.",
  },
  "baglanti-kesildi": {
    neden: "The connection was aborted.",
    ipucu: "Check your internet connection and try again.",
  },
  "baglanti-sifirlandi": {
    neden: "The connection was reset.",
    ipucu: "Check your internet connection and try again.",
  },
  "ag-kopuk": {
    neden: "The network connection was lost.",
    ipucu: "Check your internet connection and try again.",
  },
  "baglanilamadi": {
    neden: "Could not connect to the server.",
    ipucu: "Check your internet connection and the address, then try again.",
  },
  "alan-adi-yok": {
    neden: "The host name could not be resolved; no such address was found.",
    ipucu: "The address may be mistyped; try the correct address.",
  },
  "yonlendirme": {
    neden: "The site redirect could not be completed.",
    ipucu: "Check the address and try again.",
  },
  "kimlik-dogrulama": {
    neden: "This page requires sign-in or proxy authentication.",
    ipucu: "You can open the page in an external browser and sign in there.",
  },
  "beklenmeyen": {
    neden: "An unexpected error occurred while loading the page.",
    ipucu: "Check the address and try again.",
  },
  "bilinmeyen": {
    neden: "The page could not be loaded.",
    ipucu: "The address may be mistyped; check it and try again.",
  },
};

const YUKLENEMEDI = /^sayfa yüklenemedi\b/i;
const YUKLENEMEDI_KOD = /^sayfa yüklenemedi\s*\(([^)]*)\)/i;

/** Kabuk gezinme hatasıysa tür/neden/ipucu döndürür; başka hata iletilerinde (montaj, geçersiz adres) null. */
export function tarayiciSayfaHatasi(raw: string, lang: Lang = kasaLang()): TarayiciSayfaHatasi | null {
  const trimmed = raw.trim();
  if (!YUKLENEMEDI.test(trimmed)) return null;
  const m = YUKLENEMEDI_KOD.exec(trimmed);
  const codeText = (m?.[1] ?? "").trim();
  const kod = /^-?\d+$/.test(codeText) ? Number(codeText) : null;
  const tur: TarayiciHataTuru = (kod !== null ? HATA_KODU[kod] : undefined) ?? "bilinmeyen";
  const metin = (lang === "en" ? HATA_EN : HATA_TR)[tur];
  return { tur, kod, sertifika: SERTIFIKA.has(tur), neden: metin.neden, ipucu: metin.ipucu };
}

const HATA_KARTI_TR = {
  baslik: "Sayfa yüklenemedi",
  adres: "Adres",
  yenidenDene: "Yeniden dene",
  disTarayicidaAc: "Dış tarayıcıda aç",
};
const HATA_KARTI_EN = {
  baslik: "Page could not be loaded",
  adres: "Address",
  yenidenDene: "Try again",
  disTarayicidaAc: "Open in external browser",
};

/** Hata kartı başlık/etiket/düğme metinleri (TR/EN; dil kasaLang). */
export function tarayiciHataKarti(lang: Lang = kasaLang()): {
  baslik: string; adres: string; yenidenDene: string; disTarayicidaAc: string;
} {
  return lang === "en" ? HATA_KARTI_EN : HATA_KARTI_TR;
}
